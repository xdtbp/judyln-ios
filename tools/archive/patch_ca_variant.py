# -*- coding: utf-8 -*-
"""
Round 20: measure the QuartzCore specialised-variant gap and make the next boot decisive.

Evidence from klog of payload c256c08e (2026-11-05 21:04, single clean boot):

  * "Metal failed to load pipeline library: Could not open pipeline cache file:
    .../QuartzCore.framework/default.pipelinelib/pipelines.Adreno7c+Gen3(...)"
  * targetDeviceInfo IS answered (the driver really does return a struct).
  * source pixels and the scan-surface read-back agree, but are whole-frame
    single colours (frame 1 00000000, frame 2 ffffff00, frame 3 00000000).
  * no draw is dropped, no pipeline is refused, no GPU draw fails.

Site docs/reference/metal says:

  "QuartzCore on this system has its uber shaders only as specialised variants
   inside default.pipelinelib, and no default.metallib at all."
  "tools/ca-metallib.py makes the default.metallib the window server asks for ...
   ca_metallib= names it at boot."
  "The plug-in picks the variant by the pipeline's label."
  "HakiosMetalCA also gives the metal2vulkan device its own opening of
   QuartzCore's pipeline library and a targetDeviceInfo: without them the
   pictures came out as grey shapes."

Our tree is the 11-01 snapshot: HakiosMetalCA.m, tools/ca-metallib.py,
hakios_metallib.c and inject.c's CONFIG_CA_METALLIB are all MISSING.  The
device has targetDeviceInfo but no pipeline-library opening, and no label-based
variant selection.  Metal currently falls back on whatever default.metallib the
image happens to contain.

This patch deliberately does NOT change rendering.  It adds five measurements:

  1. a load-time probe of QuartzCore.framework (default.metallib, the
     default.pipelinelib contents and the ca_metallib= boot argument);
  2. per-pipeline label + vertex/fragment function names + AIR byte counts
     (limited to 20 lines, the boot log has a flush budget);
  3. draw counters, recorded/dropped, printed per commit;
  4. a whole-frame census (non-zero pixels, pixels differing from the first,
     distinct values) instead of nine samples;
  5. a 16-point spread across the frame.

That distinguishes "the shader library really is wrong" from "the source really
is uniform", and gives the label list needed to implement variant selection.
"""

import shutil

SRC = r"\\wsl.localhost\Hackios\root\dipper-xnu\work\hackios\userland\src\redwoodmetal.m"


def sub(text, old, new, label):
    n = text.count(old)
    assert n == 1, "%s: anchor appears %d times" % (label, n)
    print("  ok  %s" % label)
    return text.replace(old, new)


