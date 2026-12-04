#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LG G7 judyln 渲染诊断 —— klog.txt 分析（第一步：CA 节奏定位）

用法:
    python3 klog_display_diag.py [klog.txt路径]
    默认读 G:/klog.txt

回答的问题:
  1. CA 认为 display 是多少 Hz？(EXP-0158: redwood: display: refreshRate ...)
  2. display link 的 preferredFramesPerSecond 是多少？(EXP-0159: redwood: link ...)
  3. 真实帧间隔分布（frame N came X us after the one before）
  4. GL 内外时间占比（waiting: A the pictures, B the fence, C the rest）
  5. 触摸延迟三段拆分（tl: p / tl: i）
  6. MPS 崩溃 / fb_flip / fb_native 状态
"""
import re
import sys
import statistics

PATH = sys.argv[1] if len(sys.argv) > 1 else 'G:/klog.txt'

try:
    text = open(PATH, 'r', encoding='utf-8', errors='replace').read()
except OSError as e:
    print('无法读取 %s: %s' % (PATH, e))
    sys.exit(1)

lines = text.splitlines()
print('klog: %s，共 %d 行' % (PATH, len(lines)))
print('=' * 72)

# 1. EXP-0158 display 诊断
disp = [l.strip() for l in lines if 'redwood: display:' in l]
print('\n[1] CA display 诊断（EXP-0158，%d 条）' % len(disp))
for l in disp[:10]:
    print('   ', l)
if len(disp) > 10:
    print('    ...（共 %d 条，去重值: %s）' % (
        len(disp), sorted(set(re.findall(r'refreshRate (\S+)', text)))))

# 2. EXP-0159 link 诊断
link = [l.strip() for l in lines if 'redwood: link' in l]
print('\n[2] display link 诊断（EXP-0159，%d 条）' % len(link))
for l in link[:10]:
    print('   ', l)
fps = [int(x) for x in re.findall(r'preferredFramesPerSecond\D+(\d+)', text)]
if fps:
    print('    preferredFramesPerSecond 取值分布:', {v: fps.count(v) for v in sorted(set(fps))})

# 3. 真实帧间隔
pairs = [(int(a), int(b), int(c) if c else -1) for a, b, c in
         re.findall(r'frame (\d+) came (\d+) us after the one before'
                    r'(?:; (\d+) us of that inside GL calls)?', text)]
print('\n[3] 真实帧间隔（%d 个样本）' % len(pairs))
if pairs:
    iv = sorted(b for _, b, _ in pairs)
    igl = sorted(c for _, _, c in pairs if c >= 0)
    def pct(v, p):
        return v[max(0, min(len(v) - 1, int(len(v) * p)))]
    med = statistics.median(iv)
    print('    间隔: min=%d 中位=%.0f p95=%d max=%d us' % (iv[0], med, pct(iv, 0.95), iv[-1]))
    print('    → 折合 %.1f fps（中位）' % (1e6 / med if med else 0))
    if igl:
        print('    其中 GL 内: min=%d 中位=%.0f max=%d us，GL 外平均 %.0f us' % (
            igl[0], statistics.median(igl), igl[-1],
            (sum(b - c for _, b, c in pairs if c >= 0) / max(1, len(igl)))))
else:
    print('    （无 frame came 样本 —— GL 路径可能没起来）')

# 4. waiting 拆分
w = [(int(a), int(b), int(c)) for a, b, c in
     re.findall(r'waiting: (\d+) the pictures, (\d+) the fence, (\d+) the rest', text)]
print('\n[4] waiting 拆分（%d 条）' % len(w))
if w:
    s = [sum(x) for x in zip(*w)]
    n = len(w)
    print('    平均: the pictures=%d the fence=%d the rest=%d us' % (s[0] / n, s[1] / n, s[2] / n))

# 5. 触摸延迟
tlp = [l.strip() for l in lines if re.search(r'\btl: p ', l)]
tli = [l.strip() for l in lines if re.search(r'\btl: i ', l)]
print('\n[5] 触摸延迟（驱动侧 %d 条 / 用户态 %d 条）' % (len(tlp), len(tli)))
for l in tlp[:3]:
    print('   ', l)
for l in tli[:3]:
    print('   ', l)

# 6. 其他状态
feat = re.findall(r'feature profile (\d+)', text)
print('\n[6] 其他状态')
print('    feature profile 出现 %d 次，值分布: %s' % (
    len(feat), {v: feat.count(v) for v in sorted(set(feat))} or '（无 —— Metal 路径未触发）'))
assert_hit = [l.strip() for l in lines if 'failed assertion' in l]
print('    MPS failed assertion: %d 次' % len(assert_hit))
for pat, name in [('fb_flip', 'fb_flip'), ('fb_native', 'fb_native'), ('SSPP0 size', 'SSPP0 size 检查')]:
    c = text.count(pat)
    if c:
        print('    %s: %d 次' % (name, c))
cost = re.findall(r'mi8gpu: cost: (.*)', text)
if cost:
    print('    GPU cost 末条:', cost[-1].strip())

# 结论
print('\n' + '=' * 72)
print('结论:')
if disp:
    rr = re.findall(r'refreshRate (\S+)', text)
    vals = sorted(set(rr))
    if vals and all(v in ('10', '10.0', '10Hz', '10hz') for v in vals):
        print('  [确认] CA 认为屏是 10Hz —— 10fps 节奏源坐实，下一步修显示刷新率上报/VBL。')
    elif vals and all(v.startswith('60') for v in vals):
        print('  [反转] CA 知道 60Hz 但仍 ~100ms/帧 —— 问题不在刷新率上报，')
        print('         下一步试验 ca_vbl=1（CA 用显示 VBL 定节奏，代码已实现未启用）。')
    else:
        print('  [待判] refreshRate 值: %s —— 结合帧间隔人工判断。' % vals)
else:
    print('  [缺失] 没有 redwood: display: 行 —— EXP-0158 未触发。排查顺序:')
    print('         1) kern.bootargs 是否真含 touch_lat=1（找 klog 里 bootargs 回显）')
    print('         2) ramdisk 里 inject_sb 是否带诊断代码（本盘 ramdisk 1a824a2a）')
    print('         3) SpringBoard 是否起到了该代码路径')
if pairs:
    med = statistics.median(sorted(b for _, b, _ in pairs))
    print('  帧节奏: 中位 %.0f us ≈ %.1f fps' % (med, 1e6 / med if med else 0))
else:
    print('  帧节奏: 无样本')
