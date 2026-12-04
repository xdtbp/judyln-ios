#!/bin/bash
D=/root/sda-boot/rootx/lib/libredwoodmetal.dylib
ls -la "$D"
python3 - "$D" <<'PY'
import sys
d = open(sys.argv[1], 'rb').read()
for s in [b"metal_profile stays at the default", b"RedwoodMetalDevice", b"feature profile"]:
    print(" ", s.decode(), d.count(s))
PY
