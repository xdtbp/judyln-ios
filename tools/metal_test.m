/*
 * metal_test -- everything that can be asked of the m2v Metal plug-in in ONE run.
 *
 * The point of this program is that a boot is expensive: the phone is reached through the boot
 * loader, so every question costs a power cycle. So it asks all of them in one process, records
 * each answer, and never stops early -- a failure in one stage is printed and the next stage runs
 * anyway. The summary goes out BEFORE the last, riskiest probe, so a crash there still leaves every
 * earlier answer in the log.
 *
 * The stages, in the order Metal itself would meet them:
 *
 *   1  the registry: does the accelerator service carry the two properties Metal reads?
 *   2  setProperties: the kernel gate (boot-arg metal=1, and only the three test tools may set it)
 *   3  the bundle Metal will open, read the way its discovery reads it
 *   4  MTLCreateSystemDefaultDevice() -- Metal's own discovery: bundle, principal class,
 *      -initWithAcceleratorPort: (our RedwoodMetalDevice, which opens m2v over Turnip), MTLAddDevice
 *   5  a capability sweep: which of the selectors CoreAnimation uses does the device answer
 *   6  a clear: the smallest complete frame
 *   7  a library from the embedded AIR module, and its function list
 *   8  a render pipeline and a triangle -- AIR -> SPIR-V -> Vulkan, and the pixel proves it ran
 *   9  a compute pipeline and a dispatch -- a second, independent shader path
 *  10  m2v's own counters (native_bridge_metal_status): passes, pipelines, draws, dispatches, blits
 *  11  (after the summary) a system .metallib, as a cross-check on the translator; it may crash
 *
 * Why not `newLibraryWithSource:`: this machine has no Metal shading-language compiler, so source
 * cannot become AIR here. AIR can, though: the m2v frontend carries an assembled module of its own
 * as a conformance fixture, and it holds exactly the three entry points this needs --
 * colored_vertex (positions and colours out of two buffers), colored_fragment (returns its input)
 * and scale_and_offset (dst[i] = scale * src[i] + i).
 *
 * Run: /redwood/bin/metal_test          (rc.jobs; the boot args need metal=1)
 */
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <objc/message.h>
#import <objc/runtime.h>
#include <CoreFoundation/CoreFoundation.h>
#include <IOSurface/IOSurfaceRef.h>
#include <IOKit/IOKitLib.h>
#include <dispatch/dispatch.h>
#include <dlfcn.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <dirent.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/ucontext.h>
#include <unistd.h>

/* The AIR module the m2v frontend itself carries as its fixture (7,536 bytes, assembled from
 * metal2vulkan-validation/fixtures/public/examples/runtime_examples.ll). Embedded rather than
 * shipped beside the binary: no extra file in the ramdisk. */
#include "runtime_examples_air.h"

/* The two names Metal reads off the accelerator service, and the bundle they point at. Macros, not
 * const arrays: CFSTR() concatenates its argument, so it only takes a literal. */
#define kPluginName     "RedwoodMetal"
#define kPluginClass    "RedwoodMetalDevice"
#define kBundlePath     "/System/Library/Extensions/RedwoodMetal.bundle"

/* The m2v frontend's own counter line, exported for the bridge's tests. dlsym'd out of the bundle
 * Metal loaded: it is the only way to see whether a command the API accepted actually reached
 * Vulkan. */
typedef size_t (*StatusFn)(char *, size_t);

/* Books the embedded AIR module through the frontend's own entry (defined with the stages; the
 * prototype is here because the library and draw stages come first in the file). */
static id<MTLLibrary> library_from_air(void);

/* ---- results -------------------------------------------------------------------------- */

static const char *gFailed[32];
static unsigned gFailedCount;
static unsigned gPassed, gSkipped;

#define PASS 1
#define FAIL 0
#define SKIP (-1)

static void
say(const char *fmt, ...)
{
    va_list ap;

    va_start(ap, fmt);
    vprintf(fmt, ap);
    va_end(ap);
    fflush(stdout);
}

static int
stage(const char *what, int ok, const char *detail)
{
    if (ok > 0) {
        gPassed++;
        say("metal_test: [ ok ] %s%s%s\n", what, detail != NULL ? " -- " : "",
            detail != NULL ? detail : "");
    } else if (ok == 0) {
        if (gFailedCount < sizeof gFailed / sizeof gFailed[0]) {
            gFailed[gFailedCount++] = what;
        }
        say("metal_test: [FAIL] %s%s%s\n", what, detail != NULL ? " -- " : "",
            detail != NULL ? detail : "");
    } else {
        gSkipped++;
        say("metal_test: [skip] %s%s%s\n", what, detail != NULL ? " -- " : "",
            detail != NULL ? detail : "");
    }
    return ok;
}

/* ---- crash reporting ------------------------------------------------------------------ */

static char gAltStack[64 * 1024];

static void
where(const char *what, uintptr_t addr)
{
    Dl_info info = {};

    if (addr != 0 && dladdr((void *)addr, &info) && info.dli_fname != NULL) {
        const char *slash = strrchr(info.dli_fname, '/');

        say("metal_test:   %s %p (%s + %#lx)\n", what, (void *)addr,
            slash != NULL ? slash + 1 : info.dli_fname,
            (unsigned long)(addr - (uintptr_t)info.dli_fbase));
    } else {
        say("metal_test:   %s %p\n", what, (void *)addr);
    }
}

/* An assertion inside Metal is abort(), and a crash here is information, not a dead end: the
 * addresses say which side of the border it happened on (Metal's own, the frontend's, Turnip's).
 * On a stack of its own so that a fault from an exhausted stack cannot take the handler with it. */
static void
crashed(int sig, siginfo_t *si, void *context)
{
    ucontext_t *uc = (ucontext_t *)context;

    say("metal_test: CRASH signal %d at address %p (the stage results so far are above)\n", sig,
        si != NULL ? si->si_addr : NULL);
    if (uc != NULL) {
        where("pc", (uintptr_t)uc->uc_mcontext->__ss.__pc);
        where("lr", (uintptr_t)uc->uc_mcontext->__ss.__lr);
    }
    _exit(128 + sig);
}

/* ---- stage 2's road into the kernel ---------------------------------------------------- */

/* IORegistryEntrySetCFProperties is marked unavailable on iOS in the SDK header, but the function
 * is there; the kernel side of it (IOService::setProperties) is what the metal= gate guards. Taken
 * through dlsym so the header's availability attribute is not in the way. */
typedef kern_return_t (*SetPropertiesFn)(io_registry_entry_t, CFTypeRef);

static SetPropertiesFn
set_properties(void)
{
    static SetPropertiesFn fn;

    if (fn == NULL) {
        fn = (SetPropertiesFn)dlsym(RTLD_DEFAULT, "IORegistryEntrySetCFProperties");
    }
    return fn;
}

/* ---- stages --------------------------------------------------------------------------- */

static int
stage_registry(io_service_t service)
{
    CFMutableDictionaryRef existing = NULL;
    bool hasName = false, hasClass = false;
    char detail[160];

    if (IORegistryEntryCreateCFProperties(service, &existing, kCFAllocatorDefault, 0) ==
            kIOReturnSuccess && existing != NULL) {
        hasName = CFDictionaryGetValue(existing, CFSTR("MetalPluginName")) != NULL;
        hasClass = CFDictionaryGetValue(existing, CFSTR("MetalPluginClassName")) != NULL;
        CFRelease(existing);
    }
    snprintf(detail, sizeof detail, "MetalPluginName %s, MetalPluginClassName %s (before this run)",
        hasName ? "set" : "absent", hasClass ? "set" : "absent");
    return stage("the registry, read without asking Metal", PASS, detail);
}

