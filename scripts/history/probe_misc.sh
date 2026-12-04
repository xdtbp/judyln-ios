#!/bin/bash
cd /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev
echo "===== redwood_goodix.c 头 ====="
head -8 redwood_goodix.c 2>/dev/null
echo ""
echo "===== redwood_virtio_input.c 头 ====="
head -8 redwood_virtio_input.c 2>/dev/null
echo ""
echo "===== mi8_fts.c 头 ====="
head -8 mi8_fts.c 2>/dev/null
echo ""
echo "===== 是否有 judyln 专属按键/电池文件 ====="
ls -la *judyln* *button* *battery* 2>/dev/null
echo ""
echo "===== 所有含 PMI8998 的文件 ====="
grep -l "PMI8998" *.c 2>/dev/null
