#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""set_boot_mode.py —— 切 U 盘上的 boot.mode（ios / charge / slot / passthrough）。

为什么要有这个小工具：JudylnStage 读的是文件**头几个字节**，而 Windows 记事本可能写 BOM
（EF BB BF）或 CRLF。BOM 会让 "charge" 变成不可识别的内容，菜单就退回默认值 ios ——
在「只想充电」的时候这是最坏的结果。这个脚本写纯粹的 ASCII + LF。

四种值（第一二四章）：
  ios          XNU + iOS 用户态
  charge       停在本固件充电屏（不读 payload；进屏前关闭 U 盘句柄，可以安全拔盘）
  slot         菜单默认选中「OTHER SLOT」，8 秒后切到另一个 A/B 槽位并温重启
  passthrough  内部用：一次性放行，让固件去启动另一个槽位的 Android；
               JudylnStage 读到它会立刻写回 ios，一般不用手动设

用法:
  python tools/set_boot_mode.py charge
  python tools/set_boot_mode.py slot
  python tools/set_boot_mode.py            # 只打印现在的值
"""
import os
import sys

USB = 'G:/boot.mode'


def main():
    if len(sys.argv) < 2:
        if os.path.isfile(USB):
            with open(USB, 'rb') as f:
                print('当前 boot.mode = %r' % f.read())
        else:
            print('U 盘上没有 boot.mode（JudylnStage 会按 ios 处理）')
        return
    want = sys.argv[1].strip().lower()
    if want not in ('ios', 'charge', 'slot', 'passthrough'):
        sys.exit('只能是 ios / charge / slot / passthrough')
    with open(USB, 'wb') as f:
        f.write(want.encode('ascii') + b'\n')
    with open(USB, 'rb') as f:
        back = f.read()
    print('boot.mode = %r（%d 字节）' % (back, len(back)))
    print('下一次开机就会按这个模式走：%s' % want)


if __name__ == '__main__':
    main()
