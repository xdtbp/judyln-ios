# LG G7 (judyln) iOS 移植 —— 基于 UniXNU 方法论的全面重构计划

> 生成时间：2026-11-04
> 结论：UniXNU 文档是「方法论」，不是「可移植代码」。用它重构我们的工程结构；硬件代码去同代 SDM845 设备（dipper/polaris/一加6/Pixel3）找参考。

---

## 一、战略判断（先对齐，避免再走弯路）

### UniXNU 是什么，能给我们什么

| 维度 | UniXNU 参考实现 | 我们的项目（hackios） | 结论 |
|---|---|---|---|
| SoC | SM8550 (Cortex-X3/A715/A710/A510) | SDM845 (Kryo 385) | **不同代，寄存器不通用** |
| GPU | Adreno 740 | Adreno 630 | **不同，驱动不能搬** |
| GPU 前端 | Turnip(Vulkan) + metal2vulkan + Metal | freedreno + GLES | 架构不同 |
| WiFi | WCN7850 (WiFi7, PCIe) | WCN3990 (WiFi5, SNOC) | 不同 |
| 音频 | WCD938x (SoundWire) | WCD9341 | 不同 |
| 基带 | SC7180 (IPA v4.2) | SDM845 X20 (IPA v3) | 不同 |

**能搬的东西**：
- 组件化工程结构（components.toml、board.toml、build recipe）
- bring-up 依赖顺序（CPU→内存→显示→输入→GPU→WiFi→基带→DSP/音频/电源→OS）
- 每步记录 porting.toml（源码版本/固件/参数/结果）
- E/P 簇调度（UI 线程留在 P 簇）
- 触摸/帧驱动的 GPU/CPU 频率提升策略
- 电源管理、fence 等待睡眠而非轮询

### 参考设备（同代 SDM845，能搬代码）

| 设备 | 代号 | SoC | 我们已有 |
|---|---|---|---|
| 小米 8 | dipper | SDM845 | ✅ 有完整 GPU/显示补丁 |
| 小米 MIX2S | polaris | SDM845 | ✅ 有研究文档（无 GPU） |
| 一加 6/6T | enchilada/fajita | SDM845 | ❌ 未拉取 |
| Google Pixel 3 | blueline | SDM845 | ❌ 未拉取 |

---

## 二、LG G7 硬件清单（已核实）

| 子系统 | 芯片型号 | 说明 |
|---|---|---|
| SoC | SDM845 | 4×2.8G Kryo 385 Gold + 4×1.7G Silver |
| GPU | Adreno 630 | 710MHz 最高档 |
| RAM | 4/6GB LPDDR4X 1866MHz | |
| 存储 | UFS 2.1 | 64/128GB |
| 显示 | 6.1" 3120×1440 RGBW IPS LCD | **视频模式**（非 AMOLED） |
| 触摸 | Synaptics S3320（待最终确认） | 已基本可用 |
| WiFi | **WCN3990**（802.11ac + BT5.0） | SNOC 接口，SMEM 探测已通 |
| 基带 | **X20 (SDR845)** | LTE Cat18 |
| 主相机 | **Sony IMX351** ×2（16MP） | 主 f/1.6 OIS + 广角 f/1.9 |
| 前摄 | 8MP | |
| 音频 | **WCD9341** + ESS ES9218(Quad DAC) | 3.5mm 32bit |
| PMIC | PM8998 + PMI8998 | |
| 充电 | PMI8998 SMB2（QC3.0 18W）+ WPC/PMA 无线 | SPMI 写通路有问题 |
| USB | Type-C 3.1 + OTG | |
| NFC | NXP（NQxxx） | |
| 传感器 | 加速度/陀螺/近距/罗盘/气压 | 具体型号待查 |
| 振动 | 偏心电机 | 已可用 |

---

## 三、设备匹配（每个芯片 → 可参考设备）