def main():
    s = open(SRC, encoding="utf-8", newline="").read()
    shutil.copy(SRC, SRC + ".before-cavariant")
    print("backup: redwoodmetal.m.before-cavariant")

    # ---- 1) load-time probe + the counters ----------------------------------
    old1 = """\tfflush(stdout);
}

/*
 * Which copy of this driver is speaking"""
    new1 = """\tfflush(stdout);
}

/* Limited diagnostic output: a boot log drops lines when too many come at once. */
static unsigned gVariantPipelinePrints;
static unsigned gMetalDrawsRecorded;
static unsigned gMetalDrawsDropped;
static unsigned gMetalCommits;

/*
 * What the site's reference/metal calls the wall: QuartzCore on this system keeps
 * its uber shaders only as specialised variants inside default.pipelinelib and
 * has no default.metallib of its own. Whether this image has either, whether any
 * pipelines.<GPU> cache exists, and whether ca_metallib= names a replacement are
 * facts about the image rather than about this driver -- so they are said once at
 * load, before the first pipeline is made.
 */
static void
metal_variant_probe(void)
{
\tNSFileManager *fm = [NSFileManager defaultManager];
\tNSString *qc = @"/System/Library/Frameworks/QuartzCore.framework";
\tconst char *names[] = { "default.metallib", "default.pipelinelib",
\t    "default.pipelinelib/functions", "default.pipelinelib/pipelines.desc" };
\tchar arguments[1024] = "";
\tsize_t size = sizeof(arguments) - 1;
\tconst char *ca = NULL;

\tif (sysctlbyname("kern.bootargs", arguments, &size, NULL, 0) == 0) {
\t\targuments[size < sizeof(arguments) - 1 ? size : sizeof(arguments) - 1] = '\\0';
\t\tca = strstr(arguments, "ca_metallib=");
\t}
\trw_print("metal variant: ca_metallib boot-arg %s\\n",
\t    ca != NULL ? "PRESENT" : "absent");
\tfor (unsigned i = 0; i < sizeof(names) / sizeof(names[0]); i++) {
\t\tNSString *p = [qc stringByAppendingPathComponent:
\t\t    [NSString stringWithUTF8String:names[i]]];
\t\tBOOL directory = NO;
\t\tBOOL present = [fm fileExistsAtPath:p isDirectory:&directory];
\t\tunsigned long long bytes = 0;

\t\tif (present && !directory) {
\t\t\tNSDictionary *a = [fm attributesOfItemAtPath:p error:NULL];
\t\t\tbytes = [[a objectForKey:NSFileSize] unsignedLongLongValue];
\t\t}
\t\trw_print("metal variant: QuartzCore %s: %s%s (%llu bytes)\\n", names[i],
\t\t    present ? "present" : "MISSING", directory ? " [directory]" : "", bytes);
\t}
\t{
\t\tNSString *dir = [qc stringByAppendingPathComponent:@"default.pipelinelib"];
\t\tNSArray *items = [fm contentsOfDirectoryAtPath:dir error:NULL];

\t\trw_print("metal variant: default.pipelinelib holds %lu entries\\n",
\t\t    (unsigned long)(items != nil ? [items count] : 0));
\t\tfor (NSString *item in items) {
\t\t\tif ([item hasPrefix:@"pipelines."] || [item hasPrefix:@"functions"]) {
\t\t\t\trw_print("metal variant:   %s\\n", [item UTF8String]);
\t\t\t}
\t\t}
\t}
}

/*
 * Which copy of this driver is speaking"""
    s = sub(s, old1, new1, "load-time QuartzCore variant probe + counters")

    old2 = """\tsaid = true;
\tif (dladdr("""
    new2 = """\tsaid = true;
\tmetal_variant_probe();
\tif (dladdr("""
    s = sub(s, old2, new2, "call the probe once per process")

    # ---- 2) which shader actually went into each pipeline -------------------
    old3 = """\tid vertex = [descriptor vertexFunction];
\tid fragment = [descriptor fragmentFunction];
"""
    new3 = """\tid vertex = [descriptor vertexFunction];
\tid fragment = [descriptor fragmentFunction];

\t/* reference/metal: CoreAnimation's uber shaders exist only as specialised
\t * variants inside default.pipelinelib, and the plug-in picks one by the
\t * pipeline's label. Printing the label and both function names with their AIR
\t * sizes is what says whether this descriptor carries a real variant at all:
\t * one generic fragment module for every label would explain a frame of one
\t * colour with no refused pipeline and no dropped draw. */
\tif (gVariantPipelinePrints < 20) {
\t\tNSString *label = [descriptor label];
\t\tNSData *vair = (vertex != nil && [vertex respondsToSelector:bitcode]) ?
\t\t    ((NSData *(*)(id, SEL))objc_msgSend)(vertex, bitcode) : nil;
\t\tNSData *fair = (fragment != nil && [fragment respondsToSelector:bitcode]) ?
\t\t    ((NSData *(*)(id, SEL))objc_msgSend)(fragment, bitcode) : nil;

\t\tgVariantPipelinePrints++;
\t\trw_print("pipeline %u label %s | vertex %s AIR %lu | fragment %s AIR %lu "
\t\t    "| samples %lu\\n", gVariantPipelinePrints,
\t\t    label != nil && [label UTF8String] != NULL ? [label UTF8String] : "(none)",
\t\t    vertex != nil && [[vertex name] UTF8String] != NULL ?
\t\t        [[vertex name] UTF8String] : "(pass-through)",
\t\t    (unsigned long)(vair != nil ? [vair length] : 0),
\t\t    fragment != nil && [[fragment name] UTF8String] != NULL ?
\t\t        [[fragment name] UTF8String] : "(nil)",
\t\t    (unsigned long)(fair != nil ? [fair length] : 0),
\t\t    (unsigned long)[descriptor sampleCount]);
\t}
"""
    s = sub(s, old3, new3, "pipeline label / function / AIR diagnostic")

    # ---- 3) draw counters ---------------------------------------------------
    old4 = """\tif (_pipeline == nil || (_colorCount == 0 && _depth == nil)) {
\t\trw_print("this draw has %s and is dropped\\n","""
    new4 = """\tif (_pipeline == nil || (_colorCount == 0 && _depth == nil)) {
\t\tgMetalDrawsDropped++;
\t\trw_print("this draw has %s and is dropped\\n","""
    s = sub(s, old4, new4, "count dropped draws")

    old5 = """\twork->samplerCount = _fragmentSamplerCount;
\tfor (unsigned i = 0; i < _fragmentSamplerCount; i++) {
\t\twork->samplers[i] = _fragmentSamplers[i];
\t}
\t[_commandBuffer recordWork:work];"""
    new5 = """\twork->samplerCount = _fragmentSamplerCount;
\tfor (unsigned i = 0; i < _fragmentSamplerCount; i++) {
\t\twork->samplers[i] = _fragmentSamplers[i];
\t}
\tgMetalDrawsRecorded++;
\t[_commandBuffer recordWork:work];"""
    s = sub(s, old5, new5, "count recorded draws")

    old6 = """done:
\t/* The queue's slot goes back here and on every way out of this method, a failed draw"""
    new6 = """done:
\tgMetalCommits++;
\tif (gMetalCommits <= 3 || (gMetalCommits % 120) == 0) {
\t\trw_print("commit %u: %u draws recorded, %u dropped, %lu work items, status %d\\n",
\t\t    gMetalCommits, gMetalDrawsRecorded, gMetalDrawsDropped,
\t\t    (unsigned long)[_work count], (int)_status);
\t}
\t/* The queue's slot goes back here and on every way out of this method, a failed draw"""
    s = sub(s, old6, new6, "per-commit draw summary")

    # ---- 4/5) is the WHOLE frame really one colour? ------------------------
    old7 = """\t\t    gMetalFrameFromPass ? "pass colour 0" : "last imported drawable");
\t\t/* And what actually landed in the scan surface the DPU reads. */"""
    new7 = """\t\t    gMetalFrameFromPass ? "pass colour 0" : "last imported drawable");
\t\t/* Nine samples cannot say "the whole frame is one colour". Count it, and
\t\t * spread sixteen more over the picture: distinct values, non-zero pixels
\t\t * and pixels differing from the first. Only sampled frames pay for it. */
\t\t{
\t\t\tconst uint32_t *all = (const uint32_t *)scratch;
\t\t\tsize_t total = (size_t)(row / 4) * gMetalScanHeight;
\t\t\tsize_t nonzero = 0, differing = 0;
\t\t\tsize_t distinct_scan = total < 8192 ? total : 8192;
\t\t\tuint32_t base = all[0];
\t\t\tuint32_t seen[8];
\t\t\tunsigned seen_n = 0;

\t\t\tfor (size_t i = 0; i < total; i++) {
\t\t\t\tuint32_t v = all[i];

\t\t\t\tif (v != 0) nonzero++;
\t\t\t\tif (v != base) differing++;
\t\t\t\tif (i < distinct_scan && seen_n < 8) {
\t\t\t\t\tunsigned k;

\t\t\t\t\tfor (k = 0; k < seen_n; k++) {
\t\t\t\t\t\tif (seen[k] == v) break;
\t\t\t\t\t}
\t\t\t\t\tif (k == seen_n) seen[seen_n++] = v;
\t\t\t\t}
\t\t\t}
\t\t\tprintf("metal scan: frame %u census %zu/%zu nonzero, %zu differ from %08x, "
\t\t\t       "%u distinct in first %zu px:", (unsigned)gMetalScanBlits,
\t\t\t       nonzero, total, differing, base, seen_n, distinct_scan);
\t\t\tfor (unsigned k = 0; k < seen_n; k++) {
\t\t\t\tprintf(" %08x", seen[k]);
\t\t\t}
\t\t\tprintf("\\n");
\t\t\tfor (unsigned band = 0; band < 2; band++) {
\t\t\t\tprintf("metal scan: frame %u spread %u:",
\t\t\t\t    (unsigned)gMetalScanBlits, band);
\t\t\t\tfor (unsigned k = 0; k < 8; k++) {
\t\t\t\t\tsize_t y = (size_t)gMetalScanHeight * (k + 1) / 9;
\t\t\t\t\tconst uint32_t *r = (const uint32_t *)((char *)scratch + row * y);
\t\t\t\t\tsize_t x = band == 0 ? gMetalScanWidth / 4 :
\t\t\t\t\t    gMetalScanWidth * 3 / 4;

\t\t\t\t\tprintf(" %08x", r[x]);
\t\t\t\t}
\t\t\t\tprintf("\\n");
\t\t\t}
\t\t}
\t\t/* And what actually landed in the scan surface the DPU reads. */"""
    s = sub(s, old7, new7, "whole-frame census + 16-point spread")

    open(SRC, "w", encoding="utf-8", newline="").write(s)
    print("written:", SRC, len(s), "bytes")


if __name__ == "__main__":
    main()
