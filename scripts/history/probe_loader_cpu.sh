#!/bin/bash
L=/root/dipper-xnu/work/hackios/xnuloader/loader.c
echo "=== loader.c 里 cpu 枚举 / DTB /cpus 生成 ==="
grep -n "cores for the kernel\|cores_per_cluster\|cpu_mpidr\|mpidr\|/cpus\|device_type.*cpu\|enable-method\|small_cores\|core_shift\|cpu\[\|num_cpus\|cpus=" "$L" | head -50
