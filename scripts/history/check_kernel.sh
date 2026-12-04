#!/bin/bash
M=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/BUILD/obj/DEVELOPMENT_ARM64_BCM2837/mach.development.bcm2837
ls -la "$M"
python3 - "$M" <<'PY'
import sys
d = open(sys.argv[1], 'rb').read()
print("size", len(d))
for s in [b"the ring is full and the core stopped reading it",
          b"the completion write never reaches memory",
          b"not waiting for it before unmapping any more",
          b"IOVA 0 is a page of zeros"]:
    print("  ", s.decode()[:45], "FOUND" if s in d else "MISSING")
PY
