# -*- coding: utf-8 -*-
"""
Catch selectors QuartzCore sends without asking.

The plugin inherits Apple's private _MTL* classes. Every method that is neither in our
implementation nor in those classes raises NSInvalidArgumentException and SIGABRTs
backboardd. We have been fixing them one per boot (copyFromTexture:toTexture:,
generateMipmapsForTexture:, ...). Instead, give every RedwoodMetal* class a forwarding
fallback: name the missing selector once in the log and answer nil/zero.

respondsToSelector: is unaffected -- the runtime still walks the real method list, so
QuartzCore's capability probes keep their old answers; only a direct send is caught.
"""
import re
import shutil

P = '/root/dipper-xnu/work/hackios/userland/src/redwoodmetal.m'

src = open(P, encoding='utf-8').read()
shutil.copy(P, P + '.before-fallback')

GLOBALS = '''
/*
 * One list per process, so a boot prints each missing selector once instead of once per
 * crash/restart. Filled by -forwardInvocation: below.
 */
static SEL gMetalMissing[160];
static unsigned gMetalMissingCount;

'''

BLOCK = '''
/*
 * QuartzCore sends what it needs without a -respondsToSelector: probe (see the note above
 * -newTextureLayoutWithDescriptor:). An unanswered send used to terminate backboardd; name
 * it and answer nil/zero so one boot reveals the whole gap.
 */
- (NSMethodSignature *)methodSignatureForSelector:(SEL)sel
{
\tNSMethodSignature *sig = [super methodSignatureForSelector:sel];
\tif (sig != nil) {
\t\treturn sig;
\t}
\treturn [NSMethodSignature signatureWithObjCTypes:"@@:"];
}

- (void)forwardInvocation:(NSInvocation *)invocation
{
\tSEL sel = [invocation selector];
\tunsigned i;

\tfor (i = 0; i < gMetalMissingCount; i++) {
\t\tif (gMetalMissing[i] == sel) {
\t\t\tbreak;
\t\t}
\t}
\tif (i == gMetalMissingCount && gMetalMissingCount < 160) {
\t\tgMetalMissing[gMetalMissingCount++] = sel;
\t\tprintf("metal: unimplemented -[%s %s] was sent; answered with nil rather than terminating\\n",
\t\t    [NSStringFromClass([self class]) UTF8String],
\t\t    [NSStringFromSelector(sel) UTF8String]);
\t}
\tif ([[invocation methodSignature] methodReturnLength] != 0) {
\t\tid none = nil;
\t\t[invocation setReturnValue:&none];
\t}
}

'''

# globals right before the first @implementation
first = '@implementation RedwoodMetalBlitEncoder {'
assert src.count(first) == 1, 'first implementation anchor %d' % src.count(first)
src = src.replace(first, GLOBALS + first, 1)

lines = src.splitlines(keepends=True)
out = []
i = 0
count = 0
while i < len(lines):
    line = lines[i]
    m = re.match(r'@implementation (RedwoodMetal\w+)\s*(\{)?', line)
    if not m:
        out.append(line)
        i += 1
        continue
    out.append(line)
    i += 1
    if m.group(2):
        depth = 1
        while i < len(lines) and depth > 0:
            out.append(lines[i])
            depth += lines[i].count('{') - lines[i].count('}')
            i += 1
    out.append(BLOCK)
    count += 1

open(P, 'w', encoding='utf-8').write(''.join(out))
print('inserted forwarding fallback into %d classes' % count)
print('globals:', 'gMetalMissingCount' in open(P, encoding='utf-8').read())
