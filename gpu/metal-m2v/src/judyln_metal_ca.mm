/*
 * judyln_metal_ca.mm -- the Metal plug-in for CoreAnimation's window server, over m2v.
 *
 * Metal over Vulkan on this port is the AdrenoMetal frontend (NativeBridgeMetalFrontend.mm,
 * 4,939 lines) linked against the metal2vulkan runtime (libadreno_metal_bridge.a) and Turnip
 * (libvulkan_freedreno.dylib). The frontend is a COMPLETE Metal device: native_bridge_metal_open
 * dynamically builds a _MTLDevice subclass, adds MTLDevice + MTLDeviceSPI conformance with
 * class_addProtocol (which is exactly what MTLAddDevice's two conformsToProtocol: asserts read),
 * installs every device method from NBDeviceMethods and fills the limits/feature tables through
 * the runtime's nmb_device_answer_selector enumeration. There is nothing for this file to
 * implement about Metal itself.
 *
 * What THIS file is, is the discovery shim: Metal finds a GPU by reading MetalPluginName and
 * MetalPluginClassName off the IOAcceleratorES service (published as "sgx" by
 * iokit/Kernel/MiniIOMobileFramebuffer.cpp, gated on boot-arg metal=N), composing
 * "/System/Library/Extensions/<name>.bundle", opening it with NSBundle, and sending the class
 * -initWithAcceleratorPort:. That one method is the whole of this file: it opens the m2v device
 * and hands it back. Everything Metal does afterwards it does against the frontend's device.
 *
 * Why this instead of the 8,656-line HakiosMetalCA.m: that file hard-depends on 130
 * judyln_metal_* symbols from a direct-PM4 backend whose repository (vcvkk/darwin-redwood) is
 * gone, with zero #ifdef, so it cannot link. This file depends only on the m2v runtime, which
 * is built and already proven on this phone (m2v_test PASS, chapter 100).
 *
 * Measured contract of MTLAddDevice (docs/metal.md 10): -initWithAcceleratorPort: returns
 * non-nil, the object conforms to MTLDevice and MTLDeviceSPI (asserts, fatal), and answers
 * -featureProfile / -maxBufferLength / -supportsVertexAmplificationCount:. The frontend answers
 * all of them. The four init* methods the base class would use to fill an Apple GPU's tables are
 * empty there, so -featureProfile returns 0 -- the measured-safe value (2/3/10-12 abort).
 */
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <dlfcn.h>
#include <objc/runtime.h>
#include <unistd.h>
#include <sys/stat.h>
#include <sys/sysctl.h>
#include <IOKit/IOKitLib.h>

/* The frontend's entry points (NativeBridgeMetalFrontend.h), declared here rather than pulled in
 * so this file carries no dependency on the frontend's headers beyond the two symbols it needs.
 * native_bridge_metal_open's `missing` is told the class and selector of every call the frontend
 * does not implement; we log it so a refused path is never silent. */
extern "C" id native_bridge_metal_open(const char *loader, const char *cache,
    uint64_t registryID, void (*missing)(const char *, const char *));

/* Metal's private device base class. Only the NAME is declared -- none of Apple's ivars or their
 * offsets, which belong to Metal 306.6.4 and are nowhere written down. The class symbol links
 * because IOGPU.framework imports _OBJC_CLASS_$__MTLDevice together with its metaclass. */
@interface _MTLDevice : NSObject
@end

/* The one device class. It subclasses Metal's private _MTLDevice DIRECTLY -- and its only real
 * job is to be the principal class whose -initWithAcceleratorPort: returns the frontend's
 * device. It adds no ivars: the object Metal actually gets is the frontend's own
 * NativeBridgeMetalDevice, not an instance of this class, so the base's size is irrelevant. */
@interface RedwoodMetalDevice : _MTLDevice
- (id)initWithAcceleratorPort:(unsigned)port;
@end

/* Turnip sits beside the bundle at run time: the ramdisk is mounted at /redwood, and this is the
 * path m2v_test already opened successfully on this phone (chapter 100). */
static const char kTurnip[] = "/redwood/lib/libvulkan_freedreno.dylib";

/* Cache directories the runtime will accept, in the order tried. The runtime refuses to open a
 * device without a writable shader-cache directory, and which directories the caller's sandbox
 * lets it write is not known from here, so try them all. */
static const char *const kCaches[] = {
    "/private/var/tmp/m2v",
    "/tmp/m2v",
    "/var/mobile/tmp/m2v",
};
static const size_t kCachesCount = sizeof kCaches / sizeof kCaches[0];

/* The frontend tells us every class+selector a client sent that it does not implement. Log the
 * first few so a missing path is loud instead of a silent nil (which measured to crashes). */
static void
missing_call(const char *cls, const char *sel)
{
    static unsigned said;
    if (said++ < 16) {
        NSLog(@"judyln-metal: missing %s %s", cls ? cls : "?", sel ? sel : "?");
    }
}

/* Whether this boot asked for Metal at all, and at what level. Read once and cached: it gates
 * nothing here (the kernel's metal= gate already decides who may put the properties on the
 * service), but it is logged so a boot's intent is on record. */
