# 与上游 HakiOS / 官方文档的差异清单

参照物（均已存档，不依赖网络）：
`docs/site/official_air.md`（air.md 全文 1589 行）、`docs/site/official_*`（index.md、
metal-plan.md、reference/metal-measurements.md 等）、`docs/metal-migration-plan.md`。

## 一、架构层：我们与上游不是同一条路径

| 项 | 上游 HakiOS（redwood / POCO X5 Pro, SM7325） | 本项目（judyln / LG G7, SDM845） |
|---|---|---|
| 窗口服务器渲染 | Metal（hakios-metal 直接 PM4 / metal2vulkan），默认关闭时用 GLES | **GLES + Mesa freedreno**（`gl=1`），cmdline 固定 `glenv=FD_MESA_DEBUG=sysmem` |
| GPU | Adreno 642L / 7c+ Gen 3 | Adreno 630（FD630） |
| 面板 | 120 Hz | 1440×3120 DSC cmd-mode LCD |
| 内核 | 上游 XNU port + 设备仓库分层 | 单树 `xnu-8796.121.2` + `bsd/dev/*` 自写驱动 |
| 启动 | `fastboot boot` 进 RAM | UEFI loader + U 盘 payload |

**结论**：上游的 Metal 性能数据（100–104 fps）不能直接套用；我们把
`metal-measurements.md` 当作「哪些杠杆有效」的参考，而不是帧率目标。

## 二、已在本次修正的不规范实现

1. `userland/src/init.c` `synthetic_dir()`：`kern.apfs_synthetic` 返回 `EEXIST`
   被当成失败，导致每次启动打印假 `[FAIL]`。已改为视为成功。
2. `xnu/files/bsd/dev/redwood_adreno.c` `start_by_itself()`：日志在硬件 GPU
   正常工作时断言「软件渲染」，与实际 `GL_RENDERER = FD630` 矛盾，
   曾把排查带偏三次。已改为中性措辞并提示核对渲染器字符串。
3. `tools/pack_payload.py` 之前的三个单用途打包器各自实现了 XNUP 解析、
   滚动 previous、fsync 回读，行为不一致（有的无预演）。已合并为唯一实现，
   统一「默认预演 / 写后复验 / 永久备份」。
4. `docs/gpu-fix-plan.md` 第七十章把 437 ms 卡顿归因于 ALS，已被第七十五章
   实测证伪并在文档中显式更正（保留原文以便追溯，不做静默改写）。

## 三、仍存在的偏离（按风险排序）

| 偏离 | 上游做法 | 我们 | 处理建议 |
|---|---|---|---|
| 设备命名空间 | `redwood`（POCO） | 沿用 `redwood` + `dipper`（Mi 8） | 见 `naming-judyln.md`，分 4 阶段规范化 |
| 驱动命名 | 每设备一个仓库 + `CONFIG_HAKIOS_*` 选项 | 单树 `bsd/dev/*.c`（`mi8_*` / `redwood_*` 混用） | 随命名重构统一；先补 `conf/files` 门控 |
| 日志 | loader 保头 256 KB + 环 1 MB，丢弃中间 | 同结构，但**新增 `klog-full.txt` 增量追加不截断** | 优于上游，保留 |
| 构建 | `make` / meson / `tools/mk-mesa.sh` | WSL 里 `./xnu-build.sh`、`build_user.sh`、`mk_rd.sh` 三套脚本 | 统一到一个 `build.sh` 入口（第 8 项） |
| 官方四杠杆 | `fb_threads=6` / `ui_lite=1` / `wallpaper_freeze=1` / `fbscale=2` | 只做了 `fbscale=2`；`fb_threads` 实际没在 cmdline；另两个用户态注入未实现 | 见 `performance-report.md` 第七节 |
| shader 前端 | `src/compiler/air`（AIR→NIR） | 树里有源码与补丁，但 GLES 路径不调用 `air_to_nir()` | 不启用（对帧率无用，见 air.md 定位） |
| `ir3-round-default.patch` | 官方一行修复 a6xx `u2f` 舍入 | **我们树里已有**（`tools/mesa/ir3-round-default.patch`） | 保持，属正确性修复 |
| 固件 | `fw-gpu/` 需用户自备，不入库 | 同 | 保持合规 |
| Apple 内容 | 绝不入库、不绕过激活 | 同 | 保持 |

## 四、方法论层面的规范（从上游文档提炼，已纳入约定）

- 每个测量要写清**分母与口径**（air.md 花了整节纠正「456 不是设备 shader 总数」）。
- 「跳过一个 case 却没计数」会把「没检查」报成「检查通过」（air.md 第 4 章）。
- 绿色必须表示「看过且一致」，不能表示「没看」。
- 改了什么导致失败，要**同时看 loader 和内核**，不能只盯驱动。
- 观测代码本身可能是破坏者（loader「到达即落盘」曾读未初始化的 `.bss`）。

## 五、不要做的事

- 不要把 Metal 路线从归档里翻出来重复投入：官方 runtime 与 kernel ABI
  「not here and are not started」，air.md 只是编译器三分之一；
  我们 2026-11-06 12:30 已归档（`归档_metalapi/`），未解的「半个三角形」仍在。
- 不要为对齐上游而改 `GL_RENDERER` / sysmem 路径：本机已验证 GMEM 强切失败。
- 不要改动 `docs/site/official_*`：那是上游原文存档，重命名与规范化必须排除。
