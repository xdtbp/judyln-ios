# 历史文献 · 原始记录（**未改动**）

> 这里的东西是**证据**，不是整理稿。
> 一个字都没改 —— 包括错别字、被推翻的结论、后来被更正的判断。
> **当主线文档和这里冲突时，以这里为准**，并请提 issue 指出整理稿错在哪。

---

## 为什么要保留未改动的原文

因为**「当时的判断」本身是信息**。

举例：`gpu-fix-plan.md` 第三十三章 §33.5 写「每帧 286 MB 回读 = 56 ms/帧」，后来的实测（第三十四、三十六章）推翻了它 —— 真正的成本是「每张图各一次 `glFlush()`」，CPU 拷贝只有 11 µs 量级。

如果把原文改掉，后来者就学不到「**把 flush 次数当数据量算会得出完全错误的结论**」这一课。所以整理稿只在旁边加更正框，不动原文。

---

## 一、主记录

| 文件 | 大小 | 是什么 |
|---|---|---|
| [`gpu-fix-plan.md`](gpu-fix-plan.md) | 787,798 B / **140 章** | **本项目最重要的单一文档。** 从 2026-11-04 的 fb_split 左右错位，一路记到 11-13 的性能总攻。每章 = 一次上机 + 判读 + 结论。显示链路、GPU 三条路线、启动失败、外围设备全在里面 |
| [`m2v-turnip-plan.md`](m2v-turnip-plan.md) | 16,034 B | metal2vulkan + Turnip 的架构评估（11-12）：现状、目标链路、逐层对照、五个硬缺口、体积预算、分阶段落地 |
| [`metal-migration-plan.md`](metal-migration-plan.md) | 40,131 B | 当初决定「放弃 GLES 全面转 Metal」的迁移决策与缺口清单（11-05） |

## 二、Metal 路线归档（`metal-api-archive/`）

路线 A（Mesa 原生 AIR→Metal 后端）在 2026-11-06 12:28 被归档时的全套文档：

| 文件 | 是什么 |
|---|---|
| [`metal-api-archive/README.md`](metal-api-archive/README.md) | **归档说明**：一句话总结、时间线与每版实测、已解决/未解决、目录说明、如何恢复 GLES、如何捡回 Metal、踩过的坑 |
| [`metal-api-archive/gpu-fix-plan-metal-era.md`](metal-api-archive/gpu-fix-plan-metal-era.md) | 那一版的 `gpu-fix-plan.md`（187,668 B / 33 章），即归档时的时间切片 |
| [`metal-api-archive/metal-migration-plan.md`](metal-api-archive/metal-migration-plan.md) | 归档时的迁移计划副本 |

> 归档目录原位置是 `H:\xxnnuu\归档_metalapi\`（约 190 MB，含 5 个 payload、3 个 dylib、Apple 着色器产物、4.7 MB klog）。**二进制部分不在本仓库**，见 [`NOTICE.md`](../../NOTICE.md)。文档部分在这里。

## 三、GLES 基线（`gles-baseline/`）

2026-11-04 的单提交快照（来源 `D:\zh\xun`，即用户说的「之前 GLES 的版本」）里的 7 份文档：

| 文件 | 是什么 |
|---|---|
| [`gles-baseline/GPU渲染-诊断结论.md`](gles-baseline/GPU渲染-诊断结论.md) | GLES 时代的性能根因诊断（GPU 健康、卡在表面导入） |
| [`gles-baseline/Metal-对照文档-缺口清单.md`](gles-baseline/Metal-对照文档-缺口清单.md) | 两份官方参考文档 × 我们的实现：A/B/C 三块状态 + P0/P1/P2 缺口 |
| [`gles-baseline/项目交接摘要.md`](gles-baseline/项目交接摘要.md) | 全景：目标、模块、关键文件、待办 |
| [`gles-baseline/UniXNU-judyln_vs_dipper-xnu_对比与G7适配方案.md`](gles-baseline/UniXNU-judyln_vs_dipper-xnu_对比与G7适配方案.md) | 与上一站 `dipper-xnu` 的逐项对比与适配方案 |
| [`gles-baseline/LG-G7重构计划.md`](gles-baseline/LG-G7重构计划.md) | 重构计划 |
| [`gles-baseline/porting-status.md`](gles-baseline/porting-status.md) | 移植进度 |
| [`gles-baseline/代码审查报告.md`](gles-baseline/代码审查报告.md) | 代码审查结论 |

## 四、工程文档（`docs-2026-11/`）

来源 `D:\zh\rexun\docs\`，是工作版本统一目录之后的那一批：

| 文件 | 是什么 |
|---|---|
| `00-overview.md` | 全景 |
| `01-build-and-boot.md` | 构建与启动 |
| `02-component-audit.md` | **组件可用性全面排查**（按日志证据清点，不把「没报错」当「能用」） |
| `03-performance.md` | 性能报告 |
| `04-upstream-conformance.md` | 与上游的一致性对照 |
| `05-naming-judyln.md` | 命名规范化（`redwood/mi8/dipper → judyln`）四阶段方案 |
| `06-debug-guide.md` | 调试指南 |
| `07-directory-layout.md` | 目录结构、代码风格、配置约定、维护规则 |
| `08-audio-route.md` | 音频路线（含「原生 daemon 不存在」的判定与重定方向） |
| `README.md` | 原文的文档索引 |

---

## 怎么用

| 你想 | 怎么做 |
|---|---|
| 引用某个结论 | 先看整理稿（`docs/` 与 `docs/踩坑记录/`），它给了章节号；需要原文上下文时再进这里 |
| 验证整理稿有没有曲解原文 | 按整理稿里的「第 N 章」直接定位 |
| 学排查思路 | 读 `gpu-fix-plan.md` 的**章首几段**（每章都是「假设 → 实验 → 判读 → 结论」） |
| 想知道某一版固件是什么状态 | 按 sha 搜 `gpu-fix-plan.md` |

## 约定

- **这几个文件不允许改写。** 要更正就在整理稿里追加，并注明「原记录在 N 章，这里是更正」。
- 原文里的 `D:/` `H:/` `G:/` 是作者本机的盘符，本仓库对应位置见 [`MAPPING.md`](../../MAPPING.md)。
- 原文里引用的 payload sha、二进制文件、日志**都不在本仓库**（见 `NOTICE.md`），但它们的大小与 sha 前缀可以作为校验依据。
