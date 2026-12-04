#!/usr/bin/env python3
"""给 xnuloader/loader.c 加 bootdisk 条目：payload 里携带引导盘数据，loader 把它复制到 resident 区(md0)。"""
from pathlib import Path

p = Path("/root/dipper-xnu/work/hackios/xnuloader/loader.c")
t = p.read_text(encoding="utf-8", errors="surrogateescape")

# 1) payload_info 结构加 bootdisk 字段
old = '\tuint64_t resident_rd;           /* size of a root image the host put at the resident address */'
new = '''\tuint64_t resident_rd;           /* size of a root image the host put at the resident address */
\tconst uint8_t *bootdisk;         /* a small root image the payload carries, copied to the resident address */
\tuint32_t bootdisk_size;'''
assert old in t, "anchor1"
t = t.replace(old, new, 1)

# 2) parse_payload 加 bootdisk 解析
old = '''\t\t} else if (str_eq(e->name, "rdres")) {
\t\t\tpi->resident_rd = parse_number(text, 16); /* e.g. loaded there by QEMU; see RESIDENT_RD_OFFSET */'''
new = '''\t\t} else if (str_eq(e->name, "rdres")) {
\t\t\tpi->resident_rd = parse_number(text, 16); /* e.g. loaded there by QEMU; see RESIDENT_RD_OFFSET */
\t\t} else if (str_eq(e->name, "bootdisk")) {
\t\t\tpi->bootdisk = p + sizeof(*e);         /* a root image to copy to the resident address */
\t\t\tpi->bootdisk_size = e->size;'''
assert old in t, "anchor2"
t = t.replace(old, new, 1)

# 3) resident 布局：有 bootdisk 时用它的数据 + 复制到 resident 区
old = '''\tif (pi.resident_rd != 0) {
\t\tresident_rd_size = pi.resident_rd;
\t}
\tif (resident_rd_size != 0) {'''
new = '''\tif (pi.resident_rd != 0) {
\t\tresident_rd_size = pi.resident_rd;
\t}
\tif (pi.bootdisk != NULL && pi.bootdisk_size != 0) {
\t\tresident_rd_size = pi.bootdisk_size;
\t}
\tif (resident_rd_size != 0) {'''
assert old in t, "anchor3"
t = t.replace(old, new, 1)

# 4) 复制 bootdisk 数据到 res_pa（在检查 overlap 之后、分支之前）
old = '''\t\tif (kern_hi + rd_size > res_pa) {
\t\t\tprint("kernel and ramdisk overlap the resident image\\n");
\t\t\treturn 0;
\t\t}
\t\tif (rd_size == 0) {'''
new = '''\t\tif (kern_hi + rd_size > res_pa) {
\t\t\tprint("kernel and ramdisk overlap the resident image\\n");
\t\t\treturn 0;
\t\t}
\t\tif (pi.bootdisk != NULL && pi.bootdisk_size != 0) {
\t\t\tmemset((void *)res_pa, 0, res_size);
\t\t\tmemcpy((void *)res_pa, pi.bootdisk, pi.bootdisk_size);
\t\t\tprint("bootdisk copied to resident address %x size %x\\n", (uint64_t)res_pa, (uint64_t)pi.bootdisk_size);
\t\t}
\t\tif (rd_size == 0) {'''
assert old in t, "anchor4"
t = t.replace(old, new, 1)

p.write_text(t, encoding="utf-8", errors="surrogateescape")
print("patched loader.c: bootdisk entry")
