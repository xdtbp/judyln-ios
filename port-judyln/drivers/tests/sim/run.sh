#!/usr/bin/env bash
# 在本机（x86_64）上跑驱动的语法检查 + 逻辑回归，不需要 ARM 工具链。
#   ./tests/sim/run.sh
set -e
cd "$(dirname "$0")/../.."          # -> drivers/
CC="${CC:-gcc}"

echo "== 1. 语法/类型检查（-Wall -Wextra）"
for f in SdhciMmcDxe/*.c; do
  "$CC" -fsyntax-only -std=gnu99 -Wall -Wextra -Wno-unused-parameter \
        -I _syntaxcheck -I SdhciMmcDxe "$f"
  echo "   ok  $f"
done

echo "== 2. 编译硬件层回归"
"$CC" -std=gnu11 -Wall -Wextra -Wno-unused-parameter \
      -I _syntaxcheck -I SdhciMmcDxe -I tests/sim \
      tests/sim/main.c tests/sim/sim_env.c \
      SdhciMmcDxe/SdhciMmcHw.c SdhciMmcDxe/SdhciMmcProbe.c \
      -o tests/sim/sim

echo "== 3. 编译协议适配层测试"
"$CC" -std=gnu11 -Wall -Wextra -Wno-unused-parameter \
      -I _syntaxcheck -I SdhciMmcDxe -I tests/sim \
      tests/sim/api.c tests/sim/sim_env.c \
      SdhciMmcDxe/SdhciMmcHw.c SdhciMmcDxe/SdhciMmcProbe.c \
      -o tests/sim/apisim

echo "== 4. 硬件层回归"
./tests/sim/sim

echo "== 5. 协议适配层测试"
./tests/sim/apisim
