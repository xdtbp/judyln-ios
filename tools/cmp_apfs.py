#!/usr/bin/env python3
"""逐文件对比两个 APFS 镜像的内容（在 WSL 里跑，apfs.py 需要它的模块）。"""
import os
import subprocess
import sys

ROOT = '/root/dipper-xnu/work/hackios'
APFS = os.path.join(ROOT, 'tools/apfs/apfs.py')
A = sys.argv[1] if len(sys.argv) > 1 else '/root/sda-boot/root-dbuf.apfs'
B = sys.argv[2] if len(sys.argv) > 2 else '/root/sda-boot/ramdisk-current.apfs'


def tree(img):
    out = subprocess.run([sys.executable, APFS, 'tree', img],
                         capture_output=True, text=True, cwd=ROOT)
    return {l.strip() for l in out.stdout.splitlines()
            if l.strip() and not l.startswith('#') and not l.endswith('/')
            and l.strip().startswith('/')}


def cat(img, path):
    r = subprocess.run([sys.executable, APFS, 'cat', img, path],
                       capture_output=True, cwd=ROOT)
    return r.returncode, r.stdout


ta, tb = tree(A), tree(B)
common = ta & tb
print('A 文件 %d, B 文件 %d, 共同 %d' % (len(ta), len(tb), len(common)))
diff = []
errs = []
for p in sorted(common):
    ra, a = cat(A, p)
    rb, b = cat(B, p)
    if ra or rb:
        errs.append((p, ra, rb))
    elif a != b:
        diff.append((p, len(a), len(b)))
print('\n=== 共同文件中内容不同的 %d 个 ===' % len(diff))
for p, la, lb in diff:
    print('  DIFF %-60s A=%d B=%d' % (p, la, lb))
if errs:
    print('\n读取失败 %d 个: %s' % (len(errs), errs[:10]))
print('\n=== 只在 A（重打后新增）%d 个 ===' % len(ta - tb))
for p in sorted(ta - tb):
    print('  + %s' % p)
print('\n=== 只在 B（重打后丢失）%d 个 ===' % len(tb - ta))
for p in sorted(tb - ta):
    print('  - %s' % p)