| 芯片 | 同芯片设备 | 参考价值 |
|---|---|---|
| SDM845（SoC/CPU） | dipper、polaris、一加6、Pixel3 | ✅ dipper 已有 |
| Adreno 630（GPU） | 同上 | ✅ 已用 dipper |
| WCN3990（WiFi/BT） | dipper、polaris、一加6、Pixel3 | ⭐ dipper/polaris 有 WCN3990 |
| SDR845/X20（基带） | dipper、polaris、一加6、Pixel3 | ⭐ 同上 |
| WCD9341（音频） | dipper（Mi8 用 WCD9341） | ⭐ dipper |
| IMX351（相机） | LG G7/V30/V40、部分 Sony | ⚠️ dipper 用 IMX363，需 IMX351 驱动 |
| PM8998+PMI8998 | 所有 SDM845 机型 | ✅ 已有 |
| SMB2 充电 | 所有 SDM845 机型 | ✅ 已有 |

---

## 四、现状 vs 目标（按 UniXNU bring-up 顺序）

| # | 子系统 | 现状 | 缺口 | 参考 |
|---|---|---|---|---|
| 1 | CPU/中断/定时器/RAM | ✅ 6 核 SMP、定时器 | 8 核？cpufreq | dipper |
| 2 | UFS/根卷 | ✅ 可挂载 | Data 持久化 | — |
| 3 | 显示/亮度 | ✅ 显示，慢（fb_flip 未测） | fb_flip、亮度(WLED) | dipper |
| 4 | 触摸/按键 | ✅ 基本可用 | 多指精度 | — |
| 5 | GPU | ✅ freedreno A630 + GLES | sysmem 慢，GMEM 字节序修复 | dipper |
| 6 | WiFi | ⚠️ SMEM 探测通 | 完整驱动（WCN3990） | dipper/polaris |
| 7 | 基带 | ❌ 未做 | SDR845 X20 + IPA | dipper |
| 8 | DSP/音频 | ❌ 未做 | WCD9341 | dipper |
| 9 | 电池/充电 | ⚠️ 部分（SPMI 写坏） | SMB2 写通路 | dipper |
| 10 | 相机 | ❌ 未做 | IMX351 | 无直接参考 |
| 11 | 传感器 | ❌ 未做 | IMU 等 | — |
| 12 | USB | ⚠️ 基本 | PD 握手 | dipper |

---

## 五、重构计划（优先级排序）

### P0：结构重构（先做，收益最大，风险低）
1. 建立 `docs/hardware-inventory.md`（本清单的落地版，每个芯片+寄存器来源+版本）
2. 建立 `docs/porting-status.toml`（仿 UniXNU 的 porting.toml，记录每个子系统的源码版本/固件/参数/最后成功阶段）
3. 把散落的补丁脚本收进 `patches/` 目录，统一命名，配 README

### P1：收尾渲染（用户最痛的点，刚修好正确性）
- fb_flip=1（砍 82ms CPU 缩放，唯一没测的大杠杆）
- GMEM BGRA 字节序真修复（拿回 sysmem 牺牲的速度）

### P2：逐项补硬件（按 bring-up 顺序，每项用 dipper/polaris 参考）
- WiFi (WCN3990)：dipper/polaris 有完整 SMEM/SNOC/固件流程
- 音频 (WCD9341)：dipper
- 充电 (SMB2)：修 SPMI 写通路
- 基带 (SDR845)：dipper
- 相机 (IMX351)：无直接参考，需从 LG 内核源码提取

---

## 六、下一步具体行动

1. ✅ 已核实硬件清单、已匹配参考设备
2. ⏳ 建立 porting-status.toml（把当前散落的记忆沉淀成结构化记录）
3. ⏳ 逐项执行 P1/P2

---

> 关键教训（写给自己）：以后每个改动前先查 UniXNU 文档对应章节的方法论，再动手；每个硬件都先确认芯片型号，再去同代设备找参考，不凭空写寄存器。
