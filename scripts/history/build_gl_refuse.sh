#!/bin/bash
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
echo "--- 含拒绝原因字符串? ---"
strings -a obj/libredwood-gl.dylib | grep -c "surfaces not shared directly"
