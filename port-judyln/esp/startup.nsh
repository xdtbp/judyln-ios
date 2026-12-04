@echo -off
# judyln U 盘 ESP 启动脚本
# 拷到 FAT32 U 盘根目录, 和 judyln.tag 放一起。插到 G7 上, 从 Shell 或 SimpleInit 里执行。

echo "=============================================="
echo " judyln UEFI payload console"
echo "=============================================="

# 重新枚举块设备 (先插 U 盘, 后进 Shell 的情况必须重扫)
map -r >nul 2>nul

# 用标记文件定位自己所在的卷: 固件自己的 FV 也可能是 fs0, 不能写死
set V=
for %a in fs0 fs1 fs2 fs3 fs4 fs5 fs6 fs7 fs8 fs9
  if exist %a:\judyln.tag then
    set V=%a
  endif
endfor

if not exist %V%:\judyln.tag then
  echo "!! 没找到带 judyln.tag 的卷。请确认 U 盘是 FAT32, 然后在 Shell 里手动执行:"
  echo "     map -r"
  echo "     fsN:\diag.nsh"
  goto done
endif

echo "U 盘 = %V%"

if exist %V%:\EFI\BOOT\BOOTAA64.EFI then
  echo ""
  echo "[boot] %V%:\EFI\BOOT\BOOTAA64.EFI"
  %V%:\EFI\BOOT\BOOTAA64.EFI
endif

if exist %V%:\diag.nsh then
  %V%:\diag.nsh
endif

:done
echo ""
echo "[done] 停在 Shell 里, 可手动敲命令。exit 回菜单。"
