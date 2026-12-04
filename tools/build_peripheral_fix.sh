#!/bin/bash
# 编译外围设备修复涉及的三个用户态注入库。
# 输出直接写到 /mnt/h/xxnnuu/out/build-latest/（持久路径）：
# WSL 的 /tmp 在会话之间会被清掉，以前放在 /tmp 经常导致「源文件不存在」。
# 编译规则照抄 userland/build.sh:84,297-300；DYN 定义见 build.sh:84。
set -e
cd /root/dipper-xnu/work/hackios/userland
source ../xnu-env.sh

OUT=/mnt/h/xxnnuu/out/build-latest
mkdir -p "$OUT"

# xnu-env.sh 默认 THEOS=$HOME/theos，但这台机器的 SDK 实际在 /root/dipper-xnu/local/theos。
export THEOS=/root/dipper-xnu/local/theos
DYN="xnu-clang -arch arm64 -isysroot $THEOS/sdks/iPhoneOS16.5.sdk -O1"

$DYN -dynamiclib -install_name /redwood/lib/libredwood.dylib \
    -framework CoreFoundation -framework IOKit -lobjc \
    -o "$OUT/libredwood.dylib" src/inject.c

$DYN -dynamiclib -install_name /redwood/lib/libredwood-sb.dylib \
    -framework CoreFoundation -framework IOKit -lobjc \
    -o "$OUT/libredwood-sb.dylib" src/inject_sb.c

$DYN -dynamiclib -install_name /redwood/lib/libredwood-compass.dylib \
    -framework CoreFoundation -lobjc \
    -o "$OUT/libredwood-compass.dylib" src/inject_compass.c

echo "=== 编译产物（$OUT）==="
ls -la "$OUT"
sha256sum "$OUT"/*.dylib
file "$OUT/libredwood-compass.dylib"
