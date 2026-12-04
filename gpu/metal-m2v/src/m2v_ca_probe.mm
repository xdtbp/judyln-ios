/*
 * m2v_ca_probe.mm -- does the m2v Metal plug-in pass Metal's own registration contract?
 *
 * The plug-in (judyln_metal_ca.mm, deployed as /redwood/lib/RedwoodMetal.bundle) is a
 * discovery shim: -initWithAcceleratorPort: opens the AdrenoMetal device over Turnip and
 * returns it. Whether Metal accepts that device is not something that can be reasoned about --
 * MTLAddDevice asserts, and a failed assert aborts the process rather than returning an error.
 * So this walks the same steps in the same order, in a process of its own, and prints one line
 * per step, flushing each one so the output survives an abort:
 *
 *   1  NSBundle opens /redwood/lib/RedwoodMetal.bundle
 *   2  -[NSBundle classNamed:] gives the class
 *      (its identity test, [NSBundle bundleForClass:cls] == self, is the step most likely to refuse)
 *   3  the class is a _MTLDevice and conforms to MTLDevice and MTLDeviceSPI
 *   4  [[cls alloc] initWithAcceleratorPort:] returns a device
 *      (this is where m2v opens: turnip, shader cache, the AdrenoMetal device)
 *   5  MTLAddDevice takes it -- four assertions; this is where a failure aborts
 *   6  MTLCreateSystemDefaultDevice() returns it
 *
 * Discovery is bypassed on purpose: the IOAcceleratorES service is given neither
 * MetalPluginName nor MetalPluginClassName, so nothing but this process asks Metal for a
 * device, and a boot without metal= is enough to run it.
 *
 * Run: /redwood/bin/m2v_ca_probe
 */
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <objc/runtime.h>
#import <objc/message.h>
#include <dlfcn.h>
#include <signal.h>
#include <stdio.h>
#include <stdarg.h>
#include <string.h>
#include <sys/ucontext.h>
#include <IOKit/IOKitLib.h>

/* A crash inside the plug-in (native_bridge_metal_open is the only thing that can take the
 * process down at step 4) used to leave nothing but "[killed by signal 11]" in the log, which
 * says a process died but not where. Print the faulting address and walk the frame chain the way
 * m2v_test does: "bundle + offset", "libvulkan_freedreno.dylib + offset" or "__tlv_bootstrap"
 * is the difference between a wrong pointer and a thread-local that was never set up.
 *
 * The handler runs on a stack of its own (SA_ONSTACK): the case it is most needed for -- a fault
 * from a thread that has run out of stack -- would otherwise fault again inside the handler, and
 * the kernel would kill the process without printing a line, which is exactly the shape the
 * 09501267 boot had. */
static char gAltStack[64 * 1024];

static void
where(const char *what, uintptr_t addr)
{
    Dl_info info = {};

    if (addr != 0 && dladdr((void *)addr, &info) && info.dli_fname != NULL) {
        const char *slash = strrchr(info.dli_fname, '/');
        printf("m2v_ca:   %s %p (%s + %#lx)\n", what, (void *)addr,
               slash != NULL ? slash + 1 : info.dli_fname,
               (unsigned long)(addr - (uintptr_t)info.dli_fbase));
    } else {
        printf("m2v_ca:   %s %p\n", what, (void *)addr);
    }
}

static void
crashed(int sig, siginfo_t *si, void *context)
{
    ucontext_t *uc = (ucontext_t *)context;

    printf("m2v_ca: CRASH signal %d at address %p\n", sig, si != NULL ? si->si_addr : NULL);
    where("pc", (uintptr_t)uc->uc_mcontext->__ss.__pc);
    where("lr", (uintptr_t)uc->uc_mcontext->__ss.__lr);
    uintptr_t fp = (uintptr_t)uc->uc_mcontext->__ss.__fp;
    for (int i = 0; i < 24 && fp != 0 && (fp & 7) == 0; i++) {
        where("frame", ((uintptr_t *)fp)[1]);
        uintptr_t next = ((uintptr_t *)fp)[0];
        if (next <= fp) {
            break;
        }
        fp = next;
    }
    _exit(128 + sig);
}

