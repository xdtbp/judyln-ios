#!/bin/bash
set -e
F=/root/dipper-xnu/work/hackios/userland/src/redwoodmetal.m
cp "$F" "$F.before-zero-guard"
python3 - "$F" <<'PY'
import sys
p = sys.argv[1]
s = open(p, encoding='utf-8').read()

old = """		profile = 1;
		if (sysctlbyname("kern.bootargs", args, &size, NULL, 0) == 0) {
			if ((at = strstr(args, "metal_profile=")) != NULL && (at == args || at[-1] == ' ')) {
				profile = (NSUInteger)strtoul(at + strlen("metal_profile="), NULL, 10);
			}
		} else {"""

new = """		profile = 1;
		if (sysctlbyname("kern.bootargs", args, &size, NULL, 0) == 0) {
			if ((at = strstr(args, "metal_profile=")) != NULL && (at == args || at[-1] == ' ')) {
				NSUInteger v = (NSUInteger)strtoul(at + strlen("metal_profile="), NULL, 10);

				/*
				 * A boot-args string that ends AT the '=' parses to zero: measured on
				 * 3 November, the sandboxed relaunches of SpringBoard read 332 bytes of a
				 * 333-byte line, exactly cutting the value off, and every one of them then
				 * claimed Apple1 and aborted in MPSKernel. Zero is never what this port
				 * wants, so a zero here means the argument was cut and is not used.
				 */
				if (v != 0) {
					profile = v;
				}
			}
		} else {"""
assert s.count(old) == 1
s = s.replace(old, new)

old2 = """		rw_print("feature profile %lu, which is what Metal reads this device's \""""
new2 = """		rw_print("feature profile %lu (bootargs %zu bytes), which is what Metal reads this device's \""""
assert s.count(old2) == 1
s = s.replace(old2, new2)

old3 = """		         "alone, 1 adds Apple2, which is the lowest rung MPS asks about)\\n",
		         (unsigned long)profile);"""
new3 = """		         "alone, 1 adds Apple2, which is the lowest rung MPS asks about)\\n",
		         (unsigned long)profile, (size_t)size);"""
assert s.count(old3) == 1
s = s.replace(old3, new3)
open(p, 'w', encoding='utf-8').write(s)
print("patched")
PY
cd /root/dipper-xnu/work/hackios/userland
source ../xnu-env.sh
export THEOS=/root/dipper-xnu/local/theos
xnu-clang -arch arm64 -isysroot $THEOS/sdks/iPhoneOS16.5.sdk -O1 \
  -dynamiclib -install_name /redwood/lib/libredwoodmetal.dylib \
  -framework Foundation -framework IOKit -framework Metal -lobjc \
  -o obj/libredwoodmetal.dylib src/redwoodmetal.m src/redwooddrawable.m
xnu-clang -arch arm64 -isysroot $THEOS/sdks/iPhoneOS16.5.sdk -O1 \
  -bundle -framework Foundation -framework IOKit -framework Metal -lobjc \
  -o obj/RedwoodMetal src/redwoodmetal.m src/redwooddrawable.m
ls -la obj/libredwoodmetal.dylib obj/RedwoodMetal
R=/root/sda-boot/rootx
cp obj/libredwoodmetal.dylib $R/lib/
cp obj/RedwoodMetal $R/lib/RedwoodMetal.bundle/
printf 'zero-guard-1\nbuilt %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$R/etc/metal_build"
cat "$R/etc/metal_build"
cd /root/dipper-xnu/work/hackios
python3 tools/apfs/mkapfs.py -z --plain fw -o /root/sda-boot/root-metal.apfs "redwood=$R" 2>&1 | tail -2
cp /root/sda-boot/root-metal.apfs /mnt/c/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out/root-metal.apfs
sha256sum /root/sda-boot/root-metal.apfs
