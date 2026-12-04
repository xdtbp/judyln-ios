#!/bin/bash
# Compare the two rebuilt dylibs against the ones in the current on-device ramdisk.
# A string present only in the OLD library is a possible regression; on this port those
# are almost always binary noise, so we print them for inspection.
set -u
B=/root/dipper-xnu/work/hackios
IMG=/root/sda-boot/rd-v6.apfs
NEW=/mnt/h/xxnnuu/out/build-latest
WORK=/mnt/h/xxnnuu/out/cmp-v6
mkdir -p "$WORK"

for n in libredwood.dylib libredwood-compass.dylib; do
    python3 "$B/tools/apfs/apfs.py" cat "$IMG" "/lib/$n" > "$WORK/old-$n" 2>/dev/null
    cp "$NEW/$n" "$WORK/new-$n"
    strings "$WORK/old-$n" | sort -u > "$WORK/old.s"
    strings "$WORK/new-$n" | sort -u > "$WORK/new.s"
    echo "=== $n ==="
    echo "  old $(stat -c%s "$WORK/old-$n") B / $(wc -l < "$WORK/old.s") unique strings"
    echo "  new $(stat -c%s "$WORK/new-$n") B / $(wc -l < "$WORK/new.s") unique strings"
    echo "  -- only in OLD (regression candidates) --"
    comm -23 "$WORK/old.s" "$WORK/new.s" | head -20
    echo "  count: $(comm -23 "$WORK/old.s" "$WORK/new.s" | wc -l)"
    echo "  -- notable additions --"
    comm -13 "$WORK/old.s" "$WORK/new.s" | grep -iE "daemons:|HID client of type|clock tick|authorisation changed|delegate candidate|event server is not ready" | head -12
    echo ""
done