static int
stage_publish(io_service_t service)
{
    CFMutableDictionaryRef props = CFDictionaryCreateMutable(NULL, 0,
        &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
    kern_return_t kr;
    char detail[200];

    if (props == NULL) {
        return stage("setProperties on the accelerator", FAIL, "no dictionary");
    }
    if (set_properties() == NULL) {
        CFRelease(props);
        return stage("setProperties on the accelerator", FAIL,
            "IORegistryEntrySetCFProperties is not in this process");
    }
    CFDictionarySetValue(props, CFSTR("MetalPluginName"), CFSTR(kPluginName));
    CFDictionarySetValue(props, CFSTR("MetalPluginClassName"), CFSTR(kPluginClass));
    kr = set_properties()(service, props);
    CFRelease(props);

    snprintf(detail, sizeof detail, "%#x%s", kr,
        kr == kIOReturnSuccess ? " (the gate took it)"
                               : " (refused: the boot args need metal=1, or this process is not on "
                                 "the level's list)");
    return stage("setProperties on the accelerator", kr == kIOReturnSuccess ? PASS : FAIL, detail);
}

static int
stage_bundle(void)
{
    NSBundle *bundle = [NSBundle bundleWithPath:[NSString stringWithUTF8String:kBundlePath]];
    char detail[600];

    if (bundle == nil) {
        snprintf(detail, sizeof detail, "%s does not open: discovery would stop here", kBundlePath);
        return stage("the bundle Metal will open", FAIL, detail);
    }
    snprintf(detail, sizeof detail, "%s -> %s, principal class %s", kBundlePath,
        [[bundle executablePath] UTF8String],
        [bundle principalClass] != Nil ? class_getName([bundle principalClass]) : "nil");
    return stage("the bundle Metal will open", [bundle principalClass] != Nil ? PASS : FAIL, detail);
}

/* The sweep. CoreAnimation does not use a small corner of Metal, and every selector it sends that
 * the frontend cannot answer comes back through its `missing` hook, one crash at a time. Asking
 * first costs nothing and turns eight boots into one list of names. */
static void
stage_sweep(id<MTLDevice> device)
{
    static const char *const selectors[] = {
        "newCommandQueue", "newCommandQueueWithMaxCommandBufferCount:",
        "newBufferWithLength:options:", "newBufferWithBytes:length:options:",
        "newBufferWithBytesNoCopy:length:options:deallocator:",
        "newTextureWithDescriptor:", "newTextureWithDescriptor:iosurface:plane:",
        "newLibraryWithData:error:", "newLibraryWithFile:error:", "newLibraryWithURL:error:",
        "newLibraryWithSource:options:error:", "newDefaultLibrary",
        "newRenderPipelineStateWithDescriptor:error:",
        "newRenderPipelineStateWithDescriptor:options:reflection:error:",
        "newComputePipelineStateWithFunction:error:",
        "newDepthStencilStateWithDescriptor:", "newSamplerStateWithDescriptor:",
        "newSharedEvent", "newSharedEventWithHandle:", "newFence",
        "newHeapWithDescriptor:", "newBinaryArchiveWithDescriptor:error:",
        "newArgumentEncoderWithBufferBinding:",
        "supportsFamily:", "supportsFeatureSet:", "supportsTextureSampleCount:",
        "heapTextureSizeAndAlignWithDescriptor:", "heapBufferSizeAndAlignWithLength:options:",
        "minimumLinearTextureAlignmentForPixelFormat:",
        "newRenderPipelineStateWithTileDescriptor:options:reflection:error:",
        "newCounterSampleBufferWithDescriptor:error:",
        "getDefaultSamplePositions:count:",
    };
    unsigned yes = 0, no = 0;
    char missing[512];
    size_t at = 0;

    missing[0] = '\0';
    for (unsigned i = 0; i < sizeof selectors / sizeof selectors[0]; i++) {
        SEL sel = sel_getUid(selectors[i]);

        if ([device respondsToSelector:sel]) {
            yes++;
        } else {
            no++;
            if (at < sizeof missing - 2) {
                at += snprintf(missing + at, sizeof missing - at, "%s%s", at != 0 ? " " : "",
                    selectors[i]);
            }
        }
    }
    say("metal_test: [info] the device answers %u of %u selectors CoreAnimation uses\n", yes,
        yes + no);
    if (no != 0) {
        say("metal_test: [info] not answered: %s\n", missing);
    }
    /* Missing ones are not a failure of this run: the frontend logs each at the moment a client
     * sends it, and half of these are paths this port does not take. What they are is the list to
     * read before turning the window server loose at metal=3. */
    stage("the capability sweep ran", PASS, NULL);
}

static int
stage_clear(id<MTLDevice> device, id<MTLCommandQueue> queue)
{
    const NSUInteger side = 256;
    const NSUInteger bytes = side * side * 4;
    MTLTextureDescriptor *descriptor = [MTLTextureDescriptor
        texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                     width:side height:side mipmapped:NO];

    descriptor.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead;
    descriptor.storageMode = MTLStorageModePrivate;

    id<MTLTexture> target = [device newTextureWithDescriptor:descriptor];
    id<MTLBuffer> readback = [device newBufferWithLength:bytes options:MTLResourceStorageModeShared];

    if (target == nil || readback == nil) {
        return stage("a render pass that only clears", FAIL, "texture or readback buffer is nil");
    }
    MTLRenderPassDescriptor *pass = [MTLRenderPassDescriptor renderPassDescriptor];

    pass.colorAttachments[0].texture = target;
    pass.colorAttachments[0].loadAction = MTLLoadActionClear;
    pass.colorAttachments[0].storeAction = MTLStoreActionStore;
    pass.colorAttachments[0].clearColor = MTLClearColorMake(1.0, 0.5, 0.0, 1.0);   /* 0xffff8000 */

    id<MTLCommandBuffer> buffer = [queue commandBuffer];
    id<MTLRenderCommandEncoder> encoder = [buffer renderCommandEncoderWithDescriptor:pass];

    if (encoder == nil) {
        return stage("a render pass that only clears", FAIL, "no render encoder");
    }
    [encoder endEncoding];

    id<MTLBlitCommandEncoder> blit = [buffer blitCommandEncoder];

    [blit copyFromTexture:target sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0, 0, 0)
              sourceSize:MTLSizeMake(side, side, 1) toBuffer:readback destinationOffset:0
     destinationBytesPerRow:side * 4 destinationBytesPerImage:bytes];
    [blit endEncoding];
    [buffer commit];
    [buffer waitUntilCompleted];

    uint32_t *pixels = (uint32_t *)[readback contents];
    char detail[320];

    snprintf(detail, sizeof detail, "status %lu, error %s, pixels %#x/%#x, wanted %#x",
        (unsigned long)[buffer status],
        [buffer error] != nil ? [[[buffer error] description] UTF8String] : "none",
        pixels != NULL ? pixels[0] : 0, pixels != NULL ? pixels[side * side - 1] : 0, 0xffff8000u);
    return stage("a render pass that only clears",
        pixels != NULL && pixels[0] == 0xffff8000u && pixels[side * side - 1] == 0xffff8000u
            ? PASS : FAIL, detail);
}

static int
stage_library(id<MTLDevice> device, id<MTLLibrary> *out, id<MTLFunction> *vertex,
    id<MTLFunction> *fragment, id<MTLFunction> *kernel)
{
    /* Through the frontend's bare-AIR entry, not through newLibraryWithData:. The public entry takes
     * a metallib container and refuses a raw bitcode stream -- correctly, Metal refuses one too
     * (chapter 114), and three red lines per boot for a refusal that is already understood buys
     * nothing. What a system .metallib does through the public entry is stage=metallib's question,
     * and that one passes (AV1SW.metallib, eleven functions). */
    (void)device;
    id<MTLLibrary> library = library_from_air();
    char detail[600];

    if (library == nil) {
        snprintf(detail, sizeof detail,
            "the frontend's bare-AIR entry gave nil (is native_bridge_metal_library_with_air "
            "exported?)");
        return stage("a library from the embedded AIR", FAIL, detail);
    }
    NSArray<NSString *> *names = [library functionNames];
    char listed[400];
    size_t at = 0;

    listed[0] = '\0';
    for (NSString *name in names) {
        if (at >= sizeof listed - 2) {
            break;
        }
        at += snprintf(listed + at, sizeof listed - at, "%s%s", at != 0 ? " " : "",
            [name UTF8String]);
    }
    *out = library;
    *vertex = [library newFunctionWithName:@"colored_vertex"];
    *fragment = [library newFunctionWithName:@"colored_fragment"];
    *kernel = [library newFunctionWithName:@"scale_and_offset"];
    say("metal_test: [info] %lu functions: %s\n", (unsigned long)[names count], listed);
    snprintf(detail, sizeof detail, "colored_vertex %s, colored_fragment %s, scale_and_offset %s",
        *vertex != nil ? "found" : "MISSING", *fragment != nil ? "found" : "MISSING",
        *kernel != nil ? "found" : "MISSING");
    return stage("a library from the embedded AIR",
        *vertex != nil && *fragment != nil && *kernel != nil ? PASS : FAIL, detail);
}

