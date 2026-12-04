# -*- coding: utf-8 -*-
"""
Round 26 (part 2): userland hot-path cleanups + fix a misleading statistic.

1) metal_scan_enabled() does sysctlbyname("kern.bootargs") + strstr on every
   commit (twice, from -commit and metal_scan_register). Cache it.

2) The census counted (row/4)*height = 1152*2436 "pixels", but a row is
   1125 real pixels + 27 padding uint32. That padding is stale scratch data.
   In the 23:04 boot `65772 differ` is EXACTLY 27*2436 -- i.e. every differing
   pixel was a padding word, and all 2,740,500 effective pixels were the clear
   colour 00ffff00. Count real pixels only, indexed through the padded stride.

Everything else (variant selection, clear-once, candidate probing, scan
registration, census output) stays.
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
    shutil.copy(SRC, SRC + ".before-perf2")
    print("backup: redwoodmetal.m.before-perf2")

    old1 = """static int
metal_scan_enabled(void)
{
	char arguments[1024] = "";
	size_t size = sizeof(arguments) - 1;

	return sysctlbyname("kern.bootargs", arguments, &size, NULL, 0) == 0 &&
	       strstr(arguments, "metalscan=1") != NULL;
}"""
    new1 = """static int
metal_scan_enabled(void)
{
	static int enabled = -1;
	char arguments[1024] = "";
	size_t size = sizeof(arguments) - 1;

	if (enabled < 0) {
		/* boot-args never change during a boot; -commit calls this twice */
		enabled = (sysctlbyname("kern.bootargs", arguments, &size, NULL, 0) == 0 &&
		           strstr(arguments, "metalscan=1") != NULL) ? 1 : 0;
	}
	return enabled;
}"""
    s = sub(s, old1, new1, "cache the metalscan boot-arg lookup")

    old2 = """			size_t total = (size_t)(row / 4) * gMetalScanHeight;"""
    new2 = """			size_t per_row = row / 4;            /* padded uint32 per row */
			size_t total = (size_t)gMetalScanWidth * gMetalScanHeight;  /* real pixels only */"""
    s = sub(s, old2, new2, "census: count real pixels, not row padding")

    old3 = """				uint32_t v = all[i];

				if (v != 0) nonzero++;"""
    new3 = """				uint32_t v = all[(i / gMetalScanWidth) * per_row +
				                 (i % gMetalScanWidth)];

				if (v != 0) nonzero++;"""
    s = sub(s, old3, new3, "census: index through the padded stride")

    open(SRC, "w", encoding="utf-8", newline="").write(s)
    print("written:", SRC, len(s), "bytes")


if __name__ == "__main__":
    main()
