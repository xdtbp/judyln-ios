#!/bin/bash
# Build metal_test for the iOS 16.5 userland (the tool Metal's own discovery is tried with).
set -e
SDK=/root/dipper-xnu/local/theos/sdks/iPhoneOS16.5.sdk
clang++ -target arm64-apple-ios16.0 -isysroot "$SDK" -O1 -fobjc-arc -Wno-deprecated-declarations \
	-fuse-ld=/usr/bin/ld64.lld-18 -Wl,-arch,arm64 -Wl,-platform_version,ios,16.0,16.5 \
	-framework Foundation -framework IOKit -framework Metal -framework IOSurface -lobjc \
	-x objective-c++ /mnt/h/xxnnuu/tools/metal_test.m -o /mnt/h/xxnnuu/out/metal_test
ls -l /mnt/h/xxnnuu/out/metal_test
