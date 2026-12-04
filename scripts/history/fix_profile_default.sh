#!/bin/bash
set -e
F=/root/dipper-xnu/work/hackios/userland/src/redwoodmetal.m
cp "$F" "$F.before-profile-default"
python3 - "$F" <<'PY'
import sys
p = sys.argv[1]
s = open(p, encoding='utf-8').read()

old = """	if (profile == (NSUInteger)-1) {
		char args[1024] = "";
		size_t size = sizeof(args) - 1;
		const char *at;

		profile = 0;
		if (sysctlbyname("kern.bootargs", args, &size, NULL, 0) == 0 &&
		    (at = strstr(args, "metal_profile=")) != NULL && (at == args || at[-1] == ' ')) {
			profile = (NSUInteger)strtoul(at + strlen("metal_profile="), NULL, 10);
		}"""

new = """	if (profile == (NSUInteger)-1) {
		char args[1024] = "";
		size_t size = sizeof(args) - 1;
		const char *at;

		/*
		 * One, not zero: MPSDevice::GetMPSDevice walks Apple8 down to Apple2 and never asks
		 * about Apple1, so a device that claims profile 0 cannot start SpringBoard at all
		 * (docs/metal.md 10.47). A sandboxed process may also be refused kern.bootargs, and
		 * then this number would silently fall back -- measured on 3 November: the early
		 * SpringBoard read profile 1 and lived, every relaunched one got 0 and aborted in
		 * MPSKernel. So the measured-good value is the default and metal_profile= overrides.
		 */
		profile = 1;
		if (sysctlbyname("kern.bootargs", args, &size, NULL, 0) == 0) {
			if ((at = strstr(args, "metal_profile=")) != NULL && (at == args || at[-1] == ' ')) {
				profile = (NSUInteger)strtoul(at + strlen("metal_profile="), NULL, 10);
			}
		} else {
			rw_print("kern.bootargs was refused this process; metal_profile stays at the default %lu\\n",
			    (unsigned long)profile);
		}"""

assert s.count(old) == 1, "锚点不唯一或未找到"
s = s.replace(old, new)
open(p, 'w', encoding='utf-8').write(s)
print("patched")
PY
echo "=== 编译 libredwoodmetal.dylib ==="
cd /root/dipper-xnu/work/hackios/userland
source ../xnu-env.sh
export THEOS=/root/dipper-xnu/local/theos
xnu-clang -arch arm64 -isysroot $THEOS/sdks/iPhoneOS16.5.sdk -O1 \
  -dynamiclib -install_name /redwood/lib/libredwoodmetal.dylib \
  -framework Foundation -framework IOKit -framework Metal -lobjc \
  -o obj/libredwoodmetal.dylib src/redwoodmetal.m src/redwooddrawable.m
echo "=== 编译 RedwoodMetal bundle ==="
xnu-clang -arch arm64 -isysroot $THEOS/sdks/iPhoneOS16.5.sdk -O1 \
  -bundle -framework Foundation -framework IOKit -framework Metal -lobjc \
  -o obj/RedwoodMetal src/redwoodmetal.m src/redwooddrawable.m
ls -la obj/libredwoodmetal.dylib obj/RedwoodMetal
echo "=== 装回 rootx ==="
R=/root/sda-boot/rootx
cp obj/libredwoodmetal.dylib $R/lib/
cp obj/RedwoodMetal $R/lib/RedwoodMetal.bundle/
echo "=== 重打包 ramdisk ==="
cd /root/dipper-xnu/work/hackios
python3 tools/apfs/mkapfs.py -z --plain fw -o /root/sda-boot/root-metal.apfs "redwood=$R" 2>&1 | tail -2
cp /root/sda-boot/root-metal.apfs /mnt/c/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out/root-metal.apfs
ls -la /root/sda-boot/root-metal.apfs
