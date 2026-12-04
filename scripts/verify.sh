#!/usr/bin/env bash
# 离线静态验证。可在 Git Bash / WSL 里跑；不编译、不上机。
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
fail=0

echo "=== rexun 离线验证 ==="
echo "根目录: $ROOT"

echo
echo "--- 1) Python 工具语法 ---"
for f in "$ROOT"/tools/*.py; do
    [ -f "$f" ] || continue
    if python3 -m py_compile "$f" 2>/dev/null; then
        echo "  [ok] $(basename "$f")"
    else
        echo "  [FAIL] $(basename "$f")"; fail=1
    fi
done

echo
echo "--- 2) 文档索引完整性 ---"
for f in README.md CHANGELOG.md BUILD.md VERSION docs/README.md \
         docs/00-overview.md docs/01-build-and-boot.md \
         docs/02-component-audit.md docs/03-performance.md \
         docs/04-upstream-conformance.md docs/05-naming-judyln.md \
         docs/06-debug-guide.md docs/07-directory-layout.md; do
    if [ -f "$ROOT/$f" ]; then echo "  [ok] $f"; else echo "  [MISSING] $f"; fail=1; fi
done

echo
echo "--- 3) 固件 sha ---"
for f in payload.bin loader.efi judyln.tag payload-previous.bin; do
    if [ -f "$ROOT/firmware/$f" ]; then
        echo "  $(sha256sum "$ROOT/firmware/$f" | cut -c1-16)  $f"
    else
        echo "  [MISSING] firmware/$f"; fail=1
    fi
done

echo
echo "--- 4) v1.0 基线存在 ---"
for d in source host firmware; do
    if [ -d "$ROOT/v1.0/$d" ]; then
        n=$(find "$ROOT/v1.0/$d" -type f 2>/dev/null | wc -l)
        echo "  [ok] v1.0/$d ($n 文件)"
    else
        echo "  [MISSING] v1.0/$d"; fail=1
    fi
done

echo
echo "--- 5) 命名规范化 dry-run（不写文件）---"
if [ -f "$ROOT/tools/rename_to_judyln.py" ]; then
    python3 "$ROOT/tools/rename_to_judyln.py" "$ROOT/docs" --stage 1 \
        --report "$ROOT/out/naming-dryrun.md" 2>/dev/null || true
    echo "  报告: out/naming-dryrun.md"
fi

echo
if [ "$fail" -eq 0 ]; then
    echo "=== 静态验证通过（未包含编译与上机验证）==="
else
    echo "=== 存在问题，见上面 [FAIL] / [MISSING] ==="
fi
exit "$fail"
