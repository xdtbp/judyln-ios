#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把散落在源码树里的 .before-* / .orig 迭代快照归档到 archive/snapshots/。

路径扁平化：相对路径中的 / 换成 __，避免同名冲突。
不删除、不改写任何活动源码；只做移动。
"""
import os
import shutil

ROOT = '/root/dipper-xnu/work/hackios'
DST = os.path.join(ROOT, 'archive', 'snapshots')


def is_snapshot(name):
    return '.before-' in name or name.endswith('.orig')


# 先盘点（含 archive 之外的一切）
found = []
for dirpath, dirnames, filenames in os.walk(ROOT):
    parts = dirpath[len(ROOT):].split(os.sep)
    if 'archive' in parts:
        continue
    for fn in filenames:
        if is_snapshot(fn):
            found.append(os.path.join(dirpath, fn))

print('源码树中待归档快照: %d' % len(found))
for p in found[:5]:
    print('   ', os.path.relpath(p, ROOT))
if len(found) > 5:
    print('    ... 其余 %d 个' % (len(found) - 5))

# archive 里已有的（上一轮失败命令可能留下的）
if os.path.isdir(DST):
    already = [f for f in os.listdir(DST) if is_snapshot(f) or '__' in f]
    print('archive/snapshots 现有: %d' % len(already))

os.makedirs(DST, exist_ok=True)
moved = 0
for src in found:
    rel = os.path.relpath(src, ROOT).replace(os.sep, '__')
    dst = os.path.join(DST, rel)
    if os.path.exists(dst):
        base, ext = os.path.splitext(dst)
        dst = base + '-dup' + ext
    shutil.move(src, dst)
    moved += 1

print('本次归档: %d' % moved)
print('archive/snapshots 总数: %d' % len(os.listdir(DST)))
print('源码树剩余快照: %d' % sum(
    1 for dp, dn, fns in os.walk(ROOT)
    if 'archive' not in dp[len(ROOT):].split(os.sep)
    for fn in fns if is_snapshot(fn)))
print('清理前快照（.before-clean）:')
for f in sorted(os.listdir(DST)):
    if 'before-clean' in f:
        print('   ', f)
