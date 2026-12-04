#!/bin/bash
set -e
cd /root/dipper-xnu/work/hackios/userland
source ../xnu-env.sh
mkdir -p obj
XNUCC="xnu-clang -arch arm64 -Os -static -nostdlib -ffreestanding -fno-stack-protector -fno-builtin -Wall -Wextra"
LD="-Wl,-e,_start -Wl,-pagezero_size,0x100000000"
$XNUCC -Ilibmini -c libmini/mini.c -o obj/mini.o
$XNUCC -c libmini/start.S -o obj/start.o
$XNUCC -Ilibmini $LD -o obj/init.new src/init.c obj/mini.o obj/start.o
mv -f obj/init.new obj/init
echo "=== init built ==="
ls -l obj/init
file obj/init
