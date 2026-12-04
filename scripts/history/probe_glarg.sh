#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1

echo "==================== 谁读 gl=1 ===================="
grep -rn '"gl=\|gl=1\|strstr(arguments, "gl=")' userland/src/*.c userland/src/*.m xnu-src/xnu-8796.121.2/iokit/Kernel/*.cpp xnuloader/*.c 2>/dev/null | head -10

echo
echo "==================== 谁读 gpu=1 ===================="
grep -rn 'gpu=1\|"gpu="' userland/src/*.c userland/src/*.m xnu-src/xnu-8796.121.2/iokit/Kernel/*.cpp xnuloader/*.c 2>/dev/null | head -10

echo
echo "==================== eagl 里 sysctl 调用与 size 打印 ===================="
grep -n 'kern.bootargs' -A 6 userland/src/eagl.c | head -20

echo
echo "==================== 当前 cmdline 字节长度 ===================="
python3 - <<'PY'
s = "debug=0x8 rd=md0 vtimer_intid=19 ufs_shared_pa=0x00000000a1652000 battery_shared_pa=0x00000000a1014000 -v debug=0x14e ufs=2 root_apfs=ufs_system_a small_cores_after=0 bootcpu=4 sw49410=1 gpu=1 mi8gpu_gmuclk=1 mi8gpu_zap_keep=1 buttons=1 battery=1 mi8rp_step=1 haptic=1 torch=3 switcher_wallpaper=1 gl=1 cpus=6"
print("len =", len(s))
for k in ("gpu=1","gl=1","cpus=6","switcher_wallpaper=1"):
    print(k, "at", s.index(k))
PY
