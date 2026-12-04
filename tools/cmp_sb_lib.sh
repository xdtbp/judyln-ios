#!/bin/bash
# 对比线上 libredwood-sb.dylib 与新编译版本的字符串，评估换库风险
B=/root/dipper-xnu/work/hackios
RD=/root/sda-boot/rd-final.apfs
cd "$B" || exit 1

python3 tools/apfs/apfs.py cat "$RD" /lib/libredwood-sb.dylib > /tmp/rd-sb.dylib 2>/dev/null
strings /tmp/rd-sb.dylib | sort -u > /tmp/rd-sb.s
strings /tmp/rexun-libredwood-sb.dylib | sort -u > /tmp/new-sb.s

echo "=== 规模 ==="
echo "  线上: $(stat -c%s /tmp/rd-sb.dylib) B, $(wc -l < /tmp/rd-sb.s) 唯一串"
echo "  新编: $(stat -c%s /tmp/rexun-libredwood-sb.dylib) B, $(wc -l < /tmp/new-sb.s) 唯一串"

echo ""
echo "=== 线上有、新编没有的字符串（回归风险）==="
comm -23 /tmp/rd-sb.s /tmp/new-sb.s > /tmp/only-old.s
echo "  共 $(wc -l < /tmp/only-old.s) 条"
grep -vE '^_|^@|^[A-Za-z0-9+/=]{20,}$' /tmp/only-old.s | head -40

echo ""
echo "=== 新编新增的功能性字符串（取样）==="
comm -13 /tmp/rd-sb.s /tmp/new-sb.s > /tmp/only-new.s
echo "  共 $(wc -l < /tmp/only-new.s) 条"
grep -E 'redwood:|flashlight|AVFlashlight|Control Center|Siri|switcher|fps|ccdiag|boot-arg' /tmp/only-new.s | head -40

echo ""
echo "=== 新编是否含 flashlight hook ==="
grep -iE 'flashlight|AVFlashlight|/dev/redwood-torch' /tmp/new-sb.s | head -20
