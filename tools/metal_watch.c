/*
 * metal_watch -- the safety net for a boot with metal=3, where the kernel publishes the Metal
 * plug-in before launchd and the window server start.
 *
 * At metal=3 the two properties are on the accelerator service from register time
 * (iokit/Kernel/MiniIOMobileFramebuffer.cpp), which is the only moment early enough for
 * backboardd to find them: it asks Metal at about 08:00:26 and decides its renderer on the answer.
 * The risk of that arrangement is the one the gate was built around: the properties are on the
 * SERVICE, so every process that asks Metal reads them, and a device that is not finished does not
 * degrade -- it aborts its holder, and launchd restarts that holder. A window server that aborts on
 * every start is a phone that never shows a picture, and until now getting out of that cost a
 * re-flash of the USB stick.
 *
 * Two ways that can go wrong, and both are watched here:
 *
 *   1. SpringBoard does not stay up -- it is absent from a sample, or its pid changes between
 *      samples, which is what a launchd restart looks like from outside.
 *   2. SpringBoard stays up but nothing is being drawn, and nothing is being *made* either. A
 *      driver that answers every selector and then draws nothing leaves a frozen picture with a
 *      live process, which is the case a pid check cannot see and which used to need a person and a
 *      re-flash to get out of.
 *
 * The second one is judged by the GPU's own submission counter (kRedwoodGPUWorked, request 0x7d on
 * the RedwoodGPU service): the counter only advances when the driver hands work to the core. That
 * request resets what it reports, which is why this program reads it in windows rather than once at
 * the end, and why the kernel's own five-second report will show gaps in this boot -- documented on
 * the request itself, and expected.
 *
 * WHICH IS WHY THE COUNTER ALONE IS NOT ENOUGH, and the first boot that used it proved it the
 * expensive way (chapter 119): CoreAnimation takes tens of seconds to compile its shaders on the
 * first frame -- it has no precompiled pipeline library on this GPU, so every pipeline is
 * translated from AIR when it is first needed -- and during all that time the GPU is handed
 * nothing. A sixteen-second window of zero submissions is what a working, still-compiling window
 * server looks like. Killing it there threw away the one thing the boot was for.
 *
 * So the freeze question is asked LATE and asked patiently:
 *
 *   metal_watch early   pid only, twelve seconds. Run first in rc.jobs: it is the cheap guard
 *                       against an abort loop, and it never looks at the counter.
 *   metal_watch         pid plus the counter, sixty seconds, and it returns the moment one
 *                       submission appears. Run last in rc.jobs, when a window server that is going
 *                       to draw has had minutes to compile and a window server that is not has had
 *                       every chance.
 *
 * The recovery is the same for both:
 *
 *   1. the two properties are removed (an empty string removes one; the kernel's setProperties
 *      already does that, so no kernel change was needed for this)
 *   2. backboardd is killed, so that the renderer choice is made again from scratch, this time
 *      with nothing to find, which is the OpenGL ES path this port has always used
 *   3. for the frozen case, SpringBoard after it: it is the process holding the surface that
 *      stopped being updated, and it has to come up against the new window server rather than the
 *      old one
 *
 * The log then says which happened, and the next boot of the same stick starts healthy. What it
 * does NOT do is judge whether Metal worked: a SpringBoard that stays up and keeps the panel fed is
 * reported as such, and what it drew is for the frame logs to say.
 *
 * Run: /redwood/bin/metal_watch          (rc.jobs, first, so the rest of the boot is measured on a
 *                                        system that has already settled either way)
 */
#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/IOKitLib.h>
#include <dirent.h>
#include <dlfcn.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/sysctl.h>
#include <sys/types.h>
#include <unistd.h>

#define kServiceName   "IOAcceleratorES"
#define kGPUService    "RedwoodGPU"
#define kWindowServer  "backboardd"
#define kShell         "SpringBoard"

#define kSamples       8                       /* observational mode: two minutes at most */
#define kEarlySamples  3                       /* early mode: three windows of four seconds */
#define kSampleSeconds 15                      /* observational mode's window */
#define kEarlySeconds  4

/* From iokit/Kernel/JudylnGPU.cpp: the struct request 0x7d fills in, and the request number. */
struct redwood_worked {
    uint64_t microseconds;                  /* the core's own time on the submissions counted */
    uint32_t submissions;                   /* how many it timed; 0 means nothing finished */
    uint32_t by[7];                         /* ... of which under 0.1, 0.25, 0.5, 1, 2, 4 ms, longer */
};
#define kRedwoodGPUWorked  0x7d

