judyln (LG G7) UEFI 调试盘
==========================

用法
----
1. 把本目录全部内容拷到 U 盘【根目录】(不是子目录)。U 盘必须是 FAT32。
2. U 盘插到 G7 上, 开机进 UEFI, 在 SimpleInit 菜单里选 UEFI Shell。
3. Shell 里执行:  fs0:\startup.nsh
   (不知道是哪个卷就先敲 map -r, 看哪个 fsN 对应你的 U 盘)

脚本会做什么
------------
startup.nsh  找到标记卷 -> 如果有 EFI/BOOT/BOOTAA64.EFI 就启动它 -> 否则跑 diag.nsh
diag.nsh     把 memmap / handles / serial / gop / pci / maps / smbios 写到 U 盘根目录

为什么需要这些文件
------------------
memmap.txt   最重要。设备树声称有 8 GiB 内存, 但 G7 是 4/6 GiB, 必须实测覆盖。
             XNU 的内存映射、ADT、保留区全都要按这个来。
serial.txt   确认 SerialIo 设备在 (串口有没有输出先看它)
gop.txt      framebuffer 的地址和分辨率, 写显示驱动要用

注意
----
- 不要改 judyln.tag, 脚本靠它认盘。
- 现在 EFI/BOOT/ 里还没有 BOOTAA64.EFI。等 xnuloader 编出来, 把
  XnuLoaderDxe.efi 改名成 BOOTAA64.EFI 放进去, 就能直接从 U 盘启动内核, 不写分区。
