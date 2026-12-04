#!/usr/bin/env python3
# Compare every file inside the GLES baseline ramdisk with the current rootx tree.
import hashlib, os, subprocess, sys

APFS = '/root/dipper-xnu/work/hackios/tools/apfs/apfs.py'
IMG = '/root/sda-boot/root-gles.apfs'
ROOTX = '/root/sda-boot/rootx'


def tree():
    out = subprocess.run([sys.executable, APFS, 'tree', IMG],
                         capture_output=True).stdout.decode('utf-8', 'replace')
    paths = []
    for line in out.split('\n'):
        line = line.strip()
        if not line.startswith('/') or line.endswith('/'):
            continue
        paths.append(line)
    return paths


def cat(path):
    r = subprocess.run([sys.executable, APFS, 'cat', IMG, path], capture_output=True)
    return r.stdout


def main():
    same, differ, missing = [], [], []
    for p in tree():
        data = cat(p)
        img_sha = hashlib.sha256(data).hexdigest()[:16]
        local = os.path.join(ROOTX, p.lstrip('/'))
        if not os.path.exists(local):
            missing.append((p, len(data), img_sha))
            continue
        with open(local, 'rb') as f:
            loc_sha = hashlib.sha256(f.read()).hexdigest()[:16]
        if loc_sha == img_sha:
            same.append(p)
        else:
            differ.append((p, len(data), img_sha, os.path.getsize(local), loc_sha))
    print('identical %d   differing %d   only-in-ramdisk %d' % (len(same), len(differ), len(missing)))
    if differ:
        print('\n--- differing (path, ramdisk_size, ramdisk_sha, rootx_size, rootx_sha) ---')
        for d in differ:
            print('  %-46s %10d %s  %10d %s' % d)
    if missing:
        print('\n--- only in GLES ramdisk (absent from rootx) ---')
        for m in missing:
            print('  %-46s %10d %s' % m)


main()
