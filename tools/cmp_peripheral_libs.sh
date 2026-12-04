#!/bin/bash
# 最终超集对比：线上 ramdisk 的两个注入库 vs 本次改完重编的版本
B=/root/dipper-xnu/work/hackios
RD=/root/sda-boot/rd-final.apfs
cd "$B" || exit 1

check() {
    local name="$1" volume_path="$2" new="$3" old_file="/tmp/cmp-old.dylib" new_file="$4"
    python3 tools/apfs/apfs.py cat "$RD" "$volume_path" > "$old_file" 2>/dev/null
    strings "$old_file" | sort -u > /tmp/cmp-old.s
    strings "$new_file" | sort -u > /tmp/cmp-new.s
    echo "=== $name ==="
    echo "  线上 $(stat -c%s "$old_file") B / $(wc -l < /tmp/cmp-old.s) 串; 新编 $(stat -c%s "$new_file") B / $(wc -l < /tmp/cmp-new.s) 串"
    comm -23 /tmp/cmp-old.s /tmp/cmp-new.s > /tmp/cmp-lost.s
    echo "  线上独有 $(wc -l < /tmp/cmp-lost.s) 条（应全是二进制乱码）:"
    grep -vE '^_|^@|^[A-Za-z0-9+/=]{20,}$' /tmp/cmp-lost.s | head -20
    echo "  新编新增的功能性字符串:"
    comm -13 /tmp/cmp-old.s /tmp/cmp-new.s | grep -E 'redwood:|flashlight|heading|brightness|compass' | head -15
    echo ""
}

check "libredwood.dylib (backboardd)" /lib/libredwood.dylib /tmp/rexun-libredwood.dylib /tmp/rexun-libredwood.dylib
check "libredwood-sb.dylib (SpringBoard)" /lib/libredwood-sb.dylib /tmp/rexun-libredwood-sb.dylib /tmp/rexun-libredwood-sb.dylib
