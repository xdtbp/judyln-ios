#!/usr/bin/env python3
# 用缩进层级解析 dtc 输出：节点 = "名称 {"，属性 = 更深的缩进。
# 输出每个节点的 (路径, compatible, status)，再按 compatible 汇总。
import re, sys, collections

path = sys.argv[1] if len(sys.argv) > 1 else '/root/sda-boot/judyln.dts'
text = open(path, encoding='utf-8', errors='replace').read().splitlines()

node_open = re.compile(r'^(\t*)([^\t].*?)\s*\{\s*$')
prop = re.compile(r'^(\t*)([A-Za-z0-9,_+\-#]+)\s*=\s*(.*);\s*$')

stack = []                  # [(depth, name)]
info = {}                   # path -> {'compatible': str, 'status': str}
order = []

for ln in text:
    m = node_open.match(ln)
    if m:
        depth = len(m.group(1))
        name = m.group(2).strip()
        while stack and stack[-1][0] >= depth:
            stack.pop()
        stack.append((depth, name))
        p = '/' + '/'.join(n for _, n in stack)
        info[p] = {'compatible': None, 'status': None}
        order.append(p)
        continue
    m = prop.match(ln)
    if m and stack:
        depth = len(m.group(1))
        while stack and stack[-1][0] >= depth:
            stack.pop()
        if not stack:
            continue
        p = '/' + '/'.join(n for _, n in stack)
        key, val = m.group(2), m.group(3)
        if p not in info:
            info[p] = {'compatible': None, 'status': None}
            order.append(p)
        if key == 'compatible':
            vs = re.findall(r'"([^"]*)"', val)
            if vs:
                info[p]['compatible'] = vs[0]
        elif key == 'status':
            vs = re.findall(r'"([^"]*)"', val)
            if vs:
                info[p]['status'] = vs[0]

agg = collections.defaultdict(lambda: {'n': 0, 'status': set(), 'ex': []})
for p in order:
    c = info[p]['compatible']
    if not c:
        continue
    e = agg[c]
    e['n'] += 1
    e['status'].add(info[p]['status'] or 'okay-by-default')
    if len(e['ex']) < 2:
        e['ex'].append(p)

for c in sorted(agg):
    e = agg[c]
    print('%-44s x%-3d %-22s %s' % (c, e['n'], ','.join(sorted(e['status'])), e['ex'][0]))
