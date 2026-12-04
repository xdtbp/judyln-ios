#!/usr/bin/env python3
# 打包：新内核 + 新 cmdline（-v + cpus=8 + gl=1）
import struct, hashlib, subprocess, sys

OUT = "/mnt/c/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out"

# 1) 取新内核
subprocess.run(["cp",
    "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/BUILD/obj/DEVELOPMENT_ARM64_BCM2837/mach.development.bcm2837",
    OUT + "/kernel-cpu-gpu.macho"], check=True)

newk = open(OUT + "/kernel-cpu-gpu.macho", "rb").read()
print("new kernel:", len(newk), "sha", hashlib.sha256(newk).hexdigest()[:16])

# 2) 从已知可用的 payload 取 bootdisk/ramdisk，替换 kernel + cmdline
src = OUT + "/payload-gl0-1core.bin"
d = open(src, "rb").read()
m, s = struct.unpack_from("<II", d, 0)
assert m == 0x50554E58
entries, order = {}, []
off = 8
while off < 8 + s:
    n, sz, _ = struct.unpack_from("<16sII", d, off); n = n.split(b"\0")[0].decode(); off += 24
    entries[n] = d[off:off+sz]; off += sz; off += (-sz) % 16
    if not n: break
    order.append(n)

old_cmd = entries["cmdline"].rstrip(b"\0").decode()
new_cmd = "-v " + old_cmd.replace(" gl=0", " gl=1") + " cpus=8"
print("旧 cmdline:", old_cmd)
print("新 cmdline:", new_cmd)

entries["kernel"] = newk
entries["cmdline"] = new_cmd.encode() + b"\0"

def add(b, n, x):
    return b + struct.pack("<16sII", n.encode(), len(x), 0) + x + b"\0" * (-len(x) % 16)

body = b""
for n in order:
    body = add(body, n, entries[n])
body += b"\0" * 24
out = struct.pack("<II", 0x50554E58, len(body)) + body

open(OUT + "/payload-cpu-gpu.bin", "wb").write(out)
print("payload:", len(out), "sha", hashlib.sha256(out).hexdigest()[:16])
