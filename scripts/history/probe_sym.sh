#!/bin/bash
K=/tmp/k_payload_now.bin
if [ ! -f "$K" ]; then
  python3 - <<'PY'
import struct, os
d = open('/mnt/c/tmp_apfs/payload_now.bin','rb').read()
m,s = struct.unpack_from('<II', d, 0); off=8
while off < 8+s:
    n,sz,a = struct.unpack_from('<16sII', d, off); n=n.split(b'\0')[0].decode(); off+=24
    if not n: break
    if n=='kernel': open('/tmp/k_payload_now.bin','wb').write(d[off:off+sz]); break
    off+=sz; off+=(-sz)%16
PY
fi
echo "=== 工具链里的 nm/otool ==="
NM=$(ls /root/dipper-xnu/local/theos/toolchain/linux/*/bin/*nm 2>/dev/null | head -1)
OT=$(ls /root/dipper-xnu/local/theos/toolchain/linux/*/bin/*otool 2>/dev/null | head -1)
echo "nm=$NM"; echo "otool=$OT"
command -v nm; command -v llvm-nm; command -v readelf
echo
if [ -n "$NM" ]; then
  echo "=== mi8_secondary_entry / psci 相关符号 ==="
  "$NM" -n "$K" 2>/dev/null | grep -iE "mi8_secondary_entry|mi8_secondary_probe|psci_smp_start_cpu|psci_smp_init|arm_init_cpu|reset_vector" | head -20
fi
echo
echo "=== 文件偏移 0x461000 / 0x459000 处的指令 ==="
for off in 0x461000 0x459000; do
  python3 - "$K" "$off" <<'PY'
import sys
p, off = sys.argv[1], int(sys.argv[2], 16)
d = open(p,'rb').read()
print(off, d[off:off+16].hex())
PY
done
echo
echo "=== 内核里 PSCI_SMP_START_SECONDS 相关：搜索 'waiting %d s' 附近 ==="
strings -a "$K" | grep -nE "waiting %d s|has joined the scheduler" | head
