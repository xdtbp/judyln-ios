# -*- coding: utf-8 -*-
"""
Round 21: the actual fix for the Metal colour blocks.

The user supplied H:/Hackios/起步文件 with the original iOS 16.5 IPSW and the
extracted system.apfs. From that image we exported:

  QuartzCore.framework/default.metallib          141 functions (thin MTLB)
  QuartzCore.framework/default.pipelinelib/functions   451 MTLB variants
  QuartzCore.framework/default.pipelinelib/pipelines.desc  1.59 MB

and generated out/ca-share/QuartzCore-default.metallib (866,877 B, 141 funcs,
the four uber shaders replaced by one specialised variant each), following
the official tools/ca-metallib.py recipe.

The official 11-04 plug-in (userland/src/HakiosMetalCA.m) compiles the variant
named by the pipeline's label -- hm_ca_load() + hm_bitcode_for(). Our
redwoodmetal.m compiled the unspecialised uber shader straight from
-[_MTLFunction bitcodeData], which is exactly why every draw produced one
constant colour.

This patch ports those two functions (renamed rwm_*, hm_print -> rw_print),
prefers /redwood/share/ca-share for functions/pipelines.desc with a fallback to
the system path, and wires the choice into
-newRenderPipelineStateWithDescriptor:error:. Rendering behaviour otherwise
unchanged; the round-20 diagnostics stay in place.

No ca_metallib= / inject.c change is needed for this step: CA already finds a
default.metallib in the image (backboardd never hit the assert), and the
variant is chosen at pipeline creation time from the library's own functions.
"""
import shutil

SRC = r"\\wsl.localhost\Hackios\root\dipper-xnu\work\hackios\userland\src\redwoodmetal.m"


def sub(text, old, new, label):
    n = text.count(old)
    assert n == 1, "%s: anchor appears %d times" % (label, n)
    print("  ok  %s" % label)
    return text.replace(old, new)


