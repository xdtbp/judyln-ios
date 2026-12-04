#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""jbootimg - judyln boot.img 拆包 / 校验 / 重打包 / 注入 DXE 驱动

针对 Renegade edk2-sdm845 的 A-only boot 镜像布局：
    [Android boot v1 header, 2048B]
    [kernel 区: gzip(BootShim 32KiB || FV 0x5F8000) || 追加 FDT]
    [ramdisk 区, 1 字节占位]
    [second 区, 空]

用法:
    python jbootimg.py info   boot-judyln.img
    python jbootimg.py verify boot-judyln.img
    python jbootimg.py unpack boot-judyln.img -o work/
    python jbootimg.py repack work/ -o out.img
    python jbootimg.py inject boot-judyln.img --efi XnuLoaderDxe.efi \
        --name "XNU Loader" -o boot-judyln-xnu.img

只用标准库，不依赖 mkbootimg / edk2。
"""
import argparse
import gzip
import hashlib
import lzma
import struct
import sys
import uuid
import zlib
from pathlib import Path

PAGE_DEFAULT = 2048
FV_SIG = b"_FVH"
FV_SIG_OFF = 0x28  # Signature 相对 FV 头起点的偏移

LZMA_GUID = uuid.UUID("ee4e5898-3914-4259-9d6e-dc7bd79403cf")
FVI_GUID = uuid.UUID("9e21fd93-9c72-4c15-8c4b-e77f1db2d792")

SEC_PE32 = 0x10
SEC_UI = 0x15
SEC_GUID_DEFINED = 0x02
SEC_FV_IMAGE = 0x19
SEC_COMPRESSION = 0x01
FFS_FILETYPE_DRIVER = 0x07
FFS_FILETYPE_APPLICATION = 0x09
FFS_FILETYPE_FV_IMAGE = 0x0B
FFS_ATTR_CHECKSUM = 0x40


def align(v, a):
    return (v + a - 1) // a * a


def u24(b, o):
    return b[o] | (b[o + 1] << 8) | (b[o + 2] << 16)


def p24(v):
    return bytes((v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF))


# --------------------------------------------------------------------------
# Android boot image
# --------------------------------------------------------------------------
class BootImage:
    def __init__(self, data: bytes):
        if data[:8] != b"ANDROID!":
            raise ValueError("不是 Android boot 镜像（magic 不符）")
        (self.magic, self.kernel_size, self.kernel_addr, self.ramdisk_size,
         self.ramdisk_addr, self.second_size, self.second_addr,
         self.tags_addr, self.page_size, self.header_version,
         self.os_version) = struct.unpack_from("<8s10I", data, 0)
        self.name = data[48:64].split(b"\x00")[0]
        self.cmdline = data[64:576].split(b"\x00")[0]
        self.id = data[576:608]
        self.extra_cmdline = data[608:1632].split(b"\x00")[0]
        self.raw = data
        off = self.page_size
        self.kernel = data[off:off + self.kernel_size]
        off += align(self.kernel_size, self.page_size)
        self.ramdisk = data[off:off + self.ramdisk_size]
        off += align(self.ramdisk_size, self.page_size)
        self.second = data[off:off + self.second_size]
        self.tail = data[off + align(self.second_size, self.page_size):]

    # gzip 流 + 追加的 FDT
    def inflate(self):
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        fv = d.decompress(self.kernel)
        dtb = d.unused_data
        return fv, dtb

    def calc_id(self):
        h = hashlib.sha1()
        for blob, size in ((self.kernel, self.kernel_size),
                           (self.ramdisk, self.ramdisk_size),
                           (self.second, self.second_size)):
            h.update(blob)
            h.update(struct.pack("<I", size))
        return h.digest()

    def id_matches(self):
        # id 字段是 32 字节（SHA1 只有 20 字节，后 12 字节保留为 0），
        # 直接拿 32 字节去比永远不相等。
        return self.id[:len(self.calc_id())] == self.calc_id()


# --------------------------------------------------------------------------
# FV / FFS 解析
# --------------------------------------------------------------------------
class FirmwareVolume:
    def __init__(self, buf: bytes, off: int):
        if buf[off + FV_SIG_OFF:off + FV_SIG_OFF + 4] != FV_SIG:
            raise ValueError("偏移 %#x 处不是固件卷" % off)
        self.buf = buf
        self.off = off
        self.guid = uuid.UUID(bytes_le=buf[off + 16:off + 32])
        self.length = struct.unpack_from("<Q", buf, off + 32)[0]
        self.attr = struct.unpack_from("<I", buf, off + 44)[0]
        self.hdr_len = struct.unpack_from("<H", buf, off + 48)[0]
        self.checksum = struct.unpack_from("<H", buf, off + 50)[0]
        self.revision = buf[off + 55]
        self.block_map = []
        p = off + 56
        while p + 8 <= off + self.hdr_len:
            n, sz = struct.unpack_from("<II", buf, p)
            if n == 0 and sz == 0:
                break
            self.block_map.append((n, sz))
            p += 8

    @property
    def end(self):
        return self.off + self.length

    def files(self):
        out = []
        p = self.off + self.hdr_len
        while p + 24 <= self.end:
            if self.buf[p:p + 16] == b"\xff" * 16:
                p += 8
                continue
            ic = struct.unpack_from("<H", self.buf, p + 16)[0]
            ftype = self.buf[p + 18]
            attr = self.buf[p + 19]
            size = u24(self.buf, p + 20)
            if 24 <= size <= self.end - p and ftype <= 0x14:
                out.append(FfsFile(self.buf, p, size, ftype, attr, ic))
                p = align(p + size, 8)
            else:
                p += 8
        return out

    def free_regions(self):
        marks = sorted((f.off, f.size) for f in self.files())
        regions = []
        cur = self.off + self.hdr_len
        for o, s in marks:
            if o > cur:
                regions.append((cur, o - cur))
            cur = max(cur, align(o + s, 8))
        if cur < self.end:
            regions.append((cur, self.end - cur))
        return [(o, s) for o, s in regions if s >= 0x1000]

    def checksum_ok(self):
        # FV 头校验：全部 16 位字（含校验字段）求和 == 0
        b = self.buf[self.off:self.off + self.hdr_len]
        s = sum(struct.unpack("<%dH" % (len(b) // 2), b)) & 0xFFFF
        return s == 0

    def header_checksum(self):
        b = bytearray(self.buf[self.off:self.off + self.hdr_len])
        b[50] = b[51] = 0
        s = 0
        for i in range(0, len(b), 2):
            s += b[i] | (b[i + 1] << 8)
        return (-s) & 0xFFFF


class FfsFile:
    def __init__(self, buf, off, size, ftype, attr, ic):
        self.buf = buf
        self.off = off
        self.size = size
        self.type = ftype
        self.attr = attr
        self.ic = ic
        self.guid = uuid.UUID(bytes_le=buf[off:off + 16])
        self.header_ck = buf[off + 16]
        self.file_ck = buf[off + 17]

    def header_checksum_ok(self):
        # PI 规范：计算时 HeaderChecksum、FileChecksum、State 三字节视为 0，
        # 结论等价于「把 FileChecksum 与 State 清零后整头 8 位求和 == 0」
        b = bytearray(self.buf[self.off:self.off + 24])
        b[17] = 0
        b[23] = 0
        return (sum(b) & 0xFF) == 0

    def sections(self):
        out = []
        p = self.off + 24
        end = self.off + self.size
        while p + 4 <= end:
            size = u24(self.buf, p)
            stype = self.buf[p + 3]
            if size < 4:
                break
            out.append(Section(self.buf, p, size, stype))
            p = align(p + size, 4)
        return out


class Section:
    def __init__(self, buf, off, size, stype):
        self.buf = buf
        self.off = off
        self.size = size
        self.type = stype

    def guid(self):
        if self.type != SEC_GUID_DEFINED:
            return None
        return uuid.UUID(bytes_le=self.buf[self.off + 4:self.off + 20])

    def data_offset(self):
        if self.type != SEC_GUID_DEFINED:
            return 4
        return struct.unpack_from("<H", self.buf, self.off + 20)[0]

    def payload(self):
        return self.buf[self.off + self.data_offset():self.off + self.size]


# --------------------------------------------------------------------------
# 组合结构
# --------------------------------------------------------------------------
def locate_outer_fv(fv_buf):
    i = fv_buf.find(FV_SIG)
    if i < 0:
        raise ValueError("未找到固件卷签名 _FVH")
    return FirmwareVolume(fv_buf, i - FV_SIG_OFF)


def locate_lzma_inner(outer: FirmwareVolume):
    for f in outer.files():
        if f.type != FFS_FILETYPE_FV_IMAGE:
            continue
        for s in f.sections():
            if s.type == SEC_GUID_DEFINED and s.guid() == LZMA_GUID:
                return f, s
    raise ValueError("未找到内层 LZMA 固件卷")


def lzma_decompress(payload: bytes):
    props = payload[0]
    dict_size = struct.unpack_from("<I", payload, 1)[0]
    usize = struct.unpack_from("<Q", payload, 5)[0]
    d = lzma.LZMADecompressor(lzma.FORMAT_ALONE)
    out = d.decompress(payload)
    return out, props, dict_size, usize


def lzma_compress(data: bytes, props: int, dict_size: int):
    lc = props % 9
    rest = props // 9
    lp = rest % 5
    pb = rest // 5
    filters = [{
        "id": lzma.FILTER_LZMA1,
        "dict_size": dict_size,
        "lc": lc, "lp": lp, "pb": pb,
        "mode": lzma.MODE_NORMAL,
        "nice_len": 128,
        "mf": lzma.MF_BT4,
        "depth": 0,
    }]
    blob = lzma.compress(data, format=lzma.FORMAT_ALONE, filters=filters)
    blob = bytearray(blob)
    blob[5:13] = struct.pack("<Q", len(data))
    return bytes(blob)


def build_ffs(guid: uuid.UUID, ftype: int, sections: bytes, attr=0):
    size = 24 + len(sections)
    hdr = bytearray(24)
    hdr[0:16] = guid.bytes_le
    hdr[16] = 0                              # HeaderChecksum
    hdr[17] = 0                              # FileChecksum，先置 0 参与计算
    hdr[18] = ftype
    hdr[19] = attr
    hdr[20:23] = p24(size)
    hdr[23] = 0                              # State 参与计算时视为 0
    s = sum(hdr) & 0xFF
    hdr[16] = (0x100 - s) & 0xFF
    hdr[17] = (sum(sections) & 0xFF) if (attr & FFS_ATTR_CHECKSUM) else 0xAA
    hdr[23] = 0xF8  # 与卷内其它文件一致的 State（erase polarity 下的 DATA_VALID）
    return bytes(hdr) + sections


def build_section(stype, payload):
    """构造一个 EFI_COMMON_SECTION_HEADER 段。

    规范要求每个段的起始地址 4 字节对齐，所以段尾要补 0 —— 补的字节不计入
    Size 字段，但要计入 FFS 文件大小。名字长度不同会让 UI 段长度不同
    （"MmcDxe" 是 18 字节），不补的话后面的 PE32 段就错位，固件卷解析器会
    读到一个非法的段类型。
    """
    size = 4 + len(payload)
    raw = p24(size) + bytes((stype,)) + payload
    return raw + b"\x00" * ((-len(raw)) % 4)


def fv_replace_file(fv: FirmwareVolume, target, blobs, block_size=0x1000, to_end=False):
    """用 blobs 覆盖 target 所在区域，让固件卷的**文件个数保持不变**。

    为什么需要这个：judyln 的 `SimpleInitMain` 在枚举固件卷里的文件时会越界崩
    （实测 80 个文件正常、81 个文件就在 SimpleInitMain 里抛 Synchronous Exception）。
    所以往卷里"追加"文件这条路走不通，只能"替换"。

    to_end=True 时把 target 到卷尾的整段都当成可写区：先依次放 blobs，
    剩下的填 FF。因为 FF 会被遍历器当作"卷已结束"，所以只有排在 target
    之前的文件 + 新放的 blobs 会被枚举到 —— 用它来精确控制文件个数。

    FV 的 FvLength、block map、header 校验和**都不变**，
    前缀里的总长字段也不用动 —— 结构上和原始镜像完全等价。

    返回 (新字节, 实际放置偏移, 剩余空闲字节数)。
    """
    prefix = bytes(fv.buf[:fv.off])
    body = bytearray(fv.buf[fv.off:fv.end])
    rel = target.off - fv.off
    end_rel = len(body) if to_end else rel + target.size

    p = rel
    for blob in blobs:
        nb = align(len(blob), 8)
        if p + nb > end_rel:
            raise SystemExit(
                "替换目标 0x%x 的空间不够：需要 %d 字节，只剩 %d"
                % (target.off, nb, end_rel - p)
            )
        body[p:p + len(blob)] = blob
        if nb > len(blob):
            body[p + len(blob):p + nb] = b"\xff" * (nb - len(blob))
        p += nb

    if p < end_rel:
        body[p:end_rel] = b"\xff" * (end_rel - p)

    return prefix + bytes(body), target.off, end_rel - p


def fv_append_file(fv: FirmwareVolume, blob: bytes, block_size=0x1000):
    """把 FFS 文件放进固件卷，返回 (新字节, 放置偏移, 新的 FV 长度)。

    **必须保留 FV 之前的前缀。** 这个固件卷内的 FV 并不是从解压数据偏移 0 开始的：
    解压后的前 8 字节是 `ff ff ff 17` + 一个 32 位总长，正好等于 8 + FvLength。
    （`ff ff ff` 是扩展长度标记，`0x17` 是 EFI_SECTION_FIRMWARE_VOLUME_IMAGE。）
    早期版本从这里截断，把 FV 整体前移 8 字节，固件就找不到卷了 —— 现象是所有
    DXE 驱动都不加载，屏幕只剩 logo 和版本号。
    """
    prefix = bytes(fv.buf[:fv.off])
    regions = fv.free_regions()
    need = align(len(blob), 8)
    placed = None
    for off, size in regions:
        if size >= need:
            placed = off
            break
    if placed is None:
        print("  ! 固件卷内剩余空间不足，卷将增长 %d 字节" % need)
    old_len = fv.length
    new_len = fv.length
    body = bytearray(fv.buf[fv.off:fv.end])
    if placed is not None:
        rel = placed - fv.off
    else:
        rel = align(len(body), 8)
        new_len = align(rel + need, block_size)
        body.extend(b"\xff" * (new_len - len(body)))
    body[rel:rel + len(blob)] = blob
    # 头部更新
    struct.pack_into("<Q", body, 32, new_len)
    if fv.block_map and fv.block_map[0][1]:
        nb = new_len // fv.block_map[0][1]
        struct.pack_into("<I", body, 56, nb)
    body[50] = body[51] = 0
    s = 0
    for i in range(0, fv.hdr_len, 2):
        s += body[i] | (body[i + 1] << 8)
    struct.pack_into("<H", body, 50, (-s) & 0xFFFF)

    out = bytearray(prefix + bytes(body))
    # 前缀里的总长字段跟着 FV 长度走（= 前缀长度 + FvLength）。
    if len(prefix) >= 8 and prefix[:4] == b"\xff\xff\xff\x17" and new_len != old_len:
        total = len(prefix) + new_len
        struct.pack_into("<I", out, 4, total)
        print("  前缀总长: 0x%x -> 0x%x" % (struct.unpack_from("<I", prefix, 4)[0], total))
    return bytes(out), placed if placed is not None else fv.off + rel, new_len


def splice(outer_buf, outer: FirmwareVolume, target, new_image_bytes):
    """把重压后的内层卷写回外层卷，返回新的 0x600000 缓冲区。"""
    body = bytearray(outer_buf)
    fo = target.off
    file_size = 24 + len(new_image_bytes)
    old_size = target.size
    body[fo + 20:fo + 23] = p24(file_size)
    body[fo + 16] = 0
    body[fo + 17] = 0xAA
    state = body[fo + 23]
    hdr = bytearray(body[fo:fo + 24])
    hdr[16] = hdr[17] = hdr[23] = 0
    body[fo + 16] = (0x100 - (sum(hdr) & 0xFF)) & 0xFF
    body[fo + 23] = state
    start = fo + 24
    body[start:start + len(new_image_bytes)] = new_image_bytes
    rest = start + len(new_image_bytes)
    if rest < outer.end:
        body[rest:outer.end] = b"\xff" * (outer.end - rest)
    print("  重写固件卷镜像文件 @0x%x: 0x%x -> 0x%x" % (fo, old_size, file_size))
    return bytes(body)


# --------------------------------------------------------------------------
# 命令
# --------------------------------------------------------------------------
def cmd_info(img: BootImage):
    print("文件大小        : %d 字节" % len(img.raw))
    print("页大小 / 头版本 : %d / %d" % (img.page_size, img.header_version))
    print("kernel_size     : %d  (0x%x)" % (img.kernel_size, img.kernel_size))
    print("ramdisk_size    : %d" % img.ramdisk_size)
    print("second_size     : %d" % img.second_size)
    print("cmdline         : %r" % img.cmdline)
    print("id (头内)       : %s" % img.id.hex())
    print("id (重算)       : %s  %s" % (img.calc_id().hex(),
          "一致" if img.id_matches() else "不一致（构建器自填，ABL 在已解锁设备上不校验）"))
    fv_buf, dtb = img.inflate()
    print("解压后          : %d 字节 (0x%x)" % (len(fv_buf), len(fv_buf)))
    print("追加 FDT        : %d 字节, magic %s, size %d" %
          (len(dtb), dtb[:4].hex(), struct.unpack_from(">I", dtb, 4)[0]))
    shim = fv_buf.find(b"ARMd")
    print("BootShim        : ARMd @ 0x%x" % shim)
    outer = locate_outer_fv(fv_buf)
    print("外层固件卷      : @0x%x, 长度 0x%x, 头 0x%x, 块 %s, 校验 %s" %
          (outer.off, outer.length, outer.hdr_len, outer.block_map,
           "OK" if outer.checksum_ok() else "异常"))
    print("外层文件        : %d" % len(outer.files()))
    for f in outer.files():
        print("  %-40s type 0x%02x size 0x%x" % (f.guid, f.type, f.size))
    print("外层空余        : %s" %
          [("%#x" % o, "%#x" % s) for o, s in outer.free_regions()])
    fimg, sec = locate_lzma_inner(outer)
    inner, props, dict_size, usize = lzma_decompress(sec.payload())
    print("内层固件卷      : %d 字节 (0x%x), LZMA props 0x%02x dict 0x%x" %
          (len(inner), len(inner), props, dict_size))
    print("压缩段占用      : 0x%x / 外层可用 0x%x" %
          (sec.size, outer.length))
    fv_in = FirmwareVolume(inner, inner.find(FV_SIG) - FV_SIG_OFF)
    files = fv_in.files()
    print("内层文件        : %d, 校验 %s" %
          (len(files), "OK" if fv_in.checksum_ok() else "异常"))
    bad = [f for f in files if not f.header_checksum_ok()]
    print("文件头校验失败  : %d" % len(bad))
    print("内层空余        : %s" %
          [("%#x" % o, "%#x" % s) for o, s in fv_in.free_regions()])


def cmd_verify(img: BootImage):
    ok = True

    def chk(cond, msg):
        nonlocal ok
        print(("  [ok]   " if cond else "  [FAIL] ") + msg)
        ok = ok and cond

    if img.id_matches():
        print("  [ok]   boot 头 SHA1 id 与 AOSP 口径一致")
    else:
        print("  [note] 头内 id 为构建器自填（ABL 在已解锁设备上不校验），重打包时按 AOSP 口径重算")
    fv_buf, dtb = img.inflate()
    chk(len(fv_buf) == 0x600000, "解压长度 == 0x600000")
    chk(dtb[:4] == b"\xd0\x0d\xfe\xed", "追加 FDT magic 正确")
    chk(struct.unpack_from(">I", dtb, 4)[0] == len(dtb), "FDT total_size 与长度一致")
    outer = locate_outer_fv(fv_buf)
    chk(outer.checksum_ok(), "外层 FV 头校验和 == 0")
    fimg, sec = locate_lzma_inner(outer)
    inner, props, dict_size, usize = lzma_decompress(sec.payload())
    chk(len(inner) == usize, "内层卷长度与 LZMA 头一致 (%d)" % len(inner))
    fv_in = FirmwareVolume(inner, inner.find(FV_SIG) - FV_SIG_OFF)
    chk(fv_in.checksum_ok(), "内层 FV 头校验和 == 0")
    files = fv_in.files()
    chk(len(files) >= 80, "内层文件数 %d (原始 80)" % len(files))
    bad = [f for f in files if not f.header_checksum_ok()]
    chk(not bad, "全部 FFS 文件头 8 位校验和通过")
    # 往返压缩
    re = lzma_compress(inner, props, dict_size)
    back, _, _, _ = lzma_decompress(re)
    chk(back == inner, "LZMA 往返解压与原始内层卷逐字节一致")
    print("  [info] 重压后 %d 字节, 原段 %d 字节, 差额 %+d" %
          (len(re), sec.size, len(re) - sec.size))
    print("结论: " + ("全部通过" if ok else "存在问题"))
    return 0 if ok else 1


def cmd_unpack(img: BootImage, outdir: Path):
    outdir.mkdir(parents=True, exist_ok=True)
    fv_buf, dtb = img.inflate()
    (outdir / "shim-fv.bin").write_bytes(fv_buf)
    (outdir / "appended.dtb").write_bytes(dtb)
    outer = locate_outer_fv(fv_buf)
    fimg, sec = locate_lzma_inner(outer)
    inner, props, dict_size, usize = lzma_decompress(sec.payload())
    (outdir / "inner-fv.bin").write_bytes(inner)
    (outdir / "meta.txt").write_text(
        "outer_fv=0x%x outer_len=0x%x outer_hdr=0x%x\n"
        "fvimage_file=0x%x sec=0x%x sec_size=0x%x payload_len=0x%x\n"
        "props=0x%02x dict=0x%x usize=0x%x\n" %
        (outer.off, outer.length, outer.hdr_len, fimg.off, sec.off,
         sec.size, len(sec.payload()), props, dict_size, usize),
        encoding="utf-8")
    print("已解出: shim-fv.bin (%d) / inner-fv.bin (%d) / appended.dtb (%d)" %
          (len(fv_buf), len(inner), len(dtb)))


def cmd_repack(workdir: Path, outpath: Path, base_img: Path):
    base = BootImage(base_img.read_bytes())
    fv_buf = (workdir / "shim-fv.bin").read_bytes()
    dtb = (workdir / "appended.dtb").read_bytes()
    inner = (workdir / "inner-fv.bin").read_bytes()
    outer = locate_outer_fv(fv_buf)
    _, sec = locate_lzma_inner(outer)
    fimg, _ = locate_lzma_inner(outer)
    props = sec.payload()[0]
    dict_size = struct.unpack_from("<I", sec.payload(), 1)[0]
    blob = lzma_compress(inner, props, dict_size)
    new_sec = p24(0x18 + len(blob)) + bytes((SEC_GUID_DEFINED,)) + \
        LZMA_GUID.bytes_le + struct.pack("<HH", 0x18, 0x0001) + blob
    new_buf = splice(fv_buf, outer, fimg, new_sec)
    write_image(base, new_buf, dtb, outpath)


def write_image(base: BootImage, fv_buf: bytes, dtb: bytes, outpath: Path):
    gz = gzip.compress(fv_buf, compresslevel=6, mtime=0)
    kernel = gz + dtb
    hdr = bytearray(base.raw[:base.page_size])
    struct.pack_into("<I", hdr, 8, len(kernel))
    page = base.page_size
    body = bytearray()
    body += kernel + b"\x00" * (align(len(kernel), page) - len(kernel))
    body += base.ramdisk + b"\x00" * (align(len(base.ramdisk), page) - len(base.ramdisk))
    if base.second_size:
        body += base.second + b"\x00" * (align(len(base.second), page) - len(base.second))
    img = bytearray(hdr)
    img += body
    tmp = BootImage(bytes(img))
    struct.pack_into("<20s", img, 576, tmp.calc_id())
    outpath.write_bytes(bytes(img))
    out = BootImage(bytes(img))
    print("写出 %s (%d 字节)" % (outpath, len(out.raw)))
    print("  kernel_size=0x%x  gzip=0x%x  dtb=0x%x  sha256=%s" %
          (len(kernel), len(gz), len(dtb), hashlib.sha256(bytes(img)).hexdigest()))


def payload_guid(name: str, blob: bytes) -> uuid.UUID:
    """由"名字 + 内容"派生 FFS 的 FILE_GUID。

    用随机 GUID 会让同样的输入产出不同的镜像，校验值每次都变，
    文档里的哈希也就没意义了。派生后同样的输入必定得到同样的镜像。
    """
    h = hashlib.sha256(name.encode("utf-8") + b"\x00" + blob).digest()
    return uuid.UUID(bytes=h[:16])


def pe_subsystem(blob: bytes) -> int:
    """读 PE32/PE32+ 的 Subsystem 字段（0xA=EFI 应用, 0xB=驱动, 0xC=运行时驱动）。"""
    try:
        e_lfanew = struct.unpack_from("<I", blob, 0x3C)[0]
        if blob[e_lfanew:e_lfanew + 4] != b"PE\x00\x00":
            return 0
        opt = e_lfanew + 4 + 20          # 跳过 PE 签名与 COFF 头
        return struct.unpack_from("<H", blob, opt + 68)[0]
    except struct.error:
        return 0


def wrap_payload(efi: Path, name: str, force_type: str = None):
    """把一个 .efi（或已封装的 .ffs）变成 FFS 字节。

    FFS 类型必须跟 PE 子系统一致：EFI 应用要以 APPLICATION 类型放进固件卷，
    否则 DXE dispatcher 会在开机时自动执行它 —— 一个"等按键"的应用会把引导卡死。
    """
    blob = efi.read_bytes()
    if blob[:2] == b"MZ":
        sections = build_section(SEC_UI, (name + "\x00").encode("utf-16-le"))
        sections += build_section(SEC_PE32, blob)
        guid = payload_guid (name, blob)
        if force_type == "app":
            ftype = FFS_FILETYPE_APPLICATION
        elif force_type == "driver":
            ftype = FFS_FILETYPE_DRIVER
        else:
            ftype = FFS_FILETYPE_APPLICATION if pe_subsystem(blob) == 0x0A else FFS_FILETYPE_DRIVER
        ffs = build_ffs(guid, ftype, sections, attr=0)
        # 自检：按规范重新解析一遍自己刚造的文件，段错位或内容被改动都会在这里暴露
        off = 24
        while off + 4 <= len(ffs):
            ssz = ffs[off] | (ffs[off + 1] << 8) | (ffs[off + 2] << 16)
            st = ffs[off + 3]
            if ssz < 4:
                raise SystemExit("FFS 段解析失败: 偏移 0x%x 长度非法" % off)
            if st == SEC_PE32 and ffs[off + 4:off + ssz] != blob:
                raise SystemExit("FFS 自检失败: PE32 段内容与源文件不一致（段可能未对齐）")
            off += (ssz + 3) & ~3
        return ffs, guid, len(blob), ftype
    return blob, uuid.UUID(bytes_le=blob[:16]), len(blob), None


def ffs_ui_name(buf, ffs):
    """读 FFS 文件里的 UI section（模块名）。"""
    q = ffs.off + 24
    end = ffs.off + ffs.size
    while q + 4 <= end:
        hh = buf[q:q + 4]
        ssz = hh[0] | (hh[1] << 8) | (hh[2] << 16)
        if ssz < 4 or q + ssz > end:
            return None
        if hh[3] == SEC_UI:
            try:
                return buf[q + 4:q + ssz].decode("utf-16-le").rstrip("\x00")
            except UnicodeDecodeError:
                return None
        if hh[3] in (SEC_COMPRESSION, SEC_GUID_DEFINED, SEC_FV_IMAGE, 0x17):
            return None
        q += (ssz + 3) & ~3
    return None


def cmd_inject(img: BootImage, payloads, outpath: Path, replace: str = None):
    """payloads: [(Path, name, force), ...] —— 一次注入多个，只压缩一次。

    replace 不为空时走"替换"模式：把模块塞进指定模块原来的位置，
    保持固件卷的文件个数不变（避开 SimpleInitMain 的文件数越界崩溃）。
    """
    fv_buf, dtb = img.inflate()
    outer = locate_outer_fv(fv_buf)
    fimg, sec = locate_lzma_inner(outer)
    inner, props, dict_size, usize = lzma_decompress(sec.payload())

    built = []
    for efi, name, force in payloads:
        ffs, guid, raw_len, ftype = wrap_payload(efi, name, force)
        kind = "" if ftype is None else (" [APP]" if ftype == FFS_FILETYPE_APPLICATION else " [DRIVER]")
        print("载荷 %-28s %s  pe=%d B  ffs=0x%x%s" %
              (efi.name, str(guid)[:8], raw_len, len(ffs), kind))
        built.append(ffs)

    fv = FirmwareVolume(inner, inner.find(FV_SIG) - FV_SIG_OFF)
    if replace:
        all_files = fv.files()
        target = None
        for f in all_files:
            if ffs_ui_name(inner, f) == replace:
                target = f
                break
        if target is None:
            raise SystemExit("找不到要替换的模块 %r" % replace)

        total_need = sum(align(len(b), 8) for b in built)
        avail = (fv.end - target.off)
        if total_need > avail:
            raise SystemExit(
                "从 %s 到卷尾只有 0x%x 字节，放不下 %d 字节" % (replace, avail, total_need)
            )

        dropped = [ffs_ui_name(inner, f) for f in all_files if f.off >= target.off]
        kept = len(all_files) - len(dropped)
        print("替换模式：从 %s @0x%x 起到卷尾重写" % (replace, target.off))
        print("  丢弃 %d 个模块: %s" % (len(dropped), ", ".join(x or "?" for x in dropped)))
        print("  放入 %d 个模块，文件数 %d -> %d" % (len(built), len(all_files), kept + len(built)))
        cur, off, free = fv_replace_file(fv, target, built, to_end=True)
        print("  写入 @0x%x, 卷长不变 0x%x, 尾部填 FF %d 字节" % (off, len(cur), free))
    else:
        cur = inner
        for ffs in built:
            fv = FirmwareVolume(cur, cur.find(FV_SIG) - FV_SIG_OFF)
            prev = len(cur)
            cur, off, new_len = fv_append_file(fv, ffs)
            print("  插入 @0x%x, 内层卷 0x%x -> 0x%x" % (off, prev, new_len))

    blob_lz = lzma_compress(cur, props, dict_size)
    new_inner = cur
    new_sec = p24(0x18 + len(blob_lz)) + bytes((SEC_GUID_DEFINED,)) + \
        LZMA_GUID.bytes_le + struct.pack("<HH", 0x18, 0x0001) + blob_lz
    if 24 + len(new_sec) > outer.length - (fimg.off - outer.off):
        raise SystemExit("外层卷放不下新的压缩段，请先裁剪 LogoDxe 或改用更大 FV")
    new_buf = splice(fv_buf, outer, fimg, new_sec)
    write_image(img, new_buf, dtb, outpath)
    # 立即回读校验
    print("回读校验:")
    cmd_verify(BootImage(outpath.read_bytes()))


def main():
    ap = argparse.ArgumentParser(description="judyln boot.img 工具")
    sub = ap.add_subparsers(dest="cmd", required=True)

    for name in ("info", "verify"):
        p = sub.add_parser(name)
        p.add_argument("image")

    p = sub.add_parser("unpack")
    p.add_argument("image")
    p.add_argument("-o", "--out", default="work")

    p = sub.add_parser("repack")
    p.add_argument("workdir")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--base", required=True, help="提供 boot 头与原 ramdisk 的原始镜像")

    p = sub.add_parser("inject")
    p.add_argument("image")
    p.add_argument("--efi", required=True, action="append",
                   help="可重复: --efi A.efi --efi B.efi，按顺序注入同一个固件卷")
    p.add_argument("--name", default=None, action="append",
                   help="可重复，与 --efi 一一对应；缺省用文件名")
    p.add_argument("--replace", default=None, metavar="UI名",
                   help="替换模式：塞进该模块原来的位置，卷内文件个数不变"
                        "（judyln 的 SimpleInitMain 在文件数 81 时会崩，只能用替换）")
    p.add_argument("--type", dest="type_override", default=None,
                   choices=["app", "driver"],
                   help="强制 FFS 类型；缺省按 PE 的 Subsystem 自动判断")
    p.add_argument("-o", "--out", required=True)

    a = ap.parse_args()
    if a.cmd in ("info", "verify", "unpack", "inject"):
        img = BootImage(Path(a.image).read_bytes())
    if a.cmd == "info":
        cmd_info(img)
    elif a.cmd == "verify":
        sys.exit(cmd_verify(img))
    elif a.cmd == "unpack":
        cmd_unpack(img, Path(a.out))
    elif a.cmd == "repack":
        cmd_repack(Path(a.workdir), Path(a.out), Path(a.base))
    elif a.cmd == "inject":
        names = a.name or []
        payloads = []
        for i, e in enumerate(a.efi):
            nm = names[i] if i < len(names) else Path(e).stem
            payloads.append((Path(e), nm, a.type_override))
        cmd_inject(img, payloads, Path(a.out), a.replace)


if __name__ == "__main__":
    main()
