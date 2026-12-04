#!/usr/bin/env bash
# =============================================================================
# 把 judyln SD 卡驱动接进 Renegade edk2-sdm845 并出镜像
#
# 用法：
#   ./build.sh patch  /path/to/edk2-sdm845            # 只做文件拷贝 + dsc/fdf 打补丁
#   ./build.sh build  /path/to/edk2-sdm845            # 打补丁 + 调构建（自动用 docker）
#   ./build.sh inject /path/to/edk2-sdm845            # 收集产出的 .efi 并注入 boot img
#   ./build.sh all    /path/to/edk2-sdm845            # 三步全做
#
# 环境变量：
#   DEVICE=judyln          设备代号
#   BOOTIMG=../boot-judyln.img   原始镜像（inject 用）
#   DOCKER=1               用 docker-compose 构建（默认 1；0 则本机直接构建）
# =============================================================================
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEVICE="${DEVICE:-judyln}"
BOOTIMG="${BOOTIMG:-$HERE/out/boot-judyln.img}"
DOCKER="${DOCKER:-1}"
PKG_REL="SdhciMmcPkg"

die() { echo "错误: $*" >&2; exit 1; }

need_tree() {
  [[ -d "$1" ]] || die "找不到构建树: $1"
  [[ -f "$1/edk2/Conf/target.txt" || -d "$1/Platform" ]] || die "$1 看起来不是 edk2-sdm845 树"
}

