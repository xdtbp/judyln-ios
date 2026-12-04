#!/usr/bin/env python3
# fb_flip 修复：放宽 SSPP0 size 检查，接受 split-pipe（width = fPanelWidth/2）
import os

P = '/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/iokit/Kernel/MiniIOMobileFramebuffer.cpp'
s = open(P, encoding='utf-8', errors='surrogateescape').read()

old = '''	if (fDpuPipe[0] != ((fPanelHeight << 16) | fPanelWidth) || fDpuPipe[0x24 / 4] != fRowBytes || fDpuPipe[0x14 / 4] == 0 ||
	    (fDpuCtl[0x18 / 4] & 1)) {'''
new = '''	if (((fDpuPipe[0] >> 16) != fPanelHeight ||
	    ((fDpuPipe[0] & 0xffff) != fPanelWidth && (fDpuPipe[0] & 0xffff) != fPanelWidth / 2)) ||
	    fDpuPipe[0x24 / 4] != fRowBytes || fDpuPipe[0x14 / 4] == 0 || (fDpuCtl[0x18 / 4] & 1)) {'''

assert s.count(old) == 1, 'size 检查 anchor %d' % s.count(old)
s = s.replace(old, new, 1)
open(P, 'w', encoding='utf-8', errors='surrogateescape').write(s)
print('fb_flip size 检查已放宽：接受 split-pipe width = fPanelWidth/2')
