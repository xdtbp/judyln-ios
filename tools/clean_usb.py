# -*- coding: utf-8 -*-
"""
Clean the boot USB stick after every payload write.

    python H:/xxnnuu/tools/clean_usb.py            # dry-run: list only
    python H:/xxnnuu/tools/clean_usb.py --apply    # archive, then remove

Why this exists
---------------
* klog.txt is written without truncation. Leftover lines from an older boot make the next
  analysis look like a crash that never happened (this cost us several rounds already).
* Every iteration used to leave another payload-*.bin on the stick. Dozens of stale images
  make it easy to boot the wrong one -- which is exactly how the 19:42 build never got tested.

What survives
-------------
  payload.bin (current, GLES baseline since 2026-11-06 12:35),
  payload-previous.bin (one rolling predecessor -- right now the final Metal build),
  loader.efi / judyln-run.efi / judyln.tag / both spare loaders, README-启动盘说明.txt

The old payload-gles.bin stand-by is gone: GLES is the live path now, and keeping a second
copy of the same 29 MB image on the stick only invites booting the wrong one. The Metal
build lives on as payload-previous.bin and in H:/xxnnuu/归档_metalapi/payload/.

Everything else that is a payload-*.bin, plus the loader's per-boot logs/probes, is archived
to H:/xxnnuu (logs -> logs/usb-<timestamp>/, images -> out/usb-archive/ when no identical
copy already exists on disk) and then deleted. FAT32 removable media has no Recycle Bin, so
the archive is the only undo -- it is verified before anything is removed.
"""
import os
import sys
import shutil
import hashlib
import datetime

USB = 'G:/'
OUT = 'H:/xxnnuu/out'
ARCHIVE = 'H:/xxnnuu/out/usb-archive'
LOGS = 'H:/xxnnuu/logs'
ZIP_PAYLOADS = 'H:/xxnnuu/lg-g7-progress/lg-g7-progress-2026-11-04/payloads'

KEEP = {
    'payload.bin',
    'payload-previous.bin',
    'loader.efi',
    'judyln-run.efi',
    'slotsw.efi',
    'boot.mode',
    'judyln.tag',
    'loader-clear.efi',
    'loader-truncate.efi',
    'README-启动盘说明.txt',
}

BOOT_LOGS = {
    'klog.txt', 'klog-full.txt', 'loader-log.txt', 'status.txt', 'memmap.txt', 'vols.txt',
    'stage.txt', 'plat.txt', 'test.txt', 'logfs-simpleinit.cfg',
    'part3-verinfo.bin', 'part4-verinfo.bin', 'charge.log',
}
# klog-full.txt 是 loader 增量追加的「全程不截断」完整日志，可能几十 MB。
# 每次写新 payload 前照例归档到 logs/usb-<时间戳>/ 再从 U 盘删掉，避免下次启动混入旧行。


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def disk_index():
    """size -> set of sha256, for payload images already kept on the hard disk."""
    idx = {}
    for folder in (OUT, ARCHIVE, ZIP_PAYLOADS):
        if not os.path.isdir(folder):
            continue
        for name in os.listdir(folder):
            p = os.path.join(folder, name)
            if not os.path.isfile(p) or not name.endswith('.bin'):
                continue
            try:
                sz = os.path.getsize(p)
            except OSError:
                continue
            idx.setdefault(sz, set()).add(sha(p))
    return idx


def main():
    apply = '--apply' in sys.argv
    if not os.path.isfile(USB + 'payload.bin'):
        print('ERROR: G:/payload.bin missing -- is the stick plugged in?')
        return 2

    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    names = sorted(n for n in os.listdir(USB) if os.path.isfile(os.path.join(USB, n)))
    images, logs, unknown = [], [], []
    for n in names:
        if n in KEEP:
            continue
        if n in BOOT_LOGS:
            logs.append(n)
        elif n.startswith('payload-') and n.endswith('.bin'):
            images.append(n)
        elif n.lower().endswith(('.log', '.txt', '.cfg')) or (
                n.endswith('.bin') and os.path.getsize(os.path.join(USB, n)) < 1024 * 1024):
            logs.append(n)          # any other small loader probe
        else:
            unknown.append(n)

    print('=== U 盘清理 %s ===' % ('执行' if apply else '预演（加 --apply 才删除）'))
    print('保留 %d 个：%s' % (len(KEEP & set(names)), ', '.join(sorted(KEEP & set(names)))))
    print('待清理过期固件 %d 个：' % len(images))
    for n in images:
        print('   %-32s %10d B' % (n, os.path.getsize(USB + n)))
    print('待清理日志/引导产物 %d 个：' % len(logs))
    for n in logs:
        print('   %-32s %10d B' % (n, os.path.getsize(USB + n)))
    if unknown:
        print('未识别、默认保留：', ', '.join(unknown))
    freed = sum(os.path.getsize(USB + n) for n in images + logs)
    print('可释放 %.1f MB' % (freed / 1024.0 / 1024.0))
    if not apply:
        print('\n预演结束，未改动任何文件。')
        return 0

    # 1) archive the boot logs (always: they are small and diagnostically valuable)
    logdir = os.path.join(LOGS, 'usb-' + stamp)
    os.makedirs(logdir, exist_ok=True)
    for n in logs:
        shutil.copy2(USB + n, os.path.join(logdir, n))
        assert os.path.getsize(os.path.join(logdir, n)) == os.path.getsize(USB + n)
    print('\n日志已归档 -> %s (%d 个)' % (logdir, len(logs)))

    # 2) make sure every stale image already has an identical copy on the hard disk
    idx = disk_index()
    copied = 0
    os.makedirs(ARCHIVE, exist_ok=True)
    for n in images:
        p = USB + n
        s, z = sha(p), os.path.getsize(p)
        if s in idx.get(z, set()):
            continue
        shutil.copy2(p, os.path.join(ARCHIVE, n))
        assert sha(os.path.join(ARCHIVE, n)) == s, '归档校验失败: ' + n
        copied += 1
    print('过期固件：%d 个硬盘已有同 sha 备份，%d 个补归档 -> %s' % (
        len(images) - copied, copied, ARCHIVE))

    # 3) delete, then verify every keeper is still intact
    before = {n: sha(USB + n) for n in KEEP if os.path.isfile(USB + n)}
    for n in images + logs:
        os.remove(USB + n)
    for n, s in before.items():
        assert os.path.isfile(USB + n) and sha(USB + n) == s, '保留文件损坏: ' + n
    print('已删除 %d 个文件，释放 %.1f MB；%d 个保留文件 sha 复验通过' % (
        len(images) + len(logs), freed / 1024.0 / 1024.0, len(before)))
    print('剩余文件：')
    for n in sorted(x for x in os.listdir(USB) if os.path.isfile(os.path.join(USB, x))):
        print('   %-32s %10d B' % (n, os.path.getsize(USB + n)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
