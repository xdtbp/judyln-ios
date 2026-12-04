#!/bin/bash
# judyln 内核构建驱动脚本（在 WSL 里跑，避免嵌套引号问题）
#   bash wsl-build.sh check-sdk    校验 iPhoneOS SDK
#   bash wsl-build.sh deps         准备 xnu-deps
#   bash wsl-build.sh build        编译内核
set -u

export DIPPER_PROJECT_ROOT="$HOME/dipper-xnu"
export THEOS="$DIPPER_PROJECT_ROOT/local/theos"
# 注意：**不要**把 $THEOS/toolchain/linux/iphone/bin 加进 PATH。
# 那个目录里的 gcc/clang 是给 iOS 交叉编译用的包装器（clang-11），
# 一旦排在最前，configure 检查主机编译器就会报 "unsupported option '--64'"，
# 导致 mig 等 host 工具全部构建失败。THEOS 只用于定位 SDK，由 xnu-env.sh 自己取。

cd "$DIPPER_PROJECT_ROOT" || exit 1

echo "== DIPPER_PROJECT_ROOT = $DIPPER_PROJECT_ROOT"
echo "== THEOS               = $THEOS"

case "${1:-}" in
  check-sdk)
    python3 tools/check-sdk.py "$THEOS/sdks/iPhoneOS16.5.sdk"
    ;;
  deps)
    cd "$DIPPER_PROJECT_ROOT/work/hackios" || exit 1
    bash xnu-deps/setup.sh
    ;;
  build)
    cd "$DIPPER_PROJECT_ROOT/work/hackios" || exit 1
    bash xnu-build.sh -j8 build
    ;;
  *)
    echo "usage: $0 {check-sdk|deps|build}"
    exit 2
    ;;
esac
