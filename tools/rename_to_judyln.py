#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
rename_to_judyln.py -- 分阶段把 dipper / redwood 命名规范化为 judyln。

默认 **dry-run**：只扫描并生成报告，不写任何文件。
必须显式 --apply --stage N 才动手，且建议只在项目副本（如 D:/zh/rexun）里跑。

  python tools/rename_to_judyln.py ROOT --stage 1                 # 预演
  python tools/rename_to_judyln.py ROOT --stage 1 --apply          # 执行阶段 1
  python tools/rename_to_judyln.py ROOT --stage 1 --report PATH    # 报告路径

阶段见 docs/naming-judyln.md：
  1 描述性文字、注释、文档、目录名、归档 *.before-* 冗余文件（低风险）
  2 源文件名 + include/构建脚本引用（中风险，需完整构建）
  3 挂载路径 / sysctl / Mach 服务 / 设备节点 / dylib 名（高风险，需上机）
  4 REDWOOD_* ABI 常量与宏（中风险，需内核+用户态联编）

排除：第三方依赖、官方存档、历史实验记录、法律文件、二进制。
"""
import argparse
import os
import re
import shutil

TEXT_EXT = {'.c', '.h', '.m', '.mm', '.cpp', '.cc', '.py', '.sh', '.md', '.txt',
            '.plist', '.conf', '.cfg', '.yaml', '.yml', '.json', '.patch', '.dts', '.dtsi'}
EXCLUDE_DIRS = {'.git', 'node_modules', '__pycache__', 'xnu-deps', 'prebuilt',
                'site', 'archive', '归档_metalapi', 'usb-archive', 'deprecated-tools'}
EXCLUDE_FILES = ('gpu-fix-plan.md', 'naming-judyln.md', 'naming-judyln-report.md',
                 'LEGAL', 'LICENSE', 'COMPLIANCE', 'THIRD_PARTY_LICENSES')

# (正则, 替换, 阶段, 说明)
RULES = [
    (re.compile(r'\bdipper\b'), 'judyln', 1, '描述性 dipper'),
    (re.compile(r'\bDipper\b'), 'Judyln', 1, '描述性 Dipper'),
    (re.compile(r'\bredwood\b(?!\.md|\.patch)'), 'judyln', 1, '描述性 redwood'),
    (re.compile(r'\bRedwood\b'), 'Judyln', 1, '描述性 Redwood'),
    (re.compile(r'/redwood/'), '/judyln/', 3, '挂载路径'),
    (re.compile(r'kern\.redwood_'), 'kern.judyln_', 3, 'sysctl'),
    (re.compile(r'com\.redwood\.'), 'com.judyln.', 3, 'Mach 服务 / job label'),
    (re.compile(r'/dev/redwood-'), '/dev/judyln-', 3, '设备节点'),
    (re.compile(r'libredwood'), 'libjudyln', 3, '动态库名'),
    (re.compile(r'\bREDWOOD_'), 'JUDYLN_', 4, 'ABI 常量/宏'),
    (re.compile(r'\bredwood_'), 'judyln_', 4, 'C 符号前缀'),
]

# 阶段 1 不能碰的运行时字符串（这些属于阶段 3/4）
STAGE1_GUARD = re.compile(r'/redwood/|kern\.redwood_|com\.redwood\.|/dev/redwood-|'
                          r'libredwood|REDWOOD_|redwood_[a-z]')


def wanted(path, root):
    rel = os.path.relpath(path, root).replace('\\', '/')
    parts = rel.split('/')
    if any(p in EXCLUDE_DIRS for p in parts[:-1]):
        return False
    if any(parts[-1] == f or parts[-1].startswith(f + '.') for f in EXCLUDE_FILES):
        return False
    if os.path.splitext(path)[1].lower() not in TEXT_EXT:
        return False
    return True


def main():
    ap = argparse.ArgumentParser(description='分阶段 judyln 命名规范化（默认 dry-run）')
    ap.add_argument('root')
    ap.add_argument('--stage', type=int, default=1, choices=[1, 2, 3, 4])
    ap.add_argument('--apply', action='store_true')
    _default_report = os.path.join(
        os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')),
        'out', 'naming-judyln-report.md')
    ap.add_argument('--report', default=_default_report)
    a = ap.parse_args()

    if not os.path.isdir(a.root):
        raise SystemExit('目录不存在: ' + a.root)

    changes, renames, skipped = [], [], 0
    for base, dirs, files in os.walk(a.root):
        dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
        for name in files:
            path = os.path.join(base, name)
            if not wanted(path, a.root):
                skipped += 1
                continue
            try:
                text = open(path, encoding='utf-8').read()
            except (UnicodeDecodeError, OSError):
                skipped += 1
                continue
            new = text
            for rx, rep, stage, _ in RULES:
                if stage != a.stage:
                    continue
                if stage == 1:
                    # 只替换不含运行时契约的行
                    lines = new.splitlines(keepends=True)
                    new = ''.join(rx.sub(rep, ln) if not STAGE1_GUARD.search(ln) else ln
                                  for ln in lines)
                else:
                    new = rx.sub(rep, new)
            if new != text:
                changes.append((path, sum(1 for x, y in zip(text.splitlines(), new.splitlines()) if x != y)))
                if a.apply:
                    with open(path, 'w', encoding='utf-8', newline='') as f:
                        f.write(new)
            # 阶段 2：文件名重命名（只记录，真正改名需联动 include，单独执行）
            if a.stage == 2 and ('redwood' in name or 'dipper' in name):
                renames.append((path, name.replace('redwood', 'judyln').replace('dipper', 'judyln')))

    total = sum(n for _, n in changes)
    lines = [
        '# judyln 命名规范化报告', '',
        '- 根目录: `%s`' % a.root,
        '- 阶段: %d' % a.stage,
        '- 模式: **%s**' % ('APPLY（已写盘）' if a.apply else 'dry-run（未改动任何文件）'),
        '- 命中文件: %d，改动行: %d，跳过: %d' % (len(changes), total, skipped), '',
        '## 命中文件', '',
    ]
    lines += ['- `%s` (%d 行)' % (p, n) for p, n in changes[:200]]
    if len(changes) > 200:
        lines.append('- ... 其余 %d 个文件省略' % (len(changes) - 200))
    if a.stage == 2 and renames:
        lines += ['', '## 阶段 2 待改名文件（需同步改 include / 构建脚本）', '']
        lines += ['- `%s` -> `%s`' % (os.path.basename(p), os.path.basename(q)) for p, q in renames[:100]]
        lines += ['', '注：脚本**不会自动改文件名**，避免引用失效；请按上表逐项联动修改后重新构建。']
    lines += ['', '## 提醒', '',
              '- 阶段 3/4 涉及 ABI 与运行时字符串，必须完整构建 + 重打 ramdisk + 上机逐项验证。',
              '- 执行前确认已有完整备份（`D:/zh/rexun/v1.0`）。', '']
    os.makedirs(os.path.dirname(a.report), exist_ok=True)
    with open(a.report, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))
    print('阶段 %d / %s：命中 %d 文件、%d 行改动；跳过 %d' %
          (a.stage, 'APPLY' if a.apply else 'dry-run', len(changes), total, skipped))
    print('报告:', a.report)
    if not a.apply:
        print('未改动任何文件。确认报告后再加 --apply。')


if __name__ == '__main__':
    main()
