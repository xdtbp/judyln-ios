#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
S=userland/src/eagl.c
echo "=== wait_for_frames / sync_frames 定义与默认值 ==="
grep -n "wait_for_frames\|sync_frames\|share_surfaces" "$S" | head -20
echo "=== 解析 boot-arg 处 ==="
grep -n "glwait\|glsync\|glcopy\|PE_parse_boot_argn\|parse_boot_arg" "$S" | head -20