static int
stage_draw(id<MTLDevice> device, id<MTLCommandQueue> queue, id<MTLFunction> vertex,
    id<MTLFunction> fragment)
{
    NSError *error = nil;
    MTLRenderPipelineDescriptor *descriptor = [MTLRenderPipelineDescriptor new];
    char detail[512];

    if (vertex == nil || fragment == nil) {
        return stage("a render pipeline and its triangle", SKIP, "the library gave no functions");
    }
    descriptor.vertexFunction = vertex;
    descriptor.fragmentFunction = fragment;
    descriptor.colorAttachments[0].pixelFormat = MTLPixelFormatBGRA8Unorm;

    id<MTLRenderPipelineState> pipeline =
        [device newRenderPipelineStateWithDescriptor:descriptor error:&error];

    if (pipeline == nil) {
        snprintf(detail, sizeof detail, "newRenderPipelineStateWithDescriptor: %s",
            error != nil ? [[error description] UTF8String] : "gave nil");
        return stage("a render pipeline and its triangle", FAIL, detail);
    }
    say("metal_test: [info] pipeline %s made from AIR (so the module became SPIR-V)\n",
        class_getName(object_getClass(pipeline)));

    /* three vertices that cover the whole target; one colour in all three, so the answer does not
     * depend on where a pixel landed */
    const float positions[3][2] = { { -1.0f, -1.0f }, { 3.0f, -1.0f }, { -1.0f, 3.0f } };
    const float colours[3][4] = { { 0.25f, 0.5f, 0.75f, 1.0f }, { 0.25f, 0.5f, 0.75f, 1.0f },
                                  { 0.25f, 0.5f, 0.75f, 1.0f } };
    const NSUInteger side = 64;
    const NSUInteger bytes = side * side * 4;
    MTLTextureDescriptor *texture = [MTLTextureDescriptor
        texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                     width:side height:side mipmapped:NO];

    texture.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead;
    texture.storageMode = MTLStorageModePrivate;

    id<MTLTexture> target = [device newTextureWithDescriptor:texture];
    id<MTLBuffer> where = [device newBufferWithLength:sizeof positions
                                              options:MTLResourceStorageModeShared];
    id<MTLBuffer> which = [device newBufferWithLength:sizeof colours
                                              options:MTLResourceStorageModeShared];
    id<MTLBuffer> readback = [device newBufferWithLength:bytes options:MTLResourceStorageModeShared];

    if (target == nil || where == nil || which == nil || readback == nil) {
        return stage("a render pipeline and its triangle", FAIL, "a resource came back nil");
    }
    memcpy([where contents], positions, sizeof positions);
    memcpy([which contents], colours, sizeof colours);

    MTLRenderPassDescriptor *pass = [MTLRenderPassDescriptor renderPassDescriptor];

    pass.colorAttachments[0].texture = target;
    pass.colorAttachments[0].loadAction = MTLLoadActionClear;
    pass.colorAttachments[0].storeAction = MTLStoreActionStore;
    pass.colorAttachments[0].clearColor = MTLClearColorMake(0.0, 0.0, 0.0, 1.0);   /* black */

    id<MTLCommandBuffer> buffer = [queue commandBuffer];
    id<MTLRenderCommandEncoder> encoder = [buffer renderCommandEncoderWithDescriptor:pass];

    if (encoder == nil) {
        return stage("a render pipeline and its triangle", FAIL, "no render encoder");
    }
    [encoder setRenderPipelineState:pipeline];
    [encoder setVertexBuffer:where offset:0 atIndex:0];
    [encoder setVertexBuffer:which offset:0 atIndex:1];
    [encoder drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    [encoder endEncoding];

    id<MTLBlitCommandEncoder> blit = [buffer blitCommandEncoder];

    [blit copyFromTexture:target sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0, 0, 0)
              sourceSize:MTLSizeMake(side, side, 1) toBuffer:readback destinationOffset:0
     destinationBytesPerRow:side * 4 destinationBytesPerImage:bytes];
    [blit endEncoding];
    [buffer commit];
    [buffer waitUntilCompleted];

    uint32_t *pixels = (uint32_t *)[readback contents];
    uint32_t first = pixels != NULL ? pixels[0] : 0;
    uint32_t middle = pixels != NULL ? pixels[(side / 2) * side + side / 2] : 0;

    /* 0.25, 0.5, 0.75, 1 in BGRA8 little-endian: B 0xbf, G 0x80, R 0x40, A 0xff. A pipeline that
     * compiled but never ran leaves the black of the clear (0xff000000) instead. */
    snprintf(detail, sizeof detail,
        "status %lu, error %s, pixel %#x (middle %#x), the fragment's colour is %#x",
        (unsigned long)[buffer status],
        [buffer error] != nil ? [[[buffer error] description] UTF8String] : "none", first, middle,
        0xff4080bfu);
    return stage("a render pipeline and its triangle",
        first == 0xff4080bfu && middle == 0xff4080bfu ? PASS : FAIL, detail);
}

static int
stage_compute(id<MTLDevice> device, id<MTLCommandQueue> queue, id<MTLFunction> kernel)
{
    NSError *error = nil;
    char detail[512];

    if (kernel == nil) {
        return stage("a compute pipeline and its dispatch", SKIP, "the library gave no kernel");
    }
    id<MTLComputePipelineState> pipeline =
        [device newComputePipelineStateWithFunction:kernel error:&error];

    if (pipeline == nil) {
        snprintf(detail, sizeof detail, "newComputePipelineStateWithFunction: %s",
            error != nil ? [[error description] UTF8String] : "gave nil");
        return stage("a compute pipeline and its dispatch", FAIL, detail);
    }

    /* scale_and_offset(dst[i] = scale * src[i] + float(i)): 64 words of 1.0 with scale 2 must come
     * back as 2, 3, 4, ... -- an answer copying cannot produce. */
    enum { kWords = 64 };
    const float scale = 2.0f;
    id<MTLBuffer> source = [device newBufferWithLength:kWords * sizeof(float)
                                               options:MTLResourceStorageModeShared];
    id<MTLBuffer> params = [device newBufferWithLength:sizeof(float)
                                               options:MTLResourceStorageModeShared];
    id<MTLBuffer> result = [device newBufferWithLength:kWords * sizeof(float)
                                               options:MTLResourceStorageModeShared];

    if (source == nil || params == nil || result == nil) {
        return stage("a compute pipeline and its dispatch", FAIL, "a buffer came back nil");
    }
    float *in = (float *)[source contents];
    float *out = (float *)[result contents];

    for (int i = 0; i < kWords; i++) {
        in[i] = 1.0f;
        out[i] = -1.0f;
    }
    *(float *)[params contents] = scale;

    id<MTLCommandBuffer> buffer = [queue commandBuffer];
    id<MTLComputeCommandEncoder> encoder = [buffer computeCommandEncoder];

    if (encoder == nil) {
        return stage("a compute pipeline and its dispatch", FAIL, "no compute encoder");
    }
    [encoder setComputePipelineState:pipeline];
    [encoder setBuffer:source offset:0 atIndex:0];
    [encoder setBuffer:result offset:0 atIndex:1];
    [encoder setBuffer:params offset:0 atIndex:2];
    [encoder dispatchThreadgroups:MTLSizeMake(1, 1, 1)
            threadsPerThreadgroup:MTLSizeMake(kWords, 1, 1)];
    [encoder endEncoding];
    [buffer commit];
    [buffer waitUntilCompleted];

    int wrong = 0;

    for (int i = 0; i < kWords; i++) {
        if (out[i] != scale + (float)i) {
            wrong++;
        }
    }
    snprintf(detail, sizeof detail,
        "status %lu, error %s, %d of %d words wrong (first %g wanted %g, last %g wanted %g)",
        (unsigned long)[buffer status],
        [buffer error] != nil ? [[[buffer error] description] UTF8String] : "none", wrong, kWords,
        out[0], scale, out[kWords - 1], scale + (float)(kWords - 1));
    return stage("a compute pipeline and its dispatch", wrong == 0 ? PASS : FAIL, detail);
}

/* The frontend's own entry for BARE AIR. `newLibraryWithData:` is Metal's public road and takes a
 * metallib container -- a raw bitcode stream is what the frontend's own source calls "bare AIR
 * bitcode (no metallib wrapper), which Metal itself refuses". So a raw .air can only be booked
 * through this exported function, which exists for the bridge's own fixtures and is exactly what a
 * test needs: it answers "does the translator and the driver take this shader" without first
 * having to build a container. Whether a real Apple metallib loads is a separate question, asked
 * by stage=metallib. */
typedef id (*AirLibraryFn)(const void *, unsigned long);

static id<MTLLibrary>
library_from_air(void)
{
    void *bundle = dlopen("/redwood/lib/RedwoodMetal.bundle/RedwoodMetal", RTLD_NOW | RTLD_NOLOAD);
    AirLibraryFn make = bundle != NULL
        ? (AirLibraryFn)dlsym(bundle, "native_bridge_metal_library_with_air") : NULL;

    if (make == NULL) {
        make = (AirLibraryFn)dlsym(RTLD_DEFAULT, "native_bridge_metal_library_with_air");
    }
    if (make == NULL) {
        return nil;
    }
    return make(kFixtureAir, kFixtureAirLength);
}

/* 10. A texture over an IOSurface, cleared by the GPU and read by the processor. This is the shape
 * of a CoreAnimation drawable, and it is the one stage that crosses the boundary that used to bite
 * this port (the cache, chapter 100): the GPU writes, the processor reads, and the answer has to
 * survive that. */
