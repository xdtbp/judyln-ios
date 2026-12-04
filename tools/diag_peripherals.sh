#!/bin/bash
# 诊断外围设备：对比线上 ramdisk 与源码树的用户态库，查内核亮度 sysctl 日志
B=/root/dipper-xnu/work/hackios
RD=/root/sda-boot/rd-final.apfs
cd "$B" || exit 1

echo "=== 文件存在性 ==="
ls -la "$RD" 2>/dev/null || echo "  无 rd-final.apfs"
ls -la userland/obj/libredwood-sb.dylib 2>/dev/null || echo "  无 obj/libredwood-sb.dylib"
ls -la userland/obj/libredwood.dylib 2>/dev/null || echo "  无 obj/libredwood.dylib"

echo ""
echo "=== 导出线上 libredwood-sb.dylib ==="
python3 tools/apfs/apfs.py cat "$RD" /lib/libredwood-sb.dylib > /tmp/rd-sb.dylib 2>/dev/null
echo "  线上: $(stat -c%s /tmp/rd-sb.dylib 2>/dev/null) B, sha $(sha256sum /tmp/rd-sb.dylib 2>/dev/null | cut -c1-16)"

echo ""
echo "=== 线上 libredwood-sb 的 flashlight / CC 字符串 ==="
strings /tmp/rd-sb.dylib > /tmp/rd-sb.s
grep -iE 'flashlight|AVFlashlight|Control Center|torch' /tmp/rd-sb.s | head -20
echo "  命中数: $(grep -ciE 'flashlight|AVFlashlight|Control Center|torch' /tmp/rd-sb.s)"

if [ -f userland/obj/libredwood-sb.dylib ]; then
  echo ""
  echo "=== obj libredwood-sb 的字符串 ==="
  strings userland/obj/libredwood-sb.dylib > /tmp/obj-sb.s
  grep -iE 'flashlight|AVFlashlight|Control Center|torch' /tmp/obj-sb.s | head -20
  echo "  命中数: $(grep -ciE 'flashlight|AVFlashlight|Control Center|torch' /tmp/obj-sb.s)"
  echo "  线上独有字符串数: $(comm -23 <(sort -u /tmp/rd-sb.s) <(sort -u /tmp/obj-sb.s) | wc -l)"
fi

echo ""
echo "=== 内核 mi8_brightness_sysctl 是否打印每次写入 ==="
sed -n '4060,4095p' "$B/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c"

echo ""
echo "=== inject.conf 内容 ==="
python3 tools/apfs/apfs.py cat "$RD" /etc/inject.conf 2>/dev/null | head -20

echo ""
echo "=== MG / camera-flash 相关 hook 现状（源码树）==="
grep -rn 'camera-flash\|MGCopyAnswer\|MGGetBoolAnswer\|rear-facing-camera\|hasFlashlight' "$B/userland/src" 2>/dev/null | head -25