static int
metal_level(void)
{
    char args[1024];
    size_t size = sizeof args;
    const char *at;

    if (sysctlbyname("kern.bootargs", args, &size, NULL, 0) != 0 || size == 0) {
        return 0;
    }
    if (size >= sizeof args) {
        size = sizeof args - 1;
    }
    args[size] = '\0';
    at = strstr(args, "metal=");
    if (at == NULL || (at != args && at[-1] != ' ')) {
        return 0;
    }
    return atoi(at + 6);
}

/* A standalone boot-arg flag, e.g. "camtl_gmem=1". metal_level() above reads the same buffer;
 * a substring match alone is not enough ("camtl_gmem=10" must not count), so both sides of the
 * word are checked. */
static bool
bootarg_flag(const char *flag)
{
    char args[1024];
    size_t size = sizeof args;
    const char *at;
    size_t len;

    if (sysctlbyname("kern.bootargs", args, &size, NULL, 0) != 0 || size == 0) {
        return false;
    }
    if (size >= sizeof args) {
        size = sizeof args - 1;
    }
    args[size] = '\0';
    len = strlen(flag);
    for (at = args; (at = strstr(at, flag)) != NULL; at += len) {
        if ((at == args || at[-1] == ' ') &&
            (at[len] == '\0' || at[len] == ' ' || at[len] == '\n')) {
            return true;
        }
    }
    return false;
}

/* The registry entry id of the accelerator service. The runtime stores it; it is part of the
 * device identity the frontend keeps. A read that fails is not fatal -- the id is 0 then. */
static uint64_t
registry_id(io_service_t port)
{
    uint64_t id = 0;

    if (IORegistryEntryGetRegistryEntryID(port, &id) != kIOReturnSuccess) {
        id = 0;
    }
    return id;
}

@implementation RedwoodMetalDevice

/*
 * METAL'S OWN REGISTRATION CONTRACT, part one: the class must conform to MTLDevice and to the
 * private MTLDeviceSPI. MTLAddDevice asserts both with conformsToProtocol:, and an assert that
 * fails does not return an error -- it aborts the process (measured: 88 crashes in 100 s when a
 * daemon was handed a device without it).
 *
 * Declared at runtime rather than in the @interface, for the reason the tree's earlier driver
 * recorded: MTLDeviceSPI is private and requires 337 instance methods, so writing the
 * conformance into source would mean copying 337 signatures nothing here implements. The only
 * thing the assertions read is conformsToProtocol:, and class_addProtocol states that truthfully
 * in one call. MTLDeviceSPI adopts MTLDevice, so adding it alone would satisfy both -- both are
 * added because the public one costs nothing and makes a reader's intent plain.
 *
 * Done in +load: the class arrives with the bundle, Metal.framework is already loaded by the
 * time anything asks it for a device, and +load runs before the discovery sends
 * -initWithAcceleratorPort:. The same two calls are repeated in the initialiser because +load is
 * per-image and a second load path must not depend on it having run.
 */
+ (void)load
{
    class_addProtocol(self, @protocol(MTLDevice));
    if (Protocol *spi = objc_getProtocol("MTLDeviceSPI")) {
        class_addProtocol(self, spi);
    }
}

