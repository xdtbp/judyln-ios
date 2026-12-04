# LG G7 (judyln) iOS 移植 —— 移植状态记录

> 仿 UniXNU `porting.toml` 的意图：每个子系统记录「芯片型号 → 现状 → 源码/固件 → 最后成功阶段 → 缺口 → 参考设备」。
> 这是活文档，每完成一步就更新，防止再次陷入「散落补丁、反复猜」的混乱。
> 更新日期：2026-11-04

---

## 0. 总体状态（一屏概览）

| 子系统 | 芯片 | 状态 | 备注 |
|---|---|---|---|
| SoC/CPU | SDM845 | ✅ 6/8 核 SMP | 6 核可用，cpufreq 有但未显式开 |
| 内存/DMA | LPDDR4X | ✅ | — |
| UFS/根卷 | UFS 2.1 | ✅ 可挂载 | Data 持久化未做 |
| 显示 | RGBW LCD (视频模式) | ✅ 显示，慢 | fb_flip=1 未测（砍 82ms） |
| 亮度 | PMI8998 WLED | ❌ | 未做 |
| 触摸 | Synaptics (SW49410?) | ✅ 基本可用 | 多指精度待验 |
| 按键 | 电源/音量 | ✅ | — |
| 振动 | 偏心电机 | ✅ | — |
| 手电筒 | PMI8998 三通道 | ✅ | — |
| GPU | Adreno 630 | ✅ GLES 渲染 | sysmem 修好正确性，GMEM 字节序待修 |
| WiFi | WCN3990 | ⚠️ SMEM 探测通 | 完整驱动未做 |
| 蓝牙 | WCN3990 | ❌ | UART+5 路电源未做 |
| 基带 | SDR845 (X20) | ❌ | 未做 |
| 音频 | WCD9341 + ES9218 | ❌ | 未做 |
| 电池 | PMI8998 | ⚠️ 读取 OK | — |
| 充电 | PMI8998 SMB2 | ⚠️ 慢充 | SPMI 写通路无效 |
| USB | Type-C 3.1 | ⚠️ 基本 | PD 握手未做 |
| 相机 | IMX351 ×2 | ❌ | 未做 |
| 传感器 | IMU/罗盘/气压 | ❌ | 未做 |
| NFC | NXP | ❌ | 未做 |
| GPS | SLPI | ❌ | 未做 |

---

## 1. 当前关键 boot-args（2026-11-04 最新）

```
debug=0x8 rd=md0 ... metal_profile=1 debug=0x14e ufs=2 root_apfs=ufs_system_a
small_cores_after=0 bootcpu=4 sw49410=1 gpu=1 mi8gpu_gmuclk=1 mi8gpu_zap_keep=1
buttons=1 battery=1 mi8rp_step=1 haptic=1 torch=3 switcher_wallpaper=1 gl=1 cpus=6
glblit=1 gpu_push_ms=250 glcensus=1 glenv=FD_MESA_DEBUG=sysmem
```

（`-v` 已移除；`glenv=FD_MESA_DEBUG=sysmem` 是关键——修好了渲染正确性）

---

## 2. 各子系统详情

### 2.1 GPU / 渲染（最近刚有突破）
- **芯片**：Adreno 630，跑在 710MHz（index 7 满频）
- **驱动**：freedreno (Mesa 25.0.7) 的 GLES 路径，经 OSMesa + EGL image 导入 IOSurface
- **正确性根因（已定位+临时修）**：BGRA 帧缓冲 + GMEM(tiled) 渲染 → 颜色字节序错乱 → 花屏/半透明变黑/元素缺失。**临时方案** `FD_MESA_DEBUG=sysmem`（关 GMEM）已修好
- **性能账**：帧间隔 ~100ms；GL 内 ~17ms（glFlush 5.7ms = 664us ring + 4458us 刷 11MB cache）；**GL 外 ~82ms = 内核 CPU 缩放拷屏**
- **待做**：
  1. fb_flip=1（DPU 三缓冲直扫，砍 82ms）
  2. freedreno GMEM BGRA 字节序真修复（对应文档 turnip-gmem-mutable-swap.patch）
  3. 4.4ms cache flush 优化（GPU 侧 flush 替代 CPU dc civac）

### 2.2 CPU / 调频
- 6 核 SMP 正常（4×A75 + 2×A55），内核跑 0x400
- `mi8_cpufreq=N` / `mi8_cpufreq_big=N` 存在但未显式设置
- 固件默认大核 row22=2649MHz + mi8_ddr 22GB/s（已满频，非瓶颈）

### 2.3 显示
- 视频模式 LCD（无 AMOLED TE），DPU 4.0
- 当前走 CPU 缩放（drawLayer/drawRows memcpy），这是帧率瓶颈
- `fb_flip=1` 存在但默认 0、从未验证

### 2.4 充电（SPMI 写通路问题）
- PMI8998 SMB2 寄存器：ICL 0x1370、APSD 0x1307/1308、TYPEC 0x1368、ICL_OVERRIDE 0x1365 bit4、USB51_MODE 0x1366 bit0
- **读走 observer 0x0e600000，写走 chnls 0x0c600000（未验证）**
- 问题：写通路整体无效，ICL 一直 500mA，100W 头只能 5W
- 待做：验证 SPMI 写地址、修复写通路、PD 握手

### 2.5 其他硬件（未做）
- WiFi WCN3990：SMEM 探测五项全通（SOC 4%→93%），但缺电源/SNOC/固件加载
- 蓝牙：WCN3990 UART + 5 路电源未做
- 音频 WCD9341、相机 IMX351、基带 SDR845、传感器、NFC、GPS 均未做

---

## 3. 参考设备（同代 SDM845）

| 设备 | 代号 | 与我们共用的芯片 |
|---|---|---|
| 小米 8 | dipper | SoC/GPU/WCN3990/SDR845/WCD9341/PMIC |
| 小米 MIX2S | polaris | SoC/GPU/WCN3990 |
| 一加 6/6T | enchilada/fajita | SoC/GPU/WCN3990 |
| Pixel 3 | blueline | SoC/GPU/WCN3990 |

相机 IMX351 无同代 hackios 参考（dipper 用 IMX363），需从 LG 官方内核源码提取。

---

## 4. 关键教训（写给自己）

1. 每个硬件先确认芯片型号，再去同代设备找参考，不凭空写寄存器。
2. 改动前先查 UniXNU 文档对应章节的方法论。
3. 渲染正确性 > 性能；性能优化先测后改。
4. 内核日志环跨启动残留会误导分析，用 census 累计值判别启动身份。
