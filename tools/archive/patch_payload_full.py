#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把新内核 + 新 ramdisk + 新 cmdline 一起写进 U 盘的 payload.bin。

顺序按项目约定：
  1. 拆出旧 payload 的四条，逐条打 sha（写前留底）
  2. 旧的 payload.bin 滚成 payload-previous.bin
  3. 写 payload.new → fsync → 回读比对 → rename 成 payload.bin
  4. 解回 U 盘文件再逐条复验，并在 out/ 留一份永久备份
"""
import hashlib
import os
import shutil
import struct
import sys

PAYLOAD = 'G:/payload.bin'
PREV = 'G:/payload-previous.bin'
OUT = 'H:/xxnnuu/out'

KERNEL = r'\\wsl.localhost\Hackios\root\dipper-xnu\work\hackios\xnu-src\xnu-8796.121.2\BUILD\obj\DEVELOPMENT_ARM64_BCM2837\mach.development.bcm2837'
RAMDISK = r'\\wsl.localhost\Hackios\root\sda-boot\root-dbuf.apfs'

# 去掉 touch_lat=1（每个触摸样本写一行 loader 日志，拖慢触点链路）与 gpudbg=1（每次 GPU 提交都记），
# 加上 brightness=700：先证明 DSI 的 DCS 0x51 通路通不通，再谈滑杆。
# 末尾两条是内核专用的 mi8rp_*（PE_parse_boot_argn 直接读内核的 CommandLine，不经过 userland）：
#   mi8rp_wlan=2 把 WCN3990 的四条电源轨（ldoa5/7/17/25）经 RPMh 开关一遍，不读芯片
#   mi8rp_mss=1  W2a 只读普查：GCC 时钟、RPMh 三条轨位、TCSR halt 口，一个字都不写
# 去掉 metal_profile=1：它只被 redwoodmetal.m 读，而 Metal 路线已归档、CA 现在走 GLES。
# 2026-11-06 清理：金属（Metal）路线归档后，下面三个开关已经没有任何解析者了 —— 全树 grep 只有注释里
# 提到它们（metal= 只被 metal_props.c / redwoodmetal.m 这两个已不进包的 Metal 程序读，gpu_push_ms 在
# *.c/*.m 里一次都没出现）。留在 cmdline 上只会让人以为这一版还跑 Metal。
#   metal=2 metal_clients=1 gpu_push_ms=250
CMDLINE = (b'debug=0x14e ufs=2 root_apfs=ufs_system_a '
           b'bootcpu=4 sw49410=1 gpu=1 mi8gpu_gmuclk=1 mi8gpu_zap_keep=1 buttons=1 battery=1 '
           b'haptic=3 torch=3 gl=1 glblit=1 glenv=FD_MESA_DEBUG=sysmem cpus=8 '
           b'mi8disp=8 fb_scan=1 fb_flip=1 fb_scanout=1 fb_split=1 fb_threads=6 brightness=700 '
           b'mi8rp_wlan=2 mi8rp_mss=1 '
           # exception_log_max_pid=200: the kernel then printf's every exception sent to a process with
           # pid <= 200 (SpringBoard 7-51, backboardd 12) as "[System Event] ... sending exception N (code faddr)".
           # For EXC_BAD_ACCESS the second code word IS the faulting address -- the only way to see WHY
           # SpringBoard SIGSEGVs after ~4 minutes. TUNABLE, so no kernel rebuild is needed.
           # torch_selftest=2: light the LED for 2 s at boot, before iOS asks for anything, to prove the
           # hardware path independently of cameras=0.
           b'exception_log_max_pid=200 torch_selftest=2 touch_probe=1 '
           # cam=5: the kernel's /dev/redwood-camera (bsd/dev/redwood_camera.c). cam_stage=2 makes it
           # serve the TEST PATTERN, so the userland camera half (camera_device.c / camera_isp.c) can be
           # proven before the sensor answers. inject_media.c installs its fake FigCaptureDevice on the
           # same 5, but nothing opens it (MobileGestalt still says no camera), so it costs nothing.
           b'cam=5 cam_stage=2 '
           # fb_lm=1: read the layer mixer's OUT_SIZE (four candidate blocks, eight lines of log, no
           # writes). That width is what the single-pipe scan-out has to change: v19's 1440-wide SSPP0
           # underflowed a 720-wide LM0 and the screen went blue. See docs §45.5.
           # sensors=2: publish accelerometer / gyroscope / compass / ambient-light HID services inside
           # the event server and send synthetic samples. The ALS is the one that also stops
           # CoreBrightness from deciding the room is pitch black. sensors_dbg=1 logs the first 40.
           b'fb_lm=1 sensors=2 sensors_dbg=1 '
           # pmic=2: redwood_pmic.c surveys the PMICs (RTC 0x6000, WLED 0xd8/0xd9, charger 0x10,
           # fuel gauge 0x40 -- reads only) and then writes the WLED module-enable byte back with the
           # value it already holds, which changes nothing and proves the write path.
           # rtc_set=1: the RTC is decoded into the kernel's calendar (the date is range-checked
           # first: 2020..2099, or nothing is set). Without it every boot starts at 1970.
           b'pmic=2 rtc_set=1'
           # fb_dsi=1 is NOT set on this run. It is the one probe that reads a block whose clock this
           # driver does not own (the DSI controller's page at 0xae94000), and this very file records
           # what reading such a block cost before: "v16 did and the machine stopped booting"
           # (MiniIOMobileFramebuffer.cpp, the CTL0 note). With two runs in a row failing to boot, the
           # probe stays in the code and out of the command line until the machine boots again -- the
           # DSC question is worth one boot, not three.
           #
           # fb_lm=1 stays: its page (0xae40000 + 0x4000..0x7fff = LM0 at 0xae45000) is the same one
           # fb_native_probe reads, and its answer is what the single-pipe scan-out experiment needs.
           b'')

# loader.c 与内核的 BOOT_LINE_LENGTH 都是 608（loader 用 n < 607），用户态的缓冲是 1024。
# 早先写死 332 是个自设的保险值，没有任何实现对应它；留 8 字节余量。
CMDLINE_MAX = 600


def parse(path):
    d = open(path, 'rb').read()
    magic, size = struct.unpack_from('<II', d, 0)
    assert magic == 0x50554E58, 'not XNUP: %#x' % magic
    entries, order = {}, []
    off = 8
    while off < 8 + size:
        n, sz, addr = struct.unpack_from('<16sII', d, off)
        n = n.split(b'\x00')[0].decode()
        off += 24
        if not n:
            break
        entries[n] = d[off:off + sz]
        order.append(n)
        off += sz + (-sz) % 16
    return entries, order


def pack(entries, order):
    body = b''
    for n in order:
        body += struct.pack('<16sII', n.encode(), len(entries[n]), 0)
        body += entries[n] + b'\0' * (-len(entries[n]) % 16)
    body += b'\0' * 24
    return struct.pack('<II', 0x50554E58, len(body)) + body


def sha(b):
    return hashlib.sha256(b).hexdigest()


def main():
    entries, order = parse(PAYLOAD)
    old = open(PAYLOAD, 'rb').read()
    print('payload 旧 sha %s  (%d B)' % (sha(old)[:16], len(old)))
    for n in order:
        print('  %-10s %10d B  %s' % (n, len(entries[n]), sha(entries[n])[:16]))

    assert len(CMDLINE) <= CMDLINE_MAX, 'cmdline %d 字节，超过 %d' % (len(CMDLINE), CMDLINE_MAX)

    new_kernel = open(KERNEL, 'rb').read()
    new_ramdisk = open(RAMDISK, 'rb').read()
    changed = (sha(new_kernel) != sha(entries['kernel'])) or (sha(new_ramdisk) != sha(entries['ramdisk'])) \
        or new_kernel != entries['kernel'] or new_ramdisk != entries['ramdisk'] or CMDLINE != entries['cmdline']
    if not changed:
        print('三条都没变，退出')
        return

    # 1. 滚动上一版
    if os.path.exists(PREV):
        os.remove(PREV)
    os.rename(PAYLOAD, PREV)
    shutil.copyfile(PREV, os.path.join(OUT, 'payload-previous-rolling.bin'))
    print('旧 payload 已滚成 payload-previous.bin (%s)' % sha(open(PREV, 'rb').read())[:16])

    # 2. 换三条，写到 payload.new
    entries['kernel'] = new_kernel
    entries['ramdisk'] = new_ramdisk
    entries['cmdline'] = CMDLINE
    out = pack(entries, order)
    tmp = PAYLOAD + '.new'
    with open(tmp, 'wb', buffering=0) as f:
        f.write(out)
        f.flush()
        os.fsync(f.fileno())
    back = open(tmp, 'rb').read()
    assert back == out, '回读校验失败'
    if os.path.exists(PAYLOAD):
        os.remove(PAYLOAD)
    os.rename(tmp, PAYLOAD)
    print('payload 新 sha %s  (%d B)' % (sha(out)[:16], len(out)))
    print('  kernel     %10d B  %s' % (len(new_kernel), sha(new_kernel)[:16]))
    print('  ramdisk    %10d B  %s' % (len(new_ramdisk), sha(new_ramdisk)[:16]))
    print('  cmdline    %10d B  (上限 %d)' % (len(CMDLINE), CMDLINE_MAX))

    # 3. 永久备份
    dst = os.path.join(OUT, 'payload-%s.bin' % sha(out)[:8])
    if not os.path.exists(dst):
        shutil.copyfile(PAYLOAD, dst)
    print('永久备份:', dst)

    # 4. 复验
    ent2, ord2 = parse(PAYLOAD)
    assert ord2 == order, '条目顺序变了'
    for n in order:
        assert ent2[n] == entries[n], n
    print('逐条复验通过：kernel / ramdisk / cmdline 三条已换，bootdisk 未动')


if __name__ == '__main__':
    main()
