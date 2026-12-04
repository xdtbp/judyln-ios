#!/bin/bash
SRC=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
cd "$SRC" || exit 1
echo "=== loader_log_putc / loader_log_line 的调用者 ==="
grep -rn "loader_log_putc\|loader_log_line" --include=*.c --include=*.cpp --include=*.h --include=*.s . 2>/dev/null | grep -v "^./osfmk/arm64/loader_return.c" | head -20
echo
echo "=== 谁 hook 了 printf（搜 log_printf / klog / console 回调） ==="
grep -rn "loader_log_line" --include=*.c --include=*.cpp . 2>/dev/null | head -10