CODE = r'''
/* ---- CoreAnimation's specialised shader variants -------------------------------------------
 *
 * Ported from the 11-04 official plug-in (userland/src/HakiosMetalCA.m, hm_ca_load /
 * hm_bitcode_for). QuartzCore's uber shaders exist in the image only as 451 specialised
 * variants in default.pipelinelib/functions; pipelines.desc section 1 names them in the
 * order of that file and section 7 maps each draw label to its vertex/fragment labels.
 * Compiling the library's unspecialised uber shader instead produces a whole frame of one
 * colour -- the grey shapes of docs/reference/metal. This is the missing half.
 *
 * functions and pipelines.desc are also shipped in /redwood/share/ca-share, so the choice
 * works whether or not the phone's system partition still carries them; the system path is
 * the fallback, not the only source.
 */
#define RW_CA_SHARE "/redwood/share/ca-share"
#define RW_CA_PIPELINELIB "/System/Library/Frameworks/QuartzCore.framework/default.pipelinelib"

static NSData *rwm_ca_functions;
static NSMutableDictionary *rwm_ca_variants;   /* function label -> NSData of its AIR module */
static NSMutableDictionary *rwm_ca_pipelines;  /* draw label -> @[vertex label, fragment label] */
static NSMutableDictionary *rwm_ca_frag_vert;  /* fragment label -> its vertex label */

static NSString *
rwm_ca_file(NSString *name)
{
	NSString *share = [@RW_CA_SHARE stringByAppendingPathComponent:name];

	if ([[NSFileManager defaultManager] fileExistsAtPath:share]) {
		return share;
	}
	return [@RW_CA_PIPELINELIB stringByAppendingPathComponent:name];
}

/* memmem spelled out: the SDK's declaration is not needed for a four-byte needle. */
static const uint8_t *
rwm_memmem(const uint8_t *h, size_t n, const char *needle, size_t m)
{
	if (m == 0 || n < m) {
		return NULL;
	}
	for (size_t i = 0; i + m <= n; i++) {
		if (memcmp(h + i, needle, m) == 0) {
			return h + i;
		}
	}
	return NULL;
}

/* The one function's bitcode inside a single-function MTLB: the bitcode section at +0x48
 * plus the function's OFFT, MDSZ bytes long. */
static NSData *
rwm_ca_module(const uint8_t *lib, size_t size)
{
	uint64_t funcs, bc;
	uint32_t entry;

	if (size < 0x58 || memcmp(lib, "MTLB", 4) != 0) {
		return nil;
	}
	memcpy(&funcs, lib + 0x18, 8);
	memcpy(&bc, lib + 0x48, 8);
	if (funcs + 8 > size) {
		return nil;
	}
	memcpy(&entry, lib + funcs + 4, 4);
	for (uint64_t q = funcs + 8, end = funcs + 4 + entry, offt = ~0ull, mdsz = 0;
	     q + 6 <= end && q + 6 <= size;) {
		uint16_t len;

		if (memcmp(lib + q, "ENDT", 4) == 0) {
			break;
		}
		memcpy(&len, lib + q + 4, 2);
		if (memcmp(lib + q, "OFFT", 4) == 0 && len == 24 && q + 6 + 24 <= size) {
			memcpy(&offt, lib + q + 6 + 16, 8);
		} else if (memcmp(lib + q, "MDSZ", 4) == 0 && len == 8 && q + 6 + 8 <= size) {
			memcpy(&mdsz, lib + q + 6, 8);
		}
		q += 6 + len;
		if ((offt != ~0ull && mdsz != 0) && bc + offt + mdsz <= size) {
			return [NSData dataWithBytes:lib + bc + offt length:(NSUInteger)mdsz];
		}
	}
	return nil;
}

static void
rwm_ca_load(void)
{
	static dispatch_once_t once;

	dispatch_once(&once, ^{
		NSString *descPath = rwm_ca_file(@"pipelines.desc");
		NSString *fnPath = rwm_ca_file(@"functions");
		NSData *desc = [NSData dataWithContentsOfFile:descPath];
		const uint8_t *d = [desc bytes], *f;
		size_t dn = [desc length], fn, at = 0;
		uint32_t sections, off[16], n;
		NSMutableArray *labels = [NSMutableArray array];

		rwm_ca_functions = [[NSData alloc] initWithContentsOfFile:fnPath
							     options:NSDataReadingMappedIfSafe error:NULL];
		rwm_ca_variants = [[NSMutableDictionary alloc] init];
		rwm_ca_pipelines = [[NSMutableDictionary alloc] init];
		rwm_ca_frag_vert = [[NSMutableDictionary alloc] init];
		rw_print("CA variant: desc %s, functions %s\n",
		    [descPath UTF8String], [fnPath UTF8String]);
		if (desc == nil || rwm_ca_functions == nil || dn < 8) {
			rw_print("CA variant: no pipeline library here: no variants to choose from\n");
			return;
		}
		memcpy(&sections, d, 4);
		if (sections > 16 || 4 + 4 * sections > dn) {
			rw_print("CA variant: pipelines.desc has %u sections, refused\n", sections);
			return;
		}
		memcpy(off, d + 4, 4 * sections);
		/* section 1: the function labels, in the order of the functions file */
		if (sections > 7 && off[1] + 4 <= dn) {
			memcpy(&n, d + off[1], 4);
			for (uint32_t i = 0; i < n && off[1] + 8 + 4 * i <= dn; i++) {
				uint32_t r;

				memcpy(&r, d + off[1] + 4 + 4 * i, 4);
				if (off[1] + r + 16 < dn) {
					const char *label = (const char *)d + off[1] + r + 16;

					[labels addObject:[NSString stringWithUTF8String:
					    strnlen(label, dn - off[1] - r - 16) < 200 ? label : ""]];
				}
			}
		}
		/* the functions file: one single-function metallib after another, in that order */
		f = [rwm_ca_functions bytes];
		fn = [rwm_ca_functions length];
		for (NSUInteger i = 0; i < [labels count]; i++) {
			const uint8_t *m = at < fn ? rwm_memmem(f + at, fn - at, "MTLB", 4) : NULL;
			uint64_t total;
			NSData *module;

			if (m == NULL || (size_t)(m - f) + 0x18 > fn) {
				break;
			}
			memcpy(&total, m + 0x10, 8);
			if ((size_t)(m - f) + total > fn) {
				break;
			}
			if ((module = rwm_ca_module(m, (size_t)total)) != nil) {
				rwm_ca_variants[labels[i]] = module;
			}
			at = (size_t)(m - f) + (size_t)total;
		}
		/* section 7: each pipeline's label with its draw/vert/frag labels */
		if (sections > 8 && off[7] + 4 <= dn) {
			memcpy(&n, d + off[7], 4);
			for (uint32_t i = 0; i < n && off[7] + 8 + 4 * i <= dn; i++) {
				uint32_t r, next = i + 1 < n ? 0 : off[8] - off[7];
				NSString *draw = nil, *vert = nil, *frag = nil;

				memcpy(&r, d + off[7] + 4 + 4 * i, 4);
				if (i + 1 < n) {
					memcpy(&next, d + off[7] + 4 + 4 * (i + 1), 4);
				}
				for (uint32_t q = r; q + 24 < next && off[7] + q + 24 < dn; q++) {
					const char *s = (const char *)d + off[7] + q;

					if (strncmp(s, "com.apple.coreanimation.", 24) != 0) {
						continue;
					}
					NSString *label = [NSString stringWithUTF8String:s];
					if ([label hasPrefix:@"com.apple.coreanimation.draw."]) draw = label;
					else if ([label hasPrefix:@"com.apple.coreanimation.vert."]) vert = label;
					else if ([label hasPrefix:@"com.apple.coreanimation.frag."]) frag = label;
					q += (uint32_t)strlen(s);
				}
				if (draw != nil && vert != nil) {
					rwm_ca_pipelines[draw] = frag != nil ? @[vert, frag] : @[vert];
					if (frag != nil) rwm_ca_frag_vert[frag] = vert;
				}
			}
		}
		rw_print("CA variant: %lu labelled variants, %lu pipelines\n",
		    (unsigned long)[rwm_ca_variants count], (unsigned long)[rwm_ca_pipelines count]);
	});
}

/* The module to compile for FUNCTION of the pipeline labelled PIPELINE: its specialised
 * variant when CoreAnimation's labels name one, otherwise the function's own AIR. */
static NSData *
rwm_bitcode_for(id function, NSString *pipeline, BOOL vertex)
{
	static unsigned said;
	NSString *name = [function respondsToSelector:@selector(name)] ? [function name] : nil;
	NSString *label = nil, *chosen = nil;
	NSData *own = ((NSData *(*)(id, SEL))objc_msgSend)(function, sel_getUid("bitcodeData"));
	NSData *variant = nil;

	if (name == nil || ![name hasPrefix:@"fixed_"]) {
		return own;
	}
	rwm_ca_load();
	if ([function respondsToSelector:@selector(label)]) {
		label = [function label];
	}
	if (label != nil && (variant = rwm_ca_variants[label]) != nil) {
		chosen = label;
	} else if (pipeline != nil && rwm_ca_pipelines[pipeline] != nil) {
		NSArray *pair = rwm_ca_pipelines[pipeline];

		chosen = vertex ? pair[0] : ([pair count] > 1 ? pair[1] : nil);
		variant = chosen != nil ? rwm_ca_variants[chosen] : nil;
	} else if (pipeline != nil && [pipeline hasPrefix:@"com.apple.coreanimation.draw."]) {
		/* a pipeline made at run time: its fragment spec is after the first '_' */
		NSString *spec = [pipeline substringFromIndex:[@"com.apple.coreanimation.draw." length]];
		NSRange under = [spec rangeOfString:@"_"];
		NSString *frag = under.location != NSNotFound ?
			[@"com.apple.coreanimation.frag." stringByAppendingString:
			    [spec substringFromIndex:NSMaxRange(under)]] : nil;

		chosen = frag != nil ? (vertex ? rwm_ca_frag_vert[frag] : frag) : nil;
		variant = chosen != nil ? rwm_ca_variants[chosen] : nil;
	}
	if (said++ < 40) {
		rw_print("CA variant: %s (label %s, pipeline %s): %s%s\n",
		    name != nil ? [name UTF8String] : "(nil)",
		    label != nil ? [label UTF8String] : "none",
		    pipeline != nil ? [pipeline UTF8String] : "none",
		    variant != nil ? "the variant " : "no variant: its own module",
		    variant != nil && chosen != nil ? [chosen UTF8String] : "");
	}
	return variant != nil ? variant : own;
}
'''


