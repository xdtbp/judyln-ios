#!/usr/bin/env python3
# Compare two APFS images file by file (byte content, not packing details).
import hashlib, subprocess, sys

APFS = '/root/dipper-xnu/work/hackios/tools/apfs/apfs.py'
A = sys.argv[1]
B = sys.argv[2]


def listing(img):
    out = subprocess.run([sys.executable, APFS, 'tree', img],
                         capture_output=True).stdout.decode('utf-8', 'replace')
    files, dirs = set(), set()
    for line in out.split('\n'):
        line = line.strip()
        if not line.startswith('/'):
            continue
        if line.endswith('/'):
            dirs.add(line)
        else:
            files.add(line)
    return files, dirs


def cat(img, path):
    return subprocess.run([sys.executable, APFS, 'cat', img, path],
                          capture_output=True).stdout


fa, da = listing(A)
fb, db = listing(B)
print('A: %d files / %d dirs' % (len(fa), len(da)))
print('B: %d files / %d dirs' % (len(fb), len(db)))

only_a = sorted(fa - fb)
only_b = sorted(fb - fa)
if only_a:
    print('\nonly in A:')
    for p in only_a:
        print('  ', p)
if only_b:
    print('\nonly in B:')
    for p in only_b:
        print('  ', p)

same = 0
diff = []
for p in sorted(fa & fb):
    if hashlib.sha256(cat(A, p)).digest() == hashlib.sha256(cat(B, p)).digest():
        same += 1
    else:
        diff.append(p)

print('\nidentical content: %d   differing: %d' % (same, len(diff)))
for p in diff:
    print('  DIFF ', p)

missing_dirs = sorted(da ^ db)
if missing_dirs:
    print('\ndir set differs:')
    for p in missing_dirs:
        print('  ', p, '(only A)' if p in da else '(only B)')
