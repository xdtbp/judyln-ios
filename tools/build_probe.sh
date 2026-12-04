#!/bin/bash
# Build the Metal plug-in probe for the iOS 16.5 userland and drop it where the packer looks.
set -e
SDK=/root/dipper-xnu/local/theos/sdks/iPhoneOS16.5.sdk
cd /root/judyln-work/metal-ca
clang++ -target arm64-apple-ios16.0 -isysroot "$SDK" -O1 -fobjc-arc -Wno-deprecated-declarations \
	-fuse-ld=/usr/bin/ld64.lld-18 -Wl,-arch,arm64 -Wl,-platform_version,ios,16.0,16.5 \
	-framework Foundation -framework IOKit -framework Metal -lobjc \
	m2v_ca_probe.mm -o /mnt/h/xxnnuu/out/m2v_ca_probe 2>&1 | grep -v 'nested designators\|sa_sigaction\|warning generated\|ios_version_min\|^ *[0-9]* |\|^ *|\|^\s*\^' || true
ls -l /mnt/h/xxnnuu/out/m2v_ca_probe
llvm-objdump --macho --private-headers /mnt/h/xxnnuu/out/m2v_ca_probe >/dev/null && echo "macho ok"
