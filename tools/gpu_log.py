#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gpu_log.py -- 从 klog-full.txt（loader 增量追加、全程不截断的完整日志）里抽出
GPU / 帧时序子集，并给一份突发卡顿报告。

用法:
    python H:/xxnnuu/tools/gpu_log.py                 # 默认 G:/klog-full.txt，回退 G:/klog.txt
    python H:/xxnnuu/tools/gpu_log.py <日志文件>     # 也可以是 logs/usb-*/ 里归档的那份
    python H:/xxnnuu/tools/gpu_log.py --subset-only  # 只抽子集，不统计

产出:
    H:/xxnnuu/logs/gpu-log-<时间戳>.txt   GPU / 帧时序子集（"单开一个 log"）
    控制台                                帧间隔 / SpringBoard 主线程 / 卡顿长尾

完整日志永远保留在 klog-full.txt，前缀集合在 PREFIXES；想改筛选条件直接改了重跑，
不需要重新上机。
"""
import os
import re
import sys
import datetime
from array import array

# rexun: derive output from the project root; override with REXUN_LOGS / REXUN_USB.
_ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
_USB = os.environ.get('REXUN_USB', 'G:/')
DEFAULT = _USB + 'klog-full.txt'
FALLBACK = _USB + 'klog.txt'
OUTDIR = os.environ.get('REXUN_LOGS', os.path.join(_ROOT, 'logs'))

PREFIXES = (
    'mi8gpu:', 'redwood-gl:', 'tl:', 'adreno:', 'msm:', 'fb_split:',
    'MiniIOMobileFramebuffer: fb_', 'MiniIOMobileFramebuffer: the display',
)

A = re.compile(r'^tl: a (\d+) (\d+) (\d+)\s*$')       # SpringBoard 每一圈 runloop
S = re.compile(r'^tl: s (\d+) at (\d+)\s*$')          # 每次 swap 交接
G = re.compile(r'redwood-gl: frame \d+ came (\d+) us after the one before; '
               r'(\d+) us of that inside GL calls')
I = re.compile(r'^tl: i \d+ posted (\d+)')            # 触摸样本，用来圈出手势段


def report(name, vals):
    if not vals:
        print('  %-18s (无数据)' % name)
        return
    v = sorted(vals)
    p = lambda q: v[min(len(v) - 1, int(len(v) * q))]
    print('  %-18s n=%-8d min %8d  p50 %8d  p90 %8d  p95 %8d  p99 %8d  p99.9 %8d  max %9d'
          % (name, len(v), v[0], p(.5), p(.9), p(.95), p(.99), p(.999), v[-1]))


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    subset_only = '--subset-only' in sys.argv
    path = args[0] if args else (DEFAULT if os.path.isfile(DEFAULT) else FALLBACK)
    if not os.path.isfile(path):
        sys.exit('找不到日志: %s' % path)
    is_snapshot = os.path.basename(path).lower() != 'klog-full.txt'
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    os.makedirs(OUTDIR, exist_ok=True)
    out = os.path.join(OUTDIR, 'gpu-log-%s.txt' % stamp)

    woke, commit, done, frames = array('Q'), array('Q'), array('Q'), array('Q')
    gl_ival, gl_cost, touch = [], [], []
    total = kept = 0
    with open(path, 'r', encoding='utf-8', errors='replace') as fi, \
            open(out, 'w', encoding='utf-8') as fo:
        for line in fi:
            total += 1
            if line.startswith(PREFIXES):
                fo.write(line)
                kept += 1
            m = A.match(line)
            if m:
                woke.append(int(m[1]))
                commit.append(int(m[2]))
                done.append(int(m[3]))
                continue
            m = S.match(line)
            if m:
                frames.append(int(m[2]))
                continue
            m = G.search(line)
            if m:
                iv, cost = int(m[1]), int(m[2])
                if 0 < iv < 1000000:
                    gl_ival.append(iv)
                    gl_cost.append(cost)
                continue
            m = I.match(line)
            if m:
                touch.append(int(m[1]))

    print('日志: %s  (%d 行, %.1f MB)' % (path, total, os.path.getsize(path) / 1e6))
    if is_snapshot:
        print('注意: 这是 klog.txt 快照，中间可能已被 1 MiB 日志环丢掉；'
              '只有 klog-full.txt 才有全程。')
    print('GPU/帧时序子集 -> %s  (%d 行)' % (out, kept))
    if subset_only or not woke:
        return

    print('\n=== SpringBoard 主线程 runloop (tl: a) ===')
    print('  跨度 %.2f s, %d 圈' % ((done[-1] - woke[0]) / 1e6, len(woke)))
    totals = [d - w for w, d in zip(woke, done)]
    report('整圈 DONE-WOKE', totals)
    report('唤醒->commit', [c - w for w, c in zip(woke, commit)])
    report('commit 本身', [d - c for c, d in zip(commit, done)])
    report('相邻唤醒间隔', [woke[i] - woke[i - 1] for i in range(1, len(woke))])
    for th in (33000, 50000, 100000):
        n = sum(1 for x in totals if x > th)
        print('  整圈 > %6d us: %5d 圈 (%.3f%%)' % (th, n, 100.0 * n / len(totals)))
    gaps = sorted((woke[i] - woke[i - 1] for i in range(1, len(woke))), reverse=True)
    print('  最大 8 次唤醒空档 (us):', gaps[:8])

    if len(frames) > 2:
        print('\n=== 出帧间隔 (tl: s = swap 交接, 排除 >1s 断档) ===')
        fg = [frames[i] - frames[i - 1] for i in range(1, len(frames))]
        good = [g for g in fg if 0 < g < 1000000]
        report('帧间隔', good)
        if good:
            med = sorted(good)[len(good) // 2]
            print('  中位 %.1f fps;  >2x 中位的卡顿 %d 次'
                  % (1e6 / med, sum(1 for g in good if g > 2 * med)))
        print('  注意: 画面静止时 swap 稀疏, 全程中位会被 idle 拉到 ~10 fps;')
        print('        看流畅度请用下面的「手势期」, 或 redwood-gl 的 GL 内耗时。')

    if gl_ival:
        print('\n=== redwood-gl 抽样帧 (真实渲染, 排除 >1s 断档) ===')
        report('帧间隔', gl_ival)
        report('GL 内耗时', gl_cost)
        print('  注: 抽样含静止期; 静止时 GL 内只需几 ms, 帧间隔自然拉长。')

    if touch and len(frames) > 2:
        secs = sorted({int(t // 1000000) for t in touch})
        segs = []
        st = pr = secs[0]
        for s in secs[1:]:
            if s - pr <= 2:
                pr = s
            else:
                segs.append((st, pr))
                st = pr = s
        segs.append((st, pr))
        times = sorted(frames)
        print('\n=== 手势期帧率 (tl: i 触摸密集段, %d 段) ===' % len(segs))
        for a, z in segs:
            gaps = [times[i] - times[i - 1] for i in range(1, len(times))
                    if a * 1000000 <= times[i] <= (z + 1) * 1000000
                    and 0 < times[i] - times[i - 1] < 1000000]
            if gaps:
                q = sorted(gaps)
                print('  %4d-%4ds  swap %4d 次  中位 %6d us (%.1f fps)  max %d us'
                      % (a, z, len(q), q[len(q) // 2], 1e6 / q[len(q) // 2], q[-1]))


if __name__ == '__main__':
    main()
