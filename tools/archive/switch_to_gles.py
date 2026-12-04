"""Switch the stick from the Metal build back to the verified GLES baseline.

Order matters (the project convention): roll the current payload.bin into
payload-previous.bin first, then write the new one through a temp file so a
power cut cannot leave a half-written payload behind.
"""
import hashlib
import os
import shutil

USB = 'G:/'
SRC = 'H:/xxnnuu/out/payload-safe.bin'   # 007ace02, the verified GLES baseline
WANT = '007ace026f0f2969'


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def main():
    assert sha(SRC).startswith(WANT), 'source is not the GLES baseline'

    cur = USB + 'payload.bin'
    prev = USB + 'payload-previous.bin'
    gles = USB + 'payload-gles.bin'
    tmp = USB + 'payload.new'

    print('current payload.bin  sha %s  %d B' % (sha(cur)[:16], os.path.getsize(cur)))

    # 1) the Metal build that is live right now becomes the rollback point
    shutil.copyfile(cur, prev)
    with open(prev, 'rb+') as f:
        os.fsync(f.fileno())
    assert sha(prev) == sha(cur), 'previous copy does not match'
    print('rolled payload.bin -> payload-previous.bin  sha %s' % sha(prev)[:16])

    # 2) write the GLES baseline through a temp file
    shutil.copyfile(SRC, tmp)
    with open(tmp, 'rb+') as f:
        os.fsync(f.fileno())
    got = sha(tmp)
    assert got.startswith(WANT), 'temp write corrupted: %s' % got[:16]
    print('wrote payload.new  sha %s  %d B' % (got[:16], os.path.getsize(tmp)))

    # 3) swap it in, and drop the now-redundant cold standby
    os.remove(cur)
    os.rename(tmp, cur)
    print('payload.new -> payload.bin')

    if os.path.isfile(gles):
        if sha(gles).startswith(WANT):
            os.remove(gles)
            print('removed payload-gles.bin (identical to the new payload.bin)')
        else:
            print('kept payload-gles.bin (content differs, not removing)')

    # 4) read it all back
    final = sha(cur)
    assert final.startswith(WANT), 'final payload.bin is wrong: %s' % final[:16]
    print('\npayload.bin          %s  %d B' % (final[:16], os.path.getsize(cur)))
    print('payload-previous.bin %s  %d B' % (sha(prev)[:16], os.path.getsize(prev)))


main()
