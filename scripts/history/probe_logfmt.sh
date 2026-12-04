#!/bin/bash
L=/mnt/c/tmp_apfs/loader-log.txt
echo "=== 文件大小/行数 ==="; wc -c -l "$L"
echo
echo "=== 出现几次 XNULOADER / KERNEL LOG / END OF LOG ==="
grep -n "XNULOADER\|== KERNEL LOG\|== END OF LOG\|THE KERNEL HUNG\|jumping to\|core 400: the firmware answers" "$L"
echo
echo "=== dump] 附近的原始字节 ==="
grep -n "dump\]" "$L"
python3 - <<'PY'
p='/mnt/c/tmp_apfs/loader-log.txt'
d=open(p,'rb').read()
i=d.find(b'\ndump]')
print('offset', i)
print(repr(d[max(0,i-200):i+200]))
PY