# ---- 1. 拷贝模块 -------------------------------------------------------------
do_patch() {
  local tree="$1"
  need_tree "$tree"

  echo "==> 拷贝模块到 $tree/$PKG_REL/Driver/SdhciMmcDxe"
  mkdir -p "$tree/$PKG_REL/Driver/SdhciMmcDxe" "$tree/$PKG_REL/pkg"
  cp "$HERE"/SdhciMmcDxe/*.c "$HERE"/SdhciMmcDxe/*.h "$HERE"/SdhciMmcDxe/*.inf \
     "$tree/$PKG_REL/Driver/SdhciMmcDxe/"
  # 单独编三个 .efi 的小平台描述（不整包编时用）
  cp "$HERE/pkg/JudylnSd.dsc" "$tree/$PKG_REL/pkg/"
  # DSC 里的组件路径要跟着包目录改名，否则 -p 一跑就找不到 INF
  sed -i "s|JudylnSd/|$PKG_REL/|g" "$tree/$PKG_REL/pkg/JudylnSd.dsc"

  local dsc fdf
  dsc="$(find "$tree/Platform" -path "*sdm845*" -name "${DEVICE}.dsc" | head -1)"
  fdf="$(find "$tree/Platform" -path "*sdm845*" -name "${DEVICE}.fdf.inc" | head -1)"
  [[ -n "$dsc" ]] || die "找不到 ${DEVICE}.dsc（这个树可能还不支持 $DEVICE）"
  [[ -n "$fdf" ]] || die "找不到 ${DEVICE}.fdf.inc"

  echo "==> 打补丁: $dsc"
  python3 - "$dsc" "$PKG_REL" <<'PY'
import sys, pathlib
p = pathlib.Path(sys.argv[1]); pkg = sys.argv[2]
s = p.read_text()
add = [
    f"{pkg}/Driver/SdhciMmcDxe/SdhciMmcDxe.inf",
    f"{pkg}/Driver/SdhciMmcDxe/SdProbe.inf",
    "EmbeddedPkg/Universal/MmcDxe/MmcDxe.inf",
]
missing = [a for a in add if a not in s]
if not missing:
    print("    已经打过，跳过")
    raise SystemExit
if "[Components.common]" in s:
    for a in missing:
        s = s.replace("[Components.common]",
                      "[Components.common]\n  " + a, 1)
else:
    s += "\n[Components.common]\n" + "".join(f"  {a}\n" for a in missing)
p.write_text(s)
print("    +", ", ".join(missing))
PY

  echo "==> 打补丁: $fdf"
  python3 - "$fdf" "$PKG_REL" <<'PY'
import sys, pathlib
p = pathlib.Path(sys.argv[1]); pkg = sys.argv[2]
s = p.read_text()
add = [
    f"INF {pkg}/Driver/SdhciMmcDxe/SdhciMmcDxe.inf",
    f"INF {pkg}/Driver/SdhciMmcDxe/SdProbe.inf",
    "INF EmbeddedPkg/Universal/MmcDxe/MmcDxe.inf",
]
missing = [a for a in add if a not in s]
if not missing:
    print("    已经打过，跳过")
    raise SystemExit
s = s.rstrip("\n") + "\n\n// judyln SD 卡：主机驱动 + 消费者(MmcDxe) + 自检工具\n" + \
    "".join(a + "\n" for a in missing)
p.write_text(s)
print("    +", ", ".join(a.split()[1] for a in missing))
PY
}

# ---- 2. 构建 ----------------------------------------------------------------
do_build() {
  local tree="$1"
  need_tree "$tree"
  cd "$tree"
  if [[ "$DOCKER" == "1" ]] && command -v docker >/dev/null 2>&1; then
    echo "==> docker-compose run edk2 ./build.sh -d $DEVICE"
    docker-compose run --rm edk2 ./build.sh -d "$DEVICE"
  else
    echo "==> ./build.sh -d $DEVICE"
    ./build.sh -d "$DEVICE"
  fi
}

# ---- 3. 收集产物并注入 boot.img ---------------------------------------------
do_inject() {
  local tree="$1"
  local drv app
  drv="$(find "$tree/Build" -name 'SdhciMmcDxe.efi' | head -1)"
  app="$(find "$tree/Build" -name 'SdProbe.efi'    | head -1)"
  [[ -n "$drv" ]] || die "没找到 SdhciMmcDxe.efi，先跑 build"
  [[ -n "$app" ]] || die "没找到 SdProbe.efi，先跑 build"
  local mmc
  mmc="$(find "$tree/Build" -name 'MmcDxe.efi' | head -1)"
  [[ -n "$mmc" ]] || echo "提示: 没找到 MmcDxe.efi（用整包构建时不需要单独注入它）"

  echo "==> 驱动: $drv"
  echo "==> 自检: $app"

  mkdir -p "$HERE/out"
  cp "$drv" "$HERE/out/SdhciMmcDxe.efi"
  cp "$app" "$HERE/out/SdProbe.efi"
  if [[ -n "$mmc" ]]; then cp "$mmc" "$HERE/out/MmcDxe.efi"; fi

  if [[ -f "$BOOTIMG" ]]; then
    echo "==> 注入到 $BOOTIMG"
    local args=(--efi "$HERE/out/SdhciMmcDxe.efi" --name "SdhciMmcDxe")
    args+=(--efi "$HERE/out/SdProbe.efi" --name "SdProbe")
    if [[ -n "$mmc" ]]; then args+=(--efi "$HERE/out/MmcDxe.efi" --name "MmcDxe"); fi
    python3 "$HERE/../tools/jbootimg.py" inject "$BOOTIMG" "${args[@]}" \
      -o "$HERE/out/boot-judyln-sd.img"
  else
    echo "提示: 没有 $BOOTIMG，跳过注入（用 BOOTIMG=... 指定）"
  fi
}

# ---- main -------------------------------------------------------------------
cmd="${1:-}"; tree="${2:-}"
[[ -n "$cmd" && -n "$tree" ]] || { sed -n '2,20p' "$0"; exit 1; }
case "$cmd" in
  patch)  do_patch  "$tree" ;;
  build)  do_patch  "$tree"; do_build "$tree" ;;
  inject) do_inject "$tree" ;;
  all)    do_patch  "$tree"; do_build "$tree"; do_inject "$tree" ;;
  *) die "未知命令: $cmd" ;;
esac