- (id)initWithAcceleratorPort:(unsigned)port
{
    int level = metal_level();

    /* Super's init runs _MTLDevice's own setup; the official plug-in does the same and its
     * non-nil check comes before anything else. The object Metal actually gets is the frontend's
     * device, but this self must be a valid _MTLDevice for the registration path. */
    self = [super init];
    if (!self || port == 0) {
        NSLog(@"judyln-metal: no device or no accelerator port; nothing to drive");
        return nil;
    }

    /* The conformance again (see +load): idempotent, and the device Metal receives from this
     * method is the frontend's, whose own protocols the frontend installs. */
    class_addProtocol(object_getClass(self), @protocol(MTLDevice));
    if (Protocol *spi = objc_getProtocol("MTLDeviceSPI")) {
        class_addProtocol(object_getClass(self), spi);
    }
    /* Turnip must be present: no loader, no device. Access() rather than dlopen here -- the
     * frontend does the dlopen itself and reports its own refusal. */
    if (access(kTurnip, R_OK) != 0) {
        NSLog(@"judyln-metal: turnip not at %s; the bundle and the library must travel together",
              kTurnip);
        return nil;
    }

    /* Chapter 125. The old comment here said "a630 with no UCHE_GMEM_RANGE configuration" -- that
     * was never true: judyln_a630_hw_init.inc writes GMEM_RANGE_MIN=0x100000 / MAX=0x1fffff
     * (1 MiB) and judyln_gpu_parameter() reports GMEM_SIZE=1 MiB / BASE=0x100000 to match.
     *
     * The real reason for sysmem is chapter 67: a BGRA target with backing has to resolve linear,
     * and the gallium "BGRA->linear + global GMEM" experiment broke alpha and dropped 32 -> 16.5
     * fps. But that was freedreno/gallium and it forced GMEM onto EVERY attachment. Turnip has its
     * own use_sysmem_rendering() that chooses per attachment -- exactly the layering chapter 67
     * called the correct one (backed BGRA -> sysmem, transient/memoryless -> GMEM). A global
     * TU_DEBUG=sysmem pins the transient ones too, and Turnip's own choice has never been tried
     * separately on this port.
     *
     * camtl_gmem=1 leaves TU_DEBUG unset and lets Turnip decide. The default is unchanged. Taking
     * the boot-arg back out is the entire rollback -- no ramdisk rebuild, no re-flash. The log line
     * says which road this process took, so a klog can prove the switch was actually seen. */
    if (bootarg_flag("camtl_gmem=1")) {
        unsetenv("TU_DEBUG");
        NSLog(@"judyln-metal: TU_DEBUG unset (camtl_gmem=1); Turnip picks sysmem/GMEM per attachment");
    } else {
        setenv("TU_DEBUG", "sysmem", 1);
        NSLog(@"judyln-metal: TU_DEBUG=sysmem (default, chapter 67)");
    }

    /* Diagnoses, on for every process that gets this device -- and the one that matters is not this
     * port's own test tools any more, it is the window server. Three switches, all print-only:
     *
     *   NATIVE_METAL_WARNINGS  the runtime's own warnings (Rust: one line per kind, at most 400, each
     *                          with its id and severity). A degradation that draws nothing is
     *                          otherwise silent.
     *   NMB_LOG_STDERR         the frontend's problem notes. NBLOG keeps them for its status rows
     *                          either way, but a daemon's NSLog is not what a bring-up board reads;
     *                          with this set the notes land on stderr, which this port's klog takes.
     *   SHENG_LOG_GPU          the pipeline journal: every pipeline CoreAnimation asks for, made in
     *                          how long, or why not. This is the line that says what CoreAnimation
     *                          tripped over, without which the only evidence would be an abort
     *                          somewhere far away later.
     *
     * The frontend's per-frame trace (SHENG_DIAG) is deliberately NOT set: traceWanted() excludes
     * backboardd from it for the same reason, and a per-frame line in a log that is flushed to disk
     * every two seconds would cost frames. */
    setenv("NATIVE_METAL_WARNINGS", "1", 1);
    setenv("NMB_LOG_STDERR", "1", 1);
    setenv("SHENG_LOG_GPU", "1", 1);

    /* The runtime's cache: the first directory that exists (made if possible) and is writable.
     *
     * 0777 and a chmod, not 0700, and that is the whole of chapter 119's second finding: this
     * method runs in EVERY client that takes a device, and the one that matters is SpringBoard
     * (uid 501), not backboardd (uid 0). A directory made 0700 by the first root process to arrive
     * is one the runtime's cache cannot write an entry into, and the runtime says so in one line
     * and carries on without a cache -- "an entry of the shader cache directory
     * /private/var/tmp/m2v was not written". Without a cache, every boot translates every pipeline
     * from AIR again, which is how a window server spent 54 seconds compiling and had not drawn a
     * frame when chapter 119's watchdog killed it. The chmod is not redundant: /private/var
     * survives reboots, so a directory left 0700 by an earlier boot keeps the cache off for good. */
    const char *cache = NULL;
    for (size_t i = 0; i < kCachesCount; i++) {
        mkdir(kCaches[i], 0777);
        chmod(kCaches[i], 0777);
        if (access(kCaches[i], W_OK) == 0) {
            cache = kCaches[i];
            break;
        }
    }
    if (cache == NULL) {
        NSLog(@"judyln-metal: no writable shader-cache directory; the runtime will not open");
        return nil;
    }

    NSLog(@"judyln-metal: metal=%d, cache %s, registryID %#llx, turnip %s", level, cache,
          (unsigned long long)registry_id(port), kTurnip);

    /* Whether Turnip itself loads and exports the entry point, asked before the runtime opens a
     * device: a crash inside native_bridge_metal_open would otherwise be indistinguishable from
     * a Turnip that will not load, and the two have nothing in common. */
    {
        void *lib = dlopen(kTurnip, RTLD_NOW | RTLD_LOCAL);

        if (lib == NULL) {
            NSLog(@"judyln-metal: dlopen(%s) failed: %s", kTurnip, dlerror());
            return nil;
        }
        NSLog(@"judyln-metal: turnip loaded, vkGetInstanceProcAddr at %p",
              dlsym(lib, "vkGetInstanceProcAddr"));
    }

    NSLog(@"judyln-metal: calling native_bridge_metal_open");
    /* Wrapped in a pool for the same reason m2v_test wraps its call: the runtime's first act is
     * [NSMutableSet set], an autoreleased object, and -initWithAcceleratorPort: is reached through
     * objc_msgSend out of a plain C caller that owns no pool of its own. */
    __block id device = nil;
    @autoreleasepool {
        device = native_bridge_metal_open(kTurnip, cache, registry_id(port), missing_call);
    }
    NSLog(@"judyln-metal: native_bridge_metal_open returned %s",
          device != nil ? class_getName(object_getClass(device)) : "nil");
    if (device == nil) {
        NSLog(@"judyln-metal: the runtime refused to open a device");
        return nil;
    }
    return device;
}

@end
