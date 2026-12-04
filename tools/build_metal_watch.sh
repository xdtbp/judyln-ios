#!/bin/bash
# Build metal_watch: the safety net for a metal=3 boot.
set -e
SDK=/root/dipper-xnu/local/theos/sdks/iPhoneOS16.5.sdk
clang -target arm64-apple-ios16.0 -isysroot "$SDK" -O1 -Wno-deprecated-declarations \
	-fuse-ld=/usr/bin/ld64.lld-18 -Wl,-arch,arm64 -Wl,-platform_version,ios,16.0,16.5 \
	-framework Foundation -framework IOKit -lobjc \
	/mnt/h/xxnnuu/tools/metal_watch.c -o /mnt/h/xxnnuu/out/metal_watch
ls -l /mnt/h/xxnnuu/out/metal_watch
