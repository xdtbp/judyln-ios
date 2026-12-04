#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""导出当前进度到 D:/DL 压缩包：记忆 + 文档 + 脚本 + 关键 payload + README。"""
import os, shutil, zipfile, datetime

WS = r'C:/Users/user/WorkBuddy/2026-10-30-21-03-58'
DST_DIR = r'D:/DL/lg-g7-progress-2026-11-04'
ZIP = r'D:/DL/lg-g7-progress-2026-11-04.zip'

# 清空并重建导出目录
if os.path.exists(DST_DIR):
    shutil.rmtree(DST_DIR)
os.makedirs(DST_DIR + '/memory')
os.makedirs(DST_DIR + '/docs')
os.makedirs(DST_DIR + '/scripts')
os.makedirs(DST_DIR + '/payloads')

def cp(src, dst):
    shutil.copy2(src, dst)

# 1. 记忆文件（最核心）
memdir = os.path.join(WS, '.workbuddy', 'memory')
for f in os.listdir(memdir):
    if f.endswith('.md'):
        cp(os.path.join(memdir, f), os.path.join(DST_DIR, 'memory', f))

# 2. 文档
for f in os.listdir(WS):
    if f.endswith('.md'):
        cp(os.path.join(WS, f), os.path.join(DST_DIR, 'docs', f))

# 3. 脚本
for f in os.listdir(WS):
    if f.endswith(('.py', '.sh')):
        cp(os.path.join(WS, f), os.path.join(DST_DIR, 'scripts', f))

# 4. 关键 payload 快照（当前 + 最近回滚点，不是全部 3.8G）
out = os.path.join(WS, 'judyln-port', 'out')
for name in ['payload-nofbnative.bin', 'payload-diag.bin', 'payload-final.bin', 'payload-refactor.bin']:
    p = os.path.join(out, name)
    if os.path.exists(p):
        cp(p, os.path.join(DST_DIR, 'payloads', name))

# 5. README
readme = '''# LG G7 (judyln) XNU 移植 —— 进度快照

导出时间：2026-11-04 13:45

## 一句话现状
iOS 16.5 已能进 SpringBoard，触摸/按键/电池/振动/手电筒已工作，GPU(Adreno 630) 硬件渲染正常，
渲染正确性已用 sysmem 修复。当前卡点：帧率 ~10fps(CA 侧节奏)、画面撕裂(dual-DSI 未适配)、
SpringBoard MPS 崩溃(Cryptex 旧 Metal 二进制)、wifi/声音未做。

## 目录
- memory/   ：逐日工作日志（全部决策与排查过程，最完整）
- docs/     ：诊断/计划/审查文档
- scripts/  ：所有补丁与打包脚本（可复现改动）
- payloads/ ：关键 payload 快照（当前 + 最近回滚点）

## 关键 payload 对应关系
- payload-nofbnative.bin  sha 3e620c09  当前（画面正常，无 fb_flip/fb_native，有撕裂）
- payload-diag.bin        sha f9eab974  诊断版（fb_native 花屏 + touch_lat=1）
- payload-final.bin       sha 68ac7c77  fb_native 成功但 dual-DSI 花屏
- payload-refactor.bin    sha ad2e5ac3  清理石山代码后（kernel 19ec64fb）

## 构建环境（源码位置）
- 主要构建机：WSL 发行版 "Hackios"
  - 内核：/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
  - 用户态：/root/dipper-xnu/work/hackios/userland
  - loader：/root/dipper-xnu/work/hackios/xnuloader
  - Mesa：/root/dipper-xnu/work/hackios/xnu-deps/build/mesa
- 参考项目（已解压）：D:/DL/refs/（dipper-xnu、hackios-xnu-kernel、ios16_on_polaris 等）

## 关键结论（截至导出）
1. GPU 驱动健康：710MHz，freedreno FD630 硬件渲染，0 errors
2. 渲染错误（花屏/半透明变黑）根因 = Adreno GMEM 在 BGRA 附件上字节序错乱，已用 glenv=FD_MESA_DEBUG=sysmem 修复
3. 帧率 10fps 根因在 CA 侧（CADisplayTimer ~100ms），不是内核；touch_lat=1 已埋诊断点
4. 撕裂/fb_flip 在 LG G7 dual-DSI split-pipe 上需专门适配（SSPP0+SSPP1 双管道）
5. MPS 崩溃根因 = Cryptex dyld 缓存的旧 Metal 二进制（默认 profile 0），禁 bundle.off 无效
6. 触摸 SW49410 / 按键 / 电池 fuel gauge / 振动 PMI8998 / 手电筒 均已工作
7. wifi(WCN3990) / 声音(WCD9341) 未做（需从 dipper 参考移植）
'''

with open(os.path.join(DST_DIR, 'README.md'), 'w', encoding='utf-8') as f:
    f.write(readme)

# 打包
if os.path.exists(ZIP):
    os.remove(ZIP)
with zipfile.ZipFile(ZIP, 'w', zipfile.ZIP_DEFLATED) as z:
    for root, dirs, files in os.walk(DST_DIR):
        for f in files:
            full = os.path.join(root, f)
            rel = os.path.relpath(full, os.path.dirname(DST_DIR))
            z.write(full, rel)

print('导出完成:', ZIP)
print('大小: %.1f MB' % (os.path.getsize(ZIP) / 1024 / 1024))
print('内容:')
for root, dirs, files in os.walk(DST_DIR):
    for f in files:
        full = os.path.join(root, f)
        print('  ', os.path.relpath(full, DST_DIR), os.path.getsize(full))