/* How the init-family message has to be sent (measured, chapter 106).
 *
 * -initWithAcceleratorPort: is an init method: it CONSUMES the +1 that +alloc handed out. The
 * plug-in substitutes its own device for the receiver and returns that instead, so the compiler
 * puts objc_release(self) in the method's epilogue -- present in the built bundle at +0x1d8
 * (`mov x0, x19; bl _objc_release`), on the success path as well as the refusal paths, because
 * ARC treats an init method's self as consumed.
 *
 * A caller that also releases the pointer +alloc gave it therefore over-releases, and that is
 * what this probe did: `id device = ((id(*)(...))objc_msgSend)([cls alloc], sel, port)` makes ARC
 * see an ordinary message returning +0, so it retains the receiver for the local and releases it
 * at the end of the scope -- one release too many. Measured: SIGSEGV at address 0x20 inside
 * objc_release (libobjc.A.dylib + 0x2e98), return address one instruction past the release, in the
 * same run where the plug-in had just logged "native_bridge_metal_open returned
 * NativeBridgeMetalDevice".
 *
 * Marking the receiver parameter __attribute__((ns_consumed)) states the rule to ARC: the call
 * takes an owned +1. ARC then retains the receiver before the call and releases only its own
 * reference afterwards, so the callee's release and the caller's release are different references
 * and the object is freed exactly once. Verified in the disassembly of a scratch file: with the
 * attribute ARC emits `objc_retain` before the message, without it, nothing -- and the release
 * after the message is the over-release. */
typedef id (*ProbeInitFn)(__attribute__((ns_consumed)) id, SEL, io_service_t);
typedef id (*ProbeAllocFn)(id, SEL);

/* Metal 306.6.4 (the version on this phone): the unslid addresses of the two C entry points
 * this probe needs. MTLCreateSystemDefaultDevice is a public symbol we can take the address of,
 * so the difference between its real and unslid address is the image's slide; adding that slide
 * to MTLAddDevice's unslid address yields its real one. Both were read out of this image and are
 * recorded in the tree's notes. */
#define MTL_CREATE_DEVICE_UNSLID 0x181a34b3cUL
#define MTL_ADD_DEVICE_UNSLID    0x181a1875cUL

static const char kBundle[] = "/redwood/lib/RedwoodMetal.bundle";
static const char kClassName[] = "RedwoodMetalDevice";

static void
say(const char *fmt, ...)
{
    va_list ap;

    va_start(ap, fmt);
    vprintf(fmt, ap);
    va_end(ap);
    fflush(stdout);                     /* an abort must not swallow the line before it */
}