static IOSurfaceRef
make_surface(int width, int height)
{
    CFMutableDictionaryRef props = CFDictionaryCreateMutable(NULL, 0,
        &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
    int format = 'BGRA', perElement = 4;
    CFNumberRef n;
    IOSurfaceRef surface;

    if (props == NULL) {
        return NULL;
    }
    n = CFNumberCreate(NULL, kCFNumberIntType, &width);
    CFDictionarySetValue(props, kIOSurfaceWidth, n);
    CFRelease(n);
    n = CFNumberCreate(NULL, kCFNumberIntType, &height);
    CFDictionarySetValue(props, kIOSurfaceHeight, n);
    CFRelease(n);
    n = CFNumberCreate(NULL, kCFNumberIntType, &format);
    CFDictionarySetValue(props, kIOSurfacePixelFormat, n);
    CFRelease(n);
    n = CFNumberCreate(NULL, kCFNumberIntType, &perElement);
    CFDictionarySetValue(props, kIOSurfaceBytesPerElement, n);
    CFRelease(n);
    surface = IOSurfaceCreate(props);
    CFRelease(props);
    return surface;
}

static int
stage_iosurface(id<MTLDevice> device, id<MTLCommandQueue> queue)
{
    const int side = 64;
    char detail[400];

    if (![device respondsToSelector:@selector(newTextureWithDescriptor:iosurface:plane:)]) {
        return stage("a texture over an IOSurface", SKIP,
            "the device does not answer newTextureWithDescriptor:iosurface:plane:");
    }
    IOSurfaceRef surface = make_surface(side, side);

    if (surface == NULL) {
        return stage("a texture over an IOSurface", FAIL, "IOSurfaceCreate gave NULL");
    }
    MTLTextureDescriptor *descriptor = [MTLTextureDescriptor
        texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                     width:side height:side mipmapped:NO];

    descriptor.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead;
    descriptor.storageMode = MTLStorageModeShared;
    id<MTLTexture> texture = [device newTextureWithDescriptor:descriptor iosurface:surface plane:0];

    if (texture == nil) {
        CFRelease(surface);
        return stage("a texture over an IOSurface", FAIL,
            "newTextureWithDescriptor:iosurface:plane: gave nil");
    }
    MTLRenderPassDescriptor *pass = [MTLRenderPassDescriptor renderPassDescriptor];

    pass.colorAttachments[0].texture = texture;
    pass.colorAttachments[0].loadAction = MTLLoadActionClear;
    pass.colorAttachments[0].storeAction = MTLStoreActionStore;
    pass.colorAttachments[0].clearColor = MTLClearColorMake(1.0, 1.0, 1.0, 1.0);   /* white */

    id<MTLCommandBuffer> buffer = [queue commandBuffer];
    id<MTLRenderCommandEncoder> encoder = [buffer renderCommandEncoderWithDescriptor:pass];

    if (encoder == nil) {
        CFRelease(surface);
        return stage("a texture over an IOSurface", FAIL, "no render encoder");
    }
    [encoder endEncoding];
    [buffer commit];
    [buffer waitUntilCompleted];

    /* read it the way CoreAnimation hands a frame on: through the surface's own memory */
    IOSurfaceLock(surface, 0, NULL);
    uint32_t *base = (uint32_t *)IOSurfaceGetBaseAddress(surface);
    size_t rowBytes = IOSurfaceGetBytesPerRow(surface);
    uint32_t first = base != NULL ? base[0] : 0;
    uint32_t middle = base != NULL ? *(uint32_t *)((char *)base + 8 * rowBytes + 8 * 4) : 0;

    IOSurfaceUnlock(surface, 0, NULL);
    snprintf(detail, sizeof detail,
        "status %lu, %ux%u stride %zu, the GPU wrote %#x (middle %#x), wanted %#x",
        (unsigned long)[buffer status], (unsigned)IOSurfaceGetWidth(surface),
        (unsigned)IOSurfaceGetHeight(surface), rowBytes, first, middle, 0xffffffffu);
    CFRelease(surface);
    return stage("a texture over an IOSurface",
        first == 0xffffffffu && middle == 0xffffffffu ? PASS : FAIL, detail);
}

/* 11. A shared event, and a command buffer that signals it. UIKit's frame handling waits on these,
 * and the Siri orb prewarm on this port already failed once at
 * IOSurfaceSharedEventAddEventListener (e00002c7), so this stage says whether the object is there. */
static int
stage_event(id<MTLDevice> device, id<MTLCommandQueue> queue)
{
    char detail[400];

    if (![device respondsToSelector:@selector(newSharedEvent)]) {
        return stage("a shared event", SKIP, "the device does not answer newSharedEvent");
    }
    id<MTLSharedEvent> event = [device newSharedEvent];

    if (event == nil) {
        return stage("a shared event", FAIL, "newSharedEvent gave nil");
    }
    event.signaledValue = 42;
    if (event.signaledValue != 42) {
        snprintf(detail, sizeof detail, "signaledValue reads back %llu after writing 42",
            (unsigned long long)event.signaledValue);
        return stage("a shared event", FAIL, detail);
    }
    id<MTLCommandBuffer> buffer = [queue commandBuffer];

    if (![buffer respondsToSelector:@selector(encodeSignalEvent:value:)]) {
        return stage("a shared event", PASS,
            "the object holds its value; this build's command buffers cannot signal it");
    }
    [buffer encodeSignalEvent:event value:43];
    [buffer commit];
    [buffer waitUntilCompleted];
    snprintf(detail, sizeof detail, "signaledValue after a commit that signals 43: %llu",
        (unsigned long long)event.signaledValue);
    return stage("a shared event", event.signaledValue == 43 ? PASS : FAIL, detail);
}

/* 12. addCompletedHandler:. CoreAnimation paces itself on that callback; a driver that takes the
 * block and never runs it stalls the frame after the one that was measured. */
static int
stage_completed(id<MTLDevice> device, id<MTLCommandQueue> queue)
{
    __block int fired = 0;
    __block unsigned long seen = 0;
    id<MTLCommandBuffer> buffer = [queue commandBuffer];
    char detail[240];

    if (buffer == nil) {
        return stage("addCompletedHandler:", FAIL, "commandBuffer gave nil");
    }
    [buffer addCompletedHandler:^(id<MTLCommandBuffer> done) {
        fired++;
        seen = (unsigned long)[done status];
    }];
    [buffer commit];
    [buffer waitUntilCompleted];
    /* the handler may run just after the wait returns: give it a turn */
    for (int i = 0; i < 200 && fired == 0; i++) {
        usleep(1000);
    }
    snprintf(detail, sizeof detail, "the block ran %d time(s), status it saw %lu", fired, seen);
    return stage("addCompletedHandler:", fired == 1 ? PASS : FAIL, detail);
}

/* 13. A system .metallib through the public API. This is the road CoreAnimation takes: it brings its
 * own compiled libraries, and if the translator cannot take one of Apple's, no amount of working
 * AIR of ours helps. The file is found by reading the directory rather than by naming one, because
 * which metallibs a given system image carries is not something to guess at. */
static int
stage_metallib(id<MTLDevice> device)
{
    static const char *const places[] = {
        "/System/Library/VideoDecoders",
        "/System/Library/PrivateFrameworks/MetalTools.framework",
        "/System/Library/PrivateFrameworks/CoreImage.framework",
    };
    char chosen[512] = {};

    /* CoreAnimation's own library first. Its absence is what the window server asserts on when it
     * takes the Metal road (QuartzCore ogl-metal.mm:3308, fourteen aborts in one boot,
     * logs/135751-run.log), and it is why inject.c takes the device away again by default and only
     * leaves it with camtl=1. So "is it in the image, and does it load" is the question behind
     * camtl=1, and it is answered here. */
    {
        const char *quartz = "/System/Library/Frameworks/QuartzCore.framework/default.metallib";
        struct stat st = {};

        if (stat(quartz, &st) == 0) {
            snprintf(chosen, sizeof chosen, "%s", quartz);
            say("metal_test: [info] QuartzCore's default.metallib is in the image (%lld bytes)\n",
                (long long)st.st_size);
        } else {
            say("metal_test: [info] QuartzCore's default.metallib is MISSING (%s): CoreAnimation's "
                "Metal road asserts without it\n", quartz);
        }
        /* And the precompiled pipeline library beside it, which is a separate file and a separate
         * question: chapter 119's window server said "no pipeline library on this GPU:
         * default.pipelinelib" and then compiled every pipeline from AIR at first use, which is what
         * made its first frame take minutes. Worth knowing whether the file is in this image, or
         * whether it is there and unusable because it was compiled for Apple's GPU. */
        {
            static const char *const libs[] = {
                "/System/Library/Frameworks/QuartzCore.framework/default.pipelinelib",
                "/System/Library/PrivateFrameworks/CoreUI.framework/default.pipelinelib",
            };

            for (unsigned i = 0; i < sizeof libs / sizeof libs[0]; i++) {
                struct stat ls = {};

                if (stat(libs[i], &ls) == 0) {
                    say("metal_test: [info] %s is in the image (%lld bytes)\n", libs[i],
                        (long long)ls.st_size);
                } else {
                    say("metal_test: [info] %s is not in the image\n", libs[i]);
                }
            }
        }
    }
    for (unsigned i = 0; i < sizeof places / sizeof places[0] && chosen[0] == 0; i++) {
        DIR *dir = opendir(places[i]);
        struct dirent *entry;
        unsigned seen = 0;

        if (dir == NULL) {
            continue;
        }
        while ((entry = readdir(dir)) != NULL) {
            size_t length = strlen(entry->d_name);

            if (length < 10 || strcmp(entry->d_name + length - 9, ".metallib") != 0) {
                continue;
            }
            if (seen++ == 0) {
                snprintf(chosen, sizeof chosen, "%s/%s", places[i], entry->d_name);
            }
            if (seen <= 8) {
                say("metal_test: [info] %s/%s\n", places[i], entry->d_name);
            }
        }
        closedir(dir);
        say("metal_test: [info] %s: %u metallib file(s)\n", places[i], seen);
    }
    if (chosen[0] == 0) {
        return stage("a system metallib through newLibraryWithFile:", SKIP,
            "no .metallib in the directories this port knows about");
    }
    struct stat st = {};
    NSError *error = nil;

    stat(chosen, &st);
    id<MTLLibrary> other = [device newLibraryWithFile:[NSString stringWithUTF8String:chosen]
                                                error:&error];
    if (other == nil) {
        char detail[600];

        snprintf(detail, sizeof detail, "%s (%lld bytes) -> %s", chosen, (long long)st.st_size,
            error != nil ? [[error description] UTF8String] : "nil");
        return stage("a system metallib through newLibraryWithFile:", FAIL, detail);
    }
    NSArray<NSString *> *names = [other functionNames];
    char detail[400];

    snprintf(detail, sizeof detail, "%s (%lld bytes) -> %lu functions, first \"%s\"", chosen,
        (long long)st.st_size, (unsigned long)[names count],
        [names count] > 0 ? [[names objectAtIndexedSubscript:0] UTF8String] : "");
    return stage("a system metallib through newLibraryWithFile:", PASS, detail);
}

/* ---- what CoreAnimation actually asks -------------------------------------------------- */

/* One boolean, by selector name. Written this way because a third of these are iOS 13/14/15 APIs
 * and a compile-time message to each would need an availability dance per line; at run time a
 * selector that is not there is one line saying so, which is also the answer worth having. */
static void
ask_yes_no(id device, const char *name)
{
    SEL sel = sel_registerName(name);

    if (![device respondsToSelector:sel]) {
        say("metal_test: [info]   %-46s not answered\n", name);
        return;
    }
    BOOL answer = ((BOOL (*)(id, SEL))objc_msgSend)(device, sel);

    say("metal_test: [info]   %-46s %s\n", name, answer ? "yes" : "NO");
}

/* 14. The device's own description of itself. CoreAnimation reads this before it draws anything:
 * the feature set picks which of its shader variants it expects to work, the family picks the
 * capabilities it may use, and a working-set size of zero is the kind of answer that makes a caller
 * give up quietly instead of failing loudly. Nothing here allocates. */
static int
stage_features(id<MTLDevice> device)
{
    char detail[300];

    /* recommendedMaxWorkingSetSize is marked unavailable on iOS in the SDK header (it is a macOS
     * answer); asked by selector so that "the device does not have one" is a line rather than a
     * compile error, because what matters here is whether asking it makes trouble. */
    {
        SEL sel = sel_registerName("recommendedMaxWorkingSetSize");
        char working[80] = "not answered";

        if ([device respondsToSelector:sel]) {
            snprintf(working, sizeof working, "%llu",
                (unsigned long long)((unsigned long long (*)(id, SEL))objc_msgSend)(device, sel));
        }
        snprintf(detail, sizeof detail, "\"%s\", registryID %#llx, maxBufferLength %lu, "
            "working set %s", [[device name] UTF8String],
            (unsigned long long)device.registryID, (unsigned long)device.maxBufferLength, working);
    }
    say("metal_test: [info] the device describes itself: %s\n", detail);

    /* MTLFeatureSet, numbered as the header does (GPUFamily1 v1 is 0, and each family starts after
     * the previous family's four revisions). Passed as an integer so the deprecated enum does not
     * have to be spelled out. */
    {
        static const struct { const char *label; unsigned value; } sets[] = {
            { "GPUFamily1_v1", 0 },  { "GPUFamily1_v2", 1 },  { "GPUFamily1_v3", 2 },
            { "GPUFamily1_v4", 3 },  { "GPUFamily2_v1", 4 },  { "GPUFamily3_v1", 8 },
            { "GPUFamily4_v1", 12 }, { "GPUFamily4_v2", 13 }, { "GPUFamily5_v1", 14 },
            { "GPUFamily5_v2", 15 },
        };
        SEL sel = sel_registerName("supportsFeatureSet:");
        char answered[220] = {};

        for (unsigned i = 0; i < sizeof sets / sizeof sets[0]; i++) {
            BOOL yes = [device respondsToSelector:sel]
                ? ((BOOL (*)(id, SEL, NSUInteger))objc_msgSend)(device, sel, sets[i].value) : NO;

            if (yes) {
                size_t used = strlen(answered);

                snprintf(answered + used, sizeof answered - used, "%s%s", used ? " " : "",
                    sets[i].label);
            }
        }
        say("metal_test: [info]   feature sets answered yes: %s\n",
            answered[0] != 0 ? answered : "(none at all)");
    }
    /* MTLGPUFamily: 1001..1009 are Apple1..Apple9, 3001..3003 are Common1..3. */
    {
        static const struct { const char *label; long value; } families[] = {
            { "Apple4", 1004 }, { "Apple5", 1005 }, { "Apple6", 1006 }, { "Apple7", 1007 },
            { "Apple8", 1008 }, { "Apple9", 1009 }, { "Common1", 3001 }, { "Common2", 3002 },
            { "Common3", 3003 },
        };
        SEL sel = sel_registerName("supportsFamily:");
        char answered[220] = {};

        for (unsigned i = 0; i < sizeof families / sizeof families[0]; i++) {
            BOOL yes = [device respondsToSelector:sel]
                ? ((BOOL (*)(id, SEL, long))objc_msgSend)(device, sel, families[i].value) : NO;

            if (yes) {
                size_t used = strlen(answered);

                snprintf(answered + used, sizeof answered - used, "%s%s", used ? " " : "",
                    families[i].label);
            }
        }
        say("metal_test: [info]   families answered yes: %s\n",
            answered[0] != 0 ? answered : "(none at all)");
    }
    {
        static const char *const names[] = {
            "hasUnifiedMemory", "isHeadless", "isLowPower", "isRemovable",
            "supports32BitFloatFiltering", "supports32BitMSAA", "supportsBCTextureCompression",
            "supportsPullModelInterpolation", "supportsShaderBarycentricCoordinates",
            "supportsFunctionPointers", "supportsDynamicLibraries",
            "supportsRenderDynamicLibraries", "areProgrammableSamplePositionsSupported",
            "areRasterOrderGroupsSupported", "supportsVertexAmplificationCount:",
        };

        for (unsigned i = 0; i < sizeof names / sizeof names[0]; i++) {
            if (names[i][strlen(names[i]) - 1] == ':') {
                /* takes an argument; asked below with the number CoreAnimation would pass */
                continue;
            }
            ask_yes_no(device, names[i]);
        }
    }
    {
        static const struct { const char *sel; const char *label; } numbers[] = {
            { "argumentBuffersSupport", "argumentBuffersSupport" },
            { "readWriteTextureSupport", "readWriteTextureSupport" },
        };

        for (unsigned i = 0; i < sizeof numbers / sizeof numbers[0]; i++) {
            SEL sel = sel_registerName(numbers[i].sel);

            if (![device respondsToSelector:sel]) {
                say("metal_test: [info]   %-46s not answered\n", numbers[i].label);
                continue;
            }
            NSUInteger value = ((NSUInteger (*)(id, SEL))objc_msgSend)(device, sel);

            say("metal_test: [info]   %-46s %lu\n", numbers[i].label, (unsigned long)value);
        }
    }
    return stage("the device's own description", PASS, detail);
}

/* 15. CoreAnimation's own shader library, function by function. stage=metallib answers whether the
 * container loads; this asks the question one step further on: can a function inside it be booked
 * by name, and does the translator read its metadata (which is what says vertex, fragment or
 * kernel). That is the road CoreAnimation takes for every shader it draws with -- it brings its own
 * compiled library, it never compiles anything -- so a library that loads but whose functions
 * cannot be booked is the same as no library at all. */
static int
stage_metallib_functions(id<MTLDevice> device)
{
    const char *path = "/System/Library/Frameworks/QuartzCore.framework/default.metallib";
    struct stat st = {};
    NSError *error = nil;

    if (stat(path, &st) != 0) {
        return stage("CoreAnimation's own shader functions", SKIP,
            "default.metallib is not in this image (that is the 3308 assertion's input)");
    }
    id<MTLLibrary> library = [device newLibraryWithFile:[NSString stringWithUTF8String:path]
                                                  error:&error];

    if (library == nil) {
        char detail[600];

        snprintf(detail, sizeof detail, "%s: %s", path,
            error != nil ? [[error description] UTF8String] : "gave nil");
        return stage("CoreAnimation's own shader functions", FAIL, detail);
    }
    NSArray<NSString *> *names = [library functionNames];
    unsigned total = (unsigned)[names count];
    unsigned shown = total < 12 ? total : 12;
    char table[700] = {};
    unsigned booked = 0;

    for (unsigned i = 0; i < shown; i++) {
        NSString *name = [names objectAtIndexedSubscript:i];
        id function = [library newFunctionWithName:name];
        long type = -1;
        size_t used;

        if (function != nil) {
            booked++;
            SEL typeSel = sel_registerName("functionType");

            if ([function respondsToSelector:typeSel]) {
                type = (long)((NSUInteger (*)(id, SEL))objc_msgSend)(function, typeSel);
            }
        }
        used = strlen(table);
        snprintf(table + used, sizeof table - used, "%s%s:%ld", used != 0 ? " " : "",
            [name UTF8String], type);
    }
    say("metal_test: [info] %s (%lld bytes) -> %u functions, %u of the first %u booked by name\n",
        path, (long long)st.st_size, total, booked, shown);
    say("metal_test: [info]   name:functionType  %s\n", table);
    {
        char detail[400];

        snprintf(detail, sizeof detail, "%u of %u functions booked by name from CoreAnimation's own "
            "library (%s)", booked, shown, booked == shown ? "metadata readable"
                                                           : "some came back nil");
        return stage("CoreAnimation's own shader functions", booked == shown ? PASS : FAIL, detail);
    }
}

/* 16. Sampling a texture, with vertex constants and an index buffer. The clear and the flat triangle
 * before it never read a texture; a window is mostly textures on quads, and the road from a sampled
 * texture to a render target is a different one inside the translator (a combined image sampler in a
 * descriptor set) from the road a solid colour takes. If a window server's first frame came out
 * blank for want of a sampler, nothing before this stage would have shown it.
 *
 * sampled_fragment samples at position.xy * 0.125, and its position is `air.position` -- the
 * fragment's position in PIXELS, not the clip-space position this test first assumed (chapter 119:
 * the first run answered orange at (0,0) and blue in the middle, which is exactly what a 64-pixel
 * target asking a four-texel texture for 0..8 must answer). So on a full-target triangle the
 * coordinate runs over the whole texture and past its edge, and the two samples below are two
 * different texels rather than one: (0,0) -> 0.5 * 0.125 -> texel 0 (orange), the middle ->
 * 32.5 * 0.125 = 4.06 -> clamped to texel 3 (blue).
 *
 * Three answers, three failures, all different:
 *   both black          nothing was drawn
 *   both orange         the coordinate never varied: a constant sample, not a fetch
 *   orange then blue    the sampler read the texture with an interpolated coordinate, which is what
 *                       this stage is for
 */
static int
stage_sample(id<MTLDevice> device, id<MTLCommandQueue> queue)
{
    id<MTLLibrary> library = library_from_air();
    char detail[400];

    if (library == nil) {
        return stage("a sampled triangle", SKIP, "the air entry gave no library");
    }
    id<MTLFunction> vertex = [library newFunctionWithName:@"colored_vertex"];
    id<MTLFunction> fragment = [library newFunctionWithName:@"sampled_fragment"];

    if (vertex == nil || fragment == nil) {
        return stage("a sampled triangle", SKIP, "colored_vertex / sampled_fragment not in the module");
    }
    const unsigned side = 64, texelSide = 4;
    uint32_t texels[16];

    for (unsigned i = 0; i < 16; i++) {
        texels[i] = i == 0 ? 0xffff8000u : 0xffff0000u;      /* ARGB words: orange at (0,0) */
    }
    MTLTextureDescriptor *textureDescriptor = [MTLTextureDescriptor
        texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                     width:texelSide height:texelSide mipmapped:NO];

    textureDescriptor.usage = MTLTextureUsageShaderRead;
    textureDescriptor.storageMode = MTLStorageModeShared;
    id<MTLTexture> source = [device newTextureWithDescriptor:textureDescriptor];

    if (source == nil) {
        return stage("a sampled triangle", FAIL, "the texture to sample came back nil");
    }
    [source replaceRegion:MTLRegionMake2D(0, 0, texelSide, texelSide) mipmapLevel:0
               withBytes:texels bytesPerRow:texelSide * 4];

    MTLRenderPipelineDescriptor *descriptor = [MTLRenderPipelineDescriptor new];

    descriptor.vertexFunction = vertex;
    descriptor.fragmentFunction = fragment;
    descriptor.colorAttachments[0].pixelFormat = MTLPixelFormatBGRA8Unorm;
    NSError *error = nil;
    id<MTLRenderPipelineState> pipeline =
        [device newRenderPipelineStateWithDescriptor:descriptor error:&error];

    if (pipeline == nil) {
        snprintf(detail, sizeof detail, "a sampler in a pipeline: %s",
            error != nil ? [[error description] UTF8String] : "gave nil");
        return stage("a sampled triangle", FAIL, detail);
    }
    MTLTextureDescriptor *targetDescriptor = [MTLTextureDescriptor
        texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                     width:side height:side mipmapped:NO];

    targetDescriptor.usage = MTLTextureUsageRenderTarget;
    targetDescriptor.storageMode = MTLStorageModePrivate;
    id<MTLTexture> target = [device newTextureWithDescriptor:targetDescriptor];
    id<MTLBuffer> indices = [device newBufferWithLength:3 * sizeof(uint16_t)
                                               options:MTLResourceStorageModeShared];
    id<MTLBuffer> readback = [device newBufferWithLength:side * side * 4
                                                 options:MTLResourceStorageModeShared];

    if (target == nil || indices == nil || readback == nil) {
        return stage("a sampled triangle", FAIL, "a resource for the draw came back nil");
    }
    ((uint16_t *)[indices contents])[0] = 0;
    ((uint16_t *)[indices contents])[1] = 1;
    ((uint16_t *)[indices contents])[2] = 2;

    const float positions[3][2] = { { -1.0f, -1.0f }, { 3.0f, -1.0f }, { -1.0f, 3.0f } };
    const float colours[3][4] = { { 1.0f, 1.0f, 1.0f, 1.0f }, { 1.0f, 1.0f, 1.0f, 1.0f },
                                  { 1.0f, 1.0f, 1.0f, 1.0f } };
    MTLRenderPassDescriptor *pass = [MTLRenderPassDescriptor renderPassDescriptor];

    pass.colorAttachments[0].texture = target;
    pass.colorAttachments[0].loadAction = MTLLoadActionClear;
    pass.colorAttachments[0].storeAction = MTLStoreActionStore;
    pass.colorAttachments[0].clearColor = MTLClearColorMake(0.0, 0.0, 0.0, 1.0);

    id<MTLCommandBuffer> buffer = [queue commandBuffer];
    id<MTLRenderCommandEncoder> encoder = [buffer renderCommandEncoderWithDescriptor:pass];

    if (encoder == nil) {
        return stage("a sampled triangle", FAIL, "no encoder for the draw");
    }
    /* setVertexBytes for the colour buffer on purpose: CoreAnimation hands its transform and its
     * constants to a draw that way, and an encoder that takes the bytes and binds nothing is
     * invisible to every other stage here. */
    [encoder setRenderPipelineState:pipeline];
    [encoder setVertexBytes:positions length:sizeof positions atIndex:0];
    [encoder setVertexBytes:colours length:sizeof colours atIndex:1];
    [encoder setFragmentTexture:source atIndex:0];
    [encoder drawIndexedPrimitives:MTLPrimitiveTypeTriangle indexCount:3
                        indexType:MTLIndexTypeUInt16 indexBuffer:indices indexBufferOffset:0];
    [encoder endEncoding];
    id<MTLBlitCommandEncoder> blit = [buffer blitCommandEncoder];

    [blit copyFromTexture:target sourceSlice:0 sourceLevel:0
             sourceOrigin:MTLOriginMake(0, 0, 0) sourceSize:MTLSizeMake(side, side, 1)
                 toBuffer:readback destinationOffset:0
        destinationBytesPerRow:side * 4 destinationBytesPerImage:side * side * 4];
    [blit endEncoding];
    [buffer commit];
    [buffer waitUntilCompleted];

    uint32_t *pixels = (uint32_t *)[readback contents];
    uint32_t first = pixels[0], middle = pixels[(side / 2) * side + side / 2];

    snprintf(detail, sizeof detail,
        "status %lu, pixel %#x (middle %#x): texel 0 is %#x and the far texel %#x, so a sampler that "
        "follows the coordinate answers one then the other", (unsigned long)[buffer status], first,
        middle, 0xffff8000u, 0xffff0000u);
    return stage("a sampled triangle",
        first == 0xffff8000u && middle == 0xffff0000u ? PASS : FAIL, detail);
}

/* 17. A heap, and a buffer out of it. CoreAnimation's render targets and its vertex data come out of
 * MTLHeaps where the platform has them; a heap that answers and then hands back memory the GPU
 * cannot see fails on the frame after the one that was measured, which is the worst kind of failure
 * to find by looking at a log. */
static int
stage_heap(id<MTLDevice> device)
{
    SEL makeSel = sel_registerName("newHeapWithDescriptor:");

    if (![device respondsToSelector:makeSel]) {
        return stage("a heap and a buffer out of it", SKIP, "the device does not answer newHeapWithDescriptor:");
    }
    MTLHeapDescriptor *descriptor = [MTLHeapDescriptor new];

    descriptor.size = 1u << 20;
    descriptor.storageMode = MTLStorageModeShared;
    id<MTLHeap> heap = ((id (*)(id, SEL, id))objc_msgSend)(device, makeSel, descriptor);

    if (heap == nil) {
        return stage("a heap and a buffer out of it", FAIL, "newHeapWithDescriptor: gave nil");
    }
    id<MTLBuffer> buffer = [heap newBufferWithLength:4096 options:MTLResourceStorageModeShared];
    char detail[400];

    if (buffer == nil) {
        snprintf(detail, sizeof detail, "the heap is up (%lu of %lu bytes available) but no buffer "
            "came out of it", (unsigned long)[heap maxAvailableSizeWithAlignment:1], (unsigned long)[heap size]);
        return stage("a heap and a buffer out of it", FAIL, detail);
    }
    uint32_t *words = (uint32_t *)[buffer contents];

    /* A heap buffer that answers with a length and then hands back no address is the one failure
     * here that would look like a crash instead of a line: writing through a NULL pointer is a
     * SIGSEGV, and the stage would be reported as "killed by signal 11" with nothing else. */
    if (words == NULL) {
        snprintf(detail, sizeof detail, "the heap is up (%lu bytes) and the buffer answers %lu "
            "bytes, but its contents are NULL", (unsigned long)[heap size],
            (unsigned long)[buffer length]);
        return stage("a heap and a buffer out of it", FAIL, detail);
    }
    words[0] = 0xfeedface;
    words[1023] = 0x0badf00d;
    snprintf(detail, sizeof detail, "heap %lu bytes (%lu available), buffer %lu bytes, words %#x / %#x",
        (unsigned long)[heap size], (unsigned long)[heap maxAvailableSizeWithAlignment:1],
        (unsigned long)[buffer length], words[0], words[1023]);
    return stage("a heap and a buffer out of it",
        words[0] == 0xfeedface && words[1023] == 0x0badf00d ? PASS : FAIL, detail);
}

/* 18. The shader cache directory, tested the way the client that needs it would use it.
 *
 * The runtime refuses to open a device without a writable cache directory, and then, if the writes
 * fail later, says one line and carries on without a cache -- "an entry of the shader cache
 * directory /private/var/tmp/m2v was not written". Without a cache every boot translates every
 * pipeline from AIR again, and chapter 119's window server spent 54 seconds doing exactly that and
 * had not drawn a frame.
 *
 * The trap is the owner: this file's own plug-in made the directory 0700 in whatever process took a
 * device first, and the client that needs the cache most -- SpringBoard, uid 501 -- is not root. A
 * test that runs as root would pass on a directory no application can write, so this one drops to
 * 501 for the duration of each attempt (seteuid, restored afterwards: the real uid stays 0, so
 * switching back is always allowed). */
static int
stage_cache(void)
{
    static const char *const dirs[] = {
        "/private/var/tmp/m2v",
        "/var/mobile/Library/Caches/m2v",
        "/var/mobile/tmp/m2v",
        "/tmp/m2v",
    };
    char detail[700] = {};
    size_t used = 0;
    unsigned usable = 0;

    say("metal_test: [info] this process runs as uid %d, euid %d\n", (int)getuid(), (int)geteuid());
    for (unsigned i = 0; i < sizeof dirs / sizeof dirs[0]; i++) {
        struct stat st = {};
        char probe[300], entry[300];
        int saved = (int)geteuid();
        bool made = false, renamed = false;
        long entries = -1;
        int fd;

        /* how many pipeline translations this directory is already holding: the number that says
         * whether the cache has ever worked, and the one a later boot can compare against */
        if (DIR *dir = opendir(dirs[i])) {
            struct dirent *what;

            entries = 0;
            while ((what = readdir(dir)) != NULL) {
                if (what->d_name[0] != '.') {
                    entries++;
                }
            }
            closedir(dir);
        }
        snprintf(probe, sizeof probe, "%s/.judyln-probe-%d", dirs[i], (int)getpid());
        snprintf(entry, sizeof entry, "%s/.judyln-entry-%d", dirs[i], (int)getpid());

        /* The entry that the rename lands on, made as root first on purpose: the runtime's writes
         * are a temporary file renamed over an existing entry, and whether that rename is allowed
         * depends on the DIRECTORY's permission, not the file's. Testing only "create" would pass on
         * a directory that cannot take the write that matters. */
        fd = open(entry, O_CREAT | O_WRONLY | O_TRUNC, 0644);
        if (fd >= 0) {
            (void)write(fd, "y", 1);
            close(fd);
        }
        /* a client of the runtime, not root: 501 is the mobile user SpringBoard runs as */
        if (seteuid(501) == 0) {
            fd = open(probe, O_CREAT | O_WRONLY | O_TRUNC, 0644);
            if (fd >= 0) {
                made = write(fd, "x", 1) == 1;
                close(fd);
                renamed = rename(probe, entry) == 0;
                if (!renamed) {
                    unlink(probe);
                }
            }
            seteuid(saved);
        }
        unlink(entry);
        if (stat(dirs[i], &st) == 0) {
            say("metal_test: [info]   %-28s mode %04o owner %d, %ld entr%s: as 501, create %s, "
                "rename over an entry %s\n", dirs[i], (unsigned)(st.st_mode & 07777),
                (int)st.st_uid, entries, entries == 1 ? "y" : "ies", made ? "yes" : "NO",
                renamed ? "yes" : "NO");
        } else {
            say("metal_test: [info]   %-28s does not exist\n", dirs[i]);
        }
        if (made && renamed) {
            usable++;
        }
        snprintf(detail + used, sizeof detail - used, "%s%s:%ld/%s", used != 0 ? " " : "", dirs[i],
            entries, made && renamed ? "ok" : "no");
        used = strlen(detail);
    }
    return stage("a shader cache directory a client can write", usable > 0 ? PASS : FAIL, detail);
}

/* m2v's own counters. The API can say a command was committed while the runtime quietly dropped it;
 * these numbers are the runtime's. */
static void
stage_counters(void)
{
    void *bundle = dlopen("/redwood/lib/RedwoodMetal.bundle/RedwoodMetal", RTLD_NOW | RTLD_NOLOAD);
    StatusFn status = bundle != NULL ? (StatusFn)dlsym(bundle, "native_bridge_metal_status") : NULL;

    if (status == NULL) {
        status = (StatusFn)dlsym(RTLD_DEFAULT, "native_bridge_metal_status");
    }
    if (status == NULL) {
        say("metal_test: [info] native_bridge_metal_status is not reachable from here\n");
        return;
    }
    char line[512] = {};

    status(line, sizeof line);
    say("metal_test: [info] m2v counters: %s\n", line);
}

/* ---- main ----------------------------------------------------------------------------- */

int
main(int argc, char **argv)
{
    const char *stage_name = argc >= 2 && strncmp(argv[1], "stage=", 6) == 0 ? argv[1] + 6 : NULL;

    stack_t alt = { .ss_sp = gAltStack, .ss_size = sizeof gAltStack };
    struct sigaction sa = { .sa_sigaction = crashed, .sa_flags = SA_SIGINFO | SA_ONSTACK };

    sigaltstack(&alt, NULL);
    sigaction(SIGSEGV, &sa, NULL);
    sigaction(SIGBUS, &sa, NULL);
    sigaction(SIGILL, &sa, NULL);
    sigaction(SIGABRT, &sa, NULL);
    sigaction(SIGTRAP, &sa, NULL);
    setvbuf(stdout, NULL, _IONBF, 0);
    dup2(1, 2);

    /* Nothing may ask Metal anything before the properties are published: Metal builds its device
     * list once per process and keeps it, so an early MTLCreateSystemDefaultDevice() with nothing
     * published would leave this process with an empty list for good. */
    io_service_t service = IOServiceGetMatchingService(0, IOServiceMatching("IOAcceleratorES"));

    if (service == IO_OBJECT_NULL) {
        say("metal_test: FAIL -- no IOAcceleratorES service in the registry: nothing else can run\n");
        return 1;
    }
    say("metal_test: IOAcceleratorES %#x (name sgx)\n", service);
    stage_registry(service);
    if (stage_publish(service) != PASS) {
        say("metal_test: without those two properties Metal's discovery returns nil before it reads "
            "anything; the boot args need metal=1\n");
        return 1;
    }
    stage_bundle();

    say("metal_test: calling MTLCreateSystemDefaultDevice(), which is Metal's own discovery\n");
    id<MTLDevice> device = MTLCreateSystemDefaultDevice();

    if (stage("Metal's own discovery finds the plug-in", device != nil ? PASS : FAIL,
            device != nil ? [[device name] UTF8String]
                          : "no device: the bundle gave up nothing, or the driver refused") != PASS) {
        say("metal_test: everything after this needs the device, so the run ends here\n");
        return 1;
    }
    say("metal_test: [info] class %s, registryID %#llx, maxBufferLength %llu, "
        "maxThreadsPerThreadgroup %llux%llux%llu\n",
        class_getName(object_getClass(device)), (unsigned long long)[device registryID],
        (unsigned long long)[device maxBufferLength],
        (unsigned long long)[device maxThreadsPerThreadgroup].width,
        (unsigned long long)[device maxThreadsPerThreadgroup].height,
        (unsigned long long)[device maxThreadsPerThreadgroup].depth);

    id<MTLCommandQueue> queue = [device newCommandQueue];

    if (stage("a command queue", queue != nil ? PASS : FAIL,
            queue != nil ? class_getName(object_getClass(queue)) : "newCommandQueue gave nil") !=
        PASS) {
        return 1;
    }
    /* One stage per process, chosen by the argument rc.jobs passes. Each of these may abort the
     * process that runs it -- a Metal assertion is abort() -- and a separate process means that
     * costs one line in the log instead of every answer after it. The shell that runs rc.jobs
     * carries on either way, which is the whole reason the stages are cut this way instead of
     * being guarded by a signal handler that cannot survive an abort inside Metal's own code. */
    if (stage_name != NULL) {
        id<MTLLibrary> library = nil;
        id<MTLFunction> vertex = nil, fragment = nil, kernel = nil;
        int ok = SKIP;

        if (strcmp(stage_name, "clear") == 0) {
            ok = stage_clear(device, queue);
        } else if (strcmp(stage_name, "iosurface") == 0) {
            ok = stage_iosurface(device, queue);
        } else if (strcmp(stage_name, "event") == 0) {
            ok = stage_event(device, queue);
        } else if (strcmp(stage_name, "completed") == 0) {
            ok = stage_completed(device, queue);
        } else if (strcmp(stage_name, "metallib") == 0) {
            ok = stage_metallib(device);
        } else if (strcmp(stage_name, "features") == 0) {
            ok = stage_features(device);
        } else if (strcmp(stage_name, "functions") == 0) {
            ok = stage_metallib_functions(device);
        } else if (strcmp(stage_name, "sample") == 0) {
            ok = stage_sample(device, queue);
        } else if (strcmp(stage_name, "heap") == 0) {
            ok = stage_heap(device);
        } else if (strcmp(stage_name, "cache") == 0) {
            ok = stage_cache();
        } else if (strcmp(stage_name, "air") == 0) {
            id<MTLLibrary> fromAir = library_from_air();

            if (fromAir == nil) {
                ok = stage("a library booked from bare AIR", FAIL,
                    "native_bridge_metal_library_with_air gave nil (or is not exported)");
            } else {
                say("metal_test: [info] the air entry gave %lu functions: %s\n",
                    (unsigned long)[[fromAir functionNames] count],
                    [[[fromAir functionNames] componentsJoinedByString:@" "] UTF8String]);
                ok = stage_draw(device, queue, [fromAir newFunctionWithName:@"colored_vertex"],
                    [fromAir newFunctionWithName:@"colored_fragment"]);
                if (stage_compute(device, queue,
                        [fromAir newFunctionWithName:@"scale_and_offset"]) == FAIL) {
                    ok = FAIL;
                }
            }
        } else if (strcmp(stage_name, "library") == 0) {
            ok = stage_library(device, &library, &vertex, &fragment, &kernel);
        } else if (strcmp(stage_name, "draw") == 0) {
            ok = stage_library(device, &library, &vertex, &fragment, &kernel) == PASS
                ? stage_draw(device, queue, vertex, fragment) : SKIP;
        } else if (strcmp(stage_name, "compute") == 0) {
            ok = stage_library(device, &library, &vertex, &fragment, &kernel) == PASS
                ? stage_compute(device, queue, kernel) : SKIP;
        } else {
            say("metal_test: [info] no stage called \"%s\"\n", stage_name);
            return 2;
        }
        stage_counters();
        return ok == FAIL ? 1 : 0;
    }

    /* No argument: the ground that is known to be safe, plus the instructions for the rest. The
     * stages themselves are separate processes (rc.jobs runs them one line each), so this mode says
     * what to look for rather than pretending to total up answers it did not collect. */
    stage_sweep(device);
    stage_counters();
    say("metal_test: this run asked only the safe questions: the registry, the gate, the bundle, "
        "discovery and the selector sweep.\n");
    say("metal_test: the stages that can abort are run one per process, by rc.jobs:\n");
    say("metal_test:   stage=clear stage=features stage=library stage=air stage=metallib "
        "stage=functions stage=draw stage=compute stage=sample stage=heap stage=cache stage=iosurface "
        "stage=event stage=completed\n");
    say("metal_test: their [ ok ] / [FAIL] lines are the answer; a crash costs one line, not the "
        "run.\n");
    return gFailedCount == 0 ? 0 : 1;

    /* Last, and after the summary: a module that comes from the system instead of from us. It is
     * here to tell "the translator cannot take our AIR" apart from "the translator cannot take AIR
     * at all", and it is last because a crash inside it must not take the answers above with it.
     *
     * The module is found by reading the directory rather than by naming a file: which metallibs a
     * given system image carries is not something to guess at, and a stat() of a path that is not
     * there would cost this run the one answer it was sent to get. */
    {
        static const char *const places[] = {
            "/System/Library/VideoDecoders",
            "/System/Library/PrivateFrameworks/MetalTools.framework",
        };
        char chosen[512] = {};

        for (unsigned i = 0; i < sizeof places / sizeof places[0] && chosen[0] == 0; i++) {
            DIR *dir = opendir(places[i]);
            struct dirent *entry;
            unsigned seen = 0;

            if (dir == NULL) {
                continue;
            }
            while ((entry = readdir(dir)) != NULL) {
                size_t length = strlen(entry->d_name);

                if (length < 10 || strcmp(entry->d_name + length - 9, ".metallib") != 0) {
                    continue;
                }
                if (seen++ == 0) {
                    snprintf(chosen, sizeof chosen, "%s/%s", places[i], entry->d_name);
                }
                if (seen <= 6) {
                    say("metal_test: [info] %s/%s\n", places[i], entry->d_name);
                }
            }
            closedir(dir);
            say("metal_test: [info] %s: %u metallib file(s)\n", places[i], seen);
        }
        if (chosen[0] == 0) {
            say("metal_test: [info] no system metallib found; no cross-check available\n");
        } else {
            struct stat st = {};
            NSError *error = nil;
            id<MTLLibrary> other = [device newLibraryWithFile:[NSString stringWithUTF8String:chosen]
                                                        error:&error];

            stat(chosen, &st);
            if (other != nil) {
                say("metal_test: [info] %s (%lld bytes) -> a library with %lu functions: the "
                    "translator takes AIR that is not ours\n", chosen, (long long)st.st_size,
                    (unsigned long)[[other functionNames] count]);
            } else {
                say("metal_test: [info] %s (%lld bytes) -> nil: %s\n", chosen,
                    (long long)st.st_size,
                    error != nil ? [[error description] UTF8String] : "(no error given)");
            }
        }
    }
    return gFailedCount == 0 ? 0 : 1;
}
