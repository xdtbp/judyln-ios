#!/usr/bin/env bash
# 统一构建入口。在 WSL 发行版 Hackios 里执行。
# 源码树若迁移，改下面的 SRC 或运行前 export SRC=/new/path。
set -euo pipefail

SRC="${SRC:-/root/dipper-xnu/work/hackios}"
CMD="${1:-check}"

need() {
    if [ ! -e "$1" ]; then
        echo "缺少: $1" >&2
        echo "若源码树不在 $SRC，请: export SRC=/your/path" >&2
        exit 2
    fi
}

case "$CMD" in
    kernel)
        need "$SRC/xnu-build.sh"
        cd "$SRC" && ./xnu-build.sh
        echo "内核产物: $SRC/xnu-src/xnu-8796.121.2/BUILD/obj/DEVELOPMENT_ARM64_BCM2837/mach.development.bcm2837"
        echo "注意: check_all_exports 报错是树上既有不一致，用时间戳+strings 确认是否重链。"
        ;;
    loader)
        need "$SRC/xnuloader/build.sh"
        cd "$SRC/xnuloader" && ./build.sh
        ;;
    userland)
        need "$SRC/xnu-env.sh"
        need "$SRC/userland/build.sh"
        # shellcheck disable=SC1090
        source "$SRC/xnu-env.sh"
        cd "$SRC/userland"
        echo "userland/build.sh 需要具体 target（见脚本头部用法）。"
        echo "常用: ./build.sh <target>   # 产物落在 obj/，再由 mk_rd.sh 拷进 rootx/lib"
        ;;
    ramdisk)
        need "$SRC/tools/apfs/mkapfs.py"
        echo "ramdisk 从 /root/sda-boot/rootx 打包；改完用户态后先确认 obj 的库已拷进 rootx/lib。"
        echo "推荐用: python3 /mnt/d/zh/rexun/tools/rebuild_ramdisk.py <基准.apfs> <目录> <新.apfs> ..."
        echo "        然后 cmp_apfs.py 逐文件验证，再 pack_payload.py --ramdisk 打包。"
        ;;
    all)
        "$0" kernel
        "$0" loader
        "$0" userland
        "$0" ramdisk
        ;;
    check)
        echo "SRC=$SRC"
        for f in xnu-build.sh xnu-env.sh xnuloader/build.sh userland/build.sh \
                 tools/apfs/mkapfs.py tools/apfs/apfs.py; do
            if [ -e "$SRC/$f" ]; then echo "  [ok] $f"; else echo "  [MISSING] $f"; fi
        done
        ;;
    *)
        echo "用法: bash scripts/build.sh {kernel|loader|userland|ramdisk|all|check}" >&2
        exit 1
        ;;
esac
