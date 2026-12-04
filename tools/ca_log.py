#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ca_log.py -- 一份 klog 读出 CoreAnimation 在 Metal 上的全部关键数字。

第一二六章修正了第一二五章的一个判据错误：**首帧时刻不是缓存指标**。
第 1 帧落在开机后约 41 s，两次开机都是（40.9 / 43.8 s），那是 launchd /
SpringBoard / CA 走到桌面的固定时间，着色器缓存影响不了它。缓存真正体现在
「穿过前 200 帧要多久」（冷 148.9 s -> 暖 82.4 s）和看门狗的缓存条目数
不再增长（19->20 变成稳定 20）。

同样要记住两条「两版都有」的老现象，别把它们误判成回归：
  * VkResultCode(-13) / VK_ERROR_UNKNOWN：每一条 CA 命令缓冲都带一条，
    数量恒等于命令缓冲数，画面照常出帧，非致命。
  * 数十秒级的全局停顿：基线在帧 109 / 1166 / 1167，本次在帧 3917 附近。

用法:
  python tools/ca_log.py G:/klog-full.txt
  python tools/ca_log.py G:/klog-full.txt logs/usb-20261112-2017/klog-full.txt

第二份是基线时，末尾多一张对比表。传相对路径也行，但 apfs.py 那类工具必须绝对路径。
"""
import io
import os
import re
import sys

SEGMENTS = [(1, 200), (200, 600), (600, 1200), (1200, 2000), (2000, 2800), (2800, 100000)]


def read_lines(path):
    with open(path, 'rb') as f:
        raw = f.read()
    return raw.decode('utf-8', 'replace').splitlines(), len(raw)


def median(values):
    if not values:
        return 0.0
    v = sorted(values)
    return float(v[len(v) // 2])


def percentile(values, q):
    if not values:
        return 0.0
    v = sorted(values)
    return float(v[min(len(v) - 1, int(len(v) * q))])


def collect(path):
    lines, size = read_lines(path)
    text = '\n'.join(lines)

    frames = [(int(m.group(1)), int(m.group(2)))
              for l in lines
              for m in [re.search(r'tl: v (\d+) ready (\d+)', l)] if m]
    frames.sort(key=lambda r: r[0])

    own = [int(m.group(1)) / 1000.0
           for l in lines
           for m in [re.search(r'tl: e\b.*?\bown (\d+)', l)] if m]
    rows = [int(m.group(1)) for l in lines
            for m in [re.search(r'tl: e\b.*?\brows (\d+)', l)] if m]
    damage = [re.search(r'tl: d \d+ partial (\d+) .*? whole (\d+) since (\d+)', l)
              for l in lines]
    damage = [m for m in damage if m]

    seg = []
    for lo, hi in SEGMENTS:
        sel = [r for r in frames if lo <= r[0] < hi]
        if len(sel) >= 2:
            dt = (sel[-1][1] - sel[0][1]) / 1e6
            seg.append((lo, hi, len(sel) - 1, dt, (len(sel) - 1) / dt if dt else 0))

    steady = [r for r in frames if r[0] >= 2800]
    gaps = [(steady[i + 1][1] - steady[i][1]) / 1000.0 for i in range(len(steady) - 1)]
    allgaps = [((frames[i + 1][1] - frames[i][1]) / 1000.0, frames[i][0])
               for i in range(len(frames) - 1)]

    cache_lines = [l for l in lines if ('m2v' in l and ('entr' in l or 'mode 0' in l))
                   or 'shader cache directory a client can write' in l]

    t = {}
    t['size'] = size
    t['lines'] = len(lines)
    t['frames'] = frames
    t['first_us'] = frames[0][1] if frames else None
    t['segments'] = seg
    t['seg200'] = next((dt for lo, hi, n, dt, fps in seg if lo == 1), None)
    t['own'] = own
    t['rows'] = rows
    t['gaps'] = gaps
    t['stalls'] = sorted([g for g in allgaps if g[0] > 5000], reverse=True)[:8]
    t['damage_partial'] = sum(1 for m in damage if m.group(1) == '1')
    t['damage_whole'] = sum(1 for m in damage if m.group(2) == '1')
    t['damage_n'] = len(damage)
    t['cache_lines'] = cache_lines[:6]
    t['watch'] = [l.strip() for l in lines if 'metal_watch: window' in l]
    t['tu_unset'] = len(re.findall(r'TU_DEBUG unset \(camtl_gmem=1\)', text))
    t['tu_sysmem'] = len(re.findall(r'TU_DEBUG=sysmem \(default', text))
    t['ca_cmd'] = len(re.findall(r'com\.apple\.coreanimation\.command-buffer', text))
    t['gles_frames'] = len(re.findall(r'redwood-gl: frame', text))
    t['vk_unknown'] = len(re.findall(r'VkResultCode\(-13\)', text))
    t['no_copy'] = len(re.findall(r'no-copy buffer refused', text))
    t['syncobj'] = len(re.findall(r'SYNCOBJ_WAIT', text))
    t['cache_fail'] = len(re.findall(r'shader-cache-entry-not-written', text))
    t['asserts'] = len(re.findall(r'Assertion failed|assertion failed|killed by signal', text))
    t['wss'] = len(re.findall(r'StartWindowServer', text))
    t['path'] = path
    return t


def show(t):
    p = lambda *a: print(*a)
    p('=== %s ===' % os.path.basename(t['path']))
    p('  日志 %d B / %d 行' % (t['size'], t['lines']))

    p('\n--- 渲染路径 ---')
    if t['tu_unset'] or t['tu_sysmem']:
        p('  TU_DEBUG unset (camtl_gmem=1): %d 个进程    TU_DEBUG=sysmem (默认): %d 个进程'
          % (t['tu_unset'], t['tu_sysmem']))
    else:
        p('  TU_DEBUG 开关日志: 未出现（这一版插件还没有该日志）')
    p('  CA 命令缓冲 %d 条    GLES 出帧 %d 条    %s'
      % (t['ca_cmd'], t['gles_frames'],
         'CA 在 Metal 上' if t['gles_frames'] == 0 and t['ca_cmd'] > 0 else '需人工判读'))
    p('  StartWindowServer %d 次    断言/信号 %d 次' % (t['wss'], t['asserts']))

    p('\n--- 首帧与帧率（缓存预热看 1-200 帧那一行）---')
    if t['first_us'] is None:
        p('  没有 tl: v 帧记录')
    else:
        p('  第 1 帧在开机后 %.1f s  <- 系统启动到桌面的固定时间，缓存不影响它'
          % (t['first_us'] / 1e6))
        p('  帧号 1 -> %d' % (t['frames'][-1][0] if t['frames'] else 0))
    if t['segments']:
        p('  %-16s %8s %10s %10s' % ('帧区间', '帧数', '时长 s', 'fps'))
        for lo, hi, n, dt, fps in t['segments']:
            label = ('%d-%d' % (lo, hi)) if hi < 100000 else ('%d-末' % lo)
            p('  %-16s %8d %10.1f %10.1f' % (label, n, dt, fps))
    if t['gaps']:
        p('  稳态(帧>=2800)间隔: p50 %.1f ms  p10 %.1f  p90 %.1f  <- 约 100 ms 是 CA 静止节拍'
          % (median(t['gaps']), percentile(t['gaps'], 0.1), percentile(t['gaps'], 0.9)))

    p('\n--- 每帧成本（GMEM 实验看这里）---')
    if t['own']:
        p('  合成 own: p50 %.2f ms  均值 %.2f ms  n=%d'
          % (median(t['own']), sum(t['own']) / len(t['own']), len(t['own'])))
        p('  第一二一章基线: 每帧 18.2 ms / 2436 行')
    else:
        p('  没有 tl: e 记录')
    if t['rows']:
        p('  合成行数 p50 %d' % median(t['rows']))
    if t['damage_n']:
        p('  damage: partial %d / whole %d / 共 %d  <- whole 是「只有一层 surface」，不是整屏脏区'
          % (t['damage_partial'], t['damage_whole'], t['damage_n']))

    p('\n--- 等 GPU 的时间（tl: f，touch_lat=1）---')
    # Chapter 132: this is the number that decides the frame rate. `own` is what the composite
    # costs on the CPU; `tl: f fence` is what a program spends inside MSM_IOCTL_WAIT_FENCE, i.e.
    # blocked on the GPU. 100 ms between frames with 86 ms in there leaves very little to explain.
    import re as _re
    fences = []
    for l in read_lines(t['path'])[0]:
        m = _re.match(r'^tl: f (\S+) (\d+) at (\d+)\s*$', l)
        if m:
            fences.append(int(m.group(2)))
    if fences:
        fences.sort()
        n = len(fences)
        total = sum(fences) / 1e6
        p('  WAIT_FENCE: n=%d  p50 %.0f ms  p90 %.0f ms  p99 %.0f ms  合计 %.1f s'
          % (n, fences[n // 2] / 1000.0, fences[int(n * .9)] / 1000.0,
             fences[int(n * .99)] / 1000.0, total))
        if t['own']:
            p('  每帧 %.0f ms（n=%d 帧）  <- 出帧间隔里有多少在等 GPU'
              % (total * 1000.0 / len(t['own']), len(t['own'])))
        p('  已知: 296b7dce p50 50.3 ms / 每帧 68 ms；6feca36e p50 51.0 ms / 每帧 86 ms')
        p('  判读: 它掉下来帧率才会上去；它不动 = 瓶颈不在 GPU 等在别处（再去看 tl: a 的唤醒间隔）')
    else:
        p('  没有 tl: f 记录（touch_lat=0）')

    p('\n--- 卡顿与每帧错误 ---')
    if t['stalls']:
        p('  超过 5 s 的全局停顿 %d 次（最长 %.1f s，帧 %d 后）；两版都有 = 老问题'
          % (len(t['stalls']), t['stalls'][0][0] / 1000.0, t['stalls'][0][1]))
    else:
        p('  没有超过 5 s 的全局停顿')
    p('  VkResultCode(-13) %d 条  <- 与命令缓冲数相同，每帧一条，VK_ERROR_UNKNOWN，非致命'
      % t['vk_unknown'])
    if t['watch']:
        p('  看门狗首窗: ' + t['watch'][0][:110])
        p('  看门狗末窗: ' + t['watch'][-1][:110])

    p('\n--- 缓存与拒绝 ---')
    for l in t['cache_lines']:
        p('  ' + l.strip()[:150])
    p('  shader-cache 写入失败 %d    no-copy 回退 %d    SYNCOBJ_WAIT 失败 %d'
      % (t['cache_fail'], t['no_copy'], t['syncobj']))


def ch128(path):
    """Chapter 128: one boot answers P0..P4. Kept separate from collect() so the older
    comparison output stays byte-for-byte what chapters 121-127 measured."""
    import re
    text = io.open(path, 'rb').read().decode('utf-8', 'replace')
    lines = text.splitlines()

    def last(pat):
        got = [l.strip() for l in lines if re.search(pat, l)]
        return got[-1] if got else None

    fi = last(r'frame info: \d+ ticks, \d+ sent')
    # Chapter 134: the line reads "presenter: 600 swaps, 0 over 16.7 ms, GPU wait ...", so the old
    # pattern "presenter: N swaps, GPU wait" never matched and P1 was reported as missing for two
    # sessions while the line was sitting in the log the whole time.
    pr = last(r'presenter: \d+ swaps,')
    # strip() first: today the "tl:" lines carry no prefix, but a process name or timestamp
    # in front of them would make a bare startswith() miss every one of them.
    stall = [l.strip() for l in lines if l.strip().startswith('tl: stall ')]
    idle = [l.strip() for l in lines if l.strip().startswith('tl: idle ')]
    dropped = [l.strip() for l in lines if l.strip().startswith('tl: q ')]
    wire_bad = [l for l in lines if 'cannot be wired' in l]
    wire_code = [l for l in lines if 'cannot be wired (0x' in l]
    wire_ok = [l for l in lines if re.search(r'tl: u .*\(\d+ pages\)', l)]
    nocopy = len(re.findall(r'no-copy buffer refused', text))
    lost = len([l for l in lines if l.startswith('tl: x ')])
    # 131: gpu_wire=2 says why prepare() failed before it touches anything else.
    wire_prep = [l for l in lines if 'prepare failed (' in l]
    # A log that ends in a panic answers nothing below it, and should say so first.
    panic = [l.strip() for l in lines if l.strip().startswith('panic(')]
    # klog-full.txt never carries the panic itself: loader.efi keeps that in loader-log.txt, in the
    # same folder. Without this a crash reads as "the phone simply stopped logging".
    if not panic:
        sib = os.path.join(os.path.dirname(os.path.abspath(path)), 'loader-log.txt')
        if os.path.isfile(sib):
            try:
                for l in io.open(sib, 'rb').read().decode('utf-8', 'replace').splitlines():
                    if l.strip().startswith('panic('):
                        panic.append(l.strip())
            except Exception:
                pass

    if panic:
        print('\n=== !!! 这场是 panic，下面的性能数字只到崩溃那一刻 ===')
        for l in panic[:3]:
            print('  ' + l[:150])
        print('  全文（含 stackshot）在 loader-log.txt 的 "Original panic string" 之前')

    print('\n=== 第一百二十八章 P0-P4 判读 ===')
    if fi:
        m = re.search(r'(\d+) ticks, (\d+) sent, no client (\d+), no shown (\d+), same swap (\d+), no TE (\d+)', fi)
        if m:
            ticks, sent = int(m.group(1)), int(m.group(2))
            print('  P0 frame info: %d ticks / %d sent = %.1f%%  (基线 <12.8%%)' %
                  (ticks, sent, 100.0 * sent / ticks if ticks else 0))
            print('     拒绝原因: no client %s / no shown %s / same swap %s / no TE %s' %
                  (m.group(3), m.group(4), m.group(5), m.group(6)))
            if int(m.group(4)) >= ticks:
                print('     注意: no shown = 全部 tick，说明这段区间在首帧之前（还没有 swap 被呈现过），'
                      '这个百分比不算覆盖率')
            print('     判读: 覆盖率接近 100%% = 呈现时间基准恢复；no TE 高 = teLast 窗口确为真因')
    else:
        print('  P0 frame info: 没有 600-tick 汇总行（fb_filog=0、或启动不足 600 tick）')

    if pr:
        print('  P1 presenter: ' + pr[pr.index('presenter:'):][:150])
    else:
        print('  P1 presenter: 没有 GPU 等待汇总行（fb_latlog=0、或不足 600 swap）')
    print('     判读: 手势期帧率回到 >=10 fps、且 GPU wait mean 远小于 16.7 ms = P1 成立')

    print('  P2 停摆: stall %d 行, 空闲(队列空) %d 行, 静默丢帧 %d 行, tl:x 丢帧 %d 行' %
          (len(stall), len(idle), len(dropped), lost))
    if stall:
        print('     首条: ' + stall[0][:130])
    if idle:
        print('     首条空闲: ' + idle[0][:130])
    print('     判读: stall 全 0 = presenter 没卡；idle 有而 stall 无 = 客户端停发（息屏/挂起），'
          '不是故障；tl:q/x 有 = 确实丢帧')

    print('  P3 合成: 见上面「每帧成本」；fb_bind=0 fb_threads=4 后 own 应从 17.65 ms 下降')
    print('     判读: own 变小但帧率不变 = 瓶颈确认仍在提交节拍（P0 才是第一刀）')

    # Chapter 133: a frozen screen and an idle screen both look like "no swap". These lines say
    # whether the client was still being woken during the silence, which is the only difference
    # the kernel can see.
    fz = [l.strip() for l in lines if l.strip().startswith('tl: frozen ')]
    if fz:
        vs = []
        for l in fz:
            m = re.search(r'handed (\d+) vsyncs', l)
            if m:
                vs.append(int(m.group(1)))
        print('  P5 冻结探针: %d 行' % len(fz))
        if vs:
            print('     每次报告期间的 vsync 条数: %s   (每 2 s 应约 120 条 @60Hz)'
                  % (' '.join(str(x) for x in vs[:8]) + (' …' if len(vs) > 8 else '')))
            print('     判读: 条数持续 ~120 = 内核一直在唤醒客户端，缺的那一帧是程序自己的；'
                  '条数接近 0 或全 0 = 通知本身停了，问题在内核侧')
        if any('vsync port GONE' in l for l in fz):
            print('     ⚠ 出现 "vsync port GONE"：客户端把 vsync 回调撤了，这就是停摆的直接原因')
        print('     首条: ' + fz[0][:140])
    else:
        print('  P5 冻结探针: 没有 tl: frozen 行（没有 >2 s 的空档，或 fb_freelog=0）')

    print('  P4 wire: 失败 %d 行（其中带错误码 %d）, 成功导入日志 %d 行, no-copy 回退 %d 次' %
          (len(wire_bad), len(wire_code), len(wire_ok), nocopy))
    print('     (成功导入只打印前 8 次: 内核 said++<8 限制, 那 8 行不是成功次数上限)')
    print('     prepare() 失败并尝试预触 %d 次（只打印前 8 次）' % len(wire_prep))
    if wire_prep:
        print('     首条: ' + wire_prep[0].strip()[:140])
    if wire_code:
        print('     首条错误码: ' + wire_code[0].strip()[:130])
    print('     判读: 失败数下降 / 错误码集中在某个值 = gpu_wire=2 的预触生效；'
          '若失败不降，按错误码查 prepare() 的拒绝原因')
    print('     预触是否治好: 「prepare failed」之后紧跟一条 "tl: u … buffer N"（buffer N 才是成功）'
          '= 治好了；只有前者 = 页驻留不是原因，看错误码')


def compare(cur, base):
    print('\n=== 与基线对比 ===')
    print('  基线: %s' % os.path.basename(base['path']))

    def row(name, a, b, unit):
        if a is None or b is None:
            print('  %-22s 缺数据' % name)
            return
        p50a = median(a) if isinstance(a, list) else float(a)
        p50b = median(b) if isinstance(b, list) else float(b)
        delta = ' (%+.1f%%)' % ((p50a - p50b) * 100.0 / p50b) if p50b else ''
        print('  %-22s %10.2f %-6s -> %10.2f %-6s%s'
              % (name, p50b, unit, p50a, unit, delta))

    first_a = cur['first_us'] / 1e6 if cur['first_us'] else None
    first_b = base['first_us'] / 1e6 if base['first_us'] else None
    row('首帧时刻 (s)', first_a, first_b, '')
    row('1-200 帧时长 (s)', cur['seg200'], base['seg200'], '')
    row('每帧合成 own (ms)', cur['own'] or None, base['own'] or None, '')
    row('稳态帧间隔 (ms)', cur['gaps'] or None, base['gaps'] or None, '')
    print('  CA 命令缓冲      %8d       -> %8d' % (base['ca_cmd'], cur['ca_cmd']))
    print('  断言/信号        %8d       -> %8d' % (base['asserts'], cur['asserts']))
    print('\n  判读: 1-200 帧时长变小 / 看门狗缓存条目不再增长 = 缓存预热生效')
    print('        （首帧是系统启动时间，不受缓存影响；第一二五章把它当指标是错的）')
    print('        合成 own 变小 = GMEM 分层有效；60 s 停顿与 VkResultCode(-13) 两版都有 = 与本实验无关')


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    cur = collect(sys.argv[1])
    show(cur)
    ch128(sys.argv[1])
    if len(sys.argv) >= 3 and os.path.isfile(sys.argv[2]):
        compare(cur, collect(sys.argv[2]))


if __name__ == '__main__':
    main()
