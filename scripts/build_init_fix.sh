#!/bin/bash
# 只重编 userland obj/init（应用 synthetic_dir 的 EEXIST 修复），不动其他二进制。
# 规则直接照抄 userland/build.sh:84-85,159-165。
set -e
cd /root/dipper-xnu/work/hackios/userland
source ../xnu-env.sh

CC="xnu-clang -arch arm64 -Os -static -nostdlib -ffreestanding -fno-stack-protector -fno-builtin -Wall -Wextra"
LD="-Wl,-e,_start -Wl,-pagezero_size,0x100000000"

$CC -Ilibmini -c libmini/mini.c -o obj/mini.o
$CC -c libmini/start.S -o obj/start.o
$CC -Ilibmini $LD -o obj/init.new src/init.c obj/mini.o obj/start.o

if cmp -s obj/init.new obj/init; then
    rm obj/init.new
    echo "obj/init 未变化（源码改动没生效？请检查）"
else
    mv obj/init.new obj/init
    echo "obj/init 已更新"
fi
ls -la --time-style=long-iso obj/init
sha256sum obj/init
file obj/init