int
main(int argc, char **argv)
{
    (void)argc;
    (void)argv;

    /* Installed before anything else: step 4 is the one place a wrong device can take the
     * process down, and the addresses it prints are what say where. */
    stack_t alt = { .ss_sp = gAltStack, .ss_size = sizeof gAltStack };
    sigaltstack(&alt, NULL);
    struct sigaction sa = { .sa_sigaction = crashed, .sa_flags = SA_SIGINFO | SA_ONSTACK };
    sigaction(SIGSEGV, &sa, NULL);
    sigaction(SIGBUS, &sa, NULL);
    sigaction(SIGILL, &sa, NULL);
    sigaction(SIGABRT, &sa, NULL);
    sigaction(SIGTRAP, &sa, NULL);
    setvbuf(stdout, NULL, _IONBF, 0);
    dup2(1, 2);                         /* the runtime's and Turnip's stderr beside our lines */

    /* Ask Metal first, before anything loads our image: on a boot where the registry switch is
     * on, Metal's own discovery has already registered a device, MTLAddDevice would append a
     * second one, and the next probe aborts with "more than one device". */
    id<MTLDevice> existing = MTLCreateSystemDefaultDevice();
    say("m2v_ca: before anything, MTLCreateSystemDefaultDevice() = %s\n",
        existing != nil ? class_getName(object_getClass(existing)) : "nil");
    if (existing != nil) {
        say("m2v_ca: Metal already has a device; this process adds nothing "
            "(a second one aborts the next probe)\n");
        return 0;
    }

    /* 1. The bundle, the way Metal's discovery opens it. */
    NSBundle *bundle = [NSBundle bundleWithPath:[NSString stringWithUTF8String:kBundle]];
    if (bundle == nil) {
        say("m2v_ca: FAIL step 1 -- NSBundle would not open %s\n", kBundle);
        return 1;
    }
    say("m2v_ca: step 1 PASS -- bundle %s, executable %s\n", kBundle,
        [bundle executablePath] != nil ? [[bundle executablePath] UTF8String] : "(none)");

    /* 2. The class, through the same two roads Metal tries: classNamed: (with its identity
     * test) first, then principalClass (which makes no such test). */
    Class named = [bundle classNamed:[NSString stringWithUTF8String:kClassName]];
    say("m2v_ca: step 2a -- [bundle classNamed:%s] gave %s\n", kClassName,
        named != Nil ? class_getName(named) : "nil (the identity test refused)");
    Class principal = [bundle principalClass];
    say("m2v_ca: step 2b -- [bundle principalClass] gave %s\n",
        principal != Nil ? class_getName(principal) : "nil");
    Class cls = named != Nil ? named : principal;
    if (cls == Nil) {
        say("m2v_ca: FAIL step 2 -- the bundle gives up no class\n");
        return 1;
    }
    say("m2v_ca: step 2 PASS -- class %s%s\n", class_getName(cls),
        [NSBundle bundleForClass:cls] == bundle ? " (the runtime agrees it came out of that bundle)" : "");

    /* 3. The base class, and the class-level conformance as information.
     *
     * isSubclassOfClass: is required: Metal's discovery takes a class out of the bundle and the
     * device it builds must be a _MTLDevice. The TWO PROTOCOL ASSERTIONS, though, are made on the
     * OBJECT the class returns from -initWithAcceleratorPort:, not on the class itself -- so a
     * class that answers NO here is not a failure, and checking it as one was this probe's first
     * mistake (it stopped before ever reaching the object). The real check is step 4b. */
    Class base = objc_getClass("_MTLDevice");
    Protocol *spi = objc_getProtocol("MTLDeviceSPI");
    BOOL isSub = base != Nil && [cls isSubclassOfClass:base];
    BOOL clsPublic = [cls conformsToProtocol:@protocol(MTLDevice)];
    BOOL clsSpi = spi != NULL && [cls conformsToProtocol:spi];
    say("m2v_ca: step 3 -- _MTLDevice %s, subclass %s, class conforms MTLDevice %s / MTLDeviceSPI %s\n",
        base != Nil ? "is here" : "is MISSING", isSub ? "yes" : "NO",
        clsPublic ? "yes" : "no", clsSpi ? "yes" : "no");
    if (!isSub) {
        say("m2v_ca: FAIL step 3 -- the class is not a _MTLDevice; Metal would refuse it\n");
        return 1;
    }
    if (!clsPublic || !clsSpi) {
        say("m2v_ca: step 3 note -- the class itself declares no Metal protocol; that is only a "
            "problem if the object it returns lacks them too (step 4b decides)\n");
    }
    say("m2v_ca: step 3 PASS\n");

    /* 4. The accelerator service and the one initialiser the discovery sends. */
    io_service_t service = IOServiceGetMatchingService(0, IOServiceMatching("IOAcceleratorES"));
    if (service == IO_OBJECT_NULL) {
        say("m2v_ca: FAIL step 4 -- no IOAcceleratorES service in the registry\n");
        return 1;
    }
    say("m2v_ca: step 4 -- IOAcceleratorES service %#x, opening the device\n", service);
    /* Alloc and the initialiser are two separate messages through two separate pointers: +alloc's
     * retained return has to reach the initialiser as the +1 it consumes, and ARC must not release
     * it a second time here (see ProbeInitFn above). */
    ProbeAllocFn alloc = (ProbeAllocFn)(void *)objc_msgSend;
    ProbeInitFn open = (ProbeInitFn)(void *)objc_msgSend;
    id receiver = alloc((id)cls, sel_getUid("alloc"));
    id device = open(receiver, sel_getUid("initWithAcceleratorPort:"), service);
    say("m2v_ca: step 4 -- initWithAcceleratorPort: gave %s\n",
        device != nil ? class_getName(object_getClass(device)) : "nil");
    if (device == nil) {
        say("m2v_ca: FAIL step 4 -- the plug-in refused (see the judyln-metal: lines above)\n");
        return 1;
    }
    say("m2v_ca: step 4 PASS\n");

    /* 4b. The two assertions MTLAddDevice actually makes, on the object it will be handed. */
    BOOL devPublic = [device conformsToProtocol:@protocol(MTLDevice)];
    BOOL devSpi = spi != NULL && [device conformsToProtocol:spi];
    say("m2v_ca: step 4b -- the device conforms to MTLDevice %s, MTLDeviceSPI %s\n",
        devPublic ? "yes" : "NO", devSpi ? "yes" : "NO");
    if (!devPublic || !devSpi) {
        say("m2v_ca: FAIL step 4b -- MTLAddDevice's two conformsToProtocol: asserts would abort "
            "on this device\n");
        return 1;
    }
    say("m2v_ca: step 4b PASS\n");

    /* 5. MTLAddDevice. Its address is found through the slide of a public entry point, and the
     * result is checked to lie inside Metal.framework before it is called: a wrong slide that
     * still looks plausible would jump into anything. */
    uintptr_t slide = (uintptr_t)&MTLCreateSystemDefaultDevice - MTL_CREATE_DEVICE_UNSLID;
    void (*add_device)(id) = (void (*)(id))(slide + MTL_ADD_DEVICE_UNSLID);
    Dl_info where = {};
    if (!dladdr((void *)add_device, &where) || where.dli_fname == NULL ||
        strstr(where.dli_fname, "Metal.framework") == NULL) {
        say("m2v_ca: FAIL step 5 -- MTLAddDevice resolved to %p, which is not in Metal.framework "
            "(slide %#lx)\n", (void *)add_device, (unsigned long)slide);
        return 1;
    }
    say("m2v_ca: step 5 -- MTLAddDevice at %p (Metal.framework), calling it\n", (void *)add_device);
    @try {
        add_device(device);
    } @catch (NSException *exception) {
        say("m2v_ca: FAIL step 5 -- MTLAddDevice threw %s: %s\n",
            [[exception name] UTF8String], [[exception reason] UTF8String]);
        return 1;
    }
    say("m2v_ca: step 5 PASS -- MTLAddDevice returned (the four assertions held)\n");

    /* 6. What every client asks Metal for. */
    id<MTLDevice> system = MTLCreateSystemDefaultDevice();
    say("m2v_ca: step 6 -- MTLCreateSystemDefaultDevice() = %s\n",
        system != nil ? class_getName(object_getClass(system)) : "nil");
    if (system == nil) {
        say("m2v_ca: FAIL step 6 -- Metal kept no device\n");
        return 1;
    }
    say("m2v_ca: step 6 PASS -- the device calls itself \"%s\"\n", [[system name] UTF8String]);

    say("m2v_ca: THE PLUG-IN IS ACCEPTED: bundle, class, protocols, device and MTLAddDevice all held\n");
    return 0;
}