def main():
    s = open(SRC, encoding="utf-8", newline="").read()
    shutil.copy(SRC, SRC + ".before-cavariant-fix")
    print("backup: redwoodmetal.m.before-cavariant-fix")

    old1 = """#include <sys/sysctl.h>
#include <unistd.h>"""
    new1 = """#include <sys/sysctl.h>
#include <unistd.h>
#include <dispatch/dispatch.h>"""
    s = sub(s, old1, new1, "dispatch/dispatch.h for dispatch_once")

    old2 = """static unsigned gMetalCommits;

/*
 * What the site's reference/metal calls the wall"""
    new2 = """static unsigned gMetalCommits;
""" + CODE + """
/*
 * What the site's reference/metal calls the wall"""
    s = sub(s, old2, new2, "port hm_ca_load / hm_bitcode_for")

    old3 = """\tNSData *fragment_air = ((NSData *(*)(id, SEL))objc_msgSend)(fragment, bitcode);
\tNSData *vertex_air = vertex != nil ?
\t    ((NSData *(*)(id, SEL))objc_msgSend)(vertex, bitcode) : nil;"""
    new3 = """\t/* Compile the specialised variant the pipeline's label names, not the
\t * unspecialised uber shader: this is the fix for whole-frame constant
\t * colour (the site's "grey shapes"). See rwm_bitcode_for(). */
\tNSString *rwm_pipeline_label = [descriptor label];
\tNSData *fragment_air = rwm_bitcode_for(fragment, rwm_pipeline_label, NO);
\tNSData *vertex_air = vertex != nil ?
\t    rwm_bitcode_for(vertex, rwm_pipeline_label, YES) : nil;"""
    s = sub(s, old3, new3, "wire variant selection into render pipeline creation")

    open(SRC, "w", encoding="utf-8", newline="").write(s)
    print("written:", SRC, len(s), "bytes")


if __name__ == "__main__":
    main()
