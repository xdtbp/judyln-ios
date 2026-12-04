#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
metal_log.py —— 把一次上机的 klog-full.txt 读成一张表。

上机一次很贵（拆装 U 盘 + 复位），所以日志要一次榨干：这个脚本只认关键行，把
「内核发属性 / 每个 metal 阶段的结论 / 设备自称的能力 / CA 自己的抱怨 / 崩溃在谁身上 /
自愈有没有动」拼成一张表，最后给一句判断 + 下一步。

用法:
  python tools/metal_log.py [klog-full.txt]        # 不给就用 U 盘根目录那份
"""
import os
import re
import sys

USB = 'G:/klog-full.txt'

STAGE_RE = re.compile(r'^metal_test: \[( ok |FAIL|skip)\] (.+?)(?: -- (.*))?$')
INFO_RE = re.compile(r'^metal_test: \[info\] (.+)$')

# 值得单独成行的 info：设备自述、selector 普查、着色器入口、计数器
INFO_WANTED = ('selector', 'not answered', 'air entry', 'functions', 'counters',
               'feature set', 'families answered', 'describes itself', 'name:functionType',
               'metallib', 'default.metallib')


def load(path):
    with open(path, 'rb') as f:
        return f.read().decode('utf-8', 'replace').splitlines()


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else USB
    if not os.path.isfile(path):
        sys.exit('没有日志: ' + path)
    lines = load(path)
    print('日志: %s  (%d 行, %.1f MB)' % (path, len(lines), os.path.getsize(path) / 1048576.0))
    print()

    # 1. 内核有没有在注册时就把属性发出去（metal=3 的关键证据）
    # 内核的 IOLog 不进 klog（这是本移植的老坑），所以「内核有没有在注册时发属性」要看
    # metal_test 第一次读注册表时看到的是不是已经 set 了 —— 那才是可观测的证据。
    published = [l for l in lines if 'published here, before launchd' in l]
    early = [l for l in lines if 'MetalPluginName set, MetalPluginClassName set (before this run)' in l]
    gate = [l for l in lines if 'this service takes' in l and 'IOAcceleratorES' in l]
    print('=== 闸门 ===')
    for l in gate[:2]:
        print('  ' + l.split('IOAcceleratorES: ', 1)[-1].strip())
    if published:
        print('  内核注册时发布属性: 是（IOLog 那行进到了 klog）')
    elif early:
        print('  内核注册时发布属性: 是（metal_test 一开始读注册表就已经是 set —— 说明在它之前就有人发了）')
    else:
        print('  内核注册时发布属性: 否（metal<3，或这一版内核没有这段）')

    # 2. 每个阶段的最终结论（同一阶段可能出现在多个子进程里，取最差）
    order, worst = [], {}
    for l in lines:
        m = STAGE_RE.match(l)
        if not m:
            continue
        mark, what, detail = m.group(1).strip(), m.group(2), (m.group(3) or '')
        if what not in worst:
            order.append(what)
            worst[what] = (mark, detail)
        elif mark == 'FAIL':
            worst[what] = (mark, detail)

    print()
    print('=== metal_test 的结论 ===')
    for what in order:
        mark, detail = worst[what]
        head = detail if len(detail) <= 110 else detail[:107] + '...'
        print('  [%-4s] %s%s' % (mark, what, ('\n           ' + head) if head else ''))

    info = []
    for l in lines:
        m = INFO_RE.match(l)
        if not m:
            continue
        text = m.group(1)
        if any(w in text for w in INFO_WANTED):
            info.append(text)
    if info:
        print()
        print('=== 细节 ===')
        for l in info:
            print('  ' + (l if len(l) <= 150 else l[:147] + '...'))

    # 3. 窗口服务器到底用了什么
    print()
    print('=== 窗口服务器 ===')
    gles = sum(1 for l in lines if l.startswith('redwood-gl: frame'))
    no_device = [l for l in lines if 'metal: no device in this process' in l]
    opened = [l for l in lines if 'judyln-metal: native_bridge_metal_open returned' in l
              and 'backboardd' in l]
    taken = [l for l in lines if 'taken out of the window server' in l]
    print('  GLES 出帧日志: %d 条 %s' % (gles, '（CA 仍在 OpenGL ES 上）' if gles else '（没有 GLES 出帧 = 可能已换成 Metal）'))
    if opened:
        print('  backboardd 自己开出了 device 共 %d 次：' % len(opened))
        print('    ' + opened[0].strip()[:170])
    if taken:
        print('  但 device 被撤走: ' + taken[0].split('redwood: ', 1)[-1].strip()[:150])
    if no_device:
        print('  ' + no_device[0].split('redwood: ', 1)[-1].strip())

    # 4. CA / m2v 自己的话（插件打开的三个开关：NATIVE_METAL_WARNINGS / NMB_LOG_STDERR / SHENG_LOG_GPU）
    msgs = [l for l in lines if 'native-metal' in l and 'judyln-metal' not in l]
    if msgs:
        print()
        print('=== 运行时与 CA 的抱怨 (%d 条) ===' % len(msgs))
        seen = set()
        shown = 0
        for l in msgs:
            key = l.split(': ', 1)[-1][:70]
            if key in seen:
                continue
            seen.add(key)
            print('  ' + l.strip()[:170])
            shown += 1
            if shown >= 14:
                print('  ...')
                break

    # 5. 自愈
    watch = [l for l in lines if l.startswith('metal_watch:')]
    if watch:
        print()
        print('=== 自愈看门狗 ===')
        for l in watch:
            print('  ' + l.split('metal_watch: ', 1)[-1].strip())

    # 6. 崩溃
    print()
    print('=== 崩溃 ===')
    crash = [l for l in lines if 'CRASH signal' in l]
    asserts = [l for l in lines if 'Assertion failed' in l or 'Assertion Macros' in l]
    killed = [l for l in lines if 'killed by signal' in l]
    sb = [l for l in lines if 'SpringBoard[' in l]
    bb = [l for l in lines if 'backboardd[' in l]
    for l in crash[:4]:
        print('  ' + l.split('metal_test: ', 1)[-1].strip())
    for l in asserts[:4]:
        print('  断言: ' + l.strip()[:160])
    for l in killed[:4]:
        print('  ' + l.strip())
    if not (crash or asserts or killed):
        print('  没有崩溃信号、没有断言失败')
    print('  SpringBoard 出现 %d 次, backboardd 出现 %d 次（反复重启会让这两个数特别大）' % (len(sb), len(bb)))

    # 7. 判断
    print()
    fails = [w for w in order if worst[w][0] == 'FAIL']
    if fails:
        print('判断: %d 个阶段失败 —— %s' % (len(fails), ', '.join(fails)))
    elif order:
        print('判断: 全部阶段通过')
    else:
        print('判断: 这次日志里没有 metal_test 的输出（没跑到，或日志被截断）')
    if gles:
        print('下一步: 窗口服务器仍在 GLES。看 device 有没有被撤走：撤了就是 camtl 那一位没生效或 CA 崩了，'
              '没撤但仍在 GLES 就是 CA 自己决定不用。')
    else:
        print('下一步: GLES 出帧日志消失 —— 看画面是否正常；正常就量帧率，然后动 GMEM。')


if __name__ == '__main__':
    main()
