#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
objc_dump.py -- 从 arm64 Mach-O 里读 Objective-C 类的方法名 + type encoding。

为什么需要它：注入库要在运行时调 -setCompassToAngle:force:，但参数是 CGFloat(double)
还是 float 决定 ABI，猜错会把垃圾塞进浮点寄存器并崩掉 App。llvm-objdump 对这个
iOS 16.5 的 App 二进制给不出 --objc-meta-data，所以直接按段表解析：
  __objc_classlist -> class_t -> class_ro_t -> method_list_t -> {selref, types, imp}

用法:
  python3 objc_dump.py <macho> [类名过滤 ...]
不给类名就列出所有类。
"""
import struct
import sys

LC_SEGMENT_64 = 0x19


def parse(path):
    d = open(path, 'rb').read()
    magic, cputype, cpusub, ftype, ncmds, sizeofcmds, flags, reserved = \
        struct.unpack_from('<IiiIIIII', d, 0)
    if magic != 0xfeedfacf:
        sys.exit('不是 64 位 Mach-O: %08x' % magic)
    off = 32
    sections = []            # (sectname, addr, size, offset)
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from('<II', d, off)
        if cmd == LC_SEGMENT_64:
            (segname, vmaddr, vmsize, fileoff, filesize, maxprot, initprot,
             nsects, sflags) = struct.unpack_from('<16sQQQQIIII', d, off + 8)
            soff = off + 72
            for _ in range(nsects):
                sectname, sgname, addr, size, offset, align, reloff, nreloc, \
                    sflags2, r1, r2, r3 = struct.unpack_from('<16s16sQQIIIIIIII', d, soff)
                sections.append((sectname.rstrip(b'\0').decode(),
                                 addr, size, offset))
                soff += 80
        off += cmdsize
    return d, sections


def main():
    path = sys.argv[1]
    want = set(sys.argv[2:])
    d, sections = parse(path)

    def find(name):
        for sect, addr, size, offset in sections:
            if sect == name:
                return addr, size, offset
        return None

    def vm_read(addr, size):
        for sect, saddr, ssize, soff in sections:
            if saddr <= addr and addr + size <= saddr + ssize and soff:
                start = soff + (addr - saddr)
                return d[start:start + size]
        return None

    def cstr(addr):
        out = b''
        for i in range(0, 256):
            b = vm_read(addr + i, 1)
            if not b or b == b'\0':
                break
            out += b
        return out.decode('utf-8', 'replace')

    def ptr(addr):
        """读一个指针。

        这个二进制用的是 LC_DYLD_CHAINED_FIXUPS：文件里存的是
        「image base 0x100000000 + 36 位目标偏移」，高位还塞着 next 链步长，
        直接当普通 uint64 读会得到 0x100000000177b8 这种不存在的地址。
        取低 36 位再加 preferred base 即可；对普通绝对指针，这个运算恰好是恒等。
        bit63 置位表示 bind（外部符号），本地没有对应地址，返回 0。
        """
        b = vm_read(addr, 8)
        if not b:
            return 0
        v = struct.unpack('<Q', b)[0]
        if v & 0x8000000000000000:
            return 0
        return 0x100000000 + (v & 0xfffffffff)

    cl = find('__objc_classlist')
    if cl is None:
        sys.exit('没有 __objc_classlist')
    addr, size, offset = cl
    n = size // 8
    for i in range(n):
        cls_addr = ptr(addr + i * 8)
        if not cls_addr:
            continue
        data = ptr(cls_addr + 32)
        ro = data & 0x00007ffffffffff8
        name = cstr(ptr(ro + 24))
        if want and name not in want:
            continue
        methods = ptr(ro + 32)
        print('== %s ==' % name)
        if not methods:
            print('   (no methods)')
            continue
        entsize_flags, count = struct.unpack('<II', vm_read(methods, 8))
        entsize = entsize_flags & 0x0000ffff
        relative = bool(entsize_flags & 0x80000000)
        base = methods + 8
        methname = find('__objc_methname')

        def sel_name(addr):
            """method_list 里的 name 是 SEL，指向 __objc_selrefs 的槽位，
            槽位里再指向 __objc_methname 的字符串 —— 要两次解引用。
            极少数情况直接就是字符串地址，所以解不出时回退原地址。"""
            if methname:
                target = ptr(addr)
                if target and methname[0] <= target < methname[0] + methname[1]:
                    return cstr(target)
            return cstr(addr)

        for j in range(count):
            e = base + j * entsize
            if relative:
                raw = vm_read(e, 12)
                if not raw:
                    continue
                name_off, types_off = struct.unpack_from('<ii', raw, 0)
                sel = sel_name(e + name_off)
                types = cstr(e + 4 + types_off)
            else:
                raw = vm_read(e, 24)
                if not raw:
                    continue
                name_ptr, types_ptr, imp = struct.unpack_from('<QQQ', raw, 0)
                sel = sel_name(name_ptr)
                types = cstr(types_ptr)
            print('   -%-46s %s' % (sel, types))


if __name__ == '__main__':
    main()
