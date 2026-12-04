#!/bin/bash
set -e
U=/root/dipper-xnu/work/hackios/userland
cd "$U"
source ../xnu-env.sh
export THEOS=/root/dipper-xnu/local/theos
echo "=== metal_props.c 尾部（退出码）==="
sed -n '125,160p' src/metal_props.c
echo
echo "=== 编译 metal_props ==="
xnu-clang -arch arm64 -isysroot $THEOS/sdks/iPhoneOS16.5.sdk -O1 \
  -framework CoreFoundation -framework IOKit -o obj/metal_props src/metal_props.c
ls -la obj/metal_props
echo
echo "=== 拷贝到 rootx/bin ==="
cp obj/metal_props /root/sda-boot/rootx/bin/
chmod +x /root/sda-boot/rootx/bin/metal_props
ls -la /root/sda-boot/rootx/bin/metal_props
