#!/usr/bin/env python3
"""
在 WSL 里跑。以某个 ramdisk 镜像为基准导出成目录树（保留 mode / symlink），
按参数替换/新增若干文件，再用 mkapfs.py 重打。

用法:
  python3 rebuild_ramdisk.py <基准镜像> <导出目录> <新镜像> [卷内路径=源文件 ...]

例:
  python3 rebuild_ramdisk.py /root/sda-boot/rd-base.apfs /root/sda-boot/rd-out \
      /root/sda-boot/rd-out.apfs \
      /LaunchDaemons/com.redwood.xpcstub.plist=/root/sda-boot/rootx/LaunchDaemons/com.redwood.xpcstub.plist \
      /lib/libredwood.dylib=/root/dipper-xnu/work/hackios/userland/obj/libredwood.dylib

不改的文件与基准镜像内容完全一致（用 tools/cmp_apfs.py 逐文件验证）。
"""
import os
import sys
import shutil
import subprocess

ROOT = '/root/dipper-xnu/work/hackios'
APFS = os.path.join(ROOT, 'tools/apfs/apfs.py')
MK = os.path.join(ROOT, 'tools/apfs/mkapfs.py')

if len(sys.argv) < 4:
    sys.exit(__doc__)
IMG, OUTDIR, NEWIMG = sys.argv[1:4]
REPL = {}
for item in sys.argv[4:]:
    if '=' not in item:
        sys.exit('替换项格式应为 卷内路径=源文件: ' + item)
    dst, src = item.split('=', 1)
    REPL[dst] = src


def apfs(*args):
    return subprocess.run([sys.executable, APFS, *args],
                          capture_output=True, cwd=ROOT)


def mode_of(path):
    r = apfs('stat', IMG, path)
    for line in r.stdout.decode('utf-8', 'replace').splitlines():
        if line.startswith('mode'):
            try:
                return int(line.split()[1], 8)
            except (ValueError, IndexError):
                return None
    return None


r = apfs('tree', IMG)
lines = [l.strip() for l in r.stdout.decode('utf-8', 'replace').splitlines()]
dirs = [l for l in lines if l.startswith('/') and l.endswith('/')]
files = [l for l in lines if l.startswith('/') and not l.endswith('/') and not l.startswith('#')]

shutil.rmtree(OUTDIR, ignore_errors=True)
os.makedirs(OUTDIR)
for d in sorted(dirs, key=len):
    os.makedirs(OUTDIR + d, exist_ok=True)

links, fails = [], []
for p in files:
    dst = OUTDIR + p
    m = mode_of(p)
    if m is not None and (m & 0o170000) == 0o120000:   # symlink
        rr = apfs('cat', IMG, p)
        target = rr.stdout.decode('utf-8', 'replace').rstrip('\x00').strip()
        os.symlink(target, dst)
        links.append((p, target))
        continue
    rr = apfs('cat', IMG, p)
    if rr.returncode != 0:
        fails.append((p, rr.stderr[:120]))
        continue
    with open(dst, 'wb') as f:
        f.write(rr.stdout)
    os.chmod(dst, (m & 0o777) if m else 0o644)

print('导出: %d 文件, %d 目录, %d symlink' % (len(files), len(dirs), len(links)))
if fails:
    print('cat 失败:', fails)
    sys.exit(1)

for dst, src in REPL.items():
    out = OUTDIR + dst
    os.makedirs(os.path.dirname(out), exist_ok=True)
    if src.startswith('->'):
        # 替换一个 symlink 的目标：卷内路径=->新目标（例如修 HAL 插件断链）。
        # 导出阶段照原目标建过链接，先删掉再建。
        target = src[2:]
        if os.path.lexists(out):
            os.remove(out)
        os.symlink(target, out)
        print('  改 symlink %s -> %s' % (dst, target))
        continue
    if not os.path.isfile(src):
        sys.exit('源文件不存在: ' + src)
    shutil.copy2(src, out)
    if dst.startswith('/bin/') or dst.startswith('/sbin/') or dst.endswith('.dylib'):
        os.chmod(out, 0o755)          # dylibs are exec in this ramdisk (see /lib/*.dylib)
    else:
        os.chmod(out, 0o644)
    action = '替换' if dst in files else '新增'
    print('  %s %s  <- %s (%d B)' % (action, dst, src, os.path.getsize(src)))

r = subprocess.run([sys.executable, MK, '-z', '--plain', 'fw', '-o', NEWIMG,
                    'redwood=' + OUTDIR], cwd=ROOT, capture_output=True, text=True)
print('mkapfs rc=%d' % r.returncode)
if r.stdout:
    print(r.stdout[-500:])
if r.stderr:
    print(r.stderr[-500:])
if r.returncode != 0:
    sys.exit(r.returncode)
print('新镜像: %s  %d B' % (NEWIMG, os.path.getsize(NEWIMG)))
