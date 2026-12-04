# 目录结构、代码风格与配置约定

## 一、结构

```
rexun/
├── v1.0/                 初始版本完整快照（改名前、重构前）
│   ├── source/           WSL 源码树全量
│   ├── host/             H:\xxnnuu 全量（含历史 payload / 日志 / 归档）
│   └── firmware/         U 盘 8 文件初始状态
├── docs/                 统一文档（编号 00–07 + gpu-fix-plan.md + site/）
├── tools/                当前在用的 Windows 侧 Python 工具
│   └── archive/          历史一次性脚本（patch_*、旧 pack_*、cmp_*、switch_*）
├── scripts/              build.sh / verify.sh
├── config/               .editorconfig
├── firmware/             当前可启动固件（与 U 盘一致）
├── out/                  关键产物与验证报告
├── README.md / CHANGELOG.md / BUILD.md / VERSION
```

### 为什么把历史产物留在 v1.0

`H:\xxnnuu\out` 有 2.5 GB 历史 payload、`logs/` 有几十份归档。
它们是**实验证据**而非项目组成；留在 `v1.0/host/` 可追溯，
主目录只保留当前可启动固件与关键备份，避免「几十个 payload 分不清该用哪个」。

## 二、工具归类

| 类 | 位置 | 规则 |
|---|---|---|
| 在用 | `tools/*.py` | 有 `--help` / 默认预演 / 写后复验；见 `tools/README.md` |
| 归档 | `tools/archive/` | 一次性补丁与旧工具，**重新应用前必须逐行读** |
| 上游原文 | `docs/site/official_*` | 禁止重命名/改写/删除 |

唯一实现原则：**payload 打包只有 `pack_payload.py`，ramdisk 重建只有
`rebuild_ramdisk.py`**，不允许再新建单用途变体。

## 三、代码风格

`config/.editorconfig` 为约定来源：

- 内核 C / Objective-C：沿用 XNU 风格（tab 缩进、K&R），**不做整树重排**。
- Python / Shell：4 空格、UTF-8、LF、文件末尾换行。
- Markdown：不裁行尾空格（表格需要），2 空格缩进。
- 代码里的字符串与路径一律 ASCII 直引号；中文只出现在注释与文档。
- 新增驱动：`ml_io_map` 结果在首次使用前**必须判 0**（历史上导致过内核 fault）。
- 心跳日志：按住触摸时 500 Hz，禁止「每 N 次打一行」的短间隔心跳。

## 四、配置

| 配置 | 位置 | 说明 |
|---|---|---|
| cmdline | `payload.bin` 的 `cmdline` 条目 | 上限 608 B，工具留 600；用 `pack_payload.py --append/--remove` 改 |
| 设备树 | `v1.0/source/` 内 / `H:/Hackios/device/judyln.dtb` | 27139 行 DTS |
| 构建 | `scripts/build.sh` 的 `SRC` | 默认 `/root/dipper-xnu/work/hackios` |
| SDK | `/root/dipper-xnu/local/theos/sdks/iPhoneOS16.5.sdk` | `xnu-env.sh` 里 |
| 清理保留清单 | `tools/clean_usb.py` 的 `KEEP` / `BOOT_LOGS` | 8 个保留文件；新增日志文件要同步登记 |
| 日志前缀 | `tools/gpu_log.py` 的 `PREFIXES` | 改筛选条件重跑即可，无需上机 |

## 五、命名

`dipper` / `redwood` → `judyln` 分 4 阶段，见 `05-naming-judyln.md`。
当前仅完成阶段 0/1（评估、映射表、dry-run 工具、描述性文字）。
阶段 2–4 涉及 ABI 与跨进程契约，必须在独立副本里做完整构建 + 上机验证。

## 六、维护规则

1. 每次内核 / payload / 用户态改动，在 `docs/gpu-fix-plan.md` 追加一章。
2. 每个新 payload 在 `out/` 有同 sha 备份；写 U 盘后必跑清理。
3. 性能数字必须注明来源日志与口径；静止期帧率不可当流畅度指标。
4. 「已实现」与「已上机验证」分开写。
5. 上游原文与历史证据不许静默改写；修正用追加章节。
