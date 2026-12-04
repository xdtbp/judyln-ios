@echo -off
# 设备诊断: 把关键信息落到 U 盘, 带回电脑分析。
# 用法: 在 Shell 里执行 fsN:\diag.nsh

set V=
for %a in fs0 fs1 fs2 fs3 fs4 fs5 fs6 fs7 fs8 fs9
  if exist %a:\judyln.tag then
    set V=%a
  endif
endfor

if not exist %V%:\judyln.tag then
  echo "!! 找不到标记卷, 请先 map -r, 再用正确的 fsN 手动执行"
  goto done
endif

echo "collecting -> %V% ..."

# 内存映射 —— 用来纠正设备树里"声明 8 GiB"的错误, 这是最重要的一份
memmap > %V%:\memmap.txt

# 设备句柄树 (找 SerialIo / GraphicsOutput / BlockIo)
dh -p > %V%:\handles.txt
dh -p SerialIo > %V%:\serial.txt
dh -p GraphicsOutput > %V%:\gop.txt

# 控制器枚举
pci > %V%:\pci.txt

# 卷与文件系统
map -r > %V%:\maps.txt

# 平台信息
smbiosview -t 1 > %V%:\smbios.txt

echo "done. 文件在 %V% 根目录: memmap / handles / serial / gop / pci / maps / smbios"

:done
