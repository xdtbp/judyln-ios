#!/bin/bash
cd /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
for f in redwood_buttons redwood_haptic redwood_torch redwood_sw49410; do
  echo "========== $f.c 导出的非 static 函数 =========="
  grep -nE "^(void|bool|int|uint32_t|uint64_t|const char)" bsd/dev/$f.c | grep -v static | head -20
  echo "---- 该文件所有 redwood_ 符号（含 static）----"
  grep -oE "redwood_[a-z_0-9]+" bsd/dev/$f.c | sort -u | tr '\n' ' '
  echo ""
  echo ""
done
echo "========== 这4个文件符号的全树引用（排除自身和 .before-* 备份）=========="
for sym in redwood_buttons_init redwood_haptic_init redwood_torch_init redwood_sw49410_init redwood_buttons_stop redwood_haptic_vibrate redwood_torch_set; do
  echo "--- $sym ---"
  grep -rn "$sym" bsd/dev iokit osfmk 2>/dev/null | grep -v BUILD | grep -vE "\.before-" | grep -vE "redwood_(buttons|haptic|torch|sw49410)\.c:"
done
