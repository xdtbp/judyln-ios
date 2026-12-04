#!/bin/bash
# Build libredwood-gl.dylib against the new Mesa (A8B8G8R8 import) and the new eagl.c
# (alpha-first surfaces shared, frame_end's wait broken down).
set -e
cd /root/dipper-xnu/work/hackios/userland
export THEOS=/root/dipper-xnu/local/theos
source ../xnu-env.sh
M=../xnu-deps/build/mesa/out
DYN="xnu-clang -arch arm64 -isysroot ${THEOS}/sdks/iPhoneOS16.5.sdk -O1"

./mkeagl.py src/eagl_slots.txt $M/gl.xml $M/exported-gl.txt src/eagl.c > obj/eagl_gen.h
$DYN -dynamiclib -install_name /redwood/lib/libredwood-gl.dylib -Iobj -framework CoreFoundation \
	-framework IOKit -framework IOSurface -lobjc $M/libOSMesa.8.dylib -o obj/libredwood-gl.dylib \
	src/eagl.c src/gl_osmesa.c
ls -la obj/libredwood-gl.dylib
echo "--- 字符串检查 ---"
for s in "surfaces not shared directly" "have no pixel format" "the fence, %llu the rest" "glwrap=0"; do
	printf '%-34s %s\n' "$s" "$(strings -a obj/libredwood-gl.dylib | grep -c "$s")"
done
