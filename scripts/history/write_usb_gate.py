#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Write the repacked payload to the USB stick and prove it landed."""

import hashlib
import os
import shutil

SRC = r'C:/tmp_apfs/payload-gate.bin'
DST = r'G:/payload.bin'
BACKUP = r'C:/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out/payload-before-gate.bin'

def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()

if not os.path.exists(BACKUP):
    shutil.copyfile(DST, BACKUP)
    print('backup', BACKUP, sha(BACKUP)[:16])

data = open(SRC, 'rb').read()
print('source', len(data), sha(SRC)[:16])

with open(DST, 'wb', buffering=0) as f:
    f.write(data)
    f.flush()
    os.fsync(f.fileno())

back = sha(DST)
print('usb   ', os.path.getsize(DST), back[:16])
assert back == sha(SRC), 'read-back differs'
print('OK: payload on the stick is the new one')