/* boot-arg mwfreeze=1 turns the frozen-picture rescue back on. It is off by default, and the
 * reason is chapter 119 plus one more case: a window server that HAS drawn and then went idle shows
 * zero submissions in any window as well, so "nothing reached the GPU" cannot tell a frozen picture
 * from a quiet one. Killing on that would throw away a working boot. When a person reports a frozen
 * screen, adding mwfreeze=1 to the command line (pack_payload.py --append, no ramdisk rebuild)
 * turns the judgement back on; until then this program only watches and says what it saw. */
static bool
freeze_rescue_wanted(void)
{
    char args[1024] = {};

    size_t size = sizeof args;

    if (sysctlbyname("kern.bootargs", args, &size, NULL, 0) != 0) {
        return false;
    }
    return strstr(args, "mwfreeze=1") != NULL;
}

static void
say(const char *fmt, ...)
{
    va_list ap;

    va_start(ap, fmt);
    vprintf(fmt, ap);
    va_end(ap);
    fflush(stdout);
}

/* The pid of a process by name, through KERN_PROC_ALL. There is no shell in this ramdisk (no
 * /bin/sh), so `ps` cannot be read through a pipe: the kernel's own process table is the only
 * source, and root may read it. */
static pid_t
pid_named(const char *name)
{
    int mib[4] = { CTL_KERN, KERN_PROC, KERN_PROC_ALL, 0 };
    size_t size = 0;
    struct kinfo_proc *list;
    pid_t found = 0;

    if (sysctl(mib, 4, NULL, &size, NULL, 0) != 0 || size == 0) {
        return 0;
    }
    /* the table grows between the two calls: ask for a little more than it said */
    size += 32 * sizeof(struct kinfo_proc);
    list = (struct kinfo_proc *)malloc(size);
    if (list == NULL) {
        return 0;
    }
    if (sysctl(mib, 4, list, &size, NULL, 0) != 0) {
        free(list);
        return 0;
    }
    unsigned count = (unsigned)(size / sizeof(struct kinfo_proc));

    for (unsigned i = 0; i < count; i++) {
        if (strncmp(list[i].kp_proc.p_comm, name, sizeof list[i].kp_proc.p_comm) == 0) {
            found = list[i].kp_proc.p_pid;
            break;
        }
    }
    free(list);
    return found;
}

/* The GPU's submission counter, and how many submissions finished since the last read. Returns -1
 * when the counter cannot be read, so that "nothing is being drawn" is never confused with "this
 * program could not ask". */
static io_connect_t gGPU = 0;

static int
gpu_open(void)
{
    if (gGPU != 0) {
        return 1;
    }
    io_service_t service = IOServiceGetMatchingService(0, IOServiceMatching(kGPUService));

    if (service == IO_OBJECT_NULL) {
        return 0;
    }
    if (IOServiceOpen(service, mach_task_self(), 0, &gGPU) != KERN_SUCCESS) {
        gGPU = 0;
    }
    IOObjectRelease(service);
    return gGPU != 0;
}

static long
gpu_submissions(void)
{
    struct redwood_worked worked = {};
    size_t size = sizeof worked;

    if (!gpu_open()) {
        return -1;
    }
    if (IOConnectCallStructMethod(gGPU, kRedwoodGPUWorked, &worked, sizeof worked, &worked,
            &size) != KERN_SUCCESS) {
        return -1;
    }
    return (long)worked.submissions;
}

/* How many entries the runtime's shader cache has, in the first of the directories the plug-in
 * tries that exists. This is the second kind of progress, and the one that matters on a boot that
 * has never had a cache: while CoreAnimation compiles, the GPU is handed nothing but the directory
 * fills up, so a growing count is a working window server and a count that stays at zero while the
 * GPU is idle is a boot that has not finished its first translation yet -- neither of which is a
 * frozen picture. */
static long
cache_entries(void)
{
    static const char *const dirs[] = {
        "/private/var/tmp/m2v",
        "/var/mobile/Library/Caches/m2v",
        "/var/mobile/tmp/m2v",
    };

    for (unsigned i = 0; i < sizeof dirs / sizeof dirs[0]; i++) {
        DIR *dir = opendir(dirs[i]);
        struct dirent *entry;
        long count = 0;

        if (dir == NULL) {
            continue;
        }
        while ((entry = readdir(dir)) != NULL) {
            if (entry->d_name[0] != '.') {
                count++;
            }
        }
        closedir(dir);
        return count;
    }
    return -1;
}

