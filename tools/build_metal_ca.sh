#!/bin/bash
# Build the Metal plug-in bundle. The official HakiosMetalCA.m has 130 hard references to
# judyln_metal_* and its backend repository is gone (chapter 101), so this is the whole of the
# plug-in: a discovery shim that hands Metal the frontend's own device.
#
# The link is where this either works or does not: default ld64 behaviour is NOUNDEFS, so a
# reference to anything the frontend does not export fails here rather than at run time inside
# the window server.
set -e
SDK=/root/dipper-xnu/local/theos/sdks/iPhoneOS16.5.sdk
OUT=/mnt/h/xxnnuu/out
cd /root/judyln-work/metal-ca

clang++ -target arm64-apple-ios16.0 -isysroot "$SDK" -O1 -fobjc-arc -Wno-deprecated-declarations \
	-fuse-ld=/usr/bin/ld64.lld-18 -Wl,-arch,arm64 -Wl,-platform_version,ios,16.0,16.5 \
	-framework Foundation -framework IOKit -framework Metal -framework IOSurface \
	-framework CoreFoundation \
	-bundle judyln_metal_ca.mm "$OUT/m2v/frontend.o" "$OUT/m2v/libadreno_metal_bridge.a" \
	-lc++ -lobjc -o RedwoodMetal

ls -l RedwoodMetal
echo "--- the checks that mattered in chapter 102 ---"
llvm-nm-20 -m RedwoodMetal 2>/dev/null | grep -c 'judyln_metal_' | sed 's/^/judyln_metal_* residuals: /'
llvm-nm-20 -gU RedwoodMetal 2>/dev/null | grep -E 'native_bridge_metal_open|native_bridge_metal_library_with_air' | sed 's/^/exported: /'
llvm-nm-20 -m RedwoodMetal 2>/dev/null | grep -E '_OBJC_CLASS_\$_RedwoodMetalDevice|_OBJC_CLASS_\$__MTLDevice' | sed 's/^/class: /'
echo "--- the three switches, present as literals ---"
strings RedwoodMetal | grep -E 'NATIVE_METAL_WARNINGS|NMB_LOG_STDERR|SHENG_LOG_GPU' | sed 's/^/switch: /'