/* IORegistryEntrySetCFProperties is marked unavailable on iOS in the SDK header, but it is there --
 * the same dlsym the test tool uses, for the same reason. */
typedef kern_return_t (*SetPropertiesFn)(io_registry_entry_t, CFTypeRef);

/* Taking the two properties away. An empty string is the kernel's own spelling of "remove": see the
 * value->getLength() == 0 branch of IOAcceleratorES::setProperties. */
static bool
unpublish(io_service_t service)
{
    CFMutableDictionaryRef props = CFDictionaryCreateMutable(NULL, 0,
        &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
    SetPropertiesFn set = (SetPropertiesFn)dlsym(RTLD_DEFAULT, "IORegistryEntrySetCFProperties");
    kern_return_t kr;

    if (props == NULL || set == NULL) {
        if (props != NULL) {
            CFRelease(props);
        }
        say("metal_watch: cannot reach setProperties; the properties stay\n");
        return false;
    }
    /* Both keys. The first boot that used this removed only MetalPluginName and left
     * MetalPluginClassName behind (chapter 119: the registry then read "MetalPluginName absent,
     * MetalPluginClassName set"), which is a state nothing was designed for: Metal's discovery has a
     * class to instantiate and no bundle to instantiate it from. */
    CFDictionarySetValue(props, CFSTR("MetalPluginName"), CFSTR(""));
    CFDictionarySetValue(props, CFSTR("MetalPluginClassName"), CFSTR(""));
    kr = set(service, props);
    CFRelease(props);
    say("metal_watch: removed the two properties -> %#x\n", kr);
    return kr == kIOReturnSuccess;
}

/* backboardd first, then SpringBoard: the renderer is chosen once, at start, so the window server
 * has to start again to fall back, and the shell has to start again after it so that it attaches to
 * the window server that has already given up on Metal. */
static void
restart(const char *why, bool shell)
{
    pid_t server = pid_named(kWindowServer);

    say("metal_watch: taking the driver back out (%s)\n", why);
    if (server != 0) {
        say("metal_watch: killing %s (pid %d) so that it chooses its renderer again\n", kWindowServer,
            (int)server);
        kill(server, SIGKILL);
        sleep(2);
        say("metal_watch: %s is now %s\n", kWindowServer,
            pid_named(kWindowServer) != 0 ? "up again" : "not up yet");
    } else {
        say("metal_watch: %s was not running to restart -- the next start will find nothing\n",
            kWindowServer);
    }
    if (!shell) {
        return;
    }
    /* The frozen case: the picture on the panel belongs to a surface this process stopped
     * updating, and it will not start again, because the device it holds is the one that is not
     * drawing. A new SpringBoard asks for a device, finds none, and composites over the same
     * OpenGL ES path the port has always used. */
    pid_t front = pid_named(kShell);

    if (front != 0) {
        say("metal_watch: killing %s (pid %d) to bring the picture back\n", kShell, (int)front);
        kill(front, SIGKILL);
        sleep(2);
        say("metal_watch: %s is now %s\n", kShell,
            pid_named(kShell) != 0 ? "up again" : "not up yet");
    }
}

int
main(int argc, char **argv)
{
    /* "early": the guard that runs first, and the only one that can never mistake compiling for
     * frozen, because it does not look at the counter at all. */
    const bool early = argc >= 2 && strcmp(argv[1], "early") == 0;

    io_service_t service = IOServiceGetMatchingService(0, IOServiceMatching(kServiceName));
    CFMutableDictionaryRef existing = NULL;
    bool published = false;

    if (service == IO_OBJECT_NULL) {
        say("metal_watch: no %s service: nothing to watch\n", kServiceName);
        return 0;
    }
    if (IORegistryEntryCreateCFProperties(service, &existing, kCFAllocatorDefault, 0) ==
            kIOReturnSuccess && existing != NULL) {
        published = CFDictionaryGetValue(existing, CFSTR("MetalPluginName")) != NULL;
        CFRelease(existing);
    }
    say("metal_watch: the plug-in is %s on the accelerator\n",
        published ? "published" : "not published");
    if (!published) {
        /* metal=1 or metal=0: the window server never saw it, so there is nothing to take back. */
        say("metal_watch: nothing to do -- this boot did not hand Metal to the window server\n");
        return 0;
    }

    /* Zero the counter first, so that the first window is a window and not the whole boot. In the
     * early mode the counter is not read at all -- see the note at the top of the file. */
    long zeroed = early ? -1 : gpu_submissions();
    long entriesBegan = early ? -1 : cache_entries();

    if (!early && zeroed < 0) {
        say("metal_watch: the GPU's submission counter is not readable; judging on the pid alone\n");
    }

    /* Four seconds a window, and in the patient mode it stops at the first submission: a window
     * server that has drawn once is drawing, and there is nothing left to judge. */
    const int windows = early ? kEarlySamples : kSamples;
    const int seconds = early ? kEarlySeconds : kSampleSeconds;
    pid_t samples[kSamples];
    long drew[kSamples];
    long entries[kSamples];
    long total = 0;
    bool counted = zeroed >= 0;
    int done = 0;

    for (int i = 0; i < windows; i++) {
        sleep(seconds);
        samples[i] = pid_named(kShell);
        drew[i] = counted ? gpu_submissions() : -1;
        done = i + 1;
        if (drew[i] > 0) {
            total += drew[i];
        }
        entries[i] = early ? -1 : cache_entries();
        say("metal_watch: window %d of %d: %s pid %d, %ld submission(s) in %d s, %ld cache "
            "entr%s\n", i + 1, windows, kShell, (int)samples[i], drew[i], kSampleSeconds,
            entries[i], entries[i] == 1 ? "y" : "ies");
        if (counted && total > 0) {
            say("metal_watch: work is reaching the GPU; no reason to wait for more windows\n");
            break;
        }
    }

    bool absent = false, restarted = false;

    for (int i = 0; i < done; i++) {
        if (samples[i] == 0) {
            absent = true;
        }
        if (i > 0 && samples[i] != samples[i - 1]) {
            restarted = true;
        }
    }
    if (absent || restarted) {
        unpublish(service);
        restart(absent ? "SpringBoard absent in a sample" : "SpringBoard restarted", true);
        say("metal_watch: done; this boot falls back to OpenGL ES and the next boot starts clean\n");
        return 0;
    }

    if (early) {
        say("metal_watch: early check over: %s stayed at pid %d. Whether the panel is being fed is "
            "asked at the end of the boot, once a window server that compiles its shaders has had "
            "time to\n", kShell, (int)samples[0]);
        return 0;
    }
    long entriesNow = done > 0 ? entries[done - 1] : entriesBegan;
    bool cacheWarm = entriesBegan > 0;
    bool mayRescue = freeze_rescue_wanted();

    if (counted && total == 0 && cacheWarm && mayRescue) {
        /* The expensive judgement, and the reason it waits: CoreAnimation compiles its shaders on
         * this GPU (there is no precompiled pipeline library for it), so minutes can pass with
         * nothing submitted while the window server is working perfectly. Sixty seconds with the
         * GPU handed nothing is not that case. */
        say("metal_watch: %s stayed at pid %d, but nothing reached the GPU in %d s: the picture is "
            "frozen rather than absent\n", kShell, (int)samples[0], done * seconds);
        unpublish(service);
        restart("SpringBoard up but drawing nothing", true);
        say("metal_watch: done; this boot falls back to OpenGL ES and the next boot starts clean\n");
        return 0;
    }
    if (counted && total == 0) {
        /* Watched, not judged -- and the difference between the two reasons is in the numbers
         * printed. An empty cache means this boot is still paying the first translation of every
         * pipeline; a warm cache with nothing submitted means either a frozen picture or a desktop
         * that has finished drawing and gone quiet, and nothing here can tell those apart. Both are
         * reported and left alone unless mwfreeze=1 asked for the risk. */
        say("metal_watch: %s stayed at pid %d, but nothing reached the GPU in %d s. The shader "
            "cache went %ld -> %ld entries, so %s. Not touching it (mwfreeze=1 would judge).\n",
            kShell, (int)samples[0], done * seconds, entriesBegan, entriesNow,
            entriesBegan <= 0 ? "this is a boot still translating every pipeline"
                              : "either the picture is frozen or the desktop is idle, and this "
                                "program cannot tell which");
        return 0;
    }
    say("metal_watch: %s stayed at pid %d and the GPU did %ld submission(s) in %d s: it is drawing "
        "(shader cache %ld -> %ld entries)\n", kShell, (int)samples[0], total,
        done * seconds, entriesBegan, entriesNow);
    return 0;
}
