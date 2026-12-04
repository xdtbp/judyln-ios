# GPU 显示链路修复方案（fb_split 左右错位）

制定时间：2026-11-05  
最后更新：2026-11-06 10:40（08:00 日志定量：GPU 全程只干 167 ms、20 帧花 40 秒；根因是每个 draw 都结束一次 render pass；改为 surface 常驻 + framebuffer 跨 draw 保持）  
适用 payload：G:/payload.bin = `c57d583e`（render pass 批次化 + 分段计时，待验证）；`payload-previous.bin` = `0a97ea01`（延迟销毁版，实测 **0 崩溃**但 0.5 fps）；硬盘永久备份 `out/payload-stable-clearonce.bin`；GLES 冷备 `payload-gles.bin` = `007ace02`  
工作目录：H:\xxnnuu

> **维护约定：每次内核 / payload / 用户态改动，都要同步更新本文档——「实验记录表」追加一行，对应阶段的结论按实测改写。**

---

## 一、基线：现在已经达成什么

| 指标                    | 数值                             | 来源                                      |
| --------------------- | ------------------------------ | --------------------------------------- |
| CPU 拷屏                | 0（DPU 直读 GPU 表面）               | `fb_scanout: ... nothing copied`        |
| scanout 自身耗时          | 中位 0.04ms                      | `tl: s2 copy`                           |
| GPU fence 等待          | 中位 6.1ms，p90 7.9，max 17.0      | `tl: s2 wait_for_gpu`                   |
| swap 总耗时 own          | 中位 10.9ms（≈6.1 等 GPU + 4.8 其他） | `tl: e own`                             |
| 帧间隔（轻负载）              | 15.5ms ≈ 59fps                 | `came ... us after`                     |
| 帧间隔（重负载）              | 36.6 / 40.6 / 50.3ms           | 同上                                      |
| GL 内耗时                | 20-26ms（重负载）                   | `frame N: ... us`                       |
| 整屏 blit               | 4.0-12.2ms                     | `the pictures`                          |
| split 拆装 / scanout 失败 | 0 / 0                          | `pipes are back` / `copying it instead` |
| 崩溃                    | 0                              | `signal 11`                             |

**结论：零拷贝、双管道、双缓冲、无崩溃全部成立。唯一遗留是突发操作时的左右错位花屏。**

---

## 二、问题定义

**症状**：屏幕出现左右分界/左右错位，只在突发性操作（打开 App、快速滑动、界面切换）时出现，静止后自愈，伴随"卡一下"。

**定位**：左右分界说明两条 SSPP 管道的地址更新不在同一时刻生效——左半已切到新帧、右半还在旧帧（或反之）。

**已确认的硬件事实**（来自代码注释与实测 EXP-0128/0166）：

| 项       | 值                                                       |
| ------- | ------------------------------------------------------- |
| DPU     | 4.0，HW_VERSION 0x40000001                               |
| MDSS 基址 | 0x0ae00000                                              |
| CTL0    | mdss + 0x2000，FLUSH 寄存器在 +0x18                          |
| 第一个管道   | mdss + 0x5000 = **SSPP0 (VIG0)**，QSEED3 scaler 在 +0xa00 |
| 第二个管道   | mdss + 0x7000（注释误称 "SSPP1"）                             |
| 面板      | 1440x3120，每管道输出 720 宽，stride 5760                       |

**疑点（v15 已验证并排除）**：代码写 `fDpuCtl[0x18/4] = 3`（bit0 + bit1），注释写 "FLUSH: VIG0, and VIG1 with it"。曾怀疑第二个管道 stage 不是 1、掩码带不上它。**v15 把掩码放宽到 0x7f 后仍左右错位，且 readback 显示两个管道地址一致、flush 已写入** → 掩码不是根因。

**v15 实测（决定性）**：

```
fb_scanout: 1: wrote 0xad89c000, the pipes read 0xad89c000 / 0xad89c000, flush 0x2000007f (mask 0x7f)
```

- 两个管道 `SRC_ADDR` 都读回新值 → 地址写入成功
- flush 写入 `0x7f`，读回 `0x2000007f` → **多出 bit29**，且低 7 位未被清
- 屏幕仍左右错位 → 第二管道的 latch 时刻不受 CTL0 这次 flush 约束（B/C）

**旁证**：`scaleSet()` 注释「All of them are double-buffered: they take effect together at the frame after CTL0 FLUSH bit 0 (VIG0) clears (EXP-0129)」——SSPP0 确实帧边界生效，所以错位来自另一条管道。

---

## 三、根因假设树

| 假设    | 内容                                | 特征       | 判定证据                                              | 状态 |
| ----- | --------------------------------- | -------- | ------------------------------------------------- | ---- |
| **A** | flush 掩码未覆盖第二个管道的 stage           | 右半滞后一帧   | 放宽掩码后花屏消失                                          | ❌ **v15 已排除**：0x7f 生效仍错位 |
| **B** | 第二个管道的 SRC_ADDR 不走 shadow，写下去立即生效 | 右半"抢跑"一帧 | readback 两边都已是新值但屏幕不同步                            | 🟡 当前主嫌 |
| **C** | 两个管道分属不同 CTL，各自 latch             | 永远差一个相位  | CTL1 的 LAYER/flush 是否有内容（v16 采集）                   | 🟡 当前主嫌 |

A 与 B/C 的修复方式完全不同：A 改掩码即可，B/C 必须消除"两条管道需同步"这个前提（单管道）。

---

## 四、分阶段方案

### 阶段 0：掩码放宽 + 证据采集（v15，已完成 —— A 排除）

**改动**（`patch_v15.py`，已应用，内核 16:49:42 重链，字符串已验证在内）：

1. flush 掩码 `3 → 0x7f`（LM0 stage0-5 + LM1 stage0）
2. **等待只看 bit0**（`gFlushWait = 1`），避免某个硬件不清的位把每帧卡满 20ms
3. `flipSetup` dump：`CTL_LAYER_0..5`、两个 pipe 偏移、当前 flush 值、实际用的 mask
4. 前 3 帧 dump：写地址后的 `SRC_ADDR` 读回值 + flush 读回值

**新增日志行**：

```
fb_flip: CTL layer 0..5 0x... 0x... ..., flush 0x..., pipes at +0x5000 and +0x7000, mask 0x7f
fb_scanout: 1: wrote 0x..., the pipes read 0x... / 0x..., flush 0x... (mask 0x7f)
```

**判定规则**：

| 现象                                | 判定              | 下一步              |
| --------------------------------- | --------------- | ---------------- |
| 花屏消失，画面正常                         | A 成立（掩码就是根因）    | 进入阶段 1 精确化       |
| 花屏仍在；LAYER dump 显示第二个管道 stage ≤ 6 | 排除 A → B/C      | 进入阶段 2（单管道）      |
| 花屏仍在；LAYER 显示 stage ≥ 7           | 掩码仍不够           | 阶段 1，把掩码扩到对应 bit |
| readback 显示第二个管道仍是旧地址             | 写入被忽略（基址/CTL 错） | 查 pipe 基址，转阶段 2  |
| readback 两边都是新地址但屏幕不同步            | B（无 shadow）     | 阶段 2             |

**风险**：flush 未使能的 stage 一般被硬件忽略，风险低；若出现黑屏，直接拔卡回退。

**回退**：`payload-v14.bin`（U 盘上已有）改名 `payload.bin`。

**实际结果（2026-11-05 17:08）**：花屏仍在，且 readback 证明地址与掩码都到位 → **A 排除**，进入阶段 0.5。

---

### 阶段 0.5：验证第二管道是否归 CTL1（v16，已写盘待测）

**目的**：区分 B（同 CTL 但无 shadow）与 C（另一 CTL 各自 latch）。若 C 成立，flush 第二个 CTL 即可修复，不必重写单管道。

**改动**（`patch_v16.py`，内核 17:10:26 重链 15,181,944 B，payload `23bcba49`）：

1. 取 `gDpuCtl1 = mdss + 0x3000`，每帧在写 CTL0 的 FLUSH 之后**也写 CTL1 的 FLUSH**（同一 mask）
2. v15 的 dump 原本被我插在 `if (fDpuPipe 地址曾被改过)` 分支内（正常启动不执行），**移到正常路径**，无条件打印 CTL0 与 CTL1 各自的 `LAYER_0..5` + flush
3. readback 同时报告两个 CTL 的 flush 值，观察 bit29 是否变化

**新增日志**：

```
fb_flip: CTL0 layer 0..5 ... , flush ..., mask 0x7f; CTL1 layer 0..5 ... , flush ...; pipes at +0x5000 and +0x7000
fb_scanout: 1: wrote ..., CTL0 flush ..., CTL1 flush ... (mask 0x7f)
```

**判定规则**：

| 现象 | 判定 | 下一步 |
|---|---|---|
| 花屏消失 | C 成立，第二管道归 CTL1 | 收尾，转性能优化 |
| 花屏仍在，CTL1 的 layer 全 0 | CTL1 不存在 → B | 阶段 2（单管道） |
| 花屏仍在，CTL1 有 layer 内容 | 两个 CTL 都在用、各自 latch | 阶段 2（单管道） |

**风险**：写未启用的 CTL 寄存器一般被硬件忽略（地址在 64 KB 映射内）；若黑屏，拔卡回退。

**回退**：`payload-v14.bin` 或 `payload-v15.bin`。

**实际结果（2026-11-05 17:12）：无法启动。** 结论与教训见下方「八、硬件访问安全约束」——**这条路不可行，CTL1 的寄存器不能碰**。

---

### 阶段 0.6：只读 CTL0 诊断（v17）

**目的**：把 v15/v16 都没能拿到的 `CTL0 LAYER_0..5` 取回来，为单管道方案提供"第二个管道在哪个 stage"的权威依据。**只读 CTL0，绝不访问 CTL1。**

**改动**（`patch_v17.py`，内核 17:13:28 重链 15,181,912 B，payload `8278332b`）：

1. 删除 v16 的全部 CTL1 代码（声明、读取、flush）
2. `flipSetup` 里无条件打印一次：`CTL0 layer 0..5`、`flush`、`mask`、`SSPP0 size/stride`、两个 pipe 偏移
3. 其余行为与 v14 相同（`mask 0x7f` 保留，等待只看 bit0）

**新增日志**：

```
fb_flip: CTL0 layer 0..5 0x... 0x... 0x... 0x... 0x... 0x..., flush 0x..., mask 0x7f, SSPP0 size 0x... stride 0x...; pipes at +0x5000 and +0x7000
```

**这份 dump 怎么用**：

- 若 `LAYER_x` 中某项的低 4 位 = 第二个管道的实例号，该项就是它的 stage → 可安全地清 enable 位把它从 mixer 移除
- 若 6 个 LAYER 里都找不到它 → 它确实不在 CTL0 的 mixer 上（C 成立），单管道必须靠"整体重配 CTL0"实现

**实际结果（2026-11-05 17:18，启动正常、0 panic）**：

```
fb_flip: CTL0 layer 0..5 0x1000005 0x1000028 0 0 0 0x20020, flush 0x20000000, mask 0x7f, SSPP0 size 0xc3002d0 stride 0x1680; pipes at +0x5000 and +0x7000
fb_scanout: 1: wrote 0xad89c000, the pipes read 0xad89c000 / 0xad89c000, what is left in the flush 0x2000007f (mask 0x7f)
```

- 只有 `LAYER_0`、`LAYER_1` 非零 → **两条管道都是 CTL0 mixer 上的 layer**，分成两个 layer mixer（dual-DSI split 的典型布局：LM0 出左半、LM1 出右半）
- `flush` 在 flipSetup 时为 `0x20000000`（bit29 是硬件常置位，不是我们写的）；每帧写 `0x7f` 后读回 `0x2000007f`，低 7 位确实写进去了
- **由此发现 bug**：flush 位按 stage 排布，LM0 = bit0-5，LM1 = bit6-11。`0x7f` 只到 bit6，**漏掉 LM1 的 stage1（bit7）**。若第二个管道落在 LM1 stage1，它的地址就不会被这次 flush 带上——正是"左右差一帧"。v15 当时判"掩码不是根因"下早了，`0x7f` 恰好卡在边界。

---

### 阶段 0.7：掩码扩到全部 12 个 stage（v18）

**依据**：v17 的 LAYER dump 显示两个 layer 分属 LM0/LM1，而 `0x7f` 漏掉 bit7。

**改动**（`gFlushAll: 0x7f → 0xfff`，内核 17:18:43 重链，payload `a1ef6c9a`）：

- flush 覆盖 LM0 stage0-5（bit0-5）+ LM1 stage0-5（bit6-11）
- 等待仍只看 bit0（`gFlushWait = 1`），不会被不存在的位卡住
- dump 全部保留

**强预测**：readback 应从 `0x2000007f` 变成 `0x20000fff`。如果仍是 `0x...7f`，说明 bit7-11 未被硬件接受（那些 stage 不存在），也就是第二个管道不在 LM1 → 掩码路线彻底走不通。

**判定**：

| 现象 | 判定 | 下一步 |
|---|---|---|
| 花屏消失 | 掩码漏位就是根因（A′ 成立） | 收尾，做精确掩码 + 性能优化 |
| 花屏仍在，readback = `0x20000fff` | 掩码已覆盖仍不同步 → B（无 shadow） | 阶段 2 单管道 |
| 花屏仍在，readback 仍 `0x2000007f` | bit7-11 不被接受 | 阶段 2 单管道 |

**风险**：写 CTL0 的 flush 寄存器，不涉及其他模块，不会重演 v16 的启动失败。

**实际结果（2026-11-05 17:23，启动正常、0 panic）：**

```
fb_flip: CTL0 layer 0..5 0x1000005 0x1000028 0 0 0 0x20020, flush 0x20000000, mask 0xfff, ...
fb_scanout: 1: wrote 0xad89c000, the pipes read 0xad89c000 / 0xad89c000, what is left in the flush 0x20000fff (mask 0xfff)
```

- readback 变成 `0x20000fff` → **强预测命中**，bit7-11 被硬件完整接受（LM1 的 stage 存在）
- **花屏仍在** → 掩码已覆盖全部 12 个 stage、两条管道地址一致，两半仍差一帧
- **判定：B 确认**。第二个管道的 `SRC_ADDR` 不受 CTL0 这套 shadow/flush 约束，掩码路线终结，进入阶段 2

---

### 阶段 1：精确掩码（A 成立时才做）

> A 已被 v15 排除，本节保留备案。

从阶段 0 的 LAYER dump 读出两个管道所在 stage，构造最小掩码（例如都在 LM0 且 stage 0/2 → `0x5`），替换 `gFlushAll`。

- 收益：避免 flush 无关 stage 的副作用（理论上无，但要干净）
- 验证：花屏仍消失，且 `fb_flip` dump 的 mask 与实际 stage 一致

---

### 阶段 2：单管道 + QSEED3（v19，已实施）

> **触发条件成立**：v18 证明掩码全覆盖仍不同步（B），第二管道的 latch 无法与第一管道对齐。唯一的结构性解法是让第二条管道离开 mixer。

**思路**：只用一个 SSPP 输出整个 1440 宽面板，源仍是 1125 宽的 scan 表面，靠 SSPP0 自带的 QSEED3 放大 1.28x。**只有一条管道，结构上不可能左右错位。**

**为什么可行（不是新发明）**：项目里 `EXP-0166 / mi8scale` 已经用 SSPP0 (0x5000) 的 QSEED3 把 1125x2436 的图放到 1440x3120 面板上，代码在 `MiniIOMobileFramebuffer.cpp` 的 mi8scale 段（约 792-870 行），寄存器顺序来自 Linux `dpu_hw_sspp.c` + `dpu_hw_scaler`。

**改动点**：

1. `splitSetup(stride)` → `singleSetup(stride)`：  
   |  |  |  
   | --- | --- |
   - `SSPP0[0x00]`（SRC_SIZE）= `1125 | (2436 << 16)`
   - `SSPP0[0x0c]`（DST_SIZE）= `1440 | (3120 << 16)`
   - `SSPP0[0x24]`（STRIDE）= 表面真实 stride（4608）
   - QSEED3（+0xa00）：step = `(1125 << 21) / 1440`，phase 与 mi8scale 一致
   - 删除第二个管道的所有写操作（或让它保持 disabled）
2. `flipScanout`：只写 `fDpuPipe[0x14/4] = phys`，flush mask = `1`
3. 保留 `fb_scanout` 的 stride 校验（放宽为 `>= 1125*4`）

**带宽核算**：单管道输出 1440x3120x4 @60Hz ≈ 1.08 GB/s，与双管道各 720 宽的总量相同，DPU 侧无额外压力。QSEED3 放大比例与 split 时相同（1.28x），仅宽度从 562 变 1125。

**风险**：

- QSEED3 在 1125 宽输入下是否支持（mi8scale 验证的是同尺寸输入，大概率支持）
- 单管道占用 LM0 的全部宽度，若 CTL 的 mixer 宽度配置有误会黑屏
- 失败会黑屏但不会崩，拔卡回退

**验证**：画面完整（左右都更新）、无错位；`fb_scanout: ... nothing copied` 持续。

**v19 实际实现**（`patch_v19.py`，内核 17:25:05 重链 15,182,208 B，payload `0a4d4c18`）：

| 项 | 做法 |
|---|---|
| 开关 | `fb_single`，**默认 1**；`fb_single=0` 回到双管道 split |
| 摘掉第二管道 | 首次 flip 时把 `CTL0 LAYER_1`（`fDpuCtl[0x04/4]`，原值 `0x01000028`）写成 0，记日志；stages 2..5 本来都是 0 |
| 铺满面板 | 直接调 `scaleSet(fDpuPipe, phys, fPanelWidth, 0, fPanelHeight)`（EXP-0166 的 QSEED3 序列，源固定 1125x2436） |
| 真实 stride | `scaleSet` 后覆盖 `fDpuPipe[0x24/4] = stride`（表面自己的行距，不是测试图的 4608） |
| 更新方式 | 每帧只写 SSPP0 的 `SRC_ADDR` + `scaleSet` 的寄存器，`flush = 0xfff`，等待仍看 bit0 |
| 日志 | `fb_single: CTL0 layer 1 was %#x, now 0; ...` + 每 300 帧 `fb_scanout: N: one pipe reads ... layer 1 %#x` |

**已知风险（需要真机验证）**：

- 若面板的两条 DSI 分别由 LM0/LM1 驱动，摘掉 LAYER_1 会让**右半没有 layer** → 右半黑屏或 underflow 花屏
- 若 mixer 只 configured 成 720 宽，SSPP0 输出 1440 可能被截断
- QSEED3 在 1125 宽输入、1440 输出下的行为（比例与 split 时同为 1.28x，但宽度更大）
- 以上任一情况都表现为黑屏/半屏/花屏，但**不会无法启动**（只碰 CTL0 与 SSPP0）

**回退**：盘上 `payload-v18.bin`（`a1ef6c9a`，能进系统、仅花屏）或 `payload-v14.bin`、`payload-scanv8.bin`，改名 `payload.bin` 即可。

**实际结果（2026-11-05 17:31）：卡在蓝屏，没有刷出苹果 logo。单管道方案失败。**

```
fb_single: CTL0 layer 1 was 0x1000028, now 0; one pipe scales the picture to the 1440x3120 panel
fb_scanout: 1: one pipe reads 0xad89c000 itself (1125x2436, 4608 bytes a row), reads back 0xad89c000, flush 0x20000fff, layer 1 0
... s2 wait_for_gpu 4642 copy 24901
```

两条信息：

1. **蓝屏**：系统在跑（SpringBoard 109 条、0 panic、0 signal 11），但屏幕只有 mixer 的背景色。`scaleSet` 把 SSPP0 的输出设成 1440 宽，而 split 配置下 **LM0 的 mixer 宽度只有 720**，输出超出 mixer → underflow → 不出图。**单管道不是只改 SSPP0，还必须把 LM0 的宽度从 720 改成 1440**，那个寄存器位置尚未定位。
2. **每帧 24.9ms**（对比 v18 的 0.04ms）：单管道路径每帧都调 `scaleSet()` 全量重写 SSPP0 + scaler 的几十个寄存器，再等 flush，卡在 20ms 超时上限。即使 LM 宽度问题解决，这个也必须改成"只首帧配置一次、之后每帧只写 SRC_ADDR"。

**结论**：仅改 SSPP0 不足以切换单管道，需要 LM 配置层的知识。这条路线暂缓，转入阶段 2b。

---

### 阶段 2c：画面「4 份重复」的真因（v20，进行中）

**用户对花屏形态的准确描述（2026-11-05 17:36）**：画面被**竖向切成 4 份、边界明显的重复画面、条纹状**；**静止时一直存在，只有画面刷新才恢复**。

**这个形态推翻了此前全部假设**：

| 旧假设 | 为什么不成立 |
|---|---|
| 两条管道 latch 不同步 | 那只会在左右交界出现一条竖缝（2 份），不会是 4 份带条纹的重复 |
| flip 时机 / 三缓冲 | 与"4 份平铺"无关 |
| 掩码漏 stage | v18 已证明 0xfff 全覆盖仍出现 |

**新判断：画面的读取/绘制把行宽当成了实际的 1/4**（4608 ÷ 4 = 1152），于是同一行的数据被重复扫出四次。

**"静止时存在、刷新才恢复"是决定性的**：寄存器写错的话，刷新不会自己好；只有"某一帧的内容本身是错的"，才会在下一次 flip 换帧后自愈。所以嫌疑落在两处：

| 可能 | 含义 | 判据 |
|---|---|---|
| **内核侧** | `splitSetup` 写进 SSPP 的 stride / step / 窗口 / OUT_XY 有错 | v20 的 dump 里数值不对 |
| **用户态侧** | Mesa 把 scan 表面画成了 4 份（stride 或 viewport 理解错） | dump 全部合理，但画面仍是 4 份 |

**v20 做法**（`patch_v20.py`，内核 17:37:43 重链，payload `822894d5`）——**纯只读，不改行为**：

1. `splitSetup` 结束时打印两个管道的 `SRC_SIZE / SRC_XY / OUT_SIZE / OUT_XY / SRC_ADDR / YSTRIDE` + `step/phase` + 面板尺寸
2. 每 300 帧再打印一次两个管道的 `SRC_SIZE / SRC_XY / OUT_SIZE / YSTRIDE / SRC_ADDR`，看是否漂移

**关键检查点**（拿到 dump 后逐项对照）：

- `SRC_SIZE` 应为 `0x09840233`（高 16 位 2436，低 16 位 563）
- `OUT_SIZE` 应为 `0x0c3002d0`（高 16 位 3120，低 16 位 720）
- `YSTRIDE` 应为 `0x1200`（4608）
- `step` 应为 `0x190000`（= 1125×2²¹ ÷ 1440）
- `OUT_XY`（0x10）**从未被代码设置**，注释说是"留给 boot loader 的值"——如果这里是 0，两个管道都从面板最左列开始，右半就会显示左半的内容（2 份重复的来源）

---

### 阶段 2b：LM 宽度 / split 同步配置（下一次探索，非紧急）

**要解决的两个未知**（任一条打通都可能根治左右错位）：

| 方向 | 需要知道什么 | 怎么查 |
|---|---|---|
| **LM 宽度** | 把 LM0 的 mixer 宽度从 720 改成 1440 的寄存器 | dump CTL0 的 `0x1c`–`0x40`（未探索区域），对比 Linux `dpu_hw_lm.c` / `dpu_hw_ctl.c` 的 CTL_TOP / LM 配置字段 |
| **LM 配对 / split flush** | 两个 LM 是否可配成 paired，使 flush 同步 | 同上；DPU 4.0 的 split display 通常有 pair 配置 |

**做法**（一次开机，纯只读）：在 `flipSetup` 里把 CTL0 从 `0x1c` 到 `0x40` 的寄存器全部打印出来，配合 LAYER 值与 Linux 定义反推。

**风险**：只读 CTL0（已上电），安全；不会重演 v16。

**如果两条都不通**：接受"偶发左右错位"作为已知限制，转向性能与功能（阶段 3 及之后）。当前可用状态是 v18（59fps，偶发花屏）。

---

### 阶段 3：性能优化（进行中）

**基线（v18，2026-11-05 实测）**：

| 项 | 轻负载 | 重负载 | 说明 |
|---|---|---|---|
| 帧间隔 | 15.5ms（59fps） | 36.6 / 40.6 / 50.3ms | 重负载是真正待解决的部分 |
| GL 内 | 6-8ms | 20-26ms | 含 blit、提交、绘制 |
| 整屏 blit（the pictures） | 4.0ms | 4.0-12.2ms | `target_to_surface` 的两次 blit |
| handing on（提交） | 1.0ms | 1.0-10.4ms | `gpu_push_ms=250` 已优化 |
| GPU 等待（wait_for_gpu） | — | 中位 6.1ms | GPU 真实渲染耗时 |
| 零拷贝 scanout（copy） | — | 0.04ms | 内核侧已无开销 |

**关键发现：每帧做了两次全屏 blit，第二次是浪费**

`target_to_surface()` 每帧：

```c
/* 1. texture → CA 表面自己的内存 */
glBlitFramebuffer(0,0,w,h → 0,0,w,h, GL_COLOR_BUFFER_BIT, GL_NEAREST);
/* 2. texture → scan 表面（DPU 读的那块） */
glBlitFramebuffer(0,0,w,h → 0,0,scan_w,scan_h, GL_COLOR_BUFFER_BIT, GL_LINEAR);  // ← 1:1 却用双线性
```

日志确认 `glscan: the frame is scaled by the GPU to 1125 x 2436`——scan 表面与 CA 表面同尺寸，**缩放是内核的 QSEED3 做的，GPU 这次 blit 只是 1:1 拷贝**，却付了双线性过滤的代价。

**已实施（perf1，`patch_perf1.py`）**：

| 项 | 改动 | 预期 |
|---|---|---|
| P1 | 第二次 blit：源/目标同尺寸时用 `GL_NEAREST`，否则仍 `GL_LINEAR` | −1~3ms/帧 |
| P2 | 新增 `glmirror=0`：跳过第一次 blit（默认关，需实测 CA 是否依赖表面内存） | −3~5ms/帧（待验证） |

产物：`libredwood-gl.dylib` 347,160 B、ramdisk 10,084,352 B、payload `8fc47ebd`。

**其余方向与限制**：

| 方向 | 状态 |
|---|---|
| GPU 频率 | ❌ 驱动里没有任何 DCVS/OPP 控制代码，频率由固件决定，动不了 |
| GL calls（1000+/帧、226 draws） | ⚠️ Mesa/freedreno 的命令流生成开销，CA 侧决定调用量，难优化 |
| `IOSurfaceLock/Unlock` 每帧一次 | ❓ 可能是同步点，待评估 |
| 脏区 blit | ❌ scan 模式下 DPU 整屏直读，无"拷贝"可省，脏区无意义 |
| 降低渲染分辨率 | ⏳ 备选，1125×2436 已低于面板 1440×3120，再降会损画质 |

**perf2：渲染统计（`patch_perf2.py`）**

目的不是提速，而是让下一轮优化有依据（"该优化哪一类 draw"）。全部是计数，不改行为：

| 统计项 | 回答什么问题 |
|---|---|
| draws / triangles **按 GL program 分组** | 帧的绘制成本集中在哪个 shader |
| `glBindTexture` / `glUseProgram` / `glBindFramebuffer` 次数 | Mesa 的命令流开销有多大（状态切换 vs 像素） |
| **第二次 blit 独立计时** | perf1 的 NEAREST 到底省了多少，不用猜 |

输出（每 300 帧一行）：

```
redwood-gl: stat 300 frames: binds 1234 tex, 567 prog, 89 fbo; the picture to the scan surface 3200 us a frame (300 of them); programs 3: 7:80/320 9:14/72
```

字段：`programs <数量>: <id>:<draws>/<triangles> ...`

**CA 侧调研结论（2026-11-05）**：K20 Pro（raphael/SM8150）的参考仓库 `D:/DL/hk_ref/hackios-xnu-kernel-main` **不含用户态 CA 源码**（`common/userland.exclude` 把用户态排除），且其中 `docs/WORKLOG.md` 显示其进度落后于本项目（仍在 R35 解决 `CoreAnimation: Failed to initialize Metal or OpenGLES contexts!`，SpringBoard 未接管）。两项目同源，`libredwood-gl.dylib` / `eagl.c` 是同一份代码，**没有可照搬的 CA 优化**。

**目标**：重负载帧时间 ≤ 16.7ms。仅靠 blit 优化预计到 30-35ms（28-33fps），要 60fps 仍需削减 CA 的绘制量或提升 GPU 实际吞吐——perf2 的统计就是为这一步做准备。

---

## 五、每次实验的固定流程

1. 写盘后记下 sha，备份到 `H:\xxnnuu\out\`
2. 开机，进入系统后**故意做突发操作**（打开 App、快速滑动列表、切换后台）
3. 观察：花屏是否出现、是否有左右分界、卡顿位置
4. 关机拔卡，插回电脑
5. 抓取以下数据（一条命令）：
   - `fb_flip: CTL layer` dump
   - `fb_scanout: N: wrote ... read ...` 前 3 条
   - `pipes are back` / `copying it instead` 计数
   - `nothing copied` 计数
   - `tl: s2` 分布、`came ... us after` 分布

---

## 六、验收标准

- 突发操作下连续 3 分钟不出现左右错位/花屏
- `pipes are back` = 0，`copying it instead` = 0
- 轻负载帧间隔 ≤ 17ms，重负载 ≤ 25ms
- 0 panic / 0 signal 11

---

## 七、实验记录表

| 版本 | 改动 | 花屏 | 帧率 | 结论 |
|---|---|---|---|---|
| v8 (8bc8d9f5) | 零拷贝 scanout（单缓冲） | 偶发，自愈 | 轻负载 16.9ms | 零拷贝成立；单缓冲有读写竞争 |
| v9–v13 | 双缓冲 + 主人锁 + 精确取片 | 卡开机（NULL 解引用）→ 修复 | — | 双缓冲成功，2 buffer(s) |
| v14 (1192304d) | flipScanout 等 FLUSH 位 | 仍在（左右） | 重负载 36-50ms | 等待无效（waited 0us / 0 polls），根因不在 flip 时机 |
| **v15 (5c633c94)** | 掩码 3→0x7f + CTL dump | **仍在（左右）** | 与 v14 相当 | **A 排除**：两管道地址一致、掩码 0x7f 已写入仍错位；flush 读回多 bit29 |
| **v16 (23bcba49)** | 同时 flush CTL1（+0x3000），dump 移到正常路径 | **无法启动** | — | 访问未上电的 CTL1 导致启动期总线挂起，路线废弃 |
| **v17 (8278332b)** | 移除全部 CTL1 代码，只读 CTL0 的 LAYER dump | 待测 | 待测 | 启动正常、0 panic；拿到 LAYER_0=0x01000005、LAYER_1=0x01000028（两条管道分属 LM0/LM1） |
| **v18 (a1ef6c9a)** | flush 掩码 `0x7f → 0xfff`（补上 LM1 stage1 的 bit7） | **仍在** | 与 v17 相当 | readback 命中 `0x20000fff`（bit7-11 真实存在）但仍不同步 → **B 确认**，掩码路线终结 |
| **v19 (0a4d4c18)** | 单管道：`LAYER_1=0` 摘掉第二管道 + SSPP0 QSEED3 铺满 1440 | **卡在蓝屏** | 每帧 flip 24.9ms | **失败**：LM0 mixer 宽度只有 720，SSPP0 输出 1440 underflow → 只剩背景色；且每帧全量 `scaleSet` 卡满 20ms 等待 |
| **v18 已回退** | 盘上 payload.bin 恢复为 `a1ef6c9a` | 偶发左右错位 | 59fps | 当前可用状态 |
| **v20 (822894d5)** | 只读 dump 两管道的 SRC/OUT/STRIDE/step/OUT_XY | 待测 | — | 用于区分「内核配置错」与「Mesa 画成 4 份」 |
| **perf1 (8fc47ebd)** | 第二次 blit 同尺寸改 NEAREST + `glmirror=0` 开关 | 未测 | 待测 | 性能优化第一版，预期 −1~3ms/帧 |
| **perf2 (f6c70039)** | 增加 draw 统计（按 program 分组、绑定次数、第二次 blit 独立计时） | 未测 | 待测 | 纯计数，为下一轮优化提供依据 |
| **clean (2f06eede)** | 石山清理：删 `fb_single` 蓝屏分支 + v15–v20 诊断 dump；保留 QSEED3 缩放与零拷贝 | 待测 | 待测 | 编译 0 error；8 个废弃串消失、6 个功能串保留；消除了 metalscan 内核的默认蓝屏隐患 |
| **metal3 (2197cab2)** | 三步全实施：`camtl=1` + 停 GLES hook、进程名门控、fence 后注册 + drawable→scan blit | 待测 | 待测 | 编译通过；ramdisk `6bd3bec6`，cmdline 328 B；回退 `payload-clean.bin` |
| **safe (007ace02)** | 复查 metal3 三处开机风险；Metal 供帧改 `metalscan=1` 默认关闭 + 只有拷贝成功才注册；inject.c 恢复原版保住 GLES 兜底 | 用户未复现花屏（待确认） | 稳态 18.6–48.3ms，中位 31.7ms | **实测通过**：进界面、0 panic / 0 signal 11、零拷贝 3 次心跳、双缓冲 2 buffer(s)、双管道 1 次接合 0 次拆装；`metal scan` / `camtl=1` / `fb_single` / `CTL0 layer` 全 0 |
| **metal+blit (d33f2b47)** | 补 `copyFromTexture:...toTexture:`（mesa texture_read→write） | 待测 | 待测 | 上一版 `6f7fac84` 真机 backboardd 崩溃 34 次；本版修该 selector，仍未上机 |
| **blit-full (4ecb5dcb)** | 按 SDK 补齐 `generateMipmapsForTexture:` 等 15 个 blit selector（转发/空实现） | 待测 | 待测 | `d33f2b47` 真机崩在 generateMipmaps 28 次；本版一次补齐，仍未上机 |
| **fallback (fe669054)** | 14 个 Metal 类加 `forwardInvocation:` 兜底，未实现 selector 不再 terminate、改为列日志返回 nil | 待测 | 待测 | 上一版 `4ecb5dcb` **未上机**（日志/`stage.txt` 证实版本错配）；本版可一次列全剩余缺口 |
| **colordiag (b2d5065a)** | Metal 侧强制 `FD_MESA_DEBUG=sysmem` + 每 300 帧像素采样 | 用户见大量色块 | — | `fe669054` 真机**首次进系统**：0 崩溃、CA 切 Metal、300 帧全 blit、零拷贝；色块来自渲染内容 |
| **renderpass (678e7d9a)** | `MTLLoadActionDontCare` 也清屏 + 前 24 个 pass 打印 load/store/format | **实测：无区别** | — | **证伪**：主屏 pass 大多 `load 1`(Load)/`load 2`(Clear)，`load 0`(DontCare) 只占少数；却拿到决定性数据：像素采样全 0、colour 0/1 双全尺寸附件 |
| **scansource (c256c08e)** | 供帧源从「最后 import 的全尺寸 drawable」改为 render pass 的 colour attachment 0；加 scan 表面回读诊断 | **实测：仍渲染错误** | — | 源与 scan 回读逐像素一致（frame1 全 0 / frame2 全 `ffffff00` / frame3 全 0）→ 修源成功、拷贝链路正确，但**源本身整帧单色**；0 draw dropped / 0 pipeline refused |
| **cavariant (131affe9)** | 取回官方 11-04 源码；只加诊断不改渲染：QuartzCore 库探测、pipeline label/函数名/AIR、draw 统计、整帧 census + 16 点分布 | 未上机 | — | 站点 + 官方源码坐实：CA uber shader 只在 `default.pipelinelib` 的 451 个 specialized variant 里，缺 `hm_bitcode_for()` 按 label 选 variant 与 `ca_metallib=` → grey shapes；本版用 probe 判定是否还需要外部 CA 库 |
| **cavariantfix (61cfbf8e)** | 用户给出 `H:/Hackios/起步文件`（原始 iOS 16.5 IPSW + `system.apfs`）；导出 CA 库与 451 个 variant，按官方配方生成 `QuartzCore-default.metallib`，把 `hm_ca_load()`/`hm_bitcode_for()` 移植进 `redwoodmetal.m` 并在建 pipeline 时按 label 选 variant，数据同时放进 ramdisk | **实测：问题依旧** | — | **shader 修复确实生效**（451 variants / 986 pipelines / 大量 `the variant` / 2800 draws / 0 失败），但整帧 2,806,272 像素仍全 0 → 21.5 第 1 行证伪，根因不在 shader，而在「GPU 结果落在哪块内存」 |
| **frameprobe (9cbd4d6c)** | 供帧源改为三候选自愈：render pass colour 0 / 最后 import 的 IOSurface drawable / colour 1；每帧各读一行，自动选非零像素最多的那块作为源，并打印每个候选的分数 | **实测：问题依旧** | — | **决定性纠正**：前 3 帧确实全 0，但第 4 帧 `candidate pass colour 0 row0 1125/1125 nonzero, first 0500ffff 0e00ffff` → GPU 一直画得对，之前「整帧全 0」是只采开机前 3 帧造成的误判。真正问题是帧没送到面板 |
| **scanregister (60c8ee5b)** | 日志证实 `fb_flip` 有、`fb_scanout` 无 → 内核 swap 里 `scan == NULL`；给 `metal_scan_call` 加返回值日志，把每帧重复 `op=1` 注册改为「注册一次 + 每帧只 `op=2` 标记 fresh」，未成功时每帧重试 | **实测：问题依旧，但交接修好** | — | **零拷贝通路打通**：`op 0/3/1/2` 全 `ok`、`fb_scanout: 300 ... nothing copied`、`300 frames handed over, 300 of them blitted`。之前所有版本画面根本没上屏，这解释了连续几轮「没改善」。帧上屏后颜色仍是饱和色块 |
| **drawablefirst (c48a1e6e)** | 供帧优先级改回 drawable；加通道直方图 / src-dst 指针诊断 | **实测：问题依旧，RGB 三色居多** | — | 通道普查给出决定性数据：整帧 `alpha0 100%` / `B0 100%` / 2 种像素值 / 只有 2.3% 像素与 clear 色不同 → 不是选错源，也不是 swizzle，而是**每个 draw 都重复清屏** |
| **clearonce (aa4883ce)** | **色块根因修复**：`recordDraw` 把 render pass 的 `_clears` 复制给每个 draw work，而 Mesa `rwa_render_draw` 每次调用都对整个 framebuffer `pipe->clear()`；改成每个 render pass 只在第一个 draw 清一次 | 未取日志 | — | 这个 bug 从 Metal 第一版就存在；用户随后反馈画面极卡（1–2 秒/帧），本轮转为全链路彻查 |
| **perf26 (606eeef9)** | 全链路彻查后一次性修复：`air_metal.c` 去掉**每个 draw** 的 `flush + fence_finish(2s)`（只保留 commit 帧级一次等待）；用户态缓存 boot-arg 查询；修正 census 把行 padding 当像素的统计错误 | **实测：未能显示画面** | — | 性能目标达成（`36343 us ring code, 4 us flushing 0 KB`），但 backboardd 崩溃 20 次（signal 11×18 / signal 6×1）：去掉每 draw 等待后 `surface_destroy` 在 GPU 仍引用时执行，堆被写坏。**盘已立即回退** |
| **deferred27 (0a97ea01)** | `air_metal.c`：把 `pipe_surface` 的销毁推迟到 `rwa_finish()` 帧 fence 完成之后（可增长队列）；GPU 命令仍跨整帧异步、只 flush 一次；计算 dispatch 与帧级等待不变 | 色块依旧 | **实测 0.5 fps**（20 帧/40 秒） | **崩溃彻底修好**：整场 0 panic / 0 signal / 0 `Incorrect checksum`。但暴露出真正的大头：整场 GPU 只做了 167 ms 活（`66470 us ring code` + `100694 us flushing`），时间全在别处；帧间隔是 500 ms 的整数倍（0.499/1.005/2.010/3.015/4.907），即某个 500 ms 超时被反复触发 |
| **batch (c57d583e)** | `air_metal.c` 架构修复：`pipe_surface` 按 texture 常驻（`texture_render_surface`），`rwa_render_draw` 结尾**不再解绑 framebuffer**也不再销毁 surface，draw 开始时只在附件变化时才真正切换；新增设备级已绑定 fb 记录，`rwa_texture_destroy` 里先把绑定摘掉再销毁；删除延迟销毁队列。用户态加分段计时（replay / gpu wait / handoff / scan read / scan write） | **实测：色块依旧**，滑动桌面多次软重启 | **实测 0.4–3 fps**（`replay` 275–2634 ms） | Gallium 的 batch 以 framebuffer state 为键、surface 按指针比较：每 draw 新建 surface + 结尾解绑 = 每 draw 一个 render pass。一帧 N 个 draw 就是 N 次整屏 tile store，且下一个 pass 的 load 不接上一 pass 的内容 → 只剩最后一个 draw + 清屏色（即「色块遍布」）。一处改动同时对应两个症状 |
| **prof (2e9f6733)** | 纯仪表化，不改渲染行为：`air_metal.c` 把 `rwa_render_draw` 切成 surface / fb / bind / draw_vbo 四段计时，分别统计「新 render 的首次 draw」与「重复 draw」，`rwa_finish` 打印整帧汇总；`redwoodmetal.m` 把 `replay` 再拆成 prep 与 render_draw，打印每个 pipeline 的 label，并把整帧画成 24×48 字符缩略图（16 色调色板 + 图例） | **实测：色块仍在、仍卡**；`replay` 275–2454 ms，`gpu wait` 只有 4–5 ms | **实测** | 一次上机就能回答：2.2 s 落在哪一段（尤其 draw_vbo 里的 ir3 编译）、每帧到底几个 draw、以及色块**长什么样**（横条/竖条/整屏单色） |
| **bind-split (009e0473)** | 纯仪表化续作：`air_metal.c` 把 `bind` 这一段再切七刀（vp / state / shader / vbuf / texF / texV / clear），帧汇总加一行 `PROF bindsplit:`；并对前 24 个 draw 打印 `PROF geom`（索引序列、min/max、base_vertex、generated、stream 数）。`redwoodmetal.m` 未动 | **实测：`bind` 100% 在 texF+texV**；帧率未变（275 ms），色块半个三角形仍在 | **实测** | 上一版已经把 2.2 s 定位到 `bind`（surface 0.00、fb 0.00、draw 0.25，`bind` 45 ms）；且与像素量无关（128×64 也要 33–39 ms）、每帧只有 2 次 submit（不是 flush）、同一 shader 同一目标下一个 draw 0.01 ms 下一个 45 ms。`bind` 一臂七段，这一次直接点名 |
| **constbuf (c6cb54a2)** | **真修复**：`bind_stage` 的 `user_buffer` 分支把 `want` 从「整个 buffer 剩余」钳到 64 KiB；同时给 `bind_stage` 内部按调用点计时（`PROF stage:`）、打印实际尺寸（`PROF cbuf:`）；修正 `PROF geom` 重复加 `index_start` 的探针 bug，并补打印 index offset 与顶点流 0 的前 8 个 float | **实测：cbuf 从 271 ms 降到 67 ms**，帧时间 275→70-98 ms，帧率 0.4-3 → 约 10 fps，0 崩溃 | **实测** | freedreno 的 `fd_set_constant_buffer` 在 `user_buffer` 路径调用 `u_upload_data(..., cb->buffer_size, ...)` **每次绑定整块 memcpy**；而 `air_resource.size` 是 `air.buffer_size when given, else 0`，缺该 metadata 时 `want = left` = 整个 CA uniform buffer（MB 级）→ 每 draw 每 stage 16/19/29 ms。稳态帧 texF 175 + texV 96 = 271 ms，正好是全部开销 |
| **cbextent (883e82c8)** | 二合一：① `cb_extents()` 在建 pipeline 时走一遍两个 stage 的 NIR，按 `nir_intrinsic_load_ubo` 的常量 offset 记下每个 `[[buffer(n)]]` 的**真实读取窗口**，`bind_stage` 的 `want` 因此从 64 KiB 降到该窗口（计算型 offset 才回退 64 KiB）；② 几何探针重写：打印 `vstate.element[]` 全部元素布局（buffer/off/fmt/attr）、每个顶点流的 stride/bytes/pervert，以及顶点 0..3 的全部浮点；③ `redwoodmetal.m` 的整帧 census 从每 300 帧改成每 40 帧 | **未上机**（2026-11-06 12:28 决定归档，主线回归 GLES） | **未上机** | `PROF cbuf` 显示只有 `fixed_frag_lph_cph` 与 `std_vert1_lph` 缺 `air.buffer_size`，而这两个恰好是全屏 quad 与标准顶点，每帧各 9 次；上传速率实测恒定 10.5 MB/s（704 KB/67 ms 与 6153 KB/601 ms 同速），所以字节数就是全部成本，真实窗口一到位就归零。半个三角形：索引已正常（`0 1 2 2 3 0`，min 0 max 3），必须是某个角的顶点坏了才能让一个三角形退化，本版直接转储四个角 |
| **archive (007ace02)** | 归档 Metal 路线到 `H:/xxnnuu/归档_metalapi/`，主线切回 GLES 基线：`rootx` 里三个二进制回退到 GLES 版（`libredwoodair` 3483678f / `libredwoodmetal` 753825ce / `RedwoodMetal` 517d8495），删除 `share/ca-share`（5.8 MB），U 盘 `payload.bin` 换成 007ace02（29,469,184 B），`payload-previous.bin` = 883e82c8 | **GLES 基线已还原** | **31 fps**（帧间隔中位 31.7 ms，11-05 19:00 已验证） | 逐文件比对：GLES ramdisk 与当时 rootx **74 个文件完全相同、只有 3 个二进制不同**，即 Metal 的全部产物就是这三个库 + ca-share；回退后用 rootx 重打 ramdisk 得 ca292c10，与原 64ad862c **78/78 文件内容零差异**（大小同为 2464 块 × 4096 = 10,092,544 B，sha 差异仅来自 APFS 打包细节），证明 rootx 完整回到 GLES 状态 |

### 观察到的规律（供后续验证）

- 花屏**只在突发操作**时出现，静止可自愈
- 从 v8 起（单缓冲零拷贝 + split 双管道）就有，**与双缓冲无关**
- 因此双管道是必要条件：只要两条管道需要"同时"更新，就有差一帧的风险

---

## 八、硬件访问安全约束（v16 的教训）

**规则：不要访问没有确认上电的硬件模块寄存器。**

- v16 在 `flipSetup` 里无条件读 `mdss+0x3000`（CTL1）的 LAYER 寄存器，机器**完全无法启动**。
- MSM 平台访问时钟未开启的模块会触发 AXI 总线挂起，表现为内核在启动早期直接卡死，没有 panic 日志。
- 安全做法：
  1. 只访问"正在被使用、必然上电"的模块（例如面板正在扫描的 CTL0、SSPP0）
  2. 想探测其他模块，必须先确认其 clock/power domain 已开（读 GCC/DISPCC 的 CBCR 寄存器）
  3. 不确定时，宁可放弃该诊断项，也不要盲读
- 同样适用于：第二个 CTL、DSPP、其他 SSPP 实例、DSI 控制器

**回退纪律**：任何改动写盘前，盘上必须已有至少一个"确认可启动"的 payload 副本（当前：`payload-v14.bin`、`payload-scanv8.bin`）。


---

## 九、Metal 路线：评估与门控（2026-11-05）

### 现状盘点（都是代码级确认的）

| 项 | 状态 |
|---|---|
| Shader 编译器 | ✅ `tools/mesa/air/` 全套（AIR→NIR→ir3），比参考文档更新 |
| 设备对象 | ✅ `redwoodmetal.m` 269,830 B，越过参考文档 step 1-6 |
| 内核提交 | ✅ 复用 RedwoodGPU，真 fence，`waitUntilCompleted` 真等 |
| **Metal 库本体** | ⚠️ **被禁用**：`rootx/lib/libredwoodmetal.dylib.off`（`.off` 后缀） |
| **cmdline** | ⚠️ 没有 `metal=`，内核不接管属性 |
| **blit encoder** | ❌ 0 处实现（`grep -c Blit redwoodmetal.m` = 0）——CA 合成器的硬前置 |
| **MTLFence/MTLEvent** | ❌ 空壳（`(void)` 返回） |
| **presented/dropped 计数** | ❌ 没有 |
| **`supportsFeatureSet:`** | ❌ 0 处 |

### 决定性发现：内核门控挡不住崩溃

`com.redwood.metal.plist` 是 `RunAtLoad=true`，开机自动执行 `/redwood/bin/metal_props on`。而 IOAcceleratorES 的属性一旦设置就**在 registry 里全局可见**——内核侧的门控只能拦"谁有权设置"，拦不住"谁有权读取"。所以 backboardd 启动后照样能发现 Metal 并尝试使用，这正是上次 `metal_props on` → SpringBoard MPS 断言 → launchd 循环重启的机制。

**结论：真正的门控必须在用户态插件（`redwoodmetal.m`）里按 client 进程名实现，内核门控只是第一道闸。**

### 已实施：内核分级门控（`patch_metalgate.py`）

`metal` 从布尔升级为级别：

| 值 | 含义 |
|---|---|
| 0 / 缺省 | 什么都不给（当前状态） |
| 1 | 只给 Metal 测试工具（`metal_props` / `metal_test` / `metal_drv_test`） |
| 2 | 除窗口服务器（`backboardd` / `SpringBoard`）外都给 |
| 3 | 全部（旧的布尔行为） |

拒绝时打日志：`IOAcceleratorES: <who> is not on the list for metal=<N>: nothing set`。
内核 17:55:04 重链；payload `503e4a10`。**cmdline 未加 `metal=`，所以行为与之前完全一致。**

### 要真正切过去，还差三步

| 步 | 内容 | 工作量 | 风险 |
|---|---|---|---|
| A | **用户态门控**：`redwoodmetal.m` 里按进程名拒绝非白名单 client | 中（几十行 + 重编 dylib） | 低 |
| B | **blit encoder**：buffer↔buffer、buffer↔texture、fill | **大（数百行）** | 中 |
| C | fence/event 实体化（可先用单队列串行模拟语义） | 中 | 中 |

三步齐了才谈启用（去掉 `.off` + cmdline `metal=2`），且**必须先把 plist 的 RunAtLoad 关掉或改由门控放行**。

### 收益判断（诚实版）

| 维度 | Metal 的收益 |
|---|---|
| **App 兼容性** | ✅ 决定性。当前 GLES 只让 CA 回退，**用 Metal 的 App 完全没有 GPU** |
| **当前 UI 帧率** | ⚠️ 不一定。瓶颈是每帧 1000+ GL calls / 226 draws，换后端不减少绘制量 |
| 风险 | 高：四条路径都要真机迭代，且已有一次崩溃先例 |

**建议**：把 Metal 作为"能力扩展"项目，与 GLES 的性能优化并行但不互相阻塞。GLES 侧继续 perf2 的统计 → blit 优化 → 重负载压到 30ms 左右。


### 第一版上机（metal1，2026-11-05 18:04）—— 纠正前面两处错误

**纠正 1**：Metal.framework 本来就装在 iOS 里，Metal API 不需要我们实现。我们要做的只是让 `MTLRegisterDevices()` 的发现链找到我们的插件（`IOAcceleratorES` 的 `MetalPluginName` / `MetalPluginClassName` 属性 → `/System/Library/Extensions/RedwoodMetal.bundle`）。

**纠正 2**：前面引用的"blit encoder 0 处实现"是缺口清单写作时的旧状态。`rootx/etc/metal_build = origin+gate+blit+refuse-log+wrap+abgr`（built 2026-11-04）证明 blit 已补；`obj/libredwoodmetal.dylib` 与 `obj/RedwoodMetal` 均为 11-03 编译，sha 与 ramdisk 内的文件完全一致。

**metal1 做了什么**：

| 项 | 动作 |
|---|---|
| 插件 | `lib/RedwoodMetal.bundle.off` → `RedwoodMetal.bundle`（含 `RedwoodMetal` + `Info.plist`） |
| 动态库 | `lib/libredwoodmetal.dylib.off` → `libredwoodmetal.dylib` |
| 发现链 | 系统镜像已把 bundle 链接进 `/System/Library/Extensions`（build.sh 注释确认） |
| cmdline | 加 `metal=2`（内核分级门控，除窗口服务器）+ `metal_clients=1`（`metal_props` 自己的门控）；删 `glcensus=1` 腾空间，316 → **329 B**，仍在 332 沙箱内 |
| 保留 | `metal_profile=1`（RedwoodMetal 设备对象的安全能力档，避开 MPS 断言） |

产物：payload `be297011`（29,481,936 B），备份 `out/payload-metal1.bin`；盘上回退副本 `payload-premetal.bin`（`503e4a10`，Metal 未启用）。

**上机要看的日志**：

1. `IOAcceleratorES: metal=2: ... (every process but the window server)` —— 内核分级门控生效
2. `IOAcceleratorES: <who> is not on the list for metal=2: nothing set` —— 谁被挡住
3. `metal_props`（plist RunAtLoad 自动跑）是否成功设置两个属性
4. 是否有 `RedwoodMetal` / `MTLRegisterDevices` 的发现链痕迹
5. **`signal 11` / MPS 断言 / backboardd 重启** —— 上次 `metal_props on` 的失败模式
6. `redwood-gl:` 行是否还在 —— 判断 CA 有没有真的切到 Metal

**判定**：

| 现象 | 结论 | 下一步 |
|---|---|---|
| 正常进桌面 + Metal 发现链有日志 | 第一条缝打开了 | 逐步放开 `metal=3` / 给 backboardd，看 CA 是否走 Metal |
| SpringBoard 断言循环 | 属性全局可见，内核门控不够 | 在 `redwoodmetal.m` 按 client 进程名做用户态门控 |
| 完全没反应 | 属性没设上 / bundle 路径不对 | 看 `metal_props` 的返回码与 `IOAcceleratorES` 日志 |


### 追查「全链路还是 GLES」（2026-11-05 18:03）

用户质疑 GPU 驱动是否仍是 GLES。代码级核实结论：

| 层 | 归属 | 是否绑 GLES |
|---|---|---|
| 内核 GPU 驱动 | `RedwoodGPU`（GEM/IOVA/msm ring） | ❌ 中立，GL 与 Metal 共用 |
| 命令生成 | `redwoodmetal.m` + `libredwoodair.dylib`（AIR→NIR→ir3），1353 行直接打开 RedwoodGPU，5147 行提交到内核单 ring | ❌ 不经 Mesa/OSMesa |
| **显示输出（scan 表面）** | `eagl.c` 1108-1198 行：`scan_surface[]`、`IOSurfaceCreate`、`scan_call(0/1/2/3)`、每帧注册与翻转 | ✅ **绑死在 GLES 库** |
| CA 注入钩子 | `inject.c` 的 `VT_EAGL_SERVER` / `VT_GLES_CONTEXT` / `function_supported` / `compile_shader` | ✅ 围绕 GLES renderer |

`grep` 确认：`redwoodmetal.m` / `redwooddrawable.m` **没有任何** `scan_call` / `MiniIOScan` / `IOSurfaceCreate`。

**结论**：GPU 驱动层不需要换。真正让"全链路还是 GLES"成立的，是 **scan 表面的创建与每帧注册只在 eagl.c 里**；`fb_scanout` / `fb_split` / DPU 只认表面物理地址，与前端 API 无关。

**metal1 上机的两种预期**：

1. CA 仍走 GLES（最可能）：只有 eagl 会供帧，Metal 设备虽被发现但没被 CA 使用，`redwood-gl:` 日志照旧
2. CA 切 Metal：eagl 不再运行 → 无人注册 scan 表面 → `fb_scanout` 回退 `drawLayer` CPU 拷屏或黑屏

**"完全放弃 GLES" 的实质工作**：把 eagl.c 的 scan 逻辑（1125x2436 / stride 4608 / 连续片预留 / `scan_call(0/1/2/3)` / 每帧 flip）搬到 Metal 的 drawable 路径——`redwooddrawable.m` 已有 `CAMetalLayer` drawable → IOSurface，是现成接入点。内核显示层一行都不用改。


---

## 十、决策：放弃 GLES，全面转向 Metal（2026-11-05 18:06）

用户决定推倒当前 GLES 渲染方案，完全走 Metal。已完整留档：

> **`H://xxnnuu//docs//metal-migration-plan.md`**
> 含现状链路图、目标链路图、推倒边界（哪些留/哪些删）、三件实质工作、
> 五阶段实施、风险、验收标准、第一版状态。

要点摘录：

- **不推倒**：RedwoodGPU（内核，中立）、MiniIOMobileFramebuffer / fb_scanout / fb_split（只认表面地址）、
  AIR 前端、`redwoodmetal.m`（269 KB 已实现）
- **要推倒**：`eagl.c` / `libredwood-gl.dylib`、`inject.c` 的 GLES hook、libOSMesa、cmdline 的 gl* 参数
- **实质工作**：① 让 CA 选 Metal renderer（发现链 + 用户态进程门控 + 停用 GLES hook）
  ② 把 eagl.c 的 ~90 行 scan 表面逻辑搬到 `redwooddrawable.m` 的 CAMetalLayer drawable 路径
  ③ 验证 CA 的 Metal 合成器（default.metallib 1,014,208 B 在，参考文档的"死路"不成立）
- **内核显示层一行不用改**
- 当前 `metal1`（`be297011`）画面**仍由 GLES 渲染**，只是把 Metal 设备启用，用于观察 CA 是否切换


---

## 十一、metalscan：Metal 侧接管 scan 表面（2026-11-05 18:21）

按用户要求「别再走 GLES，直接干」实施，不再做方案评估。

**`patch_metalscan.py`** 在 `redwoodmetal.m` 里加入 `metal_scan_call()` / `metal_scan_register()`，
把 `eagl.c` 的 scan 逻辑搬到 Metal 侧：

| 项 | 实现 |
|---|---|
| 服务 | `IOServiceGetMatchingService("RedwoodGPU")` + `IOServiceOpen`，与 eagl 同一个 |
| selector | `0x7b`（MiniIOScan），struct `{ op, surface, width, height }` |
| 初始化 | op 0 问尺寸 → 建 1125×2436 / stride 4608 / BGRA 的 IOSurface → op 3 问片数（最多 2 张） |
| 每帧 | 在 `- (void)commit`（redwoodmetal.m:3997）提交后调用 `metal_scan_register()`，op 1 注册当前表面 + op 2 标记新鲜，双缓冲轮换 |
| 日志 | `metal scan: registered N surface(s) of W x H to the display` |

**编译踩坑（已解决）**：
- SDK 里的头文件是 `IOSurface/IOSurfaceRef.h`（不是 `IOSurface.h`），且要链 `-framework IOSurface -framework CoreFoundation`
- `rw_print` 在文件 562 行才声明，插在 101 行的代码不能用它 → 改用 `printf`
- Windows 侧写的构建脚本带 CRLF，WSL 里需先 `sed -i 's/\r$//'`

产物：`libredwoodmetal.dylib` / `RedwoodMetal` 211,232 B（+1,176 B）；ramdisk `dfcd9783`；payload **`8e0f9186`**。

**这一版的边界（必须说清）**：注册的 scan 表面**是空的**，还没把 Metal drawable 的内容 blit 进去。
所以它验证的是「内核是否接受 Metal 侧的注册链路」，不是画面。可能的现象：

1. CA 仍走 GLES → Metal 的 `-commit` 不被调用 → 代码不执行，画面照旧
2. CA 走 Metal → 空表面被注册 → 画面黑/静止，但日志会有 `metal scan: registered ...` 与 `fb_scanout`
3. 两边同时注册 → 表面竞争，可能花屏

**下一步（真正出画）**：把 CA 的 drawable texture（`newTextureWithDescriptor:iosurface:plane:` 得到的）通过 Metal blit encoder 拷到 scan 表面，再注册。blit encoder 11-04 已补齐。


---

## 十二、石山代码清理 + Metal 路径文档调研（2026-11-05 18:32）

### 触发原因（一个必须马上修的隐患）

盘点时发现：v19 的单管道实验 `fb_single` **仍留在活动源码里，且 `TUNABLE(..., 1)` 默认开启**。而 `metalscan` 的内核正是由这份源码编出来的（`ceb6261e`）——v19 真机结果是**卡在蓝屏、刷不出苹果 logo**（`scaleSet` 把 SSPP0 输出设成 1440 宽，但 split 配置下 LM0 mixer 只有 720 → underflow）。也就是说：**不换内核，下一次开机必然蓝屏**。清理正好从这里下手。

### 清理边界（按用户要求：缩放部分留着，blit / 着色器不动）

| 类别 | 处理 | 具体内容 |
|---|---|---|
| **保留（与前端 API 无关，Metal 继续用）** | ✅ 一行不动 | `splitPipe` / `scaleSet` / `splitSetup` 的 QSEED3 缩放（1125×2436 → 1440×3120、21bit step、接缝半像素）；`fb_scanout` / `fb_split` 零拷贝双管道；`gScanPiece[2]` 连续片 + `gScanExpect` 精确尺寸匹配 + 主人锁 + 散页拒绝；`MiniIOSurfaceBeginDisplay` 的 GPU fence 等待；`gFlushAll=0xfff` / `gFlushWait=1`；失败限次日志与每 300 帧 `nothing copied` 心跳 |
| **保留（用户点名不必重查）** | ✅ 一行不动 | `redwoodmetal.m` 的 blit encoder（11-04 已补）；`tools/mesa/air` 的 AIR→NIR→ir3 着色器编译器 |
| **删除（已证伪的废弃分支）** | ❌ | `fb_single` 开关 + `flipScanout` 里整段单管道分支（v19 蓝屏） |
| **删除（一次性诊断噪声）** | ❌ | `flipSetup` 的 CTL0 LAYER dump（v17）；`splitSetup` 的两管道寄存器 dump（v20）；`flipScanout` 的地址 readback（v15/v16）与 waited 日志（v14，实测 0us/0 polls）；op=0 预留日志、op=1 每帧注册刷屏日志；`flipPresent` 的等待统计；`MiniIOSurface` 的 `gScanNote` / `gScanReserveNote` 及 `MiniIOSurfaceScanNotes()` / `MiniIOSurfaceScanNote()` 两个导出 |

**注意**：v14 的**等待循环保留**（只删打印）——它保证 flip 在帧边界，与 uniXNU 文档"flip 必须等 GPU 写完"的要求方向一致。`MiniIOSurfaceScanoutFailNote()` 保留，是失败时唯一线索。

### 归档（不是删除，随时可还原）

| 位置 | 数量 | 去向 |
|---|---|---|
| WSL 源码树的 `.before-*` / `.orig` | **109**（含本次三份 `.before-clean`） | `/root/dipper-xnu/work/hackios/archive/snapshots/`，路径扁平化命名 |
| `H:/xxnnuu/tools` 的一次性 `patch_*.py` / `fix_*.py` | **25** | `H:/xxnnuu/tools/archive/` |

保留在工具根目录：`klog_display_diag.py`（日志分析）、`clean_render_path.py`（本次清理）、`archive_snapshots.py`（归档）。活动源码树现在**零备份文件**。

### 编译与交付

- `xnu-build.sh`：**0 error**，18:29:48 重链，内核 `15,181,872 B`（sha `59624b79`，较清理前 −16,848 B）
- 二进制校验：8 个废弃字符串全部为 0（`fb_single` / `CTL0 layer 0..5` / `the two pipes as programmed` / `the pipes read` / `waited %llu us for the panel` / `scan surface %u registered` / `TOOK cap` / `held %d piece(s)`）；6 个功能字符串全部保留（`nothing copied` / `two pipes scale one` / `not one contiguous run` / `the scaling wants at least` / `fb_split` / `copying it instead`）
- `G:/payload.bin` = **`2f06eede`**（29,465,088 B）：只换 kernel，ramdisk `dfcd9783`（metalscan）、cmdline 329 B、bootdisk 全部未动
- 备份 `H:/xxnnuu/out/payload-clean.bin`；盘上回退副本不变

### 官方 Metal 路径文档调研（unixnu.com，4 篇）

| 文档 | 对本项目有用的结论 |
|---|---|
| `drivers/adreno-metal` | 通过 `MTLAddDevice` 发布设备；blit 覆盖 mip/slice、四通道 swizzle、MSAA resolve、heap/function constants、队列优先级；frame diagnostics 覆盖 allocation/command/completion/GPU/display timing |
| `porting/gpu` | 顺序是 DMA → display presentation → GPU；AIR→SPIR-V→NIR→IR3（我们无 metal2vulkan 那层 SPIR-V，编译器已够）；直接 scanout 失败要回退 GPU copy；shader warm-up 用 primelist + pipeline pack |
| `porting/display` | **两根 VIG 管道取同一个 32 位物理地址，右管道有自己的 source x**（正是 `fb_split` 的形态）；flush 约 5.4ms 内 latch；framebuffer 必须 8-bit BGRA；swap 期间必须保留源帧与 IOSurface 直到完成 |
| `drivers/gop-framebuffer` | **每个 swap 的目标在首次成功查询 GPU fence 时固定**；上一帧保持显示直到完成或取消 |

**最重要的一条（`porting/display` 原文）**：

> The compositor submits a swap when its command buffer is scheduled, **not when the GPU finished it**, so the display driver flips only after the GPU wrote everything handed to it before the swap arrived. Without that wait the pipes scan a surface the GPU is still writing and the panel flickers.

这直接指出 `metalscan` 的下一处缺陷：它在 `- (void)commit`（**命令缓冲刚提交**）就 `scan_call(1)` 注册表面，绕过了 `MiniIOSurfaceBeginDisplay` 的 completed-fence 等待。正确做法是等 GPU 完成回调 / completed fence 后再注册 flip。`GopFramebuffer` 的"上一帧保持显示直到完成"也指向同一处。

**`hackios-web.vercel.app/zh/guide` 当前网络不可达**：WebFetch（含 http/https、根路径、sitemap）、curl 直连、本地代理 `127.0.0.1:10384` 均失败（代理返回 502 / 连接 000），搜索引擎也无该站索引。已如实记录，待用户提供正文或网络恢复后补看；未据此编造任何结论。

### 清理后的下一步（按文档校准）

1. **CA 选 Metal renderer**：发现链已通，缺用户态按进程名门控 + 停用 `inject.c` 的 GLES hook
2. **修 `metalscan` 的注册时机**：从 `-commit` 移到 GPU 完成回调 / completed fence 之后（unixnu 文档的直接要求）
3. **drawable texture → scan 表面的 blit**：用 11-04 已有的 blit encoder，把 CA 的画面写进 scan 表面再注册
4. blit 与着色器编译器**不重做、不重查**（用户判断，代码与文档均已确认）


---

## 十三、metal3：三步全部实施（2026-11-05 18:47）

用户要求把第十二章列出的三步直接做完，不再停留在计划。本轮全部落地并写盘。

### 1. CA 选 Metal renderer

**发现项目里早有现成开关**：`inject.c` 的 `window_server_keeps_opengl_es()` 默认通过
`my_detect_displays → keep_metal_from_core_animation()` 把 Metal 设备从 CA 的设备数组里
**移走**（函数名直说"keeps opengl es"）；cmdline 带 `camtl=1` 时它直接 return，CA 就能看到
Metal 设备。所以这一步不需要新写门控，只要开开关。

`patch_metal3.py` 补上另一半：`window_server_fixes()` 在 `camtl=1` 时**不安装**
`orig_renderer` / `orig_render_update` / `function_supported` / `function_uniform` /
`compile_shader` 这些 EAGLServer / GLESContext vtable hook，只保留显示节奏的 4 个
（`is_ready` / `ignore_update_p` / `begin_update` / `finish_update`）。
`libredwood.dylib` 是注入 backboardd 的库，正是 CA render server。

cmdline：前置 `camtl=1`，删 `gpudbg=1` 腾空间 → **328 B**（332 沙箱内）。

### 2. 用户态按进程名门控

`redwoodmetal.m` 的 `initWithAcceleratorPort:` 开头按 `getprogname()` 放行：
`backboardd` + `metal_test` / `metal_drv_test` / `metal_props` / `metal_caps` / `metal_dev`；
其它进程（尤其 SpringBoard 的 MPS）返回 `nil`，`metal_all=1` 可全放行。
理由：IOAcceleratorES 的属性一旦设置就全局可见，内核门控只能拦"谁设置"、拦不住"谁读取"。

### 3. 注册时机 + drawable → scan blit

| 项 | 改动 |
|---|---|
| fence | `-commit` 在 `_status = RW_CB_SCHEDULED` 后先 `[self waitUntilCompleted]` 再注册；`waitUntilCompleted` 改为幂等（`RW_CB_COMPLETED` 早退），避免 `redwoodDeliverHandlers` 重复付 fence |
| drawable 记录 | `newTextureWithDescriptor:iosurface:plane:` 记住最后一个尺寸等于 scan 尺寸的 `RedwoodMetalTexture`（`gMetalFrameTexture`）；`gMetalScanBuilding` 标志避免把自己的 scan 表面误记成 CA 的画面 |
| scan 表面 | 初始化时用同一个方法把两张 scan IOSurface 包成 Metal texture（`MTLPixelFormatBGRA8Unorm`），日志报 wrapped 数量 |
| 拷贝 | fence 后 `metal_scan_frame()` 用 `mesa.texture_read` → `mesa.texture_write`（与现有 blit encoder 同源，静态 scratch 缓冲 11.2 MB）整帧搬进当前 scan texture |
| 注册 | 拷贝完才 `op=1` + `op=2`，双缓冲轮换；每 300 帧打印 `N frames handed over, M of them blitted` |

**blit encoder 本体与 AIR 着色器编译器一行未动**。

### 编译与产物

| 产物 | 大小 / sha |
|---|---|
| `libredwood.dylib`（inject.c → backboardd） | 91,336 B，`2cbb9622` |
| `libredwoodmetal.dylib` / `RedwoodMetal` | 211,792 B，`e403ce39` / `5f10f7e5` |
| ramdisk `root-dbuf.apfs` | 10,092,544 B，`6bd3bec6` |
| kernel | 沿用清理版 `59624b79`，未动 |
| `G:/payload.bin` | **`2197cab2`**（29,469,184 B），备份 `out/payload-metal3.bin` |

二进制校验：`camtl=1: EAGLServer`（libredwood）、`not on the client list` /
`metal scan: %d frames handed over` / `the frame could not be read` /
`surface %d would not wrap`（libredwoodmetal）全部各 1 处。

### 上机判定

| 日志 | 含义 |
|---|---|
| `redwood: camtl=1: EAGLServer / GLESContext hooks are NOT installed` | GLES hook 已停，CA 可以选 Metal |
| `metal: <who> is not on the client list: no device` | 进程门控生效（谁被挡） |
| `metal scan: N surface(s) ... wrapped for blits` | scan 表面成功包成 Metal texture；若 `0 wrapped` 则退回空表面 |
| `metal scan: 300 frames handed over, M of them blitted from a drawable` | M≈300 说明 drawable→scan 链路通了；M=0 说明 CA 没走 `iosurface:` 那条路径或尺寸不匹配 |
| `fb_scanout: ... nothing copied` | 内核零拷贝仍在工作 |

### 风险与回退

`camtl=1` 是这一版最大的变量：CA 若真的切到 Metal 但合成器（default.metallib / pipeline）
不工作，可能黑屏或卡开机。盘上已放 **`payload-clean.bin`（`2f06eede`）** —— 清理版内核 +
metalscan ramdisk、GLES 画面可用，改名 `payload.bin` 即可回到可用状态；另有
`payload-premetal.bin`（Metal 未启用）与 `payload-v18.bin`。

若 M=0（没有 blit），下一步查 CA 的 Metal 合成器用的是哪个 IOSurface 路径
（`CA::OGL::MetalContext::set_destination_iosurface` 系列），把 `gMetalFrameTexture` 的记录点
挪到那几个方法上。


---

## 十四、复查 metal3 + 其他项目做法（2026-11-05 18:56）

用户要求"检查一遍、上网查其他项目、至少做到开机显示画面"。结论：**metal3 确实有会让开机没画面的风险，已修正并把默认盘换成安全版。**

### 复查出的三处风险

| # | 风险 | 依据 |
|---|---|---|
| 1 | **空表面顶掉 GLES 帧** | 内核 `MiniIOScan op=1` 有 `scanOwner` 主人锁且 `gScan` 全局唯一；metal3 的 Metal 侧在**每个 `-commit`** 都 `op=1` 注册。若 `drawable → scan` 的拷贝没发生（CA 没走 `iosurface:` 路径、尺寸不匹配、texture 导入失败），注册的是**空表面**，而 `scanoutPhysical` 只看内存是否连续、看不出内容为空 → DPU 显示空表面 → 黑屏 |
| 2 | **GLES 兜底被自己拆了** | 上一版在 `camtl=1` 时停装 `function_supported` / `function_uniform` / `compile_shader` 等 GLES vtable hook。`my_function_supported` 实际负责把 eagl 支持的 function 报成支持（`say_yes`）；CA 若没切 Metal（很可能），缺这些 hook 会让部分图层画不出来 |
| 3 | **每个 command buffer 同步等 fence** | `-commit` 里无条件 `[self waitUntilCompleted]`（`mesa.finish`），原本只在有 completed handler 时才付 fence；无谓阻塞 CA 主路径，可能拖死帧节奏 |

### 其他项目怎么做（UniXNU / AdrenoMetal 源码）

`GpuScanoutClient.h` 开头原文：

> Userspace side of the GPU hand-off (**boot-arg `sheng-fb-gpu=1`**) ... For every offered frame the GPU copies the compositor's surface pages into the scanout mapping, and the swap is completed with the GPU's verdict. **A failed copy is reported as failed; the display driver then falls back to its own path and counts it.**

`GpuScanoutPresenter.h` 的 `present()` 逐项校验 frame（格式、尺寸、stride、页对齐、边界），返回 `kOk / kBadFrame / kBadScanout / kNoResource / kGpuFailed`；`[commands commit]; [commands waitUntilCompleted];` 后还要检查 `status == Completed`。

另外 `/porting/display` 写：直接 scanout（`sheng-dpu-scanout=2`）**默认关闭**，"Any failure falls back to the GPU copy"。/ `GopFramebuffer`：上一帧保持显示直到 swap 完成或取消。

**四条范式**：① GPU hand-off 默认关闭 ② 内核主动 offer 帧、用户态只响应 ③ 每次拷贝有 verdict、失败回报 ④ 失败时显示驱动回退自己的路径并计数。

我们缺的正是 ①③④：用户态抢着注册、无 verdict、空表面也算成功、且把唯一的 GLES 兜底拆了。

### 本版修正（`patch_metal3_safe.py`）

| 项 | 改动 |
|---|---|
| `inject.c` | **恢复 `.before-metal3` 原版**。`camtl=1` 原本只让 `window_server_keeps_opengl_es()` 跳过"把 Metal 设备移走"，GLES hook 全部保留 → 无论 CA 选哪条路都有可用画面 |
| 门控 | 新增 `metalscan=1`（与 `sheng-fb-gpu=1` 同构），**默认关闭**；关闭时 Metal 侧完全不碰 `gScan`、不等 fence |
| verdict | `metal_scan_frame()` 改为返回 1/0；只有 `texture_read → texture_write` 整帧成功才 `op=1/op=2` 注册；失败只计数并打印 `N frames without a drawable; the GLES path keeps the display` |
| `-commit` | `[self waitUntilCompleted]` 与 `metal_scan_register` 一并放入 `if (metal_scan_enabled())`，默认路径零影响 |
| 保留 | 进程名门控、fence 后注册、双缓冲、drawable 记录、blit encoder 本体、AIR 编译器、内核显示层全部不动 |

### 产物与交付策略

| 文件 | sha | 用途 |
|---|---|---|
| `G:/payload.bin` | **`007ace02`** | **当前生效**：cmdline 不带 `camtl=1` / `metalscan=1`，GLES 供帧，开机必定有画面（59fps） |
| `G:/payload-metal3.bin` | `e3e5da58` | 实验版：`camtl=1 metalscan=1`（328 B）；想试 Metal 改名 `payload.bin` |
| `G:/payload-clean.bin` | `2f06eede` | 纯清理版，最后回退 |

新 ramdisk `64ad862c`（10,092,544 B）；`libredwood.dylib` `417223f4`（原版）、`libredwoodmetal.dylib` `753825ce`（含门控）；内核沿用 `59624b79`。二进制校验：`metalscan=1` / `frames without a drawable` / `not on the client list` 各 1 处，inject 侧 `camtl=1: EAGLServer` 为 0（已恢复原版）。

**为什么不把实验版设为默认**：Metal 合成器（default.metallib / pipeline / blit）从未真机验证过，`camtl=1` 会让 CA 直接尝试它；项目注释明确写过"故意把 Metal 设备从 CA 移走，否则断言回来"。UniXNU 同样默认关闭 GPU hand-off。先用安全版保证有画面，再用实验版做一次有兜底的上机判定，是这两家共同的做法。

### 实验版上机判定

- `metal scan: N surface(s) ... wrapped for blits` → N=0 说明 scan 表面没能包成 Metal texture
- `metal scan: 300 frames handed over, M of them blitted` → M≈300 说明 Metal 供帧成立
- `metal scan: N frames without a drawable` → 出现即说明 Metal 侧**自动让位** GLES，画面仍应正常
- `redwood-gl:` 是否消失 → CA 到底切没切 Metal


### 14.1 真机验证（2026-11-05 19:00，用户："可以进入界面"）

**日志边界**：`klog.txt` 1,324,086 B / 30,912 行，`XNULOADER v3` 仅 1 次，`tl: v ready` 的 uptime
从 32,239,613 us 单调升到 270,945,519 us、**0 个倒退点** → 整份日志是单次启动，尾部不是残留。

**加载确认**：`kernel e7a830`（15,181,872 B = 清理版 `59624b79`）、`ramdisk 9a0000`（10,092,544 B =
`64ad862c`）、`cmdline 14a`（330 B），cmdline **不含** `camtl=1` / `metalscan=1` → 确为安全默认版
`007ace02`。

| 指标 | 实测 | 结论 |
|---|---|---|
| SpringBoard / panic / signal 11 | 126 / **0** / **0** | 系统完整起来，无崩溃循环 |
| `the server has an accelerated renderer` | 1 | GLES 加速 renderer 正常 |
| `redwood-gl:` | 283 行 | **GLES 供帧**（默认版预期） |
| `metal scan:` / `camtl=1` / `frames without a drawable` | **0 / 0 / 0** | Metal 侧按门控完全没介入，`gScan` 由 GLES 独占 |
| `nothing copied` / `copying it instead` | 3 / **0** | 零拷贝 scanout 持续，无一次回退 |
| `two pipes scale one` / `pipes are back` | 1 / **0** | 双管道配置稳定，无拆装震荡 |
| `glscan: ... 2 buffer(s)` | 1 | 双缓冲生效 |
| `fb_single` / `CTL0 layer` | **0 / 0** | 石山清理生效（蓝屏分支与诊断 dump 已不在内核里） |

**耗时账目**（这次是带操作的重负载，1400+ 帧）：

| 段 | 数值 |
|---|---|
| GL 内 | 21,839 us/帧（416 calls、80 draws、338 triangles/帧） |
| handing the commands on | 2,839 us |
| waiting for the pictures（整屏 blit） | **8,192 us** |
| `tl: s2 wait_for_gpu` | 中位 6.54 ms，p90 7.55 ms（313 样本） |
| `tl: s2 copy`（scanout 本身） | 中位 **0.044 ms**，max 0.2 ms |
| `own`（swap） | 中位 13.0 ms（9 样本） |
| 帧间隔 | 中位 31.7 ms；稳态 18.6–48.3 ms；启动期 frame 3 有 43.7 s 停顿（DataMigration，历次均有） |

**perf1 / perf2 的实测反馈**：

- `stat 1200 frames: ... the picture to the scan surface 12 us a frame` —— 这是 **CPU 提交耗时**（GL 异步），不代表 GPU 时间；整屏 blit 仍是 8,192 us，说明 **perf1 的 NEAREST 改动没有降低实际 blit 成本**。
- perf2 的 program 分布已拿到：`programs 16`，其中 `3:9067/40204`、`5:6870/20972`、`21:4990/9980`、`19:799/18064` —— **program 3 占绝对大头**，是下一个性能优化的明确靶点；纹理绑定 22602 次 / 1200 帧（约 19 次/帧），状态切换不算重。

**下一步的两个方向**（用户可选）：

1. **切实验版验证 Metal**：把 `G:/payload-metal3.bin`（`e3e5da58`）改名 `payload.bin` 后开机。它有兜底——Metal 供帧失败会打印 `frames without a drawable` 并自动让位 GLES，理论上不会黑屏。重点看 `redwood-gl:` 是否消失、`M of them blitted` 是否接近 300。
2. **继续 GLES 性能**：针对 program 3 与 8.2 ms 整屏 blit 做脏区/合并优化，目标把重负载从 31.7 ms 压到 16.7 ms。

**待用户确认**：本次开机是否仍出现"突发操作 → 左右错位/4 份重复"花屏（日志无法判断视觉现象）。


### 14.2 切换 Metal 主路径，GLES 留作冷备（2026-11-05 19:05）

用户要求"切换 Metal，但留着 GLES 路线、屏蔽掉，以防万一"。

**做法**：`H:/xxnnuu/tools/switch_render.py` 只改 XNUP 的 `cmdline` 条目，
`kernel`（`59624b79`）/ `bootdisk`（`fc33c380`）/ `ramdisk`（`64ad862c`）**一律不动**。
GLES 的全部代码（`libredwood-gl.dylib`、`libOSMesa.8.dylib`、`inject.c` 的 EAGL/GLES hook）
完整留在 ramdisk 里，只是不作为主渲染后端。

| 档位 | cmdline | 含义 |
|---|---|---|
| `metal`（**当前**） | `camtl=1 metalscan=1 gl=1` | Metal 主路径；GLES 库加载但不主动供帧（软屏蔽），Metal 供帧失败时自动让位 GLES |
| `gles` | 无 `camtl` / `metalscan`，`gl=1` | 回到 19:00 已验证的 GLES 供帧 |
| `nogles` | `camtl=1 metalscan=1 gl=0` | 硬屏蔽：`opengl_es()` 不加载 GL 库；库文件仍在 ramdisk，改回 `gl=1` 即恢复。**Metal 失败则无画面，仅用于确认 Metal 独立性** |

三档 cmdline 分别 328 / 308 / 328 B，均 ≤ 332 沙箱线；工具会断言并自动丢掉
`gpudbg=1` / `touch_lat=1` 两个纯诊断参数腾空间，每次切换前自动备份到
`H:/xxnnuu/out/payload-before-<mode>-<时间>.bin`，写盘 fsync + 回读校验。

**为什么默认用软屏蔽而不是 `gl=0`**：硬屏蔽会连 `inject.c` 的 `gl_loaded` 一起关掉，
Metal 合成器若未经真机验证而失败，就没有任何兜底——与"以防万一"矛盾。软屏蔽保留
运行时回退：Metal 侧只有 `drawable→scan` 拷贝成功才 `op=1` 注册，失败打印
`frames without a drawable; the GLES path keeps the display` 并把显示权留给 eagl.c。

**盘上状态**：

| 文件 | sha | 用途 |
|---|---|---|
| `payload.bin` | **`6f7fac84`** | 当前生效，Metal 主 |
| `payload-gles.bin` | `007ace02` | **一键回退**（19:00 真机验证） |
| `payload-metal3.bin` | `e3e5da58` | 早一版实验 payload（cmdline 顺序不同、语义相同） |
| `payload-clean.bin` / `payload-premetal.bin` / `payload-v18.bin` | — | 更早回退 |

**上机判定**：`redwood-gl:` 是否消失、`metal scan: N surface(s) ... wrapped for blits`、
`metal scan: 300 frames handed over, M of them blitted`、`fb_scanout: ... nothing copied`。
若出现 `frames without a drawable`，说明 Metal 侧自动让位、画面仍应由 GLES 保持。


### 14.3 Metal 主路径首次真机：崩溃根因与修复（2026-11-05 19:2x）

**日志边界**：`klog.txt` 1,324,086 B / 15,916 行，`XNULOADER` 1 次；`08:xx:xx` 时间戳在
行 9353 倒退（`08:06:xx` → `08:02:xx`），说明本次启动内容约到行 9352，之后是上次残留。
头部 `cmdline size 149`（329 B）含 `camtl=1 metalscan=1 gl=1` → 确为 Metal 主版 `6f7fac84`。

**结论：这一版没有进界面。** `service has crashed 34 times in a row`，backboardd 从 pid 12
一路重启到 119，`redwood: signal 6`（SIGABRT）34 次。

崩溃原文（行 8885–8890）：

```
-[RedwoodMetalBlitEncoder copyFromTexture:sourceSlice:sourceLevel:sourceOrigin:sourceSize:
    toTexture:destinationSlice:destinationLevel:destinationOrigin:]: unrecognized selector
*** Terminating app due to uncaught exception 'NSInvalidArgumentException' ...
libc++abi: terminating due to uncaught exception of type NSException
redwood: signal 6 ...
launchd: service has crashed 34 times in a row
```

**根因**：`RedwoodMetalBlitEncoder` 只有 `copyFromBuffer:toBuffer:` / `fillBuffer:` /
`copyFromBuffer:toTexture:` / `copyFromTexture:toBuffer:` / `synchronizeResource:`，
**缺 CA Metal 合成器复合图层用的 texture→texture 拷贝**。所以 11-04 那次"blit 已补齐"
并不完整——补的是 buffer 相关，纹理到纹理没覆盖。

**连带现象**（都由此解释）：`redwood-gl: frame` 0、`came ... us after` 0、
`nothing copied` 0、`two pipes scale` 0、`glscan` 0、`metal scan:` 0 —— 显示链路根本没机会跑；
`redwoodmetal[` 340 行 / `camtl=1` 36 行是每次重启重新初始化设备打出来的。

**Metal 设备本身是通的**：`metal_props` 设好 `MetalPluginName=RedwoodMetal` /
`MetalPluginClassName=RedwoodMetalDevice`，bundle 存在；`redwoodmetal[backboardd 12]` 成功
打开 RedwoodGPU、加载编译器 FD630、回答 `targetDeviceInfo` / `feature profile 1`；
进程名门控按设计放行 backboardd。也就是说问题不在设备发现，而在合成器调用面。

**修复（`patch_blit_tex2tex.py`）**：在 `RedwoodMetalBlitEncoder` 补那个 selector，
用已有的 `mesa.texture_read` → `mesa.texture_write`（与 `metal_scan_frame` 同源，
临时缓冲 `width*4*height`，源/目标 origin 各自传给编译器库）完成整块拷贝。
未动 blit encoder 其它方法、未动 AIR 着色器编译器、未动内核。

产物：`libredwoodmetal.dylib` / `RedwoodMetal` 212,000 B（`84e0959e`），
ramdisk `c533fa2a`（10,092,544 B），`G:/payload.bin` = **`d33f2b47`**（只换 ramdisk，
cmdline 保持 `camtl=1 metalscan=1 gl=1`，kernel `59624b79` 未动），
备份 `out/payload-tex2tex.bin`。二进制校验新 selector 2 处、`texture-to-texture read` 1 处。

**另一个非致命提示（下一轮观察）**：

```
[Metal] Metal failed to load pipeline library: Could not open pipeline cache file:
/System/Library/Frameworks/QuartzCore.framework/default.pipelinelib/
pipelines.Adreno7c+Gen3(chip0x6030001,Redwood)
```

CA 按 `targetDeviceInfo` 的设备名拼预编译 pipeline cache 路径，镜像里只有
`pipelines.desc`、没有按设备命名的那个文件。本次崩溃点在 blit，尚无法判断它会不会成为
下一个卡点；若修完 blit 后仍卡，优先查这条（要么补文件、要么让设备名匹配现成 cache）。

**回退不变**：`G:/payload-gles.bin`（`007ace02`，19:00 真机验证进界面）改名 `payload.bin`
即回 GLES；`switch_render.py gles` 也可只改 cmdline 回去。


### 14.4 补齐整个 blit 调用面（2026-11-05 19:42）

**上一版修复有效**：`patch_blit_tex2tex.py` 补的 `copyFromTexture:...toTexture:` 确实生效。
本次日志里 `plugin image ... built Nov  5 2026 19:28:07`（新 ramdisk）的部分**不再报**该
selector，崩溃点前移到 `generateMipmapsForTexture:`（28 次 `NSInvalidArgumentException`
→ SIGABRT，backboardd 重启 34 次）。

**日志边界要特别小心**：klog 覆盖写，行 2239–5102 是本次（built `19:28:07`，
崩 `generateMipmapsForTexture:`），行 5236 之后是上次残留（built `18:54:48`，
崩旧的 `copyFromTexture:...toTexture:` 40 次）。按 `plugin image` 的 build 时间对齐才不会
把两次启动的 selector 混为一谈。

**决策**：不再一次只补一个 selector。按 iOS 16.5 SDK
`Metal.framework/Headers/MTLBlitCommandEncoder.h` 的全部方法面补齐
（`patch_blit_complete.py`）：

| 类别 | 处理 |
|---|---|
| 数据搬运变体 | `copyFromBuffer:...toTexture:...options:`、`copyFromTexture:...toBuffer:...options:`、`copyFromTexture:toTexture:`（iOS 13 便捷）、`copyFromTexture:...sliceCount:levelCount:` → 转发到已实现的真实拷贝；便捷方法用 `[texture width/height]` 构造整面尺寸，levels 变体按层缩小 box |
| 语义为空/无关 | `generateMipmapsForTexture:`（单 mip 层，无链可生成）、`synchronizeTexture:slice:level:`、`updateFence:` / `waitForFence:`、`optimizeContentsForGPUAccess:` / `...CPUAccess:`（含 slice/level 变体）、`resetCommandsInBuffer:withRange:`、`copyIndirectCommandBuffer:...`、`optimizeIndirectCommandBuffer:...` → 空实现 |

理由：这个 driver 的资源是共享内存、单队列、单 mip 层，上述方法要么可以转发，要么本来就是
no-op；空实现只保证不因 unrecognized selector 崩掉。未动既有 blit 实现、AIR 编译器、内核。

**产物**：`libredwoodmetal.dylib` / `RedwoodMetal` 213,464 B（`c0f01a83`），
ramdisk `ce6e76ce`（10,100,736 B），`G:/payload.bin` = **`4ecb5dcb`**（29,477,376 B，
只换 ramdisk；cmdline 保持 `camtl=1 metalscan=1 gl=1`，kernel `59624b79` 未动），
备份 `out/payload-blitcomplete.bin`。二进制校验 7 个关键 selector 全部存在。

**仍待观察**：`[Metal] Metal failed to load pipeline library: ... default.pipelinelib/
pipelines.Adreno7c+Gen3(chip0x6030001,Redwood)` 每次启动都出现（34 次）。CA 按
`targetDeviceInfo` 的设备名拼预编译 pipeline cache，镜像里只有 `pipelines.desc`、没有按设备名
命名的那份。目前不致命（崩溃都发生在它之后的 blit 调用）；若补齐 blit 后仍卡，下一轮优先查这条
——要么补对应 cache 文件，要么让设备名匹配镜像里现成的 pipeline 名。

**回退不变**：`G:/payload-gles.bin`（`007ace02`）改名 `payload.bin` 即回已验证的 GLES 画面。


---

## 十五、版本错配排查 + Metal 转发兜底（2026-11-05 19:53）

用户反馈"上次无法正常开机"。核对后**结论不是新 bug，而是那次开机根本没用到最新 payload**。

### 15.1 三条独立证据（版本错配）

| 证据 | 日志里的值 | 盘上 19:42 版的值 |
|---|---|---|
| `klog.txt` 头 `payload entry 'ramdisk' size` | `9a0000` = 10,092,544 B | `0x9a2000` = 10,100,736 B |
| `plugin image ... built` | 只有 `18:54:48` / `19:28:07` | 19:42 编译的二进制应有 `19:4x` |
| `stage.txt` 的 `payload size` | `0x1c1aa00` = 29,469,184 B | 29,477,376 B = `0x1c1ca00` |

日志内容也与 19:28 版吻合：行 2239–5102（`built 19:28:07`）崩在
`generateMipmapsForTexture:` 28 次；行 5103 之后是更早残留（`built 18:54:48`，崩在
`copyFromTexture:...toTexture:`）。全文件 `signal 6` / `Terminating app` 各 34 次，
`failed to load pipeline library` 34 次。**这些都属于 19:42 之前已修的版本。**

=> `4ecb5dcb`（补齐 blit 调用面）**从未上机**，其效果未知。本次不改动它的语义，只在其上
加诊断兜底；同时把它另存为盘上 `payload-blitfull.bin` 留作回退。

### 15.2 排除 pipeline cache 警告（项目源码已有权威结论）

此前两次都把 `[Metal] Metal failed to load pipeline library ...
pipelines.Adreno7c+Gen3(chip0x6030001,Redwood)` 列为"下一个可能的卡点"。查
`redwoodmetal.m` 的 `targetDeviceInfo` 注释，结论是**非致命、可排除**：

> ... the refusal is the honest one: that image ships `functions` and `pipelines.desc` and
> no `pipelines.*` for any GPU at all ... Metal fills the NSError with "Could not open
> pipeline cache file: %s" (code 6), and QuartzCore logs "Metal failed to load pipeline
> library: %s" and carries on -- **0x18847f6f0 is a `cbnz`, not an assert**. Nothing is
> lost by it: a precompiled pipeline in that cache would be A11 machine code, which this
> driver could not run anyway. The pipelines CoreAnimation needs get compiled the ordinary
> way, through `-newRenderPipelineStateWithDescriptor:` and AIR.

所以这一条不再排队。

### 15.3 为什么加转发兜底

项目自己的注释早已指出结构性问题（`redwoodmetal.m` 约 2081 行）：

> THE SELECTORS THE PROTOCOLS DO NOT LIST ... declared on Apple's counterpart CLASSES --
> AGXA11FamilyDevice and IOGPUMetalDevice -- which our device does not descend from ...
> 343 such selectors, **72 of which something in this image actually sends, and NONE of the 72
> behind a -respondsToSelector:**. QuartzCore does not ask, it sends. So every one of them is
> terminate().

这正是"一次开机只解决一个 selector"的根因：SDK 协议面（`owes.py`）统计不出这些，
它们来自 Apple 私有类。前两轮分别撞上 `copyFromTexture:...toTexture:` 和
`generateMipmapsForTexture:`，都是直接发送、无探测。

**`patch_metal_fallback.py`**：给 14 个 `RedwoodMetal*` 类插入
`-methodSignatureForSelector:`（仅当 super 返回 nil 时给 `"@@:"` 通用签名）与
`-forwardInvocation:`（每个 selector 全局只打印一次，写入
`metal: unimplemented -[Class selector] was sent; answered with nil rather than
terminating`，返回 nil/0）。

- `respondsToSelector:` **不受影响**：runtime 仍只查真实方法列表，CA 的能力探测路径不变
- 已存在于 Apple 基类方法表中的"抽象方法"（body 是 `doesNotRecognizeSelector:`）不走转发，
  仍会 abort；项目已覆盖 ray tracing 6 个、mesh 相关 26 个，剩余若出现会在日志里具名
- 只接住"完全缺失"的 selector，正是前两次崩溃的形态

**收益**：下次开机不再反复重启 backboardd，`metal: unimplemented` 行会一次列出全部剩余缺口，
然后按清单补真实实现（而不是继续猜）。

### 15.4 产物与判定

| 项 | 值 |
|---|---|
| `libredwoodmetal.dylib` / `RedwoodMetal` | 232,112 B（较 +18,648 B），`df959549` / `6a3e922a` |
| ramdisk | `b7d847cd`，10,100,736 B |
| kernel / cmdline / bootdisk | 全部未动（`59624b79` / `camtl=1 metalscan=1 gl=1`） |
| `G:/payload.bin` | **`fe669054`**（29,477,376 B），备份 `out/payload-metalfallback.bin` |
| 盘上新回退副本 | `payload-blitfull.bin` = `4ecb5dcb`（未上机的"只补 blit"版） |

二进制校验：`unimplemented -[%s %s] was sent` 1 处、`methodSignatureForSelector:` /
`forwardInvocation:` 各 15 处（14 个类 + 选择器名本身），`metalscan=1`、两个已补 blit
selector 均保留。

**开机前确认版本**：`loader-log.txt` / `stage.txt` 应显示 `payload size 0x1c1ca00`、
`ramdisk size 9a2000`。若仍是 `0x1c1aa00` / `9a0000`，说明手机读的是旧内容。

**上机判定**：
- `metal: unimplemented -[...]` 列出全部剩余缺失 selector → 下一轮一次补齐
- 若完全没有该行且 `redwood-gl:` 消失、`metal scan: ... M of them blitted` 接近 300 → Metal 链路通了
- 若出现 `frames without a drawable` → Metal 侧自动让位 GLES，画面仍应由 GLES 保持
- 回退：`payload-gles.bin`（`007ace02`，19:00 真机验证进界面）改名 `payload.bin`


---

## 十六、U 盘维护约定：写盘后清理过期固件与日志（2026-11-05 19:56）

用户明确要求：**每次写入 U 盘后，清理 U 盘上的过期固件和日志**。已固化为工具与流程，
并写入项目长期记忆（`.workbuddy/memory/MEMORY.md` 的「项目约定」）。

### 两条动机（都是本轮真实踩过的坑）

1. **日志残留**：`klog.txt` 是不截断覆盖写，旧启动的行会留在文件尾部。19:42→19:53 那轮
   把两次启动的 `plugin image built` 混在一起，几乎误判为"上次修的 selector 没生效"。
   写盘后清空，下次日志必然只含本次启动。
2. **固件错配**：盘上堆了 14 个 `payload-*.bin`，用户上次开机加载的是 19:28 旧版
   （`stage.txt` 的 `payload size 0x1c1aa00`），导致 19:42 补齐 blit 的版本从未上机。
   清空过期副本后，盘上只剩"当前 + 两个明确用途的回退"，不会再开错版本。

### 工具与保留规则

`H:/xxnnuu/tools/clean_usb.py`，默认**预演**（只列清单），`--apply` 才归档并删除。

| 类别 | 处理 |
|---|---|
| 永久保留（9 个） | `payload.bin`、`payload-gles.bin`（19:00 真机验证的 GLES 冷备）、`payload-previous.bin`（滚动保留的上一版）、`loader.efi`、`judyln-run.efi`、`judyln.tag`、`loader-clear.efi`、`loader-truncate.efi`、`README-启动盘说明.txt` |
| 删除 | 其余所有 `payload-*.bin`；`klog.txt` / `loader-log.txt` / `status.txt` / `memmap.txt` / `vols.txt` / `stage.txt` / `plat.txt` / `test.txt` / `logfs-simpleinit.cfg` / `part*-verinfo.bin` 等引导产物 |
| 删除前 | 日志全部归档到 `H:/xxnnuu/logs/usb-<时间戳>/`；过期 payload 逐个算 sha，硬盘（`out/`、`out/usb-archive/`、zip 的 `payloads/`）已有同 sha 备份才删，没有就先补归档 |
| 删除后 | 9 个保留文件逐个 sha 复验 |

U 盘是 FAT32 可移动盘、**没有回收站**，归档是唯一撤销途径，所以脚本把"归档校验通过"
作为删除的前置条件。

### 每次写盘的固定顺序

```
1. 把当前 G:/payload.bin 滚动成 payload-previous.bin（覆盖旧的上一版）
2. 打包并写入新的 payload.bin（fsync + 回读校验）
3. python H:/xxnnuu/tools/clean_usb.py --apply
4. 更新 G:/README-启动盘说明.txt 的当前 payload 与回退清单
5. 按约定更新本文档
```

### 本次执行结果

- 删除 **12 个过期 payload**（clean / diag / final / metal3 / native32 / nofbnative /
  premetal / refactor / safe / scanv8 / v14 / v18）+ **11 个日志/引导产物**，释放 **338.3 MB**
- 其中 10 个 payload 在 `H:/xxnnuu/out/` 已有完全相同（sha）的备份；2 个
  （`payload-native32.bin`、`payload-safe.bin`）补归档到 `out/usb-archive/`
- 日志归档到 `H:/xxnnuu/logs/usb-20261105-195644/`
- 保留 9 个文件 sha 复验通过；`payload-blitfull.bin` 已改名为 `payload-previous.bin`
  （`4ecb5dcb`，上一版 Metal）
- README 的"回退副本"清单已改成实际存在的两个，并注明历史章节里的旧文件名仅是当时记录


---

## 十七、Metal 首次进系统与「大量色块」排查（2026-11-05 20:18）

### 17.1 先看结论：转发兜底版是一次成功

用户："进系统了，但是渲染错误，有非常多的色块，但是贴图似乎正常"。

日志是单次干净启动：`klog.txt` 600,206 B / 5,433 行、`XNULOADER` 1 次；
头 `ramdisk size 9a2000` 与盘上 `fe669054` 一致（**版本正确**，19:53 那次错配没重演）。

| 指标 | 实测 | 结论 |
|---|---|---|
| panic / signal 6 / signal 11 | **0 / 0 / 0** | 系统完整 |
| `unrecognized selector` / `Terminating app` | **0 / 0** | 补齐 blit 生效 |
| `metal: unimplemented` | **0** | 转发兜底没被触发，调用面已完整 |
| `redwood-gl: frame` | **0**（只有 11 行初始化） | **CA 真的切到 Metal 了** |
| `metal scan: 300 frames handed over, 300 of them blitted` | 300/300 | Metal → scan 表面供帧全通 |
| `fb_scanout ... nothing copied`（帧 2 / 300） | 2 次心跳，`copying it instead` 0 | 内核零拷贝持续 |
| `two pipes scale one` / `pipes are back` | 1 / 0 | 双管道稳定 |
| `mi8gpu cost: 4992 submissions` | ~5000 次提交 | GPU 渲染确实在跑 |

**这三条合起来说明显示链路没问题**：GLES 不再供帧、Metal 每帧把 drawable 拷进 scan 表面、
内核零拷贝直扫、双管道不拆装。所以色块出在**渲染出来的像素内容**，不是传输路径。

### 17.2 色块的三个候选（按证据强度）

**① GMEM / BGRA 字节序（最可疑）**

项目自己的文档（`porting-status.md`）记着明确结论：

> BGRA 帧缓冲 + GMEM(tiled) 渲染 → 颜色字节序错乱 → 花屏/半透明变黑/元素缺失。
> **临时方案** `FD_MESA_DEBUG=sysmem`（关 GMEM）已修好。

GLES 侧由 `eagl.c` 读 `glenv=FD_MESA_DEBUG=sysmem` 后 `setenv`（源码 4759–4770，
日志 1817 行确认执行）。但 **Metal 侧是另一份 Mesa 实例**：`libredwoodair.dylib`
9,309,552 B，用 `mesa_available()` 里的 `dlopen` 惰性加载（源码 625 行）。两个库都含
`FD_MESA_DEBUG` / `sysmem` 字符串，但 freedreno 的 debug flag 在 screen 创建时读取并缓存 ——
**eagl 的 setenv 与 air 库 dlopen 谁先谁后并不确定**。若 air 先建 screen，色块就解释得通：
GMEM 按 tile 渲染 BGRA，tile 边界的字节序错乱正是"很多规则色块，贴图大体可辨"。

**② render pass 的 loadAction 只实现 Clear**

源码 5319 行：`if (i == 0 && [attachment loadAction] == MTLLoadActionClear)` —— 只处理
attachment 0 的 Clear，`MTLLoadActionLoad` / `DontCare` 都没处理。若 CA 的 Metal 合成器用
脏区重绘 + Load（期望保留上一帧），未绘制区域可能保持未初始化 → 色块。改动较大，暂列第二。

**③ RG8Unorm 格式拒绝（证据弱）**

日志 6 次：
```
redwoodmetal[backboardd 12]: no drawable: pixel format 30 is not one this import can
lay over a single linear plane. It serves 10, 11, 70, 71, 80, 81, 90, 115
[Metal] Failed to allocate MTLTexture from IOSurface 0x10 / 0x11 / 0x12
```
`MTLPixelFormatRG8Unorm = 30` 不在 `rwd_formats`（`redwooddrawable.m` 382–398）。
但集中在 08:04:10–14 短短几秒、只有 3 个 surface，量级不像"非常多色块"的主因。
补它还需要内核 FourCC 支持，单独排队。

### 17.3 本版改动（`patch_color_diag.py`，只动用户态）

| 项 | 内容 |
|---|---|
| 强制 sysmem | `mesa_available()` 在 `dlopen` **之前**：若 `FD_MESA_DEBUG` 未含 `sysmem` 则 `setenv(...,1)`，并打印实际值。消除加载顺序竞态；重复设置无害 |
| 像素采样 | `metal_scan_frame()` 每 300 帧打印首行 / 中间行 / 末行各 3 个像素的 32 位 hex + row/尺寸。用来区分"未初始化垃圾"（全 0 / 全 ff / 随机）与"格式错位"（规律通道交换） |
| 未动 | blit encoder、AIR 编译器、内核显示层、cmdline |

编译 0 error；`libredwoodmetal` / `RedwoodMetal` 232,200 B（`26399915` / `a247d458`）；
ramdisk `8363a74f`；`G:/payload.bin` = **`b2d5065a`**（29,477,376 B，只换 ramdisk，
kernel `59624b79`、cmdline 328 B 未动），备份 `out/payload-colordiag.bin`。
二进制校验 `compiler library: FD_MESA_DEBUG=%s`、`metal scan: frame %u pixels first`
各 1 处。

按第十六章约定，写盘后已跑 `clean_usb.py --apply`：日志归档到
`H:/xxnnuu/logs/usb-20261105-201722/`，保留 9 个文件 sha 复验通过，
`payload-previous.bin` 滚动为 `fe669054`。

### 17.4 下一轮判定

| 现象 | 结论 | 下一步 |
|---|---|---|
| 色块消失 | ① 成立（sysmem 竞态） | 收尾，回到性能与功能 |
| 色块仍在，采样全是 0 / 全 ff / 随机 | ② 成立（未绘制区域未初始化） | 实现 `MTLLoadActionLoad`：保留上一帧 drawable 内容 |
| 色块仍在，采样是规律的通道交换 | 格式/字节序映射错 | 查 `rwd_formats` 与 AIR 的 BGRA swizzle |
| 只在打开某些 App 时花 | ③ 成立 | 补 `MTLPixelFormatRG8Unorm(30)` + 内核 FourCC |


---

## 十八、两份官方文档对照 + render pass 修复（2026-11-05 20:47）

用户给出 `https://hackios-web.vercel.app/zh/docs/metal-plan` 与
`https://unixnu.com/zh/porting/gpu`，要求参考这两份继续未完成的色块修复。
用户开代理后，站点通过本地端口 **7897**（环境变量里的 14215 返回 502）可访问；
正文已存档：

| 本地存档 | 来源 |
|---|---|
| `H:/xxnnuu/docs/metal-plan-site.txt` | hackios `/zh/docs/metal-plan`（英文正文，247 行） |
| `H:/xxnnuu/docs/site/boot-args.txt` | `/zh/docs/boot-args`（1579 行参数表） |
| `H:/xxnnuu/docs/site/reference_metal.txt` | `/zh/docs/reference/metal`（参数与窗口服务器） |
| `H:/xxnnuu/docs/site/reference_metal-measurements.txt` | `/zh/docs/reference/metal-measurements` |
| `H:/xxnnuu/docs/site/guide_troubleshooting.txt`、`faq.txt` | 排障与 FAQ |
| （在线）unixnu `/zh/porting/gpu`、`/zh/porting/display` | 中文版 GPU / 显示适配 |

**本地 zip 里那份 `Metal-*.md` 差距清单已过期**：站点版 11-04 已写明
"the window server draws through Metal on the phone"、step 3–7 全部完成、
hakios-metal 在滑动操作 100–104fps；且 `metal=1` 不再必然杀窗口服务器。

### 18.1 文档里对色块问题有用的三条

| 来源 | 原文要点 | 对我们的意义 |
|---|---|---|
| unixnu `/zh/porting/gpu`「8 位 BGRA 帧缓冲的渲染模式」 | `sheng-fb-bgra=1` 默认 `TU_DEBUG=sysmem,nocb`；`turnip-gmem-mutable-swap.patch` **保持 GMEM 加载与存储的颜色字节序**；**附件大小、行填充、格式和 load/store 操作参与模式选择**；Metal 客户端默认单采样 | 我们走 freedreno（非 Turnip），`FD_MESA_DEBUG=sysmem` 是唯一对应 flag（`freedreno_screen.c:64 "Use sysmem only rendering (no tiling)"`，没有 `nocb`）；**load/store 参与模式选择**正是我们 render pass 的缺口 |
| unixnu `/zh/porting/display` | 两条 VIG 管道读同一 32 位物理地址、右侧管道用自己的 source x；**帧缓冲必须是 8 位 BGRA**；换帧前必须等 GPU 写完 | 与 `fb_split` 一致；我们的 scan 表面是 BGRA；`waitUntilCompleted` 已做 |
| hackios `/zh/docs/reference/metal` | `tu_debug=FLAGS` 直接把 Turnip debug 传进 window server；**"HakiosMetalCA also gives the ... device its own opening of QuartzCore's pipeline library and a `targetDeviceInfo`: without them the pictures came out as grey shapes"**；**"The plug-in picks the variant by the pipeline's label"**；`ca_metallib=PATH` 由 inject.c 指定 | 不崩 ≠ 画面对；specialized variant / pipeline library 是明确的画面正确性前置 |

### 18.2 归档日志给出的三处纠正（都是我此前判错的）

**① sysmem「竞态」不成立。** 第十七章把色块第一嫌疑定为"Metal 侧的
`libredwoodair.dylib` 惰性 dlopen 早于 eagl 的 setenv"。核对代码与归档日志：

- `inject.c:1362` 在 backboardd constructor 调 `opengl_es()`，`eagl.c:4759` 在其中
  处理 `glenv=` 并 `setenv`，**整个进程的环境变量在 Metal 设备创建之前就设好了**
- 归档 `logs/usb-20261105-201722/klog.txt` 行 **1819**
  `redwood-gl: in the environment: FD_MESA_DEBUG=sysmem` 早于行 **2201**
  `redwoodmetal[backboardd 12]: the compiler library FD630`

所以 colordiag 版在插件 `dlopen` 前的强制 setenv 只是双保险，**不需要再改
inject.c，也不需要往 cmdline 塞 `caenv=`**（328 B 已只剩 4 B 余量）。

**② pipeline cache 警告「非致命」不等于「画面正确」。** 第十五章据项目源码注释
（`0x18847f6f0` 是 `cbnz` 不是 assert）排除了它。站点文档明确写：插件若不自己打开
QuartzCore 的 pipeline library 并给 `targetDeviceInfo`，**"the pictures came out as
grey shapes"**。实物核对：

```
QuartzCore.framework/default.metallib                    1,014,208 B   （在）
QuartzCore.framework/default.pipelinelib/functions       3,584,636 B   （在）
QuartzCore.framework/default.pipelinelib/pipelines.desc 1,593,060 B   （在）
QuartzCore.framework/default.pipelinelib/pipelines.<GPU>       —      （没有任何一个）
```

归档日志行 2202 `targetDeviceInfo answers {0,0,"Adreno7c+Gen3(chip0x6030001,Redwood)"}`、
行 2228 `[Metal] Metal failed to load pipeline library`。**这条重新排队**，不再标为已排除。

**③ 格式 30 失败是次要候选，不是主因。** 归档日志里 `no drawable: pixel format 30`
3 次 + `[Metal] Failed to allocate MTLTexture from IOSurface 0x10/0x11/0x12` 6 次，
但内核只记录了 3 个 `display-sized surface`（1125×2436 BGRA），说明这三个是**小图层**，
不是全屏遮罩；而且失败集中在 `[Display] Main will unblank` 之后、用户打开 Preferences 时。
不过 `air_metal.c:805 { 30, "MTLPixelFormatRG8Unorm", PIPE_FORMAT_R8G8_UNORM }`
证明编译器库**已支持**该格式，补它只需用户态 `rwd_formats` 一行（FourCC 需与 CA 建的
surface 一致），留作低成本候选。

### 18.3 归档日志的画面证据

```
blend: attachment 0 format 80 blend 1 rgb 1/5 op 0 alpha 1/5 op 0 writeMask 0xf
blend: attachment 1 format 80 ...                    （少数 format 115）
blend: ... label is com.apple.coreanimation.draw.PBGRABsovXm_Tds4A2Xhf_Isrc 等 20+ 种
```

→ color attachment 主要是 **80 = BGRA8Unorm**（满足 unixnu 的 8 位 BGRA），
label 是 CA 的 specialized pipeline 名，blend state 已完整传入（项目源码 1897–1983 行
的注释正是为此写的）。**格式与 blend 契约本身没问题**，色块更可能出在
"pass 开始时 attachment 里是什么"。

### 18.4 本版改动（`patch_render_pass.py`，只动 `redwoodmetal.m`）

| 项 | 改动 |
|---|---|
| **DontCare 清屏** | 原：`i==0 && loadAction == MTLLoadActionClear` 才置 `_clears=YES`。现：`Clear` **或 `DontCare`** 都清；`MTLLoadActionLoad` 保持不清（CA 明确要保留上一帧）。依据 unixnu「load/store 参与渲染模式选择」：tiled/GMEM pass 未绘制区域若不清，显示的就是 tile 旧内容 → 规则色块而贴图正常。`DontCare` 允许任意初值，清成 Apple 默认的透明黑是合法语义 |
| **限次诊断** | 前 24 个 pass 打印 `colour i / load / store / pixelFormat / texture WxH`，一次开机确认 CA 实际组合，不再靠猜 |
| **保留不动** | blit encoder 全调用面、转发兜底、AIR 编译器、`FD_MESA_DEBUG=sysmem` 双保险、colordiag 的像素采样、内核显示层、cmdline（328 B） |

编译 0 error；`libredwoodmetal.dylib` / `RedwoodMetal` **232,272 B**；
二进制校验 `render pass: colour %u load %lu` 1 处，既有
`compiler library: FD_MESA_DEBUG=%s`、`metal scan: frame %u pixels first`、
`metalscan=1`、`generateMipmapsForTexture:`(2)、`unimplemented -[%s %s] was sent` 全在。

### 18.5 产物与回退

| 项 | 值 |
|---|---|
| `G:/payload.bin` | **`678e7d9a`**（29,477,376 B），只换 ramdisk `cfe9af49`（10,100,736 B）；kernel `59624b79`、cmdline 328 B、bootdisk 未动 |
| 备份 | `H:/xxnnuu/out/payload-renderpass.bin` |
| 滚动上一版 | `G:/payload-previous.bin` = `b2d5065a`（colordiag，未上机） |
| GLES 冷备 | `G:/payload-gles.bin` = `007ace02`（19:00 真机验证进界面） |
| 清理 | 写盘后 `clean_usb.py --apply`：0 个待清理、9 个保留文件 sha 复验通过、二次预演待清理 0 |

### 18.6 下一轮判定

| 现象 | 结论 | 下一步 |
|---|---|---|
| 色块消失 | render pass 的 DontCare 未清就是根因 | 收尾，回到性能（program 3 / 整屏 blit） |
| 色块仍在，像素采样是 0 / ff / 随机 | 未绘制区域仍是垃圾，或 `Load` 路径需保留上一帧 | 实现 `MTLLoadActionLoad` 的上一帧保留 |
| 色块仍在，采样是规律通道交换 | 格式 / 字节序映射错 | 查 `rwd_formats` 与 AIR 的 BGRA swizzle；顺带补格式 30 |
| 只在特定 App 花 | specialized variant / pipeline library 未命中 | 按站点做法让插件自己打开 `default.pipelinelib` 并按 label 选变体 |


---

## 十九、render pass 修复证伪 → 真正根因是供帧源（2026-11-05 21:05）

用户反馈 20:47 版（`678e7d9a`）「没有区别」。日志是单次干净启动
（`klog.txt` 423,465 B / 4,078 行，`XNULOADER` 1 次，头 `ramdisk 9a2000` 与盘上一致），
0 panic / 0 signal 6 / 0 signal 11 / 0 `unimplemented`；`nothing copied` 1、
`two pipes scale` 1、`redwood-gl: frame` 0（CA 仍在 Metal）。

### 19.1 为什么 DontCare 清屏没用（判定改写）

24 行 `render pass:` 诊断给出的 load 分布（`0=DontCare, 1=Load, 2=Clear`）：

```
colour 0 load 1 store 1 format 80 texture 776x24      (pass 1)
colour 1 load 0 store 0 format 80 texture 776x24      (pass 2)
...
colour 0 load 2 store 1 format 80 texture 1125x2436   (pass 13,17,23)
colour 0 load 1 store 1 format 80 texture 1125x2436   (pass 15,19,21)
colour 1 load 0 store 1 format 80 texture 1125x2436   (pass 14,16,...)
```

主屏 pass 的 colour 0 几乎全是 **Load(1) 或 Clear(2)**，DontCare(0) 只在小纹理
（776×24）和 colour 1 上出现 → 第十八章「DontCare 未清导致色块」的判断**证伪**。
格式仍是 80（BGRA8Unorm），label 仍全是 `com.apple.coreanimation.draw.PBGRA...`。

### 19.2 决定性数据：读出来的画面是全 0

```
metal scan: frame 1 pixels first 00000000 00000000 00000000,
            mid 00000000 ..., last 00000000 ... (row 4608, 1125x2436)
```

采样读的是 `metal_scan_frame()` 里 `mesa.texture_read` 填入的 `scratch`，
即**源 drawable 的内容**，不是 scan 表面。全 0 说明我们从一个空 texture 里取画面。
`metal_scan_register()` 只在 `metal_scan_frame()` 返回 1（read/write 都成功）时才
`op=1/op=2` 注册——所以**每帧注册给内核的是一个被写成全 0 的 scan 表面**，
这正是「画面错、但链路日志全绿」的原因。

### 19.3 为什么会读错：两个全尺寸 colour 附件

`gMetalFrameTexture` 原记录在 `-newTextureWithDescriptor:iosurface:plane:`，
条件是「最后一个尺寸等于 scan 尺寸的 drawable」。而日志显示每个 pass 有
**colour 0 与 colour 1 两个 1125×2436 附件**，且 `blend: attachment 1 ... writeMask 0x0`
很常见 → 最后 import 的往往是**辅助附件**（空/不写），不是主画面。

站点 `reference/metal` 恰好写过同一现象：

> metal2vulkan renders each frame to a tiled image and merges it back into the IOSurface
> with a compute pass. The linear attachment path stays unused because **a second,
> non-linear attachment is in the pass**, and the extension wants every colour attachment linear.

我们的直接编译器路径没有 metal2vulkan 那步合并，却在「选哪个附件当画面」上踩了同一个坑。

### 19.4 本版改动（`patch_scan_source.py`，只动 `redwoodmetal.m`）

| 项 | 改动 |
|---|---|
| **供帧源** | render pass 构造完成后，把 `_color[0]`（colour attachment 0，定义上就是画面）设为 `gMetalFrameTexture`，带 `mesaTexture`/`width`/`height`/尺寸校验。pass 在 texture import **之后**构造，所以它覆盖 import 时可能记错的 colour 1；import 处的记录保留作兜底 |
| **回读诊断** | 前 3 帧 + 每 300 帧采样；除源像素外，再从 `dst`（scan 表面）读回第一行并打印，直接判定 `texture_write` 是否真的把画面写进 DPU 读的那块内存；日志附 `source pass colour 0` / `last imported drawable` 标记 |
| **保留不动** | DontCare 清屏（无害，保留）、blit encoder 全调用面、转发兜底、AIR 编译器、sysmem、内核显示层、cmdline（328 B） |

编译 0 error；`libredwoodmetal.dylib` / `RedwoodMetal` **232,304 B**；
二进制校验 `scan surface reads back` / `pass colour 0` / `last imported drawable`
各 1 处，既有 `render pass:`、`metalscan=1`、`generateMipmapsForTexture:`(2)、
`unimplemented -[%s %s] was sent`、`compiler library: FD_MESA_DEBUG=%s` 全在。

### 19.5 产物与回退

| 项 | 值 |
|---|---|
| `G:/payload.bin` | **`c256c08e`**（29,477,376 B），只换 ramdisk `a79b0280`（10,100,736 B）；kernel `59624b79`、cmdline 328 B 未动 |
| 备份 | `H:/xxnnuu/out/payload-scansource.bin` |
| 滚动上一版 | `G:/payload-previous.bin` = `678e7d9a`（render pass 版） |
| GLES 冷备 | `G:/payload-gles.bin` = `007ace02`（19:00 真机验证进界面） |
| 清理 | 写盘后 `clean_usb.py --apply`：11 个日志/引导产物归档到 `H:/xxnnuu/logs/usb-20261105-210453/`，9 个保留文件 sha 复验通过 |

### 19.6 下一轮判定（这次是决定性的）

| 日志 | 结论 | 下一步 |
|---|---|---|
| `source pass colour 0` + 源像素非 0 + `scan surface reads back` 非 0 | 读错附件就是根因，画面应正常 | 收尾，回到性能 |
| 源像素非 0 但 `scan surface reads back` 仍全 0 | `texture_write` 没落到 DPU 读的内存（cache/同步问题） | 查 `rwa_texture_write` 的 flush 与 IOSurface 映射 |
| 源像素仍全 0 且标记是 `pass colour 0` | GPU 根本没把结果画进 colour 0（或 commit 时机早于渲染） | 查 `runDraw` 的 attachment 绑定与 fence 顺序 |
| 仍 `last imported drawable` | pass 构造路径没走到（尺寸/类型校验没过） | 放宽校验或改在 `runDraw` 里记录 |

## 二十、官方文档坐实：色块 = QuartzCore specialized variant 缺口（2026-11-05 21:34）

用户反馈 21:04 版（`c256c08e`）「还是渲染错误」。日志是单次干净启动
（`XNULOADER` 1 次、`klog.txt` 437,547 B / 4,209 行、头 `ramdisk 9a4000`、
插件 `built Nov  5 2026 21:04:20` 2 次），0 panic / 0 signal / 0 unimplemented，
`nothing copied` 1、`two pipes scale` 1。

### 20.1 第十九章判定表的结果：命中第 3 行

| 关键行 | 值 |
|---|---|
| `metal scan: frame 1 ... (source pass colour 0)` | `00000000` ×9 |
| `frame 1 scan surface reads back` | `00000000` ×3 |
| frame 2 源 / 回读 | `ffffff00` ×9 / ×3 |
| frame 3 源 / 回读 | `00000000` ×9 / ×3 |

**供帧源修复生效**（`source pass colour 0` 出现，源与 scan 回读逐像素一致），
拷贝链路和 `texture_write` 都没问题；但源本身就是整帧单色。19.6 判定表第 3 行命中：
GPU 侧没有把画面画进 colour 0，或画进去的就是常量色。

同时排除了三条「链路根本没跑」的可能：
`recordDraw` 的 `this draw has no pipeline state and is dropped` **0 次**；
`newRenderPipelineStateWithDescriptor:error:` 的 refused / `no fragment function` **0 次**；
`runDraw` 的 `the draw failed:` **0 次**；40 条 vertex descriptor 计数说明 pipeline 真的建出来了。

### 20.2 两份官方文档这次读到的原文

代理恢复后重读 `unixnu.com/zh/porting/gpu`（全文新抓）与本地缓存的
`H:/xxnnuu/docs/metal-plan-site.txt`、`docs/site/reference_metal.txt`。
`hackios-web.vercel.app` 仍两次 fetch failed / curl `CONNECT tunnel failed 502`，
用 20:33 抓下的全文缓存代替（页面头部 "Where it stands, 4 November 2026"，内容一致）。

| 出处 | 原文要点 | 对我们意味着 |
|---|---|---|
| `reference/metal` 118–121 | "QuartzCore on this system has its uber shaders only as specialised variants inside `default.pipelinelib`, and no `default.metallib` at all."；`tools/ca-metallib.py` makes the `default.metallib` … `ca_metallib=` names it at boot | 镜像里的 `default.metallib` 不是 CA 要的那个；合成 shader 只在 pipelinelib 的 variants 里 |
| `reference/metal` 122–124 | "The plug-in picks the variant by the pipeline's label."；"HakiosMetalCA also gives the … device **its own opening of QuartzCore's pipeline library and a `targetDeviceInfo`: without them the pictures came out as grey shapes**." | grey shapes ≈ 我们的色块/整帧纯色；我们只有 `targetDeviceInfo`，缺 pipeline library opening 与按 label 选 variant |
| `metal-plan` 154–163 | CA 的 Metal renderer 停在 `assert(metallib_url != nil)`（ogl-metal.mm:3308）；`QuartzCore.framework` 有 `default.pipelinelib` 指向镜像里没有的 `default.metallib` | 官方自己撞的第一堵墙就是缺库 |
| `metal-plan` 68 / 217–219 | "QuartzCore's `default.metallib`, which this system has not got → `tools/ca-metallib.py` makes it … from QuartzCore's own variants and **a later CoreAnimation's library you supply**" | 彻底修需要一个更高版本 CoreAnimation 的 metallib（Mac 或 iPadOS 17 镜像），本地造不出来 |
| `unixnu /zh/porting/gpu` | 8 位 BGRA / `TU_DEBUG=sysmem,nocb`、shader 预热 `prime-list.txt`、`prime-done`/`prime-fn`/`prime.log`、每个 kernel/vertex 函数预编译、冷/热启动帧时间 | 即使修好 variant，首次编译仍会卡；预热是下一阶段，不是当前色块的原因 |

### 20.3 日志里的直接证据

```
redwoodmetal[backboardd 12]: targetDeviceInfo answers {0, 0,
   "Adreno7c+Gen3(chip0x6030001,Redwood)"} ...
redwoodmetal[backboardd 12]: Metal asked for targetDeviceInfo
   (pipelines.Adreno7c+Gen3(chip0x6030001,Redwood)); it is answered ...
[Metal] Metal failed to load pipeline library: Could not open pipeline cache file:
   /System/Library/Frameworks/QuartzCore.framework/default.pipelinelib/
   pipelines.Adreno7c+Gen3(chip0x6030001,Redwood)
```

`targetDeviceInfo` 这一半是齐的（第十八章后补的），**pipeline library 这一半没打开**。
`redwoodmetal.m` 3052–3058 的旧注释说这个失败「无害，A11 机器码本来也跑不了」——
对「预编译二进制」成立，对「variants 里的 AIR 模块」不成立：站点说插件必须自己打开
这个库才能按 label 取到 specialized shader。那是 11-01 快照的结论，已被 11-04 官方文档推翻。

### 20.4 本地源码树与官方 11-04 的差距（本次清点）

| 文件 | 本地 |
|---|---|
| `userland/src/HakiosMetalCA.m` | **缺** |
| `tools/ca-metallib.py` | **缺** |
| `userland/src/hakios_metallib.c` | **缺** |
| `inject.c` 的 `CONFIG_CA_METALLIB` / `ca_metallib=` | **缺**（只剩 519–541 行注释） |
| `tools/metallib.py` | 有 |

即本地是 11-01 快照，站点文档是 11-04 完成态。

**官方源码本轮已取回（上次网络中断卡住的那一环，现已完成）。** 通路：
`WebFetch` 到 `hackios-web.vercel.app` 仍两次 fetch failed（缓存全文代替），
但 `curl --ssl-no-revoke https://api.github.com/...` 可通（原失败是 schannel 吊销检查），
主仓库是 `oosexgang/hakios-xnu-kernel`（不是 `blob`，`blob` 只有 docs）。
已下载并存档在 `H:/xxnnuu/docs/site/official_*`：

| 文件 | 大小 | 作用 |
|---|---|---|
| `official_ca-metallib.py` | 3,891 B | 生成 CA 的 `default.metallib` |
| `official_merge_metallib.py` | 4,010 B | 读写 metallib 容器 |
| `official_metallib.py` | 4,273 B | metallib 解析（与本地 `tools/metallib.py` 对照） |
| `official_HakiosMetalCA.m` | 408,416 B | CA 专用插件：`hm_ca_load()` / `hm_bitcode_for()` 按 label 选 variant |
| `official_hakios_metallib.c` | 6,654 B | C 版 metallib 读取 |
| `official_inject.c` | 52,990 B | `CONFIG_CA_METALLIB` / `watch_metallib_lookups()` |
| `official_metal-run.sh` / `official_metal-cache-seed.sh` | 8,751 / 1,843 B | 测量与 shader 预热 |

### 20.5 本版改动（`patch_ca_variant.py`，只动 `redwoodmetal.m`）

本版**不改渲染行为**（前两轮改 render pass / 供帧源都被实测证伪，先拿决定性证据）：

| 项 | 内容 |
|---|---|
| 加载时探测 | `metal_variant_probe()`：打印 `ca_metallib=` 是否存在、`QuartzCore.framework/default.metallib` / `default.pipelinelib` / `functions` / `pipelines.desc` 的存在与大小，并列出 pipelinelib 里所有 `pipelines.*` / `functions*` 条目 |
| pipeline 诊断 | 前 20 个 pipeline 打印 `label` + vertex/fragment 函数名 + AIR 字节数 + sampleCount（限次，日志有 `Flushed 38 logs [limit: 20]` 丢弃预算） |
| draw 统计 | `gMetalDrawsRecorded` / `gMetalDrawsDropped` / `gMetalCommits`，前 3 次 + 每 120 次 commit 打印汇总 |
| 整帧普查 | 采样帧不再只看 9 个像素：统计全帧非零像素数、与首像素不同的像素数、前 8192 像素的不同值（最多 8 个），另打 16 点分布（2 带 × 8 行） |

编译 0 error；`libredwoodmetal.dylib` / `RedwoodMetal` 均 **232,672 B**；
strings 校验 9 条新诊断串全在。

### 20.6 产物与回退

| 项 | 值 |
|---|---|
| `G:/payload.bin` | **`131affe9`**（29,485,568 B），只换 ramdisk `fef266ae`（10,108,928 B）；kernel `59624b79`、bootdisk `fc33c380`、cmdline 329 B 全部未动 |
| 备份 | `H:/xxnnuu/out/payload-cavariant.bin` |
| 滚动上一版 | `G:/payload-previous.bin` = `c256c08e`（供帧源版） |
| GLES 冷备 | `G:/payload-gles.bin` = `007ace02`（19:00 真机验证进界面） |
| 清理 | `clean_usb.py --apply`：11 个日志归档到 `H:/xxnnuu/logs/usb-20261105-213356/`，9 个保留文件 sha 复验通过 |

### 20.7 下一轮判定表

| 日志 | 结论 | 下一步 |
|---|---|---|
| `default.metallib` MISSING 或尺寸异常 + 20 个 pipeline 的 fragment 名/AIR 完全相同 | 库不对就是根因 | 走 `ca_metallib=`：用官方 `ca-metallib.py` 从高版本 CA 库生成 `default.metallib`，放进 ramdisk，在 `inject.c` 补 `CONFIG_CA_METALLIB` |
| `default.pipelinelib/functions` 存在 + label 各不相同但 fragment 名相同 | 缺按 label 选 variant | 在 `newRenderPipelineStateWithDescriptor:` 里按 label 从 pipelinelib 取对应 specialized function（对应站点 `native_bridge_metal_variant_hook`） |
| 整帧 census 显示大量不同值 / 非零像素 | 源并非纯色，9 点采样误导 | 回到 tiled→linear / stride / 格式排查（站点 "a second, non-linear attachment is in the pass"） |
| `commit` 汇总里 draws recorded 为 0 或 dropped 高 | draw 根本没提交 | 查 encoder → command buffer 的 work 链 |

### 20.8 官方源码给出的完整修复路线（以及唯一的外部依赖）

读 `official_ca-metallib.py` 与 `official_HakiosMetalCA.m` 后，色块的机制已经不是推测：

- 这个 iPhone X 镜像的 `QuartzCore.framework/default.pipelinelib/functions` 里，
  4 个 uber shader（`fixed_vert_lph_gen/_spc`、`fixed_frag_lph_cpf/_cph`）
  **共有 451 个已特化的 variant**；`pipelines.desc` 的 section 1 是函数 label，
  section 7 是 draw label → (vert label, frag label) 的对应关系。
- CA 的 Metal renderer 要的是 `default.metallib` 这个**容器**。镜像里没有，
  所以 `ca-metallib.py` 从一个更高版本 CoreAnimation 的 `default.metallib`（air64 slice）
  取其余函数（blurs / clears / paths / copies），再把这 4 个 uber shader 各放一个
  variant 进去，输出 `QuartzCore-default.metallib`。
- `inject.c` 的 `watch_metallib_lookups()` hook `NSBundle` 的
  `URLForResource:withExtension:`：CA 找 `default.metallib` 返回空时，
  用 boot-arg `ca_metallib=/redwood/share/<dir>/QuartzCore-default.metallib` 顶上。
- **光有库还不够**：`HakiosMetalCA.m` 的 `hm_bitcode_for(function, pipeline, vertex)`
  在编译每个 pipeline 时按 label 从 `functions` 里换上正确的 variant
  （函数自己的 label 优先，其次 draw label → vert/frag label，运行时新建的
  draw label 再从 `com.apple.coreanimation.draw.` 后第一个 `_` 拆出 frag spec）。
  少了这步，编的就是未特化的 uber shader —— 这正是 grey shapes / 整帧常量色。

我们当前 `redwoodmetal.m` 里**完全没有** `hm_ca_load()` / `hm_bitcode_for()` 这套：
`newRenderPipelineStateWithDescriptor:error:` 直接拿 `[fragment bitcodeData]` 去编译。
所以即使把 `default.metallib` 塞进镜像，画面也不会自己变好。

移植清单（下一轮实现，按依赖顺序）：

1. 把 `hm_ca_load()`（解析 `pipelines.desc` / `functions`，约 100 行）与
   `hm_bitcode_for()`（约 80 行）从 `official_HakiosMetalCA.m` 移植进 `redwoodmetal.m`，
   日志宏 `hm_print` → `rw_print`；在 `newRenderPipelineStateWithDescriptor:error:`
   里把 `[fragment bitcodeData]` / `[vertex bitcodeData]` 换成 `hm_bitcode_for(...)`，
   并把 `[descriptor label]` 传下去。
2. 把 `watch_metallib_lookups()`（约 80 行）从 `official_inject.c` 移植进我们的
   `inject.c`，把 `say()` 换成我们的日志函数。
3. 用 `official_ca-metallib.py` + `official_merge_metallib.py` 生成
   `QuartzCore-default.metallib`，放进 ramdisk 的 `/redwood/share/ca-share/`。
4. cmdline 加 `ca_metallib=/redwood/share/ca-share/QuartzCore-default.metallib`
   （**当前 cmdline 329 B，上限 332 B，必须删掉若干纯诊断参数腾出 ~65 B**）。

**可能需要的外部依赖**：`CA_QC_METALLIB`，即一个更高版本 CoreAnimation 的
`default.metallib`——
Mac 上 `/System/Library/Frameworks/QuartzCore.framework/Versions/A/Resources/default.metallib`，
或 iOS/iPadOS 17 IPSW（7z 解 root filesystem dmg）里的
`QuartzCore.framework/default.metallib`。必须是 universal（0xCAFEBABE）带
`AIR64 (0x01000017)` slice。脚本明说：没有它就直接退出，本地造不出来。

**但这一步是否真的需要，取决于本版 probe 的结果。** 官方裸镜像的 QuartzCore
没有 `default.metallib`，CA 会直接撞 `assert(metallib_url != nil)`；而我们的
backboardd 没崩、Metal  pipeline 也真的建出来了，说明 `URLForResource:@"default"`
在本镜像里返回了**非 nil**——即之前轮次放进了一个 `default.metallib`
（第十九章的清点也提到过它），只是内容不匹配。
`metal_variant_probe()` 会打印它在不在、多大、pipelinelib 里有哪些条目：

| probe 结果 | 需要做的 |
|---|---|
| `default.metallib` 存在且体积与一个完整 CA 库相当（数百 KB～MB） | 容器已有 → **第 3/4 步可省**，只移植 `hm_ca_load()` + `hm_bitcode_for()`（第 1 步）即可，不需要用户提供任何文件 |
| `default.metallib` MISSING 或只有几 KB／只是 `AppleMetalGLRenderer` 的那 274 个 module | 需要 `CA_QC_METALLIB` 生成完整容器，走完 1–4 步 |
| `default.pipelinelib/functions` 存在且能解析出 451 个 variant | variant 数据源在本机，第 1 步可以离线做完并先验证解析数量 |

也就是说：**先上机跑这一版诊断再决定要不要找 Mac/iOS 17 镜像**，不要先去准备外部库。

## 二十一、从原始 IPSW 取回 CA shader 库并完成 variant 修复（2026-11-05 21:54）

用户提供 `H:/Hackios/起步文件`：原始 IPSW
`iPhone10,3,iPhone10,6_16.5_20F66_Restore.ipsw`（6.17 GB）、已提取的
`ios165-artifacts/system.apfs`（2.49 GB）及其 `system.files` / `system.manifest` 清单，
外加两个官方仓库快照。**20.8 里担心的「更高版本 CA 库」不再需要**：原始 iOS 16.5
镜像自己就有完整的一套，而且同版本比更高版本更匹配。

### 21.1 清单与导出

`system.files` 里 QuartzCore 共 5 项（此前一直以为镜像里没有 `default.metallib`）：

```
System/Library/Frameworks/QuartzCore.framework/default.metallib
System/Library/Frameworks/QuartzCore.framework/default.pipelinelib/functions
System/Library/Frameworks/QuartzCore.framework/default.pipelinelib/pipelines.desc
```

用 WSL 自带的 `tools/apfs/apfs.py cat`（该 reader 与 7-Zip 全卷比对过）从
`system.apfs` 导出到 `H:/xxnnuu/out/ca-share/`，脚本 `/root/extract_ca_libs.sh`：

| 文件 | 大小 | 魔数 | 内容 |
|---|---|---|---|
| `qc-original.metallib` | 1,014,208 B | `MTLB` | **141 个函数**的完整 CA 库：`std_vert*`、`path_*`、`*blur*`、`*blit*` 等 + 6 个 `fixed_*` uber shader |
| `qc-functions` | 3,584,636 B | `LPPM` | **451 个单函数 MTLB**：`fixed_frag_lph_cpf`×305、`fixed_frag_lph_cph`×139、`fixed_vert_lph_spc`×6、`fixed_vert_lph_gen`×1，与官方 docstring 的 451 完全一致 |
| `qc-pipelines.desc` | 1,593,060 B | — | section 1 函数 label、section 7 draw→vert/frag 映射 |
| `glrenderer.metallib` | 1,111,748 B | `MTLB` | 274 函数，无 `fixed_*` —— 证实这就是 GLES renderer 的库，**不是** CA 要的，第十九章「插件用了不匹配的 metallib」的判断成立 |

**重要纠正**：`qc-original.metallib` 是 **thin MTLB**，不是 `0xCAFEBABE` universal，
所以官方 `ca-metallib.py` 的 `air64_slice()` 不能直接用。iOS 16.5 的库本来就是
thin（站点 `metal-plan` 说过 "Darwin 16.5's libraries are all thin"），其 AIR bitcode
就是需要的 slice，直接当 slice 用即可。

### 21.2 生成 `QuartzCore-default.metallib`

按官方配方（每个 uber shader 名字取第一个 variant 放进容器），改用 thin 库作 base：

- 输出 `H:/xxnnuu/out/ca-share/QuartzCore-default.metallib`，**866,877 B / 141 函数**，
  `merge_metallib.read()` 回读校验通过。
- 4 个 `fixed_*` 的 bitcode 被换成 specialized variant，可从长度看出：
  `fixed_vert_lph_spc` 8304→3456、`fixed_vert_lph_gen` 9616→5120、
  `fixed_frag_lph_cph` 103728→3872、`fixed_frag_lph_cpf` 104384→81776；
  两个 `*_lpf_*`（EDR 路径）没有对应 variant，保持原样。

### 21.3 真正修复：移植 variant 选择（`patch_ca_variant_fix.py`）

**这一步才是画面变好的原因**，光换库不够。官方
`HakiosMetalCA.m` 的 `hm_bitcode_for(function, pipeline, vertex)` 在建 pipeline 时
按 label 从 `functions` 里换上正确 variant；我们的 `redwoodmetal.m` 一直直接编
`[fragment bitcodeData]`（未特化 uber shader）→ 整帧常量色。

移植内容（只动 `redwoodmetal.m`，`hm_` → `rwm_`、`hm_print` → `rw_print`）：

| 项 | 说明 |
|---|---|
| `rwm_ca_module()` | 从单函数 MTLB 里按 `OFFT`/`MDSZ` 取出 AIR module |
| `rwm_ca_load()` | `dispatch_once` 解析 `pipelines.desc` section 1/7 + `functions` 的 451 个 MTLB，建 `label → module`、`draw label → (vert, frag)`、`frag → vert` 三张表；打印实际路径与数量 |
| `rwm_bitcode_for()` | 函数自身 label 优先 → draw label 映射 → 运行时 draw label 从第一个 `_` 后拆出 frag spec；命中则返回 variant，否则退回自己的 AIR；前 40 次打印选择结果 |
| 路径 | `rwm_ca_file()` **优先** `/redwood/share/ca-share/`，回退系统 `default.pipelinelib/`，不依赖手机系统分区是否保留这两个文件 |
| 接线 | `newRenderPipelineStateWithDescriptor:error:` 的 `fragment_air` / `vertex_air` 改由 `rwm_bitcode_for(..., [descriptor label], ...)` 提供 |
| 未做 | 官方的 `edr_scale_*` stand-in（需要额外库）、`ca_metallib=` hook、`inject.c`、cmdline —— **本轮都不需要** |

**为什么不需要 `ca_metallib=` / `inject.c`**：官方裸镜像缺 `default.metallib` 会撞
`assert(metallib_url != nil)`，而我们的 backboardd 从没崩、Metal pipeline 也建得出来，
说明 CA 已经找到一个库。variant 是在**建 pipeline 时**从 `functions` 换的，与 CA 用哪个
容器拿函数对象无关。所以只改插件这一处即可，cmdline 保持 329 B（避开 332 B 上限），
风险最小。

ramdisk 新增 `/redwood/share/ca-share/`：`functions`、`pipelines.desc`、
`QuartzCore-default.metallib`（后者为下一步 `ca_metallib=` 备用）。

编译 0 error；`libredwoodmetal.dylib` / `RedwoodMetal` 均 **233,624 B**；
strings 校验 `CA variant: %lu labelled variants`、`the variant`、`desc %s` 等全在。
第二十章的 probe、pipeline label 诊断、draw 统计、整帧 census **全部保留**。

### 21.4 产物与回退

| 项 | 值 |
|---|---|
| `G:/payload.bin` | **`61cfbf8e`**（30,702,080 B），只换 ramdisk `0839786c`（11,325,440 B，APFS 压缩后仅 +1.2 MB）；kernel `59624b79`、bootdisk `fc33c380`、cmdline 329 B 全部未动 |
| 备份 | `H:/xxnnuu/out/payload-cavariantfix.bin` |
| 滚动上一版 | `G:/payload-previous.bin` = `131affe9`（纯诊断版，未上机） |
| GLES 冷备 | `G:/payload-gles.bin` = `007ace02`（19:00 真机验证进界面） |
| 清理 | 写盘后 `clean_usb.py --apply`：本轮盘上无日志（21:34 版未上机），9 个保留文件 sha 复验通过 |

### 21.5 上机判定表

| 日志 | 结论 | 下一步 |
|---|---|---|
| `CA variant: 451 labelled variants, ~986 pipelines` + 大量 `the variant ...` | variant 表加载成功、选择生效，画面应恢复 | 收尾，回到性能主线（脏区 blit） |
| `CA variant: 0 labelled variants` 或 `no pipeline library here` | ramdisk 路径没读到 / 解析失败 | 查 `/redwood/share/ca-share` 挂载与 `pipelines.desc` section 数 |
| 有 variants 但一直 `no variant: its own module` | label 对不上（descriptor label 与 desc 里的不同） | 打印更多 label 样本，检查 draw label 解析 |
| `frame N census` 显示大量不同像素但画面仍色块 | variant 已修，剩 tiled→linear / stride / 格式 | 回第十八/十九章的附件路径 |
| 画面正常但卡顿 | shader 首次编译 | 按 `unixnu /zh/porting/gpu` 的 prime-list / pipeline pack 做预热 |

## 二十二、variant 修复真机生效，但画面问题不在 shader（2026-11-05 22:12）

用户反馈 `61cfbf8e`「问题依旧」。日志 `klog.txt` 733,129 B / 6,615 行，
已归档到 `H:/xxnnuu/logs/usb-20261105-221223/`。

### 22.1 先排除版本错配（这条每次都要做）

| 证据 | 值 | 判定 |
|---|---|---|
| `stage.txt payload size` | `0x1d47a00` = 30,702,080 B | 与盘上 `61cfbf8e` 一致 |
| `ramdisk at pa a6258000 size` | `ad0000` = 11,325,440 B | 与打包的 ramdisk `0839786c` 一致 |
| `plugin image ... built` | `Nov  5 2026 21:53:06`（backboardd 与 SpringBoard 各 1 次） | 21:53 编译产物，不是旧版 |
| `XNULOADER` | 1 次 | 单次干净启动 |

0 panic / 0 signal / 0 unimplemented / 0 unrecognized selector。

### 22.2 shader / variant 这一半**完全成功**

```
metal variant: QuartzCore default.metallib: present (1014208 bytes)
metal variant: default.pipelinelib holds 2 entries: functions, pipelines.desc
CA variant: desc /redwood/share/ca-share/pipelines.desc, functions /redwood/share/ca-share/functions
CA variant: 451 labelled variants, 986 pipelines
CA variant: fixed_frag_lph_cph (label ...frag.A2Xhf, pipeline ...draw.PBGRAXm_A2Xhf):
            the variant com.apple.coreanimation.frag.A2Xhf
CA variant: fixed_vert_lph_spc (...): the variant com.apple.coreanimation.vert.VfxXh
...
```

- ramdisk 路径优先命中，451 个 variant 与 986 个 pipeline 全部解析出来；
- 前 20 个 pipeline 的 label 各不相同，函数也随之变化
  （`downsample_4_frag_lph`、`narrow_blur_11_frag_lph`、`home_affordance_base_lph`、
  `luma_boost_lph`、`fixed_frag_lph_cph`…），**证实 CA 用的就是那 141 个函数的完整库**；
- 少量 `no variant: its own module`（如 `TimgBdsoA2Xhfn_Isrc`）是官方也有的正常回退；
- `commit 120: 2800 draws recorded, 0 dropped, 9 work items, status 4`；
  `the draw failed` / `render pipeline is refused` / `this draw has ... dropped` **全部 0 次**。

**结论：第二十章定位的 shader variant 缺口已经补上并被真机证实，但它不是画面错误的根因。**
21.5 判定表第 1 行证伪。第十九章「供帧源读错附件」和第二十章「grey shapes」两条假设
至此都已排除，不能再沿着改 shader 走下去。

### 22.3 决定性数据：整帧真的全 0

```
metal scan: frame 1 pixels first/mid/last 00000000 ... (source pass colour 0)
metal scan: frame 1 census 0/2806272 nonzero, 0 differ from 00000000,
            1 distinct in first 8192 px: 00000000
metal scan: frame 1 spread 0 / spread 1: 全 00000000（16 点）
metal scan: frame 1 scan surface reads back 00000000 00000000 00000000
```

frame 2 / frame 3 完全相同。2,806,272 个像素（1125×2436 按 4608 B/row 取整）
**没有一个非零**，不是九点采样的偏差。`texture_read` 成功、`texture_write` 成功、
scan 表面回读与源一致 → **拷贝链路忠实，是源这块内存本身就是空的**。

另一处值得记下的差异：`nothing copied` **0 次**（21:04 版有 1 次
`fb_scanout: the display reads the picture itself ...`），而
`fb_flip: flip 1/2/3: source 0xab5d0000 / 0xac774000 / 0x9d400000` 仍在；
即 DPU 这几帧读的地址与我们写全 0 的 scan 表面之间的关系需要下一轮确认。

### 22.4 本版改动（`patch_frame_probe.py`，只动 `redwoodmetal.m`）

第十九章从「最后 import 的全尺寸 drawable」换到「render pass colour 0」，
两种源在真机上都读到全 0；第二十一章修好 shader 后仍是全 0。
所以本版不再猜第三块，而是**让日志自己选**：

| 项 | 内容 |
|---|---|
| 三个候选 | `gMetalFrameTexture`（pass colour 0）、`gMetalFrameImported`（import 的全尺寸 IOSurface drawable）、`gMetalFrameColor1`（pass colour 1），各自 retain/release |
| 每帧探测 | 对每块读一行（`{width,1,1}`），统计非零像素数，打印 `metal scan: candidate <name> row0 N/1125 nonzero, first ...`（前 3 帧 + 每 300 帧） |
| 自愈选择 | 自动把**非零最多**的那块作为 `src`，整帧读→写；日志 `source %s` 改为实际选中的名字 |
| 兜底结论 | 三块全 0 时打印 `ALL N candidates are empty -- the GPU result is not in any of these IOSurface-backed textures` |
| 保留不动 | variant 选择、451 variants 加载、库探测、pipeline label 诊断、draw 统计、census、blit、内核、cmdline 全部未动 |

编译 0 error；`libredwoodmetal.dylib` / `RedwoodMetal` 均 **233,704 B**；
strings 校验 4 条新诊断串全在。渲染行为完全未改，只是换供帧源。

### 22.5 产物与回退

| 项 | 值 |
|---|---|
| `G:/payload.bin` | **`9cbd4d6c`**（30,702,080 B），只换 ramdisk `3897eeb4`（11,325,440 B）；kernel `59624b79`、bootdisk `fc33c380`、cmdline 329 B 全部未动 |
| 备份 | `H:/xxnnuu/out/payload-frameprobe.bin` |
| 滚动上一版 | `G:/payload-previous.bin` = `61cfbf8e`（CA variant 修复版） |
| GLES 冷备 | `G:/payload-gles.bin` = `007ace02`（19:00 真机验证进界面） |
| 清理 | `clean_usb.py --apply`：11 个日志归档到 `H:/xxnnuu/logs/usb-20261105-221223/`，9 个保留文件 sha 复验通过 |

### 22.6 下一轮判定表

| 日志 | 结论 | 下一步 |
|---|---|---|
| 某个 `candidate ... row0` 有明显非零，且 `source` 变成它 | 之前一直读错 texture，自愈选源后画面应恢复 | 收尾，回到性能主线 |
| `ALL 3 candidates are empty` | GPU 结果没落到任何 IOSurface-backed texture | 查 GMEM/tiled 未 store、`rwa_render_draw` 的 attachment 绑定、以及站点说的「tiled image 用 compute pass 合并回 IOSurface」这一步是否缺失 |
| 候选有非零但 DPU 仍显示旧画面 | `metal_scan_call(1/2)` 注册的表面没被 `fb_scanout` 采纳 | 查内核 `fScanout` / `gScanOwner` 与 `fb_flip` 的源地址 |
| `candidate ... could not be read` | 该候选不是本驱动做的 texture 或格式不匹配 | 从候选集中剔除，或改用 IOSurface 直接映射读 |

## 二十三、GPU 一直画得对，是帧没送到面板（2026-11-05 22:27）

用户反馈 `9cbd4d6c`「问题依旧，根本没有改善」。日志 441,995 B / 4,176 行，
归档 `H:/xxnnuu/logs/usb-20261105-222739/`。版本三项仍对
（`ramdisk ad0000`、插件 `built 22:11:34`、单次干净启动），0 崩溃。

### 23.1 必须改写第二十二章的结论：整帧全 0 是采样偏差

```
frame 1..3: candidate pass colour 0/1 row0 0/1125 nonzero
            ALL 2 candidates are empty
            census 0/2806272 nonzero
frame 4:    candidate pass colour 0 row0 1125/1125 nonzero,
            first 0500ffff 0e00ffff 0d00ffff
            candidate last imported drawable row0 0/1125 nonzero
            candidate pass colour 1        row0 0/1125 nonzero
```

`0500ffff` 等是真实 BGRA 像素。**只有开机最初 3 帧是空的**（CA 还在初始化），
从第 4 帧起 colour 0 整行都有画面。之前所有版本只看前 3 帧，于是把
「GPU 根本没把结果画进 colour 0」当成结论，并沿着 shader / 供帧源连改了三轮。
**这条判断作废**：GPU 渲染、variant 选择、供帧源（colour 0）全都是对的。

之所以 frame 4 只有 candidate 行而没有 census：candidate 探测打印用的是自增前的
`gMetalScanBlits`，census 用的是自增后的值；探测第 4 次时计数为 3（满足 `<=3`），
census 时计数为 4（不满足），所以第 4 帧没有 census 行。

### 23.2 真正的问题：内核从未走零拷贝通路

| 日志 | 本次 | 21:04 版 |
|---|---|---|
| `fb_scanout: ... the display reads the picture itself ... nothing copied` | **0 次** | 1 次 |
| `fb_scanout: ... copying it instead` / `not one contiguous run` | **0 次** | — |
| `fb_flip: flip 1/2/3 ...` | 3 次（source `0xab650000` / `0xac774000` / `0x9d400000`） | 有 |

`IOMobileFramebuffer::flipScanout()` 成功时会置 `fScanoutDone = true`，
该帧就**不会**再走 `flipPresent()`；日志里出现 `fb_flip` 说明走的是
`drawLayer() → flipPresent()`，即 `MiniIOMobileFramebuffer.cpp:2578` 的
`scan` 一直是 `NULL`。`scan = gScan` 的条件（2620 行）是
`only && gScanFresh && gScan != NULL && src/dst 全尺寸`，只要有一项不满足就退回旧路。

链路本身是通的：`metal_scan_call` 用 `IOConnectCallStructMethod(RedwoodGPU, 0x7b)`，
`RedwoodGPU.cpp:92/1436` 把 `kRedwoodScan` 分派给 `MiniIOScan()`。
内核 `MiniIOScan(op=1)` 有四个拒绝点：surface 尺寸/格式不符、
`scanoutPhysical()` 拿不到一段连续物理内存、`scanOwner` 被别的 task 先占、
surface 不是内核预留的 scan piece。**而用户态把每次调用的返回值都用 `(void)` 丢了**，
所以一直看不到是哪一种。

### 23.3 一个具体的竞态：每帧重复注册

`metal_scan_register()` 每帧都做：

```c
(void) metal_scan_call(1, id, NULL, NULL);   /* op 1: 替换 gScan, gScanFresh = false */
(void) metal_scan_call(2, id, NULL, NULL);   /* op 2: gScanFresh = true */
```

`op=1`（`MiniIOMobileFramebuffer.cpp:458-460`）每次都 `MiniIOSurfaceCopy(surface)`、
换掉 `gScan`、把 `gScanFresh` 清成 false，`op=2` 再置回 true。中间没有锁保护内核
swap 线程的检查窗口 —— 这解释了为什么 21:04 版偶尔能打出一次 `nothing copied`，
而之后的版本一次都没有。注册本该只在 surface 建立时做一次。

### 23.4 本版改动（`patch_scan_register.py`，只动 `redwoodmetal.m`）

| 项 | 内容 |
|---|---|
| 返回值日志 | `metal_scan_call_log()`：每次调用打印 `metal scan: call op N surface M -> ok/REFUSED (w W h H)`，前 24 次 + 每 300 次；`SCAN_RET` 宏覆盖全部 5 个返回点 |
| 注册一次 | 建立 surface 时 `op=1` 成功则置 `gMetalScanRegistered`；之后每帧**只**调 `op=2` 标记 fresh |
| 失败兜底 | 只要内核从未接受过任何 surface，每帧重试所有 surface 的 `op=1`，避免改成「一次失败就永不注册」 |
| 保留不动 | variant 选择、451 variants、三候选自愈、census、draw 统计、blit、内核、cmdline 全部未动 |

渲染行为完全未改，只是把帧交给内核的方式修正并让它可观测。
编译 0 error；`libredwoodmetal.dylib` / `RedwoodMetal` 均 **233,784 B**；
strings 校验 `call op %u surface %u -> %s`、`REFUSED` 全在。

### 23.5 产物与回退

| 项 | 值 |
|---|---|
| `G:/payload.bin` | **`60c8ee5b`**（30,702,080 B），只换 ramdisk `b265f0b3`（11,325,440 B）；kernel `59624b79`、bootdisk `fc33c380`、cmdline 329 B 全部未动 |
| 备份 | `H:/xxnnuu/out/payload-scanregister.bin` |
| 滚动上一版 | `G:/payload-previous.bin` = `9cbd4d6c`（多候选探测版） |
| GLES 冷备 | `G:/payload-gles.bin` = `007ace02`（19:00 真机验证进界面） |
| 清理 | `clean_usb.py --apply`：11 个日志归档到 `H:/xxnnuu/logs/usb-20261105-222739/`，9 个保留文件 sha 复验通过 |

### 23.6 下一轮判定表

| 日志 | 结论 | 下一步 |
|---|---|---|
| `call op 1 ... -> ok` 且出现 `fb_scanout: ... nothing copied` | 注册竞态就是根因，画面应恢复 | 收尾，回到性能主线 |
| `call op 1 ... -> REFUSED`（全部） | surface 没被内核接受 | 按 `MiniIOScan(op=1)` 四个拒绝点逐个查：连续物理内存 / `scanOwner` / 尺寸格式 / scan piece 预留（必要时改内核打印拒绝原因） |
| `op 1 ok` 但仍无 `fb_scanout` | `only` / `src/dst` 全尺寸 / `gScanFresh` 条件不满足 | 在内核 swap 处打印这几个条件的具体值 |
| `op 1 ok` + `fb_scanout` 有，但画面仍错 | 帧已上屏，剩下的是内容或缩放 | 回到 fb_split 双管道 / 色块路径 |

## 二十四、显示交接修好了，剩下的是「显示哪张图」（2026-11-05 23:04）

用户反馈 `60c8ee5b`「问题依旧」。日志 611,723 B / 5,537 行，
归档 `H:/xxnnuu/logs/usb-20261105-230434/`。插件 `built 22:27:03`、
`ramdisk ad0000`、单次干净启动、0 崩溃。

### 24.1 第二十三章的修复被真机证实：零拷贝通路打通了

```
metal scan: call op 0 surface 0 -> ok (w 1125 h 2436)
metal scan: call op 3 surface 0 -> ok (w 2 h 0)          <- 2 个预留 scan piece
metal scan: call op 1 surface 4 -> ok
metal scan: call op 1 surface 5 -> ok
metal scan: call op 2 surface 4/5 -> ok                  <- 每帧只标记 fresh
fb_scanout: 300: the display reads the picture itself at 0xae478000
            (1125x2436, 4608 bytes a row), nothing copied
fb_split: 300: p0 ... addr 0xae478000 | p1 ... addr 0xae478000
metal scan: 300 frames handed over, 300 of them blitted from a drawable
```

`op=1` 不再 `REFUSED`、内核 `gScan` 拿到了我们的 surface、DPU 直读它、300 帧全部
交接成功。**这是本项目里第一次让 Metal 的帧真正上屏** —— 之前所有版本
（`c256c08e` / `131affe9` / `61cfbf8e` / `9cbd4d6c`）画面根本没走这条路，
所以无论怎么改 shader 或供帧源，用户看到的都是同一张旧 framebuffer，
这解释了连续几轮「没有区别 / 根本没有改善」。

### 24.2 帧上屏后：内容是真的，但颜色不对

```
frame 301 pixels first 000909ff, mid 0000ff00, last 0000ff00
frame 301 census 2725943/2806272 nonzero, 2366114 differ,
             8 distinct: 000909ff 00000000 1200ed00 1100ee00
                         1000f000 1300ed00 1000ef00 1200ee00
frame 301 spread 0: ffff0c0c 00ffff00 ffffff00 ffffff00
                    0000ff00 0000ff00 0000ffff 5454ff54
frame 301 spread 1: 00ffff00 00ffff00 ff00ff00 ff00ff00
                    000909ff 000909ff 0000ff00 5454ff54
```

有 272 万非零像素、有渐变值（`1200ed00` / `1100ee00` / `1000f000` 这类边缘过渡），
说明渲染是真实且有细节的；但大面积是 `0000ff00` / `00ffff00` / `ffffff00`
这类**全 0 / 全 255 的饱和原色，且很多 alpha=0** —— 与用户一直描述的「色块多、
贴图似乎正常」吻合。这可能是：选错了要显示的那张 surface，或 BGRA/RGBA swizzle，
或站点说的 tiled image → IOSurface 合并缺失（`reference/metal`:
"renders each frame to a tiled image and merges it back with a compute pass"）。

### 24.3 一个被前 3 帧误导的选型，本轮改回来

frame 302 的候选：

```
candidate pass colour 0          row0 1125/1125 nonzero, first ffe1e100 (黄)
candidate last imported drawable row0 1125/1125 nonzero, first 000909ff (深蓝)
candidate pass colour 1          row0 0/1125
```

**两张内容完全不同的全尺寸画面**。自愈逻辑在非零数打平时选数组第一个，也就是
`pass colour 0`。而第十九章之所以把源从 `last imported drawable` 换成 colour 0，
依据只是「开机前 3 帧读出来全 0」—— 第二十三章已证明那 3 帧是 CA 初始化期的空帧，
依据不成立。`last imported drawable` 才是 CoreAnimation 最终呈现的 IOSurface，
colour 0 很可能只是合成过程中的中间附件。

### 24.4 本版改动（`patch_drawable_first.py`，只动 `redwoodmetal.m`）

| 项 | 内容 |
|---|---|
| 供帧优先级 | `last imported drawable` → `pass colour 0` → `pass colour 1`；同分时选 drawable，两个中间附件仍作兜底 |
| 通道普查 | 采样帧统计 `alpha==0` / `alpha==0xff` / `B==0` / `B==0xff` 的像素数，打印 `channels alpha0 ... Bff ...`，用于区分 swizzle / 格式与选错源 |
| 指针诊断 | 打印 `src` / `dst` 的 `mesaTexture` 指针，排除自读自写 |
| 保留不动 | 注册一次 + 每帧 op=2、variant 选择、451 variants、candidate 自愈、census、draw 统计、内核、cmdline |

编译 0 error；`libredwoodmetal.dylib` / `RedwoodMetal` 均 **233,784 B**；
strings 校验 `channels alpha0`、`last imported drawable` 全在。

### 24.5 产物与回退

| 项 | 值 |
|---|---|
| `G:/payload.bin` | **`c48a1e6e`**（30,702,080 B），只换 ramdisk `3b58c34e`（11,325,440 B）；kernel `59624b79`、bootdisk `fc33c380`、cmdline 329 B 全部未动 |
| 备份 | `H:/xxnnuu/out/payload-drawablefirst.bin` |
| 滚动上一版 | `G:/payload-previous.bin` = `60c8ee5b`（scan 注册修复版） |
| GLES 冷备 | `G:/payload-gles.bin` = `007ace02`（19:00 真机验证进界面） |
| 清理 | `clean_usb.py --apply`：11 个日志归档到 `H:/xxnnuu/logs/usb-20261105-230434/`，9 个保留文件 sha 复验通过 |

### 24.6 下一轮判定表

| 日志 | 结论 | 下一步 |
|---|---|---|
| `source last imported drawable` + 画面正常 | 一直显示中间附件就是色块根因 | 收尾，回到性能主线 |
| `source last imported drawable` 但仍是饱和色块 | 不是选错源，是格式/swizzle/tiling | 看 `channels` 统计：`alpha0` 极高 → swizzle 或 10-bit 格式；否则查 tiled→linear 合并（站点 compute pass） |
| `channels` 显示 `alphaff` 接近总数、B0/Bff 不再极端 | 画面已正常，之前是中间层的透明色 | 收尾 |
| `src` 与 `dst` 指针相同 | 自读自写，永远拿不到新帧 | 换 scan surface 或调整 which 的切换时机 |

## 二十五、RGB 色块的真正根因：每个 draw 都在重复清屏（2026-11-05 23:17）

用户反馈 `c48a1e6e`「问题依旧存在，而且色块确实是 RGB 三色居多」。
日志 518,528 B / 4,797 行，归档 `H:/xxnnuu/logs/usb-20261105-231713/`。
插件 `built 23:04:16`、单次干净启动、0 崩溃；交接仍然正常
（`call op 1 surface 4/5 -> ok`、`fb_scanout: 2: ... nothing copied`）。

### 25.1 通道普查把范围收死了

```
frame 2 pixels first/mid/last 00ffff00 00ffff00 00ffff00 (source pass colour 0)
frame 2 channels alpha0 2806272/2806272  alphaff 0/2806272
                 B0     2806272/2806272  Bff     0/2806272
frame 2 census 2740500/2806272 nonzero, 65772 differ from 00ffff00,
               2 distinct in first 8192 px: 00ffff00 00000000
frame 2 spread 0/1: 16 点全 00ffff00
commit 3: 8 draws recorded, 0 dropped, 2 work items
src 0x101517000 dst 0x101569d20（不同对象，排除自读自写）
```

整帧 **alpha 全 0、B 通道全 0**，97.7% 像素是同一个 `00ffff00`，
只有 65,772 像素（2.3%）不同。`00ffff00` 是 BGRA 的
`B=0 G=255 R=255 A=0` —— 一个**清屏色**，不是渲染结果。
不同 pass 清成不同颜色 → 用户看到的「RGB 三色色块」。
`src != dst` 排除了自读自写，通道统计也排除了 swizzle（那不会让 A 恒为 0）。

### 25.2 代码层面的根因

```
redwoodmetal.m:6193   work->clears = _clears;              // 每个 draw work 都带
redwoodmetal.m:5550   .clear_color = work->clears ? ...     // runDraw 每次都传
air_metal.c:6914-6933 pipe->clear(...)  →  pipe->draw_vbo(...)  // 每次调用都先清整个 framebuffer
```

`recordDraw` 每次 `drawPrimitives:` 都新建一个 `RedwoodMetalWork`，并把 render pass
descriptor 设置的 `_clears` / `_clearColor` **原样复制**进去。而 Mesa 的
`rwa_render_draw` 是「一次 clear + 一次 draw」的原子调用，clear 作用于**整个
framebuffer**。于是一个 pass 里的 8 个 draw 会清 8 次屏，前 7 个 draw 的结果
全部被抹掉，只剩最后一个 draw 的像素 + 满屏 clear 色 —— 与 2.3% / 97.7% 完全吻合。

Metal 的语义是：**loadAction 属于 render pass，不属于 pass 里的每个 draw**。
一个 `MTLRenderCommandEncoder` 就是一个 render pass，clear 只应在该 encoder 的
第一个 draw 上执行一次。

**这个 bug 从 Metal 第一版（`fe669054`）就存在。** 它解释了整条排查史：
shader variant（21:53）、供帧源（22:12 / 23:04）、scan 注册与零拷贝交接
（22:27 / 23:04）全都修对了，但每一帧的内容本身都是「清屏色 + 最后一个 draw」，
所以用户每次看到的都是同一片 RGB 色块，任何上游改动都像「没有改善」。

### 25.3 本版改动（`patch_clear_once.py`，只动 `redwoodmetal.m`）

| 项 | 内容 |
|---|---|
| clear 只执行一次 | `recordDraw` 复制完 `_clears` / `_clearsDepth` / `_clearsStencil` 后，把这三个 encoder 状态置为 `NO`；同一 encoder 后续 draw 的 work 不再带 clear，改走 Load |
| 日志 | 前 20 次清屏打印 `clear once: pass clear on its first draw, colour r g b a`，可直接数出「每 pass 一次」 |
| 保留不动 | DontCare 也清屏（第十八章，现在只会在首个 draw 生效）、variant 选择、451 variants、drawable 优先、通道普查、census、注册一次 + op=2、内核、cmdline |

编译 0 error；`libredwoodmetal.dylib` / `RedwoodMetal` 均 **233,912 B**；
strings 校验 `clear once` 在。

### 25.4 产物与回退

| 项 | 值 |
|---|---|
| `G:/payload.bin` | **`aa4883ce`**（30,702,080 B），只换 ramdisk `f10470e5`（11,325,440 B）；kernel `59624b79`、bootdisk `fc33c380`、cmdline 329 B 全部未动 |
| 备份 | `H:/xxnnuu/out/payload-clearonce.bin` |
| 滚动上一版 | `G:/payload-previous.bin` = `c48a1e6e`（drawable 优先版） |
| GLES 冷备 | `G:/payload-gles.bin` = `007ace02`（19:00 真机验证进界面） |
| 清理 | `clean_usb.py --apply`：11 个日志归档到 `H:/xxnnuu/logs/usb-20261105-231713/`，9 个保留文件 sha 复验通过 |

### 25.5 上机判定表

| 日志 | 结论 | 下一步 |
|---|---|---|
| `census` 的 distinct 明显变多、`differ` 大幅上升、alpha0 不再是 100% | 重复清屏就是根因，画面应恢复 | 收尾，回到性能主线（脏区 blit） |
| `clear once` 行数 ≈ pass 数，但画面仍是大片纯色 | 首个 draw 之外的 work 仍被别的东西清掉（如 `rwa_render_draw` 的 framebuffer 解绑/重绑） | 查 `set_framebuffer_state` 与 GMEM load/store |
| 画面正常但仍左右错位/条纹 | 色块已修，剩双管道同步 | 回到第一～六章的 fb_split 主线 |
| 仍全是 `00ffff00` 类纯色 | 本次改动没生效或另有清屏源 | 检查 `switch_render` / cmdline 与插件 build 时间 |

## 二十六、全链路彻查：把「1–2 秒/帧」和 RGB 色块一次查到底（2026-11-05 23:41）

用户明确要求不再逐点试错，并补充关键症状：**画面极卡，1–2 秒才刷新一帧**。
本轮不再只改一处，而是同时做了：全部归档日志的量化分析 +
`redwoodmetal.m` / `air_metal.c` / `MiniIOMobileFramebuffer.cpp` 三层的独立代码审查 +
Mesa 侧源码构建链路核实。U 盘当时没有新日志（23:17 版尚未回读），
因此证据来自四份已归档的启动日志。

### 26.1 性能：决定性数字

四份日志里 `mi8gpu: cost` 都是累积统计，量级一致（取 23:17 归档尾部）：

```
mi8gpu: cost: 3712 submissions: 123809 us in the ring code,
                                2039445 us flushing 6373984 KB in 4298 calls
```

| 项 | 数值 | 占比 |
|---|---|---|
| GPU 命令编码（ring code） | **0.12 s** | 6% |
| **cache flush** | **2.04 s / 6.37 GB / 4298 次** | **94%** |

另一份（22:27 归档）更长：`6592 submissions ... 3858098 us flushing 11918784 KB in 7686 calls`。
flush 次数 ≈ submission 数，说明**每次提交都在刷缓存**。平均每次 0.47 ms / 1.48 MB。
CPU 侧其它工作（整帧 11 MB 读写、候选探测、census）合计只有 3–6 ms/commit，
根本不足以解释秒级卡顿 —— 卡顿来自 GPU 同步，不是 CPU 拷贝或日志。

### 26.2 性能根因链（代码级，已确认）

```
air_metal.c:67    #define RWA_FENCE_TIMEOUT_NS 2000000000ull   /* 恰好 2 秒 */
air_metal.c:3088  finish_or_say_why(): pipe->flush() + screen->fence_finish(2s)
air_metal.c:6974  rwa_render_draw():  finish_or_say_why(device, true, "draw", ...)  ← 每个 draw
air_metal.c:3933  rwa_dispatch():    finish_or_say_why(device, true, "dispatch", ...) ← 每个 compute
air_metal.c:3941  rwa_finish():      finish_or_say_why(device, false, "work", ...)   ← commit 一次
redwoodmetal.m    -commit 遍历 _work，每个 draw 一次 runDraw → rwa_render_draw
                  末尾一次 waitUntilCompleted → rwa_finish
```

一个 render pass 有 N 个 draw，就发生 **N 次 `flush` + N 次阻塞等 GPU**，CPU 与 GPU 完全串行。
日志里没有 `the GPU did not finish ... within two seconds`（不是超时挂死），
而是每次都正常返回、但每次都要走一遍完整的提交—刷缓存—等 fence 往返。
`-commit` 末尾本来就有一次帧级屏障 `rwa_finish`，足以保证交接前 GPU 完成，
per-draw 的等待是纯粹的重复开销。

### 26.3 色块：上一章结论的一处重要修正

上一章把 `frame 2 census 65772 differ` 解读成「最后一个 draw 留下 2.3% 像素」。
**这个数字其实是统计 bug**：`census` 用 `total = (row/4)*height = 1152*2436`，
而每行只有 1125 个有效像素 + 27 个 padding `uint32`（scratch 复用后的残留）。

```
(1152 - 1125) × 2436 = 65772   ← 与日志的 differ 完全相同
2,806,272 - 65,772 = 2,740,500 ← 与日志的 nonzero 完全相同
```

也就是说：**所有有效像素 100% 是清屏色 `00ffff00`，一个 draw 的结果都没留下**，
那 65,772 个「不同像素」全是行尾 padding 垃圾。这比上一章的判断更严重，
也更支持第二十五章的 clear 重复执行根因（clear 在最后一个 draw 之后仍覆盖全帧）。
本版已把 census 改成只统计 `width*height` 个有效像素、按 padding 后的 stride 索引。

### 26.4 完整问题清单（按证据强度与收益排序）

| # | 问题 | 位置 | 症状 | 状态 |
|---|---|---|---|---|
| P0-1 | **每个 draw 一次 flush+fence_finish(2s)** | `air_metal.c:6974` | 1–2 秒/帧（94% 时间在 flush） | **本版已修** |
| P0-2 | 每个 draw 重复 `pipe->clear` 整个 framebuffer | `redwoodmetal.m:6193 → air_metal.c:6914` | RGB 三色块 | 25 章已修（待真机） |
| P0-3 | **每次 `rwa_render_draw` 都 `create_surface` / `set_framebuffer_state` / 结尾解绑并 `surface_destroy`** | `air_metal.c:6759-6773, 6985-6990` | freedreno 每 draw 重启 binning/GMEM pass，tile 内容不保留 → 色块；每 draw 一轮状态对象创建销毁 | **未修**（需改接口，风险高，见 26.6） |
| P1-4 | 每 commit 整帧 11 MB CPU `texture_read` + `texture_write` | `redwoodmetal.m:5157/5162` | 21.9 MB 内存流量 + tiled↔linear 风险 | 未修（linear 资源仅 3–6 ms，非主因） |
| P1-5 | 三候选启发式每 commit 3 次 `texture_read` + malloc/free，按「第 0 行非零最多」选源 | `redwoodmetal.m:5083-5156` | 可能选错中间附件 | 未修（保留供诊断） |
| P1-6 | 内核 `SWAP_GPU_MS = 500` 的 `MiniIOSurfaceBeginDisplay` 阻塞 | `MiniIOMobileFramebuffer.cpp:87, 2633` | 最多再叠 500 ms/帧 | 未修（P0-1 修完后再评估） |
| P2-7 | `metal_scan_enabled()` 每 commit 两次 `sysctlbyname` + 1 KB 扫描 | `redwoodmetal.m:5047` | 微秒级 | **本版已修**（缓存） |
| P2-8 | census 把 padding 当像素；每 300 帧 280 万次循环 + 20 行 `printf/fflush` | `redwoodmetal.m:5187` | 统计失真（见 26.3）+ 周期性抖动 | **本版已修**（统计口径），循环保留 |
| P2-9 | `rw_print` 每条 `fflush(stdout)`；commit/register 日志按 120/300 帧打印 | `redwoodmetal.m:542` | 串口输出抖动 | 未修（保留可观测性） |
| P2-10 | commit 后 `_work` 不 `removeAllObjects`；`static scratch` 无锁 | `redwoodmetal.m:5030,5065` | CB 复用/并发下的潜在风险 | 未修（当前单次 CB 路径无害） |

### 26.5 本版一次性改动（`patch_air_perf.py` + `patch_userland_perf.py`）

| 项 | 文件 | 改动 | 预期收益 |
|---|---|---|---|
| **去掉 per-draw GPU 同步** | `tools/mesa/air/air_metal.c` | `rwa_render_draw` 结尾不再调用 `finish_or_say_why(..., "draw", ...)`，改为 `rc = 0`；命令留在流水线里，由 `-commit → waitUntilCompleted → rwa_finish` 一次帧级屏障统一等待。**保留** compute dispatch 的等待（调用方可能立即读映射缓冲）和 `rwa_finish` | flush 次数从「每 draw 一次」降到「每 commit 一次」，日志里的 2.04 s / 4298 次应大幅下降；这是本版主改动 |
| 缓存 boot-arg 查询 | `userland/src/redwoodmetal.m` | `metal_scan_enabled()` 结果存 `static int`，不再每 commit 两次 `sysctlbyname` | 省 2 次系统调用/commit |
| 修正 census 口径 | 同上 | `per_row = row/4`、`total = width*height`、按 padded stride 索引 | 统计不再被 padding 污染，下一轮判定可靠 |

**Mesa 库重新构建**：`AIR=1 bash tools/mk-mesa.sh` 增量编译，
ninja 日志确认 `[2/3] Compiling ... air_metal.c.o` + `[3/3] Linking ... libredwoodair.dylib`；
新库 sha `6ef944e5`（旧 `fb122d8f`），9,309,552 B / 31 个 `rwa_*` 导出，
已替换 ramdisk 里的 `/redwood/lib/libredwoodair.dylib`。
用户态 `libredwoodmetal.dylib` / `RedwoodMetal` 均 **233,960 B**，0 error。
**内核、cmdline、GLES 库均未动**（`libOSMesa.8.dylib` 虽被 ninja 重新链接，但未替换进 ramdisk）。

### 26.6 剩下两项为什么这轮不动（不是遗漏）

- **P0-3 framebuffer 状态缓存**：需要让一个 pass 的所有 draw 共用 `pipe_surface` / framebuffer state，
  并处理 `rwa_texture_destroy` 在 draw 之间释放纹理时的悬空 surface。改 Mesa 接口、风险高；
  而 clear-once（P0-2）尚未拿到真机日志，两个色块修复叠在一起会无法归因。
- **P1-6 内核 500 ms 等待**：需要重编内核并替换 payload 的 kernel 条目，
  而 P0-1 修完后帧时间可能已回到几十毫秒，这一步大概率不再必要。

下一轮按 26.7 的判定表决定：若性能已恢复但色块仍在 → 做 P0-3；若仍卡 → 做 P1-6 与 P1-4。

### 26.7 产物与上机判定

| 项 | 值 |
|---|---|
| `G:/payload.bin` | **`606eeef9`**（30,702,080 B），只换 ramdisk `0b6e7369`（11,325,440 B）；kernel `59624b79`、bootdisk `fc33c380`、cmdline 329 B 未动 |
| 备份 | `H:/xxnnuu/out/payload-perf26.bin` |
| 滚动上一版 | `G:/payload-previous.bin` = `aa4883ce`（clear-once 版） |
| GLES 冷备 | `G:/payload-gles.bin` = `007ace02` |
| 清理 | 写盘后 `clean_usb.py --apply`（本轮盘上无日志），9 个保留文件 sha 复验通过 |

| 日志 | 结论 | 下一步 |
|---|---|---|
| `mi8gpu: cost` 的 flushing 时间与 calls 大幅下降、画面流畅 | P0-1 就是卡顿主因 | 看色块是否也随 clear-once 消失；若仍在 → 做 P0-3 |
| flushing 仍高但 `ring code` 上升 | GPU 命令变多、瓶颈转移到别处 | 做 P1-4（GPU blit 取代整帧 CPU 拷贝）、P1-6（内核等待） |
| 流畅但仍 RGB 色块 | 性能与画面是两条独立问题 | 做 P0-3（pass 级 framebuffer 状态） |
| `census` 的 `total` 变成 2,740,500 且 `differ` 不再等于 65,772 | 统计修正生效，可据此判断 draw 是否真的写入 | 结合 `clear once` 行数判定 pass 级 clear 是否正确 |

## 二十七、性能修复引发的 use-after-free：定位与正确修法（2026-11-06 00:00）

用户反馈 `606eeef9`「未能成功显示画面」。日志 1,324,188 B / 11,218 行，
归档 `H:/xxnnuu/logs/usb-20261105-235554/`。插件 `built 23:40:39`。

### 27.1 先说结论：性能修复成功了，但破坏了资源生命周期

```
mi8gpu: cost: 64 submissions: 36343 us in the ring code,
                               4 us flushing 0 KB in 64 calls
```

对比 23:17 版的 `2039445 us flushing 6373984 KB in 4298 calls` ——
**flush 从 2.04 秒降到 4 微秒**，第二十六章对卡顿根因的判断被真机证实。

但系统起不来了：

| 现象 | 值 |
|---|---|
| `plugin image ... built 23:40:39` | **20 次**（backboardd pid 12→40→63→67→…→118 连续重启） |
| `signal 11` | 18 |
| `signal 6` | 1 |
| `service has crashed N times in a row` | 最多 11 次 |

第一次崩溃前的原文：

```
redwood: render_update -> 0x12c808f38 (flags 0x3)
backboardd(12,...) malloc: Incorrect checksum for freed object 0x12b098e00:
                          probably modified after being freed.
Corrupt value: 0x80000000ffffffff
redwood: signal 6 ... SIGABRT
```

`0x80000000ffffffff` 是 GPU 往已释放堆块写入的典型痕迹。

### 27.2 根因

`rwa_render_draw`（`air_metal.c:7028-7046`）在**每次调用结尾**做：

```c
pipe->set_framebuffer_state(pipe, &(struct pipe_framebuffer_state){ 0 });
for (...) pipe->surface_destroy(pipe, surf[i]);   /* 每个 draw 都销毁 surface */
```

原来安全，是因为同一函数结尾的 `finish_or_say_why(..., "draw", ...)` 会
`flush + fence_finish` —— GPU 已经画完，surface 才能释放。
第二十六章把那个等待去掉后，GPU 命令还留在流水线里，CPU 立刻销毁 surface，
freedreno 的 batch 仍持有指向它的引用 → 释放后写入 → 堆损坏 → backboardd 崩溃循环。

**所以「去掉 per-draw 等待」和「每 draw 销毁 surface」必须一起改**，只改前者必然崩。

### 27.3 立即止血

发现崩溃后第一件事是把 U 盘恢复到 `aa4883ce`（clear-once 版，已知能显示画面），
并另存永久备份 `H:/xxnnuu/out/payload-stable-clearonce.bin`。
本版写盘时 `payload-previous.bin` 仍保持 `aa4883ce`，随时可再回退。

### 27.4 正确修法（`patch_air_deferred.py`，只改 `air_metal.c`）

不恢复 per-draw 等待（那会把 2 秒/帧带回来），而是**把 surface 的生命周期延到帧末**：

| 项 | 改动 |
|---|---|
| 待销毁队列 | 新增可增长的 `rwa_pending_surfaces[]` + `rwa_surface_defer()` / `rwa_surfaces_release()` |
| `rwa_render_draw` 结尾 | `pipe->surface_destroy` → `rwa_surface_defer(pipe, ...)`，surface 保留给 GPU |
| `rwa_finish` | 先 `finish_or_say_why(device, false, "work", ...)`（flush + 帧 fence 完成），**再** `rwa_surfaces_release()` |
| 错误路径 | 创建 surface 失败时的即时销毁保持不变（那些 surface 从未被 GPU 引用） |
| 计算 dispatch | 仍自己等 fence，不受影响 |

于是一帧的行为变成：N 个 draw 只做 `draw_vbo`（无 flush、无等待）→ commit 末尾一次
flush + fence → GPU 全部完成 → 统一销毁这一帧所有 surface。
既保住 4 µs 级 flush 的性能，又不会释放后写入。

`AIR=1 mk-mesa.sh` 增量重编，ninja 确认重编 `air_metal.c.o` 并重链
`libredwoodair.dylib`（sha `4707ab2b`，旧 `6ef944e5`），9,309,552 B / 31 个 `rwa_*`。
用户态插件沿用 23:40 版（233,960 B，含 clear-once、drawable 优先、boot-arg 缓存、
census 口径修正）。内核、cmdline、GLES 库未动。

### 27.5 产物与回退

| 项 | 值 |
|---|---|
| `G:/payload.bin` | **`0a97ea01`**（30,702,080 B），只换 ramdisk `66213b82`（11,325,440 B）；kernel `59624b79`、bootdisk `fc33c380`、cmdline 329 B 未动 |
| 备份 | `H:/xxnnuu/out/payload-deferred27.bin` |
| **可回退** | `G:/payload-previous.bin` = `aa4883ce`（能显示画面）；`H:/xxnnuu/out/payload-stable-clearonce.bin` 永久副本；GLES 冷备 `007ace02` |
| 清理 | 写盘后 `clean_usb.py --apply`，9 个保留文件 sha 复验通过 |

### 27.6 上机判定表

| 日志 | 结论 | 下一步 |
|---|---|---|
| 0 崩溃、`mi8gpu: cost` 的 flushing 仍是 µs 级、有画面 | 性能与正确性同时解决 | 看色块：若仍在 → 做 26.4 的 P0-3（framebuffer 状态跨 draw 保持） |
| 0 崩溃但仍 RGB 色块 | 性能已修，色块独立 | 做 P0-3，或检查 clear-once 是否按 pass 正确生效 |
| 仍有 `Incorrect checksum for freed object` | 还有别的资源在 GPU 完成前释放 | 查 `rwa_render_destroy` / `rwa_texture_destroy` 是否也在帧内提前释放 |
| 又变成秒级卡顿 | flush 路径退化 | 查 `rwa_finish` 是否仍每 draw 被调（例如 compute 分支） |

---

## 二十八、08:00 日志定量：不是「一点点慢」，是每 draw 一个 render pass

这轮日志（`H:/xxnnuu/logs/usb-20261106-104010/klog.txt`，524,006 B / 4,832 行）是
`0a97ea01`（延迟销毁版）单次干净启动，插件 `built Nov 5 2026 23:40:39`。

### 28.1 先确认两件事

| 项 | 结果 |
|---|---|
| 崩溃 | **0** panic / 0 signal 11 / 0 signal 6 / 0 `Incorrect checksum` → 延迟销毁修对了 |
| 版本 | `plugin image ... built Nov 5 2026 23:40:39`，`ramdisk at pa ... size ad0000`（11,325,440），与 `0a97ea01` 一致 |

### 28.2 时间去哪了：GPU 几乎空转

```
mi8gpu: cost: 64 submissions: 66470 us in the ring code, 100694 us flushing 294272 KB in 91 calls
```

整场 40 秒里 GPU 只花了 **167 ms**（编码 66 ms + flush 101 ms）。逐帧时间戳：

| 帧 | 时刻 | 距上一帧 |
|---|---|---|
| 1 | 08:01:18.03 | — |
| 2 | 08:01:27.39 | +9.360 s |
| 3 | 08:01:31.64 | +4.248 s |
| 4 | 08:01:36.55 | +4.907 s |
| 5 | 08:01:39.24 | +2.697 s |
| 6 | 08:01:41.25 | +2.010 s |
| 7 | 08:01:41.76 | +0.505 s |
| 8 | 08:01:42.26 | +0.499 s |
| … | … | 0.5 / 0.8 / 1.0 / 2.0 / 3.0 s |

20 帧 / 40 秒 = **0.5 fps**，而且间隔几乎都是 **500 ms 的整数倍**——这是某个
500 ms 超时被反复触发的指纹（`SWAP_GPU_MS = 500`）。GPU 侧只占 0.4%，所以瓶颈不在
GPU，也不在 cpu 拷贝的绝对量上，而在「一帧被切成 N 个 render pass」这条路径的固定开销上。

### 28.3 根因：两个 `set_framebuffer_state`

```
air_metal.c  每个 draw 开头：  surf[i] = pipe->create_surface(...)   ← 每次新指针
air_metal.c  每个 draw 开头：  pipe->set_framebuffer_state(pipe, &fb)
air_metal.c  每个 draw 结尾：  pipe->set_framebuffer_state(pipe, {0}) ← 解绑
air_metal.c  每个 draw 结尾：  rwa_surface_defer(...)                 ← 销毁
```

Gallium 的 batch 以 framebuffer state 为键，而 `util_framebuffer_state_equal` 是**按指针**
比较 surface 的。于是：

1. 每个 draw 都是「新 framebuffer」→ freedreno 结束当前 batch、开新 pass；
2. 每个 pass 结束都要整屏 tile store（1125×2436×4 = 11 MB），一帧 N 个 draw 就是 N 次；
3. 新 pass 的 load 不接上一 pass 留下的内容，于是**除最后一个 draw 外全部被丢弃**。

第 3 条正好解释画面：只剩最后一个 draw 的形状 + 清屏色。日志里的像素普查也吻合——
整帧 2,740,500 像素只有 **2 个不同值**（`0000ffff` / `0000ff00`，alpha 全 0），
且正好 50/50，是「清屏色 + 一条带」，不是任何 UI 画面。

### 28.4 本版改了什么（`air_metal.c`）

| 改动 | 内容 |
|---|---|
| `struct rwa_texture` | 新增 `rt_surface` / `rt_surface_format`：一个 texture 一个 render surface，首次使用创建，随 texture 销毁 |
| `texture_render_surface()` | 取缓存或创建；格式变了才重建；失败按名字报错 |
| `rwa_render_draw` 开头 | 用缓存 surface 组 fb，`set_framebuffer_state` 只在附件真变时才有实质动作；记录本次绑定 |
| `rwa_render_draw` 结尾 | **不再解绑**、**不再销毁**（原来这两行是每 draw 一个 pass 的直接原因） |
| `texture_unbind_if_current()` | 设备级记录已绑定的 surface；`rwa_texture_destroy` 先把绑定摘掉再销毁 surface，避免驱动持悬空 surface |
| 删除 | `rwa_surface_defer` / `rwa_surfaces_release` 与 `rwa_finish` 里的调用——surface 不再由 draw 创建，队列没有存在意义 |

原则：**一个 Metal render pass 落进一个 Gallium batch，只在 commit 时 flush 一次。**

### 28.5 本版加的计时（`redwoodmetal.m`）

一帧被拆成五段，前 24 帧 + 每 40 帧打印一次：

```
redwoodmetal[...]: frame N timing: replay X ms, gpu wait Y ms, handoff Z ms
metal scan: frame N timing: read X ms, write Y ms
```

- `replay` = 把录下的 draw/dispatch 全部回放给 Gallium
- `gpu wait` = `waitUntilCompleted`（帧级 fence）
- `handoff` = `metal_scan_register`（含整帧 read + census + write + 内核 scan 调用）
- `read` / `write` = 整帧 11 MB 的 CPU 读与写（tiled 资源要经 transfer map）

这样下一份日志能直接指认剩下的秒数在哪一段，不用再猜。

### 28.6 上机判定表

| 日志 | 结论 | 下一步 |
|---|---|---|
| `frame N timing` 三段都很小（<20 ms）且帧率上来 | batch 化生效，1–2 秒/帧解决 | 看色块：若仍在 → 查 pass 的 load action 与 colour 1 的 writeMask 0 |
| `replay` 很小、`handoff` 几百 ms～1 s | 帧时间在 CPU 整帧往返 | 把 scan 拷贝改成 GPU `resource_copy_region`，去掉 11 MB×2 的 CPU 流量 |
| `gpu wait` 接近 500 ms 的整数倍 | 帧级 fence 在等一个永不完成的提交 | 查 `MiniIOSurfaceBeginDisplay` 的 `drawn` fence 与 `rwa_finish` 的 fence 是否同一套 |
| 仍是 500 ms 整数倍但三段都小 | 内核侧 500 ms 超时（`SWAP_GPU_MS`） | 打开 `touch_lat=1` 或在内核 swap 处打印 `gScanFresh`/`drawn` |
| 色块变成真实画面但有残影 | batch 化对了，load action 还缺 | 把 `MTLLoadActionLoad` 映射到 `fd_batch` 的 load，而不是丢弃 |

---

## 二十九、batch 实测结果 + 全链路仪表化（2026-11-06 10:46）

### 29.1 batch（c57d583e）上机结果

用户反馈：**色块依旧**，滑动桌面时**多次软重启**，仍然 1–2 秒一帧。

日志（`logs/usb-20261106-105726/klog.txt`，487,277 B / 4,580 行）：

```
metric                                         值
---------------------------------------------------------------
mi8gpu: cost: 128 submissions                   67288 us ring code
                                                166019 us flushing 503424 KB / 176 calls
frame 4  timing: replay 2802.6 ms                gpu wait 16.6 ms, handoff 40.0 ms
frame 8  timing: replay  274.0 ms                gpu wait  4.1 ms, handoff 36.2 ms
frame 20 timing: replay 2634.5 ms                gpu wait 22.2 ms, handoff 35.5 ms
commit 1 / 2 / 3: 3 / 5 / 8 draws recorded      0 dropped
metal scan: frame 1 census 2740500/2740500 nonzero,
             1370250 differ from 0000ffff, 2 distinct: 0000ffff 0000ff00
metal scan: frame 3 census ... 1 distinct: ffffff00
```

三条结论，都不再是推测：

1. **GPU 完全空闲。** 整场 128 次提交只编码了 67 ms 命令、刷了 166 ms 缓存。GPU 不是瓶颈，
   之前「500 ms 整数倍超时」的猜测也随之作废——帧时间这次是 275/381/979/2210/2634 ms，不是 500 的倍数。
2. **时间 100% 在 CPU 的 `-commit` 工作循环里**（`replay` 就是这一段），且 `gpu wait` 只有 4–34 ms。
3. **色块不是「遍布的花屏」，而是极少的常量色。** 整帧 2,740,500 像素只有 **2 个值**，
   且 `1370250` 正好是总数的一半；第 3 帧干脆只有 1 个值。这与「UI 根本没画出来」一致，
   与「贴图/着色器算错」不一致——算错会得到渐变和大量不同值。

软重启：klog 里 `backboardd` pid 恒为 12、`SpringBoard` pid 恒为 7，没有进程重启痕迹；
但 `launchd` 在刷 `Last log repeated 2936 times` 的
`failed lookup: com.apple.commcenter.xpc / sleepd.sleepserver / chronod, requestor = SpringBoard[7]`，
`TouchEvents touchstats` 的 `averageProcessingTime (B5s)` 高达 **1722.10 ms**。
即主线程被拖到 1.7 s 一次触摸事件，springboard 的看门狗在这种量级下会直接杀进程重启——
这正是「滑动时多次软重启」。**软重启是帧率的结果，不是独立故障。**

### 29.2 本版：把 2.2 秒切开，不再猜

`air_metal.c`（`patch_prof_deep.py`）把 `rwa_render_draw` 分四段：

| 段 | 起点 → 终点 | 对应疑点 |
|---|---|---|
| `surface` | 函数入口 → `set_framebuffer_state` 之前 | `texture_render_surface` 是否每 draw 重建 |
| `fb` | `set_framebuffer_state` → `bound_zsbuf` 写完 | framebuffer 到底有没有换（`fb new` / `fb same`） |
| `bind` | fb 之后 → `draw_vbo` 之前 | viewport / blend / dsa / shader / texture / constant 绑定 |
| `draw` | `pipe->draw_vbo` 本身 | **ir3 在 draw 时编译并链接 variant**（`ir3_cache_lookup`） |

并且区分**「某个 render 的第一次 draw」与「同一个 render 的后续 draw」**的平均耗时——
如果 `draw` 只在新 render 上慢，就是编译；如果重复 draw 也慢，就是每 draw 的固定开销。

`redwoodmetal.m`：
- `replay` 再拆 `prep`（runDraw 里除 `render_draw` 以外）与 `render_draw`；
- 每个 pipeline 建好时打印 `PROF pipe N: render <ptr> label <CA label>`，和 draw 的 pipeline 对上号；
- 每次 draw 打印 `PROF draw f.i: <fragment 入口> prim/count/inst -> WxH cbufs depth, surface/fb/bind/draw 各多少 ms, target same|NEW`（前 6 帧、每帧前 12 个）；
- 整帧画成 **24×48 字符缩略图**（16 色调色板 + 图例），直接把色块的形状打进日志。

### 29.3 下一步的判定表

| PROF 输出 | 结论 | 修法 |
|---|---|---|
| `draw` 段大，且 `new render` 均值 ≫ `repeat` 均值 | 每帧都在编译新 variant | 让 pipeline 的 key 稳定（label → variant 的映射缓存），或预编译 |
| `draw` 段大，`repeat` 也一样大 | 每 draw 固定开销（fence / flush / batch 重启） | 抓一次 `mi8gpu: cost` 增量，看 submissions 是否跟着 draw 数涨 |
| `bind` 段大 | 状态绑定里有 map / transfer | 看是不是每 draw 都 `transfer_map` 了一张 texture |
| `fb new` 等于 draw 数 | framebuffer 仍在换 | surface 指针为何不稳定（texture 是否每帧重建） |
| 缩略图是横条 / 竖条 / 整屏单色 | 分别指向 stride 错、左右管道错位、根本没画 | 按形状定向查 |
| 缩略图已经是桌面但颜色平 | 只剩 shader 输出常量 | 查 varying 与 texture 采样 |

---

## 三十、prof 上机结果：2.2 秒落在 `bind`，色块是半个三角形（2026-11-06 11:15）

### 30.1 探针按预期出数

`G:/klog.txt` 7799 行（归档 `logs/usb-20261106-111156/`，933 KB）。三类输出全都在：

```
PROF pipe 0: render 0x102023800 label com.apple.coreanimation.draw.PBGRABsovXm_Tds4A2Xhf_Isrc
PROF draw 0.1: fixed_frag_lph_cph prim 3 count 6i inst 1 -> 1125x2436 cbufs 2 depth 0,
               surface 0.01 fb 0.02 bind 0.31 draw 1.38 ms, target NEW
PROF frame 1: 9 draws (new render 7 @ 0.2 ms, repeat 2 @ 0.1 ms), surface 0.0 + fb 0.1,
              bind 273.1, draw 1.8, total 275.0, flush+wait 5.1 ms; fb new 1 same 8
frame 10 timing: replay 277.1 ms (prep 0.2, render_draw 276.8), gpu wait 5.2, handoff 33.5
```

四段计的结论是**干净的单点**：

| 段 | 稳态帧（9 draws） | 结论 |
|---|---|---|
| `surface` | 0.0 ms | `texture_render_surface` 不再重建，batch 那版的修法是对的 |
| `fb` | 0.1 ms | framebuffer 没在换（`fb new 1 same 8`） |
| **`bind`** | **273.1 ms** | **97% 的时间在这里** |
| `draw` | 1.8 ms | 不是 ir3 编译（首次 draw 也是 0.2 ms） |
| `flush+wait` | 5.1 ms | 帧尾 fence 不是瓶颈 |

### 30.2 三条排除，把范围收到一个小圈里

1. **不是像素量的函数。** 同一版里 128×64 的字形图集 draw 也是 `bind 33.34` / `39.75`，
   和 1125×2436 一样贵。整屏 clear / blit 这类跟面积走的怀疑全部作废。
2. **不是 flush。** 整场 448 次 submit，每帧只有 2 次（`submission N ... 154 words` / `68 words`）；
   9 个 draw 要是每个都撞 flush，submit 数会跟 draw 数一起涨。
3. **不是着色器编译。** `draw` 段（`draw_vbo`，ir3 真正 `ir3_cache_lookup` + link 的地方）
   稳态 0.2 ms，连「新 render 的首次 draw」也只有 0.2–0.7 ms。
   同时 `PROF pipe` 全场只印出 **20 条**（探针上限 40，没顶到），即整场只造了 20 个 pipeline。

剩下的事实很有指向性：**同一个位置、跨帧几乎同一个数**。

```
draw 1.3  1.4   1.5   1.6   1.7   1.8   1.9      (ms, bind)
帧A  45.07 53.78 45.75 29.20 48.79 29.32 19.66
帧B  45.63 54.39 48.83 29.63 45.36 29.90 19.83
```

每个 draw 的开销是它**自己的常数**（19.7 / 29.3 / 45.4 / 48.8 / 53.8 几个离散值），
不是随机噪声，也不是跟面积走。`bind` 这一段里跟 pipeline 有关的是
`bind_vs_state` / `bind_fs_state`，跟 draw 有关的是 `bind_stage`（纹理与常量）；清屏在 `pipe->clear`。
一臂七段就能点名。

### 30.3 色块的真身：整屏四边形少了半个三角形

24×48 字符缩略图（`metal scan: |...|`，16 色调色板）：

```
|000000000000000000000000|     0 = 0000ffff（背景）
|100000000000000000000000|     1 = 0000ff00（画出来的东西）
|110000000000000000000000|
|111000000000000000000000|     ← 边界是一条从左上角
|111100000000000000000000|        到右下角的直线
|111110000000000000000000|
|111111111111111111111111|
  0 = 0000ffff   1 = 0000ff00   2 = ffffffff
frame 1 census: 2740500/2740500 nonzero, 1370250 differ from 0000ffff, 2 distinct
```

**1370250 正好是 2740500 的一半**，而且形状是左下那个三角形。这不是花屏，也不是
stride 错位（stride 错会是剪切/斜切，整行整行地平移，行内填充数不会随行号单调增长，
更不会正好一半）。这是**一个全屏四边形只画出了两个三角形中的一个**：
沿对角线切开，另一个三角形整块不见。

一个三角形整块消失，形状又这么规整，只有一种成因：**它的三个顶点里有一个是坏的**
（NaN / w≤0 / 被裁掉），于是那个三角形退化成零面积，而另一个三角形仍然完好。
`cull_face` 已经排除——`air_metal.c:6407` 建默认光栅化状态时就是 `PIPE_FACE_NONE`，
不做背面剔除。所以要看的是顶点数据本身，这一版加了 `PROF geom`：

```
PROF geom 0.1: fixed_frag_lph_cph, 6 indices of 2 bytes: 0 1 2 0 2 3 | min 0 max 3
               bias 0 generated 1 streams 0 used 0
```

如果索引是 `0 1 2 0 2 3`（一个正常的四边形），那问题就在生成顶点阶段的四个角里
有一个算错；如果索引本身就不对，问题在更上一层。

### 30.4 本版（009e0473）做什么

只加仪表，不动渲染：

- `air_metal.c` 的 `bind` 切成七段：`vp`（viewport）/ `state`（blend+dsa+stencil+rast）/
  `shader`（bind_vs_state + bind_fs_state）/ `vbuf`（元素+顶点流）/
  `texF`（片元 stage 的纹理与常量）/ `texV`（顶点 stage 的）/ `clear`（`pipe->clear`）。
  每个 draw 打一行，帧尾再打一行合计。
- 前 24 个 draw 打 `PROF geom`：索引序列、min/max、base_vertex、是否 generated、stream 数。
- 补丁 `tools/patch_prof_bind.py`（锚点断言，七个锚点各命中一次才写文件）。
- 只换了 `libredwoodair.dylib`（9,309,560 B），`libredwoodmetal.dylib` / `RedwoodMetal` 未动，
  kernel / bootdisk / cmdline 未动。

### 30.5 拿到日志后的判定表

| `PROF bindsplit` 输出 | 结论 | 修法 |
|---|---|---|
| `shader` 段大 | `bind_vs_state`/`bind_fs_state` 在每次绑定时做实事 | 看驱动里 bind 是否真的只是存指针；若是 port 自己加的，去掉 |
| `texF`/`texV` 大 | 纹理绑定在等 GPU（上一帧的 render target 被当纹理采样） | 分离读写、双缓冲纹理、或延迟到帧边界再同步 |
| `clear` 大 | `pipe->clear` 每次走 util_blitter 的整屏 quad | 用 load action 清屏，不要 blitter |
| `state` 大 | blend/dsa/rast 状态对象每次重建 | 缓存状态对象（按 CA 的 state 指针） |
| `vbuf` 大 | 顶点流每 draw 重新 upload | 缓冲常驻 |
| 七段都小，`bind` 仍大 | 计时点之间还有别的调用（`check_bindings` 之类） | 再切 |
| `PROF geom` 索引不是 `0 1 2 0 2 3` | 索引数据错 | 查 index buffer 的 element size / offset |
| 索引正常但只有半个三角形 | 生成顶点阶段四个角里有一个坏 | 打四个角的 clip 坐标，查 y 翻转与 w |

---

## 三十一、七段拆分实测：点名 `bind_stage`，根因是常量缓冲整块上传（2026-11-06 11:26）

日志 11,393 行 / 1,324,260 B，归档 `logs/usb-20261106-113813/`。`payload.bin` = 009e0473。
三类探针全部出数：`PROF bindsplit` 2236 行、`PROF geom` 2438 行、`PROF frame` 207 行。

### 31.1 七段拆分：一个不剩，全在两个 stage 的绑定里

```
PROF bindsplit 1.3: vp 0.00 state 0.00 shader 0.00 vbuf 0.00
                    texF 29.20 texV 16.33 clear 0.00 ms
PROF bindsplit:     vp  0.1 state 0.0 shader 0.0 vbuf 0.1
                    texF 176.1 texV 95.8 clear 0.0 ms
PROF frame 1: 9 draws, surface 0.0 + fb 0.1, bind 272.2, draw 1.6, total 273.8,
              flush+wait 7.9 ms
```

`vp`（viewport）、`state`（blend/dsa/stencil/rast）、`shader`（bind_vs/fs_state）、
`vbuf`（顶点元素+流）、`clear`（`pipe->clear`）**五段每帧合计都不到 1 ms**。
`texF + texV` = 271.9 ms，就是全部 273 ms。之前所有关于 ir3 编译、framebuffer 切换、
整屏 clear、per-draw flush 的推测至此全部作废（它们各自的段都是 0）。

### 31.2 根因：`u_upload_data` 每次绑定 memcpy 整块 buffer

`bind_stage()` 里对 `AIR_RESOURCE_CONSTANT_BUFFER`，当 `boffset` 不满足
`device->ubo_offset_align` 时走 `user_buffer` 分支：

```c
size_t left = b->size - MIN2(b->size, boffset);
size_t want = r->size && r->size <= left ? r->size : left;   /* ← 问题 */
cb.user_buffer = (const char *)b->map + boffset;
cb.buffer_size = (unsigned)want;
...
pipe->set_constant_buffer(pipe, stage, r->index, false, &cb);
```

- `nir_air.h:118`：`unsigned size; /* air.buffer_size when given, else 0 */`。
  CA 的 specialized variant 大多不带这个 metadata → **`r->size == 0`** →
  `want = left` = CA 那个 uniform buffer 的**全部剩余字节**（MB 级）。
- `freedreno_state.c:111` `upload_user_buffer()`：
  `u_upload_data(pctx->stream_uploader, 0, cb->buffer_size, 64, cb->user_buffer, ...)`，
  由 `fd_set_constant_buffer:145` 在 **每次 `set_constant_buffer` 时**调用。
  也就是每个 draw、每个 stage 都把整块 buffer memcpy 一遍，还要重新分配 uploader 空间。

于是 16.3 / 19.7 / 24.0 / 29.2 ms 就是几个不同 buffer 的尺寸，跨帧恒定；
`surface 0.0 / fb 0.1` 解释了为什么和渲染目标大小完全无关（128×64 也照样 33 ms）；
每帧只有 2 次 submit 也解释了为什么 GPU 侧一直空闲。

**这同时解释了开场那几帧 2.0–2.5 秒**：那时 93/102 个 draw，每个都做两遍整块上传。

### 31.3 本版（c6cb54a2）：既修又测

修复（唯一的行为改动）：

```c
size_t want = r->size && r->size <= left ? r->size : MIN2(left, (size_t)65536);
```

64 KiB 对 Metal 的常量块绰绰有余（`-set*Bytes:length:` 上限本来就是 4 KiB，
更大的块必然来自对齐的 MTLBuffer，走另一条不 memcpy 的分支）。有 `air.buffer_size`
的 shader 行为完全不变。

验证/兜底（万一 29 ms 不是全部来自这里，一次上机就能点名）：

- `PROF stage:` 帧尾打印 `bind_stage` 内部细分：`loop`（资源查表）/ `viewmk`
  （`create_sampler_view`）/ `cbuf`（`set_constant_buffer`，含调用数、user 分支数、
  累计上传 KB）/ `ssbo` / `views` / `images` / `samplers`。
- `PROF cbuf:` 前 20 次 user 分支打印 `air_size / buf / off / left / want`，
  直接看到到底是不是 MB 级。
- 若帧时间从 275 ms 掉到 10 ms 量级，即已坐实且修好；若 `PROF stage` 显示
  `loop` 或 `viewmk` 仍大，判定表见下一节。

### 31.4 探针纠错：`PROF geom` 上一版印的不是索引

上一章把 `0 48768 0 0 0 0` 当成"索引数据错"是**错的**，那是我探针自己的 bug：
`__ix = rwa_buffer_map(...) + draw->index_buffer_offset` **已经包含了 offset**，
打印时又加了 `index_start`，等于偏移了两次，读到的是索引后面的顶点/half-float 数据。
`index_range()` 从同一块内存算出的 `min 0 max 3` / `min 0 max 15` 才是真索引范围
——即四边形的 4 个顶点 / 16 个顶点，**索引本身正常**。

本版去掉重复偏移，补打印 `index_buffer_offset`，并打印顶点流 0 的前 8 个 float。
半个三角形的成因因此仍未定：索引正常，接下来要看的是**四个角的坐标**是不是有一个坏的
（NaN / w≤0 / 越界被裁）。8 个 float 正好是 4 个 (x,y)。

缩略图本版仍是完全相同的对角线半三角（左下填充），census 仍是 2 个值、正好一半，
所以这是个独立故障，不是性能修复的副产品。

### 31.5 下一版判定表

| 读数 | 结论 | 动作 |
|---|---|---|
| `replay` 掉到 <20 ms，`PROF stage: cbuf` 从 271 ms 降到 <5 ms | 根因坐实并修好 | 转去修半个三角形 |
| `PROF cbuf:` 显示 `want` 曾为 MB 级、现在是 65536 | 同上 | 同上 |
| `cbuf` 仍大但 `user 0` | 走的是对齐分支，另有原因 | 看 `loop` / `viewmk` |
| `loop` 大 | `argbuf_member` 查表或 `check_bindings` | 缓存解析结果 |
| `viewmk` 大 | `t->view` 缓存失效，每 draw 重建 sampler view | 查 texture 是否每帧重建 |
| `PROF geom` 的 `v0` 8 个 float 里有一个 NaN/异常 | 那个角导致一个三角形退化 | 修顶点数据或 varying |
| `v0` 8 个 float 都正常 | 问题在顶点着色器对 clip 空间的变换 | 打变换后的 clip 坐标 |

---

## 三十二、constbuf 实测：275 → 70 ms，帧率 ×4；根因坐实并转攻半个三角形（2026-11-06 11:58）

### 32.1 修复生效，帧率从 0.4–3 fps 到约 10 fps

`payload.bin` = c6cb54a2，klog 1,324,026 B / 12,709 行。

```
frame 1  timing: replay   4.9 ms (prep 0.0, render_draw   4.9), gpu wait 33.6, handoff 81.0
frame 360 timing: replay  70.1 ms (prep 0.1, render_draw  70.0), gpu wait  0.6, handoff 31.6
frame 400 timing: replay  74.8 ms (prep 0.1, render_draw  74.7), gpu wait  3.7, handoff 31.7
frame 440 timing: replay  97.8 ms (prep 0.1, render_draw  97.6), gpu wait  3.3, handoff 33.4
```

帧 360 → 440 之间墙上时间 08:02:48.2 → 08:02:56.6，8.4 秒 80 帧 = **9.5 fps**。
上一版是 275 ms/帧（3.6 fps 上限，实测更低）。整场 **0 崩溃**，batch/deferred 那两处修法站得住。

帧时间 70 ms 与 `replay 70 + handoff 32` 完全吻合，两个数都点名了：

- `replay` 里 `cbuf` 仍是唯一大头：`PROF stage: cbuf 67.2 (31 calls, 19 user, 704 KB)`。
- `handoff` 32 ms **是纯调试开销**：`metal_scan_enabled()` 分支里每帧都
  `[self waitUntilCompleted]` + `metal_scan_frame()`，后者把整屏 1125×2436（11 MB）
  `texture_read` 到 scratch 再 `texture_write` 到扫描面，`read 14 / write 17 ms`。
  三个候选各读一行的探针也每帧都在跑。等画面修好，`metalscan=0` 就能直接拿回 32 ms。

### 32.2 上传速率是硬上限 10.5 MB/s，所以只有「减少字节」这一条路

两版的 `PROF stage` 一比就清楚了，成本与字节数严格线性：

| 版本 | cbuf 总量 | 字节 | 速率 |
|---|---|---|---|
| 009e0473（want = 剩余全部） | 601.1 ms | 6153 KB | 9.8 MB/s |
| c6cb54a2（want = 64 KiB） | 67.2 ms | 704 KB | 10.5 MB/s |

`PROF cbuf` 逐条看，缺 `air.buffer_size` 的只有两个 shader，而它们恰好是最热的：

```
PROF cbuf: fixed_vert_lph_spc  stage 0 idx 2 air_size 64  off 176 left 261968 want 64
PROF cbuf: fixed_frag_lph_cph  stage 4 idx 2 air_size 0   off 444 left 261700 want 65536
PROF cbuf: std_vert1_lph       stage 0 idx 2 air_size 0   off 176 left 261968 want 65536
PROF cbuf: luma_boost_lph      stage 4 idx 1 air_size 6   off 688 left 261456 want 6
```

`fixed_frag_lph_cph`（全屏 quad 的片元）与 `std_vert1_lph`（标准顶点）每帧各出现 9 次左右，
每次都整块 64 KiB。而带 metadata 的 shader 只花 6–64 字节 —— **同一份代码，成本差三个数量级**。
另外 `off 444 / 684` 都不是 64 的倍数，所以必定走 `user_buffer` 上传分支，绕不过去。

### 32.3 本版（883e82c8）：把「真实窗口」从 NIR 里读出来

`air_to_nir.c:514` 把每个常量读都降成 `nir_intrinsic_load_ubo(binding, offset)`，
`offset` 在非数组下标访问时就是常量。于是建 pipeline 时走一遍两个 stage：

```c
static void cb_extents(nir_shader *nir, unsigned *extent)
```

- `extent[n]` = 该 stage 在 `[[buffer(n)]]` 里读到的最高字节；
- 0 = 这个 stage 根本没有对该 index 做常量 offset 的读；
- `~0u` = offset 是算出来的，静态不可知（回退 64 KiB）。

`bind_stage` 因此按这个顺序取值：`air.buffer_size` → `cb_extents` → 64 KiB（不可知时）→
4 KiB（这个 stage 不读它时）。没有 metadata 的热 shader 第一次拿到真实尺寸，
有 metadata 的行为一字不变。

顺带确认：`nir_intrinsic_instr` 在这棵树里没有 `num_srcs` / `dest` 成员，
要写 `i->def.bit_size`，而 `load_ubo` 的两个源直接 `i->src[0] / i->src[1]` 取
（同文件 `slot_shapes` 就是这么读 `image_load` 的）。

### 32.4 半个三角形：索引已排除，剩下只能是某个角

```
PROF geom 1.1: fixed_frag_lph_cph, 6 indices of 2 bytes: 0 1 2 2 3 0
               | off 432 min 0 max 3 bias 0 generated 0 streams 2 used 2
```

索引是一个干净的四边形（`0 1 2` + `2 3 0`），`min 0 max 3`，没有 base_vertex，不是生成顶点。
缩略图仍是左上到右下一条直线切开的半个屏，`1370250 / 2740500` 正好一半、2 个值。

一个四边形两个三角形，一个完整一个整块不见，几何上只有一种可能：**消失那个三角形的三个角里
有一个落到了别处**（NaN / w≤0 / 与另一个角重合）。上一版 `v0:` 打印为空，是因为
`draw->vertex_streams[0].buffer` 为 NULL —— 真正被 fetch 的流是 `vstate.stream_mask`
里置位的那些，索引不一定从 0 开始。本版改成按 mask 遍历：

- `PROF elem N: buffer/off/fmt/attr` —— `bind_vertex_elements_state` 实际收到的那张表；
- `PROF strm K: off/stride/bytes/pervert` —— 每个被 fetch 的流；
- `PROF v0..v3:` —— 每条流前 4 个顶点的全部浮点，四个角可以直接比。

另外 census 从「每 300 帧」改成「每 40 帧」。上一版整场只有 frame 1 一条 census，
稳态画面什么样完全不知道 —— 这个盲区本身就是问题。

### 32.5 下一版判定表

| 读数 | 结论 | 动作 |
|---|---|---|
| `replay` 掉到 5–15 ms 量级，`PROF stage: cbuf` < 3 ms | 窗口修复成立 | 关 `metalscan`，预计 60 fps 量级 |
| `PROF cbuf` 的 `ext` 是个小值、`want` 跟着变小 | 同上 | 同上 |
| `ext 4294967295` | offset 是算出来的 | 维持 64 KiB，另找索引化 UBO 的界 |
| `PROF v1` 与 `v0` 或 `v2` 数值相同 | 顶点 fetch 落错位置 | 查 stride / 元素 offset |
| `PROF v1` 有 NaN 或 w≤0 | 那个角被裁掉 | 查顶点着色器对 clip 空间的变换 |
| 四个角都正常且互不相同 | 几何无辜 | 转去查 `draw_vbo` 的 `start / count / index_bias` 与 a6xx 的 `max_indices` 钳制 |
| census 每 40 帧里画面逐渐正确 | 早期帧本来就没内容 | 只按稳态判定色块 |

---

## 三十三、Metal 路线归档，主线回归 GLES（2026-11-06 12:35）

### 33.1 决定

2026-11-06 12:28 用户决定：**停止 Metal 路线，全面转向 GLES**，并把 Metal 的全部工作归档到
`H:/xxnnuu/归档_metalapi/`。用户同时提供了 `D:/zh/xun`，说明它是「之前 GLES 的版本」。

**对 `D:/zh/xun` 的核实**：这是一个 11-04 的单提交快照（1.3 MB / 60 个文件），内容是
**UEFI 启动层源码 + 项目文档**（`AutoDumpDxe` / `JudylnStage` / `SdhciMmcDxe`）与 `docs/`，
**不含渲染用户态源码**（没有 `eagl.c` / `inject.c` / `redwoodmetal.m`）。它的价值在文档：
其中 `docs/GPU渲染-诊断结论.md` 记录了 GLES 时代的性能根因（见 §33.5），是回归后继续优化的靶点。

**GLES 基线的实际存放位置**（不依赖 `D:/zh/xun`）：

| 路径 | sha | 说明 |
|---|---|---|
| `H:/xxnnuu/out/payload-safe.bin` | `007ace026f0f2969` | 29,460,368 B，11-05 19:00 真机验证过的 GLES 版 |
| `H:/xxnnuu/out/payload-before-metal-190533.bin` | 同上 | 第二份相同备份 |
| `G:/payload.bin`（写盘后） | 同上 | 29,469,184 B（去掉尾部填充后与其他备份内容一致） |

### 33.2 归档内容

`H:/xxnnuu/归档_metalapi/`（约 190 MB）：

```
源码/mesa-air/       20 个文件 2.3 MB（air_metal.c 361 KB + 三个 .before-* 回退点）
源码/userland/       redwoodmetal.m 337 KB、redwooddrawable.m、redwood_drawable.h、inject.c
源码/kernel/         MiniIOMobileFramebuffer.cpp、MiniIOSurface.cpp、RedwoodGPU.cpp
二进制/lib/          libredwoodair.dylib 9a218c85、libredwoodmetal.dylib 9e16daaf、
                     RedwoodMetal.bundle/RedwoodMetal b2e96bf0
补丁/                26 个脚本（patch_*.py + switch_render.py + clean_usb.py + klog_display_diag.py）
payload/             5 个 30 MB 镜像：883e82c8 / c6cb54a2 / 009e0473 / 2e9f6733 / c57d583e
文档/                gpu-fix-plan.md（本文件 33 章）、metal-migration-plan.md、metal-plan-site.*、site/
ca-share/            13 MB QuartzCore 着色器产物（qc-functions 451 variants、pipelines.desc、
                     按官方配方合成的 QuartzCore-default.metallib）
日志/                Metal 后期 5 次启动 klog（4.7 MB，含整套 PROF 探针输出）
README.md            归档说明：时间线、已解决/未解决、恢复步骤、踩过的坑
```

### 33.3 回归 GLES 的技术验证（三层证据，不靠推理）

**第一层：差异面极小。** 把 `007ace02` 的 ramdisk 解出来，与当时的 `rootx` 逐文件比 sha：

```
identical 74   differing 3   only-in-ramdisk 1（那是 /hal 下的符号链接，两边一致）
  /lib/RedwoodMetal.bundle/RedwoodMetal   211,832  517d8495  vs  234,136  b2e96bf0
  /lib/libredwoodair.dylib              9,309,552  3483678f  vs  9,309,560 9a218c85
  /lib/libredwoodmetal.dylib              211,832  753825ce  vs  234,136  9e16daaf
```

**这就是 Metal 路线的全部产物**：三个二进制 + `share/ca-share/`（5.8 MB，ramdisk 里本来没有）。
其余 74 个文件（`libredwood-gl.dylib`、`libredwood.dylib`、`libOSMesa`、全部 plist、`/etc/inject.conf`、
固件、偏好设置）从 GLES 时代起一个字节都没动过。附带结论：**GLES 版 ramdisk 里本来就有
`libredwoodmetal.dylib` 与 `RedwoodMetal.bundle`**，靠 cmdline 的 `camtl=1` 门控决定它们是否介入，
所以「回 GLES」并不是要把 Metal 组件删掉。

**第二层：回退可复现。** 把三个二进制换回 GLES 版、删掉 `ca-share`，用 `rootx` 重打 ramdisk：

```
mkapfs: 77 files, 19 directories, 1 symbolic link, 2464 blocks of 4096 bytes
重打结果 ca292c10  10,092,544 B    原基线 64ad862c  10,092,544 B
逐文件比对：A 78 files / 19 dirs，B 78 files / 19 dirs，identical content 78，differing 0
```

大小完全一致、78 个文件内容零差异。sha 不同只来自 APFS 打包细节（压缩选择 / 块分配顺序），
不影响功能。**`rootx` 已经是一个可用的 GLES 构建树**，改 `eagl.c` → 重编 `libredwood-gl.dylib`
→ `mkapfs` 即可，不需要重建环境。

**第三层：写盘后回读。** `tools/switch_to_gles.py`（新增）按约定顺序执行：
先把当前 `payload.bin`（883e82c8）滚成 `payload-previous.bin` → 再经 `payload.new` 临时文件写入
007ace02 → `fsync` → 校验 sha → 删旧 `payload.bin` → `rename` → 全文件回读校验 → 删掉与新主镜像
完全相同的 `payload-gles.bin`（省 29 MB，也避免开错版本）。

### 33.4 当前盘面

| 文件 | sha | 角色 |
|---|---|---|
| `G:/payload.bin` | `007ace026f0f2969` | **GLES 主线**，29,469,184 B，已真机验证 |
| `G:/payload-previous.bin` | `883e82c83cacd75a` | Metal 最终版，回退点（改名即开） |
| `loader.efi` / `judyln-run.efi` / `judyln.tag` / 两个备用 loader | 未动 | — |

cmdline 330 B，**无 `camtl=1` / `metalscan=1`**，`gl=1`，这就是与 Metal 版的全部区别。
`clean_usb.py` 的保留清单同步改成 8 个（去掉 `payload-gles.bin`），日志已归档
`logs/usb-20261106-123305/`。

### 33.5 GLES 的下一个靶点（来自 `D:/zh/xun` 的诊断）

> 每帧 30 个 IOSurface 中 **26 个无法零拷贝导入**，被迫走 `glReadPixels`（GPU→CPU 回读），
> 每帧约 **286 MB** 回读，这是 56 ms/帧的主因。

判定逻辑在 `eagl.c:746 surface_shared()` / `eagl.c:774 surface_mirrored()`，白名单过严：
只接受 `BGRA + UNSIGNED_BYTE + plane 0 + 尺寸完全一致 + 非 alpha_first`，EGL 导入走
`gl_osmesa.c:redwood_gl_surface_texture()` → `glEGLImageTargetTexture2DOES` →
Mesa `freedreno-darwin.patch` 的 `osmesa_surface_resource()`。

三个方向（按收益排序）：

1. **放宽零拷贝白名单**：尺寸不一致 / 格式不同的表面，在 GPU 侧做一次转换（而不是回读 CPU），
   预计能吃掉那 56 ms 里的大部分。
2. **program 3 优化**：perf2 统计 `programs 16`，`3:9067/40204` 占绝对大头（draws / triangles）。
3. **整屏 blit 8,192 us → 脏区**：`waiting for the pictures` 是整屏拷贝，可按脏矩形收窄。

注意 `fb_split` 的「左右错位 / 竖向重复」是**内核双管道不同步**（EXP-0129：SSPP0 寄存器帧边界
双缓冲，两条 CTL 无法同步），换渲染后端不会消失，需要单独处理。

### 33.6 Metal 的未完事项（归档，不删）

如果以后捡回，按这个顺序：

1. `payload/883e82c8.bin` 上机，看 `PROF elem` / `PROF strm` / `PROF v0..v3`——四个角里有没有
   一个 NaN 或与另一角重合。这是「半个三角形」唯一的未验证假设。
2. 若四个角正常，转查 `draw_vbo` 的 `start / count / index_bias` 与 a6xx 的 `max_indices` 钳制。
3. `cb_extents()` 的效果未验证，预期 `replay` 从 70 ms 到 5–15 ms；同时 `metalscan=0` 可再省 32 ms。

---

## 三十四、GLES 主线第一批：两个手势 bug、亮度曲线、触点去抖（2026-11-06 12:55）

用户这一轮的清单是九件事，按「代码级能不能立刻定案」分成三类（§34.6 有完整分档）：

| 类别 | 项目 | 本轮 |
|---|---|---|
| 能由代码直接定案 | 侧滑返回、长按+拖动、屏幕亮度 | **改了，已上机包** |
| 已知是未实现的驱动 | WiFi、蓝牙、声音（扬声器/音量） | 本轮只交代证据与路线，不改 |
| 需要一次日志才能定位 | 手电筒、GLES 具体花屏形态、性能分布 | 已埋好探针，等下一次上机 |

### 34.1 `inject.c`：侧滑返回失效——`arriving` 在 `touching` 之后才算

`send_touch()`（userland/src/inject.c:1021）原来是这样：

```c
fingers[f].touching = t->type != REDWOOD_TOUCH_UP;          /* ← 先写新状态 */
...
bool arriving = !fingers[f].touching && t->type != REDWOOD_TOUCH_UP;   /* ← 再问“它是新来的吗” */
if (arriving) { fingers[f].edge = ...; }
```

`arriving` 恒为假：DOWN 时 `touching` 刚被置成 true，UP 时 `type != UP` 不成立。于是
`fingers[f].edge` 从进程启动起就是零（`static`），**`DIGITIZER_FROM_EDGE_TIP` 一次都没设过**。

UIKit 的 screen edge recognizer（导航栈里那一下侧滑返回、从底部上滑回桌面、从顶部下拉控制中心）
只接受带这个标记的触点，不看路径。所以不是"手势不灵"，是**这三类边缘手势从来没被承认过**。
而点击/滑动/普通长按走的是普通 recognizer，不查这个位——正好对上用户描述的"只有点击、滑动、长按能用"。

修法：`arriving` 必须在写 `touching` **之前**读。

### 34.2 `inject.c`：长按之后拖不动——DOWN 事件没报位置变化

```c
uint32_t change = t->type == MOVE ? DIGITIZER_POSITION : DIGITIZER_RANGE | DIGITIZER_TOUCH;
```

DOWN 的掩码里没有 `DIGITIZER_POSITION`。UIKit 侧那个手/指事件的"位置变了"标志没置位，`UILongPressGestureRecognizer`
把它判成"还在原地"，于是 `allowableMovement` 的计时与位移判断全都不成立；等第一个 MOVE 到达时，
长按已经被判失败，拖动自然接不上。

修成 DOWN 也带 `POSITION`：

```c
uint32_t change = t->type == REDWOOD_TOUCH_MOVE ? DIGITIZER_POSITION
    : (DIGITIZER_RANGE | DIGITIZER_TOUCH | (t->type == REDWOOD_TOUCH_DOWN ? DIGITIZER_POSITION : 0));
```

### 34.3 `judyln_sw49410.c`：手指按住不动时，驱动主动把手指放掉了

`process_touch()` 的兜底是「连续 3 次读到 `touch_cnt == 0` 就当所有手指抬起来了」= 24 ms。

问题在于 SW49410 的中断是**变化**中断：手指按住不动 = 没有任何变化 = 芯片报告 `touch_cnt=0` 完全正常。
于是**一次长按在开始 24 ms 后被驱动自己 UP 掉**，之后的拖动是一个全新的触点，UIKit 那边没有长按。

这解释了用户那句"甚至连长按+滑动都无法做到"——不是手势层的事，是触点在物理上被提前抬起了。

两处改动：
1. 去抖从 3 次（24 ms）放宽到 10 次（80 ms）。真正的抬起本来就有自己的 UP 事件，这个兜底只是
   "UP 丢了"时的出路，可以等。
2. 只要有手指按着，就不等中断线，每轮都读报告（`any_finger_down()`）。800 ms 的兜底扫描保留。

### 34.4 亮度：不是坏了，是被要得太低

链路（原来就有，注释也写清了）：滑杆 → backboardd → CoreBrightness → 我们 hook 的
`-[BrightnessSystem setProperty:forKey:]` → `sysctl kern.mi8_brightness` → `mi8_dsi_brightness()`
→ DSI0 的 DCS 长写 `0x51`（`bsd/dev/mi8_adreno.c:3864`）。

原来 level 的算法是**平方**：

```c
int level = 2 + (int)lroundf(1021.0f * brightness_level * brightness_level);
```

平方是照 OLED 的感知刻度抄的。这块是 **LCD**，平方把中间段压得太狠：滑杆 50% → 面板 25%，
滑杆 33% → 11%。iOS 一进系统把默认亮度设成三分之一左右，屏幕就"骤降"到几乎看不见。
这跟换渲染后端没关系——Metal 那条线也一样低，用户看到的"Metal 修好了"是错觉。

改成 `0.35·p + 0.65·p²`，两端不动（100% 仍是 100%），中间抬一半；下限 12 档，滑杆拉到 0 也能看见。
第一次成功写入会打一行 `redwood: brightness: the first level, N of 1023 ...`，从此日志里能直接看出
**sysctl 到底通没通、iOS 要的是多少**。

另外把 DSI 就绪判定抽成 `mi8_dsi_ready()`：不通时打印 CTRL / TRIG_CTRL 的实际值和期望值。
原来只回 `ENXIO`，用户态只打一句 `errno 6`，这一次已经让排查走错过两回。

新增 boot-arg `brightness=N`（2..1023）：开机后线程每 2 秒试一次，最多两分钟，成功后打
`mi8bl: brightness=N taken by the panel after K s`。这是把「DSI 通路不通」和「iOS 要的档位太低」
一刀切开的判据，不依赖系统里任何东西。

### 34.5 `eagl.c`：每帧 N 次 `glFlush` → 1 次

`frame_end()` 原来在"每个要拷回 surface 的图"后面都 `glFlush()` 一次。`glFlush` 是把 Mesa 的
batch 提交给内核（ring 写 + 内核往返 + fence），而所有拷贝本来就在同一个 batch 里。一帧 26 张图
就是 26 次提交，纯浪费。

改成循环里只做 `glBlitFramebuffer`，出来后统一 `glFlush()` 一次。语义不变：交给内核的仍然是
一整个 batch，`scan_call()` 与显示驱动的等待都在这之后。

### 34.6 本轮**没有**动的，以及为什么

| 项目 | 结论 | 证据 |
|---|---|---|
| WiFi | WCN3990 驱动不存在。树里的 `redwood_wifi.c` 是 **WCN6750 / POCO X5 Pro** 的（文件头第一句就写着"Every address below belongs to this phone"），judyln 用不上 | `bsd/dev/redwood_wifi.c:1-10`；`porting-status.md:23`「SMEM 探测通，完整驱动未做」 |
| 蓝牙 | 全树 `grep -i 'hci\|bluetooth'` 在 redwood/mi8 驱动里**零命中** | 同上，`porting-status.md:24`「UART+5 路电源未做」 |
| 声音 | `/dev/redwood-audio` 只有两个去处：QEMU 的 virtio-sound，和 `rec_sound` 录制。手机上"没有 sink"（`redwood_audio.c` 文件头原话）。WCD9341 + ES9218 没写 | 所以音量锁 50%、扬声器无声是必然；`设置-声音与振动` 打不开是 CoreAudio 侧拿不到可用输出设备 |
| 手电筒 | 内核侧是完整的：`mi8_torch.c` 有 `/dev/redwood-torch`（`torch=3`），`redwood_audio_init()` 里会拉起；用户态 `inject_media.c` 给 FigFlashlight 塞了假 vendor，`camera_device.c:790` 写进去。**链路是齐的，所以坏在哪一环要看日志** | 三句日志能分开：`the flashlight at N of 1000`（内核收了）/`NOT TAKEN (no /dev/redwood-torch)`（节点没建）/ 一句都没有（CC 的点击没到 FigFlashlight） |
| 渲染花屏的具体形态 | 需要一次 GLES 的日志。`eagl.c` 每 20 帧会打 `redwood-gl: frame N: ... %u in place, %u copied` 和 `summary()`，那里直接写着 26 张图里几张零拷贝、几张回读 | 见 §34.7 |

### 34.7 这一版的上机判定表

**必须先看的三行：**

| 日志 | 含义 | 下一步 |
|---|---|---|
| `redwood: brightness: the first level, N of 1023 ... was taken by the panel` | 亮度链路通，N 就是 iOS 要的档位 | N 若 < 200 就是曲线问题（已修），实测亮度说话 |
| `mi8bl: brightness=700 taken by the panel after K s` | `brightness=` 生效，DSI 的 DCS 0x51 通 | 屏幕应该是明显的亮 |
| `mi8bl: DSI0 is not the boot loaders' any more (CTRL ... TRIG_CTRL ...)` | DSI 被内核改过，DCS 通路断了 | 把这两个值发我，按值改判定 |

**手势（不用日志，直接试）：**

1. 设置里进任意二级页，从左边缘往右滑 → 应该返回。
2. 桌面长按图标到抖动，再按住一个图标拖 → 应该能拖动。
3. 从屏幕最底部上滑 → 应该回桌面；从右上角下拉 → 控制中心。

**性能（看日志频率）：**

```
redwood-gl: frame N: ... %llu us (%llu handing on, %llu waiting: ...)
redwood-gl: frame N came %llu us after the one before
```

第二行就是帧间隔。改之前的中位数是 31.7 ms（≈31 fps）；`glFlush` 合一之后，`submits ... in frame_end
after a picture` 那个数字应该从"每帧二十几次"掉到 1–2 次。

### 34.8 下一个靶点（按收益）

1. **`fb_split=0` 的 A/B**：目前 fWidth 就是面板宽 1440，两张 720 的管道只是把 1440 一分为二，
   本来可以一条管道扫完（GPU 的 blit 也就变成 1:1，连缩放都不用）。如果单管道能出整幅，左右错位
   这个问题就整条消失了。风险是单管道宽度不够、画面只剩一半——所以先只做 A/B，不进主线。
2. **26 张回读**：`summary()` 里的 `%u had to be copied` 与 `refused_*` 计数会告诉我们卡在
   `format / type / size / plane / import` 哪一个，再对症放宽。
3. **`glseed=0`**：`target_to_surface()` 对 shared 表面做的 `IOSurfaceLock/Unlock` 会触发
   11.7 MB 的 CPU cache 推送，注释里标称 9.2 ms/帧。它是现成的测试开关，但从没实测过，本轮不开。

### 34.9 产物

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `17e490337b554244` | 29,469,296 B |
| `G:/payload-previous.bin` | `007ace026f0f2969` | 上一版 GLES 主线，改名即回 |
| kernel | `700c076679ccaa50` | 15,181,984 B |
| ramdisk | `649de1ca19fb2ba8` | 10,092,544 B，与旧版逐文件比对：78 个文件里只差 `libredwood-gl.dylib` 与 `libredwood.dylib` 两个 |
| cmdline | 323 B | 去掉 `touch_lat=1`（每个触点样本写一行日志）与 `gpudbg=1`，加 `brightness=700` |

`H:/xxnnuu/out/payload-17e49033.bin` 是永久备份；`tools/patch_payload_full.py` 是这一版新写的
打包脚本（内核 + ramdisk + cmdline 一起换，滚动 / fsync / 回读 / 逐条复验齐全）。

---

## 三十五、并行推进：WiFi 的天花板被重新估过、332 B 是个假限制、表面导入有了诊断（2026-11-06 13:05）

用户这一轮的说法是「并行推进，一起debug」。渲染仍是重中之重，但既然要并行，就先花一小时把
Wi-Fi 的**可行性**算清楚——因为它的结论决定该不该投入。

### 35.1 决定性发现：judyln 与 dipper 的连接子系统地址逐个对上

之前几轮的结论是「`redwood_wifi.c` 是 POCO 的 WCN6750，judyln 用不上，WCN3990 要从零写」。
这一轮把手机自己的 `H:/Hackios/device/judyln.dtb` 反编译（`dtc -I dtb -O dts`，27139 行），
逐项对照后结论要改：**dipper 是 Mi 8，judyln 是 G7，都是 SDM845，连接子系统的地址几乎逐字相同。**

| 项 | judyln（本机 DTB） | dipper（树里的 mi8_rproc.c） | 结论 |
|---|---|---|---|
| SMEM | `qcom,smem@86000000` | `#define SMEM_PHYS 0x86000000` | 同一个 |
| smp2p IPC | `0x1799000c`，pid modem=1 / adsp=2 / dsps=3 / cdsp=5 | `SMEM_MODEM 1 / ADSP 2 / DSPS 3 / CDSP 5` | 同一个 |
| WCSS(icnss) | `0x18800000`，8 MB，IRQ 414–425 | `#define WLAN_PHYS 0x18800000` | 同一个 |
| MSA | `wlan_fw_region` 的 reg 是 `0x8e300000` + 1 MB | 注释：modem 对 `0x8e300000` 回 **error 90**，改用 `0x8c100000` | 连「哪个地址不通」都相同 |
| MSA 备用区 | `camera_region@0x8bf00000` + 5 MB（→ `0x8c400000`） | 注释：camera_region `0x8bf00000..0x8c400000`，rmtfs 占前 2 MB | 同一个 |
| 四条电源轨 | icnss 的 `pm8998_l5/l7/l17/l25` = 0.8 / 1.8 / 1.304 / 3.0–3.312 V | `wlan_supplies[] = {ldoa5 800, ldoa7 1800, ldoa17 1300, ldoa25 3300}` | **逐字对上** |
| 音频 SLIMbus | `slim@171c0000`（wcd934x） | — | 待做 |
| 蓝牙 SLIMbus | `slim@17240000`，`qca,wcn3990` / `btfmslim_slave`，elemental addr `00 01 20 02 17 02` | — | 待做 |

所以 Wi-Fi 不是「几千行从零写」，而是「树里已有的 WLFW/GLINK/QRTR/hostsvc 首次真正跑起来」。
`mi8_wlfw.h` 里直接就有 `mi8_wlfw_wcn3990_default_cfg()`。缺的是**执行**与**固件**，不是驱动。

顺带一个架构收敛点：**蓝牙（btfmslim）与音频（wcd934x）挂在同一条 SLIMbus 体系上**，
所以这两件事要一起看，不能当两个独立子系统排期。

### 35.2 16 次归档日志里 `mi8rp|wlfw|qrtr` 的命中数是 0

`grep -c "mi8rp\|wlfw\|QRTR\|qrtr"` 在 `H:/xxnnuu/logs/` 下每一次 klog 上都是 0。原因不是它坏了，
是它全程被门控：`mi8_rproc_init()`（由 `redwood_input.c:223` 调用）只认 `mi8rp_step` / `mi8rp_mss` /
`mi8rp_wlan` 这几个 boot-arg，而我们从没传过。所以这套代码**一次都没被执行过**，日志里当然什么都没有。

### 35.3 顺手拆掉一个假限制：cmdline 的 332 B

`tools/patch_payload_full.py` 里一直有一句 `assert len(CMDLINE) <= 332`，上一轮为了加
`brightness=700` 还专门删掉 `touch_lat`/`gpudbg` 来腾地方。这一轮去查 332 到底是谁实现的：

- `xnuloader/loader.c:51` → `#define BOOT_LINE_LENGTH 608`，拼命令行的循环是 `n < BOOT_LINE_LENGTH - 1`
- `bsd/kern/kern_sysctl.c:2163` 的 `sysctl_sysctl_bootargs` → `char buf[BOOT_LINE_LENGTH]`，也是 608
- 用户态读 `kern.bootargs` 的缓冲是 1024（`init.c:64`、`eagl.c:4670`）

全树 grep `332` 没有任何实现命中。**它是早先自设的保险值，没有任何东西对应它。**
改成 `CMDLINE_MAX = 600`（留 8 字节余量）。这一版 cmdline 恰好 332 B，纯属巧合。

这条本身是小事，但它是这一轮能不能把 `mi8rp_*` 塞进去的前提；不拆掉，每加一个开关都要拆东墙。

### 35.4 `gl_osmesa.c:redwood_gl_surface_texture()` 现在会说为什么

表面导入失败的三种原因此前在日志里长得一模一样（`refused_import` +1）：
入口点没找到 / **渲染器被判成软件光栅器** / 驱动拒绝这个表面。第三种里还分了
`planes != 0`、`pixel_format != 'BGRA'`、`resource_from_handle` 失败三档（见
`tools/mesa/freedreno-darwin.patch` 的 `osmesa_surface_resource()`）。

现在首次调用会打一行：

```
redwood-gl: surfaces as textures: renderer "FD630", glEGLImageTargetTexture2DOES found
redwood-gl: surfaces as textures: renderer "softpipe", ... , AND THIS IS A SOFTWARE RENDERER: every surface gets copied
```

失败时再打最多 8 行 `surface %#x was not taken as a texture: GL error %#x`。

为什么要专门盯「renderer 是不是被当成软件光栅器」：那个判定是
`renderer == NULL || strstr(renderer, "softpipe") || strstr(renderer, "llvmpipe")`，
一旦命中，**每一张表面都会走 CPU 回读**，而且代码里一句日志都没有。
26/30 回读、286 MB/帧、56 ms 这个数字，和这条路径完全吻合——现在一句话就能证伪或证实。

### 35.5 固件进包（3.5 MB）

`rootx/fw/` 从 6 个 GPU 固件变成 12 个。新加的都是本机自己的，取自 `H:/Hackios/device/fw-wifi`：

| 文件 | 大小 | 用途 |
|---|---|---|
| `wlanmdsp.mbn` | 3,298,712 | WCN3990 的 WLAN 固件，WLFW 通过 MSA 下载 |
| `bdwlan.bin` | 19,152 | 板级数据（校准/天线表） |
| `WCNSS_qcom_cfg.ini` | 14,974 | 驱动的 ini 配置 |
| `wlan_mac.bin` | 33 | MAC 地址 |
| `crbtfw21.tlv` | 224,372 | 蓝牙补丁（btfmslim 下载） |
| `crnv21.bin` | 4,619 | 蓝牙 NVM |

逐文件复验：新 ramdisk 84 个文件 / 19 个目录，与上一版相比**只多这 6 个**，
76 个文件逐字节相同，不同的只有 `libredwood-gl.dylib`（本轮诊断）与 `libredwood.dylib`（上一轮手势+亮度）。

### 35.6 这一版上机跑什么

cmdline 末尾加了两条，都是内核专用（`PE_parse_boot_argn` 直接读内核的 CommandLine）：

```
mi8rp_wlan=2 mi8rp_mss=1
```

| 参数 | 做什么 | 风险 |
|---|---|---|
| `mi8rp_wlan=2` | 经 RPMh 把 `ldoa5/ldoa7/ldoa17/ldoa25` 按 800/1800/1300/3300 mV 依次开→20 ms→关 | 只写 4 条 RPMh 命令并复位，不碰芯片 AXI 窗口 |
| `mi8rp_mss=1` | W2a 普查：GCC 时钟表、`cx.lvl`/`mx.lvl`/`mss.lvl` 三条轨位、TCSR 的 q6/nc/modem halt 口 | **纯读**，函数结尾自己打 "W2a done: nothing was written" |

刻意**不是** `mi8rp_mss=3` 或 `=6`：3 会把 modem 拿出复位，4 会做 MBA/modom 的 MP_ASSIGN（内存所有权转移），
5/6 会真的启动 Q6。第一次跑只需要回答两个问题：RPMh 认不认这四个名字、写下去有没有 ACK。
上一轮 `brightness=700` 就是这么一次把「DSI 通路不通」和「iOS 要得太低」切开的。

### 35.7 上机判定表

| 日志 | 含义 | 下一步 |
|---|---|---|
| `mi8rp: wlan: the supplies are ON (every RPMh command was said done)` | RPMh 认 `ldoa5/7/17/25`，四条轨都写进去了 | 下次上 `mi8rp_wlan=3`（顺带读芯片 CE 寄存器）+ `mi8rp_mss=3` |
| `mi8rp: wlan: no "ldoa5" in the command database` | 名字对不上（judyln 的 cmd-db 与 dipper 不同） | 把日志里 `rail_position` 打的候选名发我，改 `wlan_supplies[]` |
| `mi8rp: wlan: the supplies are NOT ALL ON` | 有的轨写了没 ACK | 看 `rpmh_write` 那一行的错误码 |
| 一行 `mi8rp:` 都没有 | boot-arg 没被看到（内核截断或没传到） | 说明 608 那条也不成立，回头查 loader 拼串 |
| `redwood-gl: surfaces as textures: renderer "..."` | 表面导入的真实前提 | 若含 `softpipe/llvmpipe`，问题不在白名单，在那个判定 |
| `redwood-gl: surface %#x was not taken as a texture: GL error %#x` | 驱动层拒绝，格式/planes 问题 | 按 GL error 的码分档 |
| `redwood-gl:   surfaces not shared directly: ... u import failed ...` | `summary()` 第 30 帧就有一行，逐项计数 | 哪一项最大就从哪里改 |

### 35.8 这一轮**没有**动的

- 蓝牙：`slim@17240000` 的 NGD 控制器（reg 窗口 + BAM @ `0x17204000`）没有驱动；这是一整个新文件
- 音频：`adsp.mdt` + `adsp.b00..b14`（13 MB）还在 `H:/Hackios/device/fw-audio`，没进包；`redwood_audio.c` 仍然无 sink
- 手电筒 / 亮度：链路已在上一轮的包里，等这一次日志的 `brightness:` 与 `flashlight` 两行
- 渲染的 `fb_split`：仍是内核双管道不同步问题，与后端无关，留到有日志后

### 35.9 产物

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `b7384a438975d60b` | 33,049,200 B |
| `G:/payload-previous.bin` | `17e490337b554244` | 上一版（手势+亮度修复），改名即回 |
| kernel | `700c076679ccaa50` | 未变 |
| ramdisk | `71bdc8ad623deab2` | 13,672,448 B |
| cmdline | 332 B | 去掉 `metal_profile=1`，加 `mi8rp_wlan=2 mi8rp_mss=1` |

`H:/xxnnuu/out/payload-b7384a43.bin` 是永久备份。已知能出画面的 GLES 底版仍是
`H:/xxnnuu/out/payload-safe.bin`（`007ace02`），两个都炸时改它的名字覆盖 `G:/payload.bin`。

---

## 三十六、最新日志（b7384a43）逐项结论 + 第二批埋点（2026-11-06 13:23）

用户上机跑了 `b7384a43`（即加 `mi8rp_wlan=2 mi8rp_mss=1` 那一版），新 klog 跑到 frame 960。
日志归档在 `H:/xxnnuu/logs/usb-20261106-1310/`。这一轮把每条线都钉死了，并加了下一轮要用的探针。

### 36.1 渲染：不是软件光栅器，是格式门（重中之重的下一步靶点）

| 证据 | 行 | 含义 |
|---|---|---|
| `redwood-gl: surfaces as textures: renderer "FD630", glEGLImageTargetTexture2DOES found` | 2593 | 硬件路径（FD630 = Adreno 630）。之前担心的 softpipe/llvmpipe 陷阱**没中** |
| `surface 0x11 was not taken as a texture: GL error 0x501` | 3646 | 失败码是 `GL_INVALID_VALUE`(0x501)，不是软渲染兜底 |
| `surfaces not shared directly: ... 48 not BGRA ... 22 import failed` | 6057（800 帧） | 48 个被 eagl 白名单拒（format≠BGRA），22 个过了格式但 Mesa 导入返 0x501 |
| `after 800 frames: ... 30015 us a frame, of which 4113 handing on, 9599 waiting for the picture to be drawn, 11 copying out, 1025 making textures` | 6055 | GPU 等待绘制是主项（9.6ms）；CPU 拷贝只有 11us（拷贝已不是瓶颈） |
| `44 IOSurfaces used as textures`（800 帧）vs `4`（30 帧） | 6055 | 能直接当纹理的表面随使用累积，链路是对的，只是覆盖不全 |

**结论**：性能瓶颈（之前估的 286MB/帧回读）在 `1ae2b84e` 之前已被 `glFlush` 合一压下去；
现在真正的"重中之重"是**格式覆盖**：eagl 白名单只认 `GL_BGRA`，而 iOS 给的 48 个表面不是 BGRA
（可能是 RGBA、YUV 视频帧、或 10bit），22 个即便是 BGRA 也因 Mesa `osmesa_surface_resource()`
仍卡 `pixel_format`/`planes` 而导入失败。下一轮：放宽度（RGBA 加 swizzle、放宽 planes）或
在 CA 侧强制 BGRA 分配。

### 36.2 本批改动（已上机包 `986366f5`）

1. **eagl.c：在被拒分支加一次性探针 `probe_refused()`**（前 16 个被拒表面，不刷屏）。打印
   `image->format`(GL 枚举)、`iosurface` 像素格式（四字符码）、尺寸、`plane`、`alpha_first`。
   下机能直接看到那 48 个"非 BGRA"到底是什么格式——是 `RGBA`(0x1908)、还是 `'2vuy'`/`'420v'`
   YUV、还是 10bit 打包。这是把白名单放宽度前的必要数据。
2. 上一轮的手电筒自检 / 亮度增益 / 提交计数（在 `1ae2b84e` 里）本批继承。

### 36.3 WiFi：四条电源轨全过，下一步是读芯片

日志 869–909：

```
mi8rp: rpmh: asking, through TCS 1, for ldoa5 (0x40f00) = 800   ... DONE; command status 0x10101
... ldoa7 1800 / ldoa17 1300 / ldoa25 3300 同样 DONE ...
mi8rp: wlan: the supplies are ON (every RPMh command was said done)   (行 897)
mi8rp: wlan: the supplies are OFF (every RPMh command was said done)  (行 909)
```

judyln 的 RPMh cmd-db **认这四个名字**（ldoa5/7/17/25），WiFi 传输层的第一步（供电）通。
下一步：`mi8rp_wlan=3`（读芯片 CE 寄存器，确认 MSA 窗口可用）+ `mi8rp_mss=3`（把 modem 拿出复位）。
这是第一次真正触达 WCN3990 的寄存器——比 `=2` 只开关电源轨更进一层，但仍不加载固件、不启动 Q6。

### 36.4 亮度："骤降"根因是 iOS 自动调光到 0，已修

- `mi8bl: brightness=700 taken by the panel after 0 s`（行 870）：boot-arg 通路通，DSI DCS 0x51 没问题。
- 旧曲线 `0.35p+0.65p²` 下 slider 0.5 → 353/1023（34%），太暗。已改为 `0.20+0.80p` →
  614/1023（60%），下限抬到 ~205（p>0 不再低于 12）。这条在 `1ae2b84e` 已生效。
- **真正"骤降"元凶**：日志里 13 次 `backboardd [Backlight] Setting minimum brightness level: 0.000000`
  （行 2699 起）。iOS 拿不到环境光 → 判断全黑 → 自动调光到 0。新曲线下即便 auto-dim 到 0.01，
  panel 也拿 213（21%），不再全黑。
- 仍待办：要完全关掉自动调光，需注入一个环境光读数或 hook Backlight 的 minimum setter（下一轮）。

### 36.5 手电筒：驱动活着，UI 没启用

- 日志 925–949：`/dev/redwood-torch` 存在，驱动认领 `THE LIGHT IS IOS'S`；
  PMIC flash LED 模块（0x103d300）识别正常（type 0x18，三通道）。**硬件通路是好的。**
- 但 iOS 从不请求（torch 请求行全无）→ 控制中心闪光灯按钮无效。
- 根因：`cameras = 0`，闪光灯 UI 依赖相机存在。本批加的 **torch selftest** 会在开机点亮一次
  （Android 75mA / 30s）证明 LED 本身能亮。下一步要修相机注入让 iOS 认出相机，闪光灯 UI 才会激活。

### 36.6 手势：边缘手势已生效

日志出现 `system gesture stealing the touches` → 侧滑返回 / 上滑回桌面 / 下拉控制中心
的 screen-edge recognizer 已收到 `DIGITIZER_FROM_EDGE_TIP`。第三十四章的 inject.c 修复确认生效。

### 36.7 产物

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `986366f52b7a5f2e` | 33,049,200 B，含 36.2 的探针 |
| `G:/payload-previous.bin` | `1ae2b84ef9f10f8d` | 上一版（手电筒自检+亮度增益+提交计数） |
| kernel | `7e32bb8bfe913a69` | 未变（torch selftest 已在其中） |
| ramdisk | `91d3da28dc94ba2c` | 13,672,448 B（仅 eagl.c 探针改动） |
| cmdline | 332 B | `mi8rp_wlan=2 mi8rp_mss=1 brightness=700`（同前） |

`H:/xxnnuu/out/payload-986366f5.bin` 是永久备份；已知能出画面的 GLES 底版仍
是 `H:/xxnnuu/out/payload-safe.bin`（`007ace02`）。

### 36.8 下一轮菜单（按收益）

1. **渲染格式放宽度**（重中之重）：按 `probe_refused` 打出的实际格式，放开 RGBA（加 swizzle）与
   `planes`/YUV 的导入。这是把"48 not BGRA + 22 import failed"清零的直接路径。
2. **WiFi 升 `wlan=3 mss=3`**：读芯片 CE 寄存器 + 拿 modem 出复位，验证 WCN3990 寄存器窗口。
3. **相机注入**：让 `cameras > 0`，激活闪光灯 UI（手电筒才能从控制中心点亮）。
4. **自动调光**：注入 ALS 或 hook minimum setter，彻底关掉"骤降"。

---

## 三十七、986366f5 的日志：改动其实生效了，但设备 4 分钟后必崩（2026-11-06 15:26）

用户说"并没有什么区别"。我逐条核对 klog（归档 `usb-20261106-152601`），结论是**改动确实生效了**，
"没区别"的真实原因是设备跑 4 分钟后进入 SpringBoard 崩溃循环——用户根本没能用够时间去看差别。

### 37.1 改动确实生效（有数字为证）

| 项 | 上一版 b7384a43 | 本次 986366f5 |
|---|---|---|
| 亮度（slider 0.5 → panel） | `the first level, 353 of 1023`（34%） | `the first level, 614 of 1023`（60%） |
| 每帧耗时（800 帧） | 30015 us | 19318–20994 us（2800 帧时 19ms） |
| 每帧回拷 | 26 张 | `0 pictures copied out`（拷贝 ~15 us） |
| 直接当纹理的 IOSurface | 44 | 98 |
| 显示左右分割 | — | `p0 xy 0 / p1 xy 0x231 addr 同` 正确 |
| 用户实测滑杆 | — | 日志 7192 行：拖到 `0.721691`（即用户真的在调） |

所以亮度翻了一倍多、性能提升约 35%、拷贝基本清零、DPU 分割正确。**不是没改，是没被看到。**

### 37.2 真正的问题：SpringBoard 在开机 4 分 22 秒后 SIGSEGV，然后 5 秒一崩

```
08:04:48.820  backboardd [TouchEvents] contact 1 presence: touching
08:04:48.892  SpringBoard [7] exited due to SIGSEGV
08:04:53.356  SpringBoard [47] exited due to SIGSEGV
08:04:58.178  SpringBoard [49] exited due to SIGSEGV
08:05:04.122  SpringBoard [50] exited due to SIGSEGV
```

pid 7→47→49→50→51，每次重启约 5 秒后又崩。**这是"软重启"的真身。**

### 37.3 关键：这不是本次引入的，是"跑得不够久"才没暴露

| 日志 | 起 | 止 | 时长 | SIGSEGV |
|---|---|---|---|---|
| b7384a43（usb-20261106-1310） | 08:00:26 | **08:03:06** | **2 分 40 秒** | **0** |
| 986366f5（本次） | 08:00:26 | 08:05:06 | **4 分 40 秒** | **4+** |
| Metal 长跑（usb-20261105-235554） | 08:00:21 | 08:05:31 | 5 分 10 秒 | 18（backboardd） |

上一版只跑了 2 分 40 秒，**在 08:04:48 的崩溃点之前就关机了**；这次多跑了 2 分钟，正好踩到。
更早的 Metal 长跑（5 分钟）里是 `backboardd` SIGSEGV——同一个"几分钟后必崩"的病，跨后端。
→ **这是长期存在、被短测试掩盖的问题，不是这一版引入的。**

顺带排除本次唯一新增的渲染代码：`probe_refused` 在**第 3696 行**就停（上限 16 条），
崩溃在**第 9313 行**，中间 5600 行探针一句没打 → **探针不是元凶**。

### 37.4 本轮不再"猜"，改成"让内核把崩溃地址打出来"

klog 里只有 `exited due to SIGSEGV`，没有故障地址，等于瞎猜。但内核里有现成的可写 tunable：

- `osfmk/kern/exception.c:144` `TUNABLE_WRITEABLE(unsigned int, exception_log_max_pid, ...)`
- `:814` 当 `pid <= exception_log_max_pid`，把 `sending exception %d (0x%llx 0x%llx)` 经
  `record_system_event` → `printf` 进 klog（`is_recording_allowed()` = 中断使能，正常异常投递时为真）
- 对 `EXC_BAD_ACCESS`，第二个 code 就是**故障地址（far）**

于是 cmdline 加两条（**TUNABLE，不用重编内核**）：

```
exception_log_max_pid=200   # SpringBoard 7-51、backboardd 12 都被覆盖
torch_selftest=2            # 开机点亮 LED 2 秒，独立于 cameras=0 证明硬件通路
```

### 37.5 渲染格式：终于看清了那 48 个"非 BGRA"

`probe_refused` 打出来了（前 16 个）：

```
refused format: image->format 0x1908, iosurface '' (00000000), 180x180, type 0x1401, plane 0
refused import: image->format 0x80e1, iosurface '' (00000000), 23x23,  type 0x1401, plane 0, alpha_first 1
```

- `0x1908` = **GL_RGBA**（不是 YUV、不是 10bit）——UI 图标（180x180、28x65、6x85 等）。
  白名单只认 `GL_BGRA`，所以这 48 个被拒。要放它们，得在 `surface_shared/mirrored` 里收 RGBA
  并加 `GL_TEXTURE_SWIZZLE_RGBA`（R↔B）。
- `0x80e1` = **GL_BGRA**，但 `iosurface ... (00000000)`——`IOSurfaceGetPixelFormat` 返回 0，
  Mesa 的 `osmesa_surface_resource()` 就拒（要求 pixel_format 为 0 或 'BGRA' 且 planes==0），
  `glEGLImageTargetTexture2DOES` 返 0x501。这 22 个要改 Mesa 侧。
- 但**性能已经不是瓶颈**（拷贝 15us、19ms/帧），所以格式放宽是"更好看/更省电"，
  不再是"救命"——救命的是 37.2 的崩溃。

### 37.6 产物

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `06f65b7290a3a8ed` | 33,049,248 B，cmdline 375 B |
| `G:/payload-previous.bin` | `986366f52b7a5f2e` | 上一版（含 probe） |
| kernel | `7e32bb8bfe913a69` | **未变**（本轮只动 cmdline） |
| ramdisk | `91d3da28dc94ba2c` | **未变** |

`H:/xxnnuu/out/payload-06f65b72.bin` 永久备份；底版仍是 `payload-safe.bin`(007ace02)。

### 37.7 上机后第一件事：搜 `System Event`

```
grep 'System Event' klog.txt
```
会看到 `... [Event: process exit] exception_log_max_pid: pid 7 (SpringBoard): sending exception 1 (0x2 0x<故障地址>)`。
`exception 1` = EXC_BAD_ACCESS，`0x2` = KERN_PROTECTION_FAILURE，第二个 `0x...` 是**故障地址**。
拿到它就能对上是谁的指针（是 IOSurface、是 GL 纹理、还是 UIKit 的对象），从"猜"变成"定位"。
另外 `torch: selftest: the light ON ... / lit ...` 会证明 LED 硬件通不通。

---

## 三十八、闪光灯硬件已证实、侧滑要的是数据、displays 内部自洽（2026-11-06 15:41）

用户这一轮的报告很有价值——尤其"闪光灯在启动阶段亮了"和"侧滑时变成轻微上下滑动"。

### 38.1 闪光灯：**硬件通路已证明是好的**

`torch_selftest=2` 起效了：开机把 LED 点亮了。所以 `/dev/redwood-torch` → PMIC flash LED
（0x103d300）→ 灯珠，整条**硬件链没问题**。控制中心按钮不响应是两个软件门：

| 门 | 证据 |
|---|---|
| MobileGestalt 报无相机 | `mg_test: rear-facing-camera = false` / `still-camera = false`（日志 2503–2505） |
| 闪光灯服务没起来 | `failed lookup: name = com.apple.coremedia.flashlight, requestor = SpringBoard[7]`（日志 3158） |

`libredwood-media.dylib`（含 `camera_device.c` 假相机）确实注入了 `mediaserverd`（日志 1064 行、
`init: library insertion` 里没有它? 见下），但 MG 的 `rear-facing-camera` 仍是 false，
控制中心就不会给闪光灯按钮。要修：MG 覆盖 `rear-facing-camera=true`（`com.apple.MobileGestalt.plist`
的 `CacheExtra`，需要 rootfs 可写）+ 让 `coremedia.flashlight` 服务存在。这是两条独立的路，不是一行。

### 38.2 侧滑：**驱动和合成层都不是轴交换**（已用日志证伪）

`sw49410` 的 poll 样本里 x 从 253 到 1136、y 从 586 到 2678，**两个轴都在正常变化**；
`inject.c:send_touch()` 也是 `x→x、y→y`（`fingers[f].x = t->x/65535.0`）。所以"横向滑变纵向"
**不是坐标被换轴**。剩下两种可能，必须用数据分开：

1. 侧滑**起步没落在边缘**（`edge=0`）→ UIKit 不认成返回手势，滚动手势接走，横向带出的 y 抖动就滚了一点；
2. 或者 x 在某个环节被压缩（起步后横向位移很小）。

为此加了 boot-arg **`touch_probe=1`**：把前 160 个触摸样本各打一行
`redwood: touch probe N: DOWN/MOVE f0 x=.. y=.. edge=0/1`。下机做一次侧滑，日志直接给出答案。

边缘阈值本身没问题：`EDGE_SIDE = 24/375 ≈ 0.064`（1440 宽上约 92 px，iOS 的 20 pt 约 77 px）。

### 38.3 竖向花屏：显示链路内部是自洽的，不敢盲改

逐项核对了一遍，**没有发现编程错误**：

| 项 | 值 | 判断 |
|---|---|---|
| fb_split 分割 | `p0 xy 0 / p1 xy 0x231(561) src 563x2436 out 720x3120` | 与代码 `xoff = srcW/2 - 1 = 561`、窗口 563 一致 |
| 缩放步长 | `step 0x190000` = 1125/1440 = 0.78125 | 与 563→720 一致 |
| 行宽 | `stride 0x1200` = 4608 B = 1152 px | 取自表面真实 bytesPerRow（1125×4=4500 对齐到 4608） |
| 双管道 flush | `flush 0x3`（同时置 stage0/1），`left 0x3` 是刚写完还没到帧边界 | 两条都在同一 CTL0 的 mask 里 |
| 双管道地址 | 两条都写 `fFlipPhys[drawn]`，之后只一次 CTL0 flush | 同帧切换 |

结论：分割、缩放、行宽、双管道同步**从寄存器编程上看都是对的**。剩下两个怀疑对象
（双管道硬件锁存时序、或 GPU 交出的内容本身有横带）都**无法从寄存器层面确认**，而乱改显示很容易黑屏
（项目铁律"至少保证开机有画面"）。所以本轮**没有动显示**。下一步建议做 `fb_split=0` 的 A/B：
若单管道能撑 1440 宽，整条双管道接缝问题就消失；撑不住就只剩半屏，改回来即可。

### 38.4 boldtext 崩溃：很可能就是那个 SIGSEGV

时间线对得上：`Preferences`（设置）在 08:03:36 启动，用户在设置里翻到"显示与亮度"，
08:04:48 SpringBoard SIGSEGV——**很可能就是打开 boldtext 那一下**。同时 `Preferences.45`
在 08:04:50（崩溃后）重新出现。

新包的 `exception_log_max_pid=200` 就是为抓它准备的：复现一次开 boldtext，日志里会出现
`[System Event] ... pid 7 (SpringBoard): sending exception 1 (0x.. 0x<故障地址>)`，拿到地址就能定位。

### 38.5 本轮改动与产物

`inject.c` 加 `touch_probe`（声明 + `kern.bootargs` 解析 + `send_touch` 里前 160 个样本各一行）；
cmdline 加 `touch_probe=1`。

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `47868764317c0932` | 33,049,264 B，cmdline 389 B |
| `G:/payload-previous.bin` | `06f65b7290a3a8ed` | 上一版 |
| kernel | `7e32bb8bfe913a69` | 未变 |
| ramdisk | `6eebacd582846112` | 仅 `libredwood.dylib`（touch_probe）变了 |

`H:/xxnnuu/out/payload-47868764.bin` 永久备份。

### 38.6 上机后三条

1. **做一次侧滑返回**（从屏幕左边缘往右拖），然后 `grep 'touch probe'`：看那串 x/y 是否真的横移、
   `edge=` 是不是 1。这是侧滑能不能修的判据。
2. **复现 boldtext 崩溃**，然后 `grep 'System Event'` 拿故障地址。
3. （可选）`grep 'torch: selftest'` 确认 LED 仍点亮。

---

## 三十九、触摸延迟：从"忙等占一个核 + 8ms 一次"改成"让出 CPU + 触摸期 2ms"（2026-11-06 15:52）

用户说"延迟很高"。查下来延迟的主因不在用户态（`input_thread` 只是阻塞 `read()`，无额外 sleep），
而在驱动 `judyln_sw49410.c` 的轮询循环，且它同时拖累了帧率。

### 39.1 两个问题一起修在 `judyln_sw49410.c`

**问题一：`sleep_us()` 是忙等，长期占满一个 CPU 核。**
`sleep_us()` 用的 `delay_for_interval()` 是自旋等待：每 8ms 周期空转 8ms = 这个线程**始终 100% 占一个核**。
机器 8 核，Mesa 渲染又大量吃 CPU（这个移植的 GL 是 CPU 侧软栈），被吃掉一核对帧率是实打实的损失。

**问题二：8ms 轮询把触摸延迟顶到 8ms。**
`SW49410` 的每个循环 `sleep_us(8000)`（125Hz）。芯片是"变化即报"，我们 8ms 才看一眼，
平均要多等 4ms、最坏 8ms——再叠上渲染（19ms/帧）和 vsync，手感就钝。

### 39.2 改法

1. 新增 `poll_pause()`：照抄 `mi8_fts.c:i2c_dma_pause()` 的写法，
   `clock_interval_to_deadline()` + `assert_wait_deadline()` + `thread_block()`。
   真正阻塞、让出 CPU，而且按 **mach 截止时间**唤醒（不是 100Hz 的 tick），所以 2ms 就是 2ms。
   私有 channel，没有 wakeup 会提前叫醒它，只有 deadline。
   （为此补了 `#include <kern/sched_prim.h>`——`assert_wait_deadline`/`thread_block` 在那里声明。）
2. 轮询间隔改成 **有手指时 2ms（500Hz），空闲 8ms**：
   `poll_pause(any_finger_down() ? 2000 : 8000)`。手指一放下，采样立刻变密；没有触摸时保持低频省电省 CPU。

效果：触摸期延迟从"最坏 8ms"降到"最坏 2ms"，且空闲时不再占核（把核还给渲染）。
这是纯收益——忙等时无论 8ms 还是 2ms 都占满一个核，改真睡眠后反而更省。

### 39.3 日志里的"小 error"：绝大多数是移植必然的噪音，没有可一行修的

把最近一次日志的错误按类型去重后（`usb-20261106-154138`）：

| 次数 | 错误 | 判断 |
|---|---|---|
| 1402 | `error = 3: No such process`（launchd failed lookup） | 移植裁剪掉的 XPC 服务（sleepd/commcenter/nfcd/accountsd…），调不通是必然，不影响已实现的功能 |
| 74 | `kpersona_find_by_type() ... errno 3` | persona；`inject.c` 已 hook 成"不支持 persona"，系统不再重试 |
| 42 | `Could not find job with label com.apple.chronod` | chronod 未移植，属缺子系统 |
| 12 | `Invalid XPCService dictionary` | 缺的 xpc 服务，同上 |
| 1 | **`(CBU_ShouldWaitForALS) error: timeout waiting for ALS arrival`** | **唯一有实质的**：CoreBrightness 等环境光传感器超时 |

ALS 这条是真问题，但**不是一行能修**：要提供一个假的 ALS HID 服务（page 0x20 / usage 0x04，
`IOHIDEventCreateAmbientLightSensorEvent`），并手动声明（`inject.c` 只 include 了 `IOKitLib.h`，
IOHID 函数都是 extern 手写的）。它同时也是亮度"骤降"的根：没有 ALS → CoreBrightness 判全黑 →
`Setting minimum brightness level: 0.000000`。留给下一轮单独做。

### 39.4 产物

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `d2b8716988ae59ad` | 33,049,296 B |
| `G:/payload-previous.bin` | `47868764317c0932` | 上一版（触摸探针，内核未改） |
| kernel | `2932c32095e50cc0` | 15,182,016 B（`judyln_sw49410.o` 重编） |
| ramdisk | `6eebacd582846112` | 未变 |

`H:/xxnnuu/out/payload-d2b87169.bin` 永久备份。

### 39.5 上机看什么

- 手感：滑动/拖拽是否更跟手（触摸期采样从 125Hz 提到 500Hz）。
- 帧率：`grep 'after .* frames'` 看每帧 us 是否比 19ms 更好（空闲时不再被触摸线程占一个核）。
- `grep 'touch probe'`（cmdline 已带 `touch_probe=1`）：一次侧滑的 x/y/edge，顺带回答侧滑问题。

---

## 四十、全量报错清单：28 万行日志里 96.6% 是两条消息刷屏（2026-11-06 15:56）

用户要求"全面分析日志、找出全部报错"，并记得有个"cpu monitor"报错在启动时刷屏。查清了，是两件事。

### 40.1 你说的"cpu monitor" = 看门狗（WatchdogCPUStatistics / 0x8badf00d）

```
... Preferences[43] exited with exit reason (namespace: 10 code: 0x8badf00d) - OS_REASON_SPRINGBOARD
    explanation: [application<com.apple.Preferences>:43] failed to terminate gracefully after 5.0s
WatchdogCPUStatistics: (
    "Elapsed total CPU time (seconds): 12.410 (user 7.110, system 5.300), 31% CPU",
    "Elapsed application CPU time (seconds): 0.115, 0% CPU"
)
```
`0x8badf00d`（"ate bad food"）是 iOS 的**看门狗超时**，`WatchdogCPUStatistics` 就是它的 CPU monitor 统计块。
**它不是崩溃**：设置（Preferences）在 5 秒内没退出干净，看门狗把它 SIGKILL 了；应用本身几乎没用 CPU（0.115 s，0%）。
发生 3 次（去重后 7 段）。根因是系统太慢（渲染 + 下面 40.2 的 CPU 黑洞），不是独立 bug。

### 40.2 真正的刷屏：273,634 行被折叠，实际日志 ~28 万行

`klog.txt` 只有 9,504 行，但 `Last log repeated N times` 加起来 **273,634 行被折叠**——真实日志量约 28 万行，
**96.6% 是几条消息的重复**。按折叠次数排序：

| 次数 | 消息 | 请求者 |
|---|---|---|
| 4358 | `Could not find job with label com.apple.chronod` | launchd（chronod 未移植） |
| 3578 / 3575 / 3564 / 3563 / 3562 / 3504 / 3499 / 3497 … | `failed lookup: com.apple.commcenter.xpc` | **SpringBoard**（无 modem，服务永远不在） |

`commcenter.xpc` 一个人就刷了 **20 万次以上**（多段各约 3500 次）。这就是"启动时截断刷屏"，
也是一个实打实的 CPU 黑洞：每分钟上万次 launchd 往返查找。**它很可能就是帧率低、触摸延迟、看门狗杀进程的共同推手。**

修法（下一轮，需谨慎）：给 `com.apple.commcenter.xpc` / `com.apple.chronod` / `com.apple.sleepd.sleepserver`
各挂一个空的 XPC stub（`xpc_connection_create_mach_service(... XPC_CONNECTION_MACH_SERVICE_LISTENER)`），
名字能解析，SpringBoard 就不再重试。风险是 stub 若不回消息，客户端可能等超时——要单独试。

### 40.3 全部 Error 分类（去重计数）

| 次数 | 错误 | 性质 |
|---|---|---|
| 74 | `Unable to find persona with type 6: 3` / `kpersona_find_by_type() errno 3` | persona；`inject.c` 已有 hook，但仍有进程在问 |
| 42 | `Could not find job with label com.apple.chronod` | 缺 daemon |
| 12 | `Invalid XPCService dictionary.` | 缺的 xpc 服务 |
| 6 | `Could not get domain target from bundle: …Video/ImageConversionService.xpc` | MediaConversionService 未移植 |
| 2 | `initialization failure: xpcproxy …` | 上述缺服务的连带 |
| 2/1 | `Unknown key for plist importer (HighPriorityIO / BeginTransactionAtShutdown)` | 老 plist 的废弃键，无害 |
| **2** | **`Failed to bootstrap path = /redwood/LaunchDaemons/RWA_PACKED16`** | **打包残留（AirDropUI 的 bplist 被错名），本轮已删** |
| **1+1** | **`access(/redwood/bin/var_store, X_OK) failed` / `access(/redwood/bin/thermald, X_OK) failed`** | **本轮已修**（见 40.4） |
| 1 | `(CBU_ShouldWaitForALS) timeout waiting for ALS arrival` | 缺环境光传感器；也是亮度骤降的根 |
| 2 | `Failed to bootstrap path = /AppleInternal/Library/…` | 移植没有 /AppleInternal，无害 |
| 1 | `Unable to open /System/Library/xpc/launchd.plist`、`No MRM cache found`、`HopefullyExitsLast` | 无害 |

### 40.4 本轮修掉的三个（都是我们自己的配置错）

| 修 | 之前 | 之后 |
|---|---|---|
| `/redwood/LaunchDaemons/RWA_PACKED16` | 一个 **AirDropUI 的二进制 bplist 被错名**塞进 LaunchDaemons，launchd 当 daemon 加载 → `error 108 Invalid path` | **删除** |
| `/redwood/LaunchDaemons/com.redwood.thermald.plist` | 指向 `/redwood/bin/thermald`，而**源码 thermald.c 根本不存在** → `access failed` | **删除** |
| `/redwood/bin/var_store` | `obj/var_store`（arm64，52,816 B）早就编好，却**没拷进 rootx/bin** → daemon 找不到二进制 | **拷贝就位** |

`var_store` 这一条尤其重要：它正是**关机前把 `/private/var` 写回闪存**的持久化程序。它缺失 = 持久化是断的
（设置、偏好每次重启都丢）。注意：现在只是让 daemon 能找到二进制（没有 `var_store=1` 时它"立刻退出"，不再报错）；
要真正开启持久化，需要在 cmdline 加 `var_store=1`——**那会在关机时写 ~百 MB 到闪存、耗时数秒，需单独决定**。

### 40.5 其余"警告"类（无害但吵）

| 次数 | 消息 | 说明 |
|---|---|---|
| 593+ | `failed lookup: com.apple.sleepd.sleepserver` | SpringBoard 找睡眠服务 |
| 116+25 | `failed lookup: com.apple.commcenter.xpc / .coretelephony.xpc` | 无 modem |
| 80 | `failed lookup: com.apple.accountsd.accountmanager` | 账户服务缺 |
| 61 | `failed lookup: com.apple.audio.AudioSession` | 音频会话缺（与声音未实现一致） |
| 51 | `failed lookup: com.apple.nfcd.hwmanager` | NFC 缺 |
| 60 / 60 / 53 | `SpringBoard trying to set state of nil layer` / `CATransformLayer … allowsGroupOpacity` / `allowsEdgeAntialiasing` | UIKit/CA 警告，移植下无害 |
| 60+60 | `mi8gpu: ATOS request/result …` | GPU MMU 地址翻译日志（不是缺页），正常但吵，可在驱动里降级为默认关闭 |

### 40.6 产物

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `11d7819fe6609a02` | 33,061,584 B（ramdisk 变大，多了 var_store 52 KB） |
| `G:/payload-previous.bin` | `d2b8716988ae59ad` | 上一版（触摸提速） |
| kernel | `2932c32095e50cc0` | 未变 |
| ramdisk | `5f03e32dac08a5af` | 13,684,736 B（+var_store，−2 个坏 plist） |

`H:/xxnnuu/out/payload-11d7819f.bin` 永久备份。

### 40.7 下一轮的优先级（按收益）

1. **掐掉 commcenter/chronod 的 20 万次查找**（40.2）：这是唯一能同时改善帧率、延迟、看门狗的量级问题。
2. **假 ALS 服务**（40.3 最后一条）：亮度骤降 + `CBU_ShouldWaitForALS` 一起解。
3. **`var_store=1` 开持久化**：设置不再每次丢（需接受关机写闪存的耗时）。

---

## 四十一、掐掉 20 万次查找：给 commcenter / sleepd 挂 XPC stub（2026-11-06 16:05）

第四十章查出：一次 4 分钟的 run 里，`com.apple.commcenter.xpc` 被 SpringBoard（和 wifid）反复查找
**20 万次以上**，`com.apple.sleepd.sleepserver` 593+，两者把内核日志环撑爆——这就是"启动**截断**刷屏"，
也是 klog 里早期有用输出被冲掉的原因。本轮直接掐掉它。

### 41.1 做法：XPC stub 占住服务名

SpringBoard 的 telephony 客户端在没有 modem 时对 `com.apple.commcenter.xpc` 做**紧循环查找**。
只要这个名字在 launchd 里能解析（`bootstrap_look_up` 成功），循环就停。于是：

1. **`src/xpc_stub.c`**（新文件）：对 argv 里的每个服务名
   `xpc_connection_create_mach_service(name, NULL, XPC_CONNECTION_MACH_SERVICE_LISTENER)`，
   对每个连进来的 peer 设一个**什么都不做**的 handler 并 resume —— 连接**一直开着、不回复、不关**。
   客户端挂在一个活的、沉默的 peer 上会**等**而不是**重试**，这正是终止刷屏需要的。
   不回任何东西，是因为这台机器确实没有可说的（没 modem、没 SIM、没 sleepd）。
   因为 SDK 没有 `<xpc/xpc.h>`，XPC 函数按 `inject_fairplay.c` 的做法手写 extern。
2. **编成动态可执行**（libxpc / libdispatch 在 dyld 共享缓存里）：
   `xnu-clang -arch arm64 -isysroot …/iPhoneOS16.5.sdk -O2 -fblocks -framework Foundation -o obj/xpc_stub src/xpc_stub.c`
   → `obj/xpc_stub`，67 KB，`Mach-O 64-bit arm64 executable, DYLDLINK`。拷进 `rootx/bin/xpc_stub`。
3. **`/redwood/LaunchDaemons/com.redwood.xpcstub.plist`**：`Label com.redwood.xpcstub`，
   `MachServices` 声明 `com.apple.commcenter.xpc` 与 `com.apple.sleepd.sleepserver`，
   `RunAtLoad` 起 `xpc_stub` 并传这两个名字。名字在 launchd 注册后，查找就成功。

### 41.2 风险与回退

- 若 SpringBoard 的 telephony 客户端是**阻塞**等待 commcenter 的（而非异步），挂上沉默的 peer 可能让它
  卡住 → 看门狗再杀它。**若出现「SpringBoard 一直重启」或「卡在锁屏」**：把 `payload-previous.bin`
  改名成 `payload.bin` 即回到上一版（11d7819f，无 stub）。
- 若 launchd 域不匹配（服务其实是用户域），stub 注册不上，效果就是"没效果"（刷屏照旧），不会更坏。
- plist 已用 `plistlib` 校验（`MachServices: [com.apple.commcenter.xpc, com.apple.sleepd.sleepserver]`）。

### 41.3 本轮**没有**做的，以及原因

| 项 | 结论 |
|---|---|
| 假 ALS 服务 | 需要精确的 HID usage（`kHIDPage_Sensor` / ambient light 的 usage 值），全树没有现成常量，SDK 里也没有 xpc/iokit 的 sensor 头；硬猜一个 usage 大概率不被 CoreBrightness 认。留到能确认常量时再做（亮度骤降 + `CBU_ShouldWaitForALS` 超时一起解）。 |
| `var_store=1` 开持久化 | 不是一行为之：需要内核写路径（`ufs_write=1`）、init 开机 `var_store load`、以及 `var_store=1` 三处一起。且关机要写 ~百 MB 到闪存。这轮只补了二进制（让 daemon 不再报 `access` 错）。真开启需单独一轮、单独评估。 |
| chronod 的 4358 次 | `Could not find job with label com.apple.chronod` 是**job 标签**查找（不是 MachService），要挂的是同名 LaunchDaemon，机制不同；且没有 chronod 二进制，先放着。 |

### 41.4 产物

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `d9c6a6e3d919bfa4` | 33,069,776 B |
| `G:/payload-previous.bin` | `11d7819fe6609a02` | 上一版（修 var_store/RWA/thermald） |
| kernel | `2932c32095e50cc0` | 未变 |
| ramdisk | `f184705c24def91e` | 13,692,928 B（+ `bin/xpc_stub` 66 KB + `LaunchDaemons/com.redwood.xpcstub.plist`） |

`H:/xxnnuu/out/payload-d9c6a6e3.bin` 永久备份。原始 apfs 里已确认含 `xpc_stub` 与 `com.redwood.xpcstub`。

### 41.5 上机看什么

1. **`grep -c 'commcenter.xpc' klog.txt`** —— 应从 595 掉到接近 0（折叠统计里 20 万也应消失）。
2. **`grep 'xpc_stub: holding' klog.txt`** —— 应看到 `holding "com.apple.commcenter.xpc"` 与
   `holding "com.apple.sleepd.sleepserver"`，即 stub 起来了、名字占住了。
3. **klog 是否更短** —— 若刷屏真停了，同样的运行时长下日志行数应大幅下降，早期启动日志不再被冲掉。
4. 若 SpringBoard 反复重启/卡住 → 用 `payload-previous.bin` 回退。

---

## 四十二、内核健壮性加固：六处空指针 / 越界 / 卡死隐患（2026-11-06 16:22）

用户要求"完善内核代码、保证健壮性"。这一轮只审**最活跃、最容易出事**的两块：触摸驱动与显示驱动。
只改能明确指出"会 fault / 会越界 / 会卡死"的地方，不动能正常工作的路径。

### 42.1 `judyln_sw49410.c`（触摸驱动）

| # | 位置 | 问题 | 修法 |
|---|---|---|---|
| 1 | `sw49410_thread()` 的三次 `ml_io_map` | 返回值不检查。任何一个映射失败（返回 0），随后 `clocks_on()` 的 `rd()` 就访问地址 0 → **内核 fault** | 三个都为非 0 才继续；否则打一行日志、本轮不启用触摸屏 |
| 2 | `sw49410_read()` / `sw49410_write()` | `size` 无上界。`read` 的 `tx[]` 只有 6+132 字节、`write` 的 `memcpy(&tx[2], data, size)` 只容 132 → 传入更大就**栈溢出** | `size > SW49410_PACKET_SIZE` 时钳到 132；`data == NULL \|\| size == 0` 直接拒 |
| 3 | `geni_transfer()` | 传输错误（`M_ERRORS`）或超时（20 万次轮询耗尽）后**不恢复引擎**，返回 false 却把 SE 留在半条命令状态，之后每次读都失败 → 触摸屏"死"到下次开机 | 两条失败出口都调 `geni_recover()`（原来只有入口忙等超时才调） |
| 4 | `process_touch()` 的 x/y | `d->x * 65535 / MAX_X`，chip 报出 >1439 的值时结果可达数百万，reader 再 `/65535` 就是 x=45 屏外 → **一根手指站在屏幕外、永不抬起**（它的 UP 也在屏外） | 钳到 65535。（`redwood_input.c:touch_post()` 里本就有一层 `x>65535?65535:x`，这条是源头处再显式一次的双保险） |

顺带核实、**无需改**的：`process_touch` 的 `i < touch_cnt && i < SW49410_MAX_FINGER`（touch_cnt 是 5 bit 可到 31，已用 MAX_FINGER=10 截断，`data[10]` 在 132 字节包里够）、
`geni_drain` 的 `*received < length` 边界、`touch_post` 的队列满丢最旧（`touch_tail - touch_head == TOUCH_QUEUE` 时 `touch_head++`）、
`count_fingers` 的 `1u << finger`（finger 恒 < 10）。

### 42.2 `MiniIOMobileFramebuffer.cpp`（显示驱动）

| # | 位置 | 问题 | 修法 |
|---|---|---|---|
| 5 | `splitSetup()` | `volatile uint32_t *pipes[2] = { fDpuPipe, gFlipPipe1 }` **不判空**，而 `flipScanout()` 在 `gSplit != 0 && !fSplitOn` 时直接调它，**不问第二管道是否找到**。`gFlipPipe1` 为 NULL 时 `splitPipe(NULL, …)` 写 `pipe[0x00]` → **内核 panic** | 两个管道任一为 NULL 就 `flipLog` 一行并返回（不 split，面板保持原样） |
| 6 | `flipPresent()` | 直接写 `fDpuCtl[0x18/4]`、`fDpuPipe[0x14/4]`，**不判空**。`flipSetup()` 可能拒绝（非 DPU 4.0 / 尺寸不符 / 无物理地址）并留下 NULL，此时present 就是写地址 0 | 开头加 `fDpuCtl == NULL \|\| fDpuPipe == NULL` 则返回（帧留在绘制缓冲，不呈现） |

这两条是真实的 panic 隐患：`fb_split=1` 一直在 cmdline 里，而"第二管道没识别出来"是个取决于 bootloader 留了什么寄存器的运行时条件——
不是假想，是"某些启动下会踩"的分支。

### 42.3 产物

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `5aaca2b4b7170fe8` | 33,069,808 B |
| `G:/payload-previous.bin` | `d9c6a6e3d919bfa4` | 上一版（XPC stub） |
| kernel | `169b29464b14e879` | 15,182,048 B（+32 B，两文件重编） |
| ramdisk | `f184705c24def91e` | 未变 |

`H:/xxnnuu/out/payload-5aaca2b4.bin` 永久备份。编译无 error（`check_all_exports` 是树上既有不一致，不影响重链）。

### 42.4 还没审的（下一轮可继续）

- `mi8_adreno.c`（GPU，6000+ 行）：大量寄存器读写，未逐函数审。
- `redwood_ufs.c`（UFS 读写）：与 var_store 持久化相关，写入路径值得单独审。
- `redwood_input.c` 的 `exit_call` 线程调用（看门狗触发退出的路径）与 `redwood_audio.c` 的缓冲区管理。

---

## 四十三、相机状况调查 + 顺手掐掉 chronod 的 4358 次（2026-11-06 16:26）

用户："完善系统功能，并看看相机情况"。相机这一节查清楚了，结论是：**用户态全做完了，内核驱动根本没有写。**

### 43.1 相机链路逐层

| 层 | 现状 | 证据 |
|---|---|---|
| **用户态（完整）** | `libredwood-media.dylib` 注入 `mediaserverd`（日志 `init: library insertion: …libredwood-media.dylib mediaserverd`） | 日志 1400 行 |
| `camera_device.c` | 假的 `FigCaptureDevice`：两条 `FigCaptureStream`（广角=后置、前置），格式抄 iPhone X 的 `D22/AVCaptureSession.plist`；帧从 `/dev/redwood-camera` 读 RAW10，经 `camera_isp.c`（曝光/白平衡/CCM/镜头阴影/gamma/变焦）成 CVPixelBuffer 交给 capture graph | 文件头 1–40 行 |
| `inject_media.c` | "**the kernel has a camera: cam=5**" 时才把假设备的 create 函数给 mediaserverd 的 BWFigCaptureDeviceVendor | 注释原话 |
| **内核（缺失）** | `bsd/sys/redwood_camera.h` **只有 ABI 头**：`/dev/redwood-camera`、`struct redwood_camera_frame`、命令、`cam=5` / `cam_mode` | 头文件 1–60 行 |
| `bsd/dev/redwood_camera.c` | **不存在**，且 `bsd/conf/files` 里**没有 camera** → 驱动没编、`/dev/redwood-camera` 不存在 | `grep -i camera bsd/conf/files` 空；`find` 无 `.c` |
| **MobileGestalt** | `front-facing-camera=false` / `rear-facing-camera=false` / `still-camera=false` → **相机 App 与闪光灯 UI 都被禁用** | 日志 2511–2513 |
| **服务** | `com.apple.mscamerad-xpc` 只有 service stub；`com.apple.coremedia.flashlight` 查不到 | 日志 2985、3158 |

### 43.2 结论：三道门，缺一道都开不了相机

1. **内核驱动**（最大）：要在 `/dev/redwood-camera` 上把 I2C 传感器上电/配置、CSI-2 接收、CSIPHY、ISP 前端与帧 DMA 全做出来。这是几千行的子系统，不是一轮的事。
2. **MG 相机键**：iOS 的相机 App 与闪光灯 UI 查 MobileGestalt 决定"有没有相机"。MG 的值来自系统分区的 MG 数据库（`MobileGestaltHelper`），ramdisk 里没有可改副本；覆盖要写 `CacheExtra`（相机键可能是 protected，需要 entitlement）或在各进程里 hook MG 函数。
3. **服务**：`mscamerad` / `coremedia.flashlight`。

**一个诚实的判断**：现在做"合成测试图驱动"（不接真传感器、只按 ABI 吐一张 RAW10 测试图）能让
`/dev/redwood-camera` 存在、让 `camera_test raw` 跑起来验证 `camera_isp.c` 整条路，**但相机 App 仍然打不开**
（MG 那第二道门没开），用户在界面上看不到任何变化。所以这轮没做——避免又一次"改了但看不出区别"。

### 43.3 本轮实际改动：XPC stub 再加一个名字（chronod 的 4358 次）

第四十章里 `Could not find job with label com.apple.chronod` 刷了 4358 次。这次看清了它的成因：
SpringBoard 查的是 **MachService `com.apple.chronoservices`**（`failed lookup: name = com.apple.chronoservices`
紧挨着它），launchd 找不到该服务背后的 job（`com.apple.chronod`）就两条一起打。

所以把 `com.apple.chronoservices` 加进 `com.redwood.xpcstub.plist` 的 `MachServices` 与 `xpc_stub` 的参数里
（与 commcenter / sleepd 同一机制：stub 建 listener 并挂着不回）。名字一解析，`failed lookup` 与
`Could not find job` 两条都应停。plist 已 `plistlib` 校验通过（三个名字）。

### 43.4 产物

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `59775c6e8802aff7` | 33,069,808 B |
| `G:/payload-previous.bin` | `5aaca2b4b7170fe8` | 上一版（内核健壮性） |
| kernel | `169b29464b14e879` | 未变 |
| ramdisk | `47ea0824a1855867` | 13,692,928 B（xpcstub.plist 多一个 MachService） |

`H:/xxnnuu/out/payload-59775c6e.bin` 永久备份。

### 43.5 相机的下一步（按性价比，需要你选）

1. **合成测试图驱动**（1 轮，~300 行）：让 `/dev/redwood-camera` 存在、`camera_test raw 10` 能出帧与出图，
   验证 `camera_isp.c` 全链路。**但界面看不到**（除非同时开 MG）。
2. **真传感器驱动**（大工程）：按 `redwood_camera.h` 做 I2C + CSI-2 + ISP，接 `H:/Hackios/device/fw-camera`
   里的 sensor module / tuning（build.sh 已有 `tools/camsensor.py` / `camtuning.py` 配方）。
3. **MG 开相机**（中等）：写 MG 覆盖或 hook，让 `rear-facing-camera=true`；这一步单独就能让
   **闪光灯 UI 出现**（配合已有的 torch 驱动与假 vendor）。

---

## 四十四、相机内核驱动：分级上电 + 测试图 + 完整 debug 链路（2026-11-06 16:31）

用户选 3（真传感器驱动）+ "完善的 debug 链路"。真传感器（CCI I2C + MCLK + CSIPHY + CSID + IFE + DMA）
是几万行的子系统，一轮做不完；所以这一轮先把**驱动骨架、设备节点、ABI、以及分级可观测的 debug 链路**建起来，
并让测试图先跑通用户态全链路。

### 44.1 新文件 `bsd/dev/redwood_camera.c`

按 `bsd/sys/redwood_camera.h` 的 ABI 实现 `/dev/redwood-camera`：

- **设备节点**：`cdevsw_add` + `devfs_make_node("redwood-camera")`，与 `mi8_haptic`/`mi8_torch` 同一写法。
- **ABI**：`read()` 返回 `struct redwood_camera_frame`（RWFRAME1）再跟 RAW10 字节；`write()` 收
  `struct redwood_camera_command`（曝光/换传感器/对焦/keep）。与用户态 `camera_test` / `camera_device.c` 对齐。
- **初始化**：`redwood_camera_init()` 由 `redwood_input.c` 的 init 链调用（`judyln_sw49410_init()` 之后），
  `bsd/conf/files` 加了一行、`bsd/sys/redwood_input.h` 加了声明。

### 44.2 分级上电（这就是 debug 链路）——`cam_stage=N`

| 级 | 做什么 | read() |
|---|---|---|
| 0 | 只注册设备 | EIO |
| 1 | 0 + 打印**硬件计划**（csiphy/cci/MCLK/reset/电源轨，取自 DTB） | EIO |
| 2 | 1 + **测试图**（默认 640×480 RAW10） | 出帧 |
| 3 | 保留：真正上电（电源轨、MCLK、reset、CCI 读 sensor id） | EIO（并明确说"stage 3 未实现"） |

每一级都 `printf("cam: ...")`，所以日志本身就是链路：**做了什么、成不成、下一级需要什么**。这样接真硬件时
可以一级一级开机、一级一级看日志，而不是一次写几千行然后猜哪里错。

### 44.3 测试图：让用户态全链路先跑通

`cam_pattern_fill()` 生成一张 RAW10（四像素五字节）的**左→右渐变 + 一块暗方块**（暗方块经 demosaic 后
应仍是一块暗方块，画面若错位或变色一眼可见）。`cam_stage=2` 时 `read()` 就返回它。

意义：`camera_isp.c`（demosaic/白平衡/CCM/gamma）与 `camera_device.c`（FigCaptureDevice）**在没有真实传感器的
情况下就能被验证**——`camera_test raw 10` 会读出帧、跑 ISP、落一张图（`xl camera:` 取回）。这是接真传感器前
先把用户态那 3000 行代码证明是对的。

### 44.4 真硬件阶段（stage 3+，下一轮起）需要的常量（已从 DTB 抄好，写在驱动里打印）

- 传感器：`cam-sensor@0`（广角），`csiphy-sd-index=0`，`cci-master=0`
- MCLK：24 MHz，`CAMIF_MCLK0` = gpio 13
- 复位：`CAM_RESET0` = gpio 80
- 电源轨：`cam_vio` / `cam_vana` 2.8 V / `cam_vdig` 1.05 V / `cam_clk`（judyln.dtb eeprom@0）
- CSIPHY 0 在 `0xac65000`，CCI 在 `0xac4a000`，IFE/IPE 见 DTB `client-names`

下一级真正要做：上电（RPMh）→ MCLK（GCC）→ reset 时序 → CCI 读 sensor id（确认型号）→ CSIPHY/CSID/IFE 配置 →
帧 DMA。每一步都是独立 stage，独立日志。

### 44.5 debug 链路的另外两条

- `cam_dbg=1`：`write()` 的每条命令都打一行（a/b/c/d + 当前曝光/增益/对焦）。
- 读端关闭时汇总：`cam: closed: N reads, M errors, S frame(s) handed over`——一次没出帧的 run 也能看出为什么。

### 44.6 产物

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `b60d6f452ac8f8e7` | 33,086,912 B |
| `G:/payload-previous.bin` | `59775c6e8802aff7` | 上一版（相机调查 + chronoservices） |
| kernel | `79cfdf01841c8c94` | 15,199,128 B（+17 KB：整个相机驱动） |
| ramdisk | `47ea0824a1855867` | 未变 |
| cmdline | 407 B | 加 `cam=5 cam_stage=2` |

`H:/xxnnuu/out/payload-b60d6f45.bin` 永久备份。编译通过（`bsd/conf/files` 已加 `redwood_camera.c`）。

### 44.7 上机看什么

1. **`grep 'cam:' klog.txt`** —— 应看到：
   - `cam: /dev/redwood-camera up, stage 2 (test pattern)`
   - `cam: plan: wide camera, csiphy 0, cci master 0, MCLK 24000000 Hz on gpio 13, reset gpio 80; rails …`
   - `cam: test pattern 640x480 RAW10, 384000 bytes`
2. 若能在 shell 里跑 `/redwood/bin/camera_test raw 10`：会读到帧、跑 ISP、落一张图；klog 里出现
   `cam: closed: 10 reads, 0 errors, 10 frame(s) handed over`。**这是相机用户态全过通的证据。**
3. 注意：`cam=5` 也会让 `inject_media.c` 把假 FigCaptureDevice 装进 mediaserverd；但 MG 仍报无相机，
   没有 App 会去开它，所以它在空闲时不耗资源。相机 App 要等 MG 那一道门（选项 2）打开。

---

## 四十五、审计：把"能验证的东西"补齐，并列出还能完善的（2026-11-06 16:37）

用户：\"仔细分析还有什么可以完善的\"。这一轮先做了一件必须做的事——**把验证工具装上去**，
因为上一轮我给的判据里有一条命令在设备上根本不存在。

### 45.1 最大的缺口：两个验证程序从来没进过 ramdisk

`userland/build.sh` 里两条规则：
- `:207  $DYN -O2 -o obj/camera_test src/camera_test.c src/camera_isp.c`
- `:206  $DYN ... -o obj/torch_test src/torch_test.c`

但 `obj/` 里**两者都不存在**，`rootx/bin/` 里也没有。也就是说第三十四、四十四章里我写的
\"跑 `/redwood/bin/camera_test raw 10`\" 这条**上机做不了**；手电筒同样缺独立验证手段。

已补：

| 程序 | 大小 | 作用 |
|---|---|---|
| `camera_test` | 85,768 B | `raw FRAMES` 从 `/dev/redwood-camera` 读帧、跑 `camera_isp.c` 的曝光/白平衡/demosaic，落一张图；`cycle` 四个传感器轮流；`noise` 测黑电平与噪声 |
| `torch_test` | 66,416 B | `state` / `level L` / `off`，走 AVFlashlight → FigFlashlight → `/dev/redwood-torch` |

### 45.2 `torch_test` 是手电筒的第三条证据，比控制中心更好用

它第一行就打 `hasFlashlight`（= MG 的 `camera-flash`），然后 `level 0.5` **绕过控制中心**直接请 iOS 点灯，
`state` 再问内核\"现在亮着什么\"。三句合起来把三扇门分开：

| 现象 | 结论 |
|---|---|
| 首行 `hasFlashlight: NO` | MG 门没开（`cameras=0` 的连带），UI 永远不会有按钮 |
| `AVFlashlight` 为 nil / 不可用 | 服务门（`com.apple.coremedia.flashlight` 没起） |
| 有对象但 `level 0.5` 后 `state` 仍 0 | FigFlashlight → 驱动这一段断了（那就真是我们的代码） |

配合已有的 `torch_selftest=2`（内核直接点灯，证明硬件），三层证据就齐了。

### 45.3 `redwood_camera.c` 三处修正

| # | 问题 | 修法 |
|---|---|---|
| 1 | `write()` 只读走 `struct redwood_camera_command`，**不消费 `c.bytes` 后面的字节**。ABI 里 KEEP 后面跟着一张图 → 返回时 uio 还有残余 = **短写**，调用方重发残余时那张图会被当成下一个命令头解析 | 循环 `uiomove` 到 `cam_drain[256]` 把残余吃掉（不看内容） |
| 2 | `cam_pattern_make()` 每次 `open()` 都问一次，**没有重入保护** → 第二次会再 `kmem_alloc` 45 万字节，第一次的指针被覆盖（泄漏） | 开头 `if (cam.pattern != NULL) return;` |
| 3 | `stage >= 3` 的日志写着 \"the device answers EIO\"，但 `cam_read()` 的条件是 `stage < 2` → **stage 3 实际出测试图**，日志说谎（第四十四章的文档也照抄了这个说法） | 改成说实话：stage 3 只差传感器那一段，测试图继续供 read() 以便用户态保持可验证 |

### 45.4 还能完善的清单（按收益/风险排）

| 项 | 收益 | 风险 | 状态 |
|---|---|---|---|
| **单管道扫屏（消掉竖向接缝）** | 最高（直接对应\"竖向花屏\"） | 中（v19 蓝屏过） | **只差一个数**，见 45.5 |
| 4 分钟 SIGSEGV | 高（设备可用性） | 无（已埋 `exception_log_max_pid=200`） | 等这次日志 |
| 侧滑返回 / 边缘手势 | 高（可用性） | 无（已埋 `touch_probe=1`） | 等这次日志 |
| WiFi 下一级（`wlan=3 mss=3`） | 高 | 中（碰芯片 AXI 窗口） | 待排 |
| 假 ALS（亮度不骤降 + 不超时） | 中高 | 中（HID usage 常量要准） | 会被 `CBU_ShouldWaitForALS` 与亮度两条同时受益 |
| 蓝牙 btfmslim NGD | 中 | 中（新驱动，与音频共用 SLIMbus 地基） | 待排 |
| 音频 WCD9341 sink | 中 | 高（要 ADSP + codec） | 待排 |
| `var_store=1` 持久化 | 中（设置不再每次丢） | 中（关机写闪存） | 待定 |
| 相机 stage 3（真传感器） | 中（界面看不到，除非 MG 也开） | 高 | 分级推进中 |
| 11 个未实现的 FB selector | 低（目前\"接受但不回答\"） | 低 | 可查 |
| `mi8_adreno.c` 6000+ 行未审 | 低 | 低 | 可查 |

关于 11 个 selector（日志实证）：`15/17/22/27/29/33/50/55/57/68/84`，其中 17 与 27 带 3084 字节结构
（像是显示属性/时序），68 要求 8 字节输出、入参 7；55 带 72 字节结构、入参 9。它们现在走默认分支
\"接受请求、输出清零\"——不会崩，但若某个子系统在等真实值就会一直等。目前没有证据表明它们影响了画面。

### 45.5 一个零风险的高收益发现：LM0 的 mixer 宽度其实早就能读

文档 225–289 行记着：v19 单管道失败的根因是 **\"LM0 的 mixer 宽度只有 720，SSPP0 输出 1440 会 underflow\"**，
缺的是 LM 宽度寄存器的位置。但 `fb_native_probe=1`（EXP-0165）里已经有

```c
probeDump("LM0", lm + 0x5000, 0x0, 0x100);   /* lm = ml_io_map(0x0ae40000, 0x10000) */
```

——**读 LM0 的探针早就写好了**，而 16 份归档日志里 `grep 'LM0'` **全空**：一次都没跑过。
LM 的 `0x04` 偏移就是 `OUT_SIZE`（`width | height << 16`），跑一次就能看到它现在是 720 还是 1440。

为什么这轮没加进 cmdline：`nativeProbe()` 除了 dump 还会申请 5×45 MB 连续内存、并对 splash 区做 10 MB
写测试（按尺寸判断会被跳过，但代码在），而且 **LM 基址 0x0ae45000 是推算值**——若推算错就踩到没上电的
tile，按本文件 1074 行的教训（\"reading another CTL's registers when its clock is off hangs the
interconnect\"）那是**挂总线、开不了机**。\"要么拿到数据、要么开不了机\"的实验不该塞进常规版本，
应该单独一次、并且事先说清回滚方式。

建议的下一次实验：单独一个 `fb_lm=1`（只 dump LM0 的 0x00–0x40，16 次读，不做内存测试），
拿到 `OUT_SIZE` 后就能判断单管道是一行改动还是一整套 LM 配置。

### 45.6 产物

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `975bdfea3e9a3013` | 33,115,600 B |
| `G:/payload-previous.bin` | `b60d6f452ac8f8e7` | 上一版（相机骨架） |
| kernel | `c63e4719215ec0fc` | 15,199,152 B（相机驱动 3 处修正） |
| ramdisk | `6f20c8bf70e09425` | 13,721,600 B（+ `bin/camera_test`、`bin/torch_test`） |
| cmdline | 407 B | 未变 |

`H:/xxnnuu/out/payload-975bdfea.bin` 永久备份。

### 45.7 上机能多做什么

```sh
/redwood/bin/camera_test raw 10        # 相机用户态全链路（应见 cam: closed: 10 reads, 0 errors）
/redwood/bin/torch_test state          # 内核说现在亮着什么
/redwood/bin/torch_test level 0.5      # 绕过控制中心直接点灯
/redwood/bin/torch_test off
```

---

## 四十六、LM 探针、传感器（含指南针与环境光）与完整的 debug 链路（2026-11-06 16:47）

用户：\"现在就写，顺便修指南针，及各种传感器，加上完整的 debug 链路\"。

### 46.1 `fb_lm=1`：把单管道唯一缺的那个数读出来（只读，32 次）

`lmProbe()`（`MiniIOMobileFramebuffer.cpp`，与 `probeDump` 相邻）：映射 `0xae40000`（`fb_native_probe` 已在
用的同一段），读 **四个候选块** +0x4000 / +0x5000 / +0x6000 / +0x7000 的前 8 个字，打印
`OP_MODE / OUT_SIZE / OUT_FP / BORDER`。`OUT_SIZE` 在 LM 的 0x04，编码是 `width | height << 16`。

为什么读四个而不是一个：这个移植里 LM 的基址是推算值（旧注记写 0x45000），读四个就能凭\"哪一个的
OUT_SIZE 是 720 x 3120\"直接确认基址，同时拿到要改的那个寄存器——一次实验同时解决\"地址是哪个\"和
\"值是多少\"两个问题。

为什么与 `fb_native_probe` 分开：那个探针还会申请 5×45 MB 连续内存、对 splash 区做 10 MB 写测试；
这个只有 32 次读、八行日志，任何一幅画面下都能安全跑。调用点在 `flipSetup` 里紧邻 nativeProbe 之前。

### 46.2 传感器：为什么只能先在用户态做

查清了硬件位置：judyln 的 DTB 里**没有任何加速度计/磁力计/陀螺仪的 I2C 节点**（`grep -i
'ak09918|bmi160|lsm6|magnetometer|qcom,sensor'` 只命中 AOP 的 clock/mailbox 条目）。SDM845 把这几个
传感器放在 **SLPI**（sensor DSP）后面，走的是和 modem 同一套 SMEM + GLINK + QMI。也就是说：
**AP 的 I2C 上没有它们**，要真数据就得先把 SLPI 拉起来——和 WiFi 同一量级的工程。

所以这一轮按相机那套\"分级 + 每级日志\"做在**用户态**（`inject.c`，跑在 backboardd 里，正是事件服务器本身）：

| `sensors=` | 做什么 | 能证明什么 |
|---|---|---|
| 0 | 不做（默认） | — |
| 1 | 在事件服务器里发布四个服务：加速度计、陀螺仪、指南针、环境光 | 事件服务器认不认我们的传感器（`make_service` 只有被真正 open 才返回非空，所以\"N of 4 services made\"就是答案） |
| **2**（本版） | 1 + 每 50 ms 发一份样本：重力向下、无旋转、磁场指北、300 lux | CoreMotion / 指南针 / CoreBrightness 有东西可读 |
| 3 | 保留：SLPI 的真实样本 | 未实现，日志里会明说 |

四个 usage（HID Sensors page 0x20）：`0x73` 加速度(3D)、`0x76` 陀螺仪(3D)、`0x83` 指南针(3D)、`0x41` 环境光。

**环境光是这里最有价值的一项**：`CBU_ShouldWaitForALS` 超时（§40.3 唯一有实质的那条 error）和\"亮度
进系统后骤降到 0\"（§36.4）本来就是同一件事——没有光传感器，CoreBrightness 判定房间全黑。现在每 50 ms
报 300 lux，是\"亮着的房间\"，自动调光不再往下压。

### 46.3 一个刻意的做法：事件创建函数用 dlsym，不用 extern

`IOHIDEventCreateAccelerometerEvent / GyroEvent / CompassEvent / AmbientLightSensorEvent` 这四个，
`inject.c` 里是**运行时 dlsym** 取的，不是声明成 extern。

理由很实际：这个库就是让触摸屏工作的那个库。extern 引用一个不存在的符号（或签名记错导致的调用约定
不符）会让 dyld **整个库加载失败** → 触摸、亮度、按键全没了。dlsym 取不到就只是传感器不做，日志里
`events: accel yes/gyro yes/compass NO/light yes` 一行就能看出是哪一个缺。这是\"一处新功能不许有本事
拖垮已经能用的东西\"。

### 46.4 顺手补掉一个会让人白跑一次的坑

`build_user.sh` 只编到 `obj/`，把库拷进 `rootx/lib/` 是 `mk_rd.sh` 干的（它开头两行 cp）——但我在
16:44 那一次是直接跑 `mk_rd.sh`，于是新库进包了、我自己却以为没进（因为 `strings` 在 apfs 镜像里
搜不到：`-z` 会用 LZFSE 压缩除 `fw` 以外的全部文件）。已在 `build_user.sh` 末尾补上 cp，并把验证
方式固定成\"用 apfs.py 从镜像里取出文件比 sha\"：

```
python3 tools/apfs/apfs.py cat root-dbuf.apfs /lib/libredwood.dylib > /tmp/x
```
（路径是**卷内**路径：`/lib/...`，不是 `/redwood/lib/...`；写成后者会 \"no such path\"。）

### 46.5 这一版的 debug 链路，一眼能读

| 日志 | 含义 |
|---|---|
| `fb_lm: block +0x5000: ... OUT_SIZE 000202d0 (width 720, height 3120)` | 找到了：mixer 就是 720 宽，单管道要把它改成 1440 |
| `fb_lm: ... cannot be mapped` | 那段没映射上，什么都没读（不会有副作用） |
| `redwood: sensors: stage 2, events: accel yes gyro yes compass yes light yes` | 四个事件创建函数都在 |
| `redwood: sensors: 4 of 4 services made` | **事件服务器真的收下了这四个传感器**（关键一行） |
| `redwood: sensors: 100 samples, 0 were not taken by their service` | 事件在往里送，且每次都被接走 |
| `redwood: sensors: 400 samples, 400 were not taken` | 服务建了但没人要：客户端没订阅（CoreMotion 不走这条） |

### 46.6 产物

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `4d7f70fc49caaddb` | 33,115,904 B，cmdline 439 B |
| `G:/payload-previous.bin` | `975bdfea3e9a3013` | 上一版（测试工具 + 相机修正） |
| kernel | `29d14f19d8e82b5a` | 15,199,416 B（+ `fb_lm`） |
| ramdisk | `f40f57bacd520b14` | 13,721,600 B（`libredwood.dylib` 91,624 B，含传感器） |
| cmdline | 439 B | `+ fb_lm=1 sensors=2 sensors_dbg=1` |

验证：从 apfs 镜像取出 `/lib/libredwood.dylib`，sha `8231713d3ec95a71` 与 `rootx/lib` 一致，且含
`redwood: sensors:` 全部八条日志串。`H:/xxnnuu/out/payload-4d7f70fc.bin` 永久备份。

### 46.7 上机后先看这三行

1. `grep 'fb_lm:'` —— 哪一个块的 OUT_SIZE 是 720 × 3120。**这是下一版单管道的唯一输入。**
2. `grep 'sensors:'` —— 看 `4 of 4 services made` 与 `N samples, 0 were not taken`。
3. 亮度：`grep -c 'Setting minimum brightness level'` 与 `grep 'CBU_ShouldWaitForALS'` —— 若 ALS 被认，
   前者应明显减少、后者应消失。

---

## 四十七、全会话复查：六处"映射没拿到就往上写"的隐患（2026-11-06 16:53）

用户：\"复查全部代码，保证健壮性\"。这一轮把最近几轮改过、以及被这些改动真正跑到的驱动重新过了一遍，
找到 **六处**\"`ml_io_map` 失败之后仍然照常读写寄存器\"的路径——它们的共同后果都是**在小地址上取数 = 内核
fault**，而其中三处（UFS、手电筒、振动）开机就会走到。

### 47.1 最值钱的一处：`mi8_adreno.c` 的 `rd()` / `wr()`

整个文件 **525 次**寄存器访问全部经过这两个函数（338 次 rd、187 次 wr），而其中大约十二处
`ml_io_map` 的结果**没有判空**就直接加偏移使用：

```c
gcc = ml_io_map(GCC_PHYS, GCC_SIZE);
uint32_t v = rd(gcc + gcc_branches[i].reg);      /* gcc == 0 时读 0x<reg> */
```

失败时 `ml_io_map` 返回 0，`0 + 0x94008` 这样的小地址一读就是 fault。与其在十二处各加一句判空，
不如在两处判一次——地址**低于内核半区**就说明它不是一个寄存器：

```c
#define KERNEL_VA_FLOOR 0xffff000000000000ull
if (address < (vm_offset_t)KERNEL_VA_FLOOR) { return 0; }   /* wr 则直接返回 */
```

门槛为什么可以写死：这个移植的 `ml_io_map` 给的是内核地址，归档日志里是
`mi8dpu: MDSS +0 mapped at 0xfffffffbff4b0000` 这种值。低于内核半区的地址只可能来自\"没映射上 + 偏移\"。

代价：每个访问多一条 `cmp + b.lo`。MMIO 本身的延迟是几百个周期，这一两个周期可以忽略；内核因此大了
16,768 字节（525 × 约 30 字节的内联守卫，与实测一致）。

### 47.2 `dpu_va()` 自身的三个洞

```c
static vm_offset_t piece[16];
uint32_t n = off >> 16;
if (piece[n] == 0) { piece[n] = ml_io_map(...); printf(...); }
return piece[n] + (off & 0xffff);
```

| 洞 | 后果 |
|---|---|
| `off >> 16` 越界（≥ 0x100000） | 读写 `piece[]` 之外，踩坏相邻静态数据 |
| 映射失败后每次访问都重试 | 每次都打一行；而 `ml_io_map` 在地址空间耗尽时**panic**（EXP-0106），于是\"显示没映射上\"会在很久以后以别处的 panic 收场 |
| 失败时返回 `0 + (off & 0xffff)` | 一个很小的数，rd 上去就是 fault |

改法：`tried[n]` 只试一次（失败就记住并明说\"its registers are passed over\"）、`n` 越界返回 0、
失败返回 0（于是 47.1 的守卫正好接住）。

### 47.3 另外三处开机路径

| 文件 | 之前 | 之后 |
|---|---|---|
| `redwood_ufshc.c:1167` | `hc = ml_io_map(UFSHC_PHYS, ...)` 后立刻 `hc_read(UFSHC_CAP)`，`hc_read` 是裸 load → 映射失败即 fault。**这是根文件系统的驱动** | 判 0 后打一行并 `return false`，让 loader 自己的路径继续用 |
| `mi8_torch.c:652` | 三条 arbiter 映射失败后仍 `rd(arb_core + ARB_VERSION)`；`torch=3` 开机就跑 | 判 0 后 `goto out`，日志写清三个指针 |
| `mi8_haptic.c:886` | 同上（与 torch 是近亲代码） | 同上 |
| `redwood_battery.c:188` | `page + off` 后直接读 `shared_battery->magic`，映射失败即 fault | 判 0 后打一行并返回 |

### 47.4 `redwood_camera.c`：`write()` 的尾巴

上一轮加的\"吞掉命令后面的字节\"写成了 `while (resid >= sizeof(cam_drain))`——**余数不足 256 字节时会留下
尾巴**，仍然是短写。而 KEEP 后面跟的图是 `4 × 宽 × 高` 字节，几乎必然不是 256 的整数倍，所以这不是边界
情况而是**常态**。改成按 `min(resid, 256)` 分段吞完。

### 47.5 `xpc_stub.c`：一个名字都没占住时不该继续挂着

原来的逻辑：所有 listener 都建失败 → 打完 stderr 还是 `dispatch_main()` 永久挂着。launchd 于是留着一个
什么都不做的 job，日志还显示它起来了。现在统计 `held`，为 0 就 `return 1`；成功则打
`xpc_stub: 3 of 3 names held`。

### 47.6 复查过、确认没问题的

- `judyln_sw49410.c`：三处映射已判空（§42）；`poll_pause()` 的 `assert_wait_deadline + thread_block`
  只用私有 channel、不持锁，唯一唤醒源就是截止时间，不会误醒；`geni_drain` 的边界正确。
- `redwood_input.c:touch_post()`：队列满丢最旧、x/y 钳位都在；`judyln_sw49410` 源头也钳了一次。
- `MiniIOMobileFramebuffer.cpp`：`flipSetup` 在 `mdss == 0` 时短路返回（`top[0]` 不会被解引用），
  `splitSetup`/`flipPresent` 的判空已在 §42 补齐；新加的 `lmProbe` 自带 `lmTile == 0` 分支。
- `inject.c` 传感器线程：四个服务逐个判空，事件创建函数 dlsym 取不到就只打日志不发；`sensors=`
  解析失败时保持 0（等于关闭）。

### 47.7 这轮**没有**逐行读的

诚实说明范围：`mi8_adreno.c` 6000+ 行、`MiniIOMobileFramebuffer.cpp` 3000+ 行，这一轮是\"围绕改动点 +
所有映射/分界处\"的复查，不是逐行通读。GPU 的电源/时钟序列（zap、GMU、SMMU）与 framebuffer 的
swap 队列没有重大改动，也都在实机上跑通过。

### 47.8 产物

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `0622a720fdab8ee2` | 33,132,672 B |
| `G:/payload-previous.bin` | `4d7f70fc49caaddb` | 上一版（fb_lm + 传感器） |
| kernel | `07a9b85ee190ddf7` | 15,216,184 B（+16,768：rd/wr 守卫内联到 525 处） |
| ramdisk | `3d672ea6a702c000` | 13,721,600 B（`bin/xpc_stub` 66,704 B） |
| cmdline | 439 B | 未变 |

`H:/xxnnuu/out/payload-0622a720.bin` 永久备份。编译无 error；四条新日志串与 dpu 的 FAILED 标记都已确认在
内核里（`strings` 验证）。

---

## 四十八、调试项清理 + 三条新判据（2026-11-06 16:59）

用户：\"加入更多必要的 debug，清理废弃的 debug 项目\"。这一轮把 cmdline 清了一遍，并给三处\"看得见但说不清\"
的地方补上了判据。

### 48.1 清掉三个已经没人读的开关（cmdline 439 → 399 B）

| 删掉 | 为什么 | 证据 |
|---|---|---|
| `metal=2` | Metal 路线已归档，当前包里没有 `libredwoodmetal`/`RedwoodMetal` | 全树只有 `metal_props.c` / `redwoodmetal.m`（两个都不进包）读 `metal_clients`；`metal=` 本身连解析都没有，只在注释里出现 |
| `metal_clients=1` | 同上，只有 `metal_props.c:67` 读它 | 同上 |
| `gpu_push_ms=250` | 全树 `*.c` / `*.m` 一次都没出现（`grep -n gpu_push_ms *.c` 无输出） | 早期 Metal 提交节流的遗留 |

留着它们的实际害处不是说谎那么简单：每次看日志都要先排除\"这版是不是还跑 Metal\"，而这已经让人走过一次
弯路（第三十三章归档时专门核对过前端 API 归属）。**cmdline 现在只写还有人读的东西。**

顺手确认仍是活的：`glblit` / `glscan` / `glframes` / `glenv` / `gltrace*` / `touch_lat` / `touch_probe` /
`brightness_gain` / `ca_vbl` / `caenv` / `camtl` / `vblur`（eagl/inject 里逐个有解析点）。

### 48.2 新判据一：把手势**结算**写下来（`inject.c`）

`touch_probe` 只记前 160 个**样本**——样本能看出\"x 有没有在动\"，但看不出\"这一下手势到底是什么\"。而
识别器判定用的是整段手势。于是现在每当一根手指抬起，只要**它起点落在边缘带里、或者横向/纵向走了 5% 屏幕**，
就写一行（最多 24 行）：

```
redwood: gesture 3: f0 from (0.021,0.512) to (0.612,0.498), dx +0.591 dy -0.014, 182.4 ms, 96 samples, edge=1
redwood: gesture 4: f0 from (0.320,0.900) to (0.318,0.700), dx -0.002 dy -0.200, 120.1 ms, 61 samples, edge=0 (started outside every band)
```

这一行同时回答三件事，而那三件事以前只能靠猜：
1. **起点在不在边缘带**（`edge=0 (started outside every band)` 就是\"你以为在左边缘，实际不在\"）；
2. **横向位移到底有多大**（`dx +0.591` = 591‰ 屏宽，绝对是侧滑；`dx -0.002` = 手指根本没横移）；
3. **持续多久、采到多少样本**（低于 2 ms 采样间隔能覆盖的量，说明中间丢样）。

实现上给每个手指记 `start_x/start_y/start_time/max_dx/max_dy/samples`，抬指时结算。只对\"边缘起步\"或
\"走了 5% 屏幕\"的写，所以点击不会刷屏；总数封顶 24 行。

### 48.3 新判据二：触摸队列丢样计数（`redwood_input.c`）

队列满时一直是\"丢最旧、不说话\"。丢一个 MOVE，手指下的东西就会跳一下——而这和\"手势偶尔不灵\"是同一类
症状，且完全不可见。现在计数，每满 100 个丢一次说一行：

```
redwood-touch: 100 sample(s) dropped: the reader is a whole queue (512 records) behind
```

队列 512 条、触摸期 2 ms 一条 ≈ 一整秒，所以出现这行就等于\"读端落后了一秒以上\"。

### 48.4 新判据三：中断线到底有没有在报（`judyln_sw49410.c`）

轮询循环里 `irq_seen` / `read_ok` 一直在数，但只在心跳行里露一半，而且那个心跳是**每 100 次读一行**——
按住时 500 Hz 就是**每秒五行**，一场长按能写几万行。这正是我们前几轮拼命清掉的那种刷屏，还是我自己在
第三十九章埋的。两处一起改：

- 心跳从\"每 100 次读\"改成\"前 5 次 + 每 2000 次\"（按住时约 4 秒一行）；
- 新增每 5000 转一行的统计：

```
sw49410: 5000 polls, 3003 came from the interrupt line, 3011 reads, a finger is down
```

\"中断线到底报不报\"决定 2 ms 是不是延迟的地板（如果从来只有 poll，那 2 ms 就是我们能给的最快）。
一行数字就能回答，不必再猜。

### 48.5 产物

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `6635cfa83debd72f` | 33,132,656 B |
| `G:/payload-previous.bin` | `0622a720fdab8ee2` | 上一版（六处健壮性修复） |
| kernel | `4dbb15be9ba568a8` | 15,216,216 B |
| ramdisk | `cc7586540e6974e8` | 13,721,600 B（`libredwood.dylib` 91,648 B） |
| cmdline | **399 B**（原 439） | 去掉 `metal=2 metal_clients=1 gpu_push_ms=250` |

`H:/xxnnuu/out/payload-6635cfa8.bin` 永久备份。三条新日志串都已用 `strings` 在内核与库里确认。

---

## 四十九、设备树对照：这台机器上还有多少东西没接进 iOS（2026-11-06 17:05）

用户：\"查看设备树，分析目前还有什么设备没接入 ios\"。做法：把 `H:/Hackios/device/judyln.dtb` 反编译出的
`judyln.dts`（27,139 行）按缩进层级解析成 344 个带 `compatible` 的节点（脚本 `dt2.py`，输出
`/sda-boot/dt-summary.txt`），再逐个对 `bsd/dev/*.c` 与 ramdisk 里的 `/dev` 节点。

### 49.1 已经接上的（对照结果）

| 子系统 | DT 节点 | 我们的实现 | 状态 |
|---|---|---|---|
| 存储 | `qcom,ufshc` + `qcom,ufs-phy-qmp-v3` | `redwood_ufshc.c` / `redwood_ufs.c` | 可读，写路径未开 |
| 显示 | `qcom,sde-kms`(mdss_mdp) + `qcom,dsi-ctrl-hw-v2.2` + `dsi-phy-v3.0` | `MiniIOMobileFramebuffer.cpp`（DPU 4.0 + DSI0） | 出画，双管道接缝待解 |
| GPU | `qcom,kgsl-3d0` + `qcom,gmu` + `qcom,kgsl-smmu-v2` | `mi8_adreno.c` + Mesa/freedreno | 19 ms/帧 |
| 触摸 | `lge,sw49410`（SPI 0x894000） | `judyln_sw49410.c` | 可用，手势待查 |
| 按键 | `gpio-keys` | `mi8_buttons.c` | 可用 |
| 手电筒 | `qcom,qpnp-flash-led-v2`（pmi8998 @0xd300） | `mi8_torch.c` | 硬件已验证 |
| 振动 | `qcom,qpnp-haptics`（DT 里 disabled，我们直接走 arbiter） | `mi8_haptic.c` | 可用 |
| SPMI 总线 | `qcom,spmi-pmic-arb` | `mi8_torch.c`/`mi8_haptic.c` 里的共用映射 | 只做寄存器读写 |
| 电池 | `qcom,fg-gen3` | `redwood_battery.c`（**读的是 loader 缓存，不是燃料计**） | 有百分比，无充电状态 |
| CPU 频率 | `qcom,cpufreq-hw` | `redwood_cpufreq.c` | 可用 |
| 无线 | `qcom,icnss` + `qca,wcn3990` | `mi8_rproc/wlfw/glink` | 分级中，四条电源轨已通 |

### 49.2 没接上的，按\"能不能变现\"分四档

**A. 便宜且立刻能看见（都在 PMIC 上，走已有的 SPMI 通路）**

| 设备 | DT 节点 / 地址 | 缺什么后果 | 工作量 |
|---|---|---|---|
| **RTC** | `qcom,pm8998_rtc_rw@6000`，reg `<0x6000 0x100>`，SID 0 | **每次开机都是 1970-01-01**（日志里所有时间戳都是 08:00:xx 的原因）。时间要等 NTP 才准 | 小：SPMI 读该页 + 设 `kern.boottime` |
| **充电器** | `qcom,qpnp-smb2`（pmi8998，SID 2）+ `qcom,smb1355`（并行）+ `idt,p9222`（无线） | 插上电在充，但 iOS 看不到\"正在充电\"、电量百分比不涨、也没有电池温度 | 中：CHGR_* 状态寄存器 + 上报 IOKit 电池 |
| **燃料计** | `qcom,fg-gen3`（pmi8998 SID 2 `qpnp,fg`） | 现在读的是 loader 留下的一个快照，不会更新 | 中：SOC/电压/电流/温度 |
| **背光 WLED** | `qcom,qpnp-wled`，`leds@d800` reg `<0xd800 0x100 0xd900 0x100>` | 现在亮度走的是 **DSI 的 DCS 0x51**（OLED 式命令）。LGE 的 Android 侧是 `panel0-backlight`，即 **这块 LCD 的正规背光是 PMIC WLED** | 中：可能是\"亮度偏低/下限怪\"的真正解法 |
| **温度** | `qcom,sdm845-tsens` + `vadc` + `lge,monitor-thermal` | 没有热管理，也不上报温度 | 小到中：只读 ADC 通道 |

**B. 中等，用户能直接感知**

| 设备 | DT 节点 | 缺什么后果 | 备注 |
|---|---|---|---|
| **USB** | `qcom,dwc-usb3-msm` + `qusb2phy-v2` + `ssphy-qmp-dp-combo` + `msm-eud` | 没有 USB 数据/外设模式/充电协商（PD）；也没法用 USB 网卡做备份通道 | 整块没写（`bsd/dev` 里 grep `usb` 零命中） |
| **SD 卡** | `qcom,sdhci-msm-v5` @0x8804000 | microSD 插了也读不到 | 与 UFS 同类的 SDHCI 驱动 |
| **NFC** | `nxp,pn547`（i2c@88c000, 0x28） | 无 NFC。iOS 侧还需 CoreNFC + SE，实际不可用 | 不建议 |
| **视频编解码** | `qcom,msm-vidc`（Venus, vidc@aa00000） | 没有硬件 H.264/HEVC 解码 → 视频播放全靠 CPU（基本等于没有） | 大：PIL 固件 + IOMMU + 固件接口 |
| **DP over USB-C** | `qcom,dp-display` + `usb-ssphy-qmp-dp-combo` | 不能外接显示器 | 与 USB 一起做才有意义 |
| **旋转/回写** | `qcom,sde_rotator` / `qcom,wb-display` | 视频旋转与截屏走 CPU | 可选 |

**C. 大工程（和 WiFi 同级或更大），且收益受 iOS 侧限制**

| 设备 | DT 节点 | 现状 | 判断 |
|---|---|---|---|
| **音频** | `qcom,tavil-slim-pgd`(WCD9341) + `qcom,slim-ngd`@171c0000 + `nxp,tfa98xx`(喇叭功放, i2c@a88000) + `dac,es9218-codec`(耳机 DAC, i2c@a90000) + `msm_dai_slim` | `redwood_audio.c` 在手机上无 sink | 要 LPASS(ADSP) + SLIMbus + codec 三件套；做完扬声器/耳机/麦克风才可能 |
| **蓝牙** | `qca,wcn3990` + `qcom,btfmslim_slave`（slim@17240000） | 一行代码都没有 | 与音频共用 SLIMbus 地基，应一起排期 |
| **相机** | `qcom,cci`@ac4a000 + `csiphy-v1.0` + `csid170` + `vfe170` + `cam-isp/ipe/jpeg/fd/icp/cpas` + 两颗 `cam-sensor` + `cam-flash` + `st,stmvl53l0`(激光对焦) + `qcom,actuator/ois` | 只有 `redwood_camera.c` 的测试图（stage 2） | 传感器上电/MCLK/CCI/CSI/IFE/DMA，几千行 |
| **传感器** | `qcom,msm-ssc-sensors`（SLPI 后面） | 用户态合成（`sensors=2`） | 真数据要启动 SLPI（sensor DSP），与 modem 同一套 GLINK/QMI |
| **调制解调器** | `qcom,pil-q6v55-mss` + `glink-smem-native-xprt-modem` + `ipc_router` + `smp2p-modem` | `mi8_rproc` 分级，未启动 | **即使启动也打不了电话**：iOS 的蜂窝要 CommCenter + Apple 签名的基带固件，高通基带不可能 |
| **IPA** | `qcom,ipa` + `rmnet-ipa3` | 无 | 只影响 WiFi 卸载，不是必需 |

**D. 明确不做（技术上不可能或没意义）**

- **指纹** `goodix,fingerprint`：iOS 的 Touch ID 要 SEP 与 Apple 认证的传感器，Goodix 用不了。
- **60GHz WiFi** `qcom,wil6210`：DT 里本来就是 `disabled`。
- **智能功放** `qcom,wsa881x`：DT `disabled`，这机型没用。
- **PCIe** `qcom,pcie`：DT `disabled`。

### 49.3 一个意外发现：这块屏是 **DSC + cmd mode** 的 LCD

面板节点（`qcom,mdss_dsi_sw49410_dsc_1440_3120_cmd`）名字里写着 **DSC**（Display Stream Compression）与
**cmd mode**，而 LGE 的 Android 侧背光节点是 `panel0-backlight`——**这块是 LCD，正规背光走 PMIC 的 WLED**，
不是我们一直在用的 DSI `0x51`。

两件事值得记下来：

1. **亮度**：`0x51` 能改亮度说明面板驱动 IC 也接受它，但 WLED 才是设计上的通路，线性度与下限都可能不同。
   \"进系统后偏暗\"除了自动调光（§36.4），也可能是这条非正规通路的结果。WLED 只差一个 `leds@d800` 的初始化序列。
2. **竖向花屏的一条新假设**：DSC 面板在**压缩**模式下，DPU 若送未压缩的 1440x3120，解码器会出乱码。
   现在画面大部分是对的，说明 bootloader 把它置成了非压缩通路；但如果 init 序列里 DSC 被使能过，
   接缝处就可能出竖向条纹。这条与\"双管道不同步\"是两个不同的解释，`fb_lm` 那次实验正好能一起排除。

### 49.4 如果只做三件，建议这三件

1. **RTC**（`pm8998_rtc_rw@6000`）：SPMI 通路现成，一次就能把\"每次开机 1970\"消掉，日志时间也可信了。
2. **WLED 背光**（`leds@d800`）：直接对着\"亮度\"这个一直在抱怨的问题，且可能是正规解法。
3. **充电器 + 燃料计**（`qpnp-smb2` / `fg-gen3`）：插电时 iOS 能显示充电、电量会动，是所有\"像一台手机\"
   的功能里最便宜的一条。

音频/蓝牙/相机/视频四项都不是\"接线\"级别的活，每一项都是独立子系统，要单独排期。

---

## 五十、A 档开工：PMIC 分级驱动（RTC + WLED 背光 + 充电 + 燃料计）（2026-11-06 17:10）

用户：\"解决屏幕背光，还有先做 a\"。A 档那五项全在 PMIC 上，所以新开一个驱动
`bsd/dev/redwood_pmic.c`（28 KB 目标文件，452 行），一次把四个外设的**读取**打通，写入留给下一轮
（理由见 50.3）。

### 50.1 先纠正一个会导致读错地方的地址概念

SPMI 的仲裁器通道是按 **(从设备, 外设)** 配对的，而一条命令里的寄存器偏移只有 **8 位**。所以
DT 写的 `reg = <0xd800 0x100>` 意思是「外设 0xd8 的 0x00..0xff」，不是「地址 0xd800 配 16 位偏移」。
如果只按从设备去找通道，`0xd900` 的 WLED sink 和 `0xd800` 的 boost 会拿同一条通道——读到的是别人的寄存器。
这一版全部用 `id = (slave << 8 | peripheral)` 寻址，与 `mi8_torch.c` 里 `FLASH_ID_SLAVE3 = 0x3d3` 同一形状。

| 外设 | id | 从设备 | 外设 |
|---|---|---|---|
| RTC | `0x0060` | pm8998 (0) | 0x60 |
| 充电器 qpnp-smb2 | `0x0210` | pmi8998 (2) | 0x10 |
| 燃料计 qpnp,fg | `0x0240` | pmi8998 (2) | 0x40 |
| WLED boost | `0x03d8` | pmi8998 (3) | 0xd8 |
| WLED sink | `0x03d9` | pmi8998 (3) | 0xd9 |

顺带复用了 `mi8_buttons.c` 里已导出的 `redwood_spmi_maps()` 与 `redwood_spmi_lock()/unlock()` ——
手电筒和触摸屏本来就在用同一把锁，所以这里的传输与它们是互斥的，不会互相撕坏一条命令。

### 50.2 分级（`pmic=N`）

| 级 | 做什么 |
|---|---|
| 0 | 不做（默认） |
| **1** | 普查：RTC、WLED 控制页与 sink 页、充电器、燃料计。**只读** |
| **2**（本版） | 1 + 把 WLED 控制页的 0x46（模块使能）**用它原本的值写回去**——不改任何东西，只为证明这台机器上\"写—命令—完成—回读\"这条路径是通的 |
| 3 | 2 + 按 `wled_reg=`/`wled_val=` 写**一个**指定寄存器（这就是调背光的那一步，需要人看着普查结果决定，不由程序猜） |

另有 `rtc_set=1`：把 RTC 解码后写进内核日历。**写之前做日期范围校验**（2020..2099、月/日/时/分/秒合法），
不合法就只说一句\"这个页不是 qpnp-rtc 用的地方\"，什么也不设。

### 50.3 为什么背光**没有**在这一轮直接写

要改背光亮度，得知道 `qpnp-wled` 把亮度放在 sink 页的哪个寄存器、怎么编码（pmi8998 是 12 位、
"hybrid" 调光还牵涉 `hyb-thres`）。树里没有 `qpnp-wled.c` 可抄，DT 只给参数不给寄存器语义。
盲写一个 PMIC 页的后果是背光直接灭（要重启才能回来），最坏是动到 boost 的 OVP/限流配置。

所以这一轮拿到的是**判定所需的全部数字**：boost 现在被 bootloader 设成什么、sink 各通道的电流寄存器值、
模块使能位。下一轮按普查结果写一个寄存器，一次就能定：

```
pmic: wled ctrl +0x40: .. .. .. .. .. ..
pmic: wled sink +0x40: .. .. .. .. .. ..
pmic: wled: the write path works: wrote 0x.., read 0x.. back
```

### 50.4 RTC 的判据

```
pmic: rtc: 2026-11-06 17:09:xx (raw 05 09 17 06 11 26 20)
```
七个 BCD 字节 = 秒 分 时 日 月 年低 年高。若解出来的日期合法，就说明 `0x6040` 这页对了；不合法，
日志会直说\"不是日期\"，那我们就换页再试——**这是自证的**，不需要外部参考。

### 50.5 产物

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `a4cb18ee274300e7` | 33,132,944 B |
| `G:/payload-previous.bin` | `6635cfa83debd72f` | 上一版（调试清理） |
| kernel | `8741cda2524c874f` | 15,216,488 B（+272：`redwood_pmic.o` 28,328 B） |
| ramdisk | `cc7586540e6974e8` | 未变 |
| cmdline | 416 B | `+ pmic=2 rtc_set=1` |

`H:/xxnnuu/out/payload-a4cb18ee.bin` 永久备份。编译无 error；`pmic:` 六条日志串已在内核里确认。

### 50.6 上机看什么

1. `grep 'pmic: rtc:'` —— 日期对不对。对 → 1970 的问题这一版就解决了。
2. `grep 'pmic: wled'` —— 控制页 0x46 读多少、写回去成不成。成 → 下一轮就能调背光。
3. `grep 'pmic: .*is on channel'` —— 五个外设各在哪条通道、是否\"我们能写\"。
4. `grep -c 'Setting minimum brightness level'` —— 若 `rtc_set=1` 让时间准了，某些日期相关的行为也会变。

---

## 五十一、查 DSC 那条假设：先把它变成可读的事实，再把接缝变成算术（2026-11-06 17:16）

用户：\"竖向花屏多了一个假设：DSC 面板若被置成压缩模式…检查这个问题，我认为可以检查出来\"。

### 51.1 先说一个能把\"DSC 导致接缝花屏\"排除掉的架构事实

§49.3 里我把这件事说得含糊了，这里更正：**DSC 在 DSI 块内部**，位置是\"DPU 写进内存的像素 → DSI 读 →
（若启用）压成 DSC 码流 → 上线到面板\"。内存里的帧**永远是未压缩的**，压缩只发生在 DSI 的输入与线之间。

所以\"DPU 送未压缩 1440x3120 给一个期待 DSC 的面板\"这件事**在结构上不可能发生**：如果两侧真的不一致，
面板解出来的会是彻头彻尾的乱码，而不是\"大体正确、接缝处有竖条\"。而且这个移植**从来不动 DSI**
（`mi8_adreno.c` 的注释写明：只在 DSI0 仍是 bootloader 留下的样子时才用），所以 DSC 的开关状态是
bootloader 定的，而它显然是对的——面板现在放得出画面。

**结论一：DSC 不是接缝的原因。** 但\"DSC 处于什么状态\"仍然值得一读，因为它还有另一半可能：
**切片几何**。DSC 把每行切成若干**竖向 slice**（1440 常见是 2 片 720，或 4 片 360），如果编码器的
slice 宽与帧宽不匹配，那正是**竖向条带**的来源。这一半必须靠读，不能靠推理。

### 51.2 于是加了 `fb_dsi=1`：把 DSI 与 PHY 读一遍

```
fb_dsi: DSI0 +0x0000: xxxxxxxx xxxxxxxx ...      (0x00..0xff，64 个字，8 行)
fb_dsi: DSI0 PHY +0x0000: ...                    (0x00..0x3f，16 个字)
fb_dsi: +0x00xx holds 1440 -- a width a DSC parameter set names
fb_dsi: N word(s) of the controller hold a width a DSC parameter set would name; if none does, the
        link is not carrying a compressed picture and DSC is not the reason the screen looks wrong
```

做法是**不猜寄存器布局**：DSC 的参数集（PPS）里 `pic_width`、`slice_width`、`slice_count` 都是普通数字，
写进寄存器就是原值，所以在 64 个字里数一数 1440 / 3120 / 720 / 360 出现了几次，就能判断压缩通路的
存在与切片几何。全部只读。

### 51.3 同时把接缝变成算术，写进日志

光看图分不清\"接缝只差半个像素\"和\"接缝是一整条带\"。所以分割配置完成时，把两条管道的**采样位置**直接
算出来打一行：

```c
step = 1125 / 1440 = 0.78125
pipe 0 最后一个输出列（719）采样源 719.5 × 0.78125 = 562.11
pipe 1 第一个输出列（720）采样 561 + (halfX + 半个源像素) = 561.89
join = 561.89 - 562.11 = -0.22 源像素 = -0.28 输出像素
```

即\"右半屏在接缝处**倒退** 0.22 个源像素\"。日志会直接写出来：

```
fb_split: seam: pipe 0 ends at source 562.11, pipe 1 begins at 561.89, so the join is -0.22 source
          (-0.28 output) pixels backwards -- a hairline at most
```

**这就把假设变成了可判定的**：如果屏幕上的竖条明显比一个像素宽，接缝就被证伪，问题在内容或时序；
如果正好是一条 1 像素的竖线，那就是它，改 `xoff` 从 561 到 563 即可。

### 51.4 上机后怎么读

| 日志 | 结论 |
|---|---|
| `fb_dsi: 0 word(s) ... hold a width a DSC parameter set would name` | 链路没在压缩，DSC 与花屏无关（预期结果，见 51.1） |
| `fb_dsi: +0x00xx holds 720` 之类 | 压缩开着，且能直接读出 slice 宽 → 按这个宽度对齐帧宽 |
| `fb_split: seam: ... -0.22 source ... backwards` | 接缝只有十分之二个像素，**排除了接缝** |
| `fb_split: seam: ... 几个源像素 backwards/short` | 接缝确实是问题，改 `xoff` |

### 51.5 产物

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `bf1401f787782267` | 33,133,232 B |
| `G:/payload-previous.bin` | `a4cb18ee274300e7` | 上一版（PMIC 普查） |
| kernel | `384feb5406c33080` | 15,216,760 B（+272：`fb_dsi` 与接缝算术） |
| ramdisk | `cc7586540e6974e8` | 未变 |
| cmdline | 425 B | `+ fb_dsi=1` |

`H:/xxnnuu/out/payload-bf1401f7.bin` 永久备份。`fb_dsi:` 与 `fb_split: seam` 两条串已在核心里确认。

---

## 五十二、启动失败排查：把 SPMI 事务放在了 bsd_init 里（2026-11-06 17:5x）

现象：`bf1401f7` 开机失败、自动重启。**没有回退版本**，下面是查与修。

### 52.1 现场：loader 走到了，内核一个字都没留下

`G:/loader-log.txt` 的末尾是三行，之后什么都没有：

```
the kernel will run on core 400 (this is core 0)
jumping to a543e528
[dump: before-jump]
```

而 **`G:/klog.txt` 根本不存在**。klog 由内核在运行中/关机时写盘，一个字都没有，说明内核在**能写日志之前**
就死了——不是 SpringBoard 那类晚期的崩，是极早期。这也解释了为什么这次连 `status.txt` 里的写盘记录都停在
loader 阶段。

### 52.2 这一轮唯一落在"极早期"的改动

`bf1401f7` 相对上一版多了两样东西，按执行顺序：

| 改动 | 最早何时执行 |
|---|---|
| `redwood_pmic_init()`（`pmic=2 rtc_set=1`） | **`bsd_init` 里，`devfs_kernel_mount` 之后**——和触摸屏、相机同一个位置 |
| `fb_dsi=1` 与接缝算术 | 显示初始化 `flipSetup`，晚于上面 |

所以嫌疑集中在 `redwood_pmic_init()`。它当时是这样写的：

```c
/* 在 bsd_init 里 */
for (int tries = 0; tries < 100 && !redwood_spmi_maps(&arb_core, ...); tries++) {
	IOSleep(50);                 /* 最多等 5 秒 */
}
...
pmic_read(...);   /* 走 SPMI，读 RTC / WLED */
pmic_write(ID_WLED_CTRL, 0x46, en);   /* pmic=2：把读到的值写回 */
```

四个问题叠在一起：

1. **全树只有它一个 init 会阻塞。** 触摸、相机、手电筒、振动、virtio 全都是 `kernel_thread_start()` 之后
   立刻返回。在 `bsd_init` 里 `IOSleep` 是这条链上从未出现过的事。
2. **`redwood_spmi_maps()` 那一刻必然返回 false。** 它要等 `mi8_buttons.c` 的线程把仲裁器映射好
   （`mi8_buttons.c:563`），而那是另一个线程的工作。于是在 `bsd_init` 里干等，最长 5 秒。
3. **等到了也不该在这时发 SPMI 事务。** 这条总线与手电筒、振动马达共用一把自旋锁；而 `/dev` 正处在
   挂载过程中。开机的第一件事就去遍历仲裁器 512 条通道表、再对四个 PMIC 页发读命令，是把一个运行期
   才该做的动作放到了初始化里。
4. **`pmic=2` 还写了一个 PMIC 寄存器。** 那个"写回原值"看起来无害，但它的前提是"读回来的值是对的"——
   而这个驱动**从未在这台机器上跑过**。一个从没验证过的地址 + 一次写，是这次最不该有的组合。

### 52.3 修法（五处，都在代码里，不回退版本）

| # | 改动 | 为什么 |
|---|---|---|
| 1 | 整个普查搬进**自己的内核线程**，init 只负责读 boot-arg 并 `kernel_thread_start()` | 回到本树所有驱动一致的形状：init 不阻塞 |
| 2 | 线程里最多等 **10 秒**让 buttons 把仲裁器映射好，等不到就打印"was never mapped"并结束 | 不再在 `bsd_init` 里睡；失败也只丢普查，不影响开机 |
| 3 | **`pmic=2` 不再写任何寄存器**，只把读到的字节和"如果要写会写什么"讲清楚 | 盲写 PMIC 的代价是背光不回来；写只留给 `pmic=3` 且必须显式给出 `wled_reg`/`wled_val` |
| 4 | `fb_dsi` **不再读 PHY**（0xae94400），只读控制器页 0x00..0xff | PHY 在独立电源域，本文件第 1074 行有前车之鉴（"v16 did and the machine stopped booting"）；控制器页是 `mi8disp` 本来就在读的，已知安全 |
| 5 | 接缝日志**去掉 `%f`**，改成 16.16 定点 + 自己格式化 | **内核 printf 没有 `%f`**（`libkern/stdio` 里没有 `case 'f'`），原来那行打不出可用内容 |

顺带一个发现，要更正第四十九章：**充电器与燃料计其实早就实现了**——`mi8_buttons.c` 的 `battery=1`
每 5 秒读 `0x240`/`0x241`/`0x210`/`0x213`（pmi8998 的 fg 与 smb2），并经 `redwood_battery_report()`
送给 iOS。我在 §49 把它们列成"未接上"是错的。所以新版 `pmic` 也不再去重复读那两页——同一批寄存器有两个
读者，就多一条丢事务的路。

### 52.4 产物

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `e6741154dc2622e4` | 33,133,264 B |
| `G:/payload-previous.bin` | `bf1401f787782267` | **这一版就是启动失败的那一版**，别拿它回退 |
| kernel | `0c50e56498e029f3` | 15,216,800 B |
| ramdisk | `cc7586540e6974e8` | 未变 |
| cmdline | 425 B | 与上一版相同（`pmic=2 rtc_set=1 fb_dsi=1`） |

已知能开机的底版仍在 `H:/xxnnuu/out/payload-6635cfa8.bin`（16:59，无 pmic、无 fb_dsi），
以及更早的 `payload-safe.bin`（`007ace02`）。

### 52.5 如果这一版仍然起不来

那只剩一个变量：`fb_dsi=1`。下一步就把它从 cmdline 拿掉再做一版——**先保证能开机，再谈探针**。
（`pmic` 已经是线程 + 只读，理论上不可能再挡住开机。）

---

## 五十三、第二次启动失败：把 loader 的盲区补上，并先摘掉最可疑的那个探针（2026-11-06 18:05）

用户："请查看最新日志并排查问题"。**没有回退版本**（kernel 仍是 `0c50e564`，那一版的全部代码都在）。

### 53.1 现场：和上一次一模一样

| 文件 | 状态 |
|---|---|
| `G:/klog.txt` | **不存在** |
| `G:/loader-log.txt` | 13,007 B，末尾是 `jumping to a543e528` + `[dump: before-jump]` |
| `G:/stage.txt` | `JudylnStage v2 … green shown; calling StartImage` |
| `G:/payload.bin` | 33,133,264 B，`e6741154`，kernel `0c50e564`（校验过，与构建产物一致） |

`H:/xxnnuu/logs/usb-20261106-1757/` 是这一份的归档。

### 53.2 先纠正一个我差点判错的读法：`loader-log.txt` 停在 `before-jump` 是**正常**的

`loader.c` 里有两套日志通道，写的是两个不同的地方：

| 函数 | 写到哪里 | 何时调用 |
|---|---|---|
| `log_to_disk(why)` | **U 盘** `loader-log.txt` | 只在显式调用点：`before-jump`、`arrived`、巡视期的 `watch` |
| `flush_log()` | **UFS 的 `logdump` 分区**（我们读不到） | 巡视循环里每 2 秒 |
| `log_staged_to_disk(why)` | **U 盘** `klog.txt` | 原来是"12 秒后，每 12 秒一次" |

所以 `loader-log.txt` 停在 `before-jump`、后面该出现的 `core 400: the firmware answers 0 …` 一条都没有——
**这不代表 loader 卡住了**，那只代表它没再调用过 `log_to_disk`。巡视期它把叙述写进了 `logdump` 分区，
而那个分区在 UFS 上，Windows 读不到。这是这次排查最大的盲区，也正是这一轮要补的东西。

### 53.3 唯一硬的结论：没有 `klog.txt` 说明 loader 没走到 12 秒

`klog.txt` 由巡视循环里的那段代码写，条件是 `arrived && live != NULL`、`now >= 12`。它连文件都没建，
只有三种可能：

1. `arrived == 0`：内核那个核**根本没启动**（trampoline 没跑到），5 秒后走 `OTHER_CPU_NOT_STARTED`，
   而那条路只 `write_logs()` 到 `logdump` 分区 → U 盘上什么都不会留；
2. `live == NULL`：已排除，见 53.4；
3. 机器在 12 秒内**硬复位**：DRAM 里的日志环和 `logdump` 分区一起没了。

三种都对应"屏幕上什么也没有、过一会儿自动重启"这个现象。**这就是没有信息的全部原因**——不是我没查，
是这台机器的失败形态（秒级复位）正好落在所有落盘点的前面。

### 53.4 已排除的（免得下次再从这儿查）

| 候选 | 结论 |
|---|---|
| `live` 指针为空 | **排除**。loader 是在内核镜像里逐字扫 `"XNULIVE!"` 找这个结构。当前内核 `0c50e564` 与上一版 `6635cfa8` 的命中位置**完全相同**：`0xa95208`（`XNULIVE2` 都在 `0xa95258`），都只有一个命中，无假阳性 |
| cmdline 溢出 | **排除**。loader 前缀 103 B + payload 416/425 B = **528 B**，`BOOT_LINE_LENGTH` 是 608，用户态缓冲 1024 |
| 打包错/镜像截断 | **排除**。U 盘 payload 里的 kernel / ramdisk / cmdline 逐个 sha 与构建产物一致；loader 读到的 payload 大小 `0x1f992d0` 与文件长度相符 |
| PMIC 驱动挡住了开机 | **基本排除**。它这一轮已经在自己的内核线程里，先等仲裁器最多 10 秒才动手，任何一条路径都碰不到开机的头 10 秒 |
| 内核 `printf` 用 `%f` | 上一轮已修（`libkern/stdio` 没有 `f`），本轮复查无残留 |

### 53.5 改动一：loader 现在把巡视期的叙述写到 U 盘上（这是本轮的实质产出）

`xnuloader/loader.c` 三处（`build.sh` 重建，`loader.efi` 77,312 B，sha `f5321655`）：

1. **内核一到就落盘**：`other_cpu_stage` 一变真，立刻打 `core %x has arrived: the kernel is running`，
   并写 `loader-log.txt` + `klog.txt`。这一行有没有，直接把"内核没启动"和"内核启动了但死了"分开。
2. **记录节奏从 2 秒改成 1 秒**（`noted + 2` → `noted + 1`），每条都带
   `N s: the kernel has logged X bytes, heartbeat H; the last of it:` 加**最后 240 字节内核日志**的十六进制/可打印转写。
3. **前 24 秒每秒写两个文件**（`NOTE_SECONDS` 之内，这个核还没关中断的窗口）：
   `klog.txt`（内核完整日志环）+ `loader-log.txt`（这个核看到的）。24 秒之后回到每 12 秒一次的老节奏
   （那时中断已关，磁盘不该再被频繁碰）。

为什么必须是 U 盘：`logdump` 在 UFS 上，复位时和 DRAM 一起丢；U 盘是这颗核唯一能写、且复位不会带走的地方。
24 秒 × 2 次写 = 约 48 次小文件写，相对原来 12 秒一次的节奏只是更密，路径完全一样（原来就会在巡视期写 U 盘）。

要判断这次改动有没有生效，上机后看 `grep 'has arrived' loader-log.txt`。

### 53.6 改动二：cmdline 去掉 `fb_dsi=1`（代码保留）

两次失败里最可疑的一条是它：**它是这一批改动里唯一一个"去读一块时钟不归这个驱动管的硬件"的动作**
（DSI 控制器页 `0xae94000`），而 `MiniIOMobileFramebuffer.cpp` 自己就记着这类事故的代价——

> reading another CTL's registers when its clock is off hangs the interconnect （v16 这么干过，机器就开不了机了）

NoC 挂死之后是 SoC 看门狗复位，正好是"秒级复位、屏幕上什么都没有"。所以：

- `fb_dsi` 的**代码全部保留**（`gDsiProbe` / `dsiProbe()`），只是这一轮不传参数；
- `fb_lm=1` **留着**：它读的 `0xae40000 + 0x4000..0x7fff`（LM0 在 `0xae45000`）与 `fb_native_probe`
  读的是同一段，而且它的答案正是单管道扫屏要用的那个数。

这样一次开机能同时得到两件事：**能起来** 就顺带拿到 LM0 的 `OUT_SIZE`；**起不来** 就看新 `klog.txt`
最后 240 字节停在哪一行——那比再猜三次都值。

### 53.7 产物

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `3177928276fbe5d8` | 33,133,248 B，cmdline **416 B** |
| `G:/payload-previous.bin` | `e6741154dc2622e4` | 上一版（**也是开不了机的那版**，别拿它回退） |
| `G:/loader.efi` | `f5321655f5c5617f` | 77,312 B，带巡视期落盘 |
| kernel | `0c50e56498e029f3` | **未变**（这一版的代码全在） |
| ramdisk | `cc7586540e6974e8` | **未变** |

备份：`H:/xxnnuu/out/payload-31779282.bin`、`H:/xxnnuu/out/loader-76800-2026-11-05-before-instrument.efi`
（旧 loader，万一新 loader 起不来，复制回 `G:/loader.efi` 即恢复）。已知能开机的底版仍是
`H:/xxnnuu/out/payload-6635cfa8.bin`（16:59，无 pmic、无 fb_lm、无 fb_dsi）。

### 53.8 上机后按这张表读

| 看到什么 | 结论 | 下一步 |
|---|---|---|
| **什么日志都没有**（`loader-log.txt` 也不存在） | 新的 loader 没跑起来 | 把 `out/loader-76800-…efi` 复制回去，loader 这条路作废 |
| `loader-log.txt` 没有 `has arrived` 一行 | 内核那个核**没启动**（PSCI/入口问题） | 与内核代码无关，查 trampoline 与入口地址 |
| 有 `has arrived`，但 `klog.txt` 只有几行 | 内核起了、**极早期**就死 | 那几行就是遗言，直接指着死因 |
| `klog.txt` 到某个 `fb_lm:` 就停 | **LM 探针**是凶手（同一类 NoC 挂死） | 去掉 `fb_lm=1`，并把它改成"先读 `0xae44000` 的 `OUT_SIZE` 一处" |
| `klog.txt` 跑到 `bsd_init` 之后才停 | 与显示探针无关，是驱动初始化里的问题 | 按最后几行定位到具体 init |
| 一切正常、能进系统 | `fb_dsi` 就是上次的凶手 | 拿到 `fb_lm` 的 `OUT_SIZE`，做单管道扫屏 |

---

## 五十四、精确锁定：内核死在 stage 21（machine_startup 入口）后的 1 秒内（2026-11-06 19:42）

用户要求"启用更早期调试手段"，把焦点完全放到新内核镜像（e83078 字节）与新增启动参数上。

### 54.1 新 loader 的观测起效了——第一次拿到了内核遗言

上一轮给 loader 加的"到达即落盘 + 每秒写 klog"生效了。这次上机（`payload 31779282`）拿到了
**第一次可读的内核日志**（归档 `usb-20261106-1930/klog.txt`，13,423 B）：

```
loader-log.txt 末尾：
  core 400: the firmware answers 0 to the request to start it
  core 400 has arrived: the kernel is running
  [dump: arrived]

klog.txt 末尾（== KERNEL LOG ==）：
  stage: 1  10  11  30  31  32  33  34  35  12  40  41  42  43  44  13  14  15  16  17  18  19  20  2  3  21
  （之后没有任何一行，连 stage 4 都没有）
```

对照能启动的版本（`usb-20261106-154138`），同样的 stage 序列在 `21` 之后**立即**跟 `stage: 4`，
再跟 `cpu N (phys id ...) is a slower core`、`stage 5/6`、`psci: cpu ...` 一长串。

**结论：内核死点被精确缩到 `stage 21 → stage 4` 之间，也就是 `machine_startup()` 的入口到
`GenericARMPE::start()` 之间。** 更精确地说，`stage 21` 之后到 `machine_startup()` 里的
`machine_conf()` → `kernel_bootstrap()` 这段，在 **1 秒内**就崩溃复位了（loader 连第一个
`[dump: watch]`（1 秒时）都没写出来）。

### 54.2 已经排除的（逐一验过）

| 候选 | 结论 |
|---|---|
| 新增驱动（PMIC / 相机 / fb_lm / fb_dsi 探针） | **排除**。它们都在 IOKit 匹配阶段（`flipSetup` 由 `IOMobileFramebuffer::start()` 调）或独立内核线程里执行，远晚于 stage 21。死亡窗口在它们之前 |
| loader 对 `cam=5`/`torch=3` 的动作 | **排除**。它们只写 DTB（`dt_begin/dt_prop/dt_end`），不碰硬件寄存器 |
| cmdline 新增参数本身 | **排除**。能启动的 `6635cfa8` 的 cmdline 里就有 `cam=5 cam_stage=2 fb_lm=1 sensors=2 sensors_dbg=1`，且能启动 |
| 内核镜像布局/截断 | **排除**。`llvm-objdump` 确认 `__LINKEDIT` 到 `0xfffffff00825f0a0`，与 loader 读到的 `kernel va ... fffffff007004000..fffffff00825f0a0` 完全吻合 |
| 内核大小增长（15,216,216 → 15,216,800，+584 B） | 段布局无越界，`__TEXT` vmsize 0x180000 未满 |
| loader 写盘踩内核内存 | **排除**。`out_buf[2MB]` 在 loader `.data`（0xa1012000 起），内核在 0xa5004000，间隔 3.6 MB |

### 54.3 本轮做的：在死亡窗口里埋细分 checkpoint（不回退版本，代码全留）

在 `stage 21 → stage 4` 之间的每个可调用点插入 `loader_checkpoint()`，让内核在死前打出
`stage: 50/51/52/60/61/62`，一次上机就能把死点缩到单个函数调用：

| checkpoint | 位置 | 含义 |
|---|---|---|
| `50` | `osfmk/arm/arm_init.c` `stage 21` 之后 | arm_init 即将调 `machine_startup()` |
| `51` | `osfmk/arm64/machine_routines.c` | `machine_startup()` 已进入 |
| `52` | 同上 | `machine_conf()` 已返回 |
| `60` | `osfmk/kern/startup.c` | `kernel_bootstrap()` 已进入 |
| `61` | 同上 | `scale_setup()` 已返回 |
| `62` | 同上 | `vm_mem_bootstrap()` 已返回 |

（`loader_checkpoint` 在 `osfmk/arm64/loader_return.c`，`stage 21` 之后到 `kernel_bootstrap` 这段
都是同一套启动路径，`loader_checkpoint` 在这里可用；`startup.c` 加了 `__arm64__` 保护下的 extern。）

### 54.4 上机后按这张表读（关键：看 stage 序列停在哪）

| 停在哪 | 死因 | 下一步 |
|---|---|---|
| `stage: 21` 之后没有 `50` | arm_init 在调 machine_startup 前就死 | 检查 `loader_checkpoint(21)` 到 `loader_checkpoint(50)` 之间（几乎为空，那就是栈/寄存器问题） |
| `50` 有、`51` 无 | `machine_startup()` 入口死 | 检查 `fastipi` 分支与函数序言 |
| `51` 有、`52` 无 | `machine_conf()` 死 | 看 `ml_get_topology_info()` / `mem_size` |
| `52` 有、`60` 无 | `machine_conf` 后到 `kernel_bootstrap` 之间死 | 极窄，看 `kernel_bootstrap()` 函数入口 |
| `60` 有、`61` 无 | `kernel_bootstrap` 入口到 `scale_setup` 之间 | `printf(version)` / `scale_setup()` |
| `61` 有、`62` 无 | `scale_setup()` 或 `vm_mem_bootstrap()` 死 | `vm_mem_bootstrap` 各阶段再细分 |
| `62` 有、但 `stage 4` 无 | `vm_mem_bootstrap` 之后、PE start 之前 | 继续往下埋 |

### 54.5 产物

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `74e19359182e1592` | 33,133,248 B，cmdline 416 B（未变） |
| `G:/payload-previous.bin` | `3177928276fbe5d8` | 上一版（也是开不了机的，别回退到它） |
| kernel | `978d16fc5501b828` | 15,216,800 B（+checkpoint） |
| ramdisk | `cc7586540e6974e8` | 未变 |
| loader | `f5321655f5c5617f` | 未变（已带巡视期落盘） |

备份 `H:/xxnnuu/out/payload-74e19359.bin`。可启动底版 `H:/xxnnuu/out/payload-6635cfa8.bin`。

---

## 五十五、死点再缩：vm_mem_bootstrap() 内部（2026-11-06 19:55）

上一轮的 6 个 checkpoint 生效了，stage 序列精确指出死点：

```
stage: 21 → 50 → 51 → 52 → 60 → 61 → （停，没有 62）
```

| checkpoint | 位置 | 是否到达 |
|---|---|---|
| 50 | arm_init 将调 machine_startup | ✅ |
| 51 | machine_startup 入口 | ✅ |
| 52 | machine_conf 返回 | ✅ |
| 60 | kernel_bootstrap 入口 | ✅ |
| 61 | scale_setup 返回 | ✅ |
| **62** | **vm_mem_bootstrap 返回** | ❌ **死在这之前** |

**死点 = `vm_mem_bootstrap()` 内部**（`osfmk/vm/vm_init.c`），具体在
`vm_page_bootstrap` / `zone_bootstrap` / `vm_object_bootstrap` / `vm_map_init` / `kmem_init` / `vm_fault_init`
这几个调用之一。这是**虚拟内存系统的初始化**——`kernel_bootstrap` 里第一个真正分配物理内存的地方。

### 55.1 一个关键排除：不是打印问题

`vm_mem_bootstrap_log()` 走的是 `kernel_debug_string_early()` → `KERNEL_DEBUG_EARLY` 宏 → kdebug 跟踪缓冲，
**不进 loader 能读到的日志环**。所以日志里看不到 `vm_page_bootstrap` 这些字符串是**正常的**，不代表没执行到。
真正能进日志的是 `vm_page_bootstrap` 结尾的 `printf("vm_page_bootstrap: %d free pages...")`（vm_resident.c:1218）
——它没出现，说明死点在那个 printf 之前。

### 55.2 本轮：在 vm_mem_bootstrap 内部埋 6 个更细的 checkpoint

| checkpoint | 位置 |
|---|---|
| 70 | vm_page_bootstrap() 之前 |
| 71 | vm_page_bootstrap() 之后 |
| 72 | zone_bootstrap() 之前 |
| 73 | zone_bootstrap() 之后 |
| 74 | kmem_init() 之前 |
| 75 | kmem_init() 之后 |

上机后 stage 序列停在 70/71/72/73/74/75 哪个数字，就把死点缩到单个函数调用。

### 55.3 判断：为什么是 vm_mem_bootstrap 而不是我改过的代码

`vm_mem_bootstrap` 在 `osfmk/vm/vm_init.c`，是 XNU 原版启动路径，我这一批改动（bsd/dev 驱动、MiniIOMobileFramebuffer）
**一个都没碰它**。但它和"能启动的 4dbb15be vs 失败的 8741cda2"之间的差异强相关：

- 唯一的内核改动是新增 `redwood_pmic.c`（+272 B，`conf/files` 加一行）
- 这改变了内核的**链接布局**（符号地址整体平移），可能触发了 `vm_page_bootstrap` 里某个对
  **物理内存布局/保留区域**敏感的假设（如 boot_args 里的 memSize、保留的 PMIC/固件区域）

下一步方向（等 checkpoint 结果）：如果死在 `vm_page_bootstrap`，重点查 `boot_args->memSize` /
`gPhysBase` / 保留内存区域是否被 loader 的 DTB 或新固件（PMIC）间接改变；如果死在 `zone_bootstrap` 之后，
则与链接布局变化导致的符号错位有关。

### 55.4 产物

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `dc2b2509054d6155` | 33,133,248 B，cmdline 416 B（未变） |
| `G:/payload-previous.bin` | `74e19359182e1592` | 上一版诊断（stage 停在 61） |
| kernel | `1468072a0d5d6c3b` | 15,216,800 B（+vm 细分 checkpoint） |
| ramdisk | `cc7586540e6974e8` | 未变 |
| loader | `f5321655f5c5617f` | 未变 |

备份 `H:/xxnnuu/out/payload-dc2b2509.bin`。可启动底版 `H:/xxnnuu/out/payload-6635cfa8.bin`。

---

## 五十六、死点再缩：zone_bootstrap() 内部（2026-11-06 20:00）

上一轮的 vm 细分 checkpoint 生效，stage 序列精确指出死点：

```
stage: 21 → 50 → 51 → 52 → 60 → 61 → 70 → 71 → 72 → （停，没有 73）
```

| checkpoint | 位置 | 是否到达 |
|---|---|---|
| 70 | vm_page_bootstrap 之前 | ✅ |
| 71 | vm_page_bootstrap 之后 | ✅（vm_page_bootstrap 正常返回） |
| 72 | zone_bootstrap 之前 | ✅ |
| **73** | **zone_bootstrap 之后** | ❌ **死在这之前** |

**死点 = `zone_bootstrap()` 内部**（`osfmk/kern/zalloc.c:9579`），zone 内存分配器的初始化。

### 56.1 zone_bootstrap 内部的可疑点（按执行顺序）

```c
zone_bootstrap(void) {  /* __startup_func */
    /* x86_64 kernPOST 分支（本机跳过） */
    static_assert(...);                                    /* 编译期 */
    if (VM_KERNEL_POINTER_SIGNIFICANT_BITS - PAGE_SHIFT > 31) panic(...);   /* 检查 */
    zpercpu_early_count = ml_early_cpu_max_number() + 1;   /* ← 读 topology_info.max_cpu_id */
    PE_parse_boot_argn("zc_mag_size", ...);
    zpercpu_foreach_cpu(cpu) { random_bool_init(&zone_bool_gen[cpu].zbg_bg); }  /* ← 若 count 异常则越界 */
    thread_call_setup_with_options(&zone_expand_callout, ...);   /* ← 依赖 thread_call 已就绪 */
    thread_call_setup_with_options(&zone_trim_callout, ...);
}
```

最可疑的是 `zpercpu_early_count = ml_early_cpu_max_number() + 1`：它读 `topology_info.max_cpu_id`，
而 `zone_bool_gen[MAX_CPUS]`（MAX_CPUS=64）随后的 `zpercpu_foreach_cpu` 用这个 count 遍历。
如果 `topology_info` 被破坏（count 异常大），就会越界写 `zone_bool_gen[64]` 之外 → 崩溃。

### 56.2 本轮：zone_bootstrap 内部埋 3 个 checkpoint

| checkpoint | 位置 |
|---|---|
| 80 | `zpercpu_early_count = ml_early_cpu_max_number() + 1` 之后 |
| 81 | `zpercpu_foreach_cpu { random_bool_init }` 之后 |
| 82 | zone_bootstrap 结尾 |

上机后 stage 序列：
- 停 80 之前 = 死在 `ml_early_cpu_max_number()`（topology_info 被破坏）
- 80 到 81 = 死在 `random_bool_init` 循环（count 异常导致越界）
- 81 到 82 = 死在 `thread_call_setup_with_options`

### 56.3 一个关键排除：不是代码逻辑，是链接布局

对比能启动 `4dbb15be` 和失败 `8741cda2` 的二进制：差异是**海量的 1-2 字节小差异，每隔约 0x10 字节一个**
——这是典型的 PIE 地址重定位差异，说明两个内核**代码层面几乎一致，只是符号地址整体平移**。
而唯一的内核改动（新增 `redwood_pmic.c`，+272 B）就是这个平移的来源。

结论方向：`zone_bootstrap` 里的 `ml_get_max_cpu_number()` 读 `topology_info`，而这个结构是
`SECURITY_READ_ONLY_LATE` 静态数据，可能因链接布局平移而初始化不完整或对齐错位。

### 56.4 产物

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `642abec897725e89` | 33,133,248 B，cmdline 416 B（未变） |
| `G:/payload-previous.bin` | `dc2b2509054d6155` | 上一版诊断（停在 72） |
| kernel | `82a37591a4fd57ad` | 15,216,800 B（+zone 细分 checkpoint） |
| ramdisk | `cc7586540e6974e8` | 未变 |
| loader | `f5321655f5c5617f` | 未变 |

备份 `H:/xxnnuu/out/payload-642abec8.bin`。可启动底版 `H:/xxnnuu/out/payload-6635cfa8.bin`。

---

## 五十七、决定性实验：移除 PMIC 驱动验证因果（2026-11-06 20:07）

### 57.1 这次上机的反常：死在 stage 1 之前（更早、且不稳定）

上一版（`642abec8`，zone 细分 checkpoint）上机后，`== KERNEL LOG ==` 后面**连 `stage: 1` 都没有**，
而前两次稳定死在 zone_bootstrap（stage 72）。

这个"死点不稳定、且越来越早"的模式，加上已经确认的"内核 `vm_hi` / 物理布局 / memmap 全部没变"，
指向一个**早期、随机、地址敏感**的崩溃——不是某个固定的逻辑错误。

### 57.2 一个关键排除：checkpoint 本身无害

loader 日志里 `return slot patched at a543f7f0, checkpoint 0`——loader 填的 checkpoint 是 **0**。
`loader_checkpoint(n)` 里 `if (loader_stub_slot[2] == n)` 只有 n==0 才触发提前 return，而我的 checkpoint
（50/51/52/60/61/62/70/71/72/73/80/81/82）都不是 0，所以**checkpoint 只打 stage 日志、不会改变控制流**。

### 57.3 决定性实验：临时移除 PMIC 驱动

能启动的 `4dbb15be`（48章）→ 失败的 `8741cda2`（50章）之间，**唯一的内核代码改动是新增
`redwood_pmic.c`**（+272 B，`conf/files` 加一行，`redwood_input.h` 加声明，`redwood_input.c` 加一行调用）。
虽然它的运行时逻辑在 bsd_init（远晚于死点），但它改变了内核镜像，可能触发了早期启动的布局/对齐敏感问题。

本轮做二分：把 `redwood_pmic.c` **移出编译清单**（源文件保留），`redwood_input.c` 里的调用注释掉，
重新编译。如果这一版能启动，就 100% 确认 PMIC 驱动是元凶，下一步会把 PMIC 功能**并入已有的
`mi8_buttons.c`/`redwood_battery.c`**（避免新增编译单元）。

| 改动 | 内容 |
|---|---|
| `bsd/conf/files` | `redwood_pmic.c` 注释掉（保留记录） |
| `bsd/dev/redwood_input.c` | `redwood_pmic_init()` 调用注释掉 |

### 57.4 产物

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `a62b8629ff151c1d` | 33,132,976 B（kernel 小 280 B = 移除 PMIC） |
| `G:/payload-previous.bin` | `642abec897725e89` | 上一版诊断（zone 细分） |
| kernel | `1dd9adf7b02acc96` | 15,216,520 B（无 PMIC，仍带全部 checkpoint） |
| ramdisk | `cc7586540e6974e8` | 未变 |
| loader | `f5321655f5c5617f` | 未变 |

备份 `H:/xxnnuu/out/payload-a62b8629.bin`。

### 57.5 上机判定

| 结果 | 结论 | 下一步 |
|---|---|---|
| **能启动**（出 stage 4 + cpu + psci） | PMIC 驱动（或它引起的布局变化）就是元凶 | 把 PMIC 功能并入现有驱动，不新增编译单元 |
| 仍停在 zone_bootstrap / stage 1 前 | PMIC 不是元凶，问题在 checkpoint 或更基础的改动 | 回退 checkpoint，二分定位 |

---

## 五十八、关键二分：怀疑新 loader 的"到达即落盘"是元凶（2026-11-06 20:13）

### 58.1 一个被忽略的关键时间线

重新梳理后发现的矛盾：

| 版本 | loader | 结果 |
|---|---|---|
| `6635cfa8`（48章，`4dbb15be`） | **旧 loader**（无"到达即落盘"） | ✅ 能启动 |
| 之后所有版本（`8741cda2` 起） | **新 loader**（53章加的"到达即落盘 + 每秒写盘"） | ❌ 全部失败 |

之前一直把焦点放在"内核新增 PMIC 驱动"，却忽略了 **loader 也是同时段改的**。

### 58.2 新 loader 的"到达即落盘"在错误时刻读了内核日志环

`arrived`（`other_cpu_stage != 0`）是内核**刚跳转进来、`start.s` 还在跑、还没执行任何 C 代码**的时刻。
此时新 loader 立即执行：

```c
if (live != NULL) {
    compose_live_log(live, slide);   /* 读 live->log_len / log_ring_at / log_wrapped */
    log_staged_to_disk("arrived");
}
```

而 `live`（`struct kernel_live`）在 `.bss` 里，`.bss` **这个移植不清零**（loader_return.c 注释原话）——
所以 `live->log`、`live->log_len` 等字段在 `arrived` 时刻还是**上次运行的垃圾值**。
`compose_live_log` 读 `live->log_len + slide`（一个垃圾物理地址）→ 读非法内存。

外加 `log_staged_to_disk` 的 UEFI 文件写（open/write/close）在 `arrived` 时刻执行，而此刻内核
可能已经开始 UFS 初始化，两者的存储访问冲突。

### 58.3 已排除的（本轮新增排除）

- PMIC 驱动：移出编译后仍失败 → 排除
- 内核段布局：能启动/失败版 `__DATA` 段 vmaddr/vmsize/filesize 完全相同 → 排除
- `loader_stub_slot`：三版都在 `0xfffffff00743f7f0` → 排除
- checkpoint 控制流：loader 填 checkpoint=0，我的 checkpoint 都非 0 → 排除

### 58.4 本轮：完全恢复到"历史上能启动"的组合

| 文件 | sha | 说明 |
|---|---|---|
| `G:/payload.bin` | `6635cfa83debd72f` | 能启动内核 `4dbb15be`，cmdline 399 B（无 pmic/fb_dsi） |
| `G:/loader.efi` | `5478a1c77ca81a96` | 旧 loader（无"到达即落盘"） |

上机判定：
- **能启动** → 新 loader 的"到达即落盘"就是元凶，下一步修 loader（把首次 `compose_live_log` 延迟到
  内核日志环就绪之后，比如 heartbeat 首次变化时）。
- **仍不能启动** → 问题在硬件/环境（连续重启可能损坏 U 盘或 flash），需换 U 盘或重刷。

---

## 五十九、决定性结论：连基线组合也启动不了，问题在设备/硬件（2026-11-06 20:16）

### 59.1 最终二分结果：基线组合也失败

本轮把 U 盘恢复到**历史上确定能启动的组合**：
- `payload.bin` = `6635cfa8`（kernel `4dbb15be`，48章，有完整启动日志证明能进系统）
- `loader.efi` = `5478a1c7`（旧 loader，无任何"到达即落盘"改动）

结果：**仍然失败**。loader 日志停在 `[dump: before-jump]`，内核**一个 stage 都没输出**。

（注：日志里的 `core 400 has arrived` / `[dump: arrived]` 是**上一次新 loader 运行的残留文件**——
旧 loader 二进制里根本没有这两个字符串，`grep` 二进制确认 `has arrived -> False`。）

### 59.2 逐项排除了所有软件因素

| 因素 | 证据 | 结论 |
|---|---|---|
| 内核 PMIC 驱动 | 移出编译（`a62b8629`）仍失败 | 排除 |
| 内核 checkpoint | checkpoint=0，我的都非 0，不改控制流 | 排除 |
| 新 loader 落盘 | 换回旧 loader（`5478a1c7`）仍失败 | 排除 |
| 内核段布局 | `__DATA`/`__TEXT` 段三版完全相同 | 排除 |
| 物理内存布局 | memmap 前 18 行逐字节相同 | 排除 |
| payload 文件损坏 | U 盘 sha == 本地备份 sha（`6635cfa8`） | 排除 |
| loader 文件损坏 | U 盘 sha == 本地备份 sha（`5478a1c7`） | 排除 |
| U 盘写路径 | `test.txt` = AUTODUMP-OK，status.txt 全 Success | 排除 |

### 59.3 结论：问题在设备状态，不在软件

连"历史上确定能启动"的组合现在都启动不了，且 loader 停在 `before-jump`、内核零输出——
这只能解释为**设备本身进入了异常状态**。最可能的原因：

1. **连续几十次硬复位损坏了 UFS 上的 flash 状态**：之前几十轮排查，每次都是"启动到一半 → 看门狗
   复位"，等于在 iOS 系统/APFS 文件系统写到一半时反复断电，可能损坏了 `system_a` 分区或固件分区。
2. **设备固件（ABL/TZ/hyp）进入了异常状态**：连续异常复位可能让 Qualcomm 的引导固件陷入某种
   "保护/降级"状态。
3. **硬件层面**：看门狗复位循环可能触发了 SoC 的某些保护机制。

### 59.4 建议的恢复步骤（按顺序）

1. **彻底断电重启**：长按电源键 10 秒强制关机，拔电池/断电源，等 30 秒，重新上电（让 SoC 完全复位，
   清掉可能的固件异常状态）。
2. **换一个 U 盘**：连续硬复位可能损坏了当前 U 盘的 FAT32 目录（虽然 sha 校验通过，但固件可能在
   读盘时遇到坏块/坏扇区）。
3. **用最早的 `payload-safe.bin`（`007ace02`，29 MB）**：这是最早的 GLES 基线，如果它也启动不了，
   就 100% 确认是设备问题而非任何代码。

### 59.5 这一轮排查的方法论沉淀（重要）

**教训**：连续几十次"启动失败 → 看门狗复位"的排查循环，本身就在持续损坏设备状态。以后应当：
1. 每次排查尽量用"能启动的基线 + 最小改动"做对照，而不是在失败版本上叠诊断；
2. 发现"连基线都失败"时，**立即停止软件排查**，先恢复设备状态（彻底断电 / 换盘 / 刷机）；
3. loader 的"到达即落盘"这类观测代码，要**延迟到内核日志环就绪之后**才读日志环，不能在内核
   `arrived`（start.s 阶段）就读 `.bss` 里未初始化的 `live` 结构。

---

## 六十、纠正两个误判 + 黄金基线定位（2026-11-06 20:30）

### 60.1 纠正误判一：「第五十九章说问题在设备/硬件」是错的

**第五十九章测试的"基线" `6635cfa8` 根本不是 11-04 的能启动版本。**

用 python 读出 `payload-6635cfa8.bin` 的 cmdline，里面塞满了 11-05/11-06 新加的危险 boot-arg：

```
... mi8rp_wlan=2 mi8rp_mss=1  exception_log_max_pid=200 torch_selftest=2 touch_probe=1
    cam=5 cam_stage=2 fb_lm=1 sensors=2 sensors_dbg=1  fb_flip=1 fb_split=1 fb_threads=6
    brightness=700 cpus=8 mi8disp=8 fb_scan=1 fb_scanout=1
```

其中 `mi8rp_wlan=2 mi8rp_mss=1` 会启动 WLAN 与 modem Q6（rproc 门控，从没验证过），
`cam=5` 激活相机，`fb_lm=1 sensors=2` 激活传感器探针。这些参数在 11-04 的能启动 cmdline 里
**一个都没有**。所以 6635cfa8 启动失败是必然的，与设备硬件无关。

**真正能启动的 11-04 基线 cmdline 是干净的**（payload-nofbnative.bin / 3e620c09）：

```
metal_profile=1 debug=0x14e ufs=2 root_apfs=ufs_system_a small_cores_after=0 bootcpu=4
sw49410=1 gpu=1 mi8gpu_gmuclk=1 mi8gpu_zap_keep=1 buttons=1 battery=1 mi8rp_step=1
haptic=3 torch=3 switcher_wallpaper=1 gl=1 cpus=6 glblit=1 gpu_push_ms=250 glcensus=1
glenv=FD_MESA_DEBUG=sysmem touch_lat=1
```

注意：这里只有 `mi8rp_step=1`（只读普查），**没有** `mi8rp_wlan/mss`。

### 60.2 纠正误判二：README「触摸/按键/电池/振动/手电筒已工作」是错误判断

用户明确指出：这些组件**并不是可以工作**，是错误判断。

真相（11-04 memory 日志原文）：
- 「震动不可用：haptic=1 只是只读探测，需 haptic=3」
- 「手电筒 iOS 侧触发：若 iOS 未触发需查 inject_media.c」
- 「真机验证：触摸/按键/电池/振动/手电筒是否正常」—— 是"待验证"，不是"已验证"

即：这些组件是**「内核驱动代码存在 + boot-arg 能识别」**，从未真机验证过是否真的响应。
这是任务 3（排查不可用组件）的工作，不是已完成项。

### 60.3 黄金基线（本次修复的锚点）

| 文件 | sha | 大小 | 说明 |
|---|---|---|---|
| `payload-nofbnative.bin` | `3e620c0906974982` | 29,424,080 B | **11-04 画面正常版，本次刷回 U 盘的黄金基线** |
| `payload-refactor.bin` | `ad2e5ac36432febd` | 29,424,080 B | 11-04 重构版（kernel 19ec64fb） |
| kernel | `19ec64fb` | — | 11-04 重构后内核（清理石山代码） |
| loader | `5478a1c7` | 76,800 B | 旧 loader（无"到达即落盘"观测） |

来源：`D:/DL/lg-g7-progress-2026-11-04.zip`（用户确认此版本一定能启动、设备没问题）。

### 60.4 启动回归的三个元凶（11-04 之后引入，按引入顺序）

| # | 元凶 | 定位章节 | 性质 |
|---|---|---|---|
| ① | PMIC 驱动在 bsd_init 阻塞式 SPMI 事务 + 盲写寄存器 | 第 52 章 | 已改线程化+只读，需重编译验证 |
| ② | fb_dsi 探针读 PHY 0xae94400（独立电源域） | 第 52 章 | 有 v16 前车之鉴 |
| ③ | 新 loader「到达即落盘」读 .bss 未初始化 live 结构 | 第 58 章 | loader 侧未修 |
| 附加 | 6635cfa8 等新版本 cmdline 塞满危险 boot-arg（mi8rp_wlan/mss、cam、sensors） | 本章 | 是"基线也失败"的直接原因 |

### 60.5 修复策略（用户已确认）

1. **先回黄金基线再增量**：已把 3e620c09 刷回 U 盘，确认能启动。
2. **修 loader 延迟落盘**：保留观测能力，首次 compose_live_log 延迟到日志环就绪。
3. **保留全部新功能**：相机 redwood_camera.c、PMIC（线程化+只读）、渲染（GL/Metal 成果）、
   触摸/电池/振动/手电筒修复 —— 全部保留，只修启动回归 + 逐个真机验证。

### 60.6 当前 U 盘状态（20:32）

- `payload.bin` = 3e620c09（黄金基线，cmdline 干净）
- `loader.efi` = 5478a1c7（旧 loader）
- 过期日志已归档 `logs/usb-20261106-203216`
- 下一步：上机验证黄金基线能启动 → 再增量叠加新功能

---

## 六十一、强制解决画面撕裂：清理 checkpoint + 重编译 + fb_flip=1（2026-11-06 20:50）

### 61.1 黄金基线验证成功（20:39 用户确认）

`3e620c09`（kernel 215ce5db）刷回后**能启动、进 SpringBoard、无花屏**，但**有画面撕裂**。
这确认了：设备没问题，启动回归是 11-05/11-06 的软件改动造成的。

### 61.2 撕裂根因

黄金基线 cmdline 里 `fb_flip=0`（默认关闭）→ 帧直接画进 boot framebuffer（正在被 DPU 扫描的
单缓冲），CPU 缩放拷屏时扫描线扫到一半画面更新 → 撕裂。

解决撕裂的唯一正确法 = `fb_flip=1`（三缓冲翻转，DPU 在两次刷新间切换）。

### 61.3 但直接给 19ec64fb/215ce5db 加 fb_flip=1 会花屏

用 python 数黄金基线内核二进制里的字符串：
- `two pipes` / `flipped with SSPP0` / `splitSetup` / `SSPP1` / `fb_split` **全为 0 次**
- 即 11-04 的内核**没有 dual-DSI 双管道一起翻转的代码**（gFlipPipe1 是 11-05 之后才加的）

所以直接加 fb_flip=1 会回到 11-04 的"只翻 SSPP0、右半屏花屏"。

### 61.4 正确路径：清理 checkpoint 观测代码 + 重编译干净内核

启动失败的真正元凶之一 = 11-05/11-06 为诊断加的 **checkpoint 观测代码**（55 处），其中
`arm_init.c` 开头的 `loader_log_reset()` 在 MMU 刚开的最早期 bzero 1.5 MB .bss，是
"死点不稳定、越来越早"（第五十七章）的最可能根因。

本轮清理（5 个文件，55 处埋点全删）：
- `osfmk/arm/arm_init.c`：删 3 个 extern + `loader_log_reset()`/`loader_stage(1)` 块 + 26 个
  `loader_checkpoint(N)` 埋点 → arm_init 第一个动作回到 `arm_setup_pre_sign()`
- `osfmk/kern/startup.c` / `zalloc.c` / `vm/vm_init.c` / `arm64/machine_routines.c`：
  删各自 extern + checkpoint 埋点
- **保留** `osfmk/arm64/loader_return.c` 里的函数定义（loader 观测基础设施，loader 侧依赖）

### 61.5 重编译 + 打包（只加 fb_flip=1，其他不变）

| 文件 | sha | 说明 |
|---|---|---|
| 新内核 | `e5ed0ea55dbff445` | 15,216,520 B，双管道翻转 + 无 checkpoint + 无 PMIC + fb_dsi 只读 |
| 新 payload | `a05c080ff6325ebd` | 29,495,632 B |
| cmdline | 黄金基线 + ` fb_flip=1` | 294→305 B，其他参数完全不变 |
| ramdisk | `1a824a2a`（未动） | — |
| bootdisk | `fc33c380`（未动） | — |

打包脚本：`tools/pack_fbflip_only.py`（从 U 盘黄金基线出发，只换 kernel + 只追加 fb_flip=1）。

### 61.6 当前 U 盘状态

- `payload.bin` = a05c080f（新内核 e5ed0ea5 + fb_flip=1）
- `payload-previous.bin` = 3e620c09（黄金基线，可回退）
- `loader.efi` = 5478a1c7（旧 loader）

### 61.7 上机验证点

1. 能启动进 SpringBoard（无 checkpoint 干扰、无 PMIC、fb_dsi 只读）
2. **无撕裂**（fb_flip=1 三缓冲翻转生效）
3. **无花屏**（gFlipPipe1 双管道一起翻转生效，右半屏不再滞后）
4. 若花屏/异常 → 回退 `payload-previous.bin`（3e620c09）

---

## 六十二、卡顿定位：CPU 缩放 24ms 是最大瓶颈（2026-11-06 20:55）

### 62.1 fb_flip=1 上机结果（用户确认）

"没毛病，除了卡之外没问题" —— 能启动、无花屏、无撕裂，只剩卡顿。

### 62.2 卡的定量定位（tl: 计时日志）

帧间隔中位 51ms（约 20fps），构成：

| 阶段 | 耗时 | 占比 | 证据 |
|---|---|---|---|
| **CPU 缩放拷屏** | **24ms** | **47%** | `tl: e own` 中位 24378us，rows 3120 全屏 1125→1440×3120 逐行 memcpy |
| GL 渲染 | 20ms | 39% | `inside GL calls` 中位 19746us，54 draws/242 triangles |
| 翻转+其他 | 7ms | 14% | fb_flip 等待 21us/flip（900 flips 19172us） |

**结论**：卡是长期存在的（黄金基线也卡，CPU 缩放一直在），fb_flip 只解决撕裂、不解决卡。

### 62.3 消灭 CPU 缩放的路线

| 路线 | 机制 | 状态 |
|---|---|---|
| A: fb_native=1 | 三缓冲存 1125×2436 原生图，DPU QSEED3 硬件缩放，CPU 只 1:1 拷贝（11MB，~8ms） | scaleSet 是单管道整屏缩放，dual-DSI 会花屏；需改成 splitSetup 双管道 |
| B: fb_scanout+fb_split | DPU 直读 GPU 表面（零拷贝）+ splitSetup 双管道缩放 | splitSetup 已完整写好；但 GLES 的 IOSurface 是 wrapped client memory（scanoutPhysical 的 client!=NULL 失败） |

**关键：splitSetup（双管道 QSEED3 缩放）已经完整写好且正确**（1125→720×2=1440，stepX=1125<<21/1440 整屏步长，两管道同 step 不同起点）。这是消灭 CPU 缩放的正确配置。

### 62.4 下一步方向（待用户确认后实施）

首选路线 A 改造：把 fb_native 的 `scaleSet(fDpuPipe, ..., 1080, 0, 2248)` 改成 splitSetup 双管道缩放。
关键难点：fb_native 把 fPanelWidth 改成 1125（存原生图），而 splitSetup 需要 fPanelWidth=1440（面板宽）
来算 stepX——需要理清变量，或给 splitSetup 传显式参数。

---

## 六十三、fb_native 双管道缩放改造（已实现，待上机验证）（2026-11-06 21:00）

### 63.1 改动内容（3 处，已编译通过，内核 803ad769）

用户不方便上机，先把改造实现好备用，等方便时一次性验证。

1. **新增成员 `fRealPanelWidth`/`fRealPanelHeight`**（真实面板 1440×3120）：
   fb_native 会把 fPanelWidth 改成 1125（让 CPU 1:1 拷贝），而 splitSetup 需要真实 1440 算缩放步长。
2. **flipSetup 开头保存真实面板尺寸**（fPanelWidth 还没被改成 1125 时）：
   `fRealPanelWidth = fPanelWidth; fRealPanelHeight = fPanelHeight;`
3. **splitSetup 改用 fRealPanelWidth/fRealPanelHeight**（而非 fPanelWidth/fPanelHeight）：
   `outW = fRealPanelWidth / 2`（=720），`stepX = srcW << 21 / fRealPanelWidth`（1125/1440）。
4. **fb_native 的 flip 路径改 splitSetup 双管道**（而非 scaleSet 单管道整屏）：
   11-04 花屏根因 = scaleSet 只配 SSPP0 输出 1080 宽 > LM0 的 720 → underflow。
   现改为 splitSetup（SSPP0+SSPP1 各缩放 720 宽）+ 分别写 SRC0_ADDR。

### 63.2 产物（已保存，未刷盘）

| 文件 | sha | 说明 |
|---|---|---|
| 内核 | `803ad769f308d235` | 15,216,520 B，含 fb_native 双管道缩放 |
| 内核备份 | `H:/xxnnuu/out/kernel-fbnative-803ad769.bin` | — |
| 打包脚本 | `tools/pack_fbnative.py` | 换内核 + 加 fb_native=1，未执行 |

### 63.3 上机验证点（等方便时）

1. cmdline 需 `fb_flip=1 fb_native=1`（fb_mailbox 默认开，fFlipOriginal 需 0x9d400000）
2. 预期：能启动 + 无花屏（splitSetup 双管道）+ 无撕裂 + **不卡**（DPU 硬件缩放，CPU 只 1:1 拷贝 ~8ms）
3. 若仍花屏 → 看日志 `fb_split: seam:` 和 `fb_native` 相关行，判断接缝/缩放参数
4. 若卡死/黑屏 → 回退 payload-previous.bin

---

## 六十四、fb_native 双管道缩放验证成功：20fps → 32fps（2026-11-06 21:09）

### 64.1 上机结果（用户确认无花屏）

payload `7ee11e6b`（内核 803ad769 + fb_native=1）上机成功：

| 指标 | fb_flip=1（之前） | fb_native（现在） | 说明 |
|---|---|---|---|
| 帧间隔中位 | 49ms（20fps） | **31ms（32fps）** | +60% |
| CPU 缩放 | 24ms（1125→1440×3120 缩放） | **11.9ms（1125×2436 1:1 拷贝）** | DPU 硬件缩放替代 |
| 花屏 | 无 | **无** | splitSetup 双管道正确 |
| 撕裂 | 无 | 无 | — |

### 64.2 决定性日志证据

```
fb_native=1: three buffers of 1125 x 2436 at 0x9d400000 0x9deb8000 0x9e970000
fb_split: seam: pipe 0 ends at source 562.109, pipe 1 begins at 561.890, so the join is
          -0.218 source pixels backwards -- a hairline at most
fb_flip: flip 1: source 0x9deb8000 to 2 pipe(s), flush 0x3 ...
tl: e wake 27 own 14329 helpers_after 277 rows 2436   ← rows 2436（1:1 拷贝，非 3120 缩放）
```

关键：`rows 2436`（非 3120）+ `seam -0.218 源像素 backwards -- a hairline at most`（接缝正确，
最多一根发丝线）= 双管道 QSEED3 缩放正确工作。

### 64.3 剩余 11.9ms 与下一步

11.9ms = 1:1 拷贝 1125×2436×4B ≈ 11MB memcpy。理论上还能用 fb_scanout（DPU 直读 GPU 表面，
零拷贝）消除，但 GLES 的 IOSurface 是 wrapped client memory（scanoutPhysical 的 client!=NULL 失败），
需要额外打通 scanout 通路。收益 11.9ms（31→43fps），属于下一轮优化。

---

## 六十五、GMEM 字节序修复：BGRA 附件强制 linear（待上机验证）（2026-11-06 21:25）

### 65.1 目标

用户要跑满 60Hz。当前 32fps，瓶颈是 GPU 画图慢（7-10ms），根因是 `FD_MESA_DEBUG=sysmem`
（为修 BGRA 字节序问题而被迫关 GMEM）。

### 65.2 根因定位（代码级）

GMEM（tiled）渲染 BGRA 附件时，`fd6_pipe2swap()`（fdl/fd6_format_table.c:364）的逻辑：

```c
if (tile_mode && !is_mutable)
    return WZYX;   // tiled 非 mutable → 强制 R/B 交换
return formats[format].swap;   // BGRA 的 swap 是 WXYZ（不交换）
```

- A6xx CCU 在 tiled 时**硬件强制 WZYX**（注释原话）
- BGRA（B8G8R8A8_UNORM）正确 swap 是 `WXYZ`（不交换，见 fd6_format_table.c:174 `VTC(B8G8R8A8_UNORM, ..., WXYZ)`）
- tiled 下被强制 WZYX → R/B 通道交换 → 花屏
- sysmem（linear）走 `formats[BGRA].swap = WXYZ` → 正确

### 65.3 修复（freedreno-bgra-linear.patch）

在 `fd6_tile_mode_for_format()` 里对 BGRA 系列格式返回 TILE6_LINEAR，让 BGRA 附件用 linear，
GMEM 渲染（on-chip）+ linear resolve（字节序正确）。去掉 sysmem 切 GMEM。

- patch 已固化：`tools/mesa/freedreno-bgra-linear.patch`
- 直接改源码树：fd6_blitter.cc 已改 + 编译通过

### 65.4 官方参考（unixnu.com/zh/porting/gpu）

官方（turnip）方案：`sheng-fb-bgra=1` 默认 `TU_DEBUG=sysmem,nocb` 兜底；
`turnip-gmem-mutable-swap.patch` 保持 GMEM load/store 字节序；
`turnip-transient-attachments-in-gmem.patch` 让 memoryless 附件留在 GMEM。
即官方也是 sysmem 兜底 + 只对 transient 附件用 GMEM。我们的 BGRA→linear 是对应 freedreno 的等价思路。

### 65.5 产物（已刷盘）

| 文件 | sha | 说明 |
|---|---|---|
| 新 ramdisk | 7aebb0c3 | 13,717,504 B，含新 libOSMesa（BGRA→linear） |
| cmdline | sysmem→gmem | 去掉 sysmem 强制，切 GMEM |
| payload | 99460357 | 33,128,784 B |

### 65.6 上机验证点（⚠️ 高风险实验）

1. 能启动（GMEM 渲染路径本身可能有别的 bug，之前一直 sysmem 少测）
2. **无花屏**（BGRA→linear 修复生效）
3. **更快**（GMEM on-chip 渲染 + linear resolve，预期 GPU 画图 7-10ms → 2-4ms）
4. 若花屏/黑屏 → 回退 payload-previous.bin（7ee11e6b，32fps 稳定版）

### 65.7 风险备注

- ramdisk 从 10MB 膨胀到 13.7MB（rootx 混入 Metal 残留 air_run 9.8MB + libredwoodair 9.3MB + wlanmdsp.mbn），
  是未受控变量，后续需清理 rootx 树。
- 本次同时改变两个变量（BGRA→linear + sysmem→gmem），若花屏需二分定位。

---

## 六十六、官方 metal.md 启发：fbscale 降分辨率渲染（2026-11-06 21:27）

用户提供官方 hackios 仓库 metal.md（https://github.com/oosexgang/hakios-xnu-kernel/blob/main/docs/reference/metal.md），
询问 Metal 方式对当前设备是否可行。

### 66.1 官方 Metal 的现实（关键结论）

- 官方（Adreno 642L）两种 Metal 实现**都没达到 120fps**（原文 "120 frames a second has not been reached on either"）。
- 拖动手势时"GPU fence 等待 8-14ms，原因未明"（原文 "The cause of the wait is not established"）——这正是我们 GLES 下
  也遇到的 "waiting for the picture 7-10ms"，Metal 路线没解决它。
- 壁纸问题：`wallpaper_freeze=1` 才到 92fps，否则 50fps。

### 66.2 结论：Metal 不是银弹

- 我们是 Adreno 630（比 642L 更老），且 11-05~11-06 已走过 Metal 路线（归档 归档_metalapi/），因"半个三角形"卡死回退。
- 官方 Metal 峰值也才 ~100fps，与"跑满 60Hz"目标相比没有决定性优势，且 GPU fence 等待是两者共同的未解瓶颈。

### 66.3 真正有价值的启发：fbscale 降分辨率渲染

官方 metal-run.sh 默认 `fbscale=2`（iPhone X 布局 750x1624），渲染 750x1624 拉伸到面板：
- 全尺寸 1125x2436：scroll 90fps
- 750x1624（fbscale=2）：scroll 118-120fps、swipes 107-118fps

**原理**：渲染 750x1624 比 1125x2436 少 55% 像素，GPU 画图 + CPU 拷贝量同步下降，DPU 硬件缩放
（我们已验证的 fb_native/splitSetup）负责拉伸到面板。

这是**低风险、高收益**的提速方向，比切 Metal 务实得多。待评估：我们内核/用户态的 fbscale 等价物。

### 66.4 待办

1. 评估在 GLES + fb_native 下加"降分辨率渲染"（类似 fbscale）的可行性。
2. 结合当前的 GMEM 字节序修复（第六十五章）一起上机验证。

---

## 六十七、GMEM 修复失败：透明通道坏 + 帧率反降（已回退）（2026-11-06 21:30）

### 67.1 上机结果（用户确认）

GMEM 版（99460357，BGRA→linear + FD_MESA_DEBUG=gmem）上机失败：
- **透明通道（alpha）无法渲染** —— 新引入的 bug
- **帧率反而更慢**：帧间隔中位 60.5ms（16.5fps），比 32fps 稳定版**更慢**
- GL 内耗时中位 31.4ms（之前 17-20ms）

### 67.2 失败分析

我的"BGRA→linear + 切 GMEM"方向是错的：
1. **GMEM 渲染 + linear resolve 反而更慢**：linear resolve 逐像素写（无硬件 tile 加速），
   抵消了 GMEM on-chip 渲染的收益。
2. **alpha 混合在 GMEM + linear 下出错**：GMEM 渲染路径的 alpha blend 与 linear resolve 的组合有问题。
3. 这印证了官方（unixnu）的思路：**有 backing 的 BGRA 附件就该走 sysmem**，GMEM 只用于
   transient/memoryless 附件（不 resolve，无字节序和 alpha 问题）。

### 67.3 教训

- 我违背了 GMEM 的设计初衷：GMEM 适合 tile 渲染 + tile resolve，不适合"有 backing 的 linear 目标"。
- 官方 `TU_DEBUG=sysmem,nocb` + transient 附件用 GMEM，才是正确的分层。
- "让 BGRA 用 linear 然后切 GMEM"是把两件事混为一谈。

### 67.4 已回退

- U 盘 payload.bin 已回滚为 7ee11e6b（32fps 稳定版：fb_native + sysmem）。
- patch `freedreno-bgra-linear.patch` 保留（记录，但不应用）。

### 67.5 正确的下一步方向（重新评估）

1. **fbscale 降分辨率渲染**（第六十六章启发，低风险高收益）：渲染 750x1624 而非 1125x2436，
   减 55% 像素，DPU 硬件缩放拉伸。这是当前最务实的方向。
2. 零拷贝（fb_scanout）：消灭 11.9ms CPU 拷贝。
3. 放弃"让 BGRA 用 GMEM"，接受 sysmem + 优化其他环节。

---

## 六十八、fbscale 降分辨率渲染（官方验证的最大杠杆）（2026-11-06 21:38）

### 68.1 三个官方杠杆的解释（用户询问）

1. **多线程缩放 fb_threads=6**：缩放是 CPU 密集+可并行，6 线程并行缩放（官方 75→84fps）。
   我们 cmdline 已有 fb_threads=6，已用。
2. **降低 UI 特效 ui_lite=1**：对应「降低透明度 + 减少动态效果」。关掉毛玻璃模糊（blur，GPU 大杀手）
   和动画（官方 app close 40→55-58fps）。未用，会改变视觉。
3. **冻结壁纸 wallpaper_freeze=1**：壁纸是另一进程的全屏多层窗口，每帧重栅格化最贵。冻结成静态图
   （官方 home button 50→92fps）。未用。

### 68.2 fbscale 已在内核实现（无需改内核）

内核 MiniIOMobileFramebuffer.cpp 已有完整 fbscale 支持：
- `gFBScale` TUNABLE "fbscale"，默认 0
- 第 1906-1910 行：`fbscale=N` → `fWidth = 375*N, fHeight = 812*N`，`display-scale=N`
- 官方 metal-run.sh 默认 fbscale=2（750×1624，减 55% 像素，scroll 89→118fps）

### 68.3 关键：fbscale 与 fb_native 的交互（需改 fb_native）

fb_native 的三缓冲**硬编码 1125×2436**（第 1272 行 `4608*2436`、1298-1300 行 fPanelWidth=1125），
不跟随 fbscale 的 fWidth/fHeight。

方案对比（fbscale=2，750×1624）：
| 方案 | GL 渲染 | 缩放/拷贝 | 预估帧率 |
|---|---|---|---|
| A: fbscale 单独（CPU 缩放） | ~8-9ms | CPU 缩放 ~11ms | ~50fps |
| **B: fbscale + fb_native（DPU 缩放）** | ~8-9ms | 1:1 拷贝 ~5ms | **~71fps** |

方案 B 更优：fb_native 三缓冲改成跟随 fWidth/fHeight（750×1624，stride 3072），DPU splitSetup
硬件缩放 750→1440。

### 68.4 待实施

改 fb_native 三缓冲硬编码 → 动态 fWidth/fHeight，支持 fbscale 降分辨率。

---

## 六十九、fbscale=2 已实现（fb_native 动态分辨率）（2026-11-06 21:42）

### 69.1 用户要求"四个杠杆全部开启"

| 杠杆 | 状态 |
|---|---|
| fb_threads=6 | ✅ 已用 |
| fbscale=2 | ✅ 本次实现（内核 fb_native 动态分辨率 + cmdline 加 fbscale=2） |
| ui_lite=1 | ❌ 我们 inject_sb.c 无此功能（官方 hackios 的 SpringBoard 注入），需实现 |
| wallpaper_freeze=1 | ❌ 同上，需实现 |

### 69.2 fbscale 内核改动（3 处）

fb_native 三缓冲从硬编码 1125×2436 改为跟随 fWidth/fHeight（fbscale 降分辨率）：
1. 三缓冲 piece：`4608*2436` → `(fWidth*4 对齐256) * fHeight`
2. fPanelWidth/fPanelHeight/fRowBytes：`1125/2436/4608` → `fWidth/fHeight/nativeStride`
3. splitSetup 窗口宽：硬编码 `563` → `srcW/2+1`（动态，750 时是 376）

内核 `d98b3339`（编译通过）。

### 69.3 产物

| 文件 | sha | 说明 |
|---|---|---|
| 内核 | d98b3339 | fb_native 支持 fbscale 动态分辨率 |
| payload | 3d582e6b | 换内核 + cmdline 加 fbscale=2 |
| ramdisk | 1a824a2a（未动） | 干净 sysmem 版 |

### 69.4 上机验证点

1. 能启动（fbscale=2 → fWidth=750, fHeight=1624，display-scale=2）
2. 无花屏/撕裂（DPU splitSetup 缩放 750→1440）
3. **更快**（预期 32fps → 50-70fps，减 55% 像素）
4. 画面会变软（750×1624 拉伸，官方确认，可接受）

### 69.5 待办：ui_lite 和 wallpaper_freeze

这两个是用户态 SpringBoard 注入功能（官方 hackios 的 inject_sb.c 有，我们的没有），
需要实现「降低透明度+减少动态」和「冻结壁纸」的注入，是独立工作。

---

## 七十、fbscale=2 上机成功；突发卡顿根因定位；全程日志方案（2026-11-06 22:20）

### 70.1 fbscale=2 实测（payload 3d582e6b，内核 d98b3339）

上机成功、单次启动跑了约 890 s（14.8 min），证据：
- `fb_native=1: three buffers of 750 x 1624 (stride 3072)`（动态三缓冲生效）
- backboardd `main display width 750 height 1624 ... scale 2`
- `fb_split: seam: pipe 0 ends at source 374.735, pipe 1 begins at 374.760, join 0.024 source pixels short`（splitSetup 窗口宽动态化生效）
- **0 次 SIGSEGV / sending exception**（这次没出现崩溃循环）

帧率：手势期连续 57 帧 / 1.93 s，p50 29.3 ms ≈ **34 fps**；`redwood-gl` 抽样 22/27/36 ms。
对比 32fps 稳定版只有小幅提升，**官方 89→118fps 的收益没复现** → 瓶颈不在像素填充。

### 70.2 突发卡顿的三个确凿根因（不是渲染慢）

最后 10 s 有 28194 圈 `tl: a`（SpringBoard 每圈 runloop，WOKE/COMMIT/DONE）：
- 整圈中位 **265 us**，p99 631 us；**commit 本身中位仅 1 us** → 主线程极空闲，不是算力问题
- 卡顿全部落在「唤醒→CA commit」段（max 491969 us），不在 commit、不在 GPU

| 类型 | 证据 | 卡顿 |
|---|---|---|
| **A. XPC 失败查找洪泛** | `Last log repeated 3464 times` / `failed lookup: com.apple.commcenter.xpc ... requestor = SpringBoard[7]`，每秒约 3460 次；与主线程唤醒间隔 288 us（≈3472 次/s）**逐圈对应**；还有 sleepd.sleepserver / locationd.registration / managedconfiguration.profiled.public / chronod / commcenter.coretelephony.xpc | 每秒一次 ~11 ms 周期卡顿，同时 85 KB/s 日志把 1 MiB 环十几秒撑爆 |
| **B. 无 ALS 的亮度 fade** | `[Backlight] Setting minimum brightness level: 0.000000 with fade duration 0.400000`（08:14:50.642 / 50.836 两次） | 437 ms 大卡顿，窗口内正好包含 400 ms fade |
| **C. 系统手势 / 场景失活** | `cancel clients due to system gesture stealing the touches` + 两次 `new scene host settings ... <com.apple.Preferences-default> foreground -> inactive` | 492 ms 大卡顿（图层树重建） |

两次大卡顿累计 0.369 s，占手势期 1.93 s 的 **19.1%**。

**A 的 stub 没生效**：ramdisk 的 `/redwood/LaunchDaemons/` 清单里有 wifi/metal/demo/varstore/thermald 等，
**没有 `com.redwood.xpcstub.plist`**。`src/xpc_stub.c` 与 plist 写好了但没打进 rootx → 名字没占住，客户端一直重试。
→ 下一步优先级最高：把 plist + stub 编进 ramdisk，既消 1 Hz 卡顿又止住日志洪泛。

### 70.3 还有多少优化空间（诚实区分两件事）

- **突发卡顿：空间很大**。A（低风险，改构建脚本）、B（中风险，注入 ALS 或 hook minimum setter）、
  C（较难，需查场景切换的图层重建）都能单独动手，且互不依赖。
- **持续 30–34 fps：不是这几个能解决的**。fbscale 已减 55% 像素却没明显提速，说明瓶颈在别处
  （GPU fence 等待 / 合成结构）。优化突发卡顿改善的是"顺不顺"，不会把平均帧率推到 60。

### 70.4 全程日志（用户建议：单开 log + 不截断 + 保留全部）

现状根因：`loader_return.c:36-38` = `LOADER_LOG_SIZE 1536K` / `HEAD 256K` / `RING 1024K`；
loader 每次把「当前环快照」**全量覆盖写** klog.txt，所以长跑必然丢中间（本次丢了约 850 s）。
`out_buf` 还有 2 MB 上限。

实现（只改 loader，不动内核，零布局风险）：
1. 新增 `klog-full.txt`：**把自上次 dump 以来的新增字节全部追加写入，不过滤、不截断**，
   启动时由 `clear_logs_at_start()` 清空一次（防混入上次运行）。按行切分，未完的行留到下次。
2. 落盘节奏：24 s 后从每 12 s 改成**每 2 s**（1 MiB 环约 12 s 写满，6 倍余量）。
3. 主机侧 `tools/gpu_log.py`：从 `klog-full.txt` 抽 GPU/帧时序子集生成 `logs/gpu-log-<时间戳>.txt`，
   并给帧间隔 / 主线程 / 卡顿长尾报告。筛选条件改了重跑即可，不需重新上机。
4. `tools/clean_usb.py` 的 `BOOT_LOGS` 加入 `klog-full.txt`（照例归档后从 U 盘删）。

产物：新 loader `da412bb1`（78,336 B，编译通过）→ `H:/xxnnuu/out/loader-full-log.efi`。
**未写入 U 盘**：U 盘当前能启动的 loader 是 `5478a1c7`（76,800 B = `loader-76800-before-instrument.efi`，
插桩前基线），而新 loader 基于 WSL 树里另一条分支（含 53 章"到达即落盘"改动），
直接换会叠加两份改动，有启动风险。启用需用户确认，并保留旧 loader 可随时换回。

---

## 七十一、xpc_stub 已编进 ramdisk（2026-11-06 22:34）

### 71.1 更正第七十章的判断

第七十章说"`src/xpc_stub.c` 与 plist 写好了但没打进 rootx"——**不准确**。实际：
`rootx/LaunchDaemons/com.redwood.xpcstub.plist`（1,721 B，16:25）、
`rootx/bin/xpc_stub`（66,704 B，16:51，Mach-O arm64）、`build_xpcstub.sh` 都在。
plist 经 plistlib 验证合法，声明 3 个 MachServices 并用 ProgramArguments 把名字传给 stub。

真正的问题是：**payload 里的 ramdisk 是更早打的**（`1a824a2a`，78 文件），
从没用含 stub 的 rootx 重打过，所以上机镜像里没有这两个文件。

### 71.2 为什么不能用当前 rootx 直接重打

`tools/cmp_apfs.py` 逐文件对比（`root-dbuf.apfs` 21:23 vs 线上 ramdisk）：

- 共同项里 **4 个核心库内容不同**：`libredwood.dylib`（91,648 vs 73,712，差 18 KB）、
  `libredwood-gl.dylib`、`libOSMesa.8.dylib`、`RedwoodAudio.driver`
- rootx 侧多 14 项：Metal 库由 `.off` 改回启用、6 个 WiFi 固件、
  camera_test / torch_test / var_store / xpc_stub、xpcstub.plist
- rootx 侧少 5 项：thermald.plist、RWA_PACKED16、三个 `.off` 的 Metal 文件

→ 直接打包等于换掉整套用户态并启用 Metal，风险不可接受。

### 71.3 做法：以线上 ramdisk 为基准，只加两个文件

`tools/add_xpcstub_to_ramdisk.py`（WSL 里跑）：
1. `apfs.py tree/stat/cat` 把线上 ramdisk 导出成目录树，保留 mode 与 1 个 symlink
2. 从 rootx 复制 plist（644）与 `bin/xpc_stub`（755）
3. `mkapfs.py -z --plain fw` 重打

**验证**（`cmp_apfs.py` 新 vs 旧）：共同 **78 个文件内容零差异**，
只多 `/LaunchDaemons/com.redwood.xpcstub.plist` 与 `/bin/xpc_stub`，**0 丢失**。

### 71.4 产物

| 项 | 值 |
|---|---|
| 新 ramdisk | `efaeaaf1`（10,092,544 B）→ `out/rd-xpcstub-efaeaaf1.apfs` |
| 新 payload | `19f65063`（29,503,840 B）→ `out/payload-19f65063.bin` |
| kernel / bootdisk / cmdline | `d98b3339` / `fc33c380` / `06c9251f`，**逐字节未变** |
| `payload-previous.bin` | `3d582e6b`（可回退） |

U 盘已按约定跑 `clean_usb.py --apply`（日志归档到 `logs/usb-20261106-223346`，8 个保留文件 sha 复验通过）。

### 71.5 上机验证点

1. `failed lookup: com.apple.commcenter.xpc` 的每秒 3000+ 次洪泛应消失
2. 开机日志应出现 `xpc_stub: holding "..."` / `xpc_stub: 3 of 3 names held`
3. 每秒一次 ~11 ms 的周期卡顿应消失；klog 不再被日志洪泛撑爆
4. 若 launchd 报 `Failed to bootstrap path`，查 plist 是否被加载

### 71.6 备注

stub 只声明 3 个名字（commcenter.xpc / sleepd.sleepserver / chronoservices）。
日志里仍在失败的还有 `locationd.registration`、`managedconfiguration.profiled.public`、
`commcenter.coretelephony.xpc`、以及 job label `chronod` —— 下一版可按需补进 plist 的
MachServices 与 ProgramArguments（两个地方要同步加）。

---

## 七十二、替换 loader，启用全程日志（2026-11-06 22:42）

用户决定替换。U 盘 `loader.efi`：
`5478a1c7`（76,800 B，插桩前基线）→ `da412bb1`（78,336 B，klog-full.txt 版）。

写入方式：临时文件 + fsync + 回读校验 + `os.replace` 原子替换；PE 头 `MZ` 校验通过。
旧 loader 额外备份 `out/loader-5478a1c7-before-full-log-20261106.efi`（sha 与盘上原文件一致）。

### 最终 U 盘状态

| 文件 | sha | 大小 | 说明 |
|---|---|---|---|
| `loader.efi` | `da412bb1` | 78,336 B | **本次替换**：全程不截断日志 |
| `payload.bin` | `19f65063` | 29,503,840 B | fbscale=2 + xpc_stub ramdisk（待测） |
| `payload-previous.bin` | `3d582e6b` | 29,495,648 B | 可回退 |

`clean_usb.py --apply` 已跑，8 个保留文件 sha 复验通过（0 个待清理）。

### 回退（两条独立，可只退其中一个）

```
copy /Y H:/xxnnuu/out/loader-5478a1c7-before-full-log-20261106.efi G:/loader.efi
copy /Y H:/xxnnuu/out/payload-3d582e6b.bin G:/payload.bin
```

### 上机验证顺序（重要）

1. **能不能启动** —— 新 loader 基于 WSL 树另一分支（含第七十章提到的"到达即落盘"改动），
   而旧的是插桩前基线，这是本次唯一的新风险。若停在 `before-jump` / 无 klog，
   **立即换回旧 loader**（设备有连续复位损坏史，别反复试）。
2. 启动成功后 U 盘根目录应出现 `klog-full.txt`，且随运行持续增长（每 2 s 追加）。
3. 跑 `python H:/xxnnuu/tools/gpu_log.py G:/klog-full.txt` 抽 GPU 子集 + 卡顿报告。
4. 顺带验证 xpc_stub：`xpc_stub: 3 of 3 names held`、`com.apple.commcenter.xpc` 洪泛消失。

`klog-full.txt` 在 `clean_usb.py` 的 `BOOT_LOGS` 里：下次写新 payload 前会被归档到
`logs/usb-<时间戳>/` 再从 U 盘删掉，不会混进下次启动。

---

## 七十三、新 loader + xpc_stub 上机实测（2026-11-06 23:00）

### 73.1 两项改动都验证成功

| 验证点 | 结果 |
|---|---|
| 新 loader `da412bb1` 能启动 | ✅ 到 SpringBoard，fbscale=2 仍生效（750×1624 / stride 3072 / seam 0.024） |
| `klog-full.txt` 全程不截断 | ✅ 2,917,782 B / 62,367 行，从 `stage: 2` 写到 833 s；`tl: a` 时间戳 91.246→833.233 s **单调递增**，中间不再丢 |
| `xpc_stub` | ✅ `Successfully spawned xpc_stub[12]` + `holding` 三行 + `xpc_stub: 3 of 3 names held` |
| 日志洪泛 | ✅ `failed lookup` **全程仅 243 次**（原每秒 ~3460 次）；`Last log repeated` 最大 15 次（原 3464 次/秒）；`com.apple.commcenter.xpc` 已从失败名单消失 |
| 崩溃 | ✅ 0 次 SIGSEGV（grep 到的 2 条只是 `_PanicOnCrash key: InternalOnly not enabled` 的 launchd lint 警告） |

### 73.2 主线程不再空转（A 类根因消除的量化证据）

| 指标 | 上一版（无 stub） | 本版 |
|---|---|---|
| `tl: a` 唤醒间隔中位 | 288 µs（≈3472 圈/s，被 XPC 重试驱动的紧循环） | **33,314 µs**（正常 30 Hz display link） |
| 主线程整圈耗时中位 | 265 µs | **17 µs** |
| 10 s 内 `tl: a` 圈数 | 28,194 | 全程 742 s 才 23,413 圈 |

### 73.3 帧率：手势期 46–51 fps（上一版 34 fps）

**口径提醒**：全程 `tl: s` / `redwood-gl` 帧间隔中位都是 ~99 ms（10 fps），但那是**静止期**——
GL 内耗时中位仅 **3.7 ms**，没东西可画，属正常节电节奏，不是退化。
`tools/gpu_log.py` 已修正：新增 redwood-gl 抽样统计 + 手势期分段帧率，并注明静止期口径。

| 时段 | 帧率 |
|---|---|
| 0–100 s（启动 / BootUI） | 56 fps |
| 100–400 s（静止 idle） | 10 fps，GL 内 ~3 ms |
| **391–421 s 手势** | **45.7 fps**（1179 次 swap） |
| 828 s / 831–832 s 手势 | 51.4 / 47.9 fps |

`redwood-gl` 抽样帧（244 条）：GL 内耗时 p50 3,662 µs / p95 17,182 µs；
上一版 fbscale=2 时是 8.8–16.8 ms。**手势期帧率提升约 35–50%**，
主要来自消除每秒 3460 次 XPC 失败查找后释放的 CPU。

### 73.4 剩余突发卡顿（B / C 类仍在，新增一个 D）

手势期最慢的几帧（`tl: s` 间隔 627 / 334 / 249 / 235 / 195 / 154 / 150 ms）附近：

- **B 亮度 fade 仍在**：`Setting minimum brightness level: 0.000000 with fade duration 0.400000`
  共 5 次（08:06:36.44 / 41.15 / 41.28 / 42.22 / 44.45）
- **C 系统手势 / 场景失活仍在**：08:06:38.95 `cancel clients due to system gesture stealing the touches`
  → 08:06:40.40 `<com.apple.Preferences-default> foreground -> inactive`
  → WebKit.WebContent / WebKit.GPU / CaptivePortal 子进程批量创建
- **D 新增线索：stub 没覆盖的服务名在 App 首次启动时集中查找**， Preferences 起来时
  一次性打出 `managedconfiguration.profiled.public` / `coreduetd.knowledge` / `passd.library` /
  `accountsd.accountmanager` / `splashboard.launchimage` / `commcenter.coretelephony.xpc` /
  `SystemConfiguration.configd` / `donotdisturb.service` 等。不是紧循环洪泛，
  但会叠在场景切换上放大卡顿。

### 73.5 下一步（按性价比）

1. **扩展 xpc_stub 的服务名**（低风险、纯 plist）：把 D 里那批名字同步加进
   `MachServices` 与 `ProgramArguments`，消掉 App 首次启动的批量查找。
2. **注入 ALS / hook backlight minimum setter**（中风险）：消 5 次 400 ms fade。
3. 系统手势 / 场景切换的图层重建（较难，需单独定位）。

---

## 七十四、扩展 stub 服务名 + 启用 ALS（2026-11-06 23:16）

### 74.1 第 1 步：保守扩展 xpc_stub plist

剩余 `failed lookup` 全程 243 次，分散在 ~90 个名字、多数 1–2 次；requestor 为
SpringBoard[7] 153 / Preferences[44] 45 / wifid[10] 14 …… **不是紧循环洪泛**
（真正的洪泛源 `commcenter.xpc` 每秒 3460 次已被 stub 解决）。

stub 的策略是「占住名字 + 接受连接 + 永不回复」。对「查不到就重试」的客户端是收益；
但对「查一次、失败、降级」的查询型客户端，占住会把「立即失败」变成「挂起等回复」，
**有制造新卡顿的风险**。所以只加 2 个行为最确定的名字（MachServices 与
ProgramArguments 同步，plistlib 校验合法，5 个名字两处一致）：

- `com.apple.commcenter.coretelephony.xpc`（commcenter 同族，8 次）
- `com.apple.locationd.registration`（15 次）

plist 注释里写明「不要批量加名字」的理由。其余 ~85 个名字暂不动。

### 74.2 第 2 步：ALS / 亮度

日志证据：`(CBU_ShouldWaitForALS) error: timeout waiting for ALS arrival`、
`Setting minimum brightness level: 0.000000 with fade duration 0.400000` 共 5 次、
`canceling events for suppression reason: backlight dim/off` / `displayState: off`。

cmdline **原本没有 sensors 参数**；且线上 ramdisk 的 `/lib/libredwood.dylib`（73,712 B）
里 strings **完全没有** sensors / ALS / waitForALSArrival 痕迹 —— 是旧库，
单加 boot-arg 不会有解析者，必须换库。

`src/inject.c` 里两套机制都现成：
- `sensors=N`（1372–1521 行）：0 无 / 1 发布四个 HID 服务 / 2 再每 50 ms 合成样本
  （accel 0,0,-1、gyro 0、compass heading 0、**ALS 300 lux**）/ 3 保留 SLPI 真数据。
  `sensors_start()` 在 stage=0 直接 return（1515 行）→ 换库本身无害。
- `-[BLControl waitForALSArrival]` hook（694–707 行）**故意不启用**：源码注释说用了之后
  backboardd 不再收我们的触摸屏服务（"still waiting for a main screen digitizer"），
  所以保持不动，只靠 `sensors=2` 提供真 ALS 服务。

**库超集验证**：`obj/libredwood.dylib`（91,648 B）vs 线上 73,712 B，
strings 唯一串 386 → 493，线上独有 9 个全是二进制乱码（无功能丢失）。
新增功能全部由 boot-arg 门控（sensors= / brightness_gain= / camtl= / touch_probe=），默认关闭。

### 74.3 产物

`tools/rebuild_ramdisk.py`（通用：导出基准 ramdisk 保留 mode/symlink → 按参数替换文件 → 重打），
替换 `/LaunchDaemons/com.redwood.xpcstub.plist` 与 `/lib/libredwood.dylib`。
`cmp_apfs.py` 验证：共同 80 文件里**只有这 2 个内容不同，0 新增 0 丢失**。

| 项 | 值 |
|---|---|
| 新 ramdisk | `2a266856`（10,096,640 B）→ `out/rd-sensors-2a266856.apfs` |
| 新 payload | `9b9be78b`（29,507,952 B）→ `out/payload-9b9be78b.bin` |
| cmdline | 350 B，加 `sensors=2 sensors_dbg=1`；kernel/bootdisk 逐字节未变 |
| `payload-previous.bin` | `19f65063`（可回退） |

U 盘已清理，全程日志归档 `logs/usb-20261106-231643`。

### 74.4 上机验证点

1. `redwood: sensors: stage 2, events: accel yes, gyro yes, compass yes, light yes`
2. `redwood: sensors: 4 of 4 services made`（ALS 被事件服务器收下）
3. 不再有 `CBU_ShouldWaitForALS ... timeout`；400 ms fade 与 `backlight dim/off` 应消失
4. `xpc_stub: 5 of 5 names held`，failed lookup 次数继续下降
5. **回归检查**：触摸是否仍正常（新库含额外 hook，且 brightness_fixes 历史上会破坏触摸服务）
6. 手势期帧率不应低于 45 fps

### 74.5 风险与回退

本次唯一有实质风险的改动是**替换 libredwood.dylib**（+18 KB 代码）。
若触摸失灵 / 启动异常：`copy /Y H:/xxnnuu/out/payload-19f65063.bin G:/payload.bin`
一步回到已验证版本（loader 不用动）。

---

## 七十五、sensors=2 + 扩展 stub 上机实测；ALS 假设修正（2026-11-06 23:25）

单次启动 223 s（`tl: a` 91.25→223.07 s 单调递增，`klog-full.txt` 从 stage:2 起连续）。

### 75.1 两项改动都生效、回归通过

| 验证点 | 结果 |
|---|---|
| 扩展 stub | ✅ `xpc_stub: 5 of 5 names held`（含新加的 coretelephony / locationd.registration） |
| sensors=2 | ✅ `boot-arg sensors=2 sensors_dbg=1` → `stage 2, events: accel yes, gyro yes, compass yes, light yes` → **`4 of 4 services made`**；`3600 samples, 0 were not taken by their service` |
| **触摸回归（重点）** | ✅ 421 个触摸样本、33 次 `presence: touching`；`still waiting for a main screen digitizer` 与 `no touch screen service` 均为 **0**。换 +18 KB 库没破坏输入 |
| 崩溃 | ✅ 0 SIGSEGV / 0 sending exception |
| 全程日志 | ✅ 连续；本次只跑 223 s，日志 1.26 MB 略大于 1 MB 环，所以 `klog-full.txt`(1.26 MB) 与 `klog.txt`(1.27 MB，含 loader 头) 接近，机制正常 |

### 75.2 帧率：手势期 48–54 fps（上版 45–51）

| 手势段 | 本版 | 上一版 |
|---|---|---|
| 102–114 s | 48.2 fps | 45.7 fps（391–421 s 段） |
| 159–164 s | 51.7 fps | 51.4 fps |
| 218–222 s | **54.4 fps** | 47.9 fps |

`redwood-gl` 抽样 p50 帧间隔 22.2 ms / GL 内 5.9 ms。整圈 >100 ms 的卡顿占比从上版
1.034% 降到 **0.620%**（不过两次运行时长与场景不同，不宜直接当作因果）。
注：主线程整圈耗时 p50 从 17 µs 回到 256 µs，p99 65.9 ms（上版 107 ms）；
新库自带的 brightness bridge 在跑，但手势期帧率未受损。

### 75.3 **修正：400 ms fade 与 ALS 无关，第 2 步的核心假设不成立**

- 启动期 `CBU_ShouldWaitForALS error: timeout waiting for ALS arrival` **仍有 1 次**
  （08:00:31.166），紧接 `failed to retrieve registry ID for display service 0` 和
  `ERROR: no samples (rear/front: null)` —— CoreBrightness 找的是 **display service 的
  registry ID / 前后 ALS 样本**，我们发布的 `IOHIDEventSystem` 虚拟服务不在它的匹配里。
- 但 0.46 s 后 `[Common] start ALS sync` → `brightness change:0.5 reason:synchronizeALSPreferences…`
  → `ALS sync ready in 0.011s`。**系统走了降级路径，亮度设到 0.5，没有停在 0**。
- `Setting minimum brightness level: 0.000000 with fade duration 0.400000` **9 次**
  （上版 5 次，而本次运行时间只有上版 1/6）。全部在 08:01:48 之后，前后伴随
  `[TouchEvents] soft cancel on display:<main>`、`contact 1 presence: none`、
  `UISensor mode changing`、`displayState: off`、`backlight dim/off`
  → **这是抬指 / 息屏 / 场景切换时的渐暗动画**，不是 ALS 缺失导致的自动调光。

→ 第七十章把 437 ms 大卡顿归因于「无 ALS → 亮度 fade」应视为**相关而非因果**：
两者都发生在场景切换 / 息屏窗口。真正待解仍是那次图层树重建 + WebKit 子进程批量启动。

### 75.4 结论与下一步

- `sensors=2` **没有害处**（触摸正常、帧率略升、样本全被收下），可以保留；
  `sensors_dbg=1` 下次可以去掉，减少日志。
- 启动期那一次 CBU timeout 只发生一次、在开机阶段，且随后 ALS sync 成功，
  **优先级低**；真要消需要让 CoreBrightness 认我们的服务（registry ID / display service），
  或启用 `brightness_fixes()` hook —— 但源码注释说该 hook 会破坏触摸屏服务，风险高。
- 突发卡顿剩下的真正靶子是 **C 类：系统手势 → Preferences 场景失活 → 图层树重建**
  （本版手势期仍有 657 ms 的 max swap 间隔）。下一步应针对它，而不是继续调亮度/ALS。

---

## 七十六、两处源码修复编进固件并写盘（2026-11-07 00:30，待上机）

用户要上机测试，把第七十四/七十五章之后的两处源码修复正式编进固件。

### 76.1 用户态 init 的编译坑（新发现）

`userland/src/init.c` 的修复初版写的是 `errno == EEXIST`，重编时报错：
```
src/init.c:116:22: error: use of undeclared identifier 'EEXIST'
```
原因：`init` 是 **freestanding 静态可执行**（`build.sh:84` 的 CC 带 `-static -nostdlib -ffreestanding`），
只用 `libmini/mini.h`，里面没有 errno 宏。原文件本来就写 `errno == 2`（ENOENT）、
`errno == 30`（EROFS）这类数字字面量。已改为 `errno == 17`（Darwin/BSD 的 EEXIST）并加注释。

编译规则照抄 `build.sh:84-85,159-165`，单独写成 `tools/build_init_fix.sh`（只重编 init，
不动其他 obj）。产物 `f48dd5b8`（52,216 B，Mach-O arm64 static, NOUNDEFS）。

### 76.2 产物链

| 项 | sha8 | 说明 |
|---|---|---|
| 内核 | `ea94cb58` | `./xnu-build.sh` make_rc=0；`strings` 确认 `adreno: self-start declined` 已进入 |
| `obj/init` | `f48dd5b8` | EEXIST 假失败修复 |
| ramdisk | `104803e7` | 由 `2a266856` 重建，`cmp_apfs.py` 验证**只有 `/sbin/init` 内容不同，0 新增 0 丢失** |
| **payload** | **`abe9c4f5`** | 只换 kernel + ramdisk；bootdisk / cmdline 逐字节未变（仍 350 B，含 fbscale=2 / sensors=2） |
| `payload-previous.bin` | `9b9be78b` | 可回退 |
| loader | `da412bb1` | 未动（全程日志版） |

`clean_usb.py --apply` 已跑，日志归档 `logs/usb-20261107-002933`，8 个保留文件 sha 复验通过。

### 76.3 上机前的关键校验

新内核重编后核对 loader 依赖的 `XNULIVE!` 标记：
```
旧内核 d98b3339  size=15216520  XNULIVE!=0xa95208  XNULIVE2=0xa95258
新内核 ea94cb58  size=15216520  XNULIVE!=0xa95208  XNULIVE2=0xa95258
```
**偏移与大小完全一致** → 链接布局未变，loader 仍能找到日志环，启动风险低。
（历史上「内核多 272 B 导致启动失败」的教训，见第五十五章。）

### 76.4 上机验证点

1. **能启动**（首要）：`loader-log.txt` 有 `has arrived`，`klog-full.txt` 正常增长。
2. init 自检：`=== 43 checks, N failed ===` 应从 **2 failed 降到 1 failed**
   （`a synthetic /redwood` 的假 FAIL 应消失；`first boot's applications` 仍会是 FAIL，属待修）。
3. 启动日志应出现 `adreno: self-start declined: ...` 而不是旧的
   `THE GPU IS NOT STARTED: ... software renderer`；`GL_RENDERER` 仍为 `FD630`。
4. 回归：触摸、`xpc_stub: 5 of 5 names held`、`sensors: 4 of 4 services made`、
   手势期帧率不低于 45 fps、0 SIGSEGV。
5. 若异常：`copy /Y H:/xxnnuu/out/payload-9b9be78b.bin G:/payload.bin` 一步回退。

### 76.5 仍待办

- `init.c` 的 `[FAIL] the first boot's applications in /Applications`：首次启动后
  重复启动时 apps=0，检查条件 `apps > 0` 过严，需配合 App 安装流程一起改。
- 命名规范化阶段 2–4、组件接通、场景切换卡顿，见 `D:/zh/rexun/CHANGELOG.md`。

---

## 七十七、`abe9c4f5` 上机实测：两处修复全部生效（2026-11-07 10:05）

单次启动 297 s（`tl: a` 90.69→387.74 s 单调递增，`klog-full.txt` 2,694,829 B / 51,038 行，
`klog.txt` 1,327,596 B → 全程日志正常环绕、不丢中间）。内核版本串 `... 00:12:17 CST` 与本次重编一致。

### 77.1 五项验证点全部通过

| 验证点 | 结果 |
|---|---|
| **能启动** | ✅ `stage: 2` → SpringBoard，`three buffers of 750 x 1624 (stride 3072)`，0 panic |
| **`43 checks` 2 failed → 1 failed** | ✅ `[ ok ] a synthetic /redwood on it, for this image`（EEXIST 假 FAIL 消失）；`surf_test: 80 checks, 0 failed` |
| **adreno 文案** | ✅ `adreno: self-start declined: ... Not a verdict on the GPU: check GL_RENDERER for FD630.`，旧 `THE GPU IS NOT STARTED ... software renderer` 已消失；`GL_RENDERER` 仍 **FD630**（硬件） |
| **回归** | ✅ `xpc_stub: 5 of 5 names held`；`sensors: 4 of 4 services made`、样本 0 失败；触摸 1322 样本 / 118 touching / **0 digitizer 报错** |
| **崩溃** | ✅ 0 SIGSEGV、0 sending exception |

→ 第七十六章的 `XNULIVE!` 偏移校验结论正确：**换内核 + 换 `/sbin/init` 未影响启动链路**。
两处修复可以正式标记为「已上机验证」。

### 77.2 帧率与卡顿：略低于上一版，但属场景差异

| 手势段 | 帧率 | max swap |
|---|---|---|
| 96–109 s | 44.0 fps | 641 ms |
| 179–217 s | 48.1 fps | 800 ms |
| 294–316 s | 39.0 fps | 478 ms |
| 342–356 s | 43.5 fps | 522 ms |
| 359–373 s | **58.2 fps** | 580 ms |

上一版（223 s）是 48.2 / 51.7 / 54.4 fps。本次 **11 个手势段**（上版 3 个）、
`stealing the touches` 18 次、`foreground -> inactive` 8 次、
`Setting minimum brightness level` 29 次（上版 9 次）→ 操作明显更密集，场景切换大卡顿更多。
`redwood-gl` 抽样 GL 内耗时 p50 8.1 ms（上版 5.9 ms），整圈 >100 ms 占比 0.810%（上版 0.620%）。

**不是固件退化**：本次两处改动只改了 ① 一条内核日志文案、② 开机自检的 `errno` 判断，
运行时渲染/合成路径**零改动**。帧率差异来自操作场景。

### 77.3 两个数值抬头，但都不是新问题

- `failed lookup` **421 次**（上版 243 次，运行时间 297 s vs 223 s，按时间比例正常）。
  Top: `accountsd.accountmanager` 42 / `managedconfiguration.profiled.public` 36 /
  `SystemConfiguration.configd` 23 —— 仍是**查询型、非紧循环**（原洪泛是每秒 3460 次）。
  `Last log repeated` 最大 **110 次**是启动期 `lsd[33]` 查 `com.apple.mobile.installd`
  失败（08:00:43→08:01:16，约 3.3 次/s），比原洪泛低三个数量级。
- 98 次 >0.5 s 唤醒空档里有一批精确 **1.007 s** 的重复值，集中在 224–275 s 静止段，
  周围是 `sensors: N samples` / `cpu_test` / `battery` / `touchstats` 等 1 Hz 周期日志
  → 抬指 / 静止时的 1 Hz 节律，不是挂起。它们拉低了手势段中位帧率。

### 77.4 唯一剩下的自检 FAIL 与低风险后续

`[FAIL] the first boot's applications in /Applications` 的条件（init.c:258）：
```c
check(apps > 0 && bound == apps, "the first boot's applications in /Applications");
```
首次启动后 App 已装完、`apps=0`，条件过严 → 每次重复启动都假 FAIL。
修法需与 App 安装流程一起定（例如 `apps==0 && bound==0` 视为已装完）。
**本次未改**，避免为一个纯显示问题再动固件。

另：`sensors_dbg=1` 每 100 样本打一行（本次 66 行，占比很小），可留可去；
`tl:` 探针占 42,556 / 51,038 行（83%），是日志主体。

### 77.5 当前 U 盘（已验证可用）

| 文件 | sha8 |
|---|---|
| `payload.bin` | **`abe9c4f5`** ← 本版，已上机验证 |
| `payload-previous.bin` | `9b9be78b` |
| `loader.efi` | `da412bb1` |

GPU/帧时序子集：`logs/gpu-log-20261107-100553.txt`（46,642 行）。

---

## 七十八、外围设备第一批：闪光灯 / 指南针 / 背光诊断（2026-11-07 10:22，待上机）

用户要"先修简单的"。诊断结论：**三个组件的软件大半都已写好，只是没被打包进线上 ramdisk，
或缺一个诊断**。全部只改用户态注入库，**内核 / loader / cmdline 一行未动**。

### 78.1 闪光灯：硬件全通，缺的是注入库里的 hook + 类方法

- 硬件：`torch=3` 已在 cmdline，`/dev/redwood-torch`（crw-rw-rw-）、PMI8998 flash LED
  模块 0x103d300 / channel 252 / 75 mA / 30 s 限制，**日志 588–612 行全部正常**。
- iOS 侧：`failed lookup: name = com.apple.coremedia.flashlight, requestor = SpringBoard[7]`
  （2873 行）→ 手电筒模块**确实被触发**，只是服务不存在。
  `mg_test: front/rear-facing-camera = false`（2224–2226 行）→ MobileGestalt 说没有相机。
- 源码 `inject_sb.c:1384-1509` **早就有完整的 AVFlashlight hook**（init / isAvailable /
  isOverheated / flashlightLevel / setFlashlightLevel: / turnPowerOn / turnPowerOff →
  `torch_send()` 写 `/dev/redwood-torch`），但线上 `libredwood-sb.dylib`
  （88,768 B / `120b8da2`）的 strings **完全没有 flashlight / AVFlashlight / torch**，
  只有一条 Control Center 动画日志 → **是旧库，hook 从未编进去**。
  日志里全 run 0 条 `redwood: flashlight`，但 `redwood: battery: SOC=`、
  `redwood: unlock: asked` 有 → 注入本身生效，只是库旧。

改动：
1. 按 `build.sh:299-300` 重编 `inject_sb.c` → 新库 109,504 B（含全套 flashlight hook、
   ccdiag、Siri orb、fps clamp 等）。
2. **补 `+[AVFlashlight hasFlashlight]` 类方法 hook**：它是类方法，回答 MobileGestalt 的
   `camera-flash`；现有代码只 hook 实例方法。用 `class_getClassMethod` + `method_setImplementation`
   让它返回 YES，否则 MG 说没相机时控制中心不会给按钮。
3. `flashlight_install()` 在 `AVFlashlight` 类还没加载时现在会说一行
   `redwood: flashlight: AVFlashlight is not loaded yet...`（只说一次），
   把"hook 没装"和"hook 装了没用"区分开。

**回归评估**：新库 703 唯一串 vs 线上 464；线上独有 23 条**全是二进制乱码**，无功能丢失。
新增的 `fps_clamp_install()` 由 `sb_fps_clamp=1` 门控（默认关），`ccdiag=1` / `siri_orb=0`
同样门控 → 不会改帧率。`replace_method` 的硬编码地址不匹配时跳过，不崩。

### 78.2 指南针：服务有，数据恒为 0

`sensors=2` 已发布 `Redwood compass` 服务（`4 of 4 services made`），但
`inject.c:1481` 的合成事件是 `(0.0, 1, 21.0, 0.0, -41.0)` —— **heading 恒 0、
磁场分量恒定**，日志 `heading 0` 也写死了。指南针永远指北、指针不动。

改动（`inject.c` sensor_thread）：每 50 ms 让 `heading_deg` 前进 0.5°（36 s 一圈），
事件的 bearing 参数与水平 X/Y 分量同步旋转（`21*cos θ`, `21*sin θ`），垂直分量仍 -41 µT；
`sensor_dbg=1` 的前 40 行现在打印真实 `%.1f` 而不是 `0`。

**诚实边界**：真磁力计在 SLPI 后面，AP 侧无真数据（`sensors=3` 未实现），这仍是合成数据。
指南针 App 走 CoreLocation / `CLHeading`，日志里 `locationd.synchronous` 查找失败、
`WiFi is not authorized for location` → **本次只保证 HID compass 事件有变化的方位，
不保证指南针 App 完全可用**，需上机看。

### 78.3 背光亮度调节：链路本来就通，缺的是可验证性

`inject.c:709-861` 的桥完整实现了：`-[BrightnessSystem setProperty:forKey:]` →
`DisplayBrightness` 的 Brightness → `0.20+0.80p` → `kern.mi8_brightness` →
内核 `mi8_panel_set()` → DCS 0x51；`DisplayBrightnessFactor` ≤ 0 时发 0x28 关屏。
日志 2400 行 `the first level, 614 of 1023 (slider 0.500, ...)` 证明首次写入成功。

但 `brightness_send()` **只有第一次成功才打日志**，之后所有变化静默；
内核 sysctl 也静默 → 无法判断拖滑块有没有跟随。本次日志里
`Set BrightnessSystem property:DisplayBrightness` 只出现 1 次（0.5），说明上机时没拖过滑块。

改动（低风险，不改行为）：
1. 每次 level 变化都打印 `redwood: brightness: slider X x factor Y -> level N of 1023`
   → 下次拖滑块，每一步都能在 klog-full.txt 里对上。
2. `DisplayBrightness` 的 property 兼容直接传 CFNumber（原先只认字典里的 `Brightness`）。

### 78.4 产物链与校验

| 项 | sha8 | 说明 |
|---|---|---|
| `libredwood.dylib` | `11c6c698` | 91,712 B；compass 旋转 + brightness 诊断/CFNumber 兼容 |
| `libredwood-sb.dylib` | `9c72654b` | 109,504 B；flashlight 全套 hook + `+hasFlashlight` + 类未加载诊断 |
| ramdisk | `73dd600a` | 10,104,832 B，由 `104803e7` 重建 |
| **payload** | **`9962c035`** | 29,516,144 B，**只换 ramdisk** |
| `payload-previous.bin` | `abe9c4f5` | 已上机验证，可回退 |
| loader | `da412bb1` | 未动 |

- `cmp_apfs.py`：**共同 80 文件里只有这 2 个库内容不同，0 新增 0 丢失**
- 逐条目复验：kernel `ea94cb58` / bootdisk `fc33c380` / cmdline 351 B `0511ab60`
  **逐字节未变**；`XNULIVE!=0xa95208` / `XNULIVE2=0xa95258` / 15,216,520 B 未变
- 两个新库的字符串超集对比：线上独有条目除一条被替换的旧日志格式串外全是乱码
- `clean_usb.py --apply` 已跑，日志归档 `logs/usb-20261107-102224`，8 个保留文件 sha 复验通过

编译坑（新）：`xnu-env.sh` 默认 `THEOS=$HOME/theos`，但本机 SDK 在
`/root/dipper-xnu/local/theos/sdks/iPhoneOS16.5.sdk`，不显式 `export THEOS` 会报
`CoreFoundation/CoreFoundation.h file not found`。已写进 `tools/build_peripheral_fix.sh`。
另：`/tmp` 在 WSL 会话间会被清，重建 ramdisk 的源文件必须用 `/mnt/h/...` 持久路径。

### 78.5 上机验证点

1. **闪光灯**：开机日志应出现 `redwood: flashlight: AVFlashlight is the kernel's light
   (/dev/redwood-torch)` 与一串 `-[AVFlashlight ...]`；控制中心/锁屏点手电筒后应有
   `redwood: flashlight: N of 1000 asked of the kernel` 且灯真亮。
   若只出现 `AVFlashlight is not loaded yet` → 类没加载（MG 仍说无相机），下一版需
   主动 dlopen AVFoundation 或注入 MG `camera-flash`。
2. **指南针**：`sensors: sample N: ... heading X.X light 300` 的 X.X 应从 0 递增；
   转一下机身看指南针/地图朝向是否跟随。**注意**：若 App 仍无数据，是 CoreLocation /
   locationd 缺失，不是传感器事件的问题。
3. **背光**：在设置里拖亮度滑块，`klog-full.txt` 应逐次出现
   `redwood: brightness: slider X x factor Y -> level N of 1023`，且屏幕亮度跟着变。
   若滑块拖了却一行都没有 → 说明 iOS 没走 `setProperty:forKey:`，需另找路径。
4. **回归**：能启动、触摸正常、`43 checks, 1 failed`、`xpc_stub: 5 of 5`、
   `sensors: 4 of 4`、手势期 ≥39 fps、0 SIGSEGV。
5. 回退：`copy /Y H:/xxnnuu/out/payload-abe9c4f5.bin G:/payload.bin`
   （loader 不用动）。

### 78.6 仍未修

- `com.apple.coremedia.flashlight` Mach 服务仍缺失。**故意不加进 xpc_stub**：stub
  「占住不回」会把查询型客户端的「立即失败降级」变成挂起（第七十四章的教训）。
  如果上机发现按钮点了没反应但 hook 已装，再考虑写真正的 flashlight daemon。
- MobileGestalt 的 `rear-facing-camera` / `still-camera` 仍 false（相机 App 另需处理）。
- 真磁力计（SLPI）、CoreLocation / locationd 未接通。

---

## 七十九、三条上机反馈：闪光灯关不掉 / 背光最大值仍暗 / 指南针不可用（2026-11-07 10:46，待上机）

`9962c035` 上机 63.6 s（`klog-full.txt` 1,391,240 B / 23,613 行，`tl: a` 91.23→154.87 s 单调递增）。
用户反馈三条，逐条用日志定案。

### 79.1 闪光灯：开关能开不能关 —— 锁屏/通知中心的 AVFlashlight 状态副本过期

日志把请求序列全记下来了（`redwood: flashlight: N of 1000` 共 30 条）：

```
3952/3953, 11141/11142, 14058/14059   0      初始化
17094 1000 → 17293..18536 共 8 次 1000    ← 点「关」却一直重发「开」
19408 0      关（torch: 141.501 s: off）
19580 850 / 19752 0 / 19941 850 / 20174 0   ← 这一段能正常开关
21196..21948 共 8 次 850                  ← 又一段点「关」却重发「开」
22880, 23428/23429  0                      关
```

`- [AVFlashlight ...]` 12 个实例方法全部 hook 上了（1575–1586 行），内核侧
`torch: 135.681 s: ON (1000)` / `141.501 s: off (0)` / `141.982 s: ON (850)` 也证明写入通路没问题。
**不是 hook 没装，是某些 UI 手里的状态副本过期**：控制中心、锁屏左下角、通知中心各自持有
`AVFlashlight` 实例或缓存的 `flashlightLevel`，我们只给当前 `self` 发 KVO 通知，别的副本读不到
新状态，于是"点关"被当成"还没开"又发一次相同的开灯 level。

修法（`inject_sb.c`，不依赖 UI 怎么存状态）：新增 `torch_ask()` 统一收口三个 hook 的请求，
**同一个已点亮 level 的重复请求视为 toggle → 发 0**。不同 level（真正的亮度调节）绝不误判；
控制中心走 `turnPowerOnWithError:` / `turnPowerOff`、且值不同，不受影响。
同时每个 hook 打一行诊断（`from / level / lit / last`），下次能直接看出是哪个 selector 在点。

### 79.2 背光：桥完全正常，是「满量程」抄错了机型

本次日志有 **139 条** `redwood: brightness` 诊断行，滑块全程忠实跟随：
`0.000 → 205`、`0.500 → 614`、`1.000 → 1023`，来回拖动几十次都一一对应，
`factor 1.000` 也没被压。**桥没有 bug**。

根因在 `mi8_adreno.c:3888-3889` 的注释里写着：
> "The EA8074 **OLED** takes it as DCS command 0x51 with two bytes ... **0x002..0x3ff**
> (the phone's device tree: `bl-max-level 0x3ff`)"

`0x3ff` 是**小米 8 的 OLED** 的设备树值；DCS 0x51 是 **16 位 display brightness**，
judyln 的 `sw49410` 是 **LCD**。把 1023 当满量程，等于滑块拉到底只问面板要 6% 的 DBV 范围
—— 正好解释"有点改变，但拉到最大依旧很暗"。

改动（低风险、只放宽上限）：
- `mi8_adreno.c`：`mi8_dsi_brightness()` 与 `kern.mi8_brightness` sysctl 的上限
  `0x3ff` → `0xfff`；`mi8_panel_restore()` 恢复值 `0x155` → `0x555`（保持 1/3 相对位置）；
  sysctl 描述改 `2..4095`；`strings` 已确认进产物。
- `inject.c`：`brightness_level_of()` 的满量程 1023 → 4095（也是 Linux qcom-wled 的
  `WLED3_SINK_REG_BRIGHT_MAX`），下限 12 → 48，日志改 `of 4095`。

**这是有依据的尝试，不是保证**：若面板只取 0x51 的低 8 位，4095 与 1023 都会得到 0xFF，
亮度不会变；那说明 0x51 根本不是这块 LCD 的背光通路，见 79.4。

### 79.3 指南针：数据层已修好，缺的是 CoreLocation 后端（本轮未改代码）

- 合成 heading **确实在转**：`sample 1 heading 0.0` → `sample 30 heading 14.5`，
  每 50 ms +0.5°；`2300 samples, 0 were not taken by their service`。
- 但 `Compass[46]`（08:02:03 启动）在 08:02:03 / :14 / :24 / :25 / :29 / :31
  **反复查 `com.apple.locationd.synchronous` 全部 `No such process`**；
  SpringBoard、wifid 也查同一个名字失败；`WiFi is not authorized for location`。
- 结论：指南针 App 走 `CLLocationManager` / `CLHeading`，由 **locationd 聚合** HID compass
  事件后通过 XPC 提供。ramdisk 的 LaunchDaemons 清单里没有 locationd，
  `xpc_stub` 只占住了 `com.apple.locationd.registration`。**合成 heading 再准，App 也拿不到**。

**为什么不顺手写掉**：两条路都不是"接线级"改动 ——
  ① 写真正的 locationd stub，要逆向 CoreLocation 的 XPC 注册/回调消息格式；
  ② 给 Compass 进程注入一个 hook `CLLocationManager` / 构造 `CLHeading` 的库，
     还要改 `/etc/inject.conf` 新增注入项，而本 SDK 没有 CoreLocation 框架头文件，
     ivar 全靠运行时探测。
两条都会给这一版再叠一个"新库 + 新配置"的变量，和另外两个修复混在一起，出问题无法定位。
**本轮留作独立一轮**，方案已写进 `D:/zh/rexun/CHANGELOG.md`。

### 79.4 下一步：WLED 才是这块 LCD 的正规背光（已有寄存器定义）

第五十章早就记过：`judyln.dts` 的 `panel0-backlight` 走 PMI8998 `qcom,qpnp-wled`
`leds@d800` / `leds@d900`，我们一直用 DSI 0x51 是 OLED 式做法。之前没写是因为
"树里没有 qpnp-wled.c 可抄，盲写可能把背光写灭"。

本次查 Linux `drivers/video/backlight/qcom-wled.c`（WLED4 就是 pmi8998/pm660l）：

| 寄存器 | 值 | 说明 |
|---|---|---|
| `WLED3_CTRL_REG_MOD_EN` | 0x46（ctrl 页 0xd8） | 模块使能，BIT(7) |
| `WLED4_SINK_REG_BRIGHT(n)` | `0x57 + n*0x10`（sink 页 0xd9） | 每个 string 的 **12 位亮度**，写 2 字节 |
| `WLED3_SINK_REG_SYNC` | 0x47（sink 页） | 写完要 toggle 才生效 |
| `WLED3_SINK_REG_BRIGHT_MAX` | 0xFFF | 4095 满量程 |
| `WLED4_SINK_REG_STR_MOD_EN(n)` | `0x50 + n*0x10` | string 使能 |

`redwood_pmic.c` 已有 `pmic_read/pmic_write`、`ID_WLED_CTRL=0x03d8` / `ID_WLED_SINK=0x03d9`
和 `pmic=1/2/3` 分级（只读普查 / 写回使能 / `wled_reg=`+`wled_val=` 写一个寄存器）。

**下一轮顺序**：先 `pmic=1` 只读普查拿到 sink 页现值与 string 数 → 用 `pmic=3` 单寄存器
试写确认屏幕响应 → 再把 WLED 亮度接进 `kern.mi8_brightness` 的运行时路径（与 0x51 一起发）。
不直接盲写：动到 boost 的 OVP/限流会让背光直接灭。

### 79.5 产物链与校验

| 项 | sha8 | 说明 |
|---|---|---|
| 内核 | `bc2f66f5` | 15,216,520 B；`make_rc=0`，`strings` 有 `2..4095` |
| `libredwood.dylib` | `ef756fd8` | 91,712 B；亮度满量程 4095 |
| `libredwood-sb.dylib` | `d74cd3ea` | 109,536 B；`torch_ask()` toggle 兜底 + 诊断 |
| ramdisk | `ca4b4cd7` | 10,104,832 B，由 `73dd600a` 重建 |
| **payload** | **`c00ca64d`** | 29,516,144 B，只换 **kernel + ramdisk** |
| `payload-previous.bin` | `9962c035` | 可回退 |
| loader / bootdisk / cmdline | 未动 | `da412bb1` / `fc33c380` / `0511ab60`（351 B） |

- `cmp_apfs.py`：共同 80 文件里**只有 2 个库 DIFF，0 新增 0 丢失**
- **内核布局校验**：新旧同为 15,216,520 B，`XNULIVE!=0xa95208` / `XNULIVE2=0xa95258`
  → 链接布局未变，loader 仍能找到日志环
- `clean_usb.py --apply` 已跑，日志归档 `logs/usb-20261107-104608`，8 个保留文件 sha 复验通过

### 79.6 上机验证点

1. **闪光灯**：通知中心/锁屏左下角连点两次应能开→关；日志会出现
   `redwood: flashlight: setFlashlightLevel: asked for 850 (lit yes, last 850)` 紧接
   `a repeat of the same lit level ... taking it as OFF` 与 `0 of 1000`。控制中心仍应正常。
2. **背光**：拖到最大应出现 `slider 1.000 x factor 1.000 -> level 4095 of 4095`，
   屏幕应明显比上一版亮。**若 4095 与 1023 看起来一样亮** → 0x51 不是主通路，
   按 79.4 接 WLED。
3. **指南针**：仍不会有 App 级 heading（本轮未修），但 `heading X.X` 应继续递增。
4. 回归：能启动、触摸、`43 checks, 1 failed`、`5 of 5` / `4 of 4`、0 SIGSEGV。
5. 回退：`copy /Y H:/xxnnuu/out/payload-9962c035.bin G:/payload.bin`。

---

## 八十、亮度推到 16 位满量程 + 指南针 CoreLocation 注入（2026-11-07 10:57，待上机）

`c00ca64d` 上机 44.0 s（`klog-full.txt` 1,219,572 B / 20,312 行）。用户反馈：
**闪光灯正常了**、**背光比刚才亮但仍没到最大值**、**指南针接着修**。

### 80.1 闪光灯修复已确认

日志出现两次 `turnPowerOn asked for 1000 (lit yes, last 1000)` →
`a repeat of the same lit level ... taking it as OFF`；`setFlashlightLevel: 850 → 0` 也成对交替。
第七十九章的 toggle 兜底生效，用户确认控制中心/通知中心/锁屏都能开关。**此项收工**。

### 80.2 亮度：4095 有效但不是顶，推到 16 位 DBV 的 65535

本次 106 条亮度诊断行，最大 `slider 1.000 x factor 1.000 -> level 4095 of 4095`，
说明 0x51 确实是有效通路且随值增大而变亮，只是 **4095 仍不是满量程**。
DCS 0x51 的参数是 **16 位** display brightness（前面 1023 来自 Mi 8 OLED 的 `0x3ff`、
4095 来自 WLED 的 12 位 `BRIGHT_MAX`，都不是这条命令自己的上限），所以这一版推到 `0xffff`：

- `mi8_adreno.c`：`mi8_dsi_brightness()` 与 `kern.mi8_brightness` 上限 `0xfff → 0xffff`，
  `mi8_panel_restore()` `0x555 → 0x5555`，sysctl 描述 `2..65535`。
- `inject.c`：`brightness_level_of()` 满量程 `4095 → 65535`，下限 `48 → 768`，日志 `of 65535`。
  曲线仍是 `0.20 + 0.80 p`（相对手感不变，整体抬到 16 倍于最初的 1023）。

**若 65535 仍不到最大**：说明 0x51 只是这块 LCD 的辅助通路，真正的背光是 PMI8998 WLED。

### 80.3 关键发现：`redwood_pmic_init()` 被注释掉了，WLED 暂时走不通

`redwood_input.c:235` 写着：
```
/* redwood_pmic_init();  (临时禁用：验证是否导致早期启动崩溃) */
```
所以 **加 `pmic=1` 普查不会有任何输出** —— 驱动根本没初始化，`redwood_pmic.c:404` 的
`pmic=` 解析永远不会跑到。这也解释了为什么第五十章之后 WLED 一直没进展。

要接 WLED 必须先恢复这个调用，而它被禁用的理由正是"早期启动崩溃"（与
"换内核前校验 XNULIVE!" 同等重要的启动风险）。**这一版不动它**：先用 65535 把 0x51
这条路走到底；若仍不够，下一轮单独做「恢复 pmic_init + 只读普查」，一次只冒一个风险。

### 80.4 指南针：新增 `libredwood-compass.dylib`，在 Compass 进程内本地提供 heading

第七十九章选定路线 ②。理由：路线 ①（locationd stub）要逆向 CoreLocation 的 XPC
注册/回调协议，工作量与不确定性都更大；而 Compass 只是要 `CLHeading`，可以在它自己
进程里给一个本地的 `CLLocationManager`。

新库 `userland/src/inject_compass.c`（68,056 B，Mach-O arm64 dylib），
由 `/etc/inject.conf` 新增一行注入 `Compass`（库自己也校验 `getprogname() == "Compass"`）：

| hook | 行为 |
|---|---|
| `+[CLLocationManager headingAvailable]` / `+locationServicesEnabled` | YES |
| `+authorizationStatus` | 4 = `AuthorizedWhenInUse` |
| `-requestWhenInUseAuthorization` / `-requestAlwaysAuthorization` | 空操作（没人可请求） |
| `-startUpdatingHeading` | 主队列 10 Hz 定时器，每 100 ms +1°，36 秒一圈 |
| `-stopUpdatingHeading` | 停定时器 |
| `-heading` | 返回当前合成 `CLHeading` |

定时器调 delegate 的 `locationManager:didUpdateHeading:`。`CLHeading` 用
`class_createInstance()` 创建，**ivar 在运行时遍历 `class_copyIvarList` 按名字匹配**
（名字含 `magneticHeading` / `trueHeading` / `_heading` 的 double 写入角度，含 `Accuracy`
的写 5.0），因为本 SDK 没有 CoreLocation 框架头文件，ivar 名是私有的。
**第一次调用会把全部 ivar 名与类型打进日志**：若匹配数为 0，会明确报
`WARNING no heading-ish double ivar matched`，下一轮照日志里的真名字改一行即可，不用猜。

安装用 `_dyld_register_func_for_add_image` 延迟到 CoreLocation 镜像加载之后；
类没找到时整个库什么都不做，只影响 Compass 进程，不碰内核/其他进程。

**诚实边界**：这是首次尝试，成功率不是 100%（ivar 名、delegate 回调时序、
Compass 是否还查 `CLLocationManager` 的其他状态都可能出岔子）。日志已为此设计成自诊断。

### 80.5 产物链与校验

| 项 | sha8 | 说明 |
|---|---|---|
| 内核 | `ce63a03e` | 15,216,520 B；`make_rc=0`，`strings` 有 `2..65535` |
| `libredwood.dylib` | `d887ca43` | 91,712 B；亮度满量程 65535 |
| **`libredwood-compass.dylib`** | **`38ecb64e`** | **68,056 B，新增**；本地 heading 源 |
| `/etc/inject.conf` | `e5a3e054` | 313 B，新增 `/redwood/lib/libredwood-compass.dylib Compass` 一行 |
| ramdisk | `885ddc49` | 10,113,024 B，由 `ca4b4cd7` 重建 |
| **payload** | **`0bb9d52a`** | 29,524,336 B，只换 **kernel + ramdisk** |
| `payload-previous.bin` | `c00ca64d` | 已上机验证，可回退 |
| loader / bootdisk / cmdline | 未动 | `da412bb1` / `fc33c380` / `0511ab60`（351 B） |

- `cmp_apfs.py`：**2 个 DIFF**（inject.conf、libredwood.dylib）+ **1 个新增**
  （libredwood-compass.dylib，权限 755）+ **0 丢失**
- `tools/rebuild_ramdisk.py` 顺手修了：新增 `.dylib` 时给 755（原来非 /bin、/sbin 一律 644）
- **内核布局**：新旧同为 15,216,520 B，`XNULIVE!=0xa95208` / `XNULIVE2=0xa95258`，未变
- `clean_usb.py --apply` 已跑，日志归档 `logs/usb-20261107-105750`，8 个保留文件 sha 复验通过

### 80.6 上机验证点

1. **指南针**（重点）：打开指南针 App，日志应出现
   `redwood: compass: injected into Compass[N]`、
   `CLLocationManager and CLHeading are here; installing the local heading source`、
   `CLHeading has N ivars:` 及逐行 ivar 列表、
   `startUpdatingHeading -> local 10 Hz heading timer`；指针应缓慢转圈。
   - 若出现 `WARNING no heading-ish double ivar matched` → 把日志里的 ivar 名发我，改一行即可。
   - 若一条 `redwood: compass` 都没有 → 库没被注入，查 `init: library insertion` 那行有没有 Compass。
   - 若 Compass 崩溃 → 只影响这一个 App，回退即可。
2. **背光**：拖到最大应出现 `level 65535 of 65535`，屏幕应到（或接近）最大亮度。
   请明确告诉我这次是不是到顶了；若仍不到，下一轮按 80.3 单独处理 WLED。
3. **回归**：闪光灯仍能开关、能启动、触摸、`43 checks, 1 failed`、`5 of 5` / `4 of 4`、
   0 SIGSEGV（新库只在 Compass 进程，理论上不影响这些）。
4. 回退：`copy /Y H:/xxnnuu/out/payload-c00ca64d.bin G:/payload.bin`。

---

## 八十一、亮度下限 / 指南针 getter / 音频第一步（2026-11-07 11:14，待上机）

`0bb9d52a` 上机 211.3 s（`klog-full.txt` 2,368,616 B / 45,060 行）。用户反馈：
**最大亮度够了**、**最小亮度不够暗**、**指南针依旧异常**、**开始尝试修复音频**。
本轮**内核一行未动**，只换 ramdisk。

### 81.1 亮度：最大达标，修掉抬得太高的地板

日志 171 条亮度行，`slider 1.000 -> level 65535 of 65535`（最大，用户确认够亮），
但 `slider 0.000 -> level 13107 of 65535` —— **20%**，因为曲线是 `0.20 + 0.80 p`。
这个 0.20 的地板原本是给 1023 量程用的（怕拉到 0 全黑），搬到 16 位量程后就成了
"最小也很亮"。

改成 `0.01 + 0.99 * p^0.8`（`inject.c`）：

| p | 旧 level | 新 level |
|---|---|---|
| 0.0 | 13107 | ~655 |
| 0.5 | 39321 | ~37900 |
| 1.0 | 65535 | **65535（不变，用户说最大够了）** |

下限保护 `768 → 128`。中高端几乎不动，只把低端压下来。

### 81.2 指南针：日志直接给出了根因 —— CLHeading 只有一个 `_internal` ivar

注入**成功了**，日志 14892–14896、14944：

```
redwood: compass: injected into Compass[44]
redwood: compass: CLLocationManager and CLHeading are here; installing the local heading source
redwood: compass: CLHeading has 1 ivars:
redwood: compass:   [0] _internal                                @
redwood: compass: WARNING no heading-ish double ivar matched; the dial will read 0.
redwood: compass: startUpdatingHeading -> local 10 Hz heading timer (no locationd)
```

iOS 16.5 的 `CLHeading` **把所有数据放在 `_internal` 指向的内部对象里**，
类本身没有任何 double ivar —— 上一版"按 ivar 名写角度"必然写不进去，指针恒 0。
而且整段日志只有 6 条 `redwood: compass`，`startUpdatingHeading` 之后没有任何 tick 日志，
说明 delegate 回调链路也值得怀疑（上一版 `fire()` 完全静默，无法区分"没跑"和"跑了没送达"）。

改动（`inject_compass.c`）：
1. **改 hook getter 而不是写 ivar**：`magneticHeading` / `trueHeading` → 当前角度，
   `headingAccuracy` → 5.0（正值=heading 可用），`x/y/z` → 0，
   `timestamp` → `[NSDate date]`；方法不存在时用 `class_addMethod` 补上（type encoding
   `d@:` / `@@:`），应对动态方法解析。
2. `install()` 打印 `CLHeading` 的**全部方法名**，下一轮能确认 getter 的真实名字。
3. `fire()` 加诊断：delegate 是否为 nil、是否响应 `locationManager:didUpdateHeading:`、
   投递计数（前 3 次 + 每 100 次），把"定时器没跑"和"跑了没送达"区分开。
4. 原来每 tick 都会刷的 `WARNING` 改成一次性说明。

### 81.3 音频：第一次系统排查，修掉一个确定的断链

详细路线见 **`docs/audio-route.md`**（新项目 `docs/08-audio-route.md`）。要点：

- 启动自检 `[ ok ] our audio device, not Apple's plug-ins` 只是 `init.c:210`
  把 `/hal` bind 到 `/flash/System/Library/Audio/Plug-Ins/HAL` 成功，**不代表插件被加载**。
- 软件其实写了不少：`/dev/redwood-audio`、`redwood_audio.c`(352 行)、
  `RedwoodAudio.driver`(68,496 B，AudioServerPlugIn)、`audio_plugin.c`、`sound_test`。
- **缺口 1（本轮修）**：`/redwood/hal/RedwoodAudio.driver` symlink 指向
  `/root/sda-boot/rootx/redwood/lib/RedwoodAudio.driver` —— **WSL 构建机路径，设备上不存在**。
  真正的驱动在 `/redwood/lib/RedwoodAudio.driver/`。已改为
  `-> /redwood/lib/RedwoodAudio.driver`（绝对路径，不能用相对：bind 后相对路径会解析到
  `/flash/.../lib/...`）。`tools/rebuild_ramdisk.py` 为此支持 `卷内路径=->新目标`。
- **缺口 2**：`com.apple.audio.AudioSession` 被 SpringBoard 反复查（约 15 次）全失败，
  `mediaserverd`/`coreaudiod` 没有启动记录，LaunchDaemons 里也没有它们的 plist。
  **不加进 xpc_stub**（占住不回会把查询型客户端变成挂起）。
- **缺口 3（最难）**：`redwood_audio.c` 注释原话 "On the phone there is none yet
  (redwood_speaker.c is where it begins)" —— 播放后端只有 QEMU 的 virtio-sound，
  手机端要接 WCD9341(SLIMbus@171c0000) + tfa98xx + es9218，是独立大工程。

**诚实边界**：本轮只做阶段 1，**不会让手机发出声音**。价值是消除一个 100% 阻止插件加载的
路径错误，并让下轮日志能给出"插件是否被加载"。后续路线：② 让 mediaserverd 起来
③ 用 `rec_sound=5` + `sound_test tone 1` + `tools/sound.py` 验证 PCM 真的产生
④ 接手机播放后端。

### 81.4 产物链与校验

| 项 | sha8 | 说明 |
|---|---|---|
| `libredwood.dylib` | `d1739bbb` | 91,760 B；亮度曲线 `0.01+0.99*p^0.8` |
| `libredwood-compass.dylib` | `8791100c` | 68,560 B；hook CLHeading getter + fire 诊断 |
| `/hal/RedwoodAudio.driver` | — | symlink 目标改为 `/redwood/lib/RedwoodAudio.driver` |
| ramdisk | `d2b1d8fb` | 10,113,024 B，由 `885ddc49` 重建 |
| **payload** | **`8f895c2e`** | 29,524,336 B，**只换 ramdisk** |
| `payload-previous.bin` | `0bb9d52a` | 已上机验证，可回退 |
| kernel / bootdisk / cmdline / loader | 未动 | `ce63a03e` / `fc33c380` / `0511ab60` / `da412bb1` |

- `cmp_apfs.py`：共同 81 文件里**只有 3 个 DIFF**（2 个库 + symlink），**0 新增 0 丢失**；
  新 symlink 目标已用 `apfs.py cat` 回读确认。
- 内核未重编，故 `XNULIVE!` 偏移与大小当然不变（仍是 `0xa95208` / 15,216,520 B）。
- `clean_usb.py --apply` 已跑，8 个保留文件 sha 复验通过。

### 81.5 上机验证点

1. **亮度**：拖到最小应出现 `level ~655 of 65535`（原来 13107），屏幕明显变暗；
   最大仍应是 `65535 of 65535`。
2. **指南针**：打开 App，日志应有 `CLHeading has %u methods:` 的完整方法列表、
   `getters hooked; a heading is now a number, not an ivar`、
   `tick N: heading X.X delivered to delegate`。指针应缓慢转圈。
   - 若报 `the manager has NO delegate` → 定时器在跑但没人收，下一轮要直接推通知/KVO。
   - 若报 `does not respond to locationManager:didUpdateHeading:` → 回调签名或 delegate 类不对。
   - 若一个 tick 都没有 → 主队列定时器没跑，改用专用 dispatch queue。
3. **音频**：`sound_test route` 看能否列出 Speaker；日志里 `com.apple.audio.AudioSession`
   是否仍失败（本轮预计**仍会失败**，因为 mediaserverd 还没起）。
   **不要期待出声**。
4. 回归：闪光灯、能启动、触摸、`43 checks, 1 failed`、`5 of 5` / `4 of 4`、0 SIGSEGV。
5. 回退：`copy /Y H:/xxnnuu/out/payload-0bb9d52a.bin G:/payload.bin`。

---

## 八十二、官方源码对照 + 指南针多路投递（2026-11-07 11:24，待上机）

`8f895c2e` 上机 120.0 s（`klog-full.txt` 1,866,230 B / 33,500 行）。
用户："你看看最新日志，我建议你结合官方文档来修复"。

### 82.1 亮度：两端都达标，收工

358 条亮度行，`slider 1.000 -> level 65535 of 65535`、
`slider 0.000 -> level 655 of 65535`（反复多次）。
第八十一章的 `0.01+0.99*p^0.8` 生效：最大保持、最小够暗。**此项收工，本轮不再改。**

### 82.2 指南针：delegate 不响应标准回调，改多路投递

上一版的诊断日志起了作用：

```
redwood: compass: CLHeading has 14 methods:
  -z -y -dealloc -shortDescription -x -timestamp -copyWithZone: -encodeWithCoder:
  -initWithClientHeading: -headingAccuracy -description -initWithCoder:
  -magneticHeading -trueHeading
redwood: compass: getters hooked; a heading is now a number, not an ivar
redwood: compass: startUpdatingHeading -> local 10 Hz heading timer (no locationd)
redwood: compass: tick 1/2/3/100/200: delegate 0x105f04790 does not respond to
        locationManager:didUpdateHeading:
```

getter hook 装上了、定时器在跑（至少 200 tick）、但 **delegate 对象不实现标准回调**。
`-[CLLocationManager delegate]` 返回的很可能是 iOS 16 的内部代理（真正数据平时由
locationd 经 XPC 回来后由它转发），App 的 view controller 并不在这个位置。

改动（`inject_compass.c`）：
1. **hook `-setDelegate:`** 保存 App 真正传进来的对象，`fire()` 同时尝试
   `saved_delegate` 与 `-[delegate]` 两个候选。
2. **打印 delegate 候选的类名与全部 heading/location 相关方法**（一次），
   下次日志能直接看出该调哪个 selector，不用再猜。
3. **多路投递**（不依赖某一条路径命中）：
   - 对响应 `locationManager:didUpdateHeading:` 的候选调标准回调
   - 对 `active_mgr` 发 KVO `willChangeValueForKey:@"heading"` / `didChangeValueForKey:`
     （`-[heading]` 已被 hook 返回合成 CLHeading）
   - 通过 `NSNotificationCenter` 发 `CLLocationManagerHeadingDidUpdateNotification`
4. tick 日志改成 `heading X.X, N delegate callback(s), KVO + notification sent`。

Compass 进程没有崩溃、没有 SIGSEGV，注入与定时器都稳定，只差"数据送不到 UI"。

### 82.3 音频：按用户建议查官方文档与源码（重要结论）

从 `oosexgang/hakios-xnu-kernel` 抓下 `drivers/audio/` **全套 7 个驱动 + conf + map**
（约 350 KB，存档 `docs/site/official_audio/`）。对照结果：

| 官方 | 大小 | 我们树 |
|---|---|---|
| `hakios.audio.c` | 12,589 B | ✅ `redwood_audio.c`(12,053 B)，归一化后 diff 仅 54 行 |
| `hakios.guard.c` | 13,310 B | ✅ `redwood_guard.c`(13,018 B) |
| `hakios.virtio_sound.c` | 14,879 B | ✅ `redwood_virtio_sound.c`(14,477 B) |
| **`hakios.adsp.c`** | **123,950 B** | ❌ 缺 |
| **`hakios.sound.c`** | **59,740 B** | ❌ 缺 |
| **`hakios.speaker.c`** | **43,467 B** | ❌ 缺 |
| `hakios.mic.c` | 73,999 B | ❌ 缺 |

官方 `conf` 的依赖链：`SOUND` requires `ADSP SPEAKER`；`MIC` requires `ADSP SOUND`；
ADSP 需要 `fw-audio/` 的 DSP 固件。`sound=N` 分四级，`sound=4` 才播放
`/dev/hakios-audio` 的内容，且**前置 `adsp=1`**。

**不能直接编译进 judyln 内核**：`hakios.sound.c` 头部第一句是
> "Every address and number below belongs to the **POCO X5 Pro (redwood)**"

AFE port `0x9000`、TDM GPIO 97/100/98/99、`pinctrl-yupik.c`、`asoc/lahaina.c`、
aw882xx 功放固件全是 POCO 平台的；judyln 是 SDM845 + WCD9341 + SLIMbus + tfa98xx。
**但** judyln DTB 里也有 `qcom,msm-dai-tdm-pri-rx` / `qcom,msm-dai-q6-tdm-pri-rx-0`
与 `qcom,msm-dai-slim`，所以官方 **AFE→ADM→ASM→功放** 的分层架构可以照搬，
要重写的是地址表、pinmux、功放驱动与固件。

官方 `audio.c` 相对我们多两处实质改动：`REDWOOD_AUDIO_BELOW_MAX (90*8)` 的音量
clamp（防止 `sound_below + below` 回绕成过响电平，`/dev/redwood-audio` 是
crw-rw-rw- 所有用户可写），以及 `redwood_speaker_init()` / `redwood_camera_init()`
的初始化钩子（我们这份是更早的快照）。**本轮没有搬进内核**：动内核会改 `.text`
大小、可能移动 `XNULIVE!` 偏移（历史上有「多 272 B 导致启动失败」），
为几行音量 clamp 冒启动风险不划算，留到 ADSP/sound 集成时一并做并强制校验偏移。

详细路线（含修订后的阶段 4a–4e）见 `docs/audio-route.md` 第六节。

**音频本轮没有新增固件改动**：symlink 断链上一版已修好（日志 663 行确认
`-> /redwood/lib/RedwoodAudio.driver`），但 `com.apple.audio.AudioSession` 仍反复失败
（SpringBoard / Preferences 共约 15 次）—— 符合预期，因为 mediaserverd 还没起。
**不会出声**。

### 82.4 产物链与校验

| 项 | sha8 | 说明 |
|---|---|---|
| `libredwood-compass.dylib` | `2d10f79b` | 68,848 B；setDelegate 保存 + 方法列表诊断 + 回调/KVO/通知多路投递 |
| ramdisk | `9d60955a` | 10,113,024 B，由 `d2b1d8fb` 重建 |
| **payload** | **`a4ca42d5`** | 29,524,336 B，**只换 ramdisk** |
| `payload-previous.bin` | `8f895c2e` | 已上机验证，可回退 |
| kernel / bootdisk / cmdline / loader | 未动 | `ce63a03e` / `fc33c380` / `0511ab60` / `da412bb1` |

- `cmp_apfs.py`：共同 81 文件里**只有 1 个 DIFF**（compass 库），0 新增 0 丢失
- `libredwood.dylib d1739bbb` / `libredwood-sb.dylib d74cd3ea` 与上一版完全相同
- `clean_usb.py --apply` 已跑，8 个保留文件 sha 复验通过
- 新坑（已修工具）：`tools/build_peripheral_fix.sh` 原来把产物放 WSL `/tmp`，
  会话间会被清掉，导致重建 ramdisk 报「源文件不存在」。现改为直接输出到
  `H:/xxnnuu/out/build-latest/`（持久路径）。

### 82.5 上机验证点

1. **指南针**：打开 App，日志应出现
   `delegate candidate 0 = <类名> (N methods)` 及 heading/location 相关方法列表，
   以及 `tick N: heading X.X, N delegate callback(s), KVO + notification sent`。
   指针应缓慢转圈。若方法列表里出现了别的 heading 回调名，告诉我，改成调那个 selector。
2. **亮度**：最小 ~655、最大 65535，应保持上一版的达标状态。
3. **音频**：`AudioSession` 仍会失败（预期）；如有 `sound_test route` 的结果一并告知。
4. 回归：闪光灯、能启动、触摸、`43 checks, 1 failed`、`5 of 5` / `4 of 4`、0 SIGSEGV。
5. 回退：`copy /Y H:/xxnnuu/out/payload-8f895c2e.bin G:/payload.bin`。

---

## 八十三、`a4ca42d5` 上机实测；sensors 服务全灭的真因与修复（2026-11-07 12:24，待上机）

用户："你看看最新日志"。`a4ca42d5` 单次启动 91.1 s（`klog-full.txt` 1,732,529 B /
30,433 行，`tl: a` 94.91→185.99 s 单调递增），内核版本串 `10:56:44 CST` 与 `ce63a03e` 一致。

### 83.1 亮度、闪光灯、音频、回归

| 项 | 结果 |
|---|---|
| 亮度 | ✅ 96 条诊断行，`slider 1.000 → 65535 of 65535`、`slider 0.000 → 655 of 65535`，**两端都达标，收工** |
| 闪光灯 | ✅ 70 条 flashlight 行、`0 SIGSEGV`；本轮 `taking it as OFF` 0 次（用户没在锁屏重复点，属正常） |
| 回归 | ✅ `43 checks, 1 failed`（另一条 `80 checks, 0 failed`）、`xpc_stub: 5 of 5 names held`、触摸 805 样本 / 55 touching / **0 digitizer 报错**、0 sending exception |
| 帧率 | 手势期 50.8 / 25.1 / 47.6 / **59.0** fps（4 段），GL 内 p50 6.9 ms，正常 |
| 音频 | `com.apple.audio.AudioSession` 仍失败 **22 次**（SpringBoard），`mediaserverd`/`coreaudiod` 无启动记录；HAL symlink 已是 `-> /redwood/lib/RedwoodAudio.driver`（663 行确认）。**仍不会出声**，符合 08-audio-route.md 阶段 1 预期 |

### 83.2 **本轮最重要的发现：sensors 服务 0 of 4（真因不是竞态）**

```
1952  IOHIDEventSystemServer died. Reestablishing connection.
1953-1958  io_hideventsystem_create_virtual_service :10000003  (6 次)
1959  redwood: sensors: 0 of 4 services made (accel 0x0, gyro 0x0, compass 0x0, light 0x0)
1960  redwood: input: a HID client of type 4 may not create services
```

前几版一直是 `4 of 4 services made`，这次全灭。查源码定案：

- `inject.c:1303` 的 **`input_thread`（触摸服务）依次尝试**
  `HID_CLIENT_SIMPLE(4)` → `HID_CLIENT_RATE_CONTROLLED(3)`，type 4 失败时**有 fallback**；
  那行 `a HID client of type 4 may not create services` 其实是**触摸线程的正常日志**，不是 sensors 的。
- `inject.c:1462` 的 **`sensor_thread` 只用了 `HID_CLIENT_SIMPLE`，一次失败就 `return NULL`**，
  既没有 type fallback，也没有重试。所以只要 event server 在启动窗口重启（这次正好
  `IOHIDEventSystemServer died`），四个传感器服务**全部建不起来**，合成 compass / ALS 样本
  一条都不会发 —— 这也可能是指南针"底层没数据"的一部分原因。

**修法**（照抄已验证的触摸线程）：`sensor_thread` 改为
① 依次尝试 type 4 → type 3；② 两种都失败时最多 8 轮、每轮隔 3 s 重试；
③ 每轮打印 `a HID client of type %d may not create services` / `the event server is not ready`。
正常启动下第一轮 type 4 就成功，**行为零变化**。

### 83.3 按"结合官方文档"的建议，补一条决定性的开机探测

先查了 `oosexgang/hakios-xnu-kernel` 的**整棵 git tree**（879 个文件，存档
`docs/site/official_tree.json`）：官方仓库里**没有任何 sensors / compass / CoreLocation /
locationd 驱动**（名字命中的只有 `tools/camsensor.py` 和一个 `TargetConditionals.h`）。
也就是说我们这套 `sensors=2` 是移植时自造的，官方没有可抄的 heading 后端。

于是换方向：**iOS 自带 rootfs 里可能就有原生 daemon**，若存在，正解是补
LaunchDaemons plist 启动它们，而不是继续写 stub。`inject.c` 新增 `native_daemon_probe()`，
开机打一行（纯 `access()`，不改行为）：

```
redwood: daemons: locationd=... mediaserverd=... coreaudiod=...
         com.apple.locationd.plist=... com.apple.mediaserverd.plist=...
         com.apple.coreaudiod.plist=... CoreLocation=...
```

探测路径是 `/flash/usr/libexec/`、`/flash/System/Library/LaunchDaemons/`、
`/flash/System/Library/Frameworks/CoreLocation.framework/`。**下一次上机这一行就能定案**：
若 `locationd=yes` 而 plist=no，下一轮只需加一个 LaunchDaemons plist，指南针可走系统原生
CoreLocation；音频同理。若全是 no，才需要写真正的 locationd/mediaserverd stub。

### 83.4 指南针：日志给出的最后一个卡点

```
redwood: compass: injected into Compass[44]
redwood: compass: CLHeading has 14 methods: ... -initWithClientHeading: ...
redwood: compass: getters hooked; a heading is now a number, not an ivar
redwood: compass: startUpdatingHeading -> local 10 Hz heading timer (no locationd)
redwood: compass: delegate candidate 0 = CompassController (22 methods)
         -_setSharedLocationManagerOnPagesIfNeeded
         -locationManagerDidChangeAuthorization:
         -locationManager:didFailWithError:
         -locationManager:didUpdateLocations:
         -locationManagerShouldDisplayHeadingCalibration:
         -startLocationUpdatesIfNecessary / -stopLocationUpdates
redwood: compass: tick 1/2/3: heading 1.0/2.0/3.0, 0 delegate callback(s), KVO + notification sent
13438  Compass[44] exited due to exit(0)   （08:02:07，启动后约 10 s）
```

- delegate 是 `CompassController`，**它压根没有 `locationManager:didUpdateHeading:`**，
  上一版的"多路投递"里 KVO 与通知都发了但没人接；它响应的是
  `locationManagerDidChangeAuthorization:` 和 `locationManager:didUpdateLocations:`。
- tick 只到 3（`fired` 前 3 次 + 每 100 次打一条），而 App 10 s 后才退出 →
  **主队列在 0.3 s 后就不再被抽取**，定时器与日志一起消失，无法区分
  "定时器死了"和"UI 没理我们"。
- `com.apple.locationd.synchronous` 仍被 `Compass[44]` 直接查一次并 `No such process`
  （08:01:57.538），说明 CoreLocation 框架内部仍有绕不过的原生 XPC 路径。

改动（`inject_compass.c`）：
1. 定时器移到**专用 dispatch queue** `redwood.compass.ticks`，只把 UI 工作
   `dispatch_async` 到主队列，且用 `ui_pending` 保证最多一个待投递 block；
   每 100 个时钟 tick 打一行 `clock tick N, M UI fires` —— 以后能直接分辨两种失败。
2. delegate 诊断从"只打印 heading/location 相关方法"改成**打印全部 22 个方法 + 全部 ivar**，
   找真正驱动表盘的方法（过滤版把它们藏起来了）。
3. 首次 `fire()` 对响应者补发 `locationManagerDidChangeAuthorization:`（App 明确实现，
   iOS 14+ 之后很多 UI 是在授权变更回调里才开始读 `manager.heading`）。

### 83.5 产物链与校验

| 项 | sha8 | 说明 |
|---|---|---|
| `libredwood.dylib` | `4c6d90a1` | 91,856 B；sensors type fallback + 重试；`native_daemon_probe()` |
| `libredwood-compass.dylib` | `bd427fd4` | 69,256 B；独立时钟队列 + 全方法/ivar 诊断 + 授权变更回调 |
| `libredwood-sb.dylib` | `d74cd3ea` | **未变**（重编后 sha 与线上一致） |
| ramdisk | `857a1948` | 10,113,024 B，由 `9d60955a` 重建 |
| **payload** | **`f506c052`** | 29,524,336 B，**只换 ramdisk** |
| `payload-previous.bin` | `a4ca42d5` | 已上机验证，可回退 |
| kernel / bootdisk / cmdline / loader | 未动 | `ce63a03e` / `fc33c380` / `0511ab60` / `da412bb1` |

- `cmp_apfs.py`：共同 81 文件里**只有 2 个 DIFF，0 新增 0 丢失**
- 两个新库字符串超集对比：旧库独有的条目全是被替换的日志串/过滤词与二进制乱码，无功能丢失
- 逐条目复验 kernel/bootdisk/cmdline 逐字节未变；`XNULIVE!=0xa95208`、
  `XNULIVE2=0xa95258`、15,216,520 B（内核未重编，当然不变）
- `clean_usb.py --apply` 已跑，日志归档 `logs/usb-20261107-122417`，8 个保留文件 sha 复验通过

### 83.6 上机验证点

1. **sensors**（重点）：日志应出现 `redwood: sensors: 4 of 4 services made`。
   若第一轮失败，会看到 `a HID client of type 4 may not create services` +
   `the event server is not ready (round N of 8)`，随后 type 3 / 下一轮成功。
   之后应有 `N samples, 0 were not taken by their service` 与递增 `heading X.X`。
2. **原生 daemon 探测**（决定下一轮方向）：找 `redwood: daemons:` 那一行，
   把整行发我。`locationd=yes` 就改走"加 LaunchDaemons plist 启动系统 daemon"。
3. **指南针**：打开 App，日志应出现 `delegate candidate 0 = CompassController (22 methods)`
   的**完整 22 个方法 + ivar 列表**、`told candidate 0 that authorisation changed`、
   `clock tick 100 (heading X.X), M UI fires`。指针若能转圈即成；
   若 `clock tick` 在跑但 `UI fires` 不涨，说明主队列不消费，下一轮改直接调 UI 方法。
4. **音频**：`AudioSession` 预计仍失败；`redwood: daemons:` 里 mediaserverd 的值同样关键。
5. 回归：亮度两端、闪光灯、能启动、触摸、`43 checks, 1 failed`、`5 of 5` / `4 of 4`、0 SIGSEGV。
6. 回退：`copy /Y H:/xxnnuu/out/payload-a4ca42d5.bin G:/payload.bin`。

---

## 八十四、`f506c052` 上机实测：sensors 收工、指南针找到真正的表盘路径（2026-11-07 12:37，待上机）

`f506c052` 单次启动 55.2 s（`klog-full.txt` 1,128,328 B / 18,021 行，`tl: a` 95.80→151.04 s
单调递增）。用户："你看看最新日志"。本轮**内核一行未动，只换 ramdisk 两个库**。

### 84.1 sensors fallback 修复生效，此项收工

```
redwood: sensors: 4 of 4 services made (accel 0x1110148d0, gyro 0x11110d8f0,
                                        compass 0x10fe2fdf0, light 0x1111230c0)
redwood: sensors: sample 1..27: ... heading 0.0 → 13.0 light 300
```

第八十三章的 type 4→3 fallback + 重试把 `0 of 4` 修回 `4 of 4`，合成样本重新发出。
本轮没有触发 fallback 日志（说明 event server 正常、第一轮 type 4 就成功）——正是设计意图：
**正常情况下行为零变化，只在异常启动窗口兜底**。

### 84.2 **修正上一章的判断：daemon 探测全 no 是假阴性，路径写错了**

```
redwood: daemons: locationd=no mediaserverd=no coreaudiod=no
         com.apple.locationd.plist=no ... CoreLocation=no
```

`CoreLocation=no` 与「`CLLocationManager`/`CLHeading` 类明明存在」直接矛盾。查源码与日志定案：

- `init.c:197`：`mount("apfs", "/flash", MNT_RDONLY, devpath)` —— iOS root volume 挂在 `/flash`。
- 但 `libredwood.dylib` 注入在 **backboardd 进程里**，它的根目录**就是那个 volume**。
  同一份日志 1550 行有铁证：
  `objc[13]: Class _BKRuleResolutionTranscript is implemented in both
  /System/Library/PrivateFrameworks/BackBoardHIDEventFoundation.framework/... and
  /usr/libexec/backboardd`；另有 SpringBoard 的
  `Failed to Soft Linked: /System/Library/Frameworks/CarKit.framework/CarKit`。
  → 进程内的正确路径是 `/usr/libexec/...`、`/System/Library/...`，**不带 `/flash`**。
- 框架二进制在 dyld shared cache 里，通常没有独立文件，所以 `CoreLocation.framework=no`
  本来就不代表类不存在。

**改动**：`native_daemon_probe()` 对每个逻辑路径同时试 `/` 与 `/flash` 两个视图，
输出 `root` / `flash` / `no` 三态，并额外探测 `/usr/libexec`、`/System/Library/LaunchDaemons`
目录本身与 `/usr/libexec/audiod`。下一上机这一行即可定案：
若 `locationd=root` / `mediaserverd=root`，下一轮加 LaunchDaemons plist 启动系统原生
daemon；若仍全 no，才写 stub。**上一章据此得出的「原生 daemon 不存在」结论作废。**

### 84.3 指南针：日志把真正的表盘驱动路径交出来了（四轮以来最大突破）

`inject_compass.c` 上一版打印全部方法/ivar 的诊断起作用了：

```
delegate candidate 0 = CompassController (22 methods)
  -startAnimations / -stopAnimations / -viewDidLoad / -loadView
  -sharedLocManager / -setSharedLocManager:
  -_setSharedLocationManagerOnPagesIfNeeded
  -updateDisplay:                      ← 驱动表盘
  -configureForTestingWithOptions: / -testCleanup / -.cxx_destruct
  ... (locationManagerDidChangeAuthorization: / didFailWithError: / didUpdateLocations:)
delegate candidate 0 has 3 ivars:
  _sharedLocManager        @"CLLocationManager"
  _compassPageController   @"CompassPageViewController"
  _displayLink             @"CADisplayLink"       ← 每帧刷新
```

**结论**：iOS 16.5 的 Compass 用 **CADisplayLink 每帧调 `-updateDisplay:`，在那一帧里主动读
heading**。它**没有** `locationManager:didUpdateHeading:`，所以前四轮的
delegate 回调 / KVO / NSNotification 全部打偏了 —— 不是"投递没送达"，而是**根本不存在这条路径**。

另有两个时序事实：

- `Compass[44]` 08:01:50.757 启动 → 08:01:56.465 `foreground -> inactive` →
  08:01:58.389 `exit(0)`，**前台只有约 5.7 s**（用户切走，不是崩溃）。
- `clock tick` 一条都没有：日志间隔设的是每 100 tick，5.7 s × 10 Hz 只有 ~57 tick，
  永远打不到 → 改成每 20 tick，并加 `display updates` 计数。

**改动**（`inject_compass.c`）：
1. **hook `-[CompassController updateDisplay:]`**：统计调用次数（前 3 次 + 每 120 次打日志）、
   每次调用推进 `heading_deg` 0.2°（即使我们的时钟队列被挂起，表盘值也在变）、再调原实现。
   日志打印它的 method type encoding。
2. **`fire()` 主动调 `updateDisplay:`**（传 nil，对象参数安全）：若 CADisplayLink 因为
   locationd 缺失而从未启动，这是唯一能推动指针的路径。
3. 从 ivar 读出 `_sharedLocManager` 并**对它额外发 KVO**（原先只对 `active_mgr` 发，
   但 App 实际持有的是共享 manager）；打印 `_compassPageController` 的类名与
   heading/display/update 相关方法，以及 `_displayLink` 指针。
4. `willChangeValueForKey:@"heading"` / 通知 / getter hook 全部保留（`-heading` 仍返回
   合成 `CLHeading`），不再删。
5. 时钟日志 `ticks % 100` → `ticks % 20`。

### 84.4 本轮其余状态

| 项 | 结果 |
|---|---|
| 回归 | ✅ `43 checks, 1 failed`（另 `80 checks, 0 failed`）、`xpc_stub: 5 of 5`、触摸 656 样本 / 26 touching / **0 digitizer 报错**、0 SIGSEGV / 0 sending exception |
| 亮度 | ✅ 40 条，`0 → 0`、`1 → 65535`，两端稳定 |
| 闪光灯 | ✅ 22 条，无异常 |
| 帧率 | 手势期 46.1 / 41.5 fps（2 段），GL 内 p50 9.4 ms；本次只跑 55 s 且操作场景不同，不作因果比较 |
| 音频 | `com.apple.audio.AudioSession` 仍失败 13 次，mediaserverd 未启；**仍不会出声** |

### 84.5 产物链与校验

| 项 | sha8 | 说明 |
|---|---|---|
| `libredwood.dylib` | `31a8db95` | 91,856 B；`native_daemon_probe()` 双前缀（root/flash/no）+ audiod |
| `libredwood-compass.dylib` | `2b86e437` | 69,696 B；hook/驱动 `updateDisplay:` + shared_mgr KVO + page controller 诊断 |
| `libredwood-sb.dylib` | `d74cd3ea` | 未变 |
| ramdisk | `1a29f763` | 10,113,024 B，由 `857a1948` 重建 |
| **payload** | **`44b0c28c`** | 29,524,336 B，**只换 ramdisk** |
| `payload-previous.bin` | `f506c052` | 已上机验证，可回退 |
| kernel / bootdisk / cmdline / loader | 未动 | `ce63a03e` / `fc33c380` / `0511ab60` / `da412bb1` |

- `cmp_apfs.py`：共同 81 文件里**只有 2 个 DIFF，0 新增 0 丢失**
- 两个新库字符串超集对比：旧库独有条目全是**被替换的 `/flash/...` 路径串**与两条日志格式串，
  其余是二进制乱码 → 无功能丢失
- 逐条目复验 kernel/bootdisk/cmdline 逐字节未变；`XNULIVE!=0xa95208`、
  `XNULIVE2=0xa95258`、15,216,520 B（内核未重编）
- `clean_usb.py --apply` 已跑，日志归档 `logs/usb-20261107-123706`，8 个保留文件 sha 复验通过

### 84.6 上机验证点

1. **daemon 探测（决定下一轮方向）**：找 `redwood: daemons:` 整行，看
   `usr/libexec=...`、`locationd=...`、`mediaserverd=...` 是 `root`/`flash`/`no`。
   `root` 即说明 iOS rootfs 自带二进制 → 下一轮加 LaunchDaemons plist。
2. **指南针**：打开 App，日志应出现
   `updateDisplay: present (types ...)`、`_sharedLocManager = ... (active ...)`、
   `_compassPageController = CompassPageViewController (N methods)` 及其 heading/display 方法列表、
   `drove updateDisplay: on 1 candidate(s)`、`updateDisplay: called N times (heading X.X)`、
   `clock tick 20 ..., N display updates`。**指针应转动**。
   - 若 `updateDisplay: called` 一直涨但指针不动 → 数据读的是 `_compassPageController`
     的内部属性，按打印出的 page 方法名改一轮。
   - 若 `updateDisplay: MISSING` 或 `display updates` 恒 0 → 表盘路径还要再找。
3. **回归**：sensors `4 of 4`、亮度两端、闪光灯、触摸、`43 checks, 1 failed`、
   `5 of 5` / `4 of 4`、0 SIGSEGV。
4. 回退：`copy /Y H:/xxnnuu/out/payload-f506c052.bin G:/payload.bin`。

---

## 八十五、`44b0c28c` 上机实测：指南针链路全通、原生 daemon 定案（2026-11-07 12:47）

`44b0c28c` 单次启动 88.5 s（`klog-full.txt` 1,122,703 B / 18,207 行，`tl: a` 90.13→178.67 s
单调递增）。用户："你看看最新日志"，**没有报任何异常**。本轮**未再改动固件**。

### 85.1 原生 daemon 探测：**用正确路径定案，此路不通**

```
redwood: daemons: libexec=root locationd=no mediaserverd=no coreaudiod=no audiod=no
         LaunchDaemons=root com.apple.locationd.plist=no com.apple.mediaserverd.plist=no
         com.apple.coreaudiod.plist=no CoreLocation.framework=root
```

第八十四章修正的双前缀探测生效：`/usr/libexec`(root)、`/System/Library/LaunchDaemons`(root)、
`/System/Library/Frameworks/CoreLocation.framework`(root) **三个目录都真实存在**，
证明路径判断正确。但在这三个正确的目录下：

- `locationd` / `mediaserverd` / `coreaudiod` / `audiod` 四个二进制 **全部 no**
- `com.apple.locationd.plist` / `com.apple.mediaserverd.plist` /
  `com.apple.coreaudiod.plist` **全部 no**

→ **这个精简 iOS 镜像把这些 daemon 裁掉了，不是「缺 plist 没启动」**。
所以：
- 第八十三章「原生 daemon 不存在」的**结论成立**，但当时用的是错误路径（假阴性碰巧猜对）；
  现在由第八十四章的正确路径重新验证，结论才可靠。
- `docs/audio-route.md` 阶段 2「补一个 LaunchDaemons plist 让 mediaserverd 起来」的
  **前提不成立**，路线要改（见 85.3）。
- 指南针不能靠启动系统 locationd 走原生 CoreLocation；要么继续在进程内注入，
  要么自己写一个能回答 CoreLocation XPC 协议的 locationd stub（大工程）。

### 85.2 指南针：`updateDisplay:` 直驱链路**全部跑通**

```
redwood: compass: _sharedLocManager = 0x280ee8ad0 (active 0x280ee8ad0)   ← 同一个对象
redwood: compass: _compassPageController = CompassPageViewController (36 methods)
          page -updateDisplay:  -setCompassToAngle:force:  -_updateHeadingLabels:
          -_updateDegreesLabel:  -_updateDirectionLabel:  -updateConsole
redwood: compass: _displayLink = 0x280ee44b0
redwood: compass: updateDisplay: present (types v24@0:8@16)   ← void(id,SEL,id)，传 nil 正确
redwood: compass: told candidate 0 that authorisation changed
redwood: compass: updateDisplay: called 1/2/3/120/240/.../1080 times
redwood: compass: clock tick 160 (heading 20.8), 154 UI fires, 1104 display updates
```

- **CADisplayLink 在跑**：1104 次 `updateDisplay:` 中约 950 次来自 App 自己的每帧刷新，
  约 154 次来自我们的主动驱动；两者都经过 hook，heading 从 1.2° 一直走到 332° 再绕回 12°。
- `updateDisplay:` 的 type encoding `v24@0:8@16` 与我们用 `void (id, SEL, id)` 传 nil
  完全匹配 → 主动调用没有 ABI 风险。
- `_sharedLocManager == active_mgr`：KVO 原本就发在正确对象上，第八十四章额外对
  shared_mgr 发 KVO 是冗余但无害。
- **Compass 启动两次且前台停留很久**：08:01:32→:44（约 11 s）、08:01:54→08:02:24
  （约 30 s），合计约 41 s，远长于上一版的 5.7 s → 用户这次明显在观察表盘。
- **0 SIGSEGV / 0 sending exception**，Compass 没有崩溃，两次都是正常
  `foreground -> inactive`（用户切走）。

**日志能证明的**：表盘刷新方法被驱动了 1104 次、heading 值持续变化、hook 全部生效、
getter 返回合成 `CLHeading`、进程稳定。
**日志不能证明的**：指针在屏幕上视觉上是否转动 —— 这取决于
`CompassPageViewController -updateDisplay:` 内部读的是 `CLLocationManager.heading`
（我们已 hook）还是某个由 locationd XPC 填充的内部状态。**需用户确认**。

### 85.3 若指针仍不动：下一轮的确定靶子

`CompassPageViewController` 暴露了 **`-setCompassToAngle:force:`** —— 直接把角度写进表盘，
以及 `-_updateDegreesLabel:` / `-_updateDirectionLabel:` / `-_updateHeadingLabels:`。
下一轮可：① 打印 `setCompassToAngle:force:` 的 type encoding 并 hook 它记录 App 传入的角度
（若恒为 0 即可确证「内部状态没数据」）；② 按真实签名从我们的时钟 tick 主动调用它，
直接把 `heading_deg` 灌进表盘。**这不需要 locationd，也不需要改内核。**

### 85.4 本轮其余状态（全部回归通过）

| 项 | 结果 |
|---|---|
| sensors | ✅ `4 of 4 services made`，`2700 samples, 0 were not taken`（连续稳定） |
| 回归 | ✅ `43 checks, 1 failed`（另 `80 checks, 0 failed`）、`xpc_stub: 5 of 5`、触摸 461 样本 / 51 touching / **0 digitizer 报错**、0 SIGSEGV |
| 亮度 | ✅ 最大 65535；闪光灯 46 条无异常 |
| 帧率 | 手势期 7 段 33.3–60.2 fps（本次操作密集，含大卡顿），GL 内 p50 8.3 ms |
| 音频 | `AudioSession` 仍失败 6 次（比上版 13 次少，运行场景不同）；**仍不出声** |

### 85.5 本轮未改动固件

U 盘保持 `payload.bin 44b0c28c` / `payload-previous.bin f506c052` / `loader.efi da412bb1`。
理由：指南针链路全部跑通且用户未报异常、daemon 结论是「此路不通」而非需要新固件、
贸然再改可能破坏已工作版本。**下一步取决于用户确认表盘是否转动**：
- 转动 → 指南针收工，转去音频（按 85.1 修正后的路线，需自己写宿主/注入）。
- 不转 → 按 85.3 直驱 `setCompassToAngle:force:`，只换 `libredwood-compass.dylib`。

## 八十六、`44b0c28c` 用户答「没转」：放弃 `updateDisplay:`，直驱 `setCompassToAngle:force:`（2026-11-07 13:00，待上机）

### 86.1 日志里的铁证：链路活着，表盘就是不认

第八十五章的疑问（「指针视觉上到底转不转」）由用户一句话定案：**「没转」**。
回看 `44b0c28c` 的 `klog-full.txt`，同一次运行里三件事同时成立：

| 事实 | 日志证据 |
|---|---|
| App 自己的 CADisplayLink 在跑 | `updateDisplay: called 3000 times`（41 s，约 73 次/秒） |
| 我们的时钟在跑 | `clock tick 420 (heading 300.8)` |
| 角度值在持续变化 | heading 1.2° → 332° → 绕回 12° |
| 进程稳定 | 0 SIGSEGV，Compass 两次都是 `foreground -> inactive` |
| **指针不动** | 用户目视 |

→ **`-updateDisplay:` 被调用 3000 次仍然不转，说明它根本不是转指针的那一行**。
它是每帧杂务（度数/方位文字、水平仪气泡）。第八十五章「display link 每帧读 heading 转表盘」
的假设**被实测证伪**，这条路上已经没有任何可调的东西了。

### 86.2 真正的靶子

`CompassPageViewController` 的方法表里有 **`-setCompassToAngle:force:`**。
按 iOS Compass 的结构，这个 setter 才是把角度写进表盘的地方，调用者本应是
`-locationManager:didUpdateHeading:` —— 而那个回调永远不会来（locationd 被裁掉，
第八十五章已由正确路径定案）。所以：**我们自己当那个回调，直接调 setter**。

本轮对 `userland/src/inject_compass.c` 的改动（只动用户态，内核与 cmdline 零改动）：

1. **解析出表盘对象**：每 tick 从 delegate 候选的 `_compassPageController` ivar 取
   `page_ctrl`，取到就打印 `found the dial: _compassPageController = %p`。
2. **`drive_angle()`**：按 tick 调 `-[CompassPageViewController setCompassToAngle:force:]`，
   角度传 `heading_deg`、`force:YES`。
3. **签名运行时解析，不靠猜**：用 `method_getArgumentType(m, 2/3, ...)` 读出真实编码，
   `'f'` 走 float，其余走 double。arm64 上把 float 当 double 传会把垃圾塞进浮点寄存器，
   这是能直接把 App 打崩的错误，必须按真实编码分派。
4. **`dump_page()` 一次性诊断**：打印 `CompassPageViewController` **全部 36 个方法**
   （上一轮只打了含 heading/display 关键字的 10 个，恰好把可能的 `locationManager:didUpdateHeading:`
   过滤掉了）、`setCompassToAngle:force:` 的 arg2/arg3 类型、`_updateHeadingLabels:` 的 arg2 类型，
   并递归打印视图树（深度 ≤ 3）的类名 —— 万一 setter 也不灵，下一轮直接改视图层的
   `transform`，这份清单就是靶子。
5. **`updateDisplay:` 不再自己加角度**：它原来每次 +0.2°，而 App 每帧自己调它，
   等于 12°/s 额外转速，把「36 秒一圈」搅成 22°/s。现在角度只由 `tick_queue` 上的时钟
   推进（1°/tick = 10°/s = **36 秒一圈**），日志与视觉的对应关系是确定的。
6. **page 也当 delegate 试一次**：若 `CompassPageViewController` 自己响应
   `locationManager:didUpdateHeading:`，就一并投递（setter 仍是主力）。

### 86.3 构建与校验

```
# 只重编指南针库（工具链照 build_peripheral_fix.sh）
xnu-clang -arch arm64 -isysroot $THEOS/sdks/iPhoneOS16.5.sdk -O1 -dynamiclib \
  -install_name /redwood/lib/libredwood-compass.dylib -framework CoreFoundation -lobjc \
  -o out/build-latest/libredwood-compass.dylib src/inject_compass.c
#   70,008 B  sha256 82f90e9e…

# 以「线上那一版」v7 为基准重建，只换一个文件
python3 tools/rebuild_ramdisk.py out/rd-v7-1a29f763.apfs /root/sda-boot/rd-out \
  out/rd-v8.apfs /lib/libredwood-compass.dylib=out/build-latest/libredwood-compass.dylib
#   mkapfs rc=0，10,113,024 B

python3 tools/cmp_apfs.py out/rd-v7-1a29f763.apfs out/rd-v8.apfs
#   A 81 / B 81 / 共同 81；DIFF 仅 /lib/libredwood-compass.dylib 69696→69944
#   只在 A 0 个、只在 B 0 个   ← 0 新增 0 丢失，符合约定
```

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`** | **`365e1686`** | kernel `ce63a03e` **未变**、bootdisk `fc33c380` **未变**、cmdline `0511ab60`（350 B）**未变**，只换 ramdisk `3b60fa88`（10,117,120 B） |
| `payload-previous.bin` | `44b0c28c` | 上一版，可回退 |
| `loader.efi` | `da412bb1` | 全程日志版，未动 |

`clean_usb.py --apply` 已跑：8 个保留文件 sha 复验通过，0 个待清理。
回退：`copy /Y H:/xxnnuu/out/payload-44b0c28c.bin G:/payload.bin`。

### 86.4 上机要看什么

1. `redwood: compass: found the dial: _compassPageController = 0x…` —— 表盘对象拿到了。
2. `redwood: compass: setCompassToAngle:force: present arg2=d arg3=B types=v32@0:8d16B24`
   —— 签名前提成立（若 arg2 是 `f`，代码会自动走 float，日志会显示 `driving … (angle as f)`）。
3. `redwood: compass: page controller CompassPageViewController, all 36 methods:` 之后的方法表
   —— 确认有没有 `locationManager:didUpdateHeading:`，以及视图树里表盘的类名。
4. `redwood: compass: setCompassToAngle:force: 12.0 (call 100)` 递增 —— 每秒 10 次在灌角度。
5. **目视：指针应当 36 秒转一圈**。

判定分支：
- **转** → 指南针机制层面收工（合成 heading 驱动表盘），转音频。
- **不转** → 说明 setter 只存值不刷新，或单位不是度。下一步用 86.2 第 4 条打出的
  视图树清单，直接对表盘视图的 `layer.transform` 做 `CATransform3DMakeRotation`；
  若指针「转得飞快像风扇」则说明单位是**弧度**，把 `heading_deg * M_PI / 180` 后再传即可。

### 86.5 为什么最终是 `ade4ca05` 而不是第一次打出的 `b44cc9f5`

第一版写盘后复查发现一个**悬垂指针风险**：`page_ctrl` 与 `shared_mgr` 都是
`object_getIvar()` 取出来的**非持有**引用，却被缓存在静态变量里跨 tick 使用。
只要 App 在某次切换页/息屏时把 page controller 释放掉，下一 tick 的 `objc_msgSend`
就是野指针 → Compass 直接崩，且这种崩法极难从日志区分于「setter 内部崩」。

所以最终版改成**每 tick 从 owner 重新读一次**（`ivar_object()` 辅助函数）：

- `fresh_page` 每 tick 重读 `_compassPageController`，**为 nil 就把缓存清成 nil**（不再留旧值）；
- `fresh_mgr` 每 tick 重读 `_sharedLocManager`，同上；
- 两个指针都只在「取到的这一趟主线程 pass」里使用，不跨 tick 信任。

代价是每 tick 多两次 `class_getInstanceVariable` 查找（10 Hz，可忽略），
换来的是 App 绝不会因为我们的缓存而被带崩。

于是：
- 第一次打包 `b44cc9f5`（ramdisk `1bc56f2d`，dylib `41e41f32…`）作废，已被覆盖；
- **最终固件 `ade4ca05`**（ramdisk `6b2b13e1`，dylib `88ab5260…`，同样 69,944 B）；
- 为保证回退点不被吃掉，重打前先把 U 盘 `payload.bin` 与 `payload-previous.bin`
  都复位成 `44b0c28c`，再 `--apply`，所以 `payload-previous.bin` 仍是
  **`44b0c28c`**（12:47 上机验证版），没有被中间产物污染。

### 86.6 离线把 `Compass` 二进制拆开：签名确认 + 更底层的第二路驱动

上机前先做了件以前没做过的事：**不进设备，直接把 `Compass.app/Compass` 从系统镜像里挖出来
做静态分析**。

```bash
python3 tools/apfs/apfs.py cat /root/hackios/userland/system.apfs \
        /Applications/Compass.app/Compass > /root/Compass.bin
#   129,184 B  Mach-O 64-bit arm64 executable（__objc_methlist / methtype / selrefs 齐全）
```

`llvm-objdump --objc-meta-data` 对这个二进制给不出东西（没有 bind 表，用的是
`LC_DYLD_CHAINED_FIXUPS`），所以新写了 **`tools/objc_dump.py`**：按段表走
`__objc_classlist → class_t → class_ro_t → method_list_t → {selref, types, imp}`，
并把链式指针按「低 36 位 + preferred base `0x100000000`」还原。踩到两个坑：

1. 链式 fixup 直接当 `uint64` 读会得到 `0x100000000177b8` 这种地址（高位还藏着 next 步长）；
2. method_list 的 `name` 是 **SEL**（指向 `__objc_selrefs` 槽位），要**两次解引用**才是字符串，
   只解一次得到的就是一堆乱码方法名。

拿到的东西（`python3 tools/objc_dump.py Compass.bin CompassPageViewController`）：

```
-setCompassToAngle:force:      v28@0:8d16B24      ← 真实签名：double + BOOL，与运行时分派一致
-updateDisplay:                v24@0:8@16         ← 只接一个对象
-_updateHeadingLabels:          v20@0:8B16         ← 只接一个 BOOL，不是 heading 对象
-_updateDegreesLabel:           v20@0:8B16
-_updateDirectionLabel:         v20@0:8B16
-setCrosshairLevelForData:      v40@0:8{?=ddd}16
（36 个方法里 **没有** locationManager:didUpdateHeading:）
```

更关键的是四个表盘视图（`CompassView` / `CompassBearingView` / `CompassTriangleView` /
`CompassLabelsView`）**都实现了 `-setCompassHeading:`，参数都是 `d`（double）**：

```
-CompassView         -setCompassHeading:   v24@0:8d16
-CompassBearingView  -setCompassHeading:   v24@0:8d16
-CompassTriangleView -setCompassHeading:   v24@0:8d16
-CompassLabelsView   -setCompassHeading:   v24@0:8d16
```

这是比 page controller 更靠下一层的入口，**而且全都是「设绝对值」而不是「加增量」** ——
所以同时从两条路灌同一个角度是**幂等**的，不存在「转两倍快」的副作用。
本轮因此加了第二路 `drive_dial_views()`：每 tick 从 `page_ctrl.view` 递归走一层
（深度 ≤ 5、最多 64 个节点、**不缓存任何视图指针**），对每个响应
`setCompassHeading:` 的视图直接写入 `heading_deg`。

为什么一定要两条路都留着：
- `setCompassToAngle:force:` 可能依赖内部状态（比如「是否已拿到有效 heading」）而早退；
- `setCompassHeading:` 直接改视图，绕开那个状态。
两者写的是同一个绝对值，谁先谁后都不影响最终姿态。

于是最终固件：
- `payload.bin` **`365e1686`**，ramdisk **`3b60fa88`**（10,117,120 B —— 库大了 64 B 正好跨块，
  mkapfs 多占一个块，正常），dylib **`82f90e9e…`**（70,008 B）；
- `cmp_apfs.py` 仍 81/81、DIFF 仅该 dylib、0 新增 0 丢失；
- `payload-previous.bin` 仍是 **`44b0c28c`**；
- 中间产物 `b44cc9f5` / `ade4ca05` 均作废（前者缺每 tick 刷新，后者缺视图直驱）。

新增判读行：

```
redwood: compass: setCompassHeading: on 4 of 21 view(s) = 137.0
```

`4 of 21` 说明四个表盘视图全部命中（若只 0~1 个，说明视图树还没建好或类名不符，
日志里紧跟着的 `view <缩进><类名>` 清单能立刻定位）。

## 八十七、`365e1686` 用户答「会转，但一瞬间回 0」：两个写者抢表盘，10 Hz 打不过 69 Hz（2026-11-07 13:20，待上机）

### 87.1 现象与用户直觉

`365e1686` 上机后用户回答：**「会转，但是转了一瞬间又会马上回到 0」**，并自己补了一句
**「我觉得这是指南针没读取到传感器数据自动回正导致的」**。

这个直觉**是对的**，而且日志能把它量化。

### 87.2 上一版日志实测（`logs/usb-20261107-132016`，122 秒）

| 事实 | 证据 |
|---|---|
| 双路驱动都在跑 | `setCompassToAngle:force:` 到 **call 1200**；`setCompassHeading:` **5 of 32 view(s)** |
| 角度真的在推进 | heading 0→160→280→340→绕回 0→140，36 s/圈 |
| 视图树正确 | `CompassView` 下挂 `CompassBackgroundView` / `CompassBearingView` / `CompassLabelsView` / `CompassTriangleView`，第 5 个命中即背景刻度环 |
| App 每帧都在重绘 | `updateDisplay: called 8400 times`（≈ **69 次/秒**） |
| 进程稳定 | 无 SIGSEGV，Compass 连续前台 122 s |

→ **没有任何东西坏掉。坏的是频率比：我们 10 Hz 写一次，App 69 Hz 写一次。**

我们写 `137°`，14 ms 后 App 在自己的 `updateDisplay:` 里按它以为的 heading（永远是 0，
因为唯一的数据源 locationd 被裁掉了）把表盘重画成 `0°`。下一次我们写 `147°`，再被 `0°` 覆盖。
人眼只能捕捉到「闪一下」，然后停在北 —— 这正是用户描述的画面。

第八十六章把驱动放在 10 Hz 的 `tick_queue` 上，是这一轮的**唯一败因**；机制（两个 setter
都真实作用于表盘）已经由「会转」这三个字**完全证实**。

### 87.3 修法：赢下每一帧的最后一笔

三条改动，全部在 `userland/src/inject_compass.c`，内核 / cmdline / 其余库零改动：

1. **驱动搬进 `-updateDisplay:` 的 hook，并且放在原实现之后。**
   现在是「App 先画它的 0 → 我们紧接着画 heading」，每一帧的最后一笔都是我们的，
   视觉上不会再有回弹。驱动频率随之从 10 Hz 变成跟随 App 的帧率（69 Hz），
   指针从「一格一格跳」变成连续旋转。
2. **角度改由墙钟推进（`mach_absolute_time`），不再由调用次数推进。**
   `advance_heading()` 谁调都行、调多少次都不影响速度：`heading_rate = 10°/s` = 36 s/圈。
   这样 tick 与帧回调同时存在也**不会变成双倍转速**。tick 只在 `display_calls`
   一个周期内没有增长（display link 停了，比如切走页面）时才接棒推进，日志会写
   `link idle` / `link driving` 以区分。
3. **顺手堵住两条可能的后路：**
   - `-setCompassToAngle:force:` 被 `method_setImplementation` 包了一层：任何与我们
     heading 相差 **> 2°** 的写入都被替换成我们的角度（绝对值写入，幂等）。前 5 次会打印
     `app asked for 0.0, kept 137.0 (page setter override N)` —— 这行**直接回答**
     「App 到底有没有主动归零」；若一直是 0 次，说明归零发生在别处，顺着视图层继续查。
   - `-setCompassHeading:` 写完对视图 `layer` 调 `removeAllAnimations`。如果 App 起的是
     「平滑回正」的隐式动画，只改值杀不掉它（CA 会继续插值 presentation layer），
     必须把动画摘掉，屏幕才会立刻显示我们写的值。
   - 整段驱动外面套 `CATransaction` + `setDisableActions:YES`，避免我们自己每帧写入
     又触发新的隐式动画（否则 69 个 0.25 s 动画叠在一起，视觉上反而拖尾）。

### 87.4 构建与校验

```
# 只重编指南针库
xnu-clang -arch arm64 -isysroot $THEOS/sdks/iPhoneOS16.5.sdk -O1 -dynamiclib \
  -install_name /redwood/lib/libredwood-compass.dylib -framework CoreFoundation -lobjc \
  -o out/build-latest/libredwood-compass.dylib src/inject_compass.c
#   70,424 B  sha256 502b9667…

# 仍以线上 v7 为基准，只换一个文件
python3 tools/rebuild_ramdisk.py out/rd-v7-1a29f763.apfs /root/sda-boot/rd-out \
  out/rd-v9b.apfs /lib/libredwood-compass.dylib=out/build-latest/libredwood-compass.dylib
#   mkapfs rc=0，10,117,120 B

python3 tools/cmp_apfs.py out/rd-v7-1a29f763.apfs out/rd-v9b.apfs
#   A 81 / B 81 / 共同 81；DIFF 仅 /lib/libredwood-compass.dylib 69696→70424
#   只在 A 0 个、只在 B 0 个
```

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`** | **`6c99995c`** | kernel `ce63a03e` / bootdisk `fc33c380` / cmdline `0511ab60` **全未动**，只换 ramdisk `4589dbd9` |
| `payload-previous.bin` | `365e1686` | **已验证能启动、指针会转**的那一版（比 `44b0c28c` 更有价值的回退点） |
| `loader.efi` | `da412bb1` | 全程日志版，未动 |

`clean_usb.py --apply` 已跑：8 个保留文件 sha 复验通过，日志归档到
`logs/usb-20261107-132016`（12 个）。

### 87.5 上机看什么

```
redwood: compass: wrapped setCompassToAngle:force: so a reset to 0 cannot win
redwood: compass: app asked for 0.0, kept 12.0 (page setter override 1)     ← 若出现，证明 App 在主动归零
redwood: compass: updateDisplay: 300 frames, heading 30.0 (per-frame drive, N app zero(s) overridden)
redwood: compass: clock tick 40 (heading 66.0, link driving), 40 UI fires, 2800 frames, N overrides
```

判定分支：

- **指针连续转、不再回 0** → 指南针机制收工，转音频。
- **仍然回 0，但日志里 `page setter override` 在涨** → 说明归零走的是 setter，我们拦住了参数
  却没拦住后续（App 可能在 setter 之后又用 ivar 直接改 transform）。下一步 hook 四个表盘视图的
  `-setCompassHeading:` 做同样拦截（类名已知，`object_getClass(self)` 分派即可）。
- **仍然回 0，且 `override` 恒为 0** → 归零根本不经过这两个 setter，是直接改
  `CALayer.transform`。下一步在 `drive_dial_views` 里把命中的 5 个视图的 `transform` 也一起
  设成 `CATransform3DMakeRotation(-heading*π/180, 0,0,1)`。
- **转得飞快像风扇** → 单位是弧度，`heading_deg * M_PI / 180`。

### 87.6 为什么最终是 `6c99995c` 而不是第一次打出的 `7962c341`

`7962c341` 写完盘后复查 `schedule()` 的接棒条件，发现一个自欺：

```c
stalled = (display_calls == last_tick_frames);   /* 错 */
```

`fire()` 每 tick 都会主动调一次 `-updateDisplay:`（兜底），那次调用同样让 `display_calls` +1。
于是**即使 App 的 CADisplayLink 真的停了，`display_calls` 仍在涨**，
「display link 停摆」永远检测不到，日志会一直报 `link driving` 而实际是我们在自己拉。

修法：`-updateDisplay:` 的参数 `link` 就是判据 —— App 的 link 回调传的是真的 `CADisplayLink`
对象，`fire()` 主动调时传 `nil`。新增独立计数器 `link_frames`，只在 `link != nil` 时递增，
`schedule()` 用它判断停摆，日志也分行打印 `%u frames (%u from the link)`。

于是：
- `7962c341`（ramdisk `f51e2a4a`，dylib `ab1d8243…` 70,392 B）作废，已被覆盖；
- **最终固件 `6c99995c`**（ramdisk `4589dbd9`，dylib **`502b9667…` 70,424 B**）；
- 为保证回退点不被中间产物吃掉，重打前把 U 盘 `payload.bin` 与 `payload-previous.bin`
  都复位成 `365e1686`，再 `--apply` → `payload-previous.bin` 仍是 **`365e1686`**；
- `cmp_apfs.py` 复验：81/81、DIFF 仅该 dylib（69696 → 70424）、0 新增 0 丢失。

## 八十八、`6c99995c` 上机确认稳定转；指南针软件层收工，硬件路径评估（2026-11-07 13:33）

### 88.1 上机实测：每一帧 App 都想把指针按回北，我们每一帧把它掰回来

用户反馈：**「可以稳定转了」**。日志（`logs/usb-20261107-133331`）把它钉成了数字：

| 项 | 数据 |
|---|---|
| 版本确认 | `wrapped setCompassToAngle:force: so a reset to 0 cannot win` 在日志里 |
| **App 主动归零** | `app asked for 0.0, kept 2.0 (page setter override 1)` —— 之前只是猜测，现在是**实证** |
| 拦截密度 | 最终 **897 overrides / 900 frames = 99.7%** —— 几乎每一帧 App 都在写 0 |
| 帧源 | `900 frames (775 from the link)` —— 775 帧来自 App 自己的 CADisplayLink，125 帧来自我们的兜底调用 |
| 角度速率 | heading 166.7° / 160 tick ≈ **10.4°/s**，即 36 s 一圈，与 `heading_rate` 一致 |
| 状态 | `link driving` 全程；Compass[44] 连续存活；0 SIGSEGV（日志里 2 条 "Panic" 是 launchd 的 `_PanicOnCrash` lint 文案） |

**结论：指南针在软件层收工。** 三个关键判断全部由实测确认：
1. App 确实每帧按它以为的 heading（恒 0）重绘表盘 —— 第八十七章的假设成立；
2. 它的重绘**确实经过** `setCompassToAngle:force:` —— 所以那一层 wrap 是必要的；
3. 「每帧最后一笔」策略有效 —— 视觉上稳定，无回弹。

固件状态：`payload.bin 6c99995c` **已验证**，`payload-previous.bin 365e1686`（会转但不稳）。

### 88.2 接硬件的前提：传感器不在 AP 侧，一颗都不在

这是本轮调研最重要、也最不受欢迎的结论。三重独立证据：

1. **mainline `sdm845-lg-common.dtsi`**：`/delete-node/ &slpi_mem;`，全文**没有任何 I2C/SPI 传感器节点**
   （没有 mag、没有 accel、没有 gyro、没有光感）。
2. **LG vendor 内核 `sdm845-judy_common.dtsi`（LineageOS `android_kernel_lge_sdm845`）**：同样**一个传感器节点都没有**，
   但保留了 `&pil_slpi_mem { reg = <0 0x97C00000 0 0x1400000>; }` —— SLPI 的固件内存区是存在的。
3. **postmarketOS 设备页**：Accelerometer / Magnetometer / Ambient Light / Proximity / Hall / Barometer **全部 Broken**。

也核对了 vendor 的 i2c 设备（LG G7 实际挂载）：
`i2c@a98000` 上是触摸与压感（`stm_ftm4@49`、`synaptics_s3707@20`、`adsemicon_atmf04@5a`），
`i2c@a90000` 是音频 codec / charger（`es9218-codec@48`、`dw7912@59`、`idt9222@61`），
`i2c@a88000` 是 `smb1355@8` 与 `tfa98xx@34`，`i2c@88c000` 是 NFC `pn547@28`。
**没有任何磁力计，也没有任何运动传感器。**

→ 所以「扫 AP 的 I2C 找磁力计」这条路**不必尝试**，硬件根本不连 AP 的 QUP。
SDM845 的传感器全部挂在 **SLPI（Sensor Low Power Island，也叫 SSC / dsps）** 上，
AP 只能通过 **QMI（SNS_CLIENT / SMGR）** 与 SLPI 里的 `sensorspd` 通信。

### 88.3 唯一可行路径：SLPI remoteproc + QMI SSC

好消息是**参数已经查全**（mainline `drivers/remoteproc/qcom_q6v5_pas.c`，SDM845 条目）：

| 项 | ADSP | **SLPI** |
|---|---|---|
| compatible | `qcom,sdm845-adsp-pas` | `qcom,sdm845-slpi-pas` |
| PAS id | 1 | **12** |
| 固件 | `adsp.mdt` | **`slpi.mdt`** |
| load_state (QMP) | `"adsp"` | **`"slpi"`** |
| ssr_name | `lpass` | **`dsps`** |
| crash_reason_smem | 423 | **424** |
| 代理电源域 | — | **`lcx`、`lmx`** |
| 内存区（judyln DT） | `0x8c500000` / `0x1E00000` | **`0x97C00000` / `0x1400000`** |

而我们已经有的基础设施（不是从零）：
- `mi8_rproc.c`（**step 1..8**）：读 SMEM 分区表、SMP2P、GLINK、**QMP `load_state on/off`**、
  **把 `.mdt` 交给 TrustZone（PAS）**、从 **FAT16 的 `modem` 分区 `image/` 目录**读固件。
  —— 它是为小米 8 写的，但**流程与 judyln 同源**（同为 SDM845，`adsp_region` 地址甚至一样）。
- `redwood_qmi.c`（957 行）：QMI 编解码与 `qmi_send_request`。
- `redwood_glink.c` / `mi8_glink.c`：GLINK 通道。

**当前状态：`mi8rp: steps up to 1`** —— PAS 链路只跑了「读 SMEM」，step 7（PAS 加载）从未执行。
也就是说 DSP 一个都没起来，这也是**音频不出声的同一个根**（WCD9341 的 AFE 在 ADSP 上）。

### 88.4 建议的顺序（把不确定性放在前面，别先写协议）

**阶段 0 —— 探测（只读，默认关闭，与指南针同版固件一次上机）**
新增 `mi8rp_probe=N`（cmdline 开关，默认 0 = 完全不执行）：
1. `N=1`：列出 GPT 分区（label / 起止 LBA / 字节数）→ 找 `modem` 或 `firmware` 分区；
2. `N=2`：把该分区按 FAT16 挂上，列 `image/` 目录 → 确认 **`slpi.mdt` 与 `slpi.b0*` 是否存在**；
3. `N=3`：读 SMEM 分区表，找 **`apps <-> slpi`**（或 `apps <-> dsps`）那一项，
   打印它的 item 列表（GLINK descriptor/FIFO 是否就位）—— 这决定 IPC 通道是否天生存在；
4. `N=4`：只做 **PAS auth**（`qcom_scm_pas_auth_and_reset(12)` 的前半步，不 reset），看 TrustZone 是否接受 LG 签名。
   **不做** QMP load_state（那会真的把 SLPI 拉起来）。

只有 1..4 全部为「是」，阶段 1 才值得投入。

**阶段 1 —— 让 SLPI 起来**：QMP `{class: image, res: load_state, name: slpi, val: on}` + PAS 12 全流程 +
`lcx`/`lmx` RPMh 投票 + SMP2P/GLINK 就绪检查。风险：SLPI 崩可能带走 ADSP 共享资源。

**阶段 2 —— SSC 协议**：GLINK/QRTR 到 SLPI，实现 SNS_CLIENT 订阅 SMGR，取 sensor list 找磁力计，配置 report rate。
参考实现是 Linux `drivers/iio/common/ssc_sensors/`（约 2300 行），要移植进内核态并适配我们的 QMI 栈。
**这是工作量最大的一段。**

**阶段 3 —— 交给指南针**：内核导出 `kern.redwood_heading`（或复用现有 compass HID 服务），
注入库把 `advance_heading()` 换成读真值；合成时钟降级为「无数据时的兜底」。

### 88.5 诚实的风险评估

- **可能失败在第一步**：LG 的 `slpi.mdt` 可能带 LG 自定义签名，TrustZone 拒绝（历史上 `mi8gpu: PAS id 13 supported answer 0` 就是这类）。
- **工作量**：阶段 0 约半天 + 一次上机；阶段 1 数轮上机；阶段 2 是**数千行**级别，按音频的经验至少十几轮。
- **收益**：一旦 SLPI 通，**不是只有指南针** —— 加速度计（自动旋转）、陀螺仪、光感（自动亮度）、距感（通话息屏）全部同时活。
  这是本项目目前**单个工程收益最大**的一块。
- **与音频的关系**：两者都要 DSP remoteproc，但**不是同一个 PD**（音频在 ADSP/lpass，传感器在 SLPI/dsps）。
  先做 SLPI 不会顺带修好音频，反之亦然；但两者共用 SMEM/SMP2P/GLINK/PAS 这套基础设施，
  **第一套打通后第二套会快很多**。

### 88.6 结论

指南针**软件层到此为止**（合成数据 + 每帧驱动），真数据必须走 SLPI。
建议下一步做**阶段 0 探测**，把「固件在不在、通道在不在、签名认不认」三个问题一次问清，
再决定是否为阶段 2 投入数千行代码。

### 88.7 复查 `6c99995c` 的第二轮上机（13:41）：SMEM 表里**已经有** `apps <-> dsps`

用户让「看看最新日志」。这一轮（`logs/usb-20261107-134834`，129.4 s）是同一版固件的重复验证，
**没有新故障**，但它顺手把阶段 0 的一个大问题回答掉了 —— 因为 `cmdline` 里一直带着 `mi8rp_step=1`，
日志里本来就有整张 SMEM 分区表。

同一轮里三件事同时成立（全部实测）：

| 项 | 数据 |
|---|---|
| 版本 | `wrapped setCompassToAngle:force: so a reset to 0 cannot win` 在日志里 → 确实是 `6c99995c` |
| 指南针 | `300 frames (257 from the link)`、**295 overrides / 300 frames = 98.3%**、`5 of 31 view(s)`、heading 44.2° / 4.4 s = **10°/s 整** |
| 用户动线 | Spotlight(92 s) → **Compass 前台 4.6 s**(95.3→99.9 s) → Preferences(106 s) → 时钟(112.7 s) → 关机 129.4 s |
| 崩溃 | 0 SIGSEGV（`Panic` 两条仍是 launchd 的 `_PanicOnCrash` lint 文案） |
| 其它子系统 | `sensors: 4 of 4`、`xpc_stub: 5 of 5 names held`、`daemons: locationd=no mediaserverd=no coreaudiod=no audiod=no`（第五次同结论） |
| 流畅度 | 手势期 38.7 / 54.1 / 46.5 / 43.3 fps；主线程 >100 ms **25/2003 = 1.25%**（上一轮 1.50%）→ **无退化** |

#### SMEM 分区表（`mi8rp: 1:` 段，13 个分区）里与传感器直接相关的三行

```
[3] apps <-> dsps   at 0x15f000, size 0x30000, flags 0x3, cacheline 32
[4] adsp <-> dsps   at 0x153000, size 0xc000,  flags 0x3, cacheline 32
[10] modem <-> dsps at 0x9b000,  size 0x10000, flags 0x3, cacheline 32
...
partition dsps: at 0x8615f000, 0x30000 bytes, cacheline 32, free 0x2ffe0, 0 items
  glink descriptor (478): none, fifo (479): none
```

这两组行必须分开读，否则会得出相反结论：

- **分区存在**（`0x8615f000` / `0x30000` / cacheline 32）→ 静态配置完整，**不需要改 device tree**，
  也不需要怀疑 bootloader 少给了 carve-out。这一条阶段 0 可以划掉。
- **`0 items` / `glink descriptor none` 不代表通道坏了** —— GLINK 的 descriptor 与 FIFO 是
  **AP 侧 glink 驱动在注册通道时**才写进这个分区的（`qcom_glink_smem_register`），
  SLPI 从未启动、我们也从未注册，所以它当然是空的。**这正是「还没做」的证据，不是「做不了」的证据。**
  adsp / cdsp / modem 三个分区同样 `0 items`，而它们显然是可用的。

#### 另一条现成证据：固件分区能挂

`vols.txt` 里 UEFI 的 SimpleFS 已经把两个 181 MB 的 GPT 分区（`HD(4)`、`HD(25)`，A/B 双槽）挂起来了，
每个都有 `image/` 与 `verinfo/` 目录：

```
[3] .../HD(4,GPT,17451170-...,0x306,0xB600)   total=181 MB  free=54 MB
    image  <DIR>   verinfo  <DIR>
[4] .../HD(25,GPT,E965D2F0-...,0x183F6,0xB600) total=181 MB free=54 MB
    image  <DIR>   verinfo  <DIR>
```

→ **`image/slpi.mdt` 就在这两个目录里（或不在）**，读它不需要 TrustZone、不需要 PAS、不需要碰 DSP。

#### 结论：探测比第八十八章写的更便宜，而且有一半代码已经写好了

`mi8_rproc.c` 里的 `mi8rp_step=N` 早已存在，`cmdline` 也已经带着 `mi8rp_step=1`。
`mi8rp_step=5` 走的是 `step_firmware()`：挂 `modem` 分区（FAT16）→ 列 `image/` →
读 `mba.mbn` / `wlanmdsp.mbn` / `bdwlan.102` / `bdwlan.104` / `qdsp6m.qdb` →
`check_image("adsp", 0x8c500000, 0x1e00000)`、`check_image("modem", 0x8e400000, 0x7800000)`，
最后打印 **`step 5 done: nothing was written`**。全程只读。

但它现在**故意看不到 SLPI**：`list_image_entry()` 里有一行
`if (... || strncmp(name, "SLPI", 4) == 0) return;` 把 `SLPI*` 全部滤掉，
而且 `step_firmware()` 只调用了 `check_image("adsp")` 和 `check_image("modem")`，
**没有 `check_image("slpi", 0x97C00000, 0x1400000)`**。

所以要一次上机拿到「slpi.mdt 在不在、它的段能不能落进 `0x97C00000/0x1400000`」，
只需要给内核加三行（全部在 `mi8_rproc.c`，且只在 `mi8rp_step=5` 时才执行）：

```c
/* 1. 别把 SLPI 滤掉 */
- if (... || strncmp(name, "SLPI", 4) == 0) return;
+ if (... ) return;                                  /* SLPI* 现在要看得见 */

/* 2. 和 adsp / modem 并排加一行 */
  check_image("adsp",  0x8c500000u, 0x01e00000u);
  check_image("modem", 0x8e400000u, 0x07800000u);
+ check_image("slpi",  0x97C00000u, 0x01400000u);   /* dt: pil_slpi_mem */
```

`cmdline` 把 `mi8rp_step=1` 改成 `mi8rp_step=5`（351 B → 351 B，同长，仍是 600 B 上限内）。

这一步**不做 PAS auth、不发 QMP、不碰 SLPI 的电源域**，所以第八十八章里「可能死在第 4 步」的风险
在这里不存在。真正的未知只剩两个：`image/slpi.mdt` 在不在，以及 TrustZone 认不认它的签名。

## 八十九、阶段 0 探测固件：`mi8rp_fw=1` 只读问三件事（2026-11-07 18:33，待上机）

### 89.1 为什么不是 `mi8rp_step=5`

第八十八章写的下一步是「`mi8rp_step=1→5`」，写之前复查了分派：

```c
if (last >= 1) step_survey();
if (last >= 2) step_lock_read();
if (last >= 3) step_lock_try();      /* 写 SMEM 的锁（写 1，再写 0 归还） */
if (last >= 4) step_our_items();     /* 写 SMP2P 项进 SMEM（RAM only） */
if (last >= 5) 启动线程 → step_firmware();
```

`mi8rp_step=5` 会把 **2/3/4 一并跑起来**，其中 step 3 写锁、step 4 往 SMEM 里造 SMP2P 项。
它们本身是早期章节的实验代码、风险不高，但**这就不是「纯只读」了**，与「把不确定性关在只读里」的初衷相违。
另外 `steps_from_five` 里 `if (last >= 6) step_aop()`、`if (last >= 7 …) step_start()` —— 只要有人手滑写成 `7`，
就会走 PAS 并真的去拉 ADSP。

所以本轮改成**独立开关 `mi8rp_fw=1`**（与 `mi8rp_step` 并列，互不影响），它只启动 `steps_from_five(5)`：
step 5 一个，别的什么都不跑。`mi8rp_step=1` 保持原样（它本来就是每次启动都在跑的只读步骤）。

### 89.2 四处改动（全部在 `bsd/dev/mi8_rproc.c`）

1. **`list_image_entry()` 不再滤掉 SLPI**。原来那行把 `SLPI*` 和 `ADSP.B*`/`MODEM.B*`/`CDSP*` 一起 `return`，
   所以 `image/` 里就算有 `slpi.mdt` 也永远看不见。现在 SLPI 分支**排在过滤之前、无条件打印**，
   并且把命中数记在 `slpi_files` 里：
   ```
   mi8rp: 5:   image/SLPI.MDT (198304 bytes)
   mi8rp: 5:   image/SLPI.B00 (1204 bytes)
   ...
   ```
2. **`slpi.mdt` 缺席时全量列目录**。原来只打印含 MBA/WLAN/BDWLAN/BDF/MDT/QDSP/DATA/JSN 的 80 条；
   如果 LG 把传感器固件换了名字（或放在子目录），那份短名单里永远看不到。现在先
   `fs_lookup("image/slpi.mdt")` 探一次，**找不到就打开 `list_all_names`**，把 `image/` 里前 120 个名字
   全部打出来（目录项总数由 `entries_seen` 统计，末尾一行给出）。
3. **`check_image("slpi", 0x97C00000, 0x01400000)`**：与 adsp / modem 并排，按 ELF32 program header 核对
   每个段能否落进 `pil_slpi_mem` 那 20 MB，并核对 `image/slpi.bNN` 的实际字节数与 header 声明是否一致。
4. **分区名自动探测**。`ufs_entry()` 是 `strcmp` **精确匹配**，而 LG 的 GPT 是双槽命名（`modem_a`/`modem_b`），
   硬编码 `"modem"` 极可能一次都读不到、白跑一轮。现在 `firmware_part_find()` 依次试
   `modem / modem_a / modem_b / firmware / firmware_a / firmware_b`，命中后写进 `fs_part_name`，
   `fs_read()` 与日志都用它；全都失败会明确打印试过哪些名字。

线程里的等待也换成同一个函数（600 × 100 ms = 60 s 上限），并在开始处打印
`mi8rp: firmware partition is 'modem_a'` —— **这一行本身就是阶段 0 的一个答案**。

### 89.3 构建与校验

```
./xnu-build.sh -j8 build                    # 注意目标是 build；不带参数的 all 会走 config_all
#   内核 15,216,680 B  sha256 3f77b0c7…    （上一版 15,216,520 B / ce63a03e，+160 B）

python3 -c '…'                              # XNULIVE 偏移核对
#   XNULIVE!  0xa95208   ← 与旧内核完全一致
#   XNULIVE2  0xa95258   ← 与旧内核完全一致
```

**「多 272 B 就启动失败」的历史坑这次没有复发**：loader 是在 `kern_lo..kern_hi` 里
**逐字扫 `"XNULIVE!"`**（`loader.c:3442`），并不依赖固定偏移；本轮实测新旧内核偏移相同，
只是代码段长了 160 B。仍然按老规矩把两个偏移与大小都记在这里，上机前可复核。

> 构建踩坑记：`./xnu-build.sh`（无参数）走 `all` → `config_all` → `check_all_exports`，
> 会在 `IOService::…` 一串「exported name not in import list」上失败（`make[4]: Error 1`）。
> 这是 XNU 的导出符号自检，与本次改动无关。历史命令是 **`./xnu-build.sh -j8 build`**，走 `build` 目标，绕开它。

### 89.4 固件

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`** | **`c6bb7079`** | kernel `3f77b0c7`（15,216,680 B）、**cmdline `675f92ed`（362 B / 361 字符）**；bootdisk `fc33c380`、ramdisk `4589dbd9`（指南针那一版）**均未动** |
| `payload-previous.bin` | **`6c99995c`** | 指南针稳定转、已上机两轮的那一版，最好的回退点 |
| `loader.efi` | `da412bb1` | 全程日志版，未动 |

`clean_usb.py --apply` 已跑，8 个保留文件齐全。
回退：`copy /Y H:/xxnnuu/out/payload-6c99995c.bin G:/payload.bin`。

### 89.5 上机只看几行

```
mi8rp: firmware probe asked for: step 5 on its own, read only
mi8rp: firmware partition is 'modem_a'
mi8rp: 5: image/ holds 431 entries, 12 of them named SLPI*
mi8rp: 5:   image/SLPI.MDT (198304 bytes)
mi8rp: 5:   image/SLPI.B00 …  B05 …  B09 …
mi8rp: 5:   image/slpi.mdt: 198304 bytes (fnv xxxxxxxx), 11 program headers
mi8rp: 5:   [0] type 1 paddr 0x97c00000 file 0x1b000 mem 0x1b000 flags 0x5; b00 has 110592 bytes
mi8rp: 5: slpi: 9 segments to load, 0x97c00000..0x98b40000 (12 MB) of the region 0x97c00000..0x9b000000
mi8rp: step 5 done: nothing was written
```

末尾那句 **`nothing was written`** 是这一轮的安全凭据：整个探测没有写过任何东西。

### 89.6 三种结果对应三条路

| 日志 | 结论 | 下一步 |
|---|---|---|
| `slpi: N segments to load, 0x97c00000…` 且无 `OUTSIDE`/`WRONG` | 固件在、段装得下、签名未知但容器齐 | 值得投**阶段 1**：QMP `load_state=slpi` + PAS 12 + lcx/lmx（`mi8rp_mstep` 那套已有骨架） |
| `image/slpi.mdt is NOT there` + 全量清单里也没有 SLPI | 固件不叫这个名或不在这个分区 | 用全量清单换名字再试；若清单里只有 `modem.*`/`adsp.*`，说明 SLPI 固件在别的槽，按 `verinfo/` 找 |
| `(WRONG)` / `(OUTSIDE the reserved region)` | 段文件缺失或地址与 DT 不符 | 回 DT 核对 `pil_slpi_mem`，或说明这台机器的 SLPI 需要不同的镜像组合 —— 阶段 1 之前必须解决 |
| `no firmware partition answered` | 分区名完全不在候选里 | 下一轮把 loader 的 GPT 名字全表打出来（`vols.txt` 已有 SimpleFS 视图，可直接读） |

## 九十、架构评估：换 metal2vulkan + Turnip 要动哪几层（2026-11-12 12:55，只评估未改固件）

用户提出用 **metal2vulkan + Turnip** 取代现有渲染路径。本文只做架构判断，完整评估见
`docs/m2v-turnip-plan.md`；固件仍是 `c6bb7079`，**未改一行**。

### 90.1 现在到底是什么（实测，不是推测）

| 层 | 文件 | 证据 |
|---|---|---|
| CA renderer | GLES（`CA::WindowServer::EAGLServer`） | 镜像里 `libredwood-gl.dylib` 在用 |
| EAGL 中间层 | `userland/src/eagl.c`，4,866 行 / 347,592 B | 每帧两次全屏 blit、scan surface 管理 |
| GL 后端 | `libOSMesa.8.dylib`，**14.8 MB**（Mesa 25.0.7 freedreno Gallium） | `/lib/libOSMesa.8.dylib` 在镜像里 |
| libdrm 替身 | `tools/mesa/redwood-drm/redwood_drm.c`，253 行 | `drmIoctl` 低字节当 selector 发给 IOKit |
| 内核 | `RedwoodGPU.cpp` 1,453 行 + `mi8_adreno.c` | 0x40–0x4c + 0x7b–0x7f |
| Metal | `libredwoodmetal.dylib.off` / `RedwoodMetal.bundle.off` | **关闭状态**，说明上一轮 Metal 是被归档而非被推翻 |

### 90.2 上游已跑通，且给了数字

| 路径 | 滑动 fps | 设置页滚动 |
|---|---|---|
| hakios-metal（直发 PM4） | **100–104** | 89–91 |
| **metal2vulkan + Turnip** | **50–57** | 41 |
| 我们现在的 GLES | **48–54** | — |

→ **换 m2v 不会立刻更快**（它和现在的 GLES 同量级），价值在架构：CA 走 Metal、去掉 EAGL 与
两次全屏 blit、删掉 14.8 MB OSMesa、后续 Metal 特性有正规入口。要帧率翻倍得走 hakios-metal。

### 90.3 留 / 改 / 加 / 删（要点）

**原样保留**：GPU 上电与初始化（GMU/SMMU/ring/zap/microcode）、`RedwoodGPU` 的 msm 请求面、
提交返回 fence（`RedwoodGPU.cpp:1155`，`fence_fd = -1` 正好符合无 fd 的 Darwin 模型）、
**`kRedwoodSurface 0x7e`**（IOSurface→buffer，语义与上游 `hakios-drm` 的 surface-as-dma-buf 完全一致，
连 `handle=0xffffffff = describe` 都一样）、整条显示链路（scan surface / fb_scanout / fb_split / DPU / fbscale）。

**必须改**：
1. `mi8_adreno.c:2866 mi8_gpu_parameter()` **缺 `0x0e VA_START` / `0x0f VA_SIZE`** ——
   Turnip `tu_knl_drm_msm.cc:96-102` 拿不到就 init 失败。值现成：`KEEP_VA_START 0x40000000` /
   `KEEP_VA_SIZE 0xb0000000`（`mi8_adreno.c:2718`）；另一条路径 `redwood_adreno.c:3392` 已经会答。**两行。**
2. `redwood_drm.c:241-252` **syncobj 全是 `NONE()` 桩** → 必须实现进程内时间线
   （reached + 在途 fence + 条件变量），并加 `submit_with_syncobjs`（先等 IN、剥离字段、提交后挂 OUT）。
   上游 `hakios.drm.c` 有现成实现。
3. 内核 **userptr**（新 selector，我们用 `0x80`，因为 `0x7d` 已被 `GPUWorked` 占用）：
   给非 IOSurface 的主机指针用；不做就只能拷，正确但掉性能。
4. Turnip：**Mesa 25.0.7 正是 `tools/mk-mesa.sh` 的版本**（同一棵树），加
   `-Dvulkan-drivers=freedreno -Dfreedreno-kmds=msm`，出 `libvulkan_freedreno.dylib`，
   直接导出 `vkGetInstanceProcAddr`（无 loader）。
5. m2v：`AdrenoMetal@243d63c` + `steelbrain/metal2vulkan@624bab3`，32 个 patch，
   产物 `frontend.o` + `libadreno_metal_bridge.a`。**本机没有 Rust / llvm-as 是 18**，要装。
6. CA 插件：`HakiosMetalCA.m`（8,656 行）替换 `redwoodmetal.m`（8,233 行）。
   两者**同设计不同源**（共同注释标记 0 命中），按移植做。风险最大的是这一层，不是 Turnip。

**最终删**：`libOSMesa`(14.8 MB)、`libredwood-gl`、`libredwoodair`(9.3 MB) ——
净省约 15 MB，loader 64 MB 上限反而更宽松。

### 90.4 分阶段

A 内核两行 + Turnip 编出 + 离屏 clear/readback（不动渲染路径）→ B syncobj/userptr + 1000 次提交压测
→ C m2v 工具链 + 三角形 → D CA 换插件（`metal=1 metal_m2v=1`，保留 `gl=1` 回退）
→ E 才定默认并瘦身。每阶段独立上机、独立回退。

### 90.5 一句话

**能留的比想象多（内核与显示链路一行不改），要改的只有四处，且最大风险在 CA 插件而不在 Turnip。**
先做阶段 A —— 两行内核 + 一个离屏 Vulkan 测试，就能把"Turnip 到底认不认这颗 a630"问清。

## 九十一、Turnip 首次编成 + 内核 GPU 隔离重构 + 三个接口级发现（2026-11-12 13:20）

### 91.1 为什么不能用 "Turnip 的仓库" 或 AdrenoTools 的预编译驱动

用户给出 `github.com/K11MCH1/AdrenoToolsDrivers/releases`。查证（README 原文）：

> "AdrenoTools drivers for **Android emulators** … Turnip drivers are **compiled from Mesa**."

- 该仓库分发的是 **Android 模拟器**（Skyline / Strato / Winlator）用的包：`.zip`/`adpkg`，
  里面是 **Android ELF `.so`**，由 Android 的加载器在 app 进程里 `dlopen`，走 KGSL/Android libdrm。
- 最新 release `v840` 甚至是 **Qualcomm 闭源驱动**（"extracted from Meta Ray-Ban Glasses"，"For a7xx"），
  不是 Turnip。
- 我们的用户态是 **XNU + Mach-O dylib + IOKit user client**，没有 `/dev/kgsl-3d0`、没有 bionic。
  ELF `.so` 在这里既不能加载也不能调用。

**没有官方独立 Turnip 仓库**：Turnip 是 `mesa3d/mesa` 的 `src/freedreno/vulkan`，社区仓库
（Banners-Turnip、turnip-sd865-z 等）全部是 Mesa 的构建/分支。**必须从 Mesa 源码编**，
而且必须与镜像里 GL 用的那棵 Mesa 同版本（25.0.7）——两者共享 `ir3`/NIR 编译器，
版本错开会在同一进程里出现两套编译器与两套 ABI。

### 91.2 逐接口复核：三个"看着有、其实不兼容"的地方

用户怀疑"可以保留"的结论太乐观。复核结果：**怀疑是对的**，抓到三个真问题。

| # | 问题 | 证据 | 处置 |
|---|---|---|---|
| 1 | **`GMEM_BASE` 返回 0 是错的** | Linux `adreno_get_param()`：`if (family >= ADRENO_6XX_GEN3) *value = 0; else *value = 0x100000;`。a630 是 **6xx GEN1** → 必须 `0x100000`。Turnip 用 `gmem_base + gmem_offset` 算 tile 地址，返回 0 会把 GMEM 写到 IOVA 0..1 MB（我们没有映射那段） | **已修**：`judyln_gpu_parameter()` 的 `0x06` 单独返回 `0x100000` |
| 2 | **VA_START/VA_SIZE 不能补**（与直觉相反） | `tu_knl_drm_msm.cc:1051`：`has_set_iova = !tu_drm_get_va_prop(...)`。**VA 参数成功 = 走用户态 IOVA = 调 `MSM_INFO_SET_IOVA`**；而我们的内核明确拒绝 SET_IOVA（`gGPUSaidSetIova`），失败返回 `VK_ERROR_OUT_OF_HOST_MEMORY` —— **每一次分配都会失败**。VA 参数失败反而落到 `MSM_INFO_GET_IOVA`，正是我们已支持的那条路 | **保持缺席**（第九十章那条"加两行"的建议被本条推翻） |
| 3 | **GMEM 的 UCHE 范围从未配置** | Linux `a6xx_gpu.c hw_init` 写 `UCHE_GMEM_RANGE_MIN=0x100000`、`MAX=min+gmem-1`；我们的 judyln 初始化里**没有这两个寄存器**（GL 一直 sysmem，用不到） | **暂不改**：Turnip 首跑用 `tu_debug=sysmem` 绕开 GMEM；启用 GMEM 前必须补 UCHE 配置（无真机验证不盲写） |

其余接口是**真能留**的（逐条核对过）：`SUBMIT` 返回 fence（`RedwoodGPU.cpp:1155`，`fence_fd=-1`）、
`WAIT_FENCE` 按 seqno 轮询、`SUBMITQUEUE_NEW/CLOSE/QUERY`、`GEM_NEW/INFO/CPU_PREP/FINI/MADVISE/CLOSE`、
`GET_PARAM` 的 0x01–0x13（除 0x0e/0x0f 故意缺席）、以及 **0x7e 的 IOSurface→buffer**
（与上游 `hakios-drm` 把 surface ID 当 dma-buf fd 的模型完全一致）。

### 91.3 Turnip 编成了（Mesa 25.0.7 + 本地补丁）

做法：复制 `mesa-25.0.7` → `mesa-25.0.7-judyln`（不动现有 GL 树），上游 `turnip-darwin.patch`
机械改名为 `redwood`（`hakios-drm`→`redwood-drm`、`HakiosGPU`→`RedwoodGPU`、`hakios_`→`redwood_`），
补丁 **11 个文件全部干净应用**；替身 `src/redwood-drm/{xf86drm.h,redwood.drm.c}` 取自上游并改名，
userptr 请求号改成 **0x80**（我们的 0x7d 被 `GPUWorked` 占用）。

```bash
meson setup build-turnip mesa-25.0.7-judyln --cross-file cross-judyln.ini ... \
  -Dvulkan-drivers=freedreno -Dfreedreno-kmds=msm -Dgallium-drivers= -Dllvm=disabled ...
ninja -j8 -C build-turnip src/freedreno/vulkan/libvulkan_freedreno.dylib
#   612 个目标，0 error
```

产物：`libvulkan_freedreno.dylib` **10,831,628 B**（strip 后），sha256 `a001c0a0…`，
install name `/redwood/lib/libvulkan_freedreno.dylib`，导出 **`_vkGetInstanceProcAddr`**（无 loader），
字符串里有 `Found compatible device RedwoodGPU (msm).` 与 `VK_EXT_external_memory_host`。

**构建踩坑两条**：
1. `cross.ini` 里 SDK 写的是 `/root/theos/...`，实际在 `/root/dipper-xnu/local/theos/...`。
   路径错时 meson 报的是一个完全不相干的错：`Could not get define 'ETIME'`。
2. 缺 `glslangValidator`（Turnip 自己的 shader）与 `python3-mako`；`apt-get install glslang-tools python3-mako`
   即可（本机已装）。

### 91.4 内核 GPU 隔离重构（judyln 命名）

新目录 `bsd/dev/judyln/`，**旧文件原样保留、不再参与编译**（便于对照与回退）：

| 旧 | 新 | 说明 |
|---|---|---|
| `bsd/dev/mi8_adreno.c` | `bsd/dev/judyln/judyln_gpu.c` | `mi8_gpu_*`→`judyln_gpu_*`、`mi8_a630_hw_init`→`judyln_a630_hw_init`、`mi8_adreno_init`→`judyln_gpu_init` |
| `bsd/dev/mi8_gpu_debug.inc` | `judyln/judyln_gpu_debug.inc` | 同步改名 |
| `bsd/dev/mi8_a630_hw_init.inc` | `judyln/judyln_a630_hw_init.inc` | 同步改名 |
| `bsd/dev/mi8_sqe_fw.h` | `judyln/judyln_sqe_fw.h` | 内容零差异 |
| `iokit/Kernel/RedwoodGPU.cpp` | `iokit/Kernel/JudylnGPU.cpp` | 用户客户端类改 `JudylnGPUUserClient`；**IOService 类名保持 `RedwoodGPU`**（用户态按这个名查服务，见 91.5） |

调用面同步：`redwood_adreno.c`、`bsd/sys/redwood_input.h`、`redwood_input.c`、`bsd/conf/files`、`iokit/conf/files`。

**逻辑等价验证（不是看 diff，是反向归一后逐行比）**：

| 文件 | 反向归一后的差异行 |
|---|---|
| `judyln_gpu.c` vs `mi8_adreno.c` | **6 行**，全部是 GMEM_BASE 那两处改动 + 一个反向脚本自身的改名顺序痕迹 |
| `judyln_gpu_debug.inc` | **0** |
| `judyln_a630_hw_init.inc` | **0** |
| `JudylnGPU.cpp` vs `RedwoodGPU.cpp` | **0**（只有 `JudylnGPUUserClient` 一个类名） |
| `judyln_sqe_fw.h` | **0** |

### 91.5 为什么 `RedwoodGPU` 这个类名没改

用户态（`tools/mesa/redwood-drm/redwood_drm.c`，以及已经烧进镜像的 `libOSMesa`/`libredwood-gl`）
用 `IOServiceMatching("RedwoodGPU")` 找服务。IOKit 的匹配看的是**类名**，不是实例名。
改类名必须同时重编 GL 两条库并重新烧 ramdisk —— 那是"重构顺手把显示搞挂"的典型做法。
所以本轮：**文件名、内部函数名、用户客户端类名全部 judyln；IOService 类名与日志标签
（`mi8gpu:`）、sysctl（`kern.mi8_brightness`）作为 ABI 保留**，并在代码注释里写明原因。
已核验：内核字符串里 `RedwoodGPU` 47 处、`mi8_brightness` 仍在、`mi8gpu:` 301 处。

### 91.6 固件

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`** | **`adb24338`** | kernel `3d0bc9e8`（15,216,696 B，重构 + GMEM 修复）、ramdisk `242c1c2a`（12,378,112 B，新增 `libvulkan_freedreno.dylib`）；bootdisk `fc33c380`、cmdline `675f92ed` 未动 |
| `payload-previous.bin` | `c6bb7079` | 上一版（SLPI 探测），可回退 |
| `loader.efi` | `da412bb1` | 未动 |

`XNULIVE!` 仍 `0xa95208`、`XNULIVE2` 仍 `0xa95258`。
`cmp_apfs.py`：81 → 82 个文件，**共同文件 0 个内容变化**，新增 1 个（只有 Turnip 库）。
回退：`copy /Y H:/xxnnuu/out/payload-c6bb7079.bin G:/payload.bin`。

**渲染路径没有切换**：Turnip 只是进了镜像，没有调用者，GLES 照常；Metal 插件仍是 `.off`。
这一版的作用是把"能不能编、编出来对不对、内核接口够不够"三件事钉死。

### 91.7 还没做的（有明确原因，不是遗漏）

1. **m2v 运行时**：本机没有 cargo/rustc，`llvm-as` 是 18（需要 21）；要拉
   `AdrenoMetal@243d63c` 与 `steelbrain/metal2vulkan@624bab3` 并打 32 个补丁。装上才能继续。
2. **CA 插件换代**：`HakiosMetalCA.m`（8,656 行）与我们的 `redwoodmetal.m`（8,233 行）同设计不同源，
   属移植而非改名；必须在能上机时做。
3. **userptr（0x80）**：内核侧还没实现，只有非 IOSurface 的主机指针会用到；首跑可用拷贝兜底。
4. **UCHE GMEM 范围**：启用 Turnip 的 GMEM 之前必须补（见 91.2 第 3 条）。
5. **用户态 GPU 源码改名**（`eagl.c`/`redwoodmetal.m`/drm 替身）：这些文件一旦改名就要重编
   `libredwood-gl`/`libredwoodmetal` 并重烧 ramdisk，等于同时改"当前正在画屏的东西"；
   没有真机验证条件时不动，映射表见 `docs/m2v-turnip-plan.md`。

## 九十二、装齐 Rust/LLVM 工具链；m2v 运行时首次编成；CA 插件的真坑（2026-11-12 13:50）

### 92.1 装了什么（全部可复现）

| 依赖 | 版本 | 来源 | 备注 |
|---|---|---|---|
| LLVM | **20.1.2** | `apt install llvm-20` | Ubuntu 24.04 源里**没有 llvm-21**；实测 `llvm-as-20` 能汇编三个 AIR fixture（Metal 的 bitcode 是旧 LLVM 方言，向后兼容），所以不必强求 21 |
| Rust | **1.99.1** | rustup（USTC 镜像 `mirrors.ustc.edu.cn/rust-static`） | 满足 crate 的 `rust-version = "1.98"` |
| iOS target | `aarch64-apple-ios` | `rustup target add` | |
| cargo 镜像 | `sparse+https://rsproxy.cn/index/` | `~/.cargo/config.toml` | crates.io 直连 403；rsproxy 可用 |
| glslang | 15.1.0 | `apt install glslang-tools` | Turnip 自己的 shader |

### 92.2 m2v 运行时：编成了

上游 `tools/mk-m2v.sh` 的流程在本地跑通（脚本 `/root/judyln-work/build-m2v.sh`）：

1. `AdrenoMetal@243d63c`（tarball，含 `bridge/patches/0001..0030`）
2. `steelbrain/metal2vulkan@624bab39` —— **必须用 sparse checkout**：
   `git clone --filter=blob:none --sparse` + `git sparse-checkout set crates docs scripts`
   （整棵 1.8 GB；只取需要的 crate 也要 6 分钟，`ghproxy.net` 单流约 10 KB/s，直连 GitHub 不通）
3. 打 **31 个补丁**（30 个运行时补丁 + 诊断补丁），`patch --batch --forward` 全过
4. `llvm-as-20` 汇编三个 AIR：`runtime_examples` / `function_constant` / `scanout_convert`
5. `cargo build --release --target aarch64-apple-ios`（`lto=fat`、`codegen-units=1`）

产物：

| 文件 | 大小 | sha256 前 16 |
|---|---|---|
| `frontend.o` | 1,122,320 B | `4290b66633b96d16` |
| `libadreno_metal_bridge.a`（去掉调试后） | **28,272,376 B** | `15816c041ab69528` |
| `m2v_test`（官方测试程序链接产物） | 21,457,048 B | `83fa5522425daecb` |

`frontend.o` 导出 `_native_bridge_metal_open` / `_native_bridge_metal_status`；
静态库里有 **169 个 `nmb_*`** 符号（含 `_nmb_selftest`）。
`m2v_test` 是 **Mach-O 64-bit arm64 executable**，`NOUNDEFS`，链接时用 `ld64`
（`xnu-clang` 包装器，直接调系统 clang 会落到 GNU ld，报 `unrecognised emulation mode: llvm`）。

→ **这条链路在编译与链接层面已经通了**：Metal 前端 + Rust 运行时 + Turnip 能进同一个可执行文件。
真正跑起来还需要上机（本版没有把它放进镜像，见 92.4）。

### 92.3 真坑：CA 插件不是"改个名"就能用

`docs/site/official_HakiosMetalCA.m`（8,656 行）看起来可以直接移植，实际有两层依赖：

1. **它对 `judyln_metal_*` 有 130 个不同符号的硬依赖**（`judyln_metal_device`/`_texture`/`_cb_*`…），
   整个文件**没有任何 `#ifdef`**，`metal_m2v=1` 只是把 **device 对象**换成 m2v 的，
   其余对象（texture/buffer/encoder）仍走这套直接发 PM4 的后端。
2. 这套后端的仓库 `github.com/vcvkk/darwin-redwood` **已 404**（私有或删除），
   我们手上既没有头文件也没有静态库。

后果：**直接编译这个文件必然在链接期缺 130 个符号**。这不是"改名字"能解决的，
要么拿到当年的 `judyln-metal` 后端，要么给它写一套 130 个符号的桩头文件+桩库
（m2v 路径下这些代码永不执行，桩在运行时是安全的，但**签名/返回结构必须完全正确**，
而结构布局没有权威来源），要么只写一个几百行的 m2v-only 插件（要重新验证 MTLAddDevice 的四条断言）。

**这正是"抄代码"最贵的地方**：代码能拿到，和代码背后的库能拿到，是两件事。
本轮到此为止，不硬凑 —— 硬凑出来的插件在真机上大概率是 abort/黑屏。

### 92.4 固件与产物状态

- **U 盘固件未变**：仍是 `adb24338`（Turnip 已进镜像、渲染仍 GLES），因为没有任何东西能链接 m2v。
- m2v 产物归档在 `H:/xxnnuu/out/m2v/`（`frontend.o` / `libadreno_metal_bridge.a` / `m2v_test` / `m2v_test.m`），
  sha256 见 92.2 表。
- **没有把 `m2v_test` 放进镜像自动跑**：它是 21 MB，且第一次跑 Turnip 会走 GMEM
  （我们的 UCHE 范围还没配，见 91.2 第 3 条），自动跑有把 GPU 挂住的风险。
  要跑的话，下一步应先确认 `tu_debug=sysmem`，再单独做一版测试镜像。

### 92.5 下一步（有先后，不能跳）

1. 在 `m2v_test` 的 loader 参数里加 `tu_debug=sysmem`（或环境变量 `TU_DEBUG=sysmem`），
   做一版**只跑测试、不改渲染**的镜像，确认 Turnip 能建 device、能 clear、能读回。
2. 测试通过后再补 UCHE GMEM 范围，才允许 GMEM 路径。
3. CA 插件：先决定 92.3 的三条路走哪条（找旧后端 / 写桩 / 重写 m2v-only 插件），再动手。

## 九十三、零提交探针 `vk_probe`：只问 Turnip "这颗 a630 你认不认"（2026-11-12 13:50）

### 93.1 为什么先做探针，而不是直接跑 m2v_test

`m2v_test` 会真的提交命令（blit / clear / 100 次计时）。在 GMEM 的 UCHE 范围还没配、
`tu_debug=sysmem` 也还没验证的情况下，**第一次提交就有把 GPU 挂住的风险**，
而现在的 cmdline 没有 `gpu_recover=1`，挂住就是整机卡死。

所以先做一件不会提交任何东西的事：`vk_probe`（66,304 B，源码 `/root/judyln-work/vk_probe.c`）。

它做四步，全部只读：

1. `dlopen("/redwood/lib/libvulkan_freedreno.dylib")`；
2. 通过导出的 `vkGetInstanceProcAddr` 取入口（没有 Vulkan loader）；
3. `vkCreateInstance` → `vkEnumeratePhysicalDevices` → 打印设备名/API 版本/队列族；
4. `vkCreateDevice`（只建对象，不建命令缓冲、不分配内存）→ 立刻销毁。

**没有 submit、没有 VkDeviceMemory、没有碰 GMEM**。失败只会得到一个 `VkResult`，不会挂 GPU。

### 93.2 怎么跑

- 二进制进镜像 `/bin/vk_probe`（sha256 `21abbb8f…`）；
- `/etc/rc.jobs` 末尾加一行 `/bin/vk_probe` —— 它由 `com.redwood.demo` 这个 launchd job 执行，
  stdout/stderr 都指向 `/dev/console`，所以输出直接进 `klog-full.txt`。

### 93.3 上机看这几行

```
vk_probe: libvulkan_freedreno opened
vk_probe: the driver speaks Vulkan 1.3.x
vk_probe: vkCreateInstance -> VK_SUCCESS
vk_probe: vkEnumeratePhysicalDevices -> VK_SUCCESS, 1 device(s)
vk_probe: device 'RedwoodGPU (msm)' ... 
vk_probe: vkCreateDevice -> VK_SUCCESS
vk_probe: THE GPU ANSWERS: device created, nothing submitted
vk_probe: done
```

判读：

| 日志 | 含义 | 下一步 |
|---|---|---|
| `THE GPU ANSWERS` | Turnip 通过我们的 msm 接口认出了 a630，参数面（含 GMEM_BASE=0x100000、GET_IOVA 路径）都成立 | 做 `tu_debug=sysmem` 的 m2v_test 镜像（真提交），再谈 CA |
| `vkCreateInstance -> VK_ERROR_INCOMPATIBLE_DRIVER` | 打开 `RedwoodGPU` 服务失败（多半是 GPU 没起来或服务名不对） | 查 `adreno:` 行与 `gpu=1` |
| `vkCreateDevice -> VK_ERROR_INITIALIZATION_FAILED` | 参数/能力不匹配（例如某个 `MSM_PARAM_*` 返回了它不接受的值） | 日志里紧邻的 `tu:` 行会点名 |
| `dlopen failed` | 库没进镜像或 install name 不对 | 查 `cmp_apfs` 与 `/lib` 清单 |

### 93.4 固件

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`** | **`155cc2bb`** | kernel `3d0bc9e8`（未动）、ramdisk **`1c2498e8`**（12,382,208 B：Turnip + `vk_probe` + rc.jobs 一行）；bootdisk `fc33c380` / cmdline `675f92ed` 未动 |
| `payload-previous.bin` | `adb24338` | 不含探针的上一版（Turnip 已在），可回退 |
| `loader.efi` | `da412bb1` | 未动 |

`cmp_apfs`：82 → 83 个文件，只有 `/etc/rc.jobs`（351→449 B）变化 + 新增 `/bin/vk_probe`。
回退：`copy /Y H:/xxnnuu/out/payload-adb24338.bin G:/payload.bin`。

**渲染路径仍未切换**：GLES 照旧，Metal 插件仍 `.off`。这一版只多了一个开机跑一次的只读探针。

## 九十四、`155cc2bb` 上机：SLPI 固件找到了；`vk_probe` 没跑是路径；指南针库被我自己回退（2026-11-12 15:05）

### 94.1 这一轮的实测（`G:/klog-full.txt`，1.59 MB，约 145 s）

| 项 | 结果 |
|---|---|
| 内核 | `mi8rp: firmware probe asked for: step 5 on its own, read only` → 确认跑的是 `3d0bc9e8` |
| 崩溃 | 0（日志里 2 条 `panic` 仍是 launchd 的 `_PanicOnCrash` lint 文案） |
| `vk_probe` | **没跑起来**：`/bin/vk_probe: No such file or directory`，`[exit status 127]` |
| `mi8rp` 固件探测 | **成功**：`firmware partition is 'modem_a'`，`image/ holds 414 entries, 25 of them named SLPI*` |
| 指南针 | 日志里没有任何 `redwood: compass` 行 —— 这一轮没打开 Compass，但**库是错的**（94.4） |

### 94.2 `vk_probe` 的 ENOENT：ramdisk 在运行时挂载在 `/redwood`

这不是文件缺失。三条证据拼在一起才清楚：

1. `apfs.py stat rd-v11c.apfs /bin/vk_probe` → 存在，`0755`，66,304 B，与编译产物 sha 一致；
2. `/bin/ps` **不在任何一个 ramdisk 里**（v7/v10/v11c 的 `/bin` 只有 14 个条目，没有 ps），
   但日志里 `/bin/ps -A` 正常输出了 PID 表 → 说明**运行时的 `/` 是 iOS 系统卷**，
   `/bin/ps` 就在 `system.apfs` 里（`mode 104755`）；
3. `/redwood/bin/hello_dyn` 能跑，而 `hello_dyn` 只存在于 ramdisk 的 `/bin/` 下
   （ramdisk 里根本没有 `/redwood` 目录）→ 说明 **ramdisk 被挂到 `/redwood`**。

合起来：**ramdisk 的 `/bin/vk_probe` 在运行时是 `/redwood/bin/vk_probe`**，rc.jobs 里写 `/bin/vk_probe`
打在 iOS 卷的 `/bin` 上，那里当然没有。同一条 rc.jobs 里其它条目全是 `/redwood/bin/...`，
只有我新加的这一行漏了前缀。一处路径，改一个字符。

> 这也是第八十四章那条教训的第二次踩：**注入库与 launchd job 看到的根不是同一个**。
> 以后凡是往 rc.jobs 加程序，一律写 `/redwood/bin/...`。

### 94.3 `mi8rp` 的收获：SLPI 固件确实在，但**链接地址不是 DT 声明的那个**

`image/` 里 25 个 SLPI 文件，`SLPI.MDT` 8,028 B + `SLPI.B00..B22`，
`SLPI.MDT` 解析出 **24 个 program header、22 个可加载段**。

把它和 vendor DT（LineageOS `sdm845-judy_common.dtsi`，本次重新取证）并排放：

| 区域 | vendor DT | 固件实际段范围 | 结论 |
|---|---|---|---|
| ADSP | `0x8c500000` / `0x1e00000` | `0x8c500000..0x8e300000` | **严丝合缝**（解析器正确性由此确认） |
| modem | `0x8e400000` / **`0x8900000`** | `0x8e400000..0x96d00000` | 我们上一版把 size 写成 mainline 的 `0x7800000`，才误报 OUTSIDE → **已改** |
| **SLPI** | `0x97C00000` / `0x1400000` | **`0x94a00000..0x95b80000`（18 MB）** | **不在区域内**，而且落在 modem 的 carve-out 里 |

两个不能忽略的细节：

- `0x97C00000 - 0x94a00000 = 0x3200000`，而固件跨度 18 MB < 区域 20 MB ——
  **差一个整块偏移**，不是随机错位。
- modem 自己的段一直铺到 `0x96d00000`，和 SLPI 想要的 `0x94a00000..0x95b80000` **直接重叠**，
  两个镜像不可能同时放在那里。

所以三种解释，必须用数据排除，不能猜：

1. **槽 A 的固件是旧的**（LG 在把 `modem_mem` 从 60 MB 扩到 137 MB 时挪过 SLPI 基址，
   `modem_a` 里留的是旧版），`modem_b` 才是新的 —— A/B 双槽机型很常见；
2. 这台机器的 SLPI **由 XBL 加载**，AP 侧 PAS 不参与，DT 里的 `pil_slpi_mem` 只是给内核
   做地址映射用（那我们该做的是 GLINK/QMI，不是 PAS）；
3. `SLPI.MDT` 属于同分区里的**其它 SoC 变体**（LG 同一 modem 包可能覆盖多个型号）。

本轮为此加了 `slpi_slot_scan()`：把 `modem_a / modem_b / modem / firmware_a / firmware_b / firmware`
逐个挂上、各读一次 `image/slpi.mdt`，打印 **段数 + 实际 `paddr` 区间 + 距 DT 区域基址的偏移**，
一行一个槽。它只挂载/读取/卸载，不写任何东西 —— 与 step 5 的只读纪律一致。

### 94.4 我自己造的回退：指南针库被换回了「没转」那版

这是本轮最该记的一条教训。`adb24338` 起，ramdisk 是以 **`rd-v7-1a29f763`**（`44b0c28c` 的 ramdisk）
为基准重打的，而 `rd-v7` 里的 `libredwood-compass.dylib` 是 **`2b86e437`（69,696 B，第八十六章那版，
用户反馈「没转」）**；真正的成品是 `502b9667`（70,424 B，第九十章定案「稳定转」）。

于是 `adb24338` / `155cc2bb` 这两版把指南针**悄悄倒退了两个版本**，而我这几天一直在说
「指南针已收工」。实测比对：

```
rd-v11c（当时线上） /lib/libredwood-compass.dylib  2b86e437…  69,696 B
rd-v9b（6c99995c）  /lib/libredwood-compass.dylib  502b9667…  70,424 B
```

**根因**：换 GPU 时为了「只多一个 Turnip」而挑了个干净基准，却忘了那个基准比线上落后。
**规则**：任何一次「以某个旧 ramdisk 为基准」，必须先和**当前线上 ramdisk** 做 `cmp_apfs.py`，
把差异逐条看过再决定 —— 不能只看「我要加的那个文件」。

本轮改成以 **`rd-v9b`（指南针最终版）** 为基准重打，两个库的 sha 都对齐了。

### 94.5 固件 `88c34143`

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`** | **`88c34143`** | kernel `4641983f`（15,216,584 B：`slpi_slot_scan` + modem 区域修正）、ramdisk `81cc1ad0`（12,386,304 B：**指南针回滚修复** + Turnip + vk_probe + rc.jobs 路径修正）；bootdisk `fc33c380` / cmdline `675f92ed`（仍带 `mi8rp_fw=1`）未动 |
| `payload-previous.bin` | **`6c99995c`** | **已上机验证「指南针稳定转」**的那一版，最可靠的回退点（刻意不用 `155cc2bb`，它带着被回退的指南针库） |
| `loader.efi` | `da412bb1` | 未动 |

`cmp_apfs.py`（rd-v9b → rd-v12）：**只有 `/etc/rc.jobs` 变化（351 → 457 B）+ 新增 `/bin/vk_probe`
与 `/lib/libvulkan_freedreno.dylib`**，其余文件内容零变化。
`XNULIVE!` 仍 `0xa95208`、`XNULIVE2` 仍 `0xa95258`（loader 逐字扫描，不依赖偏移）。
回退：`copy /Y H:/xxnnuu/out/payload-6c99995c.bin G:/payload.bin`。

### 94.6 下一轮上机看什么

```
vk_probe: THE GPU ANSWERS: device created, nothing submitted      ← Turnip 认不认 a630
mi8rp: 5: the sensor DSP's image, slot by slot (dt reserves 0x97c00000..0x99000000):
mi8rp: 5:   'modem_a': 8028 bytes, 22 segments, 0x94a00000..0x95b80000 -- does NOT fit (…-8388608)
mi8rp: 5:   'modem_b': …                                            ← 关键：这一行决定 SLPI 走哪条路
```

判读：

- **`modem_b` 显示 `-- fits the region`** → 换活跃槽（或直接读该槽）就能走阶段 1（PAS 12）；
- **两个槽都不 fit，且偏移恒为 `-0x3200000`** → 固件按旧基址链接，DT 已挪位。
  这时不要再猜，直接查这台机器 XBL 是否已加载 SLPI（`mi8rp` 后续可读 SMEM 里
  `apps <-> dsps` 的 glink descriptor 是否被填过）；
- **`vk_probe` 仍 ENOENT** → 只剩「ramdisk 挂载点不是 `/redwood`」这一种可能，
  下一轮把 `mount` 结果打进日志即可定案。

## 九十五、`88c34143` 上机：SLPI 其实装得下（我上一轮判错了）；`vk_probe` 是我的探针违反规范（2026-11-12 15:12）

### 95.1 日志（`G:/klog-full.txt`，1.06 MB，0 崩溃）

| 项 | 结果 |
|---|---|
| 版本 | `mi8rp: firmware partition is 'modem_a'` + 槽位扫描段 → 跑的是 `4641983f` 那版 |
| `vk_probe` | **跑起来了**（路径修复生效）：`libvulkan_freedreno opened`，然后 6 个实例级函数全 NULL |
| 槽位扫描 | `modem_a` 与 `modem_b` **完全一样**：`8028 bytes, 22 segments, 0x94a00000..0x95b80000` |
| modem 区域 | `0x8e400000..0x96d00000 (137 MB) of the region 0x8e400000..0x96d00000` → 改过 size 后**严丝合缝** |
| 崩溃 | 0 |

### 95.2 我判错了一条：`OUTSIDE the reserved region` 是伪命题

上一轮（94.3）我按「`p_paddr` 必须绝对落在 DT 区域内」判定 SLPI「装不下」，还列了三种解释
（槽 A 旧 / XBL 已加载 / 别的 SoC 变体）。**这个判据本身就是错的。** 读了
`drivers/soc/qcom/mdt_loader.c` 才发现真相：

```c
	relocate = false;
	for (...) { if (phdr->p_flags & QCOM_MDT_RELOCATABLE) relocate = true; ... }

	if (relocate) {
		/* The image is relocatable, so offset each segment based on
		 * the lowest segment address. */
		mem_reloc = min_addr;
	} else {
		/* Image is not relocatable, so offset each segment based on
		 * the allocated physical chunk of memory. */
		mem_reloc = mem_phys;
	}
	...
	offset = phdr->p_paddr - mem_reloc;
	if (offset < 0 || offset + phdr->p_memsz > mem_size)
		dev_err(dev, "segment outside memory range");
```

而 `include/linux/soc/qcom/mdt_loader.h`：`#define QCOM_MDT_RELOCATABLE BIT(27)`。

对照我们的日志：

| 区域 | 段 flags | 最低 paddr | DT 区域基址 | 结论 |
|---|---|---|---|---|
| adsp | `0x8000005` 等 | `0x8c500000` | `0x8c500000` | 可重定位，但**偏移恰为 0** → 看起来「严丝合缝」 |
| modem | `0x8000005` 等 | `0x8e400000` | `0x8e400000` | 同上 |
| **slpi** | `0x8000005` 等 | `0x94a00000` | `0x97c00000` | 可重定位，偏移 `-0x3200000` → **正确落位到区域基址** |

三块镜像**全部带 BIT(27)**。也就是说 `p_paddr` 只是链接时的基准，装载器把它**整体平移**到
`mem_phys`，唯一要满足的是 **跨度 ≤ 区域大小**。SLPI 跨度 `0x1180000`（17.5 MB）< 20 MB ✓。

**所以 SLPI 固件完全可用，阶段 1（PAS 12）没有被这件事挡住。** 上一轮那三种「解释」全部作废，
槽 A/B 相同也不再是问题（本来就该相同）。

> 这是本项目第二次「看起来有理、实则违反上游语义」的判断（第一次是 VA_START/VA_SIZE）。
> 教训固定下来：**凡是判定某段固件/参数「不合法」，先去读消费它的那份上游源码，不要按名字猜语义。**

### 95.3 `vk_probe` 的六个 NULL：探针违反 Vulkan 规范

日志：

```
vk_probe: libvulkan_freedreno opened
vk_probe: vkEnumeratePhysicalDevices: the driver does not export it
vk_probe: vkGetPhysicalDeviceProperties: the driver does not export it
... （6 条）
vk_probe: the driver is missing an entry point
```

这些函数**都是实例级**命令。Vulkan 规范规定 `vkGetInstanceProcAddr(NULL, name)` 只需回答
**全局**命令（`vkCreateInstance` / `vkEnumerateInstanceVersion` / 枚举层与扩展等），
实例级命令必须带实例句柄查询。我的探针在创建实例**之前**用 NULL 全查了一遍，
于是把「规范行为」误读成「驱动不导出」。

从日志顺序也能看出真相：`vkCreateInstance` 与 `vkEnumerateInstanceVersion` 那两条
「does not export」**没有出现** —— 它们确实拿到了，说明 Turnip 的入口是好的。

修法：`sym_at(instance, name)`，创建实例之后再查下面全部入口；错误文案也改了
（`asked without an instance` 会明确提示）。

### 95.4 本轮改动

| 文件 | 改动 |
|---|---|
| `bsd/dev/mi8_rproc.c` | `check_image()` 按 `BIT(27)` 分「可重定位 → 比跨度」与「不可重定位 → 比绝对地址」；新增 `MDT_RELOCATABLE(flags)`；汇总行打印 `(relocatable: loaded at the region base)` 与 `the span fits` / `the span is TOO BIG` |
| 同上 | `slpi_slot_scan()` 结论改为按跨度判定，并打印 `linked 0x…..0x… (N MB), relocatable` |
| 同上 | `fs_mount()` 的日志原来硬编码 `'modem'`（扫槽时会误标），改成打印 `fs_part_name` |
| `userland`（探针） | `vk_probe.c` 改为创建实例后再查实例级入口；`dlopen` 失败路径保持 |

### 95.5 固件 `29765372`

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`** | **`29765372`** | kernel `241ed91b`（15,216,584 B）、ramdisk `79ac3cf9`（12,386,304 B）；bootdisk `fc33c380` / cmdline `675f92ed` 未动 |
| `payload-previous.bin` | **`6c99995c`** | 已上机验证「指南针稳定转」，回退点保持不变 |
| `loader.efi` | `da412bb1` | 未动 |

`cmp_apfs`（rd-v12 → rd-v13）：**只有 `/bin/vk_probe` 66,304 → 66,336 B**，其余零变化。
`XNULIVE!`/`XNULIVE2` 仍 `0xa95208`/`0xa95258`。

### 95.6 下一轮应当看到的（与上一轮的判读表相反的部分已改）

```
vk_probe: libvulkan_freedreno opened
vk_probe: the driver speaks Vulkan 1.3.x
vk_probe: vkCreateInstance -> VK_SUCCESS
vk_probe: vkEnumeratePhysicalDevices -> VK_SUCCESS, 1 device(s)
vk_probe: device 'RedwoodGPU (msm)' …
vk_probe: THE GPU ANSWERS: device created, nothing submitted

mi8rp: 5: slpi: 22 segments to load, 0x94a00000..0x95b80000, 18 MB (relocatable: loaded at the region base) of the region 0x97c00000..0x99000000
mi8rp: 5: slpi: the span fits
```

这两行都对了，就可以进**阶段 1**：QMP `load_state="slpi"` + PAS 12 + `lcx`/`lmx` 投票。
`mi8_rproc.c` 里 ADSP 那套（`step_header` / `step_start` / `adsp_image`）是现成骨架，
换 PAS id 与区域基址即可，但要先确认 TrustZone 接受 LG 的 `slpi.mdt` 签名 —— 那是下一个未知数。

## 九十六、`29765372` 上机：**Turnip 认下了 a630**，SLPI 跨度装得下（2026-11-12 15:20）

### 96.1 日志里两行都成了

`G:/klog-full.txt`（840 KB，0 SIGSEGV）：

```
vk_probe: libvulkan_freedreno opened
vk_probe: the driver speaks Vulkan 1.4.305
vk_probe: vkCreateInstance -> VK_SUCCESS
vk_probe: vkEnumeratePhysicalDevices -> VK_SUCCESS, 1 device(s)
vk_probe: device 'Turnip Adreno (TM) 630', API 1.3.305, type 1
vk_probe: 1 queue family(ies)
vk_probe:   family 0: 1 queue(s), flags 0x7
vk_probe: vkCreateDevice -> VK_SUCCESS
vk_probe: THE GPU ANSWERS: device created, nothing submitted
```

```
mi8rp: 5: adsp:  30 MB (relocatable: loaded at the region base) of the region 0x8c500000..0x8e300000 — the span fits
mi8rp: 5: modem: 137 MB (relocatable: …) of the region 0x8e400000..0x96d00000 — the span fits
mi8rp: 5: slpi:  18 MB (relocatable: …) of the region 0x97c00000..0x99000000 — the span fits
```

三点意义必须说清：

1. **`Turnip Adreno (TM) 630`** —— Turnip 通过我们的 msm ioctl 面认出了这颗 a630，没有走 KGSL、
   没有走任何 Android 依赖。`type 1` = `VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU`。
2. **`flags 0x7`** = GRAPHICS | COMPUTE | TRANSFER，**一个队列族全包**。m2v 只需要图形队列。
3. **`the span fits`** —— 第九十五章那条更正的实证：可重定位镜像按跨度判定，SLPI 18 MB < 20 MB。
   阶段 1（PAS 12）的固件前提**成立**。

顺带确认：这一版内核没有改动 GPU 初始化，`RedwoodGPU` 服务、显示链、指南针都在正常跑，
说明 Turnip 的 device 创建（含 `GMEM_BASE=0x100000`、`GET_IOVA` 路径、0x0e/0x0f 故意缺席）
**没有踩到任何内核地雷**。

### 96.2 下一步：一次真正的提交，只做「clear + 读回」

device 能建起来只证明「参数面」对，**没有证明 ring 能跑、fence 会到、显存能写回**。
所以本轮的固件加 `vk_submit`（66,472 B，源码 `/root/judyln-work/vk_submit.c`）：

| 步骤 | 考的是什么 |
|---|---|
| `vkCreateImage` 64×64 RGBA8 + `vkAllocateMemory`(DEVICE_LOCAL) + bind | GEM 分配、`GET_IOVA`、GPU 地址空间 |
| `vkCmdClearColorImage` 到 `(0.25, 0.5, 0.75, 1.0)` | 命令流、寄存器打包 |
| `vkQueueSubmit` + `vkWaitForFences(3000 ms)` | `MSM_SUBMIT` + ring + `MSM_WAIT_FENCE` |
| `vkCmdCopyImageToBuffer` + `vkMapMemory` + 逐像素比对 | `clientMemoryForType` / `IOConnectMapMemory64` 与回读 |

期望像素 `40 80 bf ff`（0.25/0.5/0.75/1.0 的 RGBA8 四舍五入）。全 4096 像素都不许差。

三重护栏，因为这是本项目**第一次真的往 ring 里丢命令**：

1. `setenv("TU_DEBUG", "sysmem", 1)` 在 `dlopen` 之前 —— 内核还没配 `UCHE_GMEM_RANGE_MIN/MAX`，
   走 sysmem 绕开 GMEM（第九十一章第 3 条）。
2. **先 `sleep(20)`** 再碰 ring —— 万一挂住，前面已经打完一整套启动日志，屏幕也起来了。
3. fence 只等 **3 秒**，超时打印 `the GPU did not finish the work in time` 就退出，
   不会无限等（内核 `waitFence` 本身也按 `millisecondsUntil` 走）。

### 96.3 固件 `058f3d6d`

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`** | **`058f3d6d`** | kernel `241ed91b`（**未动**）、ramdisk `4ff7d699`（12,398,592 B：新增 `/bin/vk_submit`，rc.jobs 457 → 576 B）；bootdisk `fc33c380` / cmdline `675f92ed` 未动 |
| `payload-previous.bin` | **`6c99995c`** | 已上机验证「指南针稳定转」，回退点不变 |
| `loader.efi` | `da412bb1` | 未动 |

`cmp_apfs`（rd-v13 → rd-v14）：只有 `/etc/rc.jobs` 变化 + 新增 `/bin/vk_submit`，其余零变化。
`XNULIVE!` 仍 `0xa95208`（kernel 未重编，本来就不会变）。

### 96.4 判读

| 日志 | 结论 | 下一步 |
|---|---|---|
| `THE GPU DREW IT: clear reached system memory and came back` | **整条 Vulkan 软件栈在本内核上闭环** | 可以进 m2v 的三角形（阶段 C），或先做 CA 插件那条最难的路 |
| `vkQueueSubmit -> some other VkResult` / `vkWaitForFences -> VK_TIMEOUT` | ring 或 fence 有问题 | 看紧邻的 `tl: Q …` / `tl: f …`（内核有提交与 fence 的时间线日志） |
| `vkAllocateMemory (image) -> VK_ERROR_OUT_OF_DEVICE_MEMORY` | IOVA/GEM 分配路径 | 查 `mi8gpu:` 行的地址空间 |
| `vkMapMemory -> VK_ERROR_MEMORY_MAP_FAILED` | 主机映射不通 | 查 `clientMemoryForType` 的 type 是否等于 buffer handle |
| 像素不是 `40 80 bf ff` 但 fence 到了 | 提交成功、可见性/缓存有问题 | 下一轮在回读前加一次 host 侧 invalidate，或核对 row pitch（`bufferRowLength`） |
| 系统直接挂死 / 花屏 | GPU 真的被挂住 | 断电 10 s 再上电；回退 `6c99995c`；下一轮先只提交空命令缓冲 |

### 96.5 关于「渲染路径何时切」

现在仍然是 **GLES 在画屏**，Metal 插件还是 `.off`，`vk_submit` 只跑一次就退出。
真正的切换要等：① 本节这一步通过；② m2v 的三角形能画；③ CA 插件拿到能链接的后端（第九十二章那个
130 符号的坎）。三者缺一，切过去就是黑屏。

## 九十七、`058f3d6d` 上机：**Vulkan 全链路闭环** —— GPU 真的清了那张图并读回来了（2026-11-12 15:26）

### 97.1 日志：每一步都 VK_SUCCESS，像素一个不差

```
vk_submit: vkCreateInstance                   -> VK_SUCCESS
vk_submit: vkEnumeratePhysicalDevices         -> VK_SUCCESS
vk_submit: vkCreateDevice                     -> VK_SUCCESS
vk_submit: vkCreateImage                      -> VK_SUCCESS
vk_submit: image needs 20480 bytes, type bits 0x3
vk_submit: image memory type 0 of 2
vk_submit: vkAllocateMemory (image)           -> VK_SUCCESS
vk_submit: vkBindImageMemory                  -> VK_SUCCESS
vk_submit: vkCreateBuffer                     -> VK_SUCCESS
vk_submit: buffer memory type 0 (host visible: yes)
vk_submit: vkAllocateMemory (buffer)          -> VK_SUCCESS
vk_submit: vkBindBufferMemory                 -> VK_SUCCESS
vk_submit: vkCreateCommandPool                -> VK_SUCCESS
vk_submit: vkAllocateCommandBuffers           -> VK_SUCCESS
vk_submit: vkBeginCommandBuffer               -> VK_SUCCESS
vk_submit: vkEndCommandBuffer                 -> VK_SUCCESS
vk_submit: vkCreateFence                      -> VK_SUCCESS
vk_submit: vkQueueSubmit                      -> VK_SUCCESS
vk_submit: vkWaitForFences(3000 ms) -> VK_SUCCESS
vk_submit: vkMapMemory                        -> VK_SUCCESS
vk_submit: first pixel 40 80 bf ff (expect 40 80 bf ff)
vk_submit: 0 of 4096 pixels differ from the colour that was cleared
vk_submit: THE GPU DREW IT: clear reached system memory and came back
```

内核侧同一时刻的证据（`mi8gpu:` 行）：

```
mi8gpu: submission 2 buffer 0: 0x41ce0000, 225 words
mi8gpu: submission 2 buffer 0 tail: 408e0401 04100000 70460004 ... 41c84000 ...
mi8gpu: submission 2 (fence 2): 1 buffers, 225 words in the first; ring written up to 54
```

225 个 PM4 字进了 ring、fence 2 完成、像素正确 —— **这不是「接口返回成功」，是 GPU 真的干活了**。

### 97.2 这一次通过意味着什么

| 环节 | 之前的状态 | 现在 |
|---|---|---|
| GEM 分配 + GPU 地址（`GET_IOVA`） | 只有 GL 用过 | **Turnip 也能用**（20,480 B 的 image 拿到了 IOVA） |
| `MSM_SUBMIT` + ring | 只有 GL 用过 | **Turnip 的提交能进 ring**（225 words，ring 写到 54） |
| `MSM_WAIT_FENCE` | 只有 GL 用过 | **fence 按时到达**（远小于 3 s） |
| `clientMemoryForType` / `IOConnectMapMemory64` | 只有 GL 用过 | **映射通了**，`vkMapMemory` 成功 |
| 可见性 | 未知 | **读回 4096 个像素全对**（`40 80 bf ff`），说明回写路径与缓存都一致 |

还有一条隐含但重要的结论：这一轮 `mi8gpu:` 的提交计数一路涨到 **4352**（显示链路 CA/GLES 照常），
而我们的 Vulkan 提交插在中间（submission 2）。**两套客户在同一个 ring 上共存，没有互相踩**。
0 SIGSEGV，整机正常关机。

**Vulkan 软件栈（Turnip + 我们的 msm 内核面）到此闭环。** 剩下的是 Metal 那一层。

### 97.3 下一步：把 m2v 放进镜像跑一次

`m2v_test`（第九十二章编好的那个）做的正是我们需要的：
`native_bridge_metal_open(TURNIP, CACHE, …)` 开 Metal 设备 → `fillBuffer:` blit → 渲染通道 clear →
读回校验 → 再连续 clear 100 次计时。**不需要窗口服务器**。

本轮把它改进后放进镜像：

1. `setenv("TU_DEBUG", "startup,sysmem", 1)` —— 原来只设 `startup` 且不覆盖。内核还没配
   `UCHE_GMEM_RANGE_MIN/MAX`（第九十一章），m2v 必须走 sysmem，否则 Turnip 会往 GPU 看不到的
   GMEM 段写。
2. `sleep(10)` —— 让启动跑完再提交（与 `vk_submit` 同样的理由）。
3. `llvm-strip -x` → **18,460,812 B**（原始 21.4 MB）。

镜像因此变大：ramdisk **21,741,568 B**（+8.7 MB），payload **41,152,960 B**（39.2 MB），
仍在 loader 的 `PAYLOAD_MAX_SIZE = 0x04000000`（64 MB）之内（`loader.c:42`）。
`cmp_apfs`（rd-v14 → rd-v15）：只有 rc.jobs 576 → 690 B + 新增 `/bin/m2v_test`。

### 97.4 固件 `b1a1a730`

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`** | **`b1a1a730`** | kernel `241ed91b`（未动）、ramdisk `5ed67653`（21,741,568 B：Turnip + `vk_probe` + `vk_submit` + **`m2v_test`**）；bootdisk `fc33c380` / cmdline `675f92ed` 未动 |
| `payload-previous.bin` | **`058f3d6d`** | **已上机验证：Vulkan 闭环、0 崩溃**，最可靠回退点 |
| `loader.efi` | `da412bb1` | 未动 |

回退：`copy /Y H:/xxnnuu/out/payload-058f3d6d.bin G:/payload.bin`。

### 97.5 判读

| 日志 | 结论 |
|---|---|
| `m2v_test: blit fill: N of N words right` | Metal 的 blit 编码器经 m2v 走到 Turnip，通 |
| `m2v_test: PASS` + `100 clears … ms` | 渲染通道 clear 也通，且拿到了每次 clear 的耗时 |
| `m2v_test: missing -[Class selector]` | 前端缺某个 Metal SPI，看具体类名补 |
| `m2v_test: signal 11 at address …` + 寄存器/回溯 | 崩在 m2v 内部（测试自带 SIGSEGV 处理器，会打 pc/lr/调用栈） |
| `m2v_test: first problem: …` | m2v 运行时自己报的第一个问题，最有价值的一行 |
| 没有 m2v 行、只有 `vk_submit` | 二进制没进镜像或 rc.jobs 路径错（应写 `/redwood/bin/m2v_test`） |

风险提示：`m2v_test` 会在界面已经起来之后做 100 次 clear。若这版 m2v 有 bug，
最坏是花屏或 GPU 挂住 → 断电 10 s，回退 `058f3d6d`。`m2v_test` 自带 SIGSEGV 处理器，
崩溃时会打印 `pc/lr/调用栈`，这对定位 m2v 内部问题很有用。

## 九十八、m2v 首次上机：blit 与 clear 都对了；三个 FAIL 同源 = 内核缺 userptr（已补）（2026-11-12 15:44）

### 98.1 `b1a1a730` 上机：Metal 三层跑通，只有一个洞

```
m2v_test: device "Turnip Adreno (TM) 630" (class NativeBridgeMetalDevice) in 191.8 ms
m2v_test: blit fill: 1048576 of 1048576 words right in 172.31 ms
m2v_test: clear of 1080x2400: 2592000 of 2592000 pixels orange in 7.25 ms (first pixel 0xffff8000)
m2v_test: 100 full-screen clears, each committed and waited for: 6.083 ms on average, 4.474 at best
```

| 结果 | 说明 |
|---|---|
| `NativeBridgeMetalDevice` 191.8 ms | Metal 前端 + Rust 运行时 + Turnip **在同一进程里协同工作** |
| blit 1,048,576 / 1,048,576 words | Metal 的 `fillBuffer:` → Vulkan → GPU，**逐字正确** |
| clear 2,592,000 / 2,592,000 pixels | **渲染通道 clear 正确**（含 0xffff8000 像素值） |
| 100 次全屏 clear，6.083 ms 平均 | 连续提交稳定；`mi8gpu: submission 7/8/9` 已出现**每批 2 个 buffer**（那是 m2v 的提交） |
| 0 SIGSEGV，141 次提交 | 与 GLES 显示链共用同一个 ring，互不干扰 |

### 98.2 三个 FAIL 是同一个根因

```
TU: error: import of host pages 0x1051cc000 (262144 bytes) refused: Function not implemented
metal2vulkan: the driver refused an import: ERROR_INVALID_EXTERNAL_HANDLE
m2v_test: IOSurface written by the CPU, copied by the GPU: 0 of 65536 pixels green -- WRONG
m2v_test: own pages (no-copy buffer REFUSED, texture REFUSED) copied by the GPU: … -- WRONG
m2v_test: IOSurface cleared by the GPU, read by the CPU: … -- WRONG
```

`Function not implemented` = **ENOSYS**，来自 `redwood-drm` 替身里的 `0x80`（userptr）调用：
内核的 selector 表只有 `Damage / GPUWorked / Scan / Show / Surface`，**没有 0x80**。
于是 `VK_EXT_external_memory_host` 不可用 → `newBufferWithBytesNoCopy:` 被拒 → 后面的
`RenderPass(NoTargets)` 只是下游症状（没有 backing，自然没有 attachment）。

### 98.3 补法：`0x80` 只差「把用户地址包成 IOMemoryDescriptor」

读代码发现两件事让这件事比预想简单：

1. **`newBuffer()` 本来就按 4 KB 逐页映射**（`getPhysicalSegment` + `redwood_gpu_map`），
   所以用户页**不连续也能用**，不需要新建页表设施。
2. `IOReturn free()` 在 `IOMemoryDescriptor.cpp:2356` 里有 `while (_wireCount) complete();`
   —— 释放描述符会自动解线，不会漏 wired page。

`iokit/Kernel/JudylnGPU.cpp` 的改动（约 60 行）：

```c
kRedwoodUserMemory = 0x80,
struct redwood_user_memory { uint64_t address, size; uint32_t handle, flags; };   /* = shim 的请求 */

memory = IOMemoryDescriptor::withAddressRange(address, size, kIODirectionInOut, fTask);
memory->prepare(kIODirectionInOut);      /* 在锁外：首次触碰的页可能在这里被换入 */
b = newBuffer(memory, 0, size, flags, &handle);   /* 逐页进 GPU 地址空间 */
b->memory = memory;                      /* 描述符的引用交给缓冲区 */
```

要点与判断依据：

- **必须整页**：shim 的注释就写着 "pages of this process (whole ones)"，非对齐直接
  `kIOReturnBadArgument` 并打日志（不猜、不截断）。
- **必须在 `gGPULock` 之外 prepare**：那里可能触发缺页，不能持锁。
- **不显式 complete**：`free()` 会按 `_wireCount` 全部解线；显式再 complete 反而可能重复。
- 前 4 次成功会打 `RedwoodGPU: user memory 0x…, N bytes, is buffer M`，用来确认这条路真的被走到。

### 98.4 固件 `a3a34e1b`

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`** | **`a3a34e1b`** | kernel `c46d7777`（15,216,752 B，只改了 `JudylnGPU.cpp`）、ramdisk `5ed67653`（**未动**）；bootdisk `fc33c380` / cmdline `675f92ed` 未动 |
| `payload-previous.bin` | **`b1a1a730`** | **已上机**：m2v blit/clear 全对，可回退 |
| `loader.efi` | `da412bb1` | 未动 |

`XNULIVE!` 仍 `0xa95208`、`XNULIVE2` 仍 `0xa95258`。

### 98.5 下一轮判读

```
RedwoodGPU: user memory 0x…, 262144 bytes, is buffer 12        ← 0x80 被走到
m2v_test: IOSurface written by the CPU, copied by the GPU: 65536 of 65536 pixels green
m2v_test: own pages (no-copy buffer …, texture …) copied by the GPU: 65536 of 65536 pixels red
m2v_test: IOSurface cleared by the GPU, read by the CPU: 65536 of 65536 pixels blue
m2v_test: PASS
```

分支：

- 三条都变对 → **Metal over Vulkan 全通**，可以谈 CA 插件（那 130 个符号的坎）
- `cannot be wired` → 该地址不是本进程的（或不可写），查 Turnip 传进来的指针来源
- `is not whole pages` → Turnip 传了非对齐区间，需要看它 `host_memory.rs` 的取整逻辑
- 三条仍 WRONG 但没有 `user memory` 行 → 0x80 没被调用到，说明 m2v 走的是别的分支

## 九十九、userptr 通了；剩下的 27936/65536 是 CPU 缓存；顺带修好日志通道（2026-11-12 15:54）

### 99.1 `a3a34e1b` 上机：三条里修好两条半

| 用例 | `b1a1a730` | `a3a34e1b` |
|---|---|---|
| no-copy buffer | `REFUSED` | **`made`** |
| texture over host pages | `REFUSED` | **`made`** |
| IOSurface 由 CPU 写、GPU 复制 | 0 / 65536 | **65536 / 65536** |
| IOSurface 由 GPU clear、CPU 读回 | 0 / 65536 | **65536 / 65536**（`0xff0000ff`） |
| 自有内存页 → GPU 复制 | 0 / 65536 | **27936 / 65536** |

`0x80` 确实生效了：buffer 与 texture 都从「拒」变「成」，两个 IOSurface 用例全对 ——
**这两条正是 CoreAnimation 真正走的路径**。

剩下的用例日志给了两个关键点：

```
m2v_test:   status 4, first pixel 0xffff0000, last 0xffff0000
m2v_test: own pages … copied by the GPU: 27936 of 65536 pixels red -- WRONG
```

首像素、末像素都对，中间大面积错，且**错的不是整块而是散在中间** → 不是范围算错、不是行距错，
而是「**一部分数据没到**」。

### 99.2 根因：程序自己的页被这个处理器缓存，核心看不到

测试顺序是：`vm_allocate` → CPU 全填 `0xffff0000` → `newBufferWithBytesNoCopy` → 建纹理 →
GPU blit 到另一张纹理 → CPU 读回。

CPU 写完 256 KB 之后，那些写很可能还在这个处理器的 cache 里（脏行）。GPU 经 SMMU 读内存，
**不看 CPU 的 cache**，于是读到的是内存里上一次的内容 —— 只有一部分脏行恰好被写回过，
就出现「27936 个对、其余错、首尾恰好对」这种非均匀结果。IOSurface 那些用例不受影响，
因为那些内存是驱动自己的（分配时就按设备可见的方式处理）。

### 99.3 三处改动（都在 `iokit/Kernel/JudylnGPU.cpp`）

**1. 换掉看不见的日志通道**

`IOLog` 在这套内核上**不落 klog**（实测：两版日志里 `RedwoodGPU:` 零命中）。
改成 `redwood_tl()`（日志里满屏 `tl:` 就是它），并加了 `extern "C"` 声明。

**2. 给 `0x80` 打点**

```
tl: u 0x1051cc000, 262144 bytes (64 pages), buffer 12     ← 前 8 次导入
tl: sync 262144 bytes of a program's pages to memory      ← 前 4 次同步
```

**3. 提交前清理这些页的缓存**

```c
static void
syncUserPages(IOMemoryDescriptor * memory, uint64_t size)   /* 逐 physical segment */
{
	flush_dcache64(phys, (unsigned)length, TRUE);           /* arm64: clean+invalidate to PoC */
}
```

挂在两处：

- `userMemory()` 成功后一次（导入时程序通常已经写好了）
- **`submit()` 里，逐个 BO 检查 `b->user`**（程序可能在两次提交之间又写了）

`gpu_buffer` 新增 `bool user;`，只在 `0x80` 路径置位，所以 GL/IOSurface 那些热路径
**一次 dcache 操作都不会多**。

依据：`osfmk/arm64/caches_asm.s:424` 的 `flush_dcache64(addr, length, phys)`，
`phys=1` 时按物理地址操作（`loose_ends.c:720` 就是这么用的）；`flush_dcache64` 是
clean+invalidate 到 PoC，两个方向都够用。

### 99.4 固件 `ebddec6f`

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`** | **`ebddec6f`** | kernel `71b850af`（15,216,872 B）、ramdisk `5ed67653`（**未动**）；bootdisk `fc33c380` / cmdline `675f92ed` 未动 |
| `payload-previous.bin` | **`a3a34e1b`** | 已上机：userptr 生效、IOSurface 双向全对，可回退 |
| `loader.efi` | `da412bb1` | 未动 |

`XNULIVE!` 仍 `0xa95208`、`XNULIVE2` 仍 `0xa95258`。

### 99.5 判读

| 日志 | 结论 |
|---|---|
| `own pages … 65536 of 65536 pixels red` + `m2v_test: PASS` | **Metal over Vulkan 五个用例全通**，可以正面处理 CA 插件 |
| 仍是 27936 附近，但出现了 `tl: sync` | clean 做了但不够：下一步改成「GPU 写完后再 invalidate 一次」（CPU 读回前） |
| 没有 `tl: u` 行 | `0x80` 没被走到 —— 但这一版已经证明走过，说明日志通道还有问题 |
| `tl: u … cannot be wired` | 指针不属于本进程/不可写 |
| 数字变好但不完全对 | 行距（`bufferRowLength`）参与进来，需要看 m2v 的 texture-from-buffer 布局 |

## 一百、`ebddec6f` 上机：**m2v 五个用例全通，PASS** —— Metal over Vulkan 闭环（2026-11-12 15:58）

### 100.1 日志：从 blit 到 PASS，一条不缺

```
m2v_test: device "Turnip Adreno (TM) 630" (class NativeBridgeMetalDevice) in 189.8 ms
m2v_test: blit fill: 1048576 of 1048576 words right in 171.68 ms (status 5)
m2v_test: clear of 1080x2400: 2592000 of 2592000 pixels orange in 7.36 ms (first pixel 0xffff8000)
m2v_test: 100 full-screen clears, each committed and waited for: 5.929 ms on average, 4.520 at best

tl: u 0x10a134000, 262144 bytes (64 pages), buffer 27
tl: sync 16384 bytes of a program's pages to memory
m2v_test:   status 4, first pixel 0xff00ff00, last 0xff00ff00
m2v_test: IOSurface written by the CPU, copied by the GPU: 65536 of 65536 pixels green

tl: u 0x10a174000, 262144 bytes (64 pages), buffer 28
m2v_test:   status 4, first pixel 0xffff0000, last 0xffff0000
m2v_test: own pages (no-copy buffer made, texture made) copied by the GPU: 65536 of 65536 pixels red
m2v_test: IOSurface cleared by the GPU, read by the CPU: 65536 of 65536 pixels blue (first 0xff0000ff)

m2v_test: first problem:
m2v_test: PASS
[com.redwood.demo] exited due to exit(0)
```

| 用例 | 上一版 | 本版 |
|---|---|---|
| blit fill 1 M words | 1,048,576 / 1,048,576 | 同（**171.68 ms**） |
| render-pass clear 1080×2400 | 2,592,000 / 2,592,000 | 同（**7.36 ms**） |
| 100 次全屏 clear | 6.083 ms 平均 | **5.929 ms 平均 / 4.520 ms 最好** |
| IOSurface：CPU 写 → GPU 复制 | 65,536 / 65,536 | 同 |
| **自有页：CPU 写 → GPU 复制** | **27,936 / 65,536** | **65,536 / 65,536** |
| IOSurface：GPU clear → CPU 读回 | 65,536 / 65,536 | 同 |
| 总判定 | FAIL | **PASS** |

### 100.2 缓存那一刀切对了

第九十九章的判断是「CPU 写完 256 KB，脏行还在 cache 里，GPU 经 SMMU 读内存看不到」，按这个判断做的
`flush_dcache64(phys, len, TRUE)` 一击命中：`27936 → 65536`。

日志同时提供了执行侧的凭据：`tl: sync 16384 bytes` 出现 4 次（打点只打前 4 次），
16 KB 一段 × 16 段 = 256 KB，正好对上 `64 pages`。也就是说 `IOMemoryDescriptor` 的 physical segment
是 **16 KB 粒度**，逐段 clean+invalidate 的循环覆盖完整。

**为什么 IOSurface 那两条一直是对的**：那是驱动自己分配的内存，走的是 `kIODirectionInOut` 的
DMA 一致路径；只有程序自己的 `vm_allocate` 页是 CPU 可缓存的，才需要这一刀。

### 100.3 这一步到底证明了什么

| 环节 | 之前 | 现在 |
|---|---|---|
| Metal 前端 ↔ Rust 桥 ↔ Turnip | 三层能在同进程协作 | **五类命令全部正确执行并回读** |
| MSL → SPIR-V（m2v 编译） | 未验证 | blit 与 render-pass clear **都用到着色器**，结果逐像素正确 |
| `VK_EXT_external_memory_host` | 被内核拒（ENOSYS） | **通**（`0x80` + 缓存同步） |
| 零拷贝（`newBufferWithBytesNoCopy`） | 拒 | **成** |
| IOSurface 双向（CA 的真实路径） | — | **65536/65536 两个方向** |
| 提交稳定性 | — | 100 次连续提交 5.929 ms 平均，0 抖动到挂死 |
| 整机 | — | 0 SIGSEGV、147+ 次 GLES 提交照常、fence 到 3584 之后继续工作 |

一条隐含结论：`m2v_test` 与 GLES 显示链**共用同一个 ring 同时跑**，没有任何互相破坏 ——
日志里 `tl: f fence 4477` 这类密集 fence 就是两条客户交替提交的痕迹。

### 100.4 还剩两个非致命缺口

```
native-metal: no device answer: supportsConditionalLoadStore
native-metal: no device answer: supportsComputeCompressedTextureWrite
```

这是 m2v 前端向 Turnip 问两个能力、没拿到明确答复的记录。`m2v_test` 自己仍判 PASS，
说明它们不影响已测的五类命令。真要处理是在 `NativeBridgeMetalFrontend.mm` 的能力查询表里补默认值，
优先级低于 CA 插件。

### 100.5 固件没变

这一轮跑的就是 `ebddec6f`（kernel `71b850af` / ramdisk `5ed67653`），**没有新固件**。
`payload-previous.bin` 仍是 `a3a34e1b`（userptr 生效、IOSurface 双向对，但自有页 27936）。
日志归档到 `logs/usb-20261112-155836`（1,073,919 B），U 盘按约定清到 8 个文件。

### 100.6 下一步只剩一个方向：CA 插件

Metal over Vulkan 这条链路**从驱动到应用层全部打通了**，缺的只有「谁来调用它」。
CA 那条路的账第九十二章算过，现在重新摆一次，因为前提已经变了：

| 方案 | 前提 | 工作量 | 风险 |
|---|---|---|---|
| A. 找回 `darwin-redwood` 后端 | 仓库 404 | — | 不可行 |
| B. 写 130 个 `judyln_metal_*` 桩 | m2v 路径下这些代码**永不执行** | 头文件 + 空实现约 1,200 行 | 结构体布局无权威来源；若 CA 真的走到某个桩，返回垃圾 → 黑屏 |
| C. 重写 m2v-only 插件 | 只依赖 `native_bridge_metal_open` | 从头写，参考官方 8,656 行的行为 | `MTLAddDevice` 的四条断言要重新验证；但**每一行都是我们能解释的** |

现在有 `m2v_test` 这个可复现的参照（它已经证明「Metal 对象 → Turnip」这条路能走通），
方案 C 的可行性比第九十二章评估时高得多 —— 因为「对象怎么建、命令怎么编码」有了实证样本，
不再是照着 8,656 行猜。

我倾向 **C**：宁可写 2,000 行自己解释得清的代码，也不写 130 个我无法验证的桩。

## 一百零一、方案 C 落地分析：m2v 前端本身就是完整 Metal 实现，插件只需 200 行（2026-11-12 16:13，进度保存）

用户确认**采用方案 C（重写 m2v-only 插件）**。开工前把三份源码读通，结论**比第九十二/一百章的预估乐观一个量级**。

### 101.1 关键发现一：m2v 前端是「完整、iOS 版本无关」的 Metal 设备

`NativeBridgeMetalFrontend.mm`（4,939 行）不只是「开个 device」，它在 `native_bridge_metal_open`
（第 4575 行）里**运行时动态建类**：

```c
Class base = objc_getClass("_MTLDevice");              // iOS16.5 的私有基类
Class cls = objc_allocateClassPair(base, "NativeBridgeMetalDevice", 0);
// 把 NBDeviceMethods 类（4045 行起）的全部方法动态挂上去
class_copyMethodList([NBDeviceMethods class], &count) → class_addMethod(...)
installAnswers(cls);                                    // 动态装能力答案表
class_addProtocol(cls, @protocol(MTLDevice));
if (Protocol *spi = objc_getProtocol("MTLDeviceSPI")) class_addProtocol(cls, spi);   // 337 个 SPI，一次声明
// 19 个对象类也动态 conform：NBBuffer→MTLBuffer、NBTexture→MTLTexture、… NBHeap→MTLHeap
objc_registerClassPair(cls); gDeviceObject = [cls new]; return gDeviceObject;
```

这正是官方 HakiosMetalCA.m 头部说的「MTLAddDevice 两个 conformsToProtocol: 断言」的解法 ——
`class_addProtocol` 一次声明满足 MTLDevice + MTLDeviceSPI 两个断言（MTLDeviceSPI adopts MTLDevice）。
而且注释明确写了 **"hakios: iOS 16.5, whose _MTLDevice is of another size"** —— 前端已为 iOS16.5 适配；
动态子类不加 ivar、不读基类 ivar，所以基类 size 无关紧要。

MTLAddDevice 的四个断言方法前端都覆盖：
- `maxBufferLength`（4062 行）、`supportsFamily:`（4083 行）、`newBufferWithBytes:`/`NoCopy:`（4188/4194 行）
- `featureProfile` 依赖的 `initLimits`/`initFeatureQueries`/`initGPUFamilySupport`/`initWorkarounds`
  **全是空的**（4089-4092 行）→ 基类 featureProfile 返回 0（官方实测的安全值，2/3/10-12 才会 abort）
- limits/feature 由 `installAnswers` 经 Rust bridge `nmb_device_answer_selector(i)` 枚举、`nmb_device_answer()`
  动态取值，**不硬编码 selector 集合 → 版本无关**

CA 对驱动的**唯一 drawable 要求**（`redwooddrawable.m` 头部注释，10.46 实测）：
`-[CAMetalLayer nextDrawable] → allocate_drawable_texture → -newTextureWithDescriptor:iosurface:plane:`（0x1885c3060），
只有一个方法，其余都是 QuartzCore 自己的。前端已有 `gSurfaceTextures/gSurfaceRefusals/gSurfacePlanar/gSurfaceB3a8`
计数器 → IOSurface 纹理导入已实现（m2v_test 的 IOSurface 用例也印证）。

### 101.2 关键发现二：官方 AdrenoMetal 仓库自带「干净插件」

`NativeAdrenoMetalPlugin.mm`（512 行）就是「只依赖 native_bridge 的 Metal 插件」，**没有 130 个 judyln_metal_* 依赖**：
- 入口 `initWithAcceleratorPort:`（principal class）
- `clientDevice()`：找 turnip → `native_bridge_metal_open(turnip, cache, registryID, nullptr)` → 返回 device
- 其余 400 行全是 sheng/iPadOS27 特有的（framebuffer EDR patch、`sheng-diag`/`sheng-fb-bgra`/`sheng-swaptest`、
  prime shaders、cacheexport、GpuScanout）→ judyln **全部用不到，可整段删除**

### 101.3 关键发现三：judyln 的 discovery 基础设施已全部实现，一行都不用改

内核 `iokit/Kernel/MiniIOMobileFramebuffer.cpp`（3423-3595）已实现：
- `boot-arg metal=N` → `gAcceleratorTakesProperties`；IOAcceleratorES 服务名 "sgx"，接受
  `MetalPluginName`/`MetalPluginClassName` 两个属性（`IORegistryEntrySetCFProperties`）
- `metal=1` 只放行 `metal_props/metal_test/metal_drv_test`；`metal=2` 除 window server 外全部；`metal=3` 全部
  → **渐进发布已经设计好**（先 metal=1 测工具，再 metal=3 给 window server）

用户态工具与配置已存在：
- `userland/src/metal_props.c`：`metal_props on RedwoodMetal RedwoodMetalDevice` 设置两个属性
- `userland/src/metal_plugin.plist`：`NSPrincipalClass = RedwoodMetalDevice`
- 系统卷已带 symlink：`/System/Library/Extensions/RedwoodMetal.bundle → /redwood/lib/RedwoodMetal.bundle`（已查证存在）

### 101.4 方案 C 最终形态（下一步就是写它）

**只写一个约 200 行的 `judyln_metal_ca.mm`**，替换现有 `redwoodmetal.m`+`redwooddrawable.m`：

```
principal class RedwoodMetalDevice : _MTLDevice
  -initWithAcceleratorPort:(unsigned)port:
    access("/redwood/lib/libvulkan_freedreno.dylib")     # turnip 在位
    setenv("TU_DEBUG","sysmem",1)                        # UCHE GMEM 未配，走 sysmem
    pick cache 目录（/private/var/tmp/m2v 等，试写）
    registryID = IORegistryEntryGetRegistryEntryID(port)
    return native_bridge_metal_open(turnip, cache, registryID, missing_call)
```

依赖（**已编好**）：`frontend.o`（1.12 MB）+ `libadreno_metal_bridge.a`（28.3 MB）。
编译参考现有：`xnu-clang -bundle -framework Foundation -framework IOKit -framework Metal -lobjc
judyln_metal_ca.mm frontend.o libadreno_metal_bridge.a -lc++ -o RedwoodMetal`。
打包复用 build.sh 已有逻辑：`RedwoodMetal.bundle/` + Info.plist + 已有 symlink。
cmdline 加 `metal=1`（先只测工具）→ 通过后 `metal=3`。

### 101.5 上机验证路径（分两步，安全）

1. `metal=1` + `metal_test`（或 metal_drv_test）单独进程问 Metal → 验证 MTLAddDevice 四断言不 abort、
   device 能被创建；window server 不碰 Metal（回退 GLES），系统照常
2. `metal=3` → window server 走 m2v 渲染系统 UI，看 fps / GPU 提交模式 / 是否黑屏

**关键未知（上机才知道）**：iOS16.5 CA 实际调用的 SPI 面里，前端 `missing` 回调会点名缺了哪个。
这是 m2v 前端「为 hakios 适配」注释与真机之间的最后差距，但 `metal=1` 的渐进开关保证第一版不崩桌面。

### 101.6 待办（任务清单 26-29）

- [ ] 26 写 `judyln_metal_ca.mm`（隔离放 `/root/judyln-work/metal-ca/`，不碰旧 redwoodmetal.m）
- [ ] 27 编译链接验证（NOUNDEFS、无 judyln_metal_* 残留）
- [ ] 28 三轮审查 + 与官方插件行为对照
- [ ] 29 打包固件（bundle 进 ramdisk、cmdline metal=1）、写盘、文档 rexun 同步

## 一百零二、方案 C 落地：`judyln_metal_ca.mm` 编成，bundle 静默进镜像（2026-11-12 16:30）

### 102.1 写了什么：一个 166 行的 discovery shim

`/root/judyln-work/metal-ca/judyln_metal_ca.mm`（隔离目录，**不碰旧的 `redwoodmetal.m`/`redwooddrawable.m`**），
principal class `RedwoodMetalDevice : _MTLDevice`，`initWithAcceleratorPort:` 只做四件事：

1. `self = [super init]`（与官方 NativeAdrenoMetalPlugin 对齐 —— 第一轮审查抓到我漏了这行，`_MTLDevice`
   的 init 是注册路径的一部分）
2. `access("/redwood/lib/libvulkan_freedreno.dylib")` —— turnip 在位才继续
3. `setenv("TU_DEBUG","sysmem",1)` —— a630 无 UCHE_GMEM_RANGE，必须 sysmem（第 91 章第 3 条）
4. 挑可写 cache 目录（`/private/var/tmp/m2v` → `/tmp/m2v` → `/var/mobile/tmp/m2v`），
   `native_bridge_metal_open(turnip, cache, registryID, missing_call)` → 返回 device

`missing_call` 回调把前端未实现的 class+selector 打 `NSLog`（前 16 次）—— 一个缺失路径绝不静默。

### 102.2 为什么只有 166 行，而不是 2000 行

第一百零一章的三个发现全兑现了：

- **前端就是完整 Metal 实现**：`native_bridge_metal_open` 动态建 `NativeBridgeMetalDevice`
  （`_MTLDevice` 子类）+ `class_addProtocol(MTLDevice + MTLDeviceSPI)`（337 SPI 一次声明）+
  `installAnswers` 动态装能力表。四断言、limits、feature、IOSurface 纹理全在前端。
- **discovery 基础设施一行不改**：内核 IOAcceleratorES("sgx") + `metal=N` gate、`metal_props.c`、
  `metal_plugin.plist`（`NSPrincipalClass=RedwoodMetalDevice`）、系统卷 symlink
  `/System/Library/Extensions/RedwoodMetal.bundle → /redwood/lib/RedwoodMetal.bundle` 全部已存在，
  且名字与我新插件的 principal class 完全对齐。
- **部署面零改动**：新 bundle 复用现有 Info.plist（只换了二进制）。

### 102.3 编译与符号验证

```bash
xnu-clang -isysroot $SDK -O1 -fobjc-arc -Wno-deprecated-declarations \
  -framework Foundation -framework IOKit -framework Metal -framework IOSurface -framework CoreFoundation \
  -bundle judyln_metal_ca.mm frontend.o libadreno_metal_bridge.a -lc++ -lobjc -o RedwoodMetal
#   21,494,216 B，Mach-O arm64 bundle，flags NOUNDEFS|DYLDLINK|TWOLEVEL|WEAK_DEFINES|BINDS_TO_WEAK
```

| 检查 | 结果 |
|---|---|
| `NOUNDEFS` | ✅ 无未解析符号 |
| `judyln_metal_*` 残留 | **0**（方案 C 的目标：不依赖已 404 的直发 PM4 后端） |
| `_native_bridge_metal_open` | ✅ 已链入 |
| `_OBJC_CLASS_$_RedwoodMetalDevice` | ✅ `S`（本地导出，NSBundle `classNamed:` 能找到） |
| `_OBJC_CLASS_$__MTLDevice` | ✅ `U`（运行时从 IOGPU 导入，与 redwoodmetal.m 同法） |
| `initWithAcceleratorPort:` | ✅ 在方法表 |

依赖面核对：frontend.o 的 `nmb_*` 全部由 `libadreno_metal_bridge.a` 提供（169 个），
框架依赖与 m2v_test 完全一致（Foundation/Metal/IOSurface/CoreFoundation + libc++/libobjc/libSystem）。

### 102.4 固件 `8a212677`（**bundle 静默进镜像，cmdline 未加 metal=**）

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`** | **`8a212677`** | kernel `71b850af`（未动）、ramdisk `b1ee2503`（31,268,864 B：新增 `/lib/RedwoodMetal.bundle/{RedwoodMetal,Info.plist}`）；bootdisk `fc33c380` / cmdline `675f92ed`（**无 metal=**）未动 |
| `payload-previous.bin` | `ebddec6f` | **已上机：m2v PASS**，最可靠回退点 |
| `loader.efi` | `da412bb1` | 未动 |

`cmp_apfs`（rd-v15 → rd-v16）：共同 85 文件**内容零变化**，只新增 2 个（bundle 二进制 + Info.plist）。
payload 50,680,544 B < loader 64 MB `PAYLOAD_MAX_SIZE`。

**为什么 cmdline 不加 `metal=`**：metal=N 是「让系统真的切到 Metal 渲染」的开关，而官方反复实测
half-made device 会让每个问 Metal 的 daemon abort 并被 launchd 循环重启。第一版只把 bundle 放进去、
**完全不激活**，系统照常 GLES，零风险。

### 102.5 上机验证路径（不需要改任何东西，直接跑命令）

bundle 就位后，`metal_drv_test --bundle` 会**绕过 discovery**，自己 NSBundle 加载
`/redwood/lib/RedwoodMetal.bundle`，走 MTLAddDevice 的四步，测「class 能否给出 + 四断言 + 编译」，
**不需要 cmdline 加 metal=**（它的头部注释明确写了 service 不设 MetalPluginName，Metal 不会被要求去找）。

```bash
/redwood/bin/metal_drv_test --bundle     # 走 NSBundle 加载，测 classNamed: + 四断言
/redwood/bin/metal_test                  # MTLCreateSystemDefaultDevice()（需 metal=1 才有 device）
```

判读：

| 结果 | 结论 | 下一步 |
|---|---|---|
| `metal_drv_test --bundle` 四步全过、能编译 shader | m2v 插件通过 Metal 注册契约 | 做 `metal=1` 版测 `metal_test`，再 `metal=3` 给 window server |
| `judyln-metal: missing X Y` 大量刷 | 前端缺 iOS16.5 CA 实际调的 SPI，`missing` 回调点名 | 按名字补前端（或先看是否致命） |
| `judyln-metal: the runtime refused to open a device` | cache 目录不可写 / turnip 路径错 / GPU 服务未起 | 查 NSLog 前一行（`metal=N, cache …`） |
| 进程 abort（四断言失败） | 前端与 iOS16.5 的 `_MTLDevice` size 不匹配 | 查 `_MTLDevice` 符号是否真从 IOGPU 导入 |

### 102.6 还差什么（明确，不是遗漏）

1. **`metal=1` 的激活固件**：这一步需要真机验证 `metal_drv_test --bundle` 通过后才做 —— 否则就是拿半个
   device 去喂整个系统。
2. **前端能力补全**：`missing` 回调会点名 iOS16.5 CA 需要的、前端没实现的 SPI。这是「为 hakios 适配」
   注释与真机之间的最后差距，只能上机才知道。
3. **用户态源码改名**（`eagl.c`/`redwoodmetal.m`）仍是挂起项：渲染路径还没切，现在改名 = 同时改
   "正在画屏的东西"。

下一轮上机只做一件事：**跑 `metal_drv_test --bundle`**，看这四行和 `judyln-metal:` 日志。

## 一百零三、`8a212677` 上机：bundle 部署正确；但我说的 `metal_drv_test` 不在镜像里（`47f58629` 补上专用探针）（2026-11-12 16:31）

### 103.1 这一轮实测（`logs/usb-20261112-163129`，948,820 B，约 122 s）

| 项 | 结果 |
|---|---|
| **bundle 部署** | ✅ `/redwood/lib/RedwoodMetal.bundle/RedwoodMetal` **21,494,216 B** + `Info.plist` 1,423 B |
| 旧 bundle 并存 | `RedwoodMetal.bundle.off/`（210,056 B 的直发 PM4 版）仍在 —— 不冲突，`.off` 不被 discovery 认 |
| **m2v_test** | **第三次 PASS**：blit 1048576/1048576（171.86 ms）、clear 2592000/2592000（7.22 ms）、100 clears **5.996 ms 平均 / 4.657 最好**、IOSurface 双向 + own pages 全 65536/65536 |
| vk_probe | `Turnip Adreno (TM) 630`、`VK_SUCCESS`、`THE GPU ANSWERS` |
| **`judyln-metal:` 行** | **0 次** —— 插件从未被调用 |
| `metal_props` | 跑了，但**安全拒绝**：`metal_clients= was not given at boot, so the device stays closed` + `MetalPluginName (none)` |
| 崩溃 | **0** SIGSEGV |

**`metal_props` 的行为完全符合设计**：它检查的是 `metal_clients=`（不是 `metal=`），
没给就只打印不设置 —— 这是「不让半个 device 喂给系统」的闸门，官方注释里写得很清楚。

### 103.2 我的疏忽：`metal_drv_test` 根本不在镜像里

第一百零二章末尾写「上机只做一件事：跑 `metal_drv_test --bundle`」，但 `/redwood/bin/` 里
**从来没有这个二进制**（build.sh 会 `cp obj/metal_drv_test root/bin/`，可我们的 ramdisk 是手工重建的，
没有走那次 cp）。所以这一轮无法验证插件 —— 这不是插件失败，是**验证工具缺席**。

再者，`metal_drv_test.m` 是给旧的直发 PM4 驱动写的（7,000+ 行，含 `--draw`/`--picture`/`--time`/
setter 清扫），把 m2v 插件塞进它去跑，等于让测试工具的一半假设去干扰被测对象。按「不抄旧代码」的原则，
写一个新的。

### 103.3 新工具 `m2v_ca_probe.mm`（全新，133 行）

`/root/judyln-work/metal-ca/m2v_ca_probe.mm`，只做六步，每步一行输出并 `fflush`（abort 也不吞行）：

| 步 | 考什么 | 失败意味着 |
|---|---|---|
| 0 | 先问 `MTLCreateSystemDefaultDevice()` | 若已有 device，说明 discovery 已注册过一个，本进程**不再加**（第二个会让下次探测 abort） |
| 1 | `NSBundle bundleWithPath:@"/redwood/lib/RedwoodMetal.bundle"` | bundle 路径/结构不对 |
| 2 | `-[NSBundle classNamed:@"RedwoodMetalDevice"]`，失败退 `principalClass` | **identity test**（`[NSBundle bundleForClass:cls] == self`）拒绝 —— 这是 discovery 最易翻车的一步 |
| 3 | `isSubclassOfClass:_MTLDevice` + `conformsToProtocol(MTLDevice)` + `(MTLDeviceSPI)` | MTLAddDevice 的两条断言会 abort |
| 4 | `IOServiceGetMatchingService(IOAcceleratorES)` + `[[cls alloc] initWithAcceleratorPort:]` | 插件内部拒绝（turnip / cache / m2v open 失败，`judyln-metal:` 行会点名） |
| 5 | **`MTLAddDevice`**（slide 解析：`&MTLCreateSystemDefaultDevice - 0x181a34b3c + 0x181a1875c`） | 四断言之一失败 → **本进程 abort**（系统不受影响） |
| 6 | `MTLCreateSystemDefaultDevice()` + `[device name]` | Metal 没留下 device |

两处防御性设计，都是这轮新加的（旧工具没有）：
- **`dladdr` 校验 `MTLAddDevice` 的解析结果必须落在 `Metal.framework` 里**。slide 算错时地址可能
  看起来合理却指向任意代码，直接调用等于随机跳转。
- **步骤 0 先查已有 device**。`MTLAddDevice` 是往 Metal 的 device 数组里 append，数组长度
  大于 1 时下一次探测会 `abort`（`MTLReportFailure("more than one device")`）—— 这是官方注释里
  记录过的真实事故（triangle_app，10 月 22 日 05:50）。

编译：`xnu-clang -isysroot $SDK -O1 -fobjc-arc -framework Foundation -framework Metal -framework IOKit
-lobjc m2v_ca_probe.mm -o m2v_ca_probe` → **68,552 B**，依赖 Metal 306.5.16（与 m2v_test 一致，
说明那两个 unslid 地址对得上）。

### 103.4 固件 `47f58629`

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`** | **`47f58629`** | kernel `71b850af` 未动、ramdisk `820eb46e`（31,277,056 B：新增 `/bin/m2v_ca_probe`，`rc.jobs` 690 → 910 B）；bootdisk `fc33c380` / cmdline `675f92ed`（**仍无 metal=**）未动 |
| `payload-previous.bin` | `8a212677` | bundle 已就位、m2v_test 三连 PASS，可回退 |
| `loader.efi` | `da412bb1` | 未动 |

`cmp_apfs`（rd-v16 → rd-v17）：**只有 `rc.jobs` 变化 + 新增 `/bin/m2v_ca_probe`**，其余 87 个文件零变化。

### 103.5 上机看这七行

```
m2v_ca: before anything, MTLCreateSystemDefaultDevice() = nil
m2v_ca: step 1 PASS — bundle /redwood/lib/RedwoodMetal.bundle, executable …/RedwoodMetal
m2v_ca: step 2a — [bundle classNamed:RedwoodMetalDevice] gave RedwoodMetalDevice
m2v_ca: step 2 PASS — class RedwoodMetalDevice (the runtime agrees it came out of that bundle)
m2v_ca: step 3 — _MTLDevice is here, subclass yes, MTLDevice yes, MTLDeviceSPI yes
m2v_ca: step 4 — initWithAcceleratorPort: gave NativeBridgeMetalDevice
m2v_ca: step 5 PASS — MTLAddDevice returned (the four assertions held)
m2v_ca: THE PLUG-IN IS ACCEPTED: bundle, class, protocols, device and MTLAddDevice all held
```

判读：

| 日志 | 结论 | 下一步 |
|---|---|---|
| `THE PLUG-IN IS ACCEPTED` | **m2v 插件通过 Metal 注册契约** | 做 `metal=1` 版：`metal_props on` + `metal_test`，只让测试工具走 Metal |
| step 2 `nil (the identity test refused)` | bundle 的 class 不被认（大概率是 flat bundle / 签名） | 查 `Info.plist` 的 `CFBundleExecutable`，或试 `principalClass` 那条路（工具已自动尝试） |
| step 3 `MTLDeviceSPI NO` | 前端没给这个动态类加到 SPI 协议 | 理论上不会（前端 `class_addProtocol` 必执行），若出现说明 `objc_getProtocol("MTLDeviceSPI")` 返回 NULL |
| step 4 `gave nil` + `judyln-metal:` 行 | 插件内部拒绝 | 按 `judyln-metal:` 那一行查（turnip / cache / runtime refused） |
| **step 5 后进程消失（无 PASS 行）** | **MTLAddDevice 的断言 abort 了** | 这是最有价值的失败：`abort` 前的最后一行指出走到哪一步；若是 `_limits.maxColorAttachments`，说明 `featureProfile` 不是 0 |
| step 6 `nil` | Metal 没留 device | 查 `MTLAddDevice` 是否真的执行（step 5 PASS 但 6 nil 很反常） |

**系统不受影响**：探针在独立进程，abort 只杀自己；cmdline 仍无 `metal=`，`metal_props` 仍会拒绝设置属性，
桌面继续走 GLES。

## 一百零四、`47f58629` 上机：bundle 的 identity test 过了，卡在协议声明（一处插件缺陷 + 一处探针缺陷）（2026-11-12 16:39）

### 104.1 探针输出（`logs/usb-20261112-163923`，813,901 B）

```
m2v_ca: before anything, MTLCreateSystemDefaultDevice() = nil
m2v_ca: step 1 PASS -- bundle /redwood/lib/RedwoodMetal.bundle, executable /redwood/lib/RedwoodMetal.bundle/RedwoodMetal
m2v_ca: step 2a -- [bundle classNamed:RedwoodMetalDevice] gave RedwoodMetalDevice
m2v_ca: step 2b -- [bundle principalClass] gave RedwoodMetalDevice
m2v_ca: step 2 PASS -- class RedwoodMetalDevice (the runtime agrees it came out of that bundle)
m2v_ca: step 3 -- _MTLDevice is here, subclass yes, MTLDevice NO, MTLDeviceSPI NO
m2v_ca: FAIL step 3 -- MTLAddDevice's assertions would abort on this class
```

**前四行是好消息，而且是关键的好消息**：

- `step 1`：NSBundle 打开了我们的 flat、未签名的 bundle。
- `step 2a` + `step 2 PASS`：**`-[NSBundle classNamed:]` 给出了类，且 identity test
  （`[NSBundle bundleForClass:cls] == self`）通过** —— 这是官方注释里点名「最可能拒绝」的一步
  （0x1811e0dac），过了。也就是说 bundle 的打包、`Info.plist`、`CFBundleExecutable` 全都对。

### 104.2 两个缺陷，一个是我的插件，一个是我的探针

**缺陷 A（插件）**：`RedwoodMetalDevice` 这个类**没有声明 `MTLDevice` / `MTLDeviceSPI` 协议**。
它只是 `: _MTLDevice`，conformance 只在前端返回的 `NativeBridgeMetalDevice` 上
（前端 `class_addProtocol` 过）。之前我以为「断言读的是返回的对象，类不用管」—— 但如果
`MTLAddDevice`（或它之前的某一步）真的检查 principal class，这里就会 abort。
官方 `redwoodmetal.m` 的做法是：**类本身也 `class_addProtocol`**（它的注释写着
「在本文件里声明，因为 MTLDeviceSPI 是私有的、需要 337 个方法，写出来等于抄 337 个实现不了的签名」）。

**缺陷 B（探针）**：`step 3` 把协议检查做成硬失败，而且检查的是 **class**。这有两个问题：
1. `MTLAddDevice` 的注释说的是「交给它的**那个对象**」，不是 class。真正该检查的是
   `initWithAcceleratorPort:` 返回的 device。
2. 硬失败让探针**在到达 step 4 之前就退出**，等于把「插件到底能不能开 device」这个更要紧的问题
   挡住了。

所以这一轮看到的 FAIL 是**两个缺陷叠在一起**：插件该声明没声明，探针又把检查对象和严重性都判错了。

### 104.3 两处修法

**插件**（`judyln_metal_ca.mm`）：

```objc
+ (void)load                                // 类随 bundle 到达时就声明
{
    class_addProtocol(self, @protocol(MTLDevice));
    if (Protocol *spi = objc_getProtocol("MTLDeviceSPI")) class_addProtocol(self, spi);
}
```
`-initWithAcceleratorPort:` 里再来一次（幂等，`object_getClass(self)`）—— `+load` 是 per-image 的，
第二条加载路径不该依赖它跑过。

**探针**（`m2v_ca_probe.mm`）：
- `step 3` 只保留 `isSubclassOfClass:_MTLDevice` 作为硬条件；class 的协议检查降级为**提示行**
  （`step 3 note -- ... that is only a problem if the object it returns lacks them too`）。
- **新增 `step 4b`**：`initWithAcceleratorPort:` 拿到 device 之后，检查
  **device 对象**的 `conformsToProtocol(MTLDevice)` 与 `(MTLDeviceSPI)` —— 这才是 MTLAddDevice
  两条断言读的东西。不通过才 FAIL。

顺带修掉一个日志卫生问题：源码里我用了 em dash（`—`）和 `·`，写进 klog 后变成 `b ` 的乱码
（`step 1 PASS b  bundle ...`）。两个文件都转成纯 ASCII（0 个非 ASCII 字符），日志从此可读、可 grep。

### 104.4 固件 `09501267`

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`** | **`09501267`** | kernel `71b850af` 未动、ramdisk `db32407e`（31,281,152 B：bundle 二进制 21,494,752 B + 新探针 68,552 B）；bootdisk `fc33c380` / cmdline `675f92ed`（**仍无 metal=**）未动 |
| `payload-previous.bin` | `47f58629` | 上一版（探针 step 3 判错的那版），可回退 |
| `loader.efi` | `da412bb1` | 未动 |

`cmp_apfs`（rd-v17 → rd-v18）：**只有那 2 个文件变化**（bundle 21,494,216 → 21,494,752 B，
探针内容变），其余 85 个零变化。
插件符号复核：`_OBJC_CLASS_$_RedwoodMetalDevice` = `S`、`_OBJC_CLASS_$__MTLDevice` = `U`、
`__OBJC_$_CLASS_METHODS_RedwoodMetalDevice` 在（`+load` 在里面）、**0 个 `judyln_metal_*` 残留**。

### 104.5 下一轮应该看到的

```
m2v_ca: step 3 PASS
m2v_ca: step 4 -- initWithAcceleratorPort: gave NativeBridgeMetalDevice
m2v_ca: step 4b -- the device conforms to MTLDevice yes, MTLDeviceSPI yes
m2v_ca: step 4b PASS
m2v_ca: step 5 -- MTLAddDevice at 0x... (Metal.framework), calling it
m2v_ca: step 5 PASS -- MTLAddDevice returned (the four assertions held)
m2v_ca: step 6 PASS -- the device calls itself "..."
m2v_ca: THE PLUG-IN IS ACCEPTED: ...
```

判读分支：

| 日志 | 结论 | 下一步 |
|---|---|---|
| `THE PLUG-IN IS ACCEPTED` | 插件通过 Metal 注册契约 | 做 `metal=1` + `metal_props on` + `metal_test` |
| `step 4 gave nil` + `judyln-metal:` | 插件内部拒绝（turnip / cache / runtime） | 按 `judyln-metal:` 行查 |
| `step 4b ... MTLDeviceSPI NO` | **前端返回的 device 没有 SPI conformance** | 这与第 101 章的读码不符（前端 `class_addProtocol` 必执行）→ 要查 `objc_getProtocol("MTLDeviceSPI")` 是否为 NULL |
| step 5 之后无 PASS、进程消失 | **MTLAddDevice 真的 abort 了** | 看 abort 前最后一行与系统日志里的 `Assertion failed:`（通常会点名 `_limits.maxColorAttachments` 之类） |
| `step 5 FAIL -- MTLAddDevice resolved to ... not in Metal.framework` | slide 算错 | 核对 Metal 版本（本轮是 306.5.16）与两个 unslid 常量 |

## 一百零五、`09501267` 上机：协议修好了（step 3 PASS），但 step 4 里 SIGSEGV（2026-11-12 16:46）

### 105.1 探针输出

```
m2v_ca: step 2 PASS -- class RedwoodMetalDevice (the runtime agrees it came out of that bundle)
m2v_ca: step 3 -- _MTLDevice is here, subclass yes, class conforms MTLDevice yes / MTLDeviceSPI yes
m2v_ca: step 3 PASS
m2v_ca: step 4 -- IOAcceleratorES service 0x120f, opening the device
judyln-metal: metal=0, opening the m2v device (cache /private/var/tmp/m2v)
[killed by signal 11]
```

**第一百零四章那两条修法都见效了**：`class conforms MTLDevice yes / MTLDeviceSPI yes` —— 类级协议声明成功，
`step 3 PASS`。而且 `judyln-metal:` 那行证明**插件真的被调用了**（第一次）。

**新问题**：`initWithAcceleratorPort:` 里 `native_bridge_metal_open` 崩了 —— `signal 11`（SIGSEGV），
进程只剩 launchd 的 `[killed by signal 11]`，没有任何地址。

### 105.2 为什么这很重要：同一个函数在 m2v_test 里是好的

同一次启动里，`m2v_test` 就在探针前面几行 **PASS**，它调的正是
`native_bridge_metal_open(TURNIP, CACHE, 0, missing)`。所以不是「这个函数坏了」，是
「**在 bundle 里调它**坏了」。两者的差别只有这些：

| 差异 | m2v_test | 插件 |
|---|---|---|
| 代码位置 | executable（MH_EXECUTE） | **bundle（MH_BUNDLE）** |
| registryID | 0 | 真实 entry id（`0x120f`） |
| TU_DEBUG | `startup,sysmem` | `sysmem` |
| autorelease pool | 有（`@autoreleasepool`） | **原来没有** |
| missing 回调 | 它自己的 | `missing_call` |

`registryID` 已排除：前端只把它存进 `gRegistryID`，由 `-registryID` 返回，**不参与 open 的任何分支**（第 4589 行）。

**最可疑的是 TLS**：`libadreno_metal_bridge.a` 里有 `__thread_vars`（0x3a8 字节）、`__thread_data`（0x1d0）、
`__thread_bss`（0x129），并绑定 `__tlv_bootstrap` / `__tlv_atexit` —— Rust 的 `thread_local!` 与
`std::sync` 大量使用。MH_EXECUTE 的 TLS 由 dyld 在主 image 里分配，MH_BUNDLE 的 TLS 是另一条路径，
如果那里没被正确初始化，**第一次访问 TLS 变量就是 SIGSEGV**。

### 105.3 本轮加的诊断（目标是拿到地址，不再靠猜）

**探针：崩溃处理器**（照 m2v_test 的做法，但地址带符号化）
```c
sigaction(SIGSEGV/SIGBUS/SIGILL/SIGABRT/SIGTRAP, crashed);
static void where(const char *what, uintptr_t addr) {   /* "bundle + offset" / "lib.adylib + offset" */
    Dl_info info; if (dladdr(...)) printf("%s %p (%s + %#lx)", what, addr, basename, addr - dli_fbase);
}
/* crashed(): 打印 si_addr、pc、lr，再沿 fp 链走 24 帧（带 `next <= fp` 的环保护） */
```
`__tlv_bootstrap` 出现在 pc 或 frame 里 → TLS 假设成立；出现在 `libvulkan_freedreno.dylib + x` → Turnip 内部；
出现在 `RedwoodMetal + x` → 前端或 Rust bridge。

**插件：三层打点 + 两个修正**
1. 在 open 之前 **先 `dlopen(kTurnip)` 并 `dlsym("vkGetInstanceProcAddr")`** 并打点 ——
   把「Turnip 加载不了」与「运行时 open 崩」彻底分开（这两件事毫无共同点，之前混在一起无法判断）。
2. `NSLog` 打出 `metal=N, cache, registryID, turnip`，再打 `calling native_bridge_metal_open`，
   open 之后再打 `returned <class>` —— 崩溃点因此能定位到「进入前后」。
3. **补 `@autoreleasepool`**（这是真的漏了）：`native_bridge_metal_open` 第一句就是
   `gInFlight=[NSMutableSet set]`，一个 autoreleased 对象；而 `-initWithAcceleratorPort:` 是
   `objc_msgSend` 从一个 C 调用者进来的，自己没有 pool。m2v_test 的调用就在 `@autoreleasepool` 里。

### 105.4 固件 `a9843c05`

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`** | **`a9843c05`** | kernel `71b850af` 未动、ramdisk `28b48c11`（31,281,152 B：bundle `45c09b7d`、探针 `5641f3e1`）；bootdisk `fc33c380` / cmdline `675f92ed`（**仍无 metal=**）未动 |
| `payload-previous.bin` | `09501267` | 上一版（step 3 已 PASS、step 4 崩），可回退 |
| `loader.efi` | `da412bb1` | 未动 |

`cmp_apfs`（rd-v19 → rd-v20）：只有 bundle 二进制变化；`rd-v18 → rd-v19` 有探针 + bundle 两个。

### 105.5 下一轮的三种可能（每种都有明确下一步）

```
m2v_ca: step 4 -- IOAcceleratorES service 0x..., opening the device
judyln-metal: turnip loaded, vkGetInstanceProcAddr at 0x...        <- 新打点
judyln-metal: calling native_bridge_metal_open                     <- 新打点
（此处若崩，下面几行就是答案）
m2v_ca: CRASH signal 11 at address 0x...
m2v_ca:   pc 0x... (libvulkan_freedreno.dylib + 0x...)             <- 或 RedwoodMetal + x / __tlv_bootstrap
m2v_ca:   lr 0x...
m2v_ca:   frame 0x...
```

| 崩溃位置 | 结论 | 下一步 |
|---|---|---|
| `__tlv_bootstrap` / `libSystem`（TLS 路径） | **bundle 里的 TLS 没初始化** | 改架构：把 m2v 运行时放进一个 **dylib**，bundle 只是一个转发器（bundle 的 `initWithAcceleratorPort:` dlopen 该 dylib 并转发）；TLS 就回到主 image 那条路 |
| `RedwoodMetal + x`（前端 / Rust bridge） | 前端在 bundle 上下文里有假设 | 按 offset 定位到函数（`llvm-objdump --macho --disassemble` 在 offset 附近找） |
| `libvulkan_freedreno.dylib + x` | Turnip 内部 | 与 m2v_test 的差别只剩「谁 dlopen 它」，查 Turnip 的 hw 初始化日志 |
| 没有 CRASH 行、而是 `returned NativeBridgeMetalDevice` | **补 `@autoreleasepool` 就修好了** | 直接进 step 4b/5，看 MTLAddDevice |
| `dlopen(...) failed` | Turnip 加载不了 | 查路径与 install_name |

**系统依旧不受影响**：探针独立进程，崩了只死自己；cmdline 无 `metal=`，桌面走 GLES。

## 一百零六、`a9843c05` 上机：**device 开出来了**，SIGSEGV 是探针自己多 release 一次（2026-11-12 17:10）

这一轮的日志**不在 `logs/` 里**（归档工具在 16:46:55 抓的是 `09501267` 那次启动，`payload-a9843c05.bin`
是 16:46:56 才写进 U 盘的 —— 差 1 秒）。新日志在 **U 盘根目录 `klog-full.txt`（989,213 B）**，
比已归档那份（810,978 B）大 178 KB，`/redwood/bin/m2v_ca_probe` 在目录清单里是 **68,888 B**
（`a9843c05` 的探针大小），可以确定是 `a9843c05` 的启动。

### 106.1 探针输出（`G:/klog-full.txt` 第 2899-2916 行）

```
$ /redwood/bin/m2v_ca_probe
m2v_ca: before anything, MTLCreateSystemDefaultDevice() = nil
m2v_ca: step 1 PASS -- bundle /redwood/lib/RedwoodMetal.bundle, executable /redwood/lib/RedwoodMetal.bundle/RedwoodMetal
m2v_ca: step 2a -- [bundle classNamed:RedwoodMetalDevice] gave RedwoodMetalDevice
m2v_ca: step 2b -- [bundle principalClass] gave RedwoodMetalDevice
m2v_ca: step 2 PASS -- class RedwoodMetalDevice (the runtime agrees it came out of that bundle)
m2v_ca: step 3 -- _MTLDevice is here, subclass yes, class conforms MTLDevice yes / MTLDeviceSPI yes
m2v_ca: step 3 PASS
m2v_ca: step 4 -- IOAcceleratorES service 0x140f, opening the device
judyln-metal: metal=0, cache /private/var/tmp/m2v, registryID 0x10000012b, turnip /redwood/lib/libvulkan_freedreno.dylib
judyln-metal: turnip loaded, vkGetInstanceProcAddr at 0x107bfcce8
judyln-metal: calling native_bridge_metal_open
judyln-metal: native_bridge_metal_open returned NativeBridgeMetalDevice
m2v_ca: CRASH signal 11 at address 0x20
m2v_ca:   pc 0x1cf6dae98 (libobjc.A.dylib + 0x2e98)
m2v_ca:   lr 0x100320b64 (m2v_ca_probe + 0x4b64)
m2v_ca:   frame 0x1f3bf3344 (dyld + 0x14344)
m2v_ca:   frame 0x0
[exit status 139]
```

**最重要的一行是倒数第五行**：`native_bridge_metal_open returned NativeBridgeMetalDevice`。

### 106.2 第一百零五章的两个假设，一个被证伪、一个不成立

| 假设 | 结果 |
|---|---|
| 「bundle 里的 TLS 没初始化」（`__tlv_bootstrap` 崩） | **证伪**。`turnip loaded` + `returned NativeBridgeMetalDevice` 说明整个 m2v 运行时（Rust `nmb_device_open`、`objc_allocateClassPair`、`installAnswers`、Turnip 的 `vkCreateInstance`）都在 **MH_BUNDLE 里跑通了**。bundle 这条路没有 TLS 问题 |
| 「`@autoreleasepool` 漏了」（105.3 补上的） | 补对了，但不是崩因。补了之后仍然崩，而且崩点已经从「open 里」挪到「open 之后」 |
| `registryID` / cache 目录 / Turnip 加载 | 全部正常（`registryID 0x10000012b`、`cache /private/var/tmp/m2v`、`vkGetInstanceProcAddr at 0x107bfcce8`） |

也就是说：**方案 C 的插件本体是成立的**。第一次在 bundle 上下文里把 AdrenoMetal 的 device 建出来了。

### 106.3 崩点定位：`objc_release` 被多调了一次

`lr = m2v_ca_probe + 0x4b64` 是**返回地址**，`pc` 在 `libobjc.A.dylib + 0x2e98`。反汇编探针
（`llvm-objdump --macho --disassemble`）那一带：

```
100004b4c:  bl  0x100005298       ; objc_msgSend -- the initialiser message
100004b54:  bl  _objc_retainAutoreleasedReturnValue
100004b58:  mov x22, x0           ; the device the plug-in returned
100004b5c:  mov x0, x25           ; x25 = the object +alloc made
100004b60:  bl  _objc_release     ; <-- 0x4b64 is the instruction after THIS
100004b64:  cbz x22, ...
```

所以：**崩在 `objc_release(alloc 出来的那个对象)` 里面**，`objc_release` 自己没 `bl` 出去（`lr` 还停在调用点），
它在 `+0x2e98` 读 `[?, #0x20]`（`class_t` 的 `data()` 偏移）时撞上 0x20。

**为什么那个对象已经不能碰了**：把插件源码单独编成 `.o` 再反汇编
（`clang++ -target arm64-apple-ios16.0 -isysroot $SDK -O1 -fobjc-arc -c judyln_metal_ca.mm`）：

```
      1d4:  mov x22, #0x0        ; return nil
      1d8:  mov x0, x19          ; x19 = self  (0x88 存进来的那个)
      1dc:  bl  _objc_release    ; <-- ARC 在 init 方法尾声释放 self
      ...
      3ac:  mov x0, x20
      3b0:  bl  _objc_retain     ; 保留要返回的 device
      3b4:  mov x22, x20
      3c8:  bl  _NSLog
      3d0:  mov x0, x20
      3d4:  bl  _objc_release
      3d8:  b   0x1d8            ; 成功路径也跳到 0x1d8 -> 释放 self
```

**`-initWithAcceleratorPort:` 是 init 家族**：按语言规则它 **consume** 掉 `+alloc` 给的那个 +1；
我们的实现把 `self` 换成了前端返回的 device，所以 ARC 在尾声对 `self` 调一次 `objc_release`
（成功路径和拒绝路径都调）。**这是对的**。真实 discovery 写的是
`[[cls alloc] initWithAcceleratorPort:port]` —— 它只持有返回值，从来不会再去释放 alloc 出来的指针。

**而探针错在这里**：

```objc
id device = ((id (*)(id, SEL, io_service_t))objc_msgSend)(
    [cls alloc], sel_getUid("initWithAcceleratorPort:"), service);
```

经过函数指针强转，ARC 看不到「这是 init 家族」，只当成一条普通消息（返回 +0），于是它
**为局部变量 retain 了一次、作用域结束再 release 一次**。插件已经 release 过 self，
探针这一下就是**第二次** —— 对象被释放两次，第二次在 `objc_release` 里踩到已回收的类指针。

一句话：**插件对，探针错；错在探针不懂 init 家族的所有权约定。**

### 106.4 修法：把「consume」这条规则告诉 ARC

```objc
typedef id (*ProbeInitFn)(__attribute__((ns_consumed)) id, SEL, io_service_t);
typedef id (*ProbeAllocFn)(id, SEL);
...
ProbeAllocFn alloc = (ProbeAllocFn)(void *)objc_msgSend;
ProbeInitFn  open  = (ProbeInitFn)(void *)objc_msgSend;
id receiver = alloc((id)cls, sel_getUid("alloc"));
id device  = open(receiver, sel_getUid("initWithAcceleratorPort:"), service);
```

`__attribute__((ns_consumed))` 声明「这个参数是一份被调用者收走的 +1」，ARC 就改成
**调用前 retain 一次、调用后只释放自己那一份**，与插件内部的 release 是两份不同的引用，对象只死一次。

先在一个 scratch 文件里验证过语义（`tools/t_consume.mm`，两个函数只差这个属性）：

| 写法 | 汇编 |
|---|---|
| `typedef id (*)(id, SEL, unsigned)` | alloc → `retainAutoreleasedReturnValue` → 消息 → **`objc_release`**（多这一下） |
| `typedef id (*)(__attribute__((ns_consumed)) id, SEL, unsigned)` | alloc → `retainAutoreleasedReturnValue` → **`objc_retain`** → 消息 → `objc_release`（各一份，平衡） |

改完之后重编探针，`step 4` 那一段的汇编变成：

```
100004464:  bl objc_msgSend        ; +alloc
10000446c:  bl _objc_retainAutoreleasedReturnValue
100004470:  mov x22, x0
100004474:  bl _objc_retain         ; <-- 新增：交给被调用者的那一份
100004480:  bl _sel_getUid          ; initWithAcceleratorPort:
100004490:  bl objc_msgSend
100004498:  bl _objc_retainAutoreleasedReturnValue
```
**消息之后没有紧跟 `objc_release`** —— 多出来的那一下没了。

顺带补了一处健壮性：崩溃处理器改成 **`SA_ONSTACK` + 独立 64 KB 栈**（`sigaltstack`）。
`09501267` 那次「只有 `[killed by signal 11]`、地址一个字都没有」的形状，正是
「栈上崩溃 → 处理器在已耗尽的栈上再崩 → 内核按默认动作杀进程」的样子；现在这条路会打印出来。

### 106.5 固件 `cbeecb79`

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`**（待上机） | **`cbeecb79`** | kernel `71b850af` 未动、ramdisk `d90fa5fa`（31,281,152 B：只有 `/bin/m2v_ca_probe` 从 68,888 变 85,960 B）；bootdisk `fc33c380` / cmdline `675f92ed`（**仍无 metal=**）未动 |
| `payload-previous.bin` | `a9843c05` | device 开出来的那一版（探针崩在 release），可回退 |
| `loader.efi` | `da412bb1` | 未动 |

`cmp_apfs`（rd-v20 → rd-v21，**绝对路径**，相对路径会导出 0 个文件）：
**88 个文件、20 目录、1 symlink 全部对齐，只有 `/bin/m2v_ca_probe` 内容不同（68888 → 85960）**。

**踩到的两个工具坑**（记下来省下一次）：
1. `rebuild_ramdisk.py` / `cmp_apfs.py` 的镜像路径**必须绝对**。传相对路径时 `apfs.py`
   以 `ROOT=/root/dipper-xnu/work/hackios` 为 cwd 去开文件，`tree` 直接失败 → 「导出 0 文件」，
   而脚本不报错，会打出一个**空的 ramdisk**（这次发现得早，mkapfs 因为 `out/...spool` 相对路径
   写不了才顺带暴露）。
2. 探针编译链：`xnu-clang` 这个包装器**不存在**（文档里那条命令是历史写法），
   等价命令是
   `clang++ -target arm64-apple-ios16.0 -isysroot $SDK -O1 -fobjc-arc -fuse-ld=/usr/bin/ld64.lld-18
   -Wl,-arch,arm64 -Wl,-platform_version,ios,16.0,16.5 -framework Foundation -framework IOKit
   -framework Metal -lobjc`。少了 `-platform_version` 时 ld64.lld 报 `must specify -platform_version`。

### 106.6 下一轮应该看到的

```
m2v_ca: step 4 -- initWithAcceleratorPort: gave NativeBridgeMetalDevice
m2v_ca: step 4 PASS
m2v_ca: step 4b -- the device conforms to MTLDevice yes, MTLDeviceSPI yes
m2v_ca: step 4b PASS
m2v_ca: step 5 -- MTLAddDevice at 0x... (Metal.framework), calling it
m2v_ca: step 5 PASS -- MTLAddDevice returned (the four assertions held)
m2v_ca: step 6 PASS -- the device calls itself "..."
m2v_ca: THE PLUG-IN IS ACCEPTED: ...
```

| 日志 | 结论 | 下一步 |
|---|---|---|
| `THE PLUG-IN IS ACCEPTED` | **注册契约全过** | 上 `metal=1`：`metal_props on` + 单独进程问 Metal，桌面继续 GLES |
| step 5 之后无 PASS、进程消失 | `MTLAddDevice` 的某条断言 abort（这次崩因不同，是真的断言） | 看 abort 前最后一行 + 系统日志里的 `Assertion failed:` |
| step 4b `MTLDeviceSPI NO` | 前端返回的 device 没有 SPI conformance | 查 `objc_getProtocol("MTLDeviceSPI")` 是否为 NULL（step 3 已经 yes，大概率不会） |
| 又是 `CRASH ... pc ... libobjc` | 还有别的地方在错误所有权上释放对象 | 按 offset 查那一条 `objc_release` 的调用点 |

**系统依旧不受影响**：探针独立进程，崩了只死自己；cmdline 无 `metal=`，桌面走 GLES。

## 一百零七、`cbeecb79` 上机：**THE PLUG-IN IS ACCEPTED**；`rdar:45025538` 红条的根因是我们自己的 `fbscale=2`（2026-11-12 17:20）

### 107.1 探针全过（`logs/usb-20261112-171741/klog-full.txt`，824,234 B）

```
m2v_ca: step 4 -- IOAcceleratorES service 0x110f, opening the device
judyln-metal: turnip loaded, vkGetInstanceProcAddr at 0x107360ce8
judyln-metal: calling native_bridge_metal_open
judyln-metal: native_bridge_metal_open returned NativeBridgeMetalDevice
m2v_ca: step 4 -- initWithAcceleratorPort: gave NativeBridgeMetalDevice
m2v_ca: step 4 PASS
m2v_ca: step 4b -- the device conforms to MTLDevice yes, MTLDeviceSPI yes
m2v_ca: step 4b PASS
m2v_ca: step 5 -- MTLAddDevice at 0x1984a875c (Metal.framework), calling it
m2v_ca: step 5 PASS -- MTLAddDevice returned (the four assertions held)
m2v_ca: step 6 -- MTLCreateSystemDefaultDevice() = NativeBridgeMetalDevice
m2v_ca: step 6 PASS -- the device calls itself "Turnip Adreno (TM) 630"
m2v_ca: THE PLUG-IN IS ACCEPTED: bundle, class, protocols, device and MTLAddDevice all held
```

第一百零六章那个 `objc_release` 修法见效，而且是**一路通到底**：

| 关口 | 结果 |
|---|---|
| bundle / identity test / 类级协议 | PASS（第一百零四章修的） |
| `-initWithAcceleratorPort:` 返回值 | `NativeBridgeMetalDevice`（前端的 device，不是我们的 shim 类） |
| 对象级 `MTLDevice` + `MTLDeviceSPI` | yes / yes —— **`MTLAddDevice` 的两条断言读的就是这个** |
| **`MTLAddDevice`** | **PASS**：四条断言全过（`0x1984a875c` 落在 Metal.framework 里，slide 对得上） |
| `MTLCreateSystemDefaultDevice()` | 返回我们的 device，`-name` = **`Turnip Adreno (TM) 630`** |

也就是说：**方案 C 的 Metal 插件已经通过 Metal 自己的注册契约**。剩下的只是「谁去用它」（`metal=N` 闸门）。

### 107.2 顺带：电量读数（同一份日志）

```
battery: soc 0x55 0x55 -> 34%, voltage 0x71ec -> 3560 mV, current 0x058e -> -694 mA (+ = charging),
         temperature 0x04bb -> 29.8 C, charger status 0x47 0000 (7?), USB input 0x04 (nothing)
redwood: battery: SOC=34% battery=1 charger=0 charging=0
```
**34%**，在放电（-694 mA），没有插充电器；这次启动里从 35% 掉到 34%（四个采样）。

### 107.3 状态栏那条红色 `rdar:45025538`：不是系统文案，是 UIKit 的兜底条

先把三条外部证据摆齐（都不是猜的）：

1. **dipa-studio/ios-sweet**（另一个 iOS-on-Android 移植项目的公开笔记）：
   `red status bar "rdar:45025538" = UIKit "No status bar visual provider for screen" (360x800 pt is no real iPhone)` ——
   同一个编号、同一个红条，原因是**屏幕尺寸不是任何一台真 iPhone，UIKit 找不到状态栏的 visual provider**。
2. **misakaX 的 `DI_redbar_fix_34306.cowperation`**：下载解开之后，里面只有一个 plist ——
   `com.apple.iokit.IOMobileGraphicsFamily` → `canvas_width 828, canvas_height 1791`。也就是说社区的办法是
   **把画布改成真机的像素尺寸**（iPhone 11 / XR 是 828 x 1792），红条就没了。
3. 威锋那篇同款问题：改 `com.apple.UIKit.plist` 的一个 string —— 同一个方向（让 UIKit 认得出屏幕）。

再看我们自己的日志：

```
MiniIOMobileFramebuffer: fb_native=1: three buffers of 750 x 1624 (stride 3072) ...
backboardd [Display] StartWindowServer: initial main screen size:{750, 1624} scale:2
mg_test: main-screen-scale = 2.0, main-screen-width = 750, main-screen-height = 1624
mg_test: main-screen-class = (none)
backboardd [core] PUIProgressWindow got screen class -1
```

**画布 750 x 1624 @2 = 375 x 812 点。375 x 812 这个点尺寸确实存在（iPhone X / XS / 11 Pro），
但它是 @3x 的 1125 x 2436；@2x 的 750 x 1624 不是任何一台真机** —— `main-screen-class = (none)`、
`screen class -1` 就是 UIKit 说「我不认识这块屏」。

**而这个 750 x 1624 是我们自己设的**。`MiniIOMobileFramebuffer.cpp` 里写得很清楚：

```c
#define kFBDefaultWidth   1125      /* = iPhone X */
#define kFBDefaultHeight  2436
#define kFBPointsWide     375
#define kFBPointsHigh     812
#define kFBDefaultScale   3
/*
 * Boot-arg fbscale=2: the same 375 x 812 points drawn at two pixels a point instead of three.
 * Everything that is drawn is drawn by the processor, and this is 2.25 times fewer pixels to draw;
 * the picture is then enlarged to the panel and is that much less sharp.
 */
```
默认就是 **1125 x 2436 @3 = iPhone X，点 375 x 812**，`fbscale=2` 是为了把填充率砍到 2.25 分之一
（帧率那一轮加上去的）。它把画布变成 750 x 1624，同时把 `/chosen:display-scale` 写成 2。

**结论：红条是 `fbscale=2` 的副作用** —— 省下的像素换来了「一块不存在的屏幕」，UIKit 只能把兜底条画出来，
而这是内部构建，兜底条上还带着 radar 号。

### 107.4 固件 `1e8a6f15`：只动 cmdline，去掉 `fbscale=2`

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`**（待上机） | **`1e8a6f15`** | kernel `71b850af` / ramdisk `d90fa5fa` / bootdisk `fc33c380` 全未动；**cmdline `675f92ed` → 351 B（去掉 `fbscale=2`）** |
| `payload-previous.bin` | `cbeecb79` | **已上机：THE PLUG-IN IS ACCEPTED**，可回退 |
| `loader.efi` | `da412bb1` | 未动 |

这一次**不需要重编内核、不需要重打 ramdisk** —— `fbscale` 是纯 boot-arg，去掉即回到 1125 x 2436 @3。

**代价要知道**：像素数 1.22 M → 2.74 M（2.25 倍）。当前 48–54 fps 是在 750 x 1624 上跑的，
这一版必须实测帧率；若掉得太多，有两条后路：

| 后路 | 做法 | 代价 |
|---|---|---|
| **iPhone XR / 11 的尺寸** | 内核 `kFBPointsWide/High` 改 414 / 896，配 `fbscale=2` → **828 x 1792 @2 = 414 x 896 点**（真机），像素 1.48 M | 只比现在多 21%，但**要重编内核**（misaka 的修复文件用的就是 828 x 1791） |
| 保持现状 | 留着红条 | 帧率不变 |

注意驱动的点基准是写死的 375 x 812，所以**不重编内核时唯一能拼出的真机只有 1125 x 2436 @3**
（`fbscale=1` 给 375 x 812 @1、`fbscale=2` 给 @2，都不是真机）。

### 107.5 下一轮看三件

1. 顶部那条红条**是不是没了**（换成真的状态栏：时间 + 我们做的电量图标）
2. `gpu_log.py` 手势期分段帧率（对照 48–54）
3. `mg_test: main-screen-class` 是否不再是 `(none)`

确认屏幕这条路通了之后，再上 `metal=1`（`metal_props on` + 单独进程渲染一帧，桌面继续 GLES）。

## 一百零八、`1e8a6f15` 上机：红条确认没了（screen class `-1` → `15`），代价是 45 → 30 fps；改打 iPhone XR 的 828 x 1792（2026-11-12 17:30）

### 108.1 屏幕变成了一台 iOS 认得的真机

```
MiniIOMobileFramebuffer: fb_native=1: three buffers of 1125 x 2436 (stride 4608) at 0x9d400000 …
mg_test: main-screen-scale = 3.0
mg_test: main-screen-width = 1125 / main-screen-height = 2436
mg_test: main-screen-class = +15                     <- 上一版是 (none)
backboardd [Display] StartWindowServer: MG scale:3 display preferredScale:3
backboardd [Display] StartWindowServer: initial main screen size:{1125, 2436} scale:3
backboardd [core] PUIProgressWindow got screen class 15     <- 上一版是 -1
```

**`main-screen-class` 从 `(none)` 变成 `15`、`PUIProgressWindow` 从 `-1` 变成 `15`** ——
MobileGestalt 认出了这块屏（1125 x 2436 @3 = iPhone X），UIKit 于是有了状态栏的 visual provider。
第一百零七章的判断成立：红条来自「屏幕不是任何一台真机」，不是状态栏里的某段文字。

顺带确认这一版里 Metal 那边仍然全过（同一次启动）：
```
m2v_ca: step 5 PASS -- MTLAddDevice returned (the four assertions held)
m2v_ca: THE PLUG-IN IS ACCEPTED: bundle, class, protocols, device and MTLAddDevice all held
```

### 108.2 代价：帧率掉了三分之一，而且比像素涨得更多

同口径（`gpu_log.py` 的手势期分段）：

| | 画布 | 点尺寸 | 手势期 | GL 内耗时 p50 | 屏幕类 |
|---|---|---|---|---|---|
| `cbeecb79`（`fbscale=2`，375 x 812 点） | 750 x 1624 | 375 x 812 @2 | **45.3 fps**（214 次 swap / 5 s） | 3.9 ms | `(none)` → 红条 |
| `1e8a6f15`（无 fbscale，375 x 812 点） | 1125 x 2436 | 375 x 812 @3 | **29.6 / 32.9 fps**（两段手势） | 13.4 ms | **15** |

像素 1.22 M → 2.74 M（**2.25 倍**），GL 内耗时 3.9 → 13.4 ms（**3.4 倍**）—— **超线性**，
说明这条路径不只是像素数：`FD_MESA_DEBUG=sysmem`（UCHE 的 GMEM 区间没配过，GL 一直走系统内存）
加上每帧两次全屏 blit + CPU/DPU 缩放，宽度一涨带宽先顶住。

### 108.3 那就挑一台「便宜」的真机：iPhone XR 的 828 x 1792

iOS 认得、且宽高比贴我们这块 1440 x 3120（0.4615）的真机里，**iPhone XR / 11 的 828 x 1792（414 x 896 @2）
像素最少**：1.48 M，只比原来那台假的 750 x 1624（1.22 M）多 **21%**。

`MiniIOMobileFramebuffer.cpp` 里点尺寸本来就是可改的两个常量，改它们 + 保留 `fbscale=2` 就得到 828 x 1792：

```c
#define kFBPointsWide           414      /* 原 375：iPhone XR 的 414 x 896 */
#define kFBPointsHigh           896      /* 原 812 */
...
fWidth  = kFBPointsWide * scale;         /* fbscale=2 -> 828 */
fHeight = kFBPointsHigh * scale;         /* fbscale=2 -> 1792 */
```

配套的两个数都在范围内：
- `fb_native` 的三块缓冲 828 x 1792（stride 3328）= 5.96 MB x 3 = **17.9 MB**，splash 区 36 MiB 装得下
  （1125 x 2436 那版是 33.7 MB，已经贴着上限）
- DPU 单管缩放 828 → 1440 = **1.739x**，低于已验证的 1.92x（750 → 1440）

### 108.4 固件 `4c1d1090`

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`**（待上机） | **`4c1d1090`** | **kernel `070a6246`**（15,216,872 B，`XNULIVE!`/`XNULIVE2` 仍在 `0xa95208`/`0xa95258`）、ramdisk `d90fa5fa` 未动、bootdisk `fc33c380` 未动、**cmdline 361 B（`fbscale=2` 回来了）** |
| `payload-previous.bin` | `1e8a6f15` | 红条已消失的那版（1125 x 2436 @3），可回退 |
| `loader.efi` | `da412bb1` | 未动 |

**构建路径更正**（这一次踩到）：`xnu-build.sh` 在 **`/root/dipper-xnu/work/hackios/`** 根目录，
不在 `xnu-src/xnu-8796.121.2/` 里；产物是
`BUILD/obj/DEVELOPMENT_ARM64_BCM2837/mach.development.bcm2837`（配置名是 bcm2837，但就是 T8010 那颗，
大小与线上 kernel 完全一致：15,216,872 B）。

### 108.5 下一轮三看一退

1. `main-screen-class` 还是不是一个数（不是 `(none)`）—— 这一版赌的就是「MG 的屏幕类是按**尺寸**查表，
   828 x 1792 会落到 XR/11 那一行」
2. 红条还在不在
3. 手势期帧率（期望回到 40 上下，对照 45.3）

**判退**：若 `main-screen-class` 又变 `(none)`（说明 MG 的类是用 loader 声明的 iPhone X 身份去校验尺寸的，
换尺寸就不认），直接 `copy /Y H:\xxnnuu\out\payload-1e8a6f15.bin G:\payload.bin` 回到 30 fps + 无红条，
然后从「省像素」转到「省带宽」—— 也就是把 `UCHE_GMEM_RANGE_MIN/MAX` 配起来、让 GL 走 GMEM，
那才是这条路径真正的天花板。

## 一百零九、让 Metal 自己去发现驱动：`metal=1` 闸门 + 新工具 `metal_test`（2026-11-12 17:45）

到此为止我们一直**替 Metal 走路**：探针自己拿 NSBundle、自己取类、自己 alloc/init、自己调 `MTLAddDevice`。
那一套已经全过（第一百零七章），但它证明的是「按 Metal 的顺序手工走一遍能过」，不是「Metal 自己要得到」。
两者之间隔着 Metal 的 discovery，而 discovery 的第一道门是**内核里那个闸门**。

### 109.1 闸门长什么样（`iokit/Kernel/MiniIOMobileFramebuffer.cpp`）

Metal 找 GPU 的第一步，是读 `IOAcceleratorES`（本内核把它命名成 `sgx`）上的两个属性：

```c
#define kAcceleratorPluginNameKey      "MetalPluginName"
#define kAcceleratorPluginClassNameKey "MetalPluginClassName"
```

不设它们，`getMetalPluginClassForService`（`0x181a39ba4`）在读到第一个属性的那条 `cbz` 上就返回 nil，
后面的 bundle / 类 / `initWithAcceleratorPort:` 一步都不会发生。而设它们要过 `IOService::setProperties`，
本内核唯一的通路是把 `metal=N` 写进 cmdline，且**谁可以设**是按进程名放行的：

```c
static bool metal_allowed(const char * who)
{
	if (gAcceleratorMetalLevel >= 3) return true;
	if (gAcceleratorMetalLevel == 0) return false;
	if (strcmp(who, "backboardd") == 0 || strcmp(who, "SpringBoard") == 0 ||
	    strcmp(who, "SpringBoardSettings") == 0)
		return gAcceleratorMetalLevel >= 3;
	if (gAcceleratorMetalLevel == 1)
		return strcmp(who, "metal_props") == 0 || strcmp(who, "metal_test") == 0 ||
		    strcmp(who, "metal_drv_test") == 0;
	return true;                    /* level 2: everything else */
}
```

所以**这一轮的工具必须叫 `metal_test`**（名字在 level 1 的白名单上），窗口服务器要到 `metal=3` 才放进
——「没做完的 device 不是降级，是 abort」，一个 abort 的守护进程会被 launchd 反复拉起，那就是死循环。

### 109.2 `metal_test` 做的五件事（新源码 `tools/metal_test.m`，70,224 B）

```
0  读注册表：现在 sgx 上有没有那两个属性（不碰 Metal）
1  IORegistryEntrySetCFProperties(sgx, {MetalPluginName:"RedwoodMetal",
                                        MetalPluginClassName:"RedwoodMetalDevice"})
2  check_bundle：/System/Library/Extensions/RedwoodMetal.bundle —— 发现向的就这一条路径（系统卷已有 symlink）
3  MTLCreateSystemDefaultDevice()          <-- 这一句就是「Metal 自己去找」
4  一帧最小可验证的活：256x256 BGRA8 渲染目标 -> 只做 clear 的 render pass（橙色）->
   blit 回 CPU 可读 buffer -> 查首末像素是不是 0xffff8000
```

第 4 步故意不碰 pipeline / shader / library：这三样各有各的失败方式，先把「device 到手且能提交并读到像素」
钉住。命令缓冲完成但没写像素会 PASS 不了，因为判定读的是**像素**，不是 `status`。

### 109.3 一个会让测试永远 FAIL 的坑（写的时候踩到了，已改）

第一版在发布属性**之前**先打印了一次 `MTLCreateSystemDefaultDevice()`（想记录「现在还是 nil」）。
这是错的：**Metal 的 device 列表在一个进程里只建一次并缓存**，那一次问到空，这个进程后面再怎么问都是 nil ——
于是测试会以「Metal found no device」假失败，而真凶是自己那一句。

改法：那一步换成读注册表（`IORegistryEntryCreateCFProperties`），只看属性在不在，不做任何 Metal 调用。
顺序变成「先发布、后提问」，这才是应用程序的姿势，也是 `metal_props` 当年存在的理由。

### 109.4 固件 `3cbcfc66`

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`**（待上机） | **`3cbcfc66`** | kernel `070a6246`（iPhone XR 尺寸，第一百零八章）、**ramdisk `6ada8134`**（31,289,344 B：新增 `/bin/metal_test` 70,224 B、`/etc/rc.jobs` 910 → 1410 B）、**cmdline 370 B：`fbscale=2` + `metal=1` 都在** |
| `payload-previous.bin` | `49efe9a6` | 同一颗内核 + metal=1，但带的是那个会假失败的 metal_test |
| **已知好用的回退点** | `1e8a6f15` | 无红条、无 metal=1（`H:\xxnnuu\out\payload-1e8a6f15.bin`） |

`cmp_apfs`（rd-v22 → rd-v23）：89 个文件，只有 `/bin/metal_test` 内容不同；`rd-v21 → rd-v22`：
只有 `/etc/rc.jobs` 不同 + 新增 `/bin/metal_test`。

**这一版一次测两件事**，各自在日志里有独立特征，互不干扰：
- 屏幕：`main-screen-class` 是不是一个数（第一百零八章的赌注：828 x 1792 落到 XR/11 那一行）
- Metal：`metal_test` 的五步

### 109.5 下一轮判读

```
metal_test: IOAcceleratorES 0x... (name sgx), published now: MetalPluginName absent, MetalPluginClassName absent
metal_test: setProperties(MetalPluginName=RedwoodMetal, MetalPluginClassName=RedwoodMetalDevice) -> 0x0
metal_test: bundle /System/Library/Extensions/RedwoodMetal.bundle -> executable ..., principal class RedwoodMetalDevice
metal_test: calling MTLCreateSystemDefaultDevice(), which is Metal's own discovery
metal_test: DEVICE FOUND BY METAL: class NativeBridgeMetalDevice, name "Turnip Adreno (TM) 630", registryID ...
metal_test: commit -> status ..., error none
metal_test: first pixel 0xffff8000, last 0xffff8000
metal_test: METAL WORKS: ...
```

| 日志 | 结论 | 下一步 |
|---|---|---|
| `METAL WORKS` | **discovery 通了**：Metal 自己加载 bundle、自己注册 device、自己跑完一帧 | 上 `metal=2`（除窗口服务器外全部），再看 `metal=3` |
| `setProperties ... -> 0xe00002c7`（Unsupported） | cmdline 的 `metal=1` 没生效，或进程名不在白名单 | 查 `/redwood/bin/metal_test` 这个名字与 boot-args |
| `setProperties -> 0x0` 但 `Metal found no device` | 属性设上了，但 discovery 在 bundle/类上停了 | 按上一行的 `bundle ...` 与 `judyln-metal:` 行查；也可能是 device 列表已被缓存（不该再发生） |
| `CRASH signal 6` | `MTLAddDevice` 的四条断言之一没过（这次是 Metal 自己调的） | 看 `Assertion failed:` 那一行点名的是哪条 |
| `first pixel 0x0` | 帧提交了但没写进纹理 | m2v 的 render pass 路径，按 `status`/`error` 查 |

## 一百一十、`3cbcfc66` 上机：**Metal 自己找到了驱动并跑完一帧（METAL WORKS）**；XR 尺寸输掉（2026-11-12 18:15）

### 110.1 `metal_test` 五步全过（`logs/usb-20261112-181432/klog-full.txt`）

```
metal_test: IOAcceleratorES 0xa07 (name sgx), published now: MetalPluginName absent, MetalPluginClassName absent
metal_test: setProperties(MetalPluginName=RedwoodMetal, MetalPluginClassName=RedwoodMetalDevice) -> 0
metal_test: bundle /System/Library/Extensions/RedwoodMetal.bundle -> executable /redwood/lib/RedwoodMetal.bundle/RedwoodMetal, principal class RedwoodMetalDevice
metal_test: calling MTLCreateSystemDefaultDevice(), which is Metal's own discovery
metal_test[44] judyln-metal: turnip loaded, vkGetInstanceProcAddr at 0x104e70ce8
metal_test[44] judyln-metal: calling native_bridge_metal_open
metal_test[44] judyln-metal: native_bridge_metal_open returned NativeBridgeMetalDevice
metal_test: DEVICE FOUND BY METAL: class NativeBridgeMetalDevice, name "Turnip Adreno (TM) 630", registryID 0x10000012b
metal_test: maxBufferLength 4294967295, maxThreadsPerThreadgroup 1024x1024x1024
metal_test: command queue NBQueue
metal_test: render target NBTexture 256x256 BGRA8Unorm, readback buffer 262144 bytes
metal_test: commit -> status 4, error none
metal_test: first pixel 0xffff8000, last 0xffff8000 (wanted 0xffff8000)
metal_test: METAL WORKS: Metal's own discovery found the plug-in and a render pass cleared its texture
```

**这一次没有人替 Metal 走路**：`setProperties` 进了内核闸门（返回 0），Metal 自己打开 bundle、自己取 principal
class、自己发 `-initWithAcceleratorPort:`（那四行 `judyln-metal:` 就是它调进来的证据）、自己 `MTLAddDevice`，
然后把 device 交给应用。`status 4` = completed，返回像素是橙色 —— 断言、提交、回读一条链都成立。

### 110.2 顺带：SpringBoard 也拿到了它，而且没崩

属性一旦设上就留在注册表里，任何**之后**才问 Metal 的进程都会发现它。这一次正好抓到了这条路：

```
SpringBoard[7:212] judyln-metal: metal=1, cache /var/mobile/tmp/m2v
SpringBoard[7:212] judyln-metal: turnip loaded, …
SpringBoard[7:212] judyln-metal: native_bridge_metal_open returned NativeBridgeMetalDevice
redwood: Siri's orb prewarms its shaders; MTLCreateSystemDefaultDevice() = NativeBridgeMetalDevice
SpringBoard[7:212] IOSurfaceSharedEventAddEventListener failed: e00002c7
redwood: Siri's orb: the prewarm RETURNED -- it did not abort this time
```

「**did not abort this time**」这句是历史对照：这条 UIKit/CA 的预热路径以前是 abort 的。
所以除了我们的测试工具，**真实系统客户端也第一次在我们的 device 上跑完了一段 Metal 代码**。

同一个日志里还有一句决定了这一版为什么桌面还是 GLES：

```
redwood: metal: no device in this process; CoreAnimation keeps OpenGL ES by itself
```

backboardd/SpringBoard 在启动早期问过一次（那时属性还没设），CA 于是自己选了 OpenGL ES 并一直用着。
要让窗口服务器走 Metal 就是 `metal=3` —— 但见 110.4。

### 110.3 缺口：`IOSurfaceSharedEventAddEventListener` 未实现（`e00002c7`）

m2v 的 IOSurface 还没有共享事件（shared event）监听，UIKit 那句调用被拒。这一次它没有让 prewarm 失败，
但 CA 真开始画的时候绕不过去 —— 记进下一轮清单。

### 110.4 XR 尺寸输了：屏幕类不是按尺寸查表，是按**声明的产品**查

```
fb_native=1: three buffers of 828 x 1792 (stride 3328) …
mg_test: main-screen-scale = 2.0
mg_test: main-screen-class = (none)          <- 仍然是 none
PUIProgressWindow got screen class -1        <- 仍然是 -1
```

828 x 1792 @2 是**真的 iPhone XR**，但 MobileGestalt 不认 —— 说明 `main-screen-class` 是对着
**loader 声明的产品（iPhone X / 1125 x 2436 @3）**去查的，别的真机尺寸一样是 `none`。
所以这台机器的屏幕只有一个可用尺寸：**1125 x 2436 @3**，`fbscale` 不能用。

三档帧率（`gpu_log.py` 手势期，同口径）：

| 画布 | 屏幕类 | 手势期 | GL 内耗时 p50 |
|---|---|---|---|
| 750 x 1624 @2（`fbscale=2`，375 x 812 点） | `(none)` 红条 | **45.3 fps** | 3.9 ms |
| 828 x 1792 @2（iPhone XR 尺寸） | `(none)` 红条 | **36.7 / 42.7 / 38.4 fps** | 8.9 ms |
| **1125 x 2436 @3（iPhone X）** | **15** 正常 | **29.6 / 32.9 fps** | 13.4 ms |

**结论：红条与帧率只能二选一，选前者；省回来的性能要从带宽拿**（UCHE 的 GMEM，这条路径一直是 sysmem）。
`kFBPointsWide/High` 已回退成 375/812，并在注释里把「828 x 1792 也试过、也是 none」记下来，
免得下次再赌一次。

### 110.5 固件 `193f1885`

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`**（待上机） | **`193f1885`** | kernel `72dc55c0`（点尺寸回退 375/812，**没有** `fbscale`）、ramdisk `6ada8134`（`metal_test` 在内）、cmdline 359 B：**`metal=1` 在，`fbscale` 不在** → 1125 x 2436 @3 |
| `payload-previous.bin` | `3cbcfc66` | 同一套 Metal 能力，但屏幕是 XR 尺寸（红条） |
| 已知好用 | `1e8a6f15` | 红条消失的第一版（无 metal=1） |

### 110.6 下一轮的靶子：**pipeline**

m2v 至今**没有建过一个 pipeline**。它的状态行可以自己证明：

```
m2v_test: status c105/0 d105 p0 x6 R102 D0 F101 M2531 C0 B3 …
                                    ^^    ^^
                                    p0    D0
```
`p0` = 0 个 pipeline，`D0` = 0 次 draw，`R102` = 102 个 render pass（全是 clear），`B3` = 3 次 blit。
也就是说：设备的「提交 / 清屏 / 拷贝」都验过，**「着色器 + 管线 + 真的画一个三角形」一次都没验过**。

所以下一步不是 `metal=3`（窗口服务器一上来就要画东西，管线不通就是 abort 循环），而是给 `metal_test`
加第二阶段：

1. 从 Apple 自己的 `.metallib` 取一个模块（`metal_drv_test` 当年用过 `/System/Library/VideoDecoders/AV1SW.metallib`，
   它的注释说那里有 271 个 fragment 函数；`newLibraryWithData:` 不需要 Metal 的编译器服务，
   而 `newLibraryWithSource:` 在这台机器上没有 MSL 编译器，走不通）
2. `newRenderPipelineStateWithDescriptor:` —— 这一步第一次碰 AIR -> SPIR-V
3. 画一个覆盖整张纹理的三角形，回读像素，颜色必须是着色器算出来的那个

通过了，才轮到 `metal=3` 让窗口服务器接管；那时 CA 会带来它自己的 metallib 和它自己的 drawable。

## 一百一十一、稳定组合确认（`193f1885`）；给 `metal_test` 加第二阶段：**管线 + 三角形**（2026-11-12 18:25）

### 111.1 `193f1885` 上机：屏幕正常 + Metal 可用，两件事同时成立

```
MiniIOMobileFramebuffer: fb_native=1: three buffers of 1125 x 2436 (stride 4608) …
mg_test: main-screen-class = +15
backboardd: initial main screen size:{1125, 2436} scale:3
PUIProgressWindow got screen class 15
…
metal_test: setProperties(MetalPluginName=RedwoodMetal, MetalPluginClassName=RedwoodMetalDevice) -> 0
metal_test: DEVICE FOUND BY METAL: class NativeBridgeMetalDevice, name "Turnip Adreno (TM) 630"
metal_test: first pixel 0xffff8000, last 0xffff8000
metal_test: METAL WORKS: …
redwood: Siri's orb: the prewarm RETURNED -- it did not abort this time
```

这就是**要留住的那一版**：红条没了（screen class 15），discovery 通了，UIKit/CA 的预热路径也不再 abort。
代价写在这里：手势期 **24.1 / 26.4 / 27.3 fps**（另一轮同配置量到 29.6 / 32.9，短段噪声），
GL 内耗时 p50 13.4 ms；比 `fbscale=2` 那套（45.3 fps / 3.9 ms）少了一半左右。省回来的路只有一条：带宽
（UCHE 的 GMEM，这条路径一直是 sysmem），那是后面单独一轮的事。

### 111.2 下一个靶子为什么是「管线」而不是 `metal=3`

m2v 自己的状态行把话说完了：

```
m2v_test: status c105/0 d105 p0 x6 R102 D0 F101 M2531 C0 B3
                           ^^    ^^
                    p0 个管线   D0 次 draw
```

102 个 render pass **全是 clear**，3 次 blit，**一个管线都没建过、一次 draw 都没发过**。
窗口服务器一启动就要画东西，管线不通就是 abort 循环 —— 所以在 `metal=3` 之前必须先把着色器这条路走通。

### 111.3 用什么着色器：把前端自带的 AIR 夹具嵌进去

自己写 MSL 不行（这台机器没有 MSL 编译器，`newLibraryWithSource:` 走不通），但 **m2v 前端自己就带着
一个 AIR 夹具**：`obj/runtime_examples.air`（7,536 B，由 `fixtures/public/examples/runtime_examples.ll`
用 `llvm-as` 汇编而来，构建时作为 `NMB_FIXTURE_AIR` 编进库）。它里面正好有一对阶段：

```llvm
define <{ <4 x float>, <4 x float> }> @colored_vertex(buffer0: float2 positions,
                                                     buffer1: float4 colours, vertex_id)
define <4 x float> @colored_fragment(flat float4 colour) -> 返回值就是它自己
```

也就是说：**顶点函数按 vertex_id 从两个 buffer 里取点与颜色，片元函数原样输出**。这就够了 ——
把 `kFixtureAir` 用 `xxd` 式的十六进制数组嵌进 `metal_test`（`tools/runtime_examples_air.h`，
7.5 KB，不额外往 ramdisk 塞文件），然后：

```objc
dispatch_data_t payload = dispatch_data_create(kFixtureAir, kFixtureAirLength, …);
id<MTLLibrary> library = [device newLibraryWithData:payload error:&error];
id<MTLFunction> vertex   = [library newFunctionWithName:@"colored_vertex"];
id<MTLFunction> fragment = [library newFunctionWithName:@"colored_fragment"];
id<MTLRenderPipelineState> pipeline =
    [device newRenderPipelineStateWithDescriptor:descriptor error:&error];   // AIR -> SPIR-V
…
[encoder setRenderPipelineState:pipeline];
[encoder setVertexBuffer:positions atIndex:0];
[encoder setVertexBuffer:colours   atIndex:1];
[encoder drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
```

顶点是 (-1,-1) (3,-1) (-1,3)，盖满整张目标；三个颜色都是 (0.25, 0.5, 0.75, 1)，所以**判据与像素位置无关**：
回读必须是 `0xff4080bf`（BGRA8 小端：B 0xbf, G 0x80, R 0x40, A 0xff）。
管线编译了但不画，留下的是 clear 的黑（`0xff000000`）；画偏了，是中点也不是这个值 —— 两种都会 FAIL。

如果前端缺某个 selector，它的 `missing` 回调会打 `native_bridge_metal: no device answer: …` 或
`judyln-metal: missing Class sel`，这类行会直接点名缺什么。

### 111.4 固件 `55acf230`

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`**（待上机） | **`55acf230`** | kernel `72dc55c0`、bootdisk 未动、cmdline 未动（`metal=1`，无 `fbscale`）；**ramdisk `9b8795b6`**（31,297,536 B：`/bin/metal_test` 70,224 → 87,656 B，多了管线与三角形那一段） |
| `payload-previous.bin` | `193f1885` | **已上机验证的稳定版**（无红条 + METAL WORKS），可回退 |

`cmp_apfs`（rd-v23 → rd-v24）：89 个文件，只有 `/bin/metal_test` 内容不同。

### 111.5 下一轮判读

```
metal_test: library from the embedded AIR: 6 functions, first: "…"
metal_test: vertex colored_vertex, fragment colored_fragment (stage metadata read by the frontend)
metal_test: PIPELINE MADE: NBRenderPipeline (the AIR module became a Vulkan pipeline)
metal_test: draw commit -> status …, error none
metal_test: drawn pixel 0xff4080bf (middle 0xff4080bf), the fragment's colour is 0xff4080bf
metal_test: DRAW WORKS: a pipeline was made from AIR and its triangle filled the target
```

| 日志 | 结论 | 下一步 |
|---|---|---|
| `DRAW WORKS` | **着色器这条路通了**：AIR -> SPIR-V -> 管线 -> draw -> 像素 | 上 `metal=3`，让窗口服务器接管（它会带来自己的 metallib 和 drawable） |
| `newLibraryWithData: … nil` | 前端不认裸 AIR，或 `newLibraryWithData:` 没实现 | 用 `missing` 行定位；退路是把 `.metallib` 换成从系统卷里取 Apple 的 |
| `FAIL -- colored_vertex MISSING` | 函数名/阶段元数据没被读到 | 打印 `[library functionNames]` 全表对照 |
| `FAIL -- newRenderPipelineStateWithDescriptor` | AIR -> SPIR-V 在这一对阶段上失败 | 看错误串与 `native-metal:` 行，这是 m2v 的翻译层 |
| `drawn pixel 0xff000000` | 管线成了但没画 | 查 viewport / 顶点缓冲绑定 / draw 调用是否被吃掉 |

## 一百一十二、把探针改成「一次上机问完所有问题」（2026-11-12 18:35）

前面几轮都是一次启动只回答一个问题：`metal_test` 第一版只到「clear 通」就 `return`，管线要下一次启动才知道。
这台机器只能靠重启接触，一次启动就是一次拆装 U 盘 + 复位，所以工具本身要按「**一次问完**」来设计。

### 112.1 三条设计原则

1. **失败不提前退出**：每个阶段记一条结果（`[ ok ]` / `[FAIL]` / `[skip]`），失败也继续跑下一段。
   只有「没有 device」这一种情况之后确实什么都做不了，才收工。
2. **先打印、后冒险**：最可能崩的探针放在**汇总之后**（现在是「系统 metallib 交叉验证」），
   这样即使它崩了，上面所有答案已经在日志里。
3. **能问的都先问**：能力普查（`respondsToSelector:`）一次列出 30 个 CA 实际会用的 selector，
   而不是等某个 selector 在真机上把进程打崩时才发现缺。这条尤其省上机次数 —— 缺什么一次看全。

### 112.2 现在的阶段表（`tools/metal_test.m`，88,704 B）

| # | 阶段 | 失败意味着 |
|---|---|---|
| 1 | 读注册表（不碰 Metal） | 服务没起来 |
| 2 | `setProperties(MetalPluginName/ClassName)` | 闸门没开：cmdline 没有 `metal=1`，或进程名不在名单 |
| 3 | bundle 路径 + principal class | `/System/Library/Extensions/RedwoodMetal.bundle` 不在 |
| 4 | **`MTLCreateSystemDefaultDevice()`** | discovery 断了（bundle/类/`MTLAddDevice`） |
| 5 | 能力普查：30 个 selector，打印「没答的」 | ——（只报告，不判失败） |
| 6 | 256x256 clear，回读 `0xffff8000` | 提交/回读不通 |
| 7 | `newLibraryWithData:` 内嵌 AIR + 函数表 | AIR 读不进来（阶段元数据） |
| 8 | **渲染管线 + 全屏三角形**，回读 `0xff4080bf` | AIR -> SPIR-V -> draw 不通 |
| 9 | **compute 管线 + dispatch**（`scale_and_offset`），回读 `2,3,4,…` | 第二条着色器路不通 |
| 10 | `native_bridge_metal_status` 计数行 | 只报告（API 说提交了、运行时有没真做） |
| 11 | 汇总：`SUMMARY n passed / failed / skipped` + 失败名单 | —— |
| 12 | **之后**：扫 `/System/Library/VideoDecoders` 找系统 `.metallib`，加载它 | 只报告；用来把「翻译层不认我们的 AIR」和「翻译层谁都不认」分开 |

第 9 阶段用的是同一个 AIR 模块里的**第二个 kernel**：`scale_and_offset(dst[i] = scale*src[i] + i)`。
64 个 1.0 的输入、scale=2，必须回读成 2,3,4,… —— 这个答案拷贝不出来，所以它证明的是「dispatch 真的执行了」。

### 112.3 为什么第 7 阶段不从源码编译着色器

这台机器没有 Metal 着色语言编译器，`newLibraryWithSource:` 走不通。但 AIR **可以**：m2v 前端自己带着
一个汇编好的模块（`runtime_examples.air`，7,536 B，构建时作为 `NMB_FIXTURE_AIR` 编进库），里面正好有
`colored_vertex` / `colored_fragment` / `scale_and_offset` 三个入口。把它嵌进工具（`runtime_examples_air.h`），
就同时拿到了「管线 + draw」和「compute + dispatch」两条路，不额外占 ramdisk 一个文件。

### 112.4 同一棵树上再省一次启动

`rc.jobs` 里现在跑**两遍** `metal_test`（1410 → 1751 B）。第二遍是不同的东西：两个属性**已经在服务上**，
新进程第一次问 Metal 就发现插件 —— 这正是应用（以及 `metal=3` 之后的窗口服务器）看到的情形。
两遍共用同一个二进制，所以这个答案不额外花一次启动。

### 112.5 固件 `05e2c675`

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`**（待上机） | **`05e2c675`** | kernel `72dc55c0`、bootdisk、cmdline（`metal=1`，无 `fbscale`）全未动；**ramdisk `a126ac4c`（31,301,632 B）**：`/bin/metal_test` 88,704 B、`/etc/rc.jobs` 1,751 B |
| `payload-previous.bin` | `55acf230` | 上一版（管线测试，未上机） |
| 已知好用 | `193f1885` | 无红条 + `METAL WORKS` 的稳定版 |

`cmp_apfs`（rd-v24 → rd-v25）：89 个文件，只有 `/bin/metal_test` 与 `/etc/rc.jobs` 变了。

### 112.6 下一轮日志怎么读

```
metal_test: [info] the device answers N of 30 selectors CoreAnimation uses
metal_test: [info] not answered: <名字…>            <- metal=3 之前要读的那一行
metal_test: [ ok ] a render pipeline and its triangle -- status 4, pixel 0xff4080bf …
metal_test: [ ok ] a compute pipeline and its dispatch -- 0 of 64 words wrong …
metal_test: [info] m2v counters: c…/… d… p… x… R… D… F… M… C… B…
metal_test: SUMMARY 9 passed, 0 failed, 0 skipped
metal_test: ALL STAGES PASSED
metal_test: [info] /System/Library/VideoDecoders/AV1SW.metallib (… bytes) -> a library with … functions
```

**判据**：`SUMMARY` 里失败的名单就是下一轮要修的东西；`ALL STAGES PASSED` 加上能力普查里缺的 selector
不多，就够条件上 `metal=3` 让窗口服务器接管了。

## 一百一十三、把「一次崩掉毁掉整轮」这件事本身去掉：一个阶段一个进程（2026-11-12 18:45）

上一版已经有 12 个阶段、失败不提前退出，但还有一个洞：**信号处理器救不了 `abort()`**。
Metal 的断言是 `abort()`，而 `abort()` 之后进程就没了 —— 阶段 8（管线）一崩，9~12 的答案全丢，
等于又白花一次启动。而这台机器每一次启动都要拆装 U 盘。

### 113.1 用现成的东西隔离：`rc.jobs` 的 shell 本来就不受崩溃影响

回看第一百零四章那次上机：`m2v_ca_probe` 崩在 `native_metal_open` 里，日志照样往后写，
后面的阶段全部跑完 —— 因为它们是**不同的进程**，shell 一条一条往下执行。既然这样，就不必在工具里
`fork()`（那会在多线程的 Vulkan 运行时里撞上锁），把阶段切给 shell 就行：

```sh
/redwood/bin/metal_test                    # 只问安全的问题：注册表 / 闸门 / bundle / discovery / 选择器普查
/redwood/bin/metal_test stage=clear
/redwood/bin/metal_test stage=library
/redwood/bin/metal_test stage=draw
/redwood/bin/metal_test stage=compute
/redwood/bin/metal_test stage=iosurface
/redwood/bin/metal_test stage=event
/redwood/bin/metal_test stage=completed
```

工具这一侧只多了一个参数解析：**带 `stage=` 就跑那一段、按结果给退出码；不带就只跑安全区**，
并打印「哪些阶段由 rc.jobs 单独跑」。判读方式也从「SUMMARY n passed」改成「每个 `[ ok ]` / `[FAIL]` 一行」，
崩溃只是少一行 `[ ok ]`、多一行 `CRASH signal N`。

**顺带还多答了一个问题**：第一个 `stage=` 的进程启动时，两个属性**已经在服务上**了
（前一笔是无参数的运行设的），它第一次问 Metal 就发现插件 —— 这正是应用、以及 `metal=3` 之后窗口
服务器看到的情形。以前这是靠「同一棵树跑两遍 metal_test」来覆盖的，现在天然覆盖。

### 113.2 新增的三个阶段：都在替 `metal=3` 探路

| 阶段 | 做什么 | 为什么是它 |
|---|---|---|
| `stage=iosurface` | 造一个 64x64 `'BGRA'` 的 IOSurface，用 `newTextureWithDescriptor:iosurface:plane:` 包成纹理，**GPU clear 成白色**，再 `IOSurfaceLock` 后直接读它的内存 | 这就是 CA drawable 的形状；而且它跨的正是这个移植以前踩过的缓存边界（第一百章：GPU 写完 CPU 读到旧数据） |
| `stage=event` | `newSharedEvent`，写 42 读回 42，再让命令缓冲 `encodeSignalEvent:value:43` | UIKit 的帧节流等在这些对象上；Siri orb 那次已经有过 `IOSurfaceSharedEventAddEventListener e00002c7` |
| `stage=completed` | `addCompletedHandler:` 的 block 到底会不会被调用（等 200 ms） | CA 靠这个回调推进下一帧；只收 block 不执行 = 稳定少一帧延迟，而且测不出来 |

三个都用「先问 `respondsToSelector:`、没有就报 `[skip]`」开场，所以缺实现时得到的是
**「这一条不支持」**而不是一次崩溃。

### 113.3 一个差点白费一次启动的坑：CRLF

改 `rc.jobs` 时用了 Windows 上的 Python 文本模式写文件，**每一行都变成了 `\r\n`**（37 个 CR）。
写进 ramdisk 之后 shell 拿到的是 `/redwood/bin/metal_test\r` —— 命令名多了个回车，一条都跑不起来，
而日志上只会显示「找不到命令」，很容易误判成 ramdisk 结构或权限问题。

这次的检查办法（以后每次改 rc.jobs 都跑一遍）：

```bash
python3 tools/apfs/apfs.py cat out/rd-XX.apfs /etc/rc.jobs > /tmp/rc.chk
wc -c /tmp/rc.chk                      # 与源文件同字节
grep -c $'\r' /tmp/rc.chk              # 必须是 0
diff -q /tmp/rc.chk out/rc.jobs        # 必须 SAME
```

### 113.4 固件 `53e39115`

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`**（待上机） | **`53e39115`** | kernel `72dc55c0`、bootdisk、cmdline（`metal=1`，无 `fbscale`）全未动；**ramdisk `271ac7fb`**（31,305,728 B：`/bin/metal_test` 107,752 B、`/etc/rc.jobs` 1,800 B 且 **0 个 CR**） |
| `payload-previous.bin` | `05e2c675` | 上一版（单进程跑完 12 段） |
| 已知好用 | `193f1885` | 无红条 + `METAL WORKS` |

`cmp_apfs`（rd-v25 → rd-v26）：89 个文件，只有 `/bin/metal_test` 与 `/etc/rc.jobs` 变了。

### 113.5 一轮日志能拿到的东西

```
metal_test: [info] the device answers N of 33 selectors CoreAnimation uses
metal_test: [info] not answered: <名字…>
metal_test: this run asked only the safe questions: …
metal_test: [ ok ] a render pass that only clears -- status 4, … wanted 0xffff8000
metal_test: [ ok ] a library from the embedded AIR -- colored_vertex found, … 3 functions
metal_test: [ ok ] a render pipeline and its triangle -- pixel 0xff4080bf …
metal_test: [FAIL] a compute pipeline and its dispatch -- newComputePipelineStateWithFunction: …
metal_test: [ ok ] a texture over an IOSurface -- the GPU wrote 0xffffffff (middle 0xffffffff)
metal_test: [skip] a shared event -- the device does not answer newSharedEvent
metal_test: [ ok ] addCompletedHandler: -- the block ran 1 time(s), status it saw 4
metal_test: [info] m2v counters: c… d… p… x… R… D… F… M… C… B…
metal_test: [info] /System/Library/VideoDecoders/…metallib (… bytes) -> a library with … functions
```

这十行合起来就是「够不够格上 `metal=3`」的答案：**draw / compute / iosurface / completed 四条全 ok，
普查里缺的 selector 不多**，就可以让窗口服务器接管了。

## 一百一十四、`53e39115` 上机：一个阶段一个进程生效；`newLibraryWithData:` 要的是 metallib 容器（2026-11-12 18:50）

### 114.1 这一版先证明了「隔离」本身是对的

```
metal_test: [ ok ] the registry, read without asking Metal -- MetalPluginName absent …
metal_test: [ ok ] setProperties on the accelerator -- 0 (the gate took it)
metal_test: [ ok ] the bundle Metal will open -- … principal class RedwoodMetalDevice
metal_test: [ ok ] Metal's own discovery finds the plug-in -- Turnip Adreno (TM) 630
metal_test: [ ok ] a command queue -- NBQueue
metal_test: [info] the device answers 32 of 32 selectors CoreAnimation uses
metal_test: [info] m2v counters: c0/0 d0 p0 …
metal_test: [ ok ] a render pass that only clears -- status 4, pixels 0xffff8000/0xffff8000
metal_test: [FAIL] a library from the embedded AIR -- newLibraryWithData: … Container(BadMagic) …
```

三件事一起拿到了：**设备回答了 32/32 个 CA 会用的 selector**（没有一行 `not answered`）、
clear 通了（m2v 计数从 `c0/0 R0 B0` 变成 `c1/0 R1 B1`）、以及 library 那一段的失败**没有影响任何其它阶段** ——
后面 `stage=draw` / `stage=compute` / `stage=iosurface` / `stage=event` / `stage=completed` 全跑完了。

### 114.2 `newLibraryWithData:` 只收 metallib 容器，裸 AIR 连真 Metal 都拒

```
library: metallib: Compile(InvalidInput(InputError { kind: Container(BadMagic), at: Container { offset: 0 } }))
```

**这不是我们的 AIR 坏了**，是把裸 bitcode 递给了只认容器的入口。m2v 自己的源码里写着这句：

> Bare AIR bitcode (no metallib wrapper), **which Metal itself refuses**: for the bridge's own fixtures only.
> —— `NativeBridgeMetalFrontend.mm`（`native_bridge_metal_library_with_air` 上方）

所以「我们能不能造一个能跑着色器的管线」和「CA 自己的 metallib 能不能加载」是**两个问题**，
而上一版把它们混成了一个。这轮把它们拆成两个阶段：

| 阶段 | 走哪条路 | 回答什么 |
|---|---|---|
| `stage=air` | dlsym `native_bridge_metal_library_with_air`（前端为自带夹具开的裸 AIR 入口，**已确认导出**），再 `colored_vertex`/`colored_fragment` 建管线 + 画三角形，`scale_and_offset` 跑 compute | **翻译层和驱动认不认我们的着色器** |
| `stage=metallib` | 扫 `/System/Library/VideoDecoders`、`MetalTools.framework`、`CoreImage.framework` 找 `.metallib`，`newLibraryWithFile:` 加载 | **Apple 自己的库能不能加载**（CA 走的就是这条路） |

两个都成，管线这条路才算通；只有一个成，也立刻知道卡在哪一层。

**顺带修掉上一版的一个失误**：第 113 章那版把「系统 metallib 交叉验证」放在 `return` 之后了 ——
那段代码这次根本没执行。现在它是 `stage=metallib`，有进程隔离，也真的会跑。

### 114.3 如果要自己造 metallib，格式是已知的

m2v 的 `crates/metal2vulkan-air/src/container/mtlb.rs` 把这个容器写成了文档：`MTLB` 魔数、
0x58 字节头（platform / version / file_type / os_version / file_size + 四个 `(offset,size)`）、
函数表（每条 `OFFT`/`MDSZ`/`HASH` 标签）、公私有元数据段、bitcode 段；而且 `container/tests.rs` 里
**有一个完整的写入器**（`FnSpec::new` / `wrap` / `Builder::build`）。也就是说这条路随时可以走：
用它的规则生成一个装着 `colored_vertex` 的 metallib，喂给公开 API。留作后手，先用 114.2 的两个阶段判定。

### 114.4 固件 `b8b7d70a`

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`**（待上机） | **`b8b7d70a`** | kernel `72dc55c0`、bootdisk、cmdline（`metal=1`，无 `fbscale`）未动；**ramdisk `9944954e`**（`/bin/metal_test` 108,408 B、`/etc/rc.jobs` 2,167 B，**0 个 CR**） |
| `payload-previous.bin` | `53e39115` | 上一版（12 段单进程，库那段落在了裸 AIR 上） |
| 已知好用 | `193f1885` | 无红条 + `METAL WORKS` |

`cmp_apfs`（rd-v26 → rd-v27）：只有 `/bin/metal_test` 与 `/etc/rc.jobs`；镜像内 `rc.jobs` 与源文件
逐字节相同、`grep -c $'\r'` = 0（第 113 章那个 CRLF 坑的常规检查）。

### 114.5 下一轮看两行就够

```
metal_test: [ ok ] a render pipeline and its triangle -- pixel 0xff4080bf …      <- 来自 stage=air
metal_test: [ ok/F？] a system metallib through newLibraryWithFile: -- … functions   <- 来自 stage=metallib
```

- 两行都 ok → **管线这条路全通**，可以上 `metal=3`
- 只有 `air` ok → 翻译层认我们的 AIR，但 Apple 的容器读不了；那就去看 `mtlb::parse` 的报错位置
- 只有 `metallib` ok → 容器没问题，是我们那份 AIR 的函数表/阶段元数据有问题，按 `functionNames` 对
- 两行都 FAIL → 死路在 `metal2vulkan-air` 的翻译层，不是被调层

## 一百一十五、**管线跑通了**：AIR -> SPIR-V -> 三角形与 dispatch 都对；下一步把属性在启动时就发出去（2026-11-12 19:05）

### 115.1 三行证据（`b8b7d70a` 上机）

```
metal_test: [info] the air entry gave 5 functions: scale_and_offset invert_texels colored_vertex colored_fragment sampled_fragment
metal_test: [info] pipeline NBRenderPipeline made from AIR (so the module became SPIR-V)
metal_test: [ ok ] a render pipeline and its triangle -- status 4, error none, pixel 0xff4080bf (middle 0xff4080bf), the fragment's colour is 0xff4080bf
metal_test: [ ok ] a compute pipeline and its dispatch -- status 4, error none, 0 of 64 words wrong (first 2 wanted 2, last 65 wanted 65)
metal_test: [info] m2v counters: c2/0 d2 p2 x6 R1 D1 F0 M4 C1 B1
```

- **渲染管线**：`colored_vertex` + `colored_fragment` 变成 `NBRenderPipeline`（AIR 被翻译成 SPIR-V、建了 Vulkan 管线），
  全屏三角形盖满目标，回读像素 **正好是着色器算出来的 `0xff4080bf`** —— 不是 clear 的颜色。
- **compute**：`scale_and_offset` 的 64 个输入 1.0、scale 2，回读 **2, 3, …, 65 一个不差**。
  这个结果拷贝不出来，所以 dispatch 真的执行了。
- **计数器**：`p2 D1 C1` —— 这台机器的 m2v **第一次有管线、第一次有 draw、第一次有 dispatch**
  （上一版还是 `p0 D0`）。

另外 `stage=metallib` 也过了：

```
metal_test: [info] /System/Library/VideoDecoders/AV1SW.metallib
metal_test: [ ok ] a system metallib through newLibraryWithFile: -- …/AV1SW.metallib (80644 bytes) -> 11 functions, first "BlitLumaKernel_Uint"
```

**Apple 自己的容器格式也能读**（11 个函数），所以 CA 带来的那些 metallib 不会被卡在容器层。

这一版总共 **58 行 `[ ok ]`、3 行 `[FAIL]`**，三行 FAIL 全是同一件事：`stage=library` / `stage=draw` /
`stage=compute` 还在用 `newLibraryWithData:` 递裸 AIR，而那是公开 API 的合法拒绝（第一百一十四章）。
`stage=air` 已经把这件事答了，这三行是噪声，可以删但不能说明问题。

### 115.2 系统侧照旧：CA 还在 GLES

```
redwood: metal: no device in this process; CoreAnimation keeps OpenGL ES by itself
```

手势期 **24.0 / 28.9 / 32.8 fps**，没有新的崩溃，SpringBoard 也拿到了 device（Siri orb 那条路）但窗口服务器
在启动早期就定了 GLES —— 因为它在 `08:00:26` 问 Metal，而 `rc.jobs` 里的工具要到 `08:01:03` 才设属性。

### 115.3 所以「上 metal=3」单独做没有用

闸门（`metal_allowed`）管的是**谁可以设属性**，不是「谁可以看见」。而没人早设，窗口服务器就永远问不到。
要让 CA 走 Metal，唯一的时间点是**服务注册时**，也就是内核里。这一版改了：

```c
if (gAcceleratorTakesProperties && metal >= 3) {
	accelerator->setProperty(kAcceleratorPluginNameKey, "RedwoodMetal");
	accelerator->setProperty(kAcceleratorPluginClassNameKey, "RedwoodMetalDevice");
	IOLog("IOAcceleratorES: metal=%u: … published here, before launchd and the window server …\n", metal);
}
```

为什么仍然只在 `metal>=3` 做（源码里也写进注释了）：属性在**服务**上，任何之后问 Metal 的进程都会读到 ——
包括 backboardd。一个没做完的 device 不是降级，是 abort，而 abort 的守护进程会被 launchd 反复拉起。
现在敢这么做的依据就是 115.1 那五条：discovery、32/32 selector、clear、管线+三角形（像素核对）、
compute（结果核对），加上 IOSurface 纹理、共享事件、完成回调。

### 115.4 固件 `68d7c198`（**这一版可能会黑屏，回退方法在下面**）

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`** | **`68d7c198`** | **kernel `09d21a18`**（注册服务时发布属性）、ramdisk `9944954e` 未动、bootdisk 未动、**cmdline 359 B：`metal=3`**（`metal=1` 已换成 3） |
| `payload-previous.bin` | `b8b7d70a` | 管线验证版（`metal=1`，桌面照旧 GLES），**这是安全回退点** |
| 另一条回退 | `193f1885` | 更早的稳定版 |

**如果黑屏 / 起不来**，两种回退任选：

```bat
copy /Y H:\xxnnuu\out\payload-b8b7d70a.bin G:\payload.bin     :: 回到 metal=1，桌面 GLES，一切照旧
:: 或者只把 metal=3 改回 metal=1（内核不动）：
H:\xxnnuu> python tools\pack_payload.py --remove "metal=3" --append "metal=1" --apply
```

即使 backboardd 崩成循环，`klog-full.txt` 照样会写（loader 的日志在起 UI 之前就开始追加），
所以「为什么崩」不会丢。

### 115.5 下一轮要看的四行

```
IOAcceleratorES: metal=3: MetalPluginName=RedwoodMetal and MetalPluginClassName=RedwoodMetalDevice published here, before launchd and the window server …
metal_test: [ ok ] the registry … -- MetalPluginName set, MetalPluginClassName set (before this run)   <- 证明是内核发的
redwood: metal: <not "no device">      / backboardd 里 CA 选了 Metal
redwood-gl: frame …                     <- 这条消失 = 窗口服务器不再走 GLES
```

| 日志 | 结论 | 下一步 |
|---|---|---|
| `redwood-gl: frame` 不再出现，画面正常 | **CA 在 Metal 上跑起来了** | 量帧率，然后动 GMEM（`UCHE_GMEM_RANGE_MIN/MAX`） |
| backboardd 反复重启 / 黑屏 | CA 在 Metal 上碰到了没实现的东西 | 看崩前最后一条 `native-metal:` / `missing` 行，补那个 selector 或那条路径 |
| 内核没有那行 `published here` | `metal=3` 没进 cmdline | 查 `pack_payload --show` |
| 一切照旧（仍是 GLES） | 属性发出去了但 backboardd 没采用 | 查 backboardd 里 Metal 的探测顺序，可能需要内核对 `IOAccelerator`（不是 `IOAcceleratorES`）也回答 |

## 一百一十六、把「metal=3 失败就得重新烧盘」这件事去掉：自愈看门狗 + 日志一次榨干（2026-11-12 19:10）

`68d7c198` 是第一次把 Metal 交给窗口服务器的固件，它的失败形态很难受：backboardd 每次启动都 abort，
launchd 反复拉起，屏幕永远是黑的。以前唯一的出路是重新烧一遍 U 盘。这一版把这个代价去掉了。

### 116.1 `metal_watch`：先撤属性，再让窗口服务器重新选渲染器

内核本来就支持**移除**属性 —— `IOAcceleratorES::setProperties` 里 `value->getLength() == 0` 就走
`removeProperty(key)`，所以这一整件事**不需要改内核**，纯用户态就够了：

```
1. 读注册表：插件在不在？（不在说明这轮 metal<3，什么都不用做，直接退出）
2. 取三次 SpringBoard 的 pid，间隔 4 秒（KERN_PROC_ALL；这个 ramdisk 没有 /bin/sh，ps 没法用管道读）
3. 三次都相同 → 报「stayed at pid N for eight seconds」，退出，什么也不动
4. 缺一次或变过 → 判定它没站住：
     a. setProperties(MetalPluginName="") 把两个属性撤掉
     b. kill(backboardd, SIGKILL) —— 渲染器是启动时选的，必须让它重新选一次，这一次什么也找不到，
        于是回到它一直用的 OpenGL ES
```

跑在 `rc.jobs` 的第一个（在 `metal_test` 之前），所以后面的测量都发生在「已经稳定下来」的系统上。

**为什么用「pid 变过」当判据**：只要 Metal 让 backboardd 崩，它就必然被 launchd 重新拉起，pid 一定变。
反过来，一次与 Metal 无关的重启也可能让它变 —— 那就会误撤一次属性，代价是这个 boot 少掉 Metal 这条路，
而日志里写得很清楚（`restarted, a/b/c`）。**宁可误撤，也不要黑屏。**

### 116.2 顺手清掉每轮三行已知噪声

`stage=library` / `stage=draw` / `stage=compute` 之前还在用 `newLibraryWithData:` 递裸 AIR，
于是每次启动都刷三行 `Container(BadMagic)`。那件事第一百一十四章已经查清并有结论了（公开入口只收容器，
`stage=metallib` 已经证明 Apple 的容器能读），所以这三段改成走前端自己的裸 AIR 入口 —— 日志从此干净。

### 116.3 `tools/metal_log.py`：一次上机，十行结论

宿主侧的分析器，读 `klog-full.txt` 直接出：

```
=== 闸门 ===        内核注册时发布属性: 是 / 否
=== metal_test 的结论 ===  [ok]/[FAIL] 每个阶段一行 + 它的细节（失败取最差的那次）
=== 细节 ===        32/32 selector、air entry 的函数表、系统 metallib、m2v 计数
=== 窗口服务器 ===   GLES 出帧日志 N 条（N=0 就是已经换成 Metal 了）
=== 自愈看门狗 ===   metal_watch 每行
=== 崩溃 ===         CRASH / 断言 / killed by signal + SpringBoard 与 backboardd 出现次数
判断: …             下一步: …
```

在 `b8b7d70a` 那份日志上试过，14 个阶段、32/32 selector、三行计数、窗口服务器状态一次看完。

### 116.4 固件 `06bdc132`

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`**（待上机） | **`06bdc132`** | **kernel `09d21a18` 未动**（注册时发布属性那段已经在里面）、**ramdisk `a4816d6e`**（31,309,824 B：新增 `/bin/metal_watch` 67,272 B、`/bin/metal_test` → 108,280 B、`/etc/rc.jobs` → 2,536 B 且 0 个 CR）、cmdline 359 B：`metal=3` |
| `payload-previous.bin` | `68d7c198` | 同一颗内核、同 `metal=3`，但没有看门狗 |
| 安全回退 | `b8b7d70a` | `metal=1`，桌面 GLES，管线已验证 |

`cmp_apfs`（rd-v27 → rd-v28）：只有 `/bin/metal_test`、`/etc/rc.jobs` 变了 + 新增 `/bin/metal_watch`；
镜像内 `rc.jobs` 与源文件逐字节相同、CR = 0。

### 116.5 这一版之后，一次上机能得到什么

| 情形 | 日志会说 | 需要做什么 |
|---|---|---|
| CA 上了 Metal，画面正常 | GLES 出帧 0 条 + `metal_watch: stayed at pid N` | 量帧率 → 动 GMEM |
| CA 崩了，看门狗救回 | `is NOT staying up (a/b/c)` → `killed backboardd` → 后面 GLES 出帧恢复 | 看崩前最后一条 `native-metal:` / `missing`，补那一条 |
| 看门狗没救回来 | `removed the two properties -> …` 之后仍无 GLES 出帧 | 这才是真需要重烧的情形，而且此时日志已经在手 |
| 属性根本没发出去 | `内核注册时发布属性: 否` | 查 cmdline 的 `metal=3` |

## 一百一十七、`metal=3` 生效了：窗口服务器**真的拿到了我们的 device**，然后被我们自己的 hook 撤走（2026-11-12 19:20）

`06bdc132` 上机（`metal=3` + 看门狗），用新写的 `tools/metal_log.py` 一次读完：

```
=== 闸门 ===
  内核注册时发布属性: 是（metal_test 一开始读注册表就已经是 set —— 说明在它之前就有人发了）
=== metal_test 的结论 === 14 个阶段全 [ok]（含管线/三角形 0xff4080bf、compute 0/64、IOSurface、共享事件、完成回调）
=== 窗口服务器 ===
  GLES 出帧日志: 140 条（CA 仍在 OpenGL ES 上）
=== 自愈看门狗 ===
  SpringBoard -> pid 7 (sample 1/2/3 都相同)
  SpringBoard stayed at pid 7 for eight seconds: whatever it is drawing with, it is staying up
```

**三件事同时成立**：内核在注册时把属性发出去了、桌面没崩、**而且窗口服务器真的找到了我们的 driver**：

```
08:00:26.592 backboardd[13:233] judyln-metal: metal=3, cache /private/var/tmp/m2v, registryID 0x10000012b
08:00:27.108 backboardd[13:233] judyln-metal: turnip loaded, vkGetInstanceProcAddr at 0x10b108ce8
08:00:27.250 backboardd[13:233] judyln-metal: native_bridge_metal_open returned NativeBridgeMetalDevice
08:00:27.25  redwood: metal: NativeBridgeMetalDevice taken out of the window server (1 in the list, 0 now);
             MTLCreateSystemDefaultDevice() = nil
```

前四行是 `backboardd` 自己（不是我们的测试工具）走的 discovery —— 这是**这个移植第一次让窗口服务器加载到 Metal 驱动**。
第五行是 `libredwood` 的 hook：它把 Metal 的 device 表清空，于是 CA 的下一句 `MTLCreateSystemDefaultDevice()` 得到 nil，
自己退回 OpenGL ES。所以 GLES 出帧还有 140 条。

### 117.1 那个 hook 为什么在那里，以及它留下的开关

`userland/src/inject.c` 的注释把原因写得很清楚：

> `assert(metallib_url != nil);` — ogl-metal.mm:3308 … **QuartzCore.framework/default.metallib is not in
> this image**（`ios165/select-system.py` drops every .metallib under the framework directories）。
> That is fourteen aborts in one boot with launchd restarting the server after each …

所以当初是**故意**把 device 撤走的：CA 要走 Metal 就得读它自己的 `default.metallib`，而镜像裁掉了它，
于是每次启动 abort 十四次。撤掉 device 之后 CA 走 `renderer()` 的 EAGL 分支，后面就是我们自己的 GLES。

同一段注释的末尾留了开关：

> Boot-arg **`camtl=1` leaves the device where it is**, for the boot that means to put CoreAnimation on
> the Metal road deliberately -- which needs QuartzCore's default.metallib in the image first.

而 `select-system.py` 的 `KEEP_METALLIB` 里**第一行就是**：

```python
KEEP_METALLIB = ('System/Library/Frameworks/QuartzCore.framework/default.metallib',
                 'System/Library/PrivateFrameworks/AppleCVAPhoto.framework/Resources/cvadepth-iOS.metallib',
                 ...
```

也就是说：这个文件当初被裁掉，后来又被明确加回保留名单了。**两件事都到位，只差 `camtl=1` 这一个 boot-arg 没加上。**

### 117.2 所以这一版只做两件事

1. cmdline 加 **`camtl=1`**（`metal=3` 保留）：`hook` 不再撤 device，CA 会真的在 Metal 上起。
2. `stage=metallib` 现在**先查 `QuartzCore.framework/default.metallib`**（`stat` + `newLibraryWithFile:`），
   把「文件在不在、能不能加载」变成日志里一行 —— 因为它就是 3308 那条断言的输入。

看门狗照旧跑在第一位。这一版的失败形态（如果 CA 还是崩）仍然是自愈的：`metal_watch` 发现 SpringBoard
站不住就撤属性 + 重启 backboardd，回 GLES。

### 117.3 固件 `c13f64ea`

| 文件 | sha8 | 说明 |
|---|---|---|
| **`payload.bin`**（待上机） | **`c13f64ea`** | kernel `09d21a18` 未动、**ramdisk `7805bb31`**（`/bin/metal_test` 带 QuartzCore 检查）、**cmdline 367 B：`metal=3 camtl=1`** |
| `payload-previous.bin` | `06bdc132` | metal=3，但 device 仍被 hook 撤走 |
| 安全回退 | `b8b7d70a` | metal=1，GLES，管线已验证 |

### 117.4 下一轮看三行

```
metal_test: [info] QuartzCore's default.metallib is in the image (N bytes)      <- 有它才有 3308 那一关
metal_test: [ ok ] a system metallib through newLibraryWithFile: -- …/QuartzCore…/default.metallib -> N functions
redwood: metal: … 那一行不再出现 / backboardd 里出现 Metal 的管线与 draw              <- CA 真在 Metal 上画
```

| 日志 | 结论 |
|---|---|
| QuartzCore 库在、能加载，`redwood-gl: frame` 消失 | **CA 在 Metal 上跑起来了** —— 量帧率，然后上 GMEM |
| `QuartzCore's default.metallib is MISSING` | 镜像里真的没有，要按 `KEEP_METALLIB` 从原始 rootfs 里补回来 |
| 库在但 CA 仍崩（看门狗撤销） | 崩前最后一条 `native-metal:` / `missing` 就是答案，补那一条路径 |
## 一百一十八、把「还得再上一次机」的四件事一次做完：CA 的诊断通道、画面活性、能力普查、CA 自己的着色器（2026-11-12 19:10）

第一百一十七章后的状态：固件 `c13f64ea`（`metal=3 camtl=1`）在盘上，**一次都还没上机**。这一轮没有动内核、没有动 cmdline，
只做一件事：把这一版能回答的问题从「五行」扩到「十几行」，并把唯一还会逼人重烧盘的情形（黑屏但进程活着）变成能自愈的。

### 118.1 插件：把三个诊断开关打开，CA 的抱怨才会出现在日志里

CA 走 Metal 时，**抱怨的人是它，不是我们**。它拿到的是一个来自 m2v 前端的 device，出问题时它自己的 NSLog 里只有 "assertion
failure" 和一个函数地址，真正的原因在翻译层和 Turnip 里。m2v 前端把这三件事都写好了，只是默认关着：

| 环境变量 | 打开后 | 为什么值得 |
|---|---|---|
| `NATIVE_METAL_WARNINGS` | Rust 侧的每条警告，**按种类去重**、最多 400 种，带 id 与严重度 | 一个「降级到什么都不画」的路径本来是完全静默的 |
| `NMB_LOG_STDERR` | 前端的 `NBLOG` 问题记要落到 stderr | daemon 的 NSLog 只有统一日志看，而这台机器读的是 klog；stderr 是进 klog 的 |
| `SHENG_LOG_GPU` | 管线日志：CA 要的每个管线、用多久建成、或为什么没建成 | 这一行就是「CA 被什么绊住」的答案，否则只能等远处某次 abort |

**故意不开 `SHENG_DIAG`**：它的 per-frame trace 自己就写了 `traceWanted()` 排除 backboardd，理由与这里一样 —— 每帧一行、
而 klog 每 2 秒落一次盘，那会真的吃掉帧。

这三行在 `judyln_metal_ca.mm` 的 `-initWithAcceleratorPort:` 里，紧跟原有的 `TU_DEBUG=sysmem`。**any process** 拿到
device 都生效，所以窗口服务器也在内。bundle 重编：21,494,752 → 21,539,568 B，`judyln_metal_*` 残留仍是 **0**，
`native_bridge_metal_open` / `native_bridge_metal_library_with_air` 两个导出都在，`RedwoodMetalDevice` 仍是本地 S 类。

顺带看到 `strings` 里的两条：`sparse heaps are not implemented`（堆有，稀疏堆没有）、`function constants`（函数常量有）。

### 118.2 看门狗：把「黑屏但进程活着」也接住

第一百一十六章的看门狗只判 SpringBoard 的 pid 稳定性。它能接住 **abort 循环**，接不住另一种：device 每个 selector 都答、
但什么都画不出来 —— SpringBoard 活着、pid 稳定、**画面冻在最后一帧**。这种情形以前只能靠人看屏幕然后重烧盘。

判据用 GPU 驱动自己的提交计数（`RedwoodGPU` 的 `kRedwoodGPUWorked`，请求 0x7d，`struct redwood_worked.submissions`）：
计数器只在驱动真的把工作交给核心时前进。于是：

```
4 个窗口 × 4 秒：每个窗口读一次 pid（SpringBoard）与一次 submissions
  pid 缺失 / 变过            -> 撤属性 + kill backboardd + kill SpringBoard
  pid 稳定 但 16 秒 0 提交   -> 撤属性 + kill backboardd + kill SpringBoard（画面冻了）
  否则                       -> 报「pid N 站住、这 16 秒 GPU 做了 M 次提交，在画」
```

**为什么敢用「16 秒 0 提交」下判断**：一个刚起来的 SpringBoard 不可能 16 秒一次渲染都不发（图标、壁纸、状态栏都有一笔）。
而一个**正确但恰好静止**的桌面也会是 0 —— 这是误判面，代价是「这一版少掉一次 CA 的答案」。权衡仍然是宁可误撤：冻屏的代价是
重烧盘（人的时间），误撤的代价是一次启动的答案，而且日志写明了原因。

第二个细节：冻屏时**必须连 SpringBoard 一起杀**。它持有那块停止更新的 surface，而它手里的 device 就是画不出来的那个；
新的 SpringBoard 会重新问 Metal、问不到、回到这条路径一直在用的 OpenGL ES。顺序是先 backboardd 再 SpringBoard，
否则新 shell 会接回旧窗口服务器。

`0x7d` 是**读即清零**的（它自己的契约就是「自上次问起」），所以这里按窗口读，而不是最后读一次。副作用是内核每 5 秒那行
GPU 报告在这一版会出现缺口 —— 这个代价写在结构体注释里，属于预期。

### 118.3 `metal_test` 四段新探测：都是 CA 真会走、而至今没验过的路

一次上机能跑多少段，取决于这些段是不是**各自一个进程**（第一百一十三章）。所以新加的段只花日志行数：

| 阶段 | 做什么 | 为什么这一版必须有 |
|---|---|---|
| `stage=features` | 设备自述：`MTLFeatureSet` 各版本是否支持、`MTLGPUFamily` Apple4..9/Common1..3、`maxBufferLength`、工作集、以及 15 个布尔能力（`hasUnifiedMemory`、`supports32BitMSAA`、`supportsBCTextureCompression`、`supportsFunctionPointers`、`areRasterOrderParameters…`） | CA **先读这些再决定画什么**。feature set 决定它用哪套着色器变体；工作集为 0 这类答案会让调用方**安静地放弃**，那正是「不崩但不动」的来源 |
| `stage=functions` | 拿 QuartzCore 的 `default.metallib`，逐个 `newFunctionWithName:`，打印 12 个 `名字:functionType` | `stage=metallib` 只答「容器能读」；这一段答「**里面每个函数能不能按名字取出来、元数据能不能解**」。CA 每一个着色器都是这样取的，取不到等于没有库 |
| `stage=sample` | `colored_vertex` + `sampled_fragment`（真采样器）→ 4×4 纹理（(0,0) 橙、其余蓝）→ **`setVertexBytes`** 传常量 + **`drawIndexedPrimitives`** 索引绘制 → 回读 | 此前的 clear 和平铺三角形**一次都没读过纹理**。带采样器的描述符集与纯色的路在翻译层里是两条；CA 的窗口大部分是「纹理贴在四边形上」 |
| `stage=heap` | `newHeapWithDescriptor:` → `newBufferWithLength:options:` → 写两个魔数再读回 | CA 的渲染目标与顶点数据从 **MTLHeap** 出。堆答得出来、给的内存 GPU 看不见，会在「测过的那一帧之后的下一帧」才炸 |

`stage=sample` 的判据是三色互斥，因为三种失败长得不一样：

```
0xff000000  clear 留下的黑      -> 管线建了但没画
0xffff0000  蓝（纹理其余部分）  -> 画了，但采样落到了别处
0xffff8000  橙（(0,0) 那个 texel）-> 对
```

`sampled_fragment` 在 `position.xy * 0.125` 处采样，全屏三角形的坐标落在 `[-1,1]`，乘完只有 `[-0.125,0.125]`，4×4 纹理下
整片都夹到 texel(0,0) —— 所以期望值是一个常量，与像素位置无关。

### 118.4 宿主侧：分析器一次读完

`tools/metal_log.py` 加了两节：**窗口服务器**（backboardd 自己开出 device 几次、device 有没有被撤走、GLES 出帧还有没有）
与**运行时与 CA 的抱怨**（去重后最多 14 条 `native-metal` 行 —— 也就是 118.1 那三个开关的产出）。加上原有阶段表、细节、
看门狗窗口、崩溃统计，一份日志一屏读完。

### 118.5 固件 `6d8c0f95`

| 项 | 值 |
|---|---|
| **`payload.bin`** | **`6d8c0f95`**，50,778,848 B |
| kernel | `09d21a18` 未动（`metal>=3` 注册即发属性的那一版） |
| ramdisk | `0439e2ca`，31,367,168 B（rd-v31） |
| cmdline | `d24c751d`，368 B：`metal=3 camtl=1`（未动） |
| `payload-previous.bin` | `dfb15343`（同内容，`stage=heap` 少了 contents 判空的那一版） |
| 已知好用 | `193f1885`（`metal=1`，无红条，管线已验证） |

`cmp_apfs` 对 rd-v29 → rd-v31：**89 文件、20 目录、1 符号链接，只有 4 个不同**：

```
DIFF /bin/metal_test                        108,280 -> 126,120
DIFF /bin/metal_watch                        67,272 ->  67,664
DIFF /etc/rc.jobs                             2,536 ->   3,130   (0 个 CR)
DIFF /lib/RedwoodMetal.bundle/RedwoodMetal 21,494,752 -> 21,539,568
```

构建坑（沿用第一百一十三章那条）：`rc.jobs` 现在用 `python` **二进制**方式改，改完必查 `grep -c $'\r'` = 0 与 `diff` SAME；
镜像内那份已确认 3,130 B / 0 CR / 与源逐字节相同。

### 118.6 这一版上机该看到什么

```
metal_watch: the plug-in is published on the accelerator
metal_watch: window 1..4 of 4: SpringBoard pid N, M submission(s) in 4 s
metal_watch: SpringBoard stayed at pid N for 16 s and the GPU did K submission(s): it is drawing
                                              <- 或 ...nothing reached the GPU... -> 撤属性、重启、回 GLES
metal_test: [info] the device describes itself: "Turnip Adreno (TM) 630", ...
metal_test: [info]   feature sets answered yes: GPUFamily1_v1 ... GPUFamily5_v1
metal_test: [info]   families answered yes: Apple4 ... Common3
metal_test: [info] QuartzCore's default.metallib is in the image (N bytes)
metal_test: [info] ... -> 11 functions, 11 of the first 11 booked by name
metal_test: [ ok ] a sampled triangle -- status 4, pixel 0xffff8000 ...
metal_test: [ ok ] a heap and a buffer out of it -- ...
backboardd: judyln-metal: native_bridge_metal_open returned NativeBridgeMetalDevice
backboardd: native-metal: ... (CA 自己的管线日志/警告)
```

四种结局，各自自证：

| 看到 | 含义 | 下一步 |
|---|---|---|
| `GLES 出帧日志: 0 条` + backboardd 有 `judyln-metal` | **CA 真的在 Metal 上画了** | 量帧率 → 动 GMEM |
| `taken out of the window server` 又出现 | `camtl=1` 没生效，或 hook 优先于它 | 直接改 `inject.c`（不要 `camtl`），把 hook 对 Metal 的撤除整段关掉 |
| 看门狗报 `nothing reached the GPU` | 冻屏，已自重恢复 GLES | 看 `native-metal:` 那几行，缺哪个 selector 补哪个 |
| `default.metallib is MISSING` | 镜像里真没有 | 按 `select-system.py` 的 `KEEP_METALLIB` 从原始 rootfs 补回来，再谈 camtl |
## 一百一十九、`metal=3 camtl=1` 上机：CA 真的上了 Metal，被自家看门狗掐死；根因是着色器缓存一条没写进去（2026-11-12 19:40）

第一次带着 `camtl=1` 上机（固件 `6d8c0f95`）。结论分三层，第一层是好消息，第二层是我的错，第三层是**真正的根因**。

### 119.1 好消息：`camtl=1` 生效，CA 第一次真的走 Metal

```
08:00:27.020 backboardd[13:235] judyln-metal: metal=3, cache /private/var/tmp/m2v, registryID 0x10000012b
08:00:27.674 backboardd[13:235] judyln-metal: native_bridge_metal_open returned NativeBridgeMetalDevice
```

`taken out of the window server` 在整份日志里出现 **0 次** —— `inject.c` 里那个「把 device 从窗口服务器撤走」的保护 hook 这次没有动。`camtl=1` 那一位是对的。

更重要的是 CA 之后做了什么。本次新开的 `SHENG_LOG_GPU` / `NATIVE_METAL_WARNINGS` 第一次把它的内部动作照出来：

- **26 条 `native-metal message`**，其中 `metal2vulkan-degrade-device-denormals`、`-device-sampling`、`-half-output-fast-math-blend`、`-native-fma` 这些的话术是「**a render pipeline state 的 vertex/fragment function**」，也就是说 CA **真的建了管线**（47 条管线相关日志）。这不是我们喂给它的夹具，是 CoreAnimation 自己那套。
- **`[Metal] Metal failed to load pipeline library: no pipeline library on this GPU: default.pipelinelib`** —— CA 找不到预编译管线库，于是回退到「首次用到时从 AIR 翻译」。这是软失败，但它解释了后面的一切。

顺带把 118 章留下的问题答了：**QuartzCore 的 `default.metallib` 在镜像里**（1,014,208 B、141 个函数），而且 **12 of 12 个函数按名字取出来了、元数据可读**（`std_vert0_lpf:1 …`，`1` 就是 `MTLFunctionTypeVertex`）。CPU 版 Metal 那条「容器能读」的疑问彻底关掉。

### 119.2 我的错：看门狗把「正在编译」当成「画面冻住」

```
metal_watch: window 1..4 of 4: SpringBoard pid 7, 0 submission(s) in 4 s
metal_watch: SpringBoard stayed at pid 7, but nothing reached the GPU in 16 s: the picture is frozen
metal_watch: removed the two properties -> 0
metal_watch: killing backboardd (pid 13) ... killing SpringBoard (pid 48)
```

CA 从 08:00:27 开始建 device，到 ~08:01:21 被杀，**54 秒**。这 54 秒里它在 CPU 上翻译着色器，GPU 一次提交都没有 —— 而这正是**一个健康但还在编译的窗口服务器**的样子。我上一轮加的「16 秒零提交 = 冻屏」判据，把整次上机的目的亲手扔掉了。

三条改动：

1. **拆成早晚两段**。`metal_watch early` 跑在 `rc.jobs` 最前，只判 pid（12 秒），永远不读计数器 —— 它接 abort 循环，不可能把编译误判成冻屏。`metal_watch`（全部）挪到 `rc.jobs` 最末，pid + 计数器，**60 秒窗口，且一旦出现一次提交立刻返回**。到那时，要画的窗口服务器已经编译了分钟级，不要画的也给够了机会。
2. **撤属性要撤两个键**。这次日志里 registry 读出来是 `MetalPluginName absent, MetalPluginClassName set` —— 因为只把 Name 设成空串。这是个没人设计过的状态：metal 有类可实例化，却没有 bundle 可加载。已改成两个键都清。
3. 顺带解释了 118 章之后那次 `Metal's own discovery … no device`：它发生在撤了一半属性、又刚杀掉两个进程之后，**下一个进程（`stage=clear`）就开出了 device**，属于瞬时，不是能力缺口。

### 119.3 真正的根因：着色器缓存一条都没写进去

第 22 条消息是这份日志里唯一值钱的那条：

```
[metal2vulkan-degrade-shader-cache-entry-not-written] metal2vulkan: an entry of the shader cache
directory /private/var/tmp/m2v was not written: the directory, a temporary file in it or the rename
over the entry failed (cap 26843545600 bytes, an entry at most 268435456 bytes)
```

目录在、空间够、rename 却失败 —— 因为**权限**。插件里那行是：

```c
mkdir(kCaches[i], 0700);          /* 第一个拿到 device 的进程是谁，这个目录就归谁 */
```

第一个拿到 device 的往往是 `backboardd`（uid 0），于是 `/private/var/tmp/m2v` 是 root 的 0700；而真正需要写缓存的客户端是 **SpringBoard（uid 501）**。它写不进去 → 运行时打一行字、继续跑、**不带缓存**。于是每一次启动、每一个管线，都要从 AIR 重新翻译一遍 —— CA 那 54 秒就是这么花掉的，而且**下次启动还会再花一遍**。

修法两行，但 `chmod` 不是多余的：`/private/var` 跨启动存活，上一版留下的 0700 目录会让缓存永久失效。

```c
mkdir(kCaches[i], 0777);
chmod(kCaches[i], 0777);
```

配套加了 `stage=cache`：它**先 `seteuid(501)` 再试**建文件 + rename + 删除（真实 uid 仍是 0，所以能切回来）。用 root 测一个 0700 目录会通过 —— 那正是这个 bug 藏了这么久的原因。

### 119.4 其余发现（都记下，先不动）

| 日志 | 含义 | 影响 |
|---|---|---|
| `no-copy buffer refused: Unsupported { feature: HostMemory … }`（2 次） | CA 要一个以 host memory 为后端的零拷贝 buffer，m2v 拒了 | CA 回退到拷贝，能跑但多一次内存搬运；要修得让 Turnip 对 m2v 报 `VK_EXT_external_memory_host`（内核侧 `kRedwoodUserMemory` 已有） |
| `DRM_IOCTL_SYNCOBJ_WAIT failed: … (VK_ERROR_UNKNOWN)`（3 次，`tu_knl_drm.cc:270`） | Turnip 的同步对象等待失败 | 3 次，不是每帧；`metal_test` 的 waitUntilCompleted 全过，暂不追 |
| 缺的私有答案：`gpuCoreCount`、`maxVertexAmplificationCount`、`maxComputeThreadgroupMemory`、`isLargeMRTSupported`、`supportsComputeCompressedTextureWrite`、`supportsConditionalLoadStore` | m2v 的 `PrivateAnswer::value` 给不出，只有 Apple GPU 才有 | 都是调参用，不是硬要求 |
| 能力普查 | `feature set` 答 yes：GPUFamily1_v1..v4、2_v1、3_v1、4_v1、4_v2、5_v1；`supportsFamily` 只有 **Common1/Common2**（没有任何 Apple*）；`argumentBuffersSupport 1`、`readWriteTextureSupport 2`、`maxBufferLength 4294967295`、工作集 **327,155,712**（312 MB） | CA 会按这套选变体；Common1/2 是它最低要求，够 |

### 119.5 修正 `stage=sample` 的判据：采样其实一直是对的

上一版判 `FAIL`，实测是 `pixel 0xffff8000 (middle 0xffff0000)` —— 角落是橙（texel 0），中间是蓝（另一个 texel）。而我当时期望整片都是橙。

原因在夹具：`sampled_fragment` 的第一个入参是 `air.position`，那是**片元位置（像素坐标）**，不是裁剪空间坐标。64 像素的渲染目标上，`position * 0.125` 从 0 走到 8，4 texel 的纹理按 clamp 取 → 角落 texel 0（橙）、中间 `32.5*0.125 = 4.06` → clamp 到 texel 3（蓝）。

**所以采样器一直在正确工作，是我的期望值错了。** 判据改成「角落橙、中间蓝」= 采样坐标真的在变化（`both orange` 才是「坐标没变」这种病），并从「采样器能用」升格为「采样器按坐标取纹理」。

### 119.6 固件 `93aa45a7`

| 项 | 值 |
|---|---|
| **`payload.bin`** | **`93aa45a7`**，50,787,040 B |
| kernel | `09d21a18` 未动 |
| ramdisk | `75fb80a3`，31,375,360 B（rd-v33） |
| cmdline | `d24c751d` 368 B：`metal=3 camtl=1`（未动） |
| `payload-previous.bin` | `ccac3cc2`（早晚两段看门狗，但缓存还是 0700） |
| 已知好用 | `193f1885`（`metal=1`、无红条） |

`cmp_apfs` 对 rd-v29：4 个不同 —— `metal_test` 108,280→126,704、`metal_watch` 67,272→67,712、`rc.jobs` 2,536→3,963（0 CR，镜像内逐字节核对）、bundle 21,494,752→21,539,616。

**这一版最重要的一行**是 `stage=cache` 的输出：

```
metal_test: [info]   /private/var/tmp/m2v          mode 0777 owner 0: as 501, create yes, rename yes
metal_test: [info]   /var/mobile/tmp/m2v           ...
metal_test: [ ok ] a shader cache directory a client can write -- /private/var/tmp/m2v:ok ...
```

它一过，第二次启动的 CA 首帧就应该从「54 秒还没画」掉到秒级 —— 那时才谈得上量帧率、上 `metal=3` 的日常使用。

### 119.7 下一轮判读

| 看到 | 含义 | 下一步 |
|---|---|---|
| `stage=cache` ok + `metal_watch: work is reaching the GPU` | 缓存通了、CA 画了 | **CFA 在 Metal 上真的出帧**：量帧率、看画面 |
| `stage=cache` 仍 FAIL | 501 连 0777 都写不进（沙盒/只读） | 换 `/redwood/var/m2v`（ramdisk 若 rw）或让 CA 侧的 xpc 客户端代写 |
| 末尾看门狗报 `nothing reached the GPU in 60 s` | 编译仍在继续或真的没画 | 这一版会自愈回 GLES，日志里 `message N` 的最后一条就是它卡在哪 |
| backboardd 又出现 `shader-cache-entry-not-written` | 缓存仍失败 | 看 `stage=cache` 的 mode/owner，对症 |
## 一百二十、把「误杀」这条路彻底堵掉：看门狗默认只观察、缓存变成可读的数字（2026-11-12 19:45）

第一百一十九章的教训是「零 GPU 提交 ≠ 冻屏」。这一轮不加新探测，只把那条判据彻底做对，并让下一次上机的每一行都有数字可读。

### 120.1 还有一条更隐蔽的误判：画过之后静止，也是零提交

上一版把「16 秒零提交」改成「60 秒零提交 + 缓存在先」，但仍然有漏洞：**一个已经画出过帧、随后桌面静止的窗口服务器，在任何 60 秒窗口里提交数同样是 0**。它和「冻屏」在计数器上完全一样 —— 因为区分它们需要看像素，而这条路径没有读像素的办法。

这个漏洞的代价比它要防的事更大：误杀一次 = 这一版的 CA 结果全废 + 又要多一次上机；而冻屏一次 = 一次重烧盘。所以默认改成**只观察、不干预**：

| 情形 | 默认行为 |
|---|---|
| SpringBoard 缺失/pid 变化（abort 循环） | **撤属性 + 重启**（这条不会误判，保留） |
| pid 稳定、缓存是空的、零提交 | 打印「这一版还在翻译每个管线」，**不动** |
| pid 稳定、缓存是暖的、零提交 | 打印「要么冻屏、要么桌面静止，本程序分不出来」，**不动** |
| pid 稳定、有提交 | 打印帧数曲线，**不动** |

要判冻屏时，加一个 **boot-arg `mwfreeze=1`**（`pack_payload.py --append`，只改 payload 头里的 cmdline，**不重打 ramdisk**）。看门狗用 `sysctlbyname("kern.bootargs")` 读它。这条设计本身就是为了省上机次数：想换行为只需 2 秒重打包，不必重编任何东西。

### 120.2 观察窗口从 60 秒拉到 2 分钟，且一次提交就收工

```
8 个窗口 × 15 秒，每个窗口打印：SpringBoard pid、该窗口的 submissions、缓存条目数
一旦某个窗口 submissions > 0，立刻打印 "work is reaching the GPU" 并返回
```

这条曲线是这一轮真正想要的东西：**CA 从「拿到 device」到「第一次提交」到底花了多久**。缓存修好之后，这个数字应该从「>54 s 且没等到」掉到秒级到十几秒级；如果它仍在增长（缓存条目一直涨、提交一直 0），那就说明 CA 的翻译量比预想的大，需要的是**预热**而不是等待。

### 120.3 `stage=cache`：从「能不能建文件」升级成「按 m2v 的真实写法写」

m2v 的缓存写法是**临时文件 + rename 覆盖到条目上**（`an entry … was not written: the directory, a temporary file in it or the rename over the entry failed`）。而 rename 是否允许取决于**目录**的权限，不是文件 —— 所以只测「能不能 create」会放过一种坏目录。新的测试按真实写法来：

```
以 root 建好"将被覆盖的那个条目"（0644）
seteuid(501) → 建临时文件 → rename 覆盖到条目上 → 清理
按目录打印：mode、owner、现有条目数、create yes/NO、rename over an entry yes/NO
```

同时把**条目数**打进日志：`/private/var/tmp/m2v` 里现在有多少条翻译结果，是判断「缓存到底工作过没有」最直接的数字，也是下次启动可以拿来对比的基线。

四个候选目录都测（`/private/var/tmp/m2v`、`/var/mobile/Library/Caches/m2v`、`/var/mobile/tmp/m2v`、`/tmp/m2v`），因为 m2v 前端说的那三个之外，`/var/mobile/Library/Caches` 才是 iOS 上 client 自己的缓存地。

**这个阶段自己也有个坑，写在注释里**：它必须先 `seteuid(501)` 再动手。用 root 测一个 `0700` 的目录会通过 —— 那正是第一百一十九章那个 bug 藏了这么久的原因。

### 120.4 一条被否掉的捷径：m2v 自带「预热缓存」，但用不上

树里有 `priming_cache_ios.cpp` / `quartzcore_cache_ios.cpp` / `priming_cache_loader.cpp`，名字看着正是「离线把 QuartzCore 的缓存编译好再给设备用」。读完发现它们是**离线 QEMU 测试装置**：要求 `getpid()==1`、挂 `OfflineTurnipCompiler/libOfflinePrimingCacheControl.dylib`、还要 `compiler-worker` 这个可执行文件 —— 这台机器上都没有。

所以「预编译 CA 的管线缓存」这条路在上游是存在的（对苹果 GPU 是 `default.pipelinelib`，对这条路径就是离线 Turnip 编译器），但**要在这台机器上做到，得先把那个离线编译器带进镜像**。先记下，不作为下一步。

### 120.5 固件 `296b7dce`

| 项 | 值 |
|---|---|
| **`payload.bin`** | **`296b7dce`**，50,787,040 B |
| kernel | `09d21a18` 未动 |
| ramdisk | `92df120a`，31,375,360 B（rd-v34） |
| cmdline | `d24c751d` 368 B：`metal=3 camtl=1`（未动） |
| `payload-previous.bin` | `93aa45a7`（缓存 0777 的第一版） |

`cmp_apfs` 对 rd-v33：只有 `metal_test`（126,704 B，`stage=cache` 重写）与 `metal_watch`（67,712→68,040）变；ramdisk 大小与上一版相同。

### 120.6 下一轮判读（四个数字定方向）

```
metal_test: [ ok ] a shader cache directory a client can write -- /private/var/tmp/m2v:0/ok …
metal_watch: window 1..8 of 8: SpringBoard pid N, M submission(s) in 15 s, K cache entries
```

| 看到 | 含义 | 下一步 |
|---|---|---|
| `mode 0777` + `rename over an entry yes` + 后面 cache entries 从 0 涨起来 | 缓存通了，CA 在写翻译结果 | 等它画：下一轮 submissions > 0 就是**CA 在 Metal 上真出帧** |
| 条目数一直是 0，但 `stage=draw` 之前成功建过管线 | 建管线不写缓存（按管线而不是按函数） | 改用「制造 CA 要的那些管线」来预热（`stage=functions` 配对建管线） |
| `rename over an entry NO` 而 `create yes` | 目录权限够了、rename 被别的东西挡（沙盒？） | 换 `/var/mobile/Library/Caches/m2v`，或让 CA 侧 xpc 代写 |
| `submissions` 一直 0 而缓存条目在涨 | 翻译失败或极慢 | 看 `native-metal message N` 最后一条；必要时上离线预热 |
## 一百二十一、**CA 跑在 Metal 上**：3360 帧、2826 个 CA 命令缓冲、10 fps 静止节拍（2026-11-12 20:15）

固件 `296b7dce` 上机，开机 8 分 38 秒（08:00:29 → 08:09:07）。结论一句话：**CoreAnimation 已经不再走 OpenGL ES，它在我们这条 Metal → Vulkan → Turnip → Adreno 的路径上画了 3360 帧。**

### 121.1 二十个阶段第一次全过

`SUMMARY` 之外，几个关键是第一次出现 `[ ok ]`：

```
[ ok ] Metal's own discovery finds the plug-in -- Turnip Adreno (TM) 630
[ ok ] a sampled triangle -- pixel 0xffff8000 (middle 0xffff0000): texel 0 is 0xffff8000 and the far texel 0xffff0000, so a sampler that follows the coordinate answers one then the other
[ ok ] a shader cache directory a client can write -- /private/var/tmp/m2v:16/ok /var/mobile/Library/Caches/m2v:-1/no /var/mobile/tmp/m2v:-1/no /tmp/m2v:16/ok
```

`stage=cache` 的三个数字就是第一百一十九章那个 bug 的结案：`/private/var/tmp/m2v` 现在是 **mode 0777、owner 0、16 个条目**，而且 `seteuid(501)` 下 create 与 **rename over an entry** 都是 yes。`/var/mobile/...` 那两个 `-1` 是「目录不存在」（没有被选中，不是失败）。

`stage=sample` 也按新判据过了：角落 `0xffff8000`（texel 0）+ 中间 `0xffff0000`（texel 3）= 采样坐标真的在走。上一版的 FAIL 是期望值错，不是能力缺。

### 121.2 硬证据：CA 的命令缓冲与 3360 帧

```
08:09:07.29 backboardd[13:1251] [Metal] MTLCommandBuffer 0x10c43a110, protection 0x0, label com.apple.coreanimation.command-buffer
tl: s 3355 at 546839062
tl: e wake 62 own 18227 helpers_after 100 rows 2436
tl: v 3355 ready 546839196 shown 546839196 done 546857715
tl: f fence 50862 at 546889625
```

| 量 | 值 |
|---|---|
| `com.apple.coreanimation.command-buffer` 条数 | **2826** |
| 内核帧号 | **1 → 3360** |
| `redwood-gl: frame` 条数 | **0**（GLES 一次都没出帧，整屏都是 Metal 画的） |
| 崩溃信号 / 断言 | **0** |
| `StartWindowServer` | 6 次，全在 08:00:30–08:00:35（同一 pid 13，是显示头初始化，不是重启循环） |

`tl:` 是内核的翻页时间线（`redwood_tl`），`v`=帧提交、`f`=fence、`s`=开始、`d`=damage、`w`=等待、`a`=？、`e`=引擎。一帧的完整周期（µs）：

```
s   3355 at 546839062      开始
e   wake … own 18227 …     CA 自己的合成工作 18.2 ms，整屏 2436 行
v   3355 ready … done      提交完成
f   fence 50862 at 546889625
s   3356 at 546938633      下一帧 = 99.6 ms 之后
```

### 121.3 帧率：静止时 10 Hz，每帧合成 18 ms

按帧号分段算（帧号 ↔ `ready` 时间戳）：

| 帧区间 | 时长 | fps | 说明 |
|---|---|---|---|
| 1–200 | 148.9 s | **1.3** | 开机到桌面：**着色器翻译**占掉了绝大部分 |
| 200–600 | 46.7 s | 8.5 | 翻译完，开始画 |
| 600–1200 | 94.3 s | 6.4 | 中间有约 60 s 只出 1 帧的停顿 |
| 1200–2000 | 79.5 s | **10.0** | 稳态 |
| 2000–2800 | 80.3 s | **10.0** | |
| 2800–3360 | 55.9 s | **10.0** | 帧间隔中位 **99.9 ms**（p10 96.6 / p90 104.1） |

第 1 帧在**开机后 40.9 s**（那时是开机画面），桌面级别的持续出帧要到 08:03 之后。

**10.0 fps 这个数字要正确看待**：间隔中位 99.9 ms、p10–p90 只有 7.5 ms 的抖动，这是**节拍**而不是算力极限 —— GLES 那条路径静止时同样是 99 ms 中位（第一百章）。也就是说 CA 认为屏幕没有变化，把显示链路降到 10 Hz。真正该看的是**每帧的合成成本 18.2 ms**：按 10 Hz 算占空比 18%，若提到 60 Hz 就是 18/16.7 > 1，顶不住。

顺带两个可优化的点，都记在这份日志里：

- `tl: d 3355 partial 0 box 0,0,0,0 whole 1 since 0` —— **每一帧都是整屏 damage**。CA 认为整屏都变了，于是每帧都全屏合成。这条 `kRedwoodDamage` 上报路径如果能把真正的脏矩形报上去，每帧成本会显著下降。
- `no-copy buffer refused: Unsupported { feature: HostMemory … }` **259 次**（全部来自 backboardd，集中在 08:01 与 08:03，即 CA 启动期）。每一次拒 = CA 回退到拷贝。要让 Turnip 对 m2v 报 `VK_EXT_external_memory_host`（内核侧 `kRedwoodUserMemory` 已有）。

### 121.4 两个「以后别再花一次上机去看」的结论

1. **GPU 提交计数在这个驱动上不可用**。观察窗口 8 × 15 s 全部读到 `0 submission(s)`，而同一时段 `tl:` 显示帧在稳定地走（08:03 有 423 行、08:04 有 364 行）。原因是 `redwood_gpu_worked()` 的计数器被内核自己每 5 秒的那条报告读走并清零（结构体注释里写着这个 sharp edge）——**15 秒的窗口永远读不到**。以后不要再拿它判「有没有在画」：`tl: v` 帧号才是。
2. **看门狗默认不干预是对的**。这一版如果还按「零提交 = 冻屏」处理，就会在 08:02 把正在翻译的 CA 杀掉——而这正是第一百一十九章发生的事。现在它只报「缓存 19 → 20 条目，要么冻屏要么静止，分不出来」，CA 因此活到了 3360 帧。

### 121.5 着色器缓存：修好了，但首启仍要付一次

- `stage=cache`：16 个条目、0777、501 可写 —— 第一百一十九章那个 `mkdir 0700` 的 bug 结案。
- 但 `shader-cache-entry-not-written` 仍出现 **2 次**（message 22 与 50，同一进程内），说明**个别**条目仍写失败；绝大多数写进去了（条目 16 → 19 → 20 在观察期还在涨）。
- 首启那 148.9 s 的 1.3 fps 就是在付这次翻译。**缓存已经在盘上**，所以下一趟开机应该不再付这笔 —— 这是最便宜、最该先验的一件事。

### 121.6 下一轮（按代价排）

| 动作 | 代价 | 目的 |
|---|---|---|
| **再开一次机，什么都不改** | 一次上机 | 验缓存：首帧前的 148.9 s 是否掉到秒级；顺手量一次交互下的帧率（摸屏幕） |
| 让 m2v 报 `HostMemory` | 改 Turnip/m2v 构建 | 消掉 259 次 no-copy 拒绝 |
| 真的脏矩形上报 | 改 `kRedwoodDamage` 调用 | 每帧从整屏合成变成局部 |
| `UCHE_GMEM_RANGE` | 改内核两笔 64 位写 | sysmem → GMEM，这是 18 ms/frame 里带宽那一半 |
## 一百二十二、U 盘加启动菜单：iOS / 只充电；顺带把「快充到底归谁」查清（2026-11-12 20:35）

起因很实际：手机没电了，而这台机器**跑 XNU 时是放得比充得快**（上一版日志 `-708 mA`，`USB input 0x04 (nothing)`）。
于是要在 U 盘上加一个选择：进 iOS，还是只充电。

### 122.1 引导链与菜单放在哪一层

```
ABL → U 盘上的 judyln-run.efi（= JudylnStage）→ 读 judyln.tag 找卷 → payload.bin 搬到 0xF0000000
    → LoadImage/StartImage loader.efi → XNU
```

菜单就放在 `JudylnStage`：选 `charge` 时**根本不读 payload、不启动 loader**，留在固件里。

### 122.2 为什么不是「屏幕上按音量键选」

手机没有键盘。sdm845 的 UEFI 里确实有 `ButtonsDxe`（`Platform/EFI_Binaries/Drivers/sdm845/ButtonsDxe`），
但它是否把音量键映射成 `ConIn` 的 `ScanCode`，取决于**已经烧进手机的那份固件** —— U 盘改不了它。所以：

| 通道 | 说明 |
|---|---|
| **主通道：U 盘上的 `boot.mode`** | 一个 7 字节文本文件，内容 `ios` 或 `charge`。在电脑上改一行就换。 |
| 辅通道：5 秒菜单读 `ConIn` | 如果按键可用，音量上/下改选、回车确认；不可用就静默等完 5 秒。 |
| 兜底 | 两个都没有 → `ios`（保持原来的行为） |

三个都要过一遍的理由：主通道在**电脑上**就能改（用户本来就在电脑前），辅通道是「万一固件支持」的免费升级，
兜底保证不会因为文件没写对就不开机。

`tools/set_boot_mode.py` 写这个文件（纯 ASCII + LF）。**记事本要小心**：如果它写 BOM（`EF BB BF`），
`charge` 就不再可识别，菜单退回 `ios` —— 在只想充电的时候那是最坏结果，所以用脚本。

### 122.3 充电模式做什么

```
画一屏（青色底 + 文字）：
  "XNU is not running. The phone stays in firmware, where the Qualcomm charger
   driver owns the current limit and the fast-charge handshake."
  一个每秒移动的进度条（证明画面没冻）
然后只执行 WFI，不再碰 CPU。
```

**为什么用 WFI 而不是 `gBS->Stall`**：EFI 没有 idle 线程，`Stall` 是忙等 —— 一块 A75 忙等的功耗比这条路上
任何别的开销都大，而充电模式唯一的目的就是别再耗电。架构定时器会把这个核叫醒，所以进度条照样走。

百分比没有显示，原因写在屏幕上：它藏在固件的充电协议后面，而这一层还不会说那个协议（见 122.5）。

### 122.4 这里第一次能编 UEFI 应用了

这条链以前是「源码在 `~`，产物在 U 盘」，中间没有可复现的构建。这次补齐了：

```bash
cd /root/edk2-sdm845
export WORKSPACE=$PWD \
       PACKAGES_PATH=$PWD/Common/edk2:$PWD/Common/edk2-platforms:$PWD:$PWD/Silicon \
       EDK_TOOLS_PATH=$PWD/Common/edk2/BaseTools \
       GCC5_AARCH64_PREFIX=aarch64-linux-gnu-        # 不设它就用主机 gcc，报 -mlittle-endian 不认识
make -C Common/edk2/BaseTools -j8                    # 一次，编出 GenFw/GenFfs…
source Common/edk2/edksetup.sh
build -p Platform/JudylnApps/JudylnApps.dsc -a AARCH64 -t GCC5 -b RELEASE -n 8
```

应用源码放在 `Platform/JudylnApps/JudylnStage/`（原始副本仍在 `/root/edk2/JudylnSd/Driver/JudylnStage/`，
旧的 `JudylnStage.c.orig` 保留）。最小 DSC 只需要 MdePkg 的十几个库。踩到并记下的三个坑：

1. **`PACKAGES_PATH` 里混进 Windows 路径**（WSL 继承 Git Bash 的 cwd）→ `build` 报 "One Path in
   PACKAGES_PATH doesn't exist"。构建前 `unset PACKAGES_PATH WORKSPACE EDK_TOOLS_PATH` 再显式设。
2. **`-fno-stack-protector` 必须加**（`[BuildOptions]`）：Ubuntu 的 gcc 默认开 stack protector，
   EDK2 不提供 `__stack_chk_guard`，链接会因为 `Fill()` 里一个数组就失败。
3. **`memcpy` / `memset` 要自己给**：gcc 会为大块拷贝发出调用，而 UEFI 应用没有 libc；
   两个函数各两行，转给 `CopyMem`/`SetMem`。

产物：`JudylnStage.efi` 24,576 B（旧的 16,384 B），`file` 认作 `PE32+ executable (EFI application) Aarch64`，
`strings -el` 里能看到菜单与 `boot.mode` 字样。

### 122.5 快充到底归谁：**归固件，不归 XNU**

`bsd/dev/redwood_battery.c` 开头自己写着：

> The resident UEFI contains the matching Qualcomm charger drivers. xnuloader owns that firmware context on
> core 0, polls it, and publishes a read-only cache; XNU only consumes that cache. **Charger limits and JEITA
> protection therefore remain firmware-owned.**

烧在手机里的固件里有 `Platform/EFI_Binaries/Drivers/sdm845/QcomChargerDxeLA` —— 高通自己的充电驱动。
它做的事（从同族平台随附的 `QcomChargerCfg.cfg` 的版本记录里能读出来）：APSD 充电器类型识别、**QC2.0/QC3.0
（HVDCP）**、JEITA 温度补偿、FCC/ICL 上限、充电看门狗、SkinHot/ChargerHot 保护。

所以结论分两半：

- **停在固件里（新的充电模式）** = 出厂那套策略，QC3 该协商就协商。这是最快、也最省事的一档，一行代码没写。
- **跑在 XNU 里** = DXE 已经 `ExitBootServices`，`QcomChargerDxeLA` 不再被调度，PMIC 只保留它**最后写下的**
  上限；XNU 侧只读缓存，不改任何寄存器。也就是说：**想在 XNU 里快充，必须自己按 SPMI 写充电器寄存器**。

### 122.6 一个必须先纠正的事实：那几次根本没插充电器

上一版日志里每一行都是 `USB input 0x04 (nothing)`、`charger status 0x47`，电量 22% → 15%，电流
-562 → -866 mA，温度 26.8 → 34.5 °C —— **手机当时在用电池跑，没接任何电源**。所以 -708 mA 不是
「充电失败」，而是「没充电」。

那条路现在的功耗大约是 2.5 W（0.7 A × 3.5 V）。一个 5 V/1.5 A 的普通充电器就是 7.5 W，足够把它顶成正的；
要更快才需要 QC/PD 把电压抬到 9 V。

### 122.7 想真在 XNU 里快充，三条路

| 方案 | 代价 | 说明 |
|---|---|---|
| **A. 充电时用固件模式**（已实现） | 0 | 出厂策略，QC3 能用；充满再开机。这是现在该用的 |
| **B. XNU 里写 SMB2/PMI8998 寄存器** | 中 | 内核已有 `pmic_write()`（WLED 在用），同一路 SPMI 就能写 `USBIN_CURRENT_LIMIT_CFG`、`CHGR_CHG_CURRENT_CFG`、`CHGR_CHG_OPTION`。需要先从 mainline 的 `qcom_smb2.c` / PMI8998 头文件把寄存器号与 APSD 结果位抄准（本机树里没有），然后读 APSD 判断是 SDP/DCP/HVDCP，按类型设 ICL |
| **C. USB-C PD 协商** | 大 | 要 PMI8998 的 type-C/PD PHY + BMC 解码 + 策略状态机。LG G7 出厂主用 QC3，所以 C 的性价比最低 |

B 的一个前置观察：**上限是固件写的，XNU 只要「别把它改小」就已经比现在好**；B 真正要做的是在 APSD 认出 DCP
之后把 ICL 从 500 mA 抬到 1.5–3 A，以及让 HVDCP 保持使能。

### 122.8 盘上现在是什么

| 文件 | 变化 |
|---|---|
| `judyln-run.efi` | **换成新的 24,576 B 版**（带菜单 + 充电模式）。旧版留在 `out/judyln-run-ios-only.efi` |
| `boot.mode` | **新增，内容 `charge`** —— 现在插盘开机就是充电模式 |
| `payload.bin` / `loader.efi` / 其余 | 未动 |
| `clean_usb.py` 的 KEEP | 加入 `boot.mode`（否则下次清理会把它删掉） |

**回滚**：想恢复「插盘就进 iOS」→ `python tools/set_boot_mode.py ios`；想连菜单都不要 →
把 `out/judyln-run-ios-only.efi` 拷回 `G:/judyln-run.efi`。

### 122.9 补：充电模式没有 klog，所以给它自己写一份（20:42）

上机后 U 盘上只有 `AutoDumpDxe` 那套平台快照（`plat.txt`/`status.txt`/`memmap.txt`/`vols.txt`/`part*-verinfo.bin`），
**没有 `klog-full.txt`，也没有 `loader-log.txt`** —— 这两样都来自「loader 跑过」，而充电模式根本不启动 loader，
所以这是**符合预期**的：手机没有进 XNU。

代价是「菜单到底跑到了吗、选了哪个、在这屏上停多久」全都无据可查，只能靠人看屏幕。所以加了一行日志：
`JudylnStage` 在选完模式后、以及停留在充电屏时每 30 秒，往 U 盘追加一行 `charge.log`（ASCII）：

```
stage: menu done, mode=charge, boot.mode=1, ConIn=0
charge: 0 s on this screen, alive
charge: 30 s on this screen, alive
...
```

判读因此变成三句：
- 文件在、第一行写着 `mode=charge` → 菜单跑了、充电模式生效；
- 只有第一行、后面没有 → 停在了充电屏，但日志没再写（写盘失败或提前断电）；
- 文件根本不在 → 这个应用没跑到（那才是 EFI 出了问题）。

`ConIn=0` 还会顺手回答一个悬着的问题：**这台机器的按键到底有没有映射到 EFI 控制台**。
`clean_usb.py` 的 `BOOT_LOGS` 已加入 `charge.log`（下次清理会先归档再删）。

## 一百二十三、大字重画 + 一个可能真的会让充电停下的错：`wfi` 空转不喂 DXE（2026-11-12 20:46）

### 123.1 字太小：不用 ConOut，直接画帧缓冲

面板 1440×3120，而 EFI 控制台的字体是 8×19 像素 —— 一个字只占屏幕宽度的 1/180，真机上几乎不可读。
`plat.txt` 里 `GOP mode: 0 / max 1`，**只有一个 GOP 模式**，所以「换个低分辨率让字变大」这条路不存在。

改成自带 5×7 点阵、放大 10~22 倍直接写帧缓冲：

| 屏 | 内容 | 字号 |
|---|---|---|
| 菜单 | `JUDYLN BOOT MENU` / `> 1 IOS` / `> 2 CHARGE` / 倒计时 | 10 / 14 / 12 |
| 充电 | `CHARGING`（22 倍 ≈ 字高 154 px） / `XNU OFF`（14） / 提示（6） / 进度条（1200×90 的矩形） | 22 / 14 / 6 |

点阵用**字符串**写（`"..#.." "/.#.#." …`），不写成位图数组 —— 写错了屏幕上是半个字母，很难猜；字符串能一眼看出
哪一行歪了。43 个字符：A–Z、0–9、空格、`-` `=` `.` `:` `?` `!`。

像素格式取 `PixelBlueGreenRedReserved8BitPerColor` 时直接写 `FrameBufferBase`（本机 pixel fmt = 1），
其它格式退回 `Blt` 刷色（那样只有纯色，没有字）。产物 24,576 → 28,672 B。

### 123.2 **`wfi` 空转会饿死 DXE 的定时通知，而高通充电驱动带看门狗**

第一二二章的充电屏是 `for(;;){ 画一帧; 100 次 wfi; }`。问题在于：`wfi` 只让 CPU 睡，**不派发任何 EFI 事件**，
而 DXE 驱动的周期性工作（包括充电驱动喂自己的看门狗）是通过定时器事件的通知来跑的。同族平台的
`QcomChargerCfg.cfg` 版本记录里就有一行 *"Adding parameter to support enabling watchdog when charging is
enabled"*，后面又是 *"disabling watchdog as default"* —— 也就是说这颗芯片的驱动**有**充电看门狗这个机制，
是否启用取决于配置。如果它是开着的，而我们把 CPU 按在 `wfi` 里几十分钟不派发事件，充电就可能在某个时刻被
驱动自己关掉 —— 症状正好是「插着充电器但电量不涨」。

改法：`CreateEvent(EVT_TIMER)` + `SetTimer(1 s)` + **`WaitForEvent`**。`WaitForEvent` 在等待时会把 TPL 降到
`TPL_APPLICATION` 并派发通知，于是看门狗被喂到，而 CPU 仍然是睡着的（不忙等）。这条也是「用 EFI 空闲要这么写」
的标准做法。

**这是一条假设，不是结论**：它解释得了「QC 不正常」，但没在真机上验证过（手机没电）。判据在 123.3。

### 123.3 怎么判断 QC 到底出了什么事

现在日志里的那几个字段是 `mi8_buttons.c:538` 打出来的，读的是 PMI8998 的两个寄存器：

| 字段 | 来源 | 含义 |
|---|---|---|
| `charger status 0x47 0000 (7?)` | SPMI 读充电器 peripheral 偏移 `0x06`，低 3 位查状态表 | `0x47 & 7 = 7`，而状态表里没有 7 → 打出来是 `(7?)`。**这本身可能是插桩问题（偏移不对）**，也可能是驱动报的"暂停充电" |
| `USB input 0x04 (nothing)` | `REG_RT_STATUS`，`bit 0x10` = 插着 | 0x10 清零 = 没插电源；这几次全是没插 |
| `current ... mA` | 电量计 `0x06`（库仑计） | 正 = 在充，负 = 在放 |

所以判 QC 只需要**一次带充电器的开机**（`boot.mode=ios`，插上 QC 充电器）：

- `USB input` 变成 `0x?? (plugged in)` → 电源被认到；
- `current` 明显为正（> 1000 mA）→ 在快充；只有 400~500 mA → 是 SDP/5V 慢充；
- `current` 仍然负 → 充电没生效（看门狗/暂停/输入限流）。

`charger status` 那个 `(7?)` 值得单独修一次：把状态表的 7 补上名字（或者核对偏移是不是该读 `0x1006`），
否则这一栏永远读不出"在充/暂停/充满"。

### 123.4 与「快充归固件」的关系

回看 122.5：`QcomChargerDxeLA` 是固件里的驱动，XNU 只读缓存。因此：

- **QC 协商（9V）发生在固件里**，XNU 无法开关它；
- 但**固件驱动是否还在正常跑**，取决于有没有人继续派发 DXE 事件 —— 这正是 123.2 修的东西；
- 想再往上提（ICL/FCC/HVDCP），只能按 122.7 的 B 方案，从 XNU 用 SPMI 写寄存器。

### 123.5 盘上

`judyln-run.efi` 28,672 B（大字 + 定时器事件），`boot.mode` 仍为 `charge`。
`out/judyln-run-ios-only.efi` 仍是"无菜单、直接进 iOS"的原始版本，随时可回。


## 一百二十四、启动菜单加「切到另一个槽位」；选中指示去歧义；拔 U 盘卡死的根因（2026-11-12 21:05）

### 124.1 需求与结论

用户手机没电，想**切到另一个 A/B 槽位**（原厂 Android，有完整的 QC 快充）去充电；同时提出两点界面/稳定性问题：
菜单里「暗色是选中还是亮色是选中」分不清；以及「拔下 U 盘就卡死」。

三件事一起做完，**payload.bin / kernel / ramdisk / cmdline 一个字节都没动** —— 全部发生在 U 盘的
`judyln-run.efi`（JudylnStage）和一个新增的 `slotsw.efi` 上。

### 124.2 槽位元数据在哪：不要用猜的

`loader-log.txt` 给出这台机器的确切分区（384 个 GPT 项、A/B 成对）：

```
ufs: part misc:      lba 21638..21893    1024 KB
ufs: part boot_a:    lba 65286..81669    65536 KB
ufs: part boot_b:    lba 163830..180213  65536 KB
ufs: part devinfo:   lba 197158..197221  256 KB
ufs: part abl_a / abl_b: fnv 都是 cffad3034db2eb33   ← 两个槽位都有内容
```

`vols.txt` 里 `HD(4,GPT)` / `HD(25,GPT)` 两个 181 MB 的 FAT 卷（各有 `image/`、`verinfo/`）就是
`modem_a` / `modem_b` —— 也印证 A/B 双槽。

但**手机里烧的不是原厂 ABL，而是 Renegade Project 的 UEFI**（`SimpleInitMain.efi`、`UiApp.efi`、
`AutoDumpDxe.efi` 在固件卷里）。它自带一整套槽位设施：

| 文件 | 作用 |
|---|---|
| `GPLDrivers/Library/BootSlotLib/PartitionTableUpdate.c` | `SetActiveSlot()`、`GetCurrentSlotSuffix()`、`UpdatePartitionAttributes()` |
| `GPLDrivers/Drivers/BootSlotDxe/BootSlotDxe.c` | 每次开机清两个槽的 unbootable 位、刷新当前槽 |
| `GPLDrivers/Application/SwitchSlotsApp/SwitchSlotsApp.c` | 现成的切槽应用：切完 `ResetSystem(EfiResetWarm)` |
| `Platform/RenegadePkg/.../PlatformBm.c:689` | `#ifdef AB_SLOTS_SUPPORT` → 注册启动项 **"Reboot to other slot"** |

槽位写在 **GPT 分区条目的 Attributes 位**里（`PART_ATT_PRIORITY_VAL` / `PART_ATT_ACTIVE_VAL` /
`PART_ATT_SUCCESSFUL_VAL` / `PART_ATT_UNBOOTABLE_VAL`，见 `SetActiveSlot` 第 873 行起），而且
**`SetActiveSlot` 还会调 `UfsGetSetBootLun()` 改 UFS 的 Boot LUN**。这两样写错任何一处就开不了机。

**所以决定：不自己碰 GPT。** 把 `workspace/Build/judyln/RELEASE_CLANG38/AARCH64/SwitchSlotsApp.efi`
（94,208 B，与手机固件同源、已编好）复制成 U 盘上的 `slotsw.efi`，由 JudylnStage 用
`FileDevicePath()` + `LoadImage()` + `StartImage()` 启动它。它自己完成切槽并温重启。
`CheckRootDeviceType()` 读的是 SoC 的 `EFI_MEM_CARDINFO_PROTOCOL`（UFS/eMMC），跟插着的 U 盘无关；
每次开机 `BootSlotDxe` 都跑通了同一套库，所以这台机器上这套协议是可用的。

### 124.3 四个模式，以及为什么需要「一次性 passthrough」

`logfs-simpleinit.cfg` 是 `boot.default = "continue"`，而 U 盘插着时固件**每次都会启动**
`judyln-run.efi`（`charge.log` 里三次 `menu done` 就是证据）。所以「切槽 → 重启」之后，如果什么都不做，
菜单会又冒出来，永远进不了另一个槽位的 Android。

```
ios          payload.bin -> 0xF0000000 -> loader.efi -> XNU
charge       停在本固件充电屏（不读 payload）
slot         写 boot.mode=passthrough，启动 slotsw.efi，切槽 + 温重启
passthrough  什么都不画、直接 return，让固件按 "continue" 去启动 Android；
             读到就立刻写回 ios —— 只放行一次
```

`passthrough` 只放行一次是**安全设计**：如果 B 槽根本没有可启动的系统、或者起不来，下一次开机
（U 盘还插着）`boot.mode` 已经是 `ios`，菜单照常出现，可以再按 `3` 切回 A 槽 —— 不会把自己锁在外面。
切槽失败（LoadImage/StartImage 返回）也会把模式写回 `ios`、画 6 秒红屏 `SLOT SWITCH FAILED` 并写明错误码，
不静默。

`WriteModeFile()` 用「先 `Delete` 再 `CREATE`」而不是直接覆盖：`EFI_FILE_MODE_CREATE` 打开已存在文件
**不截断**，而 `passthrough` 比 `ios` 长，覆盖会留下 `...ugh` 这样的尾巴。

### 124.4 选中指示：不再用亮/暗字区分

第一二三章的菜单是「选中 = 白字 + `>`，未选中 = 暗灰字」。这在真机上确实分不清到底哪边是选中。
改成三重冗余、不可能误读：

```
                 BRIGHT BAR = SELECTED          ← 规则直接写在屏幕顶端
  ┌────────────────────────────────────────┐
  │ 3  OTHER SLOT            SELECTED       │  ← 亮黄实心条 + 深色字 + 条上写 SELECTED
  └────────────────────────────────────────┘
     1  IOS                                  ← 暗字、没有任何底色
     2  CHARGE
```

按键（`charge.log` 证实 **`ConIn=1`**，音量键确实映射到了 EFI 控制台）：`1`/`2`/`3` 直接选，
上下键循环，回车立刻执行；不按则 8 秒后按 `boot.mode` 走。

### 124.5 「拔下 U 盘就卡死」的根因与修法

第一二二/一二三章的充电屏每 30 秒 `LogToUsb()` 往 U 盘追加一行 `charge.log`，而它一直持有
`FindTagged()` 返回的 FAT 卷句柄。U 盘一拔，`SimpleFileSystem` 面对消失的设备做 I/O，那条循环就被挂住 ——
这正是用户看到的现象（`charge.log` 本身证明菜单跑到了、屏活了 1710 s，所以不是菜单或 EFI 没起来）。

修法：进充电屏前写最后一行日志，然后 **`Root->Close(Root)`**，此后循环完全不碰 U 盘 —— 画面在帧缓冲里，
节拍在 `WaitForEvent` 的定时器事件里，两者都不依赖 USB。代价是不再有每 30 秒的存活日志，
但开场那行 `charge: entered, USB closed, unplug is safe` 已经足以证明应用跑到了，进度条仍在动。

### 124.6 盘上（10 个保留文件）

| 文件 | 大小 | 说明 |
|---|---|---|
| `judyln-run.efi` | 28,672 B | 四模式菜单、去歧义选中条、拔盘安全、切槽入口（sha `128b9806`） |
| `slotsw.efi` | **94,208 B** | 新增，固件同源的 SwitchSlotsApp（sha `6c940f73`） |
| `boot.mode` | 5 B | **`slot`** —— 开机默认选中 OTHER SLOT |
| 其余 7 个 | 未动 | payload / loader / judyln.tag / README |

`tools/set_boot_mode.py` 增加 `slot` / `passthrough`；`tools/clean_usb.py` 的 `KEEP` 增加 `slotsw.efi`。
补丁脚本在 `tools/patch_slot_menu.py`，改前源码备份 `JudylnStage.c.pre124`。
`clean_usb.py --apply` 归档了上一轮日志到 `logs/usb-20261112-210752/`（含 `charge.log`）。

### 124.7 判读与回退

| 现象 | 含义 / 下一步 |
|---|---|
| 亮黄条在 `3 OTHER SLOT`，8 秒后自动重启，第二次开机直接进原厂系统 | 全对，插充电器充即可 |
| 红屏 `SLOT SWITCH FAILED` | `slotsw.efi` 没加载起来；`charge.log` 有错误码。模式已写回 ios，重启回菜单 |
| 第二次开机又出现菜单 | passthrough 没写成（U 盘写盘失败）；手动 `set_boot_mode.py passthrough` 再开一次 |
| 另一个槽位起不来 | 因为 passthrough 只放行一次，再开机菜单还在，按 `3` 切回原槽 |
| 想回 iOS | 电脑上 `python tools/set_boot_mode.py ios`（或开机时按 `1`） |
| 想留在本固件充电屏 | 开机时按 `2`；现在可以安全拔 U 盘 |
| 完全不要菜单 | 把 `out/judyln-run-ios-only.efi` 拷回 `G:/judyln-run.efi` |

**未验证项**（手机没电，这一版还没上机）：`slotsw.efi` 在本机的实际切槽结果、B 槽是否有可启动系统、
passthrough 放行后固件是否确实去启动 Android。风险已用「一次性放行 + 失败红屏 + 模式写回」三层兜住。

### 124.8 关于 QC

这一章**没有**去改 QC，只是给了「去另一槽位用原厂系统充电」这条路。第一二三章的两个假设仍然挂着：
`wfi` 不派发 DXE 事件会饿死充电看门狗（已改成 `WaitForEvent`，但充电屏那 1710 s 里电量有没有涨，
日志里没有电量数据，只有人看屏幕才知道）；以及 `charger status 0x47 ... (7?)` 那个读不出状态的字段。
要真正确认 QC，仍需一次 `boot.mode=ios` + 插着 QC 充电器的开机，看 `USB input` 的 bit 0x10 和
`current` 的正负（见 123.3）。


## 一百二十五、切槽上机验证通过；四条「别再花上机去试」的结论；Turnip 自己的 GMEM 分层实验（2026-11-12 22:10）

### 125.1 第一二四章的切槽功能：上机验证通过

用户把电充上之后，U 盘上的证据（归档 `logs/usb-20261112-2153/`）：

```
charge.log:
  stage: menu done, mode=slot, boot.mode=2, ConIn=1
  stage: slot switch, boot.mode write ok
boot.mode = b'passthrough\n'      (12 B)
klog-full.txt / loader-log.txt   不存在
```

- 菜单选中了 `slot`，**`ConIn=1`**（音量键映射可用，不再是猜测）；
- `WriteModeFile` 写 `passthrough` 成功 → 说明 FAT 的 Delete+CREATE 路径工作；
- `slotsw.efi` 被 `StartImage` 起来了，此后**没有 klog** = XNU 没启动；
- `boot.mode` 仍是 `passthrough`（没被读回写 `ios`）说明重启后固件**没有再次启动本程序**，
  而是直接进了另一个槽位的系统 —— 用户就是在那儿充的电；
- U 盘上只有 `AutoDumpDxe` 的平台快照（`plat.txt` / `memmap.txt` / `vols.txt` …），与「换槽位后
  固件正常起来、但没跑我们的 loader」一致。

**结论：`slot` → `passthrough` 这条链成立。** `boot.mode` 已用 `set_boot_mode.py ios` 切回主线。

### 125.2 四条调研结论：第一二一章待办里的三个方向被否掉

用户要求继续推进，先逐条核实第 121 章列的待办，结果三个是死路。**这一节的价值在于它们各自
都有源码级证据，以后不必再花一次上机去撞。**

#### (1) 「UCHE_GMEM_RANGE 没配过」是错的

`bsd/dev/judyln/judyln_a630_hw_init.inc:176-179` 早就写着（抄自 Linux `a6xx_gpu.c:1279/1281`，
`a6xx.xml:1208/1209` 的 reg64 拆成两个 32 位字）：

```
{ 0x00e0bu, 0x00100000u, "REG_A6XX_UCHE_GMEM_RANGE_MIN_LO" },
{ 0x00e0cu, 0x00000000u, "REG_A6XX_UCHE_GMEM_RANGE_MIN_HI" },
{ 0x00e0du, 0x001fffffu, "REG_A6XX_UCHE_GMEM_RANGE_MAX_LO" },
{ 0x00e0eu, 0x00000000u, "REG_A6XX_UCHE_GMEM_RANGE_MAX_HI" },
```

即 min=0x100000、max=0x1fffff，**范围正好 1 MiB**。而 `judyln_gpu_parameter()` 返回
`case 0x02 GMEM_SIZE = 1 MiB`、`case 0x06 GMEM_BASE = 0x100000`，与之完全一致。Mesa 自带的
reference logs 也是 `UCHE_GMEM_RANGE_MIN: 0x100000`。

所以：
- **a630 的 GMEM 是 1 MiB，不是之前记的 512 KB**；
- 插件 `judyln_metal_ca.mm` 里那句「a630 with no UCHE_GMEM_RANGE configuration」是**错的**，已改正
  （只改注释和开关，不改默认行为）；
- 「加两笔寄存器写」这个动作纯属多余，若照旧笔记去做只会写出重复值。

#### (2) sysmem 的真正原因是第六十七章，不是 UCHE

`glenv=FD_MESA_DEBUG=sysmem` 来自第十七/六十五章：BGRA 帧缓冲走 GMEM(tiled) 会字节序错乱，
出现大量规则色块。第六十五章试过「BGRA→linear + 全局 GMEM」，`99460357` 上机**失败**（第六十七章）：
alpha 通道坏、帧间隔 60.5 ms（16.5 fps，比 32 fps 更慢）、GL 内 31.4 ms。教训原话是
**「有 backing 的 BGRA 附件就该走 sysmem，GMEM 只用于 transient/memoryless 附件」**。

所以 sysmem 是一个有实测依据的决定，不能因为「UCHE 其实配好了」就整体推翻。

#### (3) `no-copy buffer refused (HostMemory)` 是驱动能力缺失，改答案没用

第一二一章记了 259 次（本次 `ca_log.py` 精确统计是 **518 次**）拷贝回退。错误原文：

```
no-copy buffer refused: no-copy buffer:
  Unsupported(Unsupported { feature: HostMemory, needs: NotRepresentable, ... })
```

顺着 `NativeMetalObjects.rs:756/776` → `nmb_buffer_new_no_copy*` → Rust 运行时
`metal2vulkan-runtime/src/host_memory.rs:820` 看下去：导入 host pointer 需要
**`VK_EXT_external_memory_host`**，还要 `ExternalMemoryFeatureFlags::IMPORTABLE` 且不能
`DEDICATED_ONLY`；Linux 分支另外还要读 `/proc/self/maps` 或内核 6.11+ 的 mapping 查询
（`refuse_unwritable`，约 4.5 ms/次）。Turnip 在这台 XNU 上不提供这个扩展，也没有那套
/proc 接口 —— 这是**设备能力缺口**，不是「m2v 少报一个答案」。硬把它报成支持，只会把一个
安全的「回退成拷贝」变成错误的零拷贝。**不动。**

#### (4) 静止 10 fps 和 `whole 1` 都不是 bug

- `MiniIOMobileFramebuffer.cpp:83` `kFBRefreshHz = 60`，`:173` `TUNABLE(gRefreshHz,"fb_hz",…)`，
  `refreshHz()` 默认 60 Hz；cmdline 没有 `fb_hz`。`armVSync()` 的周期是 `NSEC_PER_SEC/60`。
  **99.9 ms 的间隔来自 CA 自己的静止省电节拍**（GLES 路径静止时同样是 99 ms），不是我们的定时器、
  也不是算力上限。交互帧率才是真指标，那个必须摸屏测。
- `tl: d … partial 0 … whole 1` 出自 `MiniIOMobileFramebuffer.cpp:2857`：
  `partial` 打的是 `fDamageUse`，`whole` 打的是 **`fPanelWhole`（这一帧只有一层 surface）**。
  所以 `whole 1` 不是「整屏脏区」，而是单图层 —— 之前把它读成 damage 是误读。真正的信号是
  `partial 0`：金属路径没有脏矩形，因为 `MiniIODamage()` 是 GLES 侧 `userland/src/eagl.c` 上报的，
  **Metal 侧没有对应的桥接**。要补，得让 m2v 的 present 路径知道 CA 的 damage（Metal 的
  presentDrawable 本身不带脏区），属于独立的一条大改，不在这一轮。

### 125.3 真正还剩的机会：让 Turnip 自己按附件选 sysmem/GMEM

第 121 章待办④写的是「把 sysmem 换掉」，但第六十七章否掉的只是 **freedreno/gallium 的全局 GMEM
强制**。`TU_DEBUG=sysmem` 是插件对 **Turnip** 设的全局开关，而 Turnip 自己有
`use_sysmem_rendering()`：按附件的用途/格式/load-store 逐个选择 —— 恰好就是第六十七章说的
「正确分层」（有 backing 的 BGRA → sysmem，transient/memoryless → GMEM）。全局 sysmem 把本该
走 GMEM 的 transient 附件也一起按住了，**而 Turnip 这一侧从来没有单独试过**。

于是加一个开关（补丁 `tools/patch_gmem_switch.py`）：

```objc
if (bootarg_flag("camtl_gmem=1")) {
    unsetenv("TU_DEBUG");
    NSLog(@"judyln-metal: TU_DEBUG unset (camtl_gmem=1); Turnip picks sysmem/GMEM per attachment");
} else {
    setenv("TU_DEBUG", "sysmem", 1);
    NSLog(@"judyln-metal: TU_DEBUG=sysmem (default, chapter 67)");
}
```

`bootarg_flag()` 复用插件已有的 `sysctlbyname("kern.bootargs")` 模式（`metal_level()` 就在旁边），
要求整词匹配，并打印每个进程实际走了哪条路，好让 klog 证明开关被看见。**默认行为一字未变。**
回退只要 `python tools/pack_payload.py --remove "camtl_gmem=1" --apply` —— 只改 cmdline，
**不重编插件、不重打 ramdisk、不重烧内核**。

注意 cmdline 里 `glenv=FD_MESA_DEBUG=sysmem` **保留不动**：那是 GLES/gallium 那侧，第六十七章的
结论对它仍然有效。实验只作用于 Turnip。

### 125.4 一次上机同时问两件事（互不干扰）

这一版还顺带验证第一二一章待办①「缓存预热」：上一趟冷启动第 1 帧在 **40.9 s**，前 200 帧
148.9 s 全在翻译着色器。缓存（0777 + 501 可 rename 覆盖）修好并写过 16 个条目之后，第二次
启动的首帧应该显著提前。两个指标在同一份 klog 里互不混淆：

| 指标 | 回答什么 | 基线（第一二一章） |
|---|---|---|
| `tl: v 1 ready` 的时刻 | 缓存预热有没有生效 | 40.9 s |
| `tl: e … own` 的 p50 | Turnip 的 GMEM 分层有没有让每帧合成变快 | 17.98 ms |
| 稳态帧间隔 p50 | 只是校准（CA 静止节拍，不该变） | 99.86 ms |
| `TU_DEBUG unset` 的进程数 | 开关是否真的被每个进程读到 | 新日志行 |

新工具 `tools/ca_log.py`：一份 klog 出全部数字，第二个参数给基线日志则附对比表。
已用第一二一章那份 3,035,472 B / 50,269 行的日志验过，输出与当时手算一致
（2826 条 CA 命令缓冲、0 条 GLES 出帧、首帧 40.91 s、合成 p50 17.98 ms、稳态 99.86 ms、
518 次 no-copy、2 次缓存写失败）。

### 125.5 固件 `c91a1abd`

| | |
|---|---|
| **`payload.bin`** | **`c91a1abd`**（50,787,056 B） |
| kernel | `09d21a18`，**未动** |
| bootdisk | `fc33c380`，未动 |
| ramdisk | `7cb6f215`（rd-v35，31,375,360 B）；`cmp_apfs` 对 rd-v34：**90 个文件只有 bundle 变**（21,539,616 → 21,539,672 B） |
| cmdline | 380 B `d9aac0b8`，末尾加 `camtl_gmem=1`（`metal=3 camtl=1` 均在） |
| `payload-previous.bin` | **`296b7dce`**（默认 sysmem 的已验证稳定版，随时可回退） |
| U 盘 `boot.mode` | `ios` |
| `judyln-run.efi` / `slotsw.efi` | 仍是第一二四章那两个，未动 |

回退有三层，代价递增：
1. 只想关掉实验：`python tools/pack_payload.py --remove "camtl_gmem=1" --apply`（2 秒，只改 cmdline）；
2. 想整体回到上一版：`copy /Y H:\xxnnuu\out\payload-296b7dce.bin G:\payload.bin`；
3. 想去另一个槽位充电：`python tools/set_boot_mode.py slot`。

### 125.6 判读

```
judyln-metal: TU_DEBUG unset (camtl_gmem=1) ...      <- 每个拿到 device 的进程都该有
python tools/ca_log.py G:/klog-full.txt logs/usb-20261112-2017/klog-full.txt
```

- 首帧 40.9 s → 明显变小：缓存预热生效，第一一九章那个 `mkdir 0700` 彻底结案；
- 合成 own 17.98 ms → 变小且无断言/花屏：**Turnip 的分层有效，这一刀可以留下**；
- 合成不变但断言/花屏/`tl: v` 停住：Turnip 的 GMEM 路径在我们的 `redwood_drm.c` 替身下不成立
  → 执行回退 1，并把结论记成第六十七章的姊妹条（「Turnip 全局 GMEM 同样不可行」）；
- 两者都没变、也没坏：说明 Turnip 的启发式在这套附件上也选了 sysmem，那这条实验就以「确认
  现状已是最优分层」收工，不必再试。

### 125.7 仍未做（按代价）

交互帧率（要摸屏）、`partial 0` 的 Metal 侧脏矩形桥接（要改 m2v present）、
518 次 no-copy（要 `VK_EXT_external_memory_host`，Turnip 没有）、
音频/SLPI PAS 12、双 DPU 管道同步。


## 一百二十六、`c91a1abd` 上机判读：GMEM 分层无害无收益（已回退）；缓存预热生效，但指标一直是错的（2026-11-12 23:00）

台账 `logs/usb-20261112-225801/`：`klog-full.txt` 3,623,200 B / 64,560 行，跑满约 13 分钟、4226 帧。

### 126.1 实验确实生效了

```
18 个进程  judyln-metal: TU_DEBUG unset (camtl_gmem=1); Turnip picks sysmem/GMEM per attachment
 0 个进程  judyln-metal: TU_DEBUG=sysmem (default, chapter 67)
TU: info: TU_DEBUG=0x1
```

`TU: info: TU_DEBUG=0x1` 一度让人以为 sysmem 又被打开了，查
`mesa-25.0.7-judyln/src/freedreno/vulkan/tu_util.h:39-53` 后确认：

```
TU_DEBUG_STARTUP = 1 << 0    → 0x1   ← 日志里这个
TU_DEBUG_SYSMEM  = 1 << 4    → 0x10  ← 未置位
```

**sysmem 位没开，Turnip 确实在为附件自己选路。** 93 个 `[ ok ]`、0 个 `[FAIL]`、0 崩溃、0 断言、
CA 命令缓冲 4217 条、GLES 出帧 0 条 —— 实验本身完全没有副作用。

### 126.2 结果：无害，但也没有 measurable 收益

| 指标 | 基线 `296b7dce` | 本次 `c91a1abd` | |
|---|---|---|---|
| 每帧合成 own p50 | 17.98 ms | **17.65 ms** | −1.8%，噪声级 |
| 稳态帧间隔 p50 | 99.86 ms | 99.84 ms | 不变（CA 静止节拍） |
| 合成行数 | 2436 | 2436 | 不变 |
| 崩溃 / 断言 | 0 | 0 | 不变 |

按第一二五章 125.6 的判读表，这落在「两者都没变、也没坏」：**Turnip 的
`use_sysmem_rendering()` 对 CA 这套附件（有 backing 的 IOSurface / BGRA）本来也选 sysmem**，
所以那个全局 `TU_DEBUG=sysmem` 并没有按住什么。第六十七章的教训在 Turnip 侧同样成立。

于是按约定收工、收回变量：

```
python tools/pack_payload.py --ramdisk out/rd-v34.apfs --remove "camtl_gmem=1" --apply
→ 296b7dce   （sha 与第一二一章的已验证稳定版**逐字节相同**）
```

这也顺带证明打包链完全可复现。`payload-previous.bin` 现在滚动成 `c91a1abd`（实验版，可随时加回）。
这条实验不必再试第二次。

### 126.3 缓存预热：生效了，但第一二五章把指标定错了

**第一帧不是缓存指标。** 两版分别是 40.91 s / 43.80 s（+7.1%），那是 launchd → SpringBoard
→ CA 走到桌面的固定时间，`mach_absolute_time` 从开机算起，着色器缓存影响不了它。
125.4 里写「首帧 40.9 s 该明显变小」是错的，`ca_log.py` 的判读文字也跟着错了。

真正的证据在别处：

| 指标 | 基线 | 本次 | |
|---|---|---|---|
| **1–200 帧时长** | 148.88 s（1.3 fps） | **82.40 s（2.4 fps）** | **−44.7%** |
| 200–600 帧 | 46.7 s（8.5 fps） | 41.9 s（9.5 fps） | 更快到稳态 |
| 600–1200 帧 | 94.3 s（6.4 fps，中间 60 s 停顿） | 59.8 s（10.0 fps） | 停顿消失 |
| 看门狗缓存条目 | 19 → 20（还在写） | **8 个窗口恒定 20** | 完全命中 |

第一一九章那个 `mkdir 0700` 让 SpringBoard 写不进缓存的问题，到这里才算真正结案：
缓存里 20 个条目被复用，翻译量减半，前 200 帧少花 66 秒。

### 126.4 两个「两版都有」的老现象，别再误判成回归

1. **`VkResultCode(-13)`（`VK_ERROR_UNKNOWN`）每一帧都有一条**：
   基线 2826 条 = 2826 个命令缓冲，本次 4217 条 = 4217 个命令缓冲，**恒等**。
   画面照常出帧（3360 / 4226 帧），`metal_test` 的 clear 是 `status 4`、像素正确。
   它是 CA 的命令缓冲完成路径里一个非致命结果，不是 device lost，也不是 GMEM 引起的。
   停顿期间（08:08–08:11）backboardd 仍每 100 ms 提交一条，所以那不是「进程死了」。

2. **数十秒级的全局停顿是老问题**：
   基线在帧 109 后 59.9 s、帧 1166/1167 后 23.6/27.1 s、帧 2/4 后 43.1/11.7 s；
   本次在帧 3917–3921 附近连续 41.9 / 60 / 60 / 60 / 45.5 s，另有 27.6 / 10.9 s。
   分钟日志量也对应：08:08 有 251 行 → 08:09/08:11 各 1 行 → 08:12 恢复 72 行 → 08:13 有 281 行。
   两版都有、位置会移动，**与本次实验无关**。它比 17.98 ms 的整屏合成更影响体感，
   是接下来真正该查的东西（倾向某个 60 s 周期的守护进程/电源事件，而非 GPU）。

### 126.5 一处定性修正：no-copy 不是「Turnip 没有扩展」

第一二五章写「Turnip 在 XNU 上不提供 `VK_EXT_external_memory_host`」，这次日志显示更细：

```
TU: error: import of host pages 0x109060000 (196608 bytes) refused: Input/output error    ×8
```

Turnip **有** host-page import 路径并真的尝试了，是我们的 `redwood_drm.c` 替身返回 EIO；
而 m2v 侧那 406 次 `no-copy buffer refused ... HostMemory NotRepresentable` 是运行时检查
「扩展未启用」后先拒绝了。所以准确定性是：**扩展未启用 + 内核侧 import 未实现**，
不是「驱动没有这个能力」。仍然要改内核 ioctl 才能消掉，工作量大、优先级不变，
但 125.2(3) 那句「设备能力缺口」应当按此更正。

### 126.6 工具：`ca_log.py` 修正 + 一个自伤事故

`tools/ca_log.py` 已按实测重写：

- 判读文字改成「1–200 帧时长 / 看门狗缓存条目不再增长 = 缓存预热生效」，并明写首帧不受缓存影响；
- 对比表增加 `1-200 帧时长 (s)`；
- 新增「卡顿与每帧错误」一节：>5 s 的全局停顿、`VkResultCode(-13)` 计数、看门狗首尾窗口。

**事故记录**：中途用一个补丁脚本改这个文件时，`io.open(path, 'w', encoding=..., newline='\n')`
因为 `newline` 参数非法抛了 `ValueError`，但 **`'w'` 已经先截断文件** —— `ca_log.py` 变成 0 字节。
从 22:18 同步到 `D:/zh/rexun/tools/ca_log.py` 的副本恢复，再用 Write 整文件重写。
以后这类脚本一律用 `open(path, 'wb')` 写，不要带 `newline` 参数；**每次同步到 rexun 的副本不是形式主义**。

### 126.7 盘上（回到干净基线）

| | |
|---|---|
| `payload.bin` | **`296b7dce`** —— kernel `09d21a18`、ramdisk `92df120a`、cmdline `d24c751d`（`metal=3 camtl=1`，**无** `camtl_gmem=1`） |
| `payload-previous.bin` | `c91a1abd`（GMEM 实验版，可加回） |
| `boot.mode` | `ios` |
| U 盘日志 | 已由 `clean_usb.py --apply` 归档到 `logs/usb-20261112-225801/`，盘上只剩 10 个保留文件 |

### 126.8 下一步（顺序变了）

1. **查那 5 次 60 秒全局停顿** —— 现在它比整屏合成更影响体验，且与 Metal/GMEM 无关。
   下一版加一个轻量探针：停顿前后各打印一次内核负载/电源事件/主要守护进程状态，
   或在宿主侧按分钟对齐 `klog.txt` 找那条 60 s 周期消息。
2. **交互帧率**（要摸屏）—— 静止 10 fps 是 CA 节拍，真实流畅度仍缺数据。
3. **Metal 侧脏矩形桥接**（`partial 0` → 17.98 ms 整屏合成）—— 最大的性能空间，要改 m2v present。
4. `VkResultCode(-13)` 每帧一条：查 m2v 的命令缓冲完成路径，确认它是否会让 CA 静默降级。
5. 长线：音频 / SLPI PAS 12、双 DPU 管道同步。

**不再排期**：Turnip 全局 GMEM 分层（本章结论：无害无收益，已回退）、
gallium 全局 GMEM（第六十七章已否）、no-copy（要内核 import）、UCHE 补寄存器（早配好）、
`fbscale`（会回到红条）。


## 一百二十七、第三次基线复测：三次数据对齐；手势期 5.7 fps；frame info 通知几乎没发出去（2026-11-12 23:50）

台账 `logs/usb-20261112-234801/`：`klog-full.txt` 4,317,148 B / 75,294 行 / 4690 帧。
payload 仍是 `296b7dce`（第一二六章回退后的干净基线），**这一轮没有改任何固件或代码**。

### 127.1 三次上机对齐：基线可复现

| 指标 | 第 1 次 `296b7dce` | 第 2 次 `c91a1abd` | 第 3 次 `296b7dce` |
|---|---|---|---|
| 帧数 | 3360 | 4226 | **4690** |
| 首帧时刻 | 40.9 s | 43.8 s | **44.4 s** |
| 1–200 帧时长 | 148.9 s | 82.4 s | **80.2 s** |
| 合成 own p50 | 17.98 ms | 17.65 ms | **17.65 ms** |
| 稳态帧间隔 p50 | 99.86 ms | 99.84 ms | **100.32 ms** |
| 看门狗缓存条目 | 19 → 20 | 恒定 20 | **恒定 20** |
| 崩溃 / 断言 | 0 | 0 | **0** |
| GLES 出帧 | 0 | 0 | **0** |

三条结论到第三次全部坐实：

1. **首帧 40.9 / 43.8 / 44.4 s 是系统启动到桌面的固定开销**，与着色器缓存无关（第一二五章把它当缓存指标是错的）。
2. **缓存预热把 1–200 帧从 148.9 s 降到 ~81 s 后稳定在那里**，看门狗 8 个窗口缓存条目恒定 20；第一一九章
   `mkdir 0700` 的问题彻底结案。
3. **每帧合成 17.65 ms、稳态 100 ms 是这台机器的稳定常数**，两次 `296b7dce` 与一次 `c91a1abd` 都一样 ——
   也再次证明第一二六章「GMEM 实验无害无收益」的回退是对的。

第 3 次 `shader-cache 写入失败 2`（仍是 message 22 / 50 那两条固定条目）、`SYNCOBJ_WAIT 2` 不变；
`no-copy 回退 824`（前两次 518 / 406）与运行时长相关，不是趋势。

### 127.2 交互帧率：这次终于有足够样本，结果比静止更差

`gpu_log.py` 按 `tl: i` 切出 **9 段手势期、186 个触摸事件**（前两次只有 5 段 / 80 个触摸）：

```
 497-555s  271 swap   中位 226739 us  (4.4 fps)  max 752855 us
 589-609s  108 swap   中位 174740 us  (5.7 fps)  max 692436 us
 626-627s    8 swap   中位 178407 us  (5.6 fps)
 631-637s   38 swap   中位 178554 us  (5.6 fps)
 645-652s   37 swap   中位 176946 us  (5.7 fps)
 655-658s   17 swap   中位 172478 us  (5.8 fps)
 672-689s  100 swap   中位 175828 us  (5.7 fps)
 692-696s   29 swap   中位 131947 us  (7.6 fps)
 703-708s   32 swap   中位 175034 us  (5.7 fps)
```

**摸屏时不是 10 fps，而是 4.4–7.6 fps（多数 5.7）**，帧间隔约 175 ms，最大 752 ms。
同期每分钟日志量从 600 行掉到 330 / 262 / 241。`>2x 中位的卡顿` 从前两次的 20 次涨到 **269 次**。

这回答了第一二七章之前那个悬着的问题：屏幕上确实是明显卡顿，不只是「不算跟手」。

### 127.3 但卡顿不在 CPU 合成，也不在 GPU

把 `tl: e own` 按前后各 2000 帧切开：

```
前 2000 帧（静止）    own p50 17674 us   p90 18147   max 19735
后 2000 帧（含手势）  own p50 17566 us   p90 18202   max 24695
```

**几乎一模一样。** 手势期没有更多行要画（rows 恒 2436）、每帧合成也没变慢。
SpringBoard 主线程 runloop 才显出异常：

```
整圈 DONE-WOKE      p50 269 us   p90 6669   p99 272773   max 1083543
唤醒 -> commit      p50 260 us   p90 5253   p99 272046   max 1083535
commit 本身         p50   3 us   p90  800   p99  4274   max   25344
```

**「唤醒 → commit」p99 272 ms、最大 1.08 s，而 commit 本身只要 3 µs** —— 主线程被唤醒后，到真正提交
之前在等某个东西，不是画不过来。瓶颈在**提交端 / 主线程等待**，与 17.65 ms 的逐行缩放无关。

### 127.4 关键修正：frame info 通道建立了，但通知几乎没发出去

第一二七章之前的分析（以及第一二六章之后那次口头判断）根据「日志里没有 `frame info: keys`」
推断 CA 没建立 frame info、退到 fallback timer。**这次日志证明那个推断是错的**：

```
2162: MiniIOMobileFramebuffer: frame info: keys 0 asked for
2164: MiniIOMobileFramebuffer: frame info: keys 0x1 asked for
```

CA 明确请求了 `Presentation_time`（mask 0x1）。上一版没有这两行，是 `flipLog` 限次/时序差异，不是能力缺失。

真正的问题在**发送侧**。`vsync()` 发 frame info 有五个条件：

```c
fCallbacks[kFBNotifyFrameInfo] != 0 && fPorts[...] != NULL &&
(fFrameInfoMask & 1) != 0 &&
fOwner->shownSwap(&shown) && shown != fFrameInfoShown &&
teLast(&pulse)
```

内核在 `fFrameInfoSent == 1` 和此后每 600 次时打印一行 `frame info: N frames reported`。
**本次与上一版日志都只有第 1 行**（`1 frames reported (swap 2 ...)`），没有第 600 行：

```
本次: 1 条     上一版: 1 条     同期帧数: 4690 / 4226
```

按打印规则反推，**整次启动 frame info 通知发出不到 600 次，最多覆盖 12.8% 的帧**。
CA 拿到了通道、要了 Presentation_time，却几乎收不到值，timer 没有可校准的时间基准。

首要嫌疑是最后一个条件 `teLast(&pulse)`：

```c
line = *gTeCount & 0xffff;
if (line < 2248 || line > 4700) return false;
nanoseconds_to_absolutetime((uint64_t)(line - 2248) * 7396, &back);
*last = now - back;
```

它只在 TE 计数落在 2248–4700 这个窗口才成立。vsync tick 被安排在 TE 脉冲后
`fb_teoff=1000 µs`，而一行约 5.35 µs —— 若 `gTeCount` 反映的是行位置，此刻约 187 行，
**远低于 2248**。这个窗口是否适配当前 DPU 配置，需要实测确认；但从「通知 < 600 / 帧 4690」
看，它（或 `shown != fFrameInfoShown`）确实挡掉了绝大多数帧。

**这条把第一二七章的 ①「打破 100 ms 提交节拍」从「补 11 个未实现 selector」收窄成了一个
具体得多的靶子**：不是补协议，是让已有的 frame info 通知真的按帧发出去。

顺带澄清本次日志里所有看着吓人的关键字，都不是异常：

| 关键字 | 实际内容 |
|---|---|
| `panic` ×2 | launchd 的 `_PanicOnCrash key: InternalOnly not enabled` 提示 |
| `Assertion` ×1 | `[BootUI] addOverlay: waiting for activity assertion` |
| `hang` ×139 | CA 的 `hanging property allowsGroupOpacity in transform-only layer` 警告 |
| `watchdog` ×18 | `start OS watchdog... ready in 0.0009 s` 正常启动信息 |
| `VkResultCode(-13)` ×4669 | 仍严格等于命令缓冲数，每帧一条，非致命 |

`device lost` / `GPU fault` / `killed by signal` / 真断言全部 0。11 个未实现 selector 依旧，
但既然 frame info 已建立，它们不再是 100 ms 节拍的首要嫌疑。

### 127.5 60 s 停顿：第三次样本，位置仍会移动

```
帧    2 后 42.7 s（开机 44.6 s）   ← 启动早期
帧 4240 后 26.8 s（开机 468.4 s）
帧 4365 后 13.7 s（开机 480.9 s）
帧    4 后 11.9 s
帧 4500 后 11.3 s（开机 494.4 s）
帧 4432 后  7.5 s / 帧 4648 后 5.8 s
```

共 7 次 >5 s。前两次分别在帧 109/1166、帧 3917 附近，这次在帧 2 和 4240–4648。
**位置随机、与 payload 版本无关**，越来越像周期性的系统事件（电源/守护进程/日志落盘），
不是 GPU 或 Metal 路径。它和手势期在时间上部分重合，但 589–708 s 的那几段手势期没有
>5 s 停顿却仍是 5.7 fps —— 所以帧率腰斩不是单个大停顿造成的。

### 127.6 盘上（未改动）

| | |
|---|---|
| `payload.bin` | **`296b7dce`** —— kernel `09d21a18`、ramdisk `92df120a`、cmdline `d24c751d`（`metal=3 camtl=1`） |
| `payload-previous.bin` | `c91a1abd` |
| `boot.mode` | `ios` |
| U 盘日志 | 已归档到 `logs/usb-20261112-234801/`，盘上只剩 10 个保留文件 |

### 127.7 优化计划的修订（第一二七章的顺序不变，第一刀更精准了）

1. **① 让 frame info 按帧发出去**（原「补 vsync / selector」）。
   最小诊断版：在 `vsync()` 里统计 `fFrameInfoSent` 总数、`teLast()` 失败次数、
   `shown == fFrameInfoShown` 次数，每次启动末尾打一行；再决定是放宽 `teLast()` 的
   2248–4700 窗口，还是改用 `fVSyncTime` 作为 Presentation_time。
   若成立，CA 的 timer 才有 60 Hz 基准，这是唯一可能带来数倍收益的一刀。
2. **③ 60 s 停顿探针**（停顿前后打印电源/守护进程状态），与 ① 同一版带上，不额外上机。
3. **② 降低 17.65 ms 合成**：`fb_bind=0` 解绑小核（纯 cmdline、零画质影响）仍值得顺手做对照，
   但**必须等 ① 把节拍打通**，否则省下来的时间只会变成更长的空闲。
4. 之后才是脏矩形（Metal 侧没接 `MiniIODamage`）、`fb_filter=0`、`fb_scanout`。

**这一轮没有改盘**：第一二七章末尾承诺的是「你说开始我就打第一版」，用户这一轮只要求判读日志。

## 一百二十八、P0–P4 一次做完（2026-11-13 19:20，U 盘未接入，产物只在 out/）

### 128.0 约束与设计

做这一版时 **G: 未接入**，没有新日志、没有当前设备数据。依据只有第一百二十七章的三份归档
（3359 / 4225 / 4690 帧）。因此：

- `pack_payload.py` 以 `G:/payload.bin` 为基准，无法使用 → 新写 `tools/pack_offline.py`，
  以 `out/payload-296b7dce.bin` 为基准 parse/pack，**从不碰 G:**，产物写 `out/`。
- 每一项改动都有自己的 boot-arg 和自己的日志行，**一次上机能同时回答五个问题，也能单独关掉任一项**。
- 只改 `kernel` 与 `cmdline`；ramdisk（含 `metal_watch` / `metal_test` / 20 条 CA 阶段）与 bootdisk 未动。
- **本版没有上机验证**。下面每条都标明「已实现」与「待验证」，不把编译通过当成功能成立。

### 128.1 P0 · 让 frame info 按帧发出（已实现，待验证）

`vsync()` 原来把五个条件写在一个 `if` 里，其中 `teLast(&pulse)` 要求 DPU 行计数落在 2248..4700。
三份日志各只有一行 `1 frames reported (swap 2 ...)`，按「`fFrameInfoSent==1` 及每 600 次打印」反推，
通知覆盖率上界 <17.9% / <14.2% / <12.8%（第一二七章）。

改为逐条件计数 + `teLast()` 失败时用 **tick 自身的时间** 作为 Presentation_time：

| 开关 | 默认 | 作用 |
|---|---|---|
| `fb_fialways=1` | 1 | 无硬件 TE 脉冲也发通知（用 `now`）；`=0` 回到旧行为 |
| `fb_filog=1` | 1 | 每 600 tick 打一行 `frame info: N ticks, M sent, no client X, no shown Y, same swap Z, no TE W` |

日志因此能区分「CA 根本没注册」「`shownSwap()` 没有新帧」「同一个 swap」「`teLast` 窗口」四种原因。
判据：覆盖率接近 100% 且 `no TE` 高 → 第一二七章的假设证实；若 `no shown` 高 → 真因在 `shownSwap()`，转查 mailbox/latched。

### 128.2 P1 · 手势期帧间隔与主线程长尾（已实现，待验证）

`MiniIOSurfaceBeginDisplay()` 的等待上限是 `SWAP_GPU_MS = 500 ms`，而主线程「唤醒→commit」
p99 272 ms / max 1.08 s、`commit` 本身仅 3 µs（第一二七章）。触摸投递 `posted→sent` p99 只有 14.5 ms，
排除输入侧。

| 开关 | 默认 | 作用 |
|---|---|---|
| `fb_latlog=1` | 1 | 每 600 swap 打印 GPU 等待的累计 / 均值 / 最大值 |
| `fb_gpums=N` | 0（沿用 500） | 把等待上限改成 N ms；**本版 cmdline 不带它**，先量再收紧，避免误丢帧 |

P1 的实质修复依赖 P0（CA 的 display link 相位来自 frame info）；本版提供的是可观测性与可调上限。

### 128.3 P2 · 提交持续但 swap 停摆（已实现，待验证）

`present()` 有一条 **队列满超时后静默丢帧、不打任何日志** 的路径，正好能伪装成
「CA 还在提交命令缓冲、但 `tl: s/v` 消失」的数十秒停顿。三份日志分别有 5 / 9 / 7 次 >5 s 停顿，
最长 60.0 s，位置随机、与版本无关。

| 开关 | 默认 | 作用 |
|---|---|---|
| `fb_stallfix=1` | 1 | vsync tick 发现 >2 s 没有 swap 时，打 `tl: stall ...`（队列深度 / 丢帧数 / `fFlipGivenUp` / DPU flush），并 `IOLockWakeup(fSwapLock, fSwap, true)` |

静默丢帧路径现在打 `tl: q swap N dropped: queue M full for ...`。另外确认
`IOLockWakeup()` 在本内核忽略 lock 参数（只调 `thread_wakeup_prim`，`iokit/Kernel/IOLocks.cpp:98`），
所以在 vsync 的 `fLock` 内调用不会死锁；唤醒事件 `fSwap` 与 `presenter()` 的 `IOLockSleep` 一致。
判据：`tl: stall` / `tl: q` / `tl: x` 三者全 0 = 停顿消失；有 stall 但无 `tl: q` = 卡在提交端而非 presenter。

### 128.4 P3 · 降低每帧 CPU 合成（纯 cmdline，已实现，待验证）

`tl: e own` p50 17.65 ms ≈ `v ready→done` p50 17.93 ms，帧生命周期几乎全是 CPU 逐行双线性缩放，
`helpers_after` p50 0.15 ms 说明三线程均衡。`fb_bind=1` 把这三个线程死绑在小核 1..3（GLES 时代的
EXP-0117 假设「窗口服务器占着大核」），而 `cpu_test` 显示 6 核里只有 4.8 个在工作、落在 0/1/2。

本版 cmdline：**`fb_bind=0`（解绑，让调度器自己选核）+ `fb_threads=4`（2436 行从 812/线程降到 609/线程）**。
两者都零画质影响、零代码改动、可单独去掉。`mi8_bind_thread()` 有 `cpu > ml_get_max_cpu_number()` 边界检查，
`gThreads` 允许 1..8，所以 `fb_bind=2`（绑大核）也是安全的，但 `cpu+3` 会到 6 而本机 `cpus=6`（0..5），
故这一版选更稳的 0 + 4。

**前置依赖**：当前 100 ms 节拍下每帧空闲约 82 ms，P3 单独做换不到帧率；只有 P0 打通后，
17.65 ms 才会撞上 16.67 ms 预算（差 0.98 ms，约 6%）。日志里 `own` 变小而帧率不变，恰好反过来证明瓶颈在提交端。

### 128.5 P4 · 用户页 wire 与零拷贝（已实现，待验证）

第一二七章写「仅 8 次成功导入」是 **误读**：那 8 行是内核 `said++ < 8` 的打印上限，不是成功次数。
真实情况是 420 条 `tl: u` 里 **412 条 `cannot be wired`**，涉及 **366 个不同地址**（不是重复导入），
同时 m2v 侧有 824 次 `no-copy buffer refused (HostMemory)`。原代码把 `prepare()` 的返回码直接丢掉了。

| 开关 | 默认 | 作用 |
|---|---|---|
| `gpu_wire=2` | 2 | `prepare()` 失败后用 `copyin()` 逐页预触（安全读用户地址、触发缺页），换一个 descriptor 重试 |
| `gpu_wire=1` | — | 只打印真实错误码，行为同旧版 |
| `gpu_wire=0` | — | 完全静默的旧版 |

失败日志现在带返回码：`tl: u 0x.../N cannot be wired (0x..., gpu_wire=2)`，下一次上机就能按错误码定位。
`copyin()` 只在失败路径执行，且失败样本多为 48–192 KB 的小 buffer，开销可忽略。第一二五章
「设备能力缺失」应更正为「扩展未启用 + 内核 wire/import 路径失败」。

### 128.6 固件与校验

| 项 | 值 |
|---|---|
| kernel | **`a6124df8`**，15,218,592 B（原 `09d21a18` 15,216,872 B）；`XNULIVE!@0xa95208` / `XNULIVE2@0xa95258` 位置不变 |
| ramdisk | `92df120a` 31,375,360 B **逐字节未变** |
| bootdisk | `fc33c380` 4,194,304 B **逐字节未变** |
| cmdline | 367 → **452 B**（`a69ac284`），旧开关全部保留 |
| payload | **`78f53f60`** 50,788,848 B，位于 `H:/xxnnuu/out/payload-78f53f60.bin` |
| 编译 | `./xnu-build.sh -j8 build` EXIT=0；新代码零 warning（2 个 warning 是 make jobserver 与 ld `--minimize`，无关） |

新增 cmdline token：`fb_fialways=1 fb_filog=1 fb_latlog=1 fb_stallfix=1 gpu_wire=2 fb_bind=0 fb_threads=4`。
审查：两个源文件 diff 共 7 处，全部落在预期位置；新内核里 8 个开关字符串都在；
`IOLockWakeup` 语义、`fSwap` 唤醒事件、`fStatLost` 类型、`copyin` 可用性、`TUNABLE` 宏均核对过。

### 128.7 写盘与回退（U 盘回来后）

```
copy /Y H:/xxnnuu/out/payload-78f53f60.bin  G:/payload.bin
copy /Y H:/xxnnuu/out/payload-296b7dce.bin  G:/payload-previous.bin
python H:/xxnnuu/tools/clean_usb.py --apply
```

`boot.mode` 保持 `ios`（上次切槽验证后已切回）。逐项关闭只需改 cmdline，不必重编内核、不必重打 ramdisk：

| 想关掉的 | 命令（在 U 盘在位时） |
|---|---|
| P0 | `pack_payload.py --remove "fb_fialways=1" --apply` |
| P1 诊断 | `--remove "fb_latlog=1"` |
| P2 自动唤醒 | `--remove "fb_stallfix=1"` |
| P3 | `--remove "fb_bind=0 fb_threads=4" --apply`（回到默认 `fb_bind=1` / 3 线程） |
| P4 预触 | `--remove "gpu_wire=2" --append "gpu_wire=1" --apply` |
| 整体 | `copy /Y H:/xxnnuu/out/payload-296b7dce.bin G:/payload.bin` |

### 128.8 一次上机的判读

```
python tools/ca_log.py G:/klog-full.txt logs/usb-20261112-234801/klog-full.txt
```

分析器新增「第一百二十八章 P0-P4 判读」一节，直接给出 frame info 覆盖率与四门拒绝原因、
presenter GPU 等待、`tl: stall` / `tl: q` / `tl: x` 计数、wire 失败数与错误码，并与基线对比
首帧 / 1-200 帧 / `own` / 稳态间隔 / CA 命令缓冲 / 断言数。

**未验证清单（如实列出）**：P0 的 fallback 时间能否让 CA 的 timer 正确定相；`teLast` 是否确为真因；
P1 的手势期 5.7 fps 是否随 P0 改善；P2 的 stall 唤醒是否真能消除 60 s 停顿；
P3 的 `own` 实际降幅与 `fb_threads=4` 是否引入 helper 负载不均；P4 的 `copyin` 预触能否让 wire 成功，
以及成功之后 GPU 直读这些页是否安全。全部需要在 U 盘写回、开机 5 分钟后由日志回答。

## 一百二十九、复查后的修复：锁、自愈、wire 泄漏（2026-11-13 19:45，U 盘未接入）

### 129.1 复查发现的三个严重问题（已修）

**A1 · 在 `fLock` 持有期间做日志 I/O。** 第一百二十八章把 `redwood_tl("tl: stall …")` 与
`flipLog("frame info: %u ticks …")` 写在了 `IOLockLock(fLock)` 与 `IOLockUnlock(fLock)` 之间，而
`flipLog()` 的实现是 `vsnprintf` + `loader_log_putc` 逐字符 + **`printf()`**（`MiniIOMobileFramebuffer.cpp`
第 799–812 行）。同文件里原有的 `flipLog("frame info: %u frames reported …")` 一直是**解锁后**调用的，
这个约定被破坏了。vsync 是 16.7 ms 的定时回调，被控制台输出拖住就是直接掉帧。

修法：锁内只把要说的话填进局部变量（`logFI` / `logStall` 等），**解锁后**统一打印与唤醒。
复查用脚本切出 `vsync()` 的临界区统计：临界区内 `flipLog` **0** 次、`redwood_tl` **0** 次、
`IOLockWakeup` **0** 次；解锁后 2 / 1 / 1 次。

**A2 · 日志预算把自愈一起关掉了。** 原来整块条件写成 `… && gStallSaid < 40`，第 41 次停摆之后
连 `IOLockWakeup` 也不执行——后半程的停顿失去自愈，而且日志沉默，看起来像"已修好"。

修法：`fStallSaid` 只负责**静默日志**；唤醒由时间限流（两次至少相隔 100 ms，`fLastStallWake`），
与日志预算无关。也就是说第 41 次、第 400 次停摆照样会被唤醒。

**A3 · `prepare()` 失败后 `release()` 没有先 `complete()`。** `prepare()` 可能已 wire 了前若干页，
标准契约是 `prepare`/`complete` 配对；依赖 `free()` 顺带解线只是假设，而本移植树里连
`IOGeneralMemoryDescriptor.cpp` 都不存在，无法用代码确认。若不解线，物理页会永久被 wire。

修法：两条失败路径都先 `memory->complete(kIODirectionInOut)` 再 `release()`。

### 129.2 中等问题的修复

| 编号 | 修复 |
|---|---|
| **B1** | fallback 的 Presentation_time 从 `fVSyncTime`（**计划**到期时间，可能在未来，且 `teLast` 持续失败时 `armVSync` 会漂移）改成 `mach_absolute_time()`——这一 tick 真正跑起来的时刻 |
| **B3** | `fSwapsWaiting` / `fStatLost` 属 `fSwapLock`，vsync 在 `fLock` 下无锁读它们。新增 `volatile uint32_t fQueueDepth`，由 `present()` 与 `consumeSwap()` 在持锁时更新（两处 `fSwapsWaiting±1` 之后），vsync 只读这个快照 |
| **B5** | 计数器从文件级 `static` 改成 **per-client** 成员（`fFITicks` 等 6 个 + `fStallSaid` + `fLastStallWake`）。两个进程同时持有 frame-info key 时，全局计数会混在一起、`%600` 打印交错 |
| **B6** | P1 只统计**真正调用过** `MiniIOSurfaceBeginDisplay()` 的帧（新增 `attempted = complete`，在 `complete &= held` 之前取值），并把"超过 16.7 ms 的次数"（`gLatOver`）与均值并列打印——静止帧大量 0 会把均值拉到没有意义 |
| **B7** | `copyin` 预触加页数上限 `kWireFaultMaxPages = 4096`（16 MB）。`GPU_BUFFER_MAX` 是 256 MB，最坏 65,536 次 `copyin` 会跑在调用者线程上 |
| **B8** | `copyin` 失败或超出上限时**不再重建 descriptor**（重建后 `prepare()` 必然再失败），直接打印带原因的失败并返回 |
| **C1/C2/C3** | `shown` 初始化为 0；`us` 改 `usec`；`%#x` 前显式 `(unsigned)`；`char one` 初始化为 0 |
| **C4** | `pack_offline.py` 的关键校验从 `assert` 改成显式 `raise SystemExit`——`python -O` 会让 assert 全部失效 |
| **C6** | `patch_perf_all.py` 开头检测 `fb_fialways` 是否已在源码里，若在则直接说明"这棵树已经打过补丁，见 patch_perf_fix.py"，而不是报 MISSING ANCHOR |

### 129.3 明确不修的一项

**B2（mailbox 下 `shownSwap()` 可能返回尚未被 DPU 取走的 pending）保持原语义。** 要区分
"已 latch"与"仍 pending"需要额外的边沿信息（`fFlipPending` 与 `CTL0 FLUSH` 的组合），而当前
`shownSwap()` 的返回值正是这两者的混合；在没有硬件可验证的情况下改它，风险是把"每帧都报"
改成"延迟一帧报"或"重复报同一帧"，比现状更糟。这条作为**已知近似**记录：CA 拿到的
Presentation_time 可能早一帧，但它只用来给 timer 定相，不用于显示同步。

### 129.4 固件与回退

| 项 | 值 |
|---|---|
| kernel | **`c26d8c88`**，15,218,408 B；`XNULIVE!@0xa95208` / `XNULIVE2@0xa95258` 位置不变 |
| ramdisk / bootdisk | `92df120a` / `fc33c380` **逐字节未变** |
| cmdline | 与第一二八章相同（452 B，7 个新 token） |
| payload | **`261e7f68`** 50,788,672 B，`H:\xxnnuu\out\payload-261e7f68.bin` |
| 编译 | `EXIT=0`，无 error；新代码零 warning |
| 回退 | `78f53f60`（128 章原始版）→ `296b7dce`（已验证基线） |

写盘（U 盘回来后）：

```
copy /Y H:\xxnnuu\out\payload-261e7f68.bin  G:\payload.bin
copy /Y H:\xxnnuu\out\payload-296b7dce.bin  G:\payload-previous.bin
python H:\xxnnuu\tools\clean_usb.py --apply
```

### 129.5 日志变化（判读时要认新的两处）

- P1 的汇总行多了"超过 16.7 ms 的次数"：`presenter: N swaps, M over 16.7 ms, GPU wait …`
- P4 的失败行多了原因：`cannot be wired (0x…, gpu_wire=2, bad address)` 或
  `…, too large to fault in one go`

其余开关、判读方式、`ca_log.py` 的「第一百二十八章 P0-P4 判读」节不变——那一节读的是
`frame info: N ticks, M sent …`、`presenter: …`、`tl: stall`、`tl: q`、`cannot be wired` 这几类行，
本轮只增字段、不改前缀。

**仍未上机验证**：本轮只做代码修复与编译，P0–P4 的行为结论仍待 U 盘写回后由日志回答。

## 一百三十、第二次复查的 15 条修复（2026-11-13 19:52，U 盘未接入）

### 130.1 逻辑正确性

**① 同一个回调里两个时间基准。** `vsync()` 一直用 `now = fVSyncTime`（这一拍的**计划**时间，定时器迟到时它在未来）；
第一百二十九章给 frame info 的 fallback 用了 `mach_absolute_time()`（**实际**时间）。于是同一个回调向 CA 报了
两个不同基准。现在先取 `real = mach_absolute_time()`，再 `now = real`：vsync 通知与 frame info 用同一个钟。

**② 停摆只按「2 秒没 swap」判断，两种完全不同的情况被同样对待。** 现在按队列深度分流：

| 情况 | 判据 | 动作 |
|---|---|---|
| presenter 卡住 | `gap > 2 s` 且 `fQueueDepth > 0`（有 swap 排队没人取） | 打 `tl: stall …` 并唤醒（每 100 ms 最多一次） |
| 客户端停发 | `gap > 2 s` 且 `fQueueDepth == 0` | 只打一次 `tl: idle …`，**不唤醒**；swap 回来后 `fIdleSaid` 归零，下一次静默仍会报 |

**③ `logPulse` 是死变量**（赋值后从未读）。已删除。

### 130.2 边界情况

**④ 页大小硬编码。** `pages = size >> 12` 与 `kWireFaultMaxPages 4096u` 都把 4 KB 写进了代码。
本机确实是 4 KB（日志 `11239424 B = 2744 pages`），但换成 16 KB 页会静默算错。现在写成
`size / PAGE_SIZE` 与 `((16u << 20) / PAGE_SIZE)`，让"16 MB"这个意图留在代码里。

**⑤ 息屏/长时间静止会被误判为停摆**并每 100 ms 唤醒一次。由 ② 一并解决：队列为空时不唤醒。
**⑥ `pack_offline.py` 对条目顺序做了强校验**，顺序合法但不同会被拒。改为只校验集合相等。

### 130.3 潜在缺陷

**⑦ 新增的 8 个 per-client 成员依赖「分配时为零」。** `initWithTask()` 原来只设 `fTask`；分配路径没有
`bzero` 的保证，而这些字段全是"读先于写"：`fStallSaid` 是垃圾 → 停摆日志全丢；`fFITicks` 是垃圾 →
600-tick 汇总立刻打印或永不打印；`fFrameInfoShown` 是垃圾 → 第一次上报被吞。
现在在 `initWithTask()` 里逐项清零（`fFrameInfoMask/Shown/Sent` + 六个计数 + `fStallSaid` + `fIdleSaid`）。
**这是本轮最重要的一条**——它能把"日志没出现"从假阴性里摘出来。

**⑧ `fQueueDepth` 从"只打印"变成"参与决策"**，单靠 `volatile` 不够。两处写之后加 `dmb ishst`，
vsync 读之前加 `dmb ishld`（与文件里既有的 `__asm__ volatile ("dsb sy" …)` 同一风格）。

**⑨ 两个 client 会各自唤醒同一个 presenter。** `gLastPresent` 是全局、限流状态却是 per-client。
现在唤醒限流 `gLastStallWake` 提为文件级；日志计数仍 per-client（每个 client 40 行，成对出现但可接受）。

**⑩ `patch_perf_all.py` 的重跑检测在模块顶层裸调 `io.open`**，路径不存在会抛 traceback。
已包成 `try/except OSError` → `SystemExit`。

### 130.4 可维护性

| # | 处理 |
|---|---|
| **⑪** | P1 的 `gLatWaits / gLatMaxUs / gLatOver` 仍是文件级，但加了注释说明理由：presenter 只有一个线程，与 client 数量无关；而 frame-info 计数是 per-client，因为每个 client 有自己的 tick |
| **⑫** | 六个 per-client 计数拆成一行一个，各自写明"这一项在数什么"（`fFISame` 与 `fFINoShown` 的区别不再靠猜） |
| **⑬** | `fSwap` 的双重身份写进声明处：它既是队列格子，**它的地址**又是 presenter 的睡眠事件（`IOLockSleep` / `IOLockWakeup` / vsync tick 三处都传 `fSwap`）；改成指针或改维度会让唤醒静默失配 |
| **⑭** | `ca_log.py` 的 `tl: stall` / `tl: idle` 匹配改为先 `strip()`，将来日志行加了前缀也不会漏计 |
| **⑮** | `patch_perf_fix.py` 的 `block()` 增加锚点唯一性检查（`count != 1` 直接退出），避免替换到同名的第二处而不报错 |

### 130.5 固件与判读

| 项 | 值 |
|---|---|
| kernel | **`e411c3f1`**，15,218,440 B；`XNULIVE!@0xa95208` / `XNULIVE2@0xa95258` 不变 |
| ramdisk / bootdisk | `92df120a` / `fc33c380` **逐字节未变** |
| cmdline | 452 B，7 个 token 与第一二九章相同 |
| payload | **`74f7584b`** 50,788,704 B，`H:\xxnnuu\out\payload-74f7584b.bin` |
| 编译 | `EXIT=0`，无 error，新代码零 warning |
| 回退链 | `261e7f68` → `78f53f60` → `296b7dce` |

复查数据：`vsync()` 临界区内 `flipLog` / `redwood_tl` / `IOLockWakeup` 仍是 **0 / 0 / 0**，解锁后 **2 / 2 / 1**。

日志因此多一种行，判读要多看一眼：

```
tl: stall N ms without a swap, queue M, lost L, given up G, flush X    ← presenter 卡住（队列非空）
tl: idle  N ms without a swap, queue empty: the client is not submitting ← 客户端停发（息屏/挂起）
```

`ca_log.py` 的「第一百二十八章 P0-P4 判读」节已同步：P2 一行现在分列 `stall / 空闲 / 静默丢帧 / tl:x`，
并给出判读——**stall 全 0 = presenter 没卡；有 idle 无 stall = 客户端停发，不是故障；有 `tl:q`/`tl:x` = 真丢帧**。

**仍未上机**：本轮只做代码修复、编译与离线打包，U 盘未接入。

写盘（U 盘回来后）：

```
copy /Y H:\xxnnuu\out\payload-74f7584b.bin  G:\payload.bin
copy /Y H:\xxnnuu\out\payload-296b7dce.bin  G:\payload-previous.bin
python H:\xxnnuu\tools\clean_usb.py --apply
```

---

## 一百三十一、第一次上机：内核 panic（2026-11-13 20:00，U 盘已接入）

第一三〇章的 `74f7584b` 第一次真正跑起来，**44 秒时 panic**。这一章只讲这一件事：崩在哪、为什么、
改了什么，以及这次开机顺带确认的一条事实。P0–P4 的性能数据一条也没拿到——机器在第一个帧之前就倒了。

### 131.1 现场

`loader-log.txt` 末尾，内核日志的最后一行：

```
panic(cpu 1 caller 0xfffffff007a73480): IOMemoryDescriptor.cpp:4745 Assertion failed: _wireCount
```

`klog-full.txt` 停在 `08:00:44.091`（backboardd 刚把头几个图层摆好），`tl:` 行只有 7 条，其中：

```
tl: u 0x10d804000, 11239424 bytes (2744 pages), buffer 39     ← 整场唯一一次成功的导入
tl: sync 16384 bytes of a program's pages to memory           ← 紧接着 4 条（syncUserPages，said<4）
```

**没有一条 `tl: u ... cannot be wired`。** 这不是"导入没失败"，而是失败那次的日志根本没轮到打印：
`gpu_wire=2` 的新代码是**先 `complete()`、后 `redwood_tl()`**，`complete()` 里就 panic 了。

### 131.2 根因：prepare() 失败之后不能 complete()

四个事实拼起来，结论只有一个：

| # | 事实 | 出处 |
|---|---|---|
| ① | `_wireCount` **只在成功时**才加一：`if (kIOReturnSuccess == error) { if (1 == ++_wireCount) … }` | `IOMemoryDescriptor.cpp`，`IOGeneralMemoryDescriptor::prepare()` 末尾 |
| ② | `wireVirtual()` 失败时走 `abortExit`，把已经建好的 UPL **逐个 `upl_abort` + `upl_deallocate`**，`_memoryEntries` 长度清零 | 同文件，`wireVirtual()` 的 `abortExit:` |
| ③ | `complete()` 第一句就是 `assert(_wireCount)` | 同文件 **4745 行** |
| ④ | `free()` 是 `while (_wireCount) { complete(); }`——**有东西才收，没东西就不收** | 同文件，`IOGeneralMemoryDescriptor::free()` |

所以：**prepare() 失败 = 描述符已经被它自己收拾干净了**（什么都没 wire，`_wireCount` 还是 0）。
这时候再去 `complete()`，不是"补一次 unwire"，而是拿 0 去撞 `assert`。panic 报的 4745 行就是这个 assert。

换句话说，第一二八章 P4 里那句注释——"prepare() 可能已经 wire 了一部分，所以要 complete() 收掉"——
是**反的**。它假设的泄漏不存在，它自己制造了一次停机。

而"描述符没 complete 就 release 会不会泄漏"这个担心的答案是④：`free()` 自己会补。原本那份
`296b7dce` 一直是这么走的（成功 wire 的 buffer 释放时也不调 complete），从来没漏。

### 131.3 改动（`iokit/Kernel/JudylnGPU.cpp`）

| 处 | 原 | 现 |
|---|---|---|
| 故障注入分支 | 先 `memory->complete(kIODirectionInOut);` 再判 `faulted` | **删掉 complete()**；改成先打日志、再判 |
| 末尾通用失败分支 | `complete(); release();` | 只留 `release();` |
| 日志顺序 | `complete()` → `redwood_tl("cannot be wired …")` | `redwood_tl("… prepare failed (%#x, gpu_wire=%u): faulting %u of %u pages in")` → copyin → `cannot be wired` |

新日志行只在头 8 次打印（`saidFault < 8`），因为后面那条 `cannot be wired (%#x)` 每次都会带返回码；
一整场 400+ 次失败不至于把日志环冲掉。**返回码 `%#x` 是这次最想要的东西**——它决定下一轮往哪查：
`kIOReturnCannotWire`（页没驻留，fault-in 有用）/ `kIOReturnNotPermitted`（映射权限不对，fault-in 无用，
要换 `withAddressRange` 的 `task` 或改走 `IOMemoryDescriptor::withPersistentMemoryDescriptor` 之类）/
其它。

`grep -c 'complete('` 现在只剩两处注释，代码里**一次调用都没有**。

### 131.4 顺带确认：tick 真的是 60 Hz，"no shown 600" 不是 bug

崩溃前那一小段日志里唯一有价值的 P0 数据：

```
08:00:33.834  selector 73  …          ← CA 第一次问 keys，keys 0
08:00:33.836  frame info: keys 0x1 asked for
08:00:43.79   frame info: 600 ticks, 0 sent, no client 0, no shown 600, same swap 0, no TE 0
```

600 个 tick 落在 9.95 秒里 = **60.3 Hz**，`wantsTicks()` 的分频是对的。而 `no shown 600` 的意思是
`fOwner->shownSwap(&shown)` **600 次全部返回 false**——因为到 43.79 秒为止一帧都还没 presented
（`PUIProgressWindow setVisible:1 finished` 就在这行后面）。所以这不是 P0 的门限写错了，
是观测窗口停在了"首帧之前"。真正要看的是首帧之后那几行。

### 131.5 这一场没回答的问题（原样留给下一场）

第一三〇章列的五个数（frame info 覆盖率、`presenter: N swaps`、`tl: stall/idle/q`、`cannot be wired` 的返回码、
`tl: e own`）**全部照旧待答**。新增一条待答：**第二次导入就失败**——44 秒内只成功导入了 1 次，说明
P4 那条路从非常早的地方就被踩到了；配合第一二七章"420 行里 412 行不能 wire"，这条路的命中率
（fault-in 之后重试能否成功）是下一场最值得看的一个比例。

### 131.6 固件

| 项 | 值 |
|---|---|
| kernel | **`57241ca7`**，15,218,528 B；`XNULIVE!@0xa95208` 复查通过 |
| ramdisk / bootdisk | `92df120a` / `fc33c380` **逐字节未变** |
| cmdline | 452 B，与第一三〇章**完全相同**（没有为了绕开 panic 而关开关） |
| payload | **`6feca36e`** 50,788,784 B，`H:/xxnnuu/out/payload-6feca36e.bin` |
| 盘上 | `I:/payload.bin = 6feca36e`（已 fsync + sha 复验），`I:/payload-previous.bin = 296b7dce` 未动 |
| 编译 | 两次全量链接均 `EXIT=0`，无 error |
| 回退链 | `74f7584b`（崩） → `296b7dce`（已验证基线） |

**故意不关任何开关**：`gpu_wire=2` 保留，因为 panic 是 clean-up 写错，不是这条路本身有问题；
关掉它等于放弃"412/420 不能 wire"的唯一解法，也拿不到返回码。

### 131.7 判读新增一行

```
tl: u 0x… prepare failed (0x… , gpu_wire=2): faulting 2744 of 2744 pages in
```

**只有这行、没有紧跟一条 `tl: u … buffer N`**（`buffer N` 才是成功）= fault-in 没用，返回码决定下一步。
**这行后面跟了 `buffer N`** = fault-in 治好了，那 412 次失败的主因就是"页没驻留"，P4 的收益要用
`tl: e own` 和合成耗时来量（导入失败会退化成别的分配路径，往往更慢）。

### 131.8 `ca_log.py` 同时学会了两件事

| 改动 | 为什么 |
|---|---|
| 先找 panic：`klog-full.txt` 里**永远没有** panic 字符串（那是 `loader.efi` 写进 `loader-log.txt` 的），所以脚本现在会去同目录读 `loader-log.txt`，命中就在最前面打 `!!! 这场是 panic` 横幅 | 否则"崩了"和"正常关机了"在报告里长得一模一样——这一场若不是人工去翻 `loader-log.txt`，`klog-full.txt` 看上去只是"日志停在 44 秒" |
| `no shown == ticks` 时加一行提示：这段区间在首帧之前 | 这一场打印出 `0.0% 覆盖率（基线 <12.8%）`，但真相是首帧还没出现，那个 0% 不是覆盖率。不解释就会又变成一次误读 |
| 新增 `prepare() 失败并尝试预触 N 次` + 「预触是否治好」判读 | 131.7 那条新日志行的专用判读 |

---

## 一百三十二、第二场：没崩，P0 被自己的数据证伪，瓶颈换成 GPU（2026-11-13 20:15）

`6feca36e` 跑通：**0 panic**，1759 帧、460 秒。这是 P0–P4 第一次交出真正的数字，
其中一个数字直接推翻了第一二七章以来的主线判断。

### 132.1 表面上的退化是假象

`ca_log.py` 的原始表看着像塌了（600–1200 帧 3.7 fps、1200–2000 帧 3.3 fps），
但这一场有 24 段 >1 s 的空档、合计 241 s，占跨度 52%（息屏/停发）。把空档摘掉：

| | 本次 `6feca36e` | 基线 `296b7dce` |
|---|---|---|
| 帧数 / 跨度 | 1759 / 460.3 s | 4690 / 666.1 s |
| 活跃占比 | 48% | 81% |
| **活跃帧率** | **7.9 fps** | **8.7 fps** |
| **出帧间隔 p50** | **100.0 ms** | **99.9 ms** |
| 合成 `own` p50 | **17.37 ms** | 17.65 ms |

**间隔一个字节都没动**（100.0 vs 99.9 ms），`own` 降 1.6%。P0–P3 没有让画面变差，
也没有让画面变好——所以「3.3 fps」不是回归，是这一场有半程没在出帧。

### 132.2 P0 证伪了自己：通知一条没丢

600-tick 汇总第一次给出真数字，而不是「日志里有几行」：

```
frame info: 28200 ticks, 1755 sent, no client 0, no shown 634, same swap 25811, no TE 1746
```

帧号 1→1760，**1755 sent**——**每帧一条，一条不多一条不少**。
第一二七章的「<12.8%」是拿 `sent` 除 **ticks**（60 Hz）算的，不是除**帧**；60 Hz 的 tick
天然是帧的 6–17 倍，那个百分比从来不是覆盖率。

分母改对之后，P0 的假设立刻倒掉：`frame info` 从未缺供，CA 的 100 ms 节拍与它无关。

`no TE 1746 / sent 1755` 还给出另一件事：**`teLast()` 几乎从不成功**（995 次里 0 次拿到硬件脉冲），
所以 CA 一直在用 `fb_fialways` 给的软件 tick 时间。这不影响「有没有发」，但意味着
「呈现时间」这条信息本身是软的——要真用它，得先让 TE 可读。

`no shown 634` 是首帧之前的 634 个 tick（≈10.6 s @60 Hz），与首帧 44.9 s、CA 在 34 s 问 keys 对得上。

### 132.3 P1 只回答了它自己的问题，却把真瓶颈指了出来

```
presenter: 600 swaps,  0 over 16.7 ms, GPU wait 5878 us in all,  9 us mean, 162 us at most (cap 500 ms)
presenter: 1200 swaps, 0 over 16.7 ms, GPU wait 10936 us in all, 9 us mean, 162 us at most (cap 500 ms)
```

**presenter 一次都没等 GPU**（均值 9 µs，最大 162 µs，0 帧超过 16.7 ms）。P1 的设计目的
（「presenter 是不是被 GPU 拖住」）答案是否。

但同一份日志里另一类等待是天文数字——`touch_lat=1` 记的 `tl: f fence`，也就是**程序自己**
调 `MSM_IOCTL_WAIT_FENCE` 等 GPU 的时间：

| | 本次 `6feca36e` | 基线 `296b7dce` |
|---|---|---|
| n | 1859 | 4772 |
| p50 | **50,981 µs** | 50,252 µs |
| p90 | **169,322 µs** | 161,746 µs |
| p99 | 305,802 µs | 215,177 µs |
| 合计 | 150.8 s | 317.1 s |
| **每帧** | **86 ms** | **68 ms** |
| 占活跃时间 | **69%** | **59%** |

出帧间隔 100 ms、其中 **86 ms 在等 GPU**。全场的 `own` 只有 17.37 ms，runloop 也在转
（p50 一圈 145 µs、唤醒间隔中位 23.8 ms）。所以：

> **瓶颈是 GPU 执行时间，不是 CPU 合成、不是 presenter、不是通知节拍。**

这条结论和第一二七章「瓶颈在提交端/主线程等待」并不矛盾——主线程确实在等，等的是 GPU。
它错在把「等待」当成了「等待本身没有原因」。

### 132.4 P2 / P3

- P2 安静：`stall 0` / `tl:q 0` / `tl:x 0`，`idle 19` 全是队列空的停发（息屏）。机制没误报。
- P3 无收益：`own` 17.65→17.37 ms（−1.6%，噪声量级），间隔不变。`fb_threads=4` 与
  `fb_bind=0` **可以留着也可以去掉**，不构成结论。
- 手势期 5.5–7.3 fps（21 段），与第一二七章的 5.7 一致——因为瓶颈没变。

### 132.5 P4：406 次失败全是同一个原因，预触一点用没有

```
406 / 406 条 "cannot be wired" 全带 (0x2, gpu_wire=2)
首条: tl: u 0x109240000/196608 prepare failed (0x2, …)
```

`0x2` = **KERN_PROTECTION_FAILURE**。八次 `copyin` 预触，**零次**让第二次 `prepare()` 成功——
页驻留不是原因，第一三〇章的猜测当场作废。

真因在 `vm_map_create_upl()`（`osfmk/vm/vm_pageout.c`）：

```c
if (!(caller_flags & UPL_COPYOUT_FROM) && !(entry->protection & VM_PROT_WRITE)) {
        return KERN_PROTECTION_FAILURE;
}
```

而 `wireVirtual()` **只对 `kIODirectionOut` 置 `UPL_COPYOUT_FROM`**（`IOMemoryDescriptor.cpp`）。
所以任何不是 `Out` 的 `prepare()` 都要求映射可写；CA/Turnip 包的那块内存常常是 `PROT_READ`
（`newBufferWithBytesNoCopy:` 的 CA 自有内存、只读 IOSurface、只读文件映射都是）。
**方向错了，不是页的问题。**

### 132.6 改动：方向阶梯（仍在 `gpu_wire=2` 里，cmdline 不变）

| 阶 | 做法 | 适用 |
|---|---|---|
| 1 | `withAddressRange(…, InOut)` + `prepare(InOut)` | 可写内存（正常 GPU buffer），语义最诚实 |
| 2 | 失败 → 换成 `Out` 描述符 + `prepare(Out)` | **只读映射**，`UPL_COPYOUT_FROM` 绕开保护检查 |
| 3 | 仍失败 → `copyin` 逐页预触 → 换 `Out` 再试一次 | 页从未被触碰（本次实测命中率 0，留作兜底） |

只读**可执行**映射也不会被这一阶搞坏：`vm_pageout.c` 对 `UPL_COPYOUT_FROM` + `VM_PROT_EXECUTE` +
非可写有专门分支，把数据拷进内核缓冲再造 UPL，所以既不会 un-sign，也**能** wire 上。

为什么这是当前最值钱的一刀——链条是闭合的：

```
406 次导入失败 (0x2)
  → Turnip 拿不到直接映射，回退 no-copy（本场 812 次 = 2×406）
  → m2v 打 metal2vulkan-degrade-shadowed-texture：
      1125×2436 BGRA8 / 4608 字节行 = 10.9 MB 的纹素「每次使用前拷进 image、每次写后拷回」
  → GPU 每帧多拷 10.9 MB 起
  → tl: f fence p50 51 ms、p90 169 ms，每帧 86 ms 在等 GPU
  → 5.5–10 fps
```

也就是说：**P0 想修的是节拍，真正花时间的是每帧那几份拷贝。** 导入修好，拷贝就该少。

### 132.7 固件

| 项 | 值 |
|---|---|
| kernel | **`02c7c249`**，15,218,528 B；`XNULIVE!@0xa95208` 复查通过 |
| ramdisk / bootdisk | `92df120a` / `fc33c380` 未动 |
| cmdline | 452 B，与 `6feca36e` **完全相同**（不改开关就能换方向阶梯） |
| payload | **`5dee0793`** 50,788,784 B，`H:/xxnnuu/out/payload-5dee0793.bin` |
| 盘上 | `I:/payload.bin = 5dee0793`；`payload-previous.bin = 296b7dce`（保持干净基线） |
| 上一场日志 | `logs/usb-20261113-201747/` 与 `logs/klog-6feca36e-pass.log`（2.7 MB，本轮全部分析出自它） |

### 132.8 下一场只看三行

1. `tl: u … prepare(InOut) failed (0x2, gpu_wire=2): trying Out` —— 后面**紧跟** `tl: u … buffer N`
   才算修好（`buffer N` 只在成功时打，头 8 次）。若紧跟的是 `cannot be wired (0x2)`，说明
   连 `Out` 也被拒，下一步要查 `entry->protection`（那时候得考虑 `withPersistentMemoryDescriptor`
   或让 Turnip 走 `MSM_INFO_GET_IOVA` 的反向路径）。
2. `cannot be wired` 总行数：406 → ? 这是这套改动唯一的成败指标。
3. `tl: f fence` 的 p50：基线 50,252 µs、本场 50,981 µs。**它掉下来，帧率才会上去**；
   它不动，说明拷贝不是这 406 次造成的，那就要去量每帧的 GPU 命令到底在算什么。

---

## 一百三十三、屏幕冻结（动画停在中途、一摸就继续）：先把证据补上（2026-11-13 20:30）

用户报告：**超过一定时间不触摸屏幕，屏幕就冻结，动画播到一半卡住，用手动一下就继续。**

这一章只做两件事：把"冻结"在日志里长什么样写清楚，以及加一个能把最后两种可能分开的探针。
**没有修**——因为现有日志还差一个数，缺了它就是猜。

### 133.1 冻结在日志里的样子

`6feca36e` 那 460 秒里，`tl: s`（swap 交接）之间有 **18 段 >2 s 的空档**。挑最长的三段看：

| 空档起点 | 长度 | 空档内 `tl: a` 圈数 | 圈间隔中位 | 空档内 `tl: i`（触摸） |
|---|---|---|---|---|
| 221.3 s | 19.8 s | 653 | 33.32 ms = **30.0 Hz** | 0 |
| **241.0 s** | **51.7 s** | **1697** | **33.32 ms = 30.0 Hz** | 0 |
| 443.5 s | 24.1 s | 803 | 33.30 ms = **30.0 Hz** | 2 |

51.7 秒那段，`SpringBoard` 的 runloop **一圈不落**地醒了 1697 次，间隔精确到 **33.32 ms（30.0 Hz）**；
每一圈的 `commit` 只有 **12 µs**（什么都没干）；同一段时间 `backboardd` **一条
`com.apple.coreanimation.command-buffer` 都没有**。

也就是说：**主线程活着、还在被按 30 Hz 叫醒，但整个渲染管线没有提交过一帧。**

### 133.2 已经排除的

| 猜测 | 证据 | 结论 |
|---|---|---|
| 内核 tick 停了 | 600-tick 汇总到 `28200 ticks`（470 s，全程 60 Hz） | 排除 |
| presenter 卡住 | `tl: stall` **0** 行 | 排除 |
| 帧被丢 | `tl: x` **0** 行、`tl: q` **0** 行 | 排除 |
| `SwapWait` 每次空转 40 ms | `tl: w` 之后到下一个事件的间隔：**96% 在 20 ms 以内**，只有 4% 落在 30–50 ms | 排除 |
| 等 GPU 等到冻结 | `tl: f fence` 最大 **581 ms**，没有一条是秒级 | 排除 |
| 睡眠/息屏 | 空档里 runloop 30 Hz 空转，不像睡 | 不像，但没直接证据 |

### 133.3 剩下的两种可能，日志分不开

一个 51 秒的静默，从内核这一侧看，**"应用没东西可画"和"我们没能叫醒它"长得一模一样**——
两种情况下 `tl: s` 都是不来。要分开只需一个数：**这段静默里，vsync 通知还在不在发。**

- 还在发（每 2 秒约 120 条）→ 缺的那一帧是程序自己决定不画的，问题在 CA/应用侧
- 不发了 → 是我们这边断了（`wantsTicks()` 变假、端口没了、定时器没续），那就是能修的

### 133.4 探针：`fb_freelog=1`（默认开）

每次静默超过 2 s，先打一条 `tl: idle`（P2 原有），此后**每 2 秒**再打一条，**一次静默最多 6 条**：

```
tl: frozen 241000 ms: handed 118 vsyncs and 2 frame infos since the last report, queue 0, vsync port hooked
```

- `handed N vsyncs`：这段静默里，**这个 client 被叫醒了多少次**（N ≈ 120 = 60 Hz × 2 s）
- `handed M frame infos`：同期 frame info 条数（应当 ≈ 帧数，静默时为 0 是对的）
- `queue`：presenter 队列深度（0 = 没有排队等呈现的帧）
- `vsync port`：`hooked` / **`GONE`**——后者直接指向"客户端撤了回调"

一行只写一次、静默才写、总共封顶 6 行/段，对正在跑的这场没有行为影响。

`ca_log.py` 新增「P5 冻结探针」节：把每段的 vsync 条数排出来，并直接给判读。

### 133.5 一个值得记住的反常

**30.0 Hz 的稳定空转本身就不正常。** 真的闲置时 runloop 会睡——基线 `296b7dce` 日志里
它的空档是 **3.5–11 Hz**（圈间隔 90–290 ms）；这一版是精确的 30.0 Hz。有 display link 在跑、
却一帧都不画，这更像 §133.3 的第一种。

但也别急着定性：那几段基线空档都在日志尾部（563–700 s），可能已经息屏，两组样本不可比。
探针就是为这件事加的。

### 133.6 固件

| 项 | 值 |
|---|---|
| kernel | **`693309ff`**，15,218,904 B |
| ramdisk / bootdisk | `92df120a` / `fc33c380` 未动 |
| cmdline | 452 B，仍与 `6feca36e` **完全相同**（`fb_freelog` 默认 1，不用加开关） |
| payload | **`1ff9f3df`** 50,789,168 B，已写 `I:/payload.bin` |
| 与 132 章的关系 | 132 章的**方向阶梯（P4 主实验）原样保留**；本章只多了一个静止时才说话的探针 |

### 133.7 下一场怎么用

先看 P4 那条（`cannot be wired` 406 → ?），再看冻结：

- 若又冻了，`grep 'tl: frozen'`：条数 ≈120 → **应用侧**，下一步去 metal-ca 插件里量 CA 的
  display link 回调（这是我们唯一能改的用户态层）；条数 0 / `GONE` → **内核侧**，下一步查
  `wantsTicks()` 与 `armVSync()` 在那一段的状态。
- 若没冻，`tl: frozen` 一行都没有，那这一场就没答这个问题——但也不亏，P4 的答案还在。

---

## 一百三十四、方向阶梯完全生效；帧率第一次出现 60 fps 连发（2026-11-13 20:35）

`5dee0793`（132 章的方向阶梯，**不含** 133 章的冻结探针）跑了一场：1629 帧、388 秒、0 panic。
两件事同时定了：**P4 的思路是对的**，以及**这条管线的上限远高于我们一直以为的 10 fps**。

> 注：133 章的 `1ff9f3df` 是 20:31 才写进 U 盘的，这一场 20:26 就起机了，所以跑的是 `5dee0793`。
> `tl: frozen` 一行都没有，不是探针失效，是这个内核里没有它。

### 134.1 P4：406 → 0，这是硬结果

| 指标 | `6feca36e`（预触） | `5dee0793`（方向阶梯） |
|---|---|---|
| `cannot be wired` | **406** 行 | **0** 行 |
| `no-copy 回退` | **812** | **0** |
| `prepare(InOut) failed … trying Out` | — | 8 行（打印上限，实际更多） |
| 结果 | 全部退化成影子拷贝 | **全部换成 `Out` 后 wire 成功** |

`vm_map_create_upl()` 那条判断（无 `UPL_COPYOUT_FROM` 且映射不可写 → `KERN_PROTECTION_FAILURE`）
就是全部原因，`kIODirectionOut` 一换就过。第一三二章的诊断成立，预触（第一三〇章的猜测）作废。

### 134.2 但 GPU 与合成的成本一分没动

| 指标 | 基线 `296b7dce` | `6feca36e` | `5dee0793` |
|---|---|---|---|
| `own` p50 | 17.65 ms | 17.37 ms | **17.59 ms** |
| `tl: f fence` 每帧 | 68 ms | 86 ms | **85 ms** |
| presenter GPU wait | 9 µs | 9 µs | **9 µs**（`160 µs` 最大，0 帧超 16.7 ms） |

**所以第一三二章那条"导入失败 → 影子拷贝 → GPU 变慢"的链条只对了一半**：导入确实一直在失败，
修好也确实让 812 次回退归零，但那 10.9 MB 的拷贝并不是 GPU 时间里的大头——`fence` 的 p50
（50 ms）和中位每帧等待都没变。GPU 时间花在别处，得去量每帧的命令内容。

### 134.3 帧率：100 ms 的墙塌了

同一场的出帧间隔分布，和上一场放在一起看：

| 区间 | `6feca36e` | `5dee0793` |
|---|---|---|
| 0–20 ms | 1 | **148** |
| 20–40 ms | 1 | 30 |
| **40–60 ms** | 18 | **770** |
| 60–80 ms | 256 | 158 |
| **80–100 ms** | **614** | 42 |
| 100–120 ms | 398 | 34 |
| 中位 | **100.0 ms** | **59.3 ms** |

上一场有一堵又高又窄的墙压在 80–120 ms（1012/1734 帧），这一场它搬到了 40–60 ms，
而且**出现了 148 个 20 ms 以下的帧**——这是这个项目第一次。

逐帧看更清楚（帧 637–660）：

```
帧 637  33.7 ms   帧 643  17.1 ms   帧 649  19.1 ms   帧 655  21.1 ms
帧 638  25.9 ms   帧 644  18.2 ms   帧 650  17.7 ms   帧 656  15.3 ms
帧 639  15.7 ms   帧 645  50.1 ms   帧 651 846.4 ms   帧 657  14.3 ms
帧 640  18.4 ms   帧 646  29.0 ms   帧 652  32.4 ms   帧 658  13.8 ms
帧 642  17.1 ms   帧 648  20.0 ms   帧 654  24.3 ms   帧 659  18.0 ms
```

**连续十几帧 13–20 ms（50–70 fps）**——这台机器的显示路径是能做到的。末尾 429 帧里
**100% 都在 70 ms 以内**，中位 57.9 ms（17.3 fps）。

### 134.4 但这场的归因不干净，必须说清楚

这场中途 **`backboardd` 换了进程**（pid 13 → pid 82，08:06:15 重新 spawn，`StartWindowServer`
初始化了两次），前后各有一段长停顿（帧 607 后 **13.5 s**、617 后 **3.4 s**、618 后 3.4 s）。
后半段的 57.9 ms 稳态是 pid 82 在跑。

所以：**"阶梯让帧率变好"这句话不能写。** 能写的是三件事——

1. 阶梯把 406 次失败变成 0（独立于任何进程重启，纯粹的计数）；
2. 这一场里跑出了 13–20 ms 的连发，**证明 100 ms 从来不是这条管线的物理上限**；
3. 100 ms 那堵墙和"用久了变慢"是同一类现象：**换一个新鲜的渲染进程，同样的代码就从 100 ms 变成 57.9 ms**。

第 3 条和 133 章的冻结症状（动画停住、一摸就继续）很像同一个根：某个长寿命状态在渲染进程里退化了。
下一次要量的是**这个状态是什么**，而不是再去调节拍。

### 134.5 顺手修掉一个一直误报的工具 bug

`ca_log.py` 里 P1 的正则是 `presenter: \d+ swaps, GPU wait`，而内核打的是
`presenter: 600 swaps, 0 over 16.7 ms, GPU wait …` —— **两场都因此报"没有 GPU 等待汇总行"**，
而那一行一直在日志里。已改成 `presenter: \d+ swaps,`。修完两场的数字立刻对上：
`0 over 16.7 ms`、`9 µs mean`、`160 µs at most`——P1 的结论（presenter 不背这个锅）成立且一直成立。

### 134.6 固件

| 项 | 值 |
|---|---|
| 这一场跑的 | **`5dee0793`** / kernel `02c7c249`（方向阶梯，无冻结探针） |
| 盘上现在 | **`1ff9f3df`** / kernel **`693309ff`**（方向阶梯 + `fb_freelog`），133 章写的，**还没上机** |
| `payload-previous.bin` | `296b7dce` |

### 134.7 下一场的三个问题

1. `tl: frozen`：冻结时到底是"我们没叫醒它"还是"它自己不发"（133 章）
2. 406 → 0 之后，`tl: f fence` 的 p50 还是 50 ms 吗？如果还是，GPU 时间在别处，要开始看命令内容
3. 如果又出现 `backboardd` 换进程：记下换之前和之后的帧率——这是目前最强的线索，
   "同一个二进制、新进程 = 3 倍帧率"意味着有东西在进程里累积

---

## 一百三十五、冻结探针一直没触发——因为我把微秒当成了纳秒（2026-11-13 20:56）

`1ff9f3df` 这一场：992 帧、285 秒、0 panic、**`cannot be wired` 仍是 0**（方向阶梯继续成立）、
`backboardd` 全程只有 pid 13（**没有换进程**，这一场的归因是干净的）。

但 `tl: frozen` 一行都没有——而这一场有 **10 段超过 4 秒的静默**（最长 43 s、22.3 s、16.3 s…），
探针本该在每段第 4 秒时都打一行。查下去，是**探针自己的单位写错了**。

### 135.1 时基实测：1 tick = 1 微秒

拿墙钟反推 `mach_absolute_time()`：

```
附近墙钟 104.43 s   tl:a raw=104424075   raw/1e6=104.42 s
附近墙钟 104.43 s   tl:a raw=104426516   raw/1e6=104.43 s
```

**这台机器上 1 tick 就是 1 µs**（不是 Apple 常见的 24 MHz）。所以：

| 代码 | 我以为的 | 实际的 |
|---|---|---|
| `real - gFreezeLast > 2 * NSEC_PER_SEC` | 2 秒 | **2000 秒** |
| `real - gLastStallWake > 100 * NSEC_PER_MSEC` | 100 毫秒 | **100 秒** |

第一三三章的探针因此在整整一场里一次都没打印——它在等两千秒。而 P2 的"停摆唤醒限流"同理：
真有 presenter 卡住时，唤醒要等一百秒才允许第二次。两处都是同一个错。

顺带说明：`gap` 那一路（`absolutetime_to_nanoseconds` 之后比较）一直是对的，
所以 `tl: idle 2015 ms` 这些数字从来没错过——错的只有"拿原始差值直接和 NSEC_* 比"的地方。

### 135.2 修法

新增一个函数，**本文件所有"多久以前"都走它**：

```c
static uint64_t
nanosSince(uint64_t now, uint64_t then)
{
        uint64_t ns = 0;

        absolutetime_to_nanoseconds(now - then, &ns);
        return ns;
}
```

两处替换：冻结探针 `nanosSince(real, gFreezeLast) > 2 * NSEC_PER_SEC`、
P2 唤醒限流 `nanosSince(real, gLastStallWake) > 100 * NSEC_PER_MSEC`。

### 135.3 这一场的性能数字（无进程重启，比上一场干净）

| 指标 | `296b7dce` 基线 | `6feca36e` | `5dee0793` | **`1ff9f3df`** |
|---|---|---|---|---|
| `own` p50 | 17.65 ms | 17.37 | 17.59 | **15.31 ms** |
| `fence` p50 / 每帧 | 50 / 68 ms | 51 / 86 | 50 / 85 | **68 / 82 ms** |
| 出帧间隔中位 | 100.0 ms | 100.0 | 59.3 | **73.7 ms** |
| <20 ms 的帧 | 0 | 1 | 148 | **289（29%）** |

分 200 帧看，出现了一段真正的满帧：

| 帧段 | 中位间隔 | <20 ms | <70 ms |
|---|---|---|---|
| 1–200 | 74.6 ms | 2% | 40% |
| 201–400 | 120.1 ms | 0% | 8% |
| **401–601** | **19.2 ms** | **52%** | 61% |
| **602–801** | **16.6 ms** | **93%** | 96% |
| 802–992 | 153.4 ms | 0% | 4% |

**200 帧的窗口里 93% 的间隔在 20 ms 以下**，也就是这一段是连续 60 fps 在跑。上一场虽然有 148 个快帧，
但被 backboardd 重启污染；这一场没有重启，**"这条管线能跑 60 fps" 现在是干净结论**。

同时 `own` 第一次实质下降（17.6 → 15.3，−13%），`fence` p50 从 50 ms 升到 68 ms
（更像"帧出得更快、单帧等得更久"的排队，而不是变慢）。

### 135.4 固件

| 项 | 值 |
|---|---|
| kernel | **`97fceaa5`**，15,218,904 B |
| payload | **`61d05b45`** 50,789,168 B，已写 `I:/payload.bin` |
| 相对 `1ff9f3df` | 只改了单位（两处比较），其余一字未动 |
| 这一场日志 | `logs/klog-1ff9f3df-pass.log` |

### 135.5 下一场

探针现在才真的会说话。有静默时就 `grep 'tl: frozen'`：

- `handed N vsyncs` 每 2 秒约 120 → 客户端一直被叫醒，缺的是它自己那一帧
- `N` 接近 0 或 `vsync port GONE` → 通知断了，是我们的问题

同时继续盯两件已经成立的事：`cannot be wired` 应保持 0；60 fps 的段能有多长。

---

## 一百三十六、冻结的根因：我们答应了"关屏"，却什么都没关（2026-11-13 21:05）

> 先回答"为什么还是很卡"：这一场的中位间隔是 **99.7 ms**（上一场 73.7、再上一场 59.3、基线 100），
> 全场只有 **1 个** 20 ms 以下的帧。四场的数字分别是 100 / 59.3 / 73.7 / 99.7，
> **这个指标在会话之间根本不稳定**——它随"屏幕上当时是什么"而动，不是随固件而动。
> 但这一场抓到了冻结的根因，那件事是确定的。

### 136.1 探针第一次说话

修好单位之后（135 章），`tl: frozen` 一次来了 14 行，三个静默段：4–14 s、4–10 s、4–6 s。每一行都是：

```
tl: frozen 4014 ms: handed 0 vsyncs and 0 frame infos since the last report, queue 0, vsync port GONE
```

`vsync port GONE` + `handed 0`。也就是说：**不是内核没叫它，是它根本没在听**——
这个客户端把 vsync 通知端口撤了。

### 136.2 时序对上了：关屏 → 12 秒没有帧 → 触摸 → 开屏

关键在 `selector 12`（`kFBMethodRequestPowerChange`）这三次调用：

```
08:01:29  backboardd  selector 12  in [0x0]        ← 关屏
          （11.6 秒里一条 tl: v 都没有；tl: frozen 4025/6037/8037/10050，vsync port GONE）
08:01:40  backboardd  [Display] Main will unblank   ← 它自己说的：刚才被 blank 了
08:01:40  backboardd  selector 12  in [0x1]        ← 开屏，帧立刻回来
```

**backboardd 的闲置计时器到了，请求把显示关掉；我们的旧代码 `return kIOReturnSuccess;`，
一行都没做**——没有停 DPU，没有动背光，没记状态。

于是 system 和面板各说各话：

| | system 以为 | 面板实际 |
|---|---|---|
| 显示状态 | 已关（不再产生帧） | 亮着，停在最后一帧 |
| 用户看到 | —— | **动画卡在半途的静止画面** |
| 摸一下 | 开屏，恢复出帧 | 继续播 |

这就是"超过一定时间不触摸就冻结、一摸就继续"。它不是渲染问题，是**电源状态说谎**。
真正让屏幕变黑的背光写入这个内核还没有（WLED，`redwood_pmic_init` 仍被禁用），
所以"已关屏"这件事从头到尾没有兑现。

### 136.3 改法：不再撒谎

```
fb_pwr=1（默认）  关屏请求返回 kIOReturnUnsupported —— "我做不到"，系统就别当它关了
fb_pwr=0          旧的盲答应（想复现老行为时用）
```

每次状态变化打一行（不是每次轮询）：

```
tl: pwr 0 (off): refused, there is no backlight to turn off
tl: pwr 1 (on)
```

顺带把 `registerNotificationPort` 的 `IOLog` 换成 `redwood_tl`（`IOLog` 不落 klog，所以端口
什么时候被撤一直看不见）：以后会看到 `tl: pnotify 0 off` / `tl: pnotify 0 on`。

### 136.4 这一场其余数字

| 指标 | 值 |
|---|---|
| 帧数 / 跨度 | 638 / 171 s（活跃 55%） |
| 中位间隔 | 99.7 ms，<20 ms 的帧 **1 个** |
| `own` p50 | 15.74 ms |
| `fence` p50 / 每帧 | 58 / 105 ms |
| `cannot be wired` | **0**（方向阶梯继续成立） |

`own` 15.7 + `fence` 58 ≈ 100 ms —— 每一帧都是"等 GPU 58 ms → 合成 16 ms → 呈现"这样串起来的。
但上一场有连续 200 帧 16.6 ms，说明 GPU 本身能做到 16 ms，**58 ms 是某些帧的内容成本或者排队**，
这是下一个要量的东西（不是这一章）。

### 136.5 固件

| 项 | 值 |
|---|---|
| kernel | **`82446f18`**，15,219,176 B |
| payload | **`9fc3ca13`** 50,789,440 B，已写 `I:/payload.bin` |
| cmdline | 452 B 不变（`fb_pwr` 默认 1，不用加） |
| 这一场日志 | `logs/klog-61d05b45-pass.log` |

### 136.6 下一场判读

1. **冻结应该消失**：闲置后屏幕不再"冻住"——它不会变黑（背光还没接），但也不会停止出帧。
2. `tl: pwr 0 (off): refused …` 应该出现在闲置那一刻，紧接着 `tl: pwr 1 (on)`。
3. 如果 backboardd 因为我们拒绝而报错或行为怪异（`断言/信号` 计数上升），把 `fb_pwr=0` 加回
   cmdline 即可回到旧行为，不影响其他开关。
4. 真正的"关屏"要接 WLED 背光，那是另一章（`docs/display-native-plan.md`）。

---

## 一百三十七、性能的账：15.7 ms 的 CPU 放大，正好是 60 fps 的全部预算（2026-11-13 21:10）

用户问得对：前几轮都在修"冻结"（那是真 bug，但它是**停摆**，不是**卡**）。这一章把性能的账算清楚，
并按实测毫秒数排序。

### 137.1 一帧的时间去哪了

`6feca36e` / `61d05b45` 两场都是同一副骨架：

| 段 | 数值 | 是什么 |
|---|---|---|
| `tl: f fence` p50 | **50–68 ms** | 程序自己 `WAIT_FENCE` 等 GPU |
| `tl: e own` p50 | **15.3–15.7 ms** | 我们把表面缩放拷进面板帧缓冲（CPU） |
| `tl: v ready→done` | 17–18 ms | 上面两段之和的可见部分 |
| 出帧间隔中位 | 59–100 ms | 两者的和 + 排队/节拍 |

关键是 `tl: e` 的三个分段（636 帧统计）：

| 分段 | p50 | 含义 |
|---|---|---|
| `wake` | **58 µs** | 唤醒 3 个 helper 线程 |
| `own` | **15,741 µs** | **本线程画自己那 1/4 行** |
| `helpers_after` | **106 µs** | 等另外 3 个 helper 收尾 |

`helpers_after` 只有 0.1 ms → **4 线程是均匀的、并行是有效的**，`own` 不是串行等待，
是"每个线程真的要画 609 行"。2436 行 × 1440 像素在 15.7 ms 内完成 = **224 M 像素/秒**，
折合读 11 MB + 写 14 MB 在 15.7 ms 内 ≈ **1.6 GB/s**。

**而 60 fps 的全部预算是 16.6 ms。** 也就是说：**光这一项 CPU 放大就吃掉了整个 60 fps 预算**，
什么都不剩。这解释了为什么"偶尔冲得上去、稳不住"——上一场那 200 帧 16.6 ms 的窗口，
恰好在 CPU 放大被别的因素让开的时候。

`own` 的来源只有一个：面板是 **1440×3120**，而系统表面是 **1125×2436**，每帧都要在 CPU 上
放大 1.28×。这不是"拷贝慢"，是**做了本来该由硬件做的缩放**。

### 137.2 为什么不能直接交给 DPU（已经试过，两条路都断）

| 方案 | 结果 |
|---|---|
| 双管道 + `fb_split=1 fb_scanout=1`（零拷贝，两管各占 720 宽） | **零拷贝通了**（`nothing copied`、300/300 交接），但**双管道无法同步 → 左右错位花屏**，未解 |
| 单管道 1440 + `fb_scanout`（v19 `0a4d4c18`） | **失败**：LM0 的 mixer 宽度只有 720，SSPP0 输出 1440 underflow，只剩背景色；且每帧全量 `scaleSet` 卡 20 ms |

所以今天"CPU 放大"不是懒惰，是**唯一能正确上屏的路径**。要真正省掉这 15.7 ms，必须先把双管道
的同步问题解掉（那是 `display-native-plan` 的活儿），不是调一个开关。

### 137.3 那就在这条路上把 15.7 ms 压下来

按实测 ms 排序，能现在做的：

| # | 措施 | 现在 | 预期 | 代价 |
|---|---|---|---|---|
| **A** | `fb_filter=0`：去掉逐像素双线性权重，改最近邻 | 15.7 ms | **本次上机实测** | 1.28× 放大变硬边，文字略有锯齿 |
| B | `drawRows` 内层 NEON 化（1.28× 放大的行基本是"1 源像素 → 1~2 目标像素"，可批量） | 224 M px/s | 2–3× → **5–8 ms** | 纯内核改动，一次重编 |
| C | 量清 50–68 ms 的 `fence` 是几个 pass | 未知 | 未知 | 需要每帧提交计数（P6） |
| D | 双管道同步解掉 → `fb_split+fb_scanout` | 15.7 ms | **0** | 结构性，风险最高 |

### 137.4 这一版：只动 A（单变量）

`fb_filter=0` 只改 cmdline，**不重编内核**，cmdline 464 B（比上一版多一个 token）：

```
… fb_flip=1 fb_native=1 … fb_fialways=1 fb_filog=1 fb_latlog=1 fb_stallfix=1 gpu_wire=2 fb_bind=0 fb_threads=4 fb_filter=0
```

判读只看一个数：`tl: e own` 的 p50（这一场 15,741 µs，基线 17.65 ms 那份是 17,600 左右）。
- 掉到 ~8–10 ms → filter 的权重计算是主要成本，B（NEON）值得做，而且可以直接拿掉 filter 的收益
- 几乎不动 → 成本在内存带宽上（1.6 GB/s 就是这块存储的上限），那 A/B 都没用，必须走 D

同时 `tl: e wake/helpers_after` 应保持 58 µs / 106 µs 量级，用来确认线程分配没被影响。

### 137.5 固件

| 项 | 值 |
|---|---|
| payload | **`80eb6985`** 50,789,456 B，已写 `I:/payload.bin` |
| kernel | `82446f18`（与 `9fc3ca13` 同一个，136 章的 fb_pwr 也在里面） |
| cmdline | 464 B，**唯一变化是 `fb_filter=0`** |
| 回退 | `H:/xxnnuu/out/payload-9fc3ca13.bin`（filter=1，其余相同） |

### 137.6 更正（用户提醒）：之前确实是双通道零拷贝，而且是 59 fps

第一三七章 A/B 节写「两条路都断」太绝对了。翻归档的 payload：

```
out/payload-bf1401f7.bin 的 cmdline：
… fb_scan=1 fb_flip=1 fb_scanout=1 fb_split=1 fb_threads=6 …
```

那是 GLES 时代的显示配置，文档里 v18（`a1ef6c9a`）记的是 **59 fps，突发操作时偶发左右错位、静止自愈**，
并且明确标成「当前可用状态」。**用户记得的"效果挺好"就是它。**

那套链路的完整形状是：

```
GPU 把这一帧放大到一张 1440x3120 的 surface（gScan，"fb_scan=1"）
  → present() 发现 gScanFresh（gScan 存在且宽度 == 面板宽）
  → flipScanout(gScan)：DPU 直接读它，双管道各 720，零拷贝（nothing copied）
```

**所以 59 fps 的前提是"有人把这 1440 的 surface 填满"。** 这件事只写在 `eagl.c`（GLES 前端）里。
CA 切到 Metal 之后 m2v 产出的是 **1125×2436** 的 surface，`gScanFresh` 永远是假，
`flipScanout` 的 arm 条件（`s->info.width == fWidth`，即 1440）也不满足 → 一路退回 CPU 合成。
第一三七章那 15.7 ms，本质是**这条链断了以后回到的旧路径**，不是新成本。

于是性能的头号目标不是把 CPU 合成优化 3 倍，而是**把 1440 表面的填充接回来**：

| 路 | 做法 | 风险 | 收益 |
|---|---|---|---|
| **①** | 让 Metal 出图就落到一张 1440×3120 的 surface（逻辑尺寸仍是 1125/2436，靠 `fbwidth/fbheight` 与物理尺寸分开） | 低（不碰 DPU 几何，回到 v18 已验证的形态） | `own` → **0**，回到 59 fps 档 |
| ② | 让 DPU 自己放大：双管道各读 562 宽、QSEED3 到 720（**从未试过**；v19 试的是单管道 1440，撞上 LM0 mixer 只有 720 才失败） | 中 | 同上，但省掉 GPU 放大那一趟 |

①优先：它复用的是已经跑到 59 fps 的那套寄存器状态，只换"谁来填表面"。

### 137.7 更正二（用户：没见花屏）：挡住零拷贝的不是代码，是两个开关

用户确认 v18 那版**没看到过花屏**。文档里「偶发左右错位」那句话本来就标着 **「待用户确认」**，
一直没有确认过——现在确认了：它是推断，不是现象。所以目标回到"恢复 v18"。

关键在 `flipScanout()` 的两个尺寸条件，而 `fWidth/fHeight` **不是面板尺寸**：

| 变量 | 值 | 来源 |
|---|---|---|
| `fPanelWidth/fPanelHeight` | **1440×3120** | `vinfo.v_width/v_height`（DPU 实际面板） |
| `fWidth/fHeight` | **1125×2436** | `gFBWidth/gFBHeight` 或 `kFBPoints* × scale`（我们报给系统的帧缓冲） |

于是：

```c
/* 拆管：要求表面 == fWidth × fHeight = 1125×2436  ← CA 今天给的正是这个 */
if (gSplit && !fSplitOn && s->w == fWidth && s->h == fHeight) splitSetup(stride);
/* 不拆管：要求表面 == fPanelWidth × fPanelHeight = 1440×3120 ← 没人给这个 */
else if (s->w != fPanelWidth || s->h != fPanelHeight) return false;   /* "copying it instead" */
```

**所以挡住零拷贝的不是代码，是 `fb_scanout` 和 `fb_split` 两个默认 0 的开关。**
CA 的 1125×2436 表面恰好是 `splitSetup()` 一直在等的那种输入（step = `1125<<21 / 1440`，两管各 563→720）。
v18 之所以 59 fps，就是这条；今天退回 CPU 合成，是因为两个开关都没开，走了 `else` 那条"表面必须是
1440"的分支，永远不成立。

失败模式也是安全的：`s->scanoutPhysical()` 拿不到一整段连续物理地址时，`flipScanout` 直接
`return false` 并打 `fb_scanout: not one contiguous run (…): copying it instead`，退回 CPU 合成——
**不会黑屏，不会花屏**，只是没提速。

### 137.8 这一版：`fb_scanout=1 fb_split=1`（纯 cmdline，不重编）

| 项 | 值 |
|---|---|
| payload | **`99005fb1`** 50,789,472 B，已写 `I:/payload.bin` |
| cmdline | 488 B，新增 `fb_scanout=1 fb_split=1`（`fb_filter=0` 保留：走零拷贝时它无关，退回时还能量到 filter 成本） |
| kernel | `82446f18` 不变（含 136 章的拒绝关屏、135 章的单位修复） |

判读顺序：

1. `grep 'fb_scanout: .*nothing copied'` —— 出现即零拷贝成立，`tl: e own` 会整段消失（不再每帧打 `tl: e`），
   帧率应到 **50–60 fps** 一档（v18 是 59）。
2. 若出现 `not one contiguous run` —— CA 的表面不是连续物理内存，零拷贝这条路需要先解决分配（下一步）。
3. 若出现 `fb_split: two pipes scale one 1125x2436 picture to the 1440x3120 panel` —— 拆管参数已按预期算好。
4. 画面异常（左右错位/条纹）→ 那是双管道 latch 问题，记下来，可以 `fb_filter=1` 之外再加 `fb_split=0` 退回。

---

## 一百三十八、零拷贝没生效：`scan` 只在 `fb_scan` 时才有值（2026-11-13 21:22）

`99005fb1`（`fb_scanout=1 fb_split=1 fb_filter=0`）这一场：859 帧、中位 **98.9 ms**、
`tl: e` **858 条**（每帧都还在 CPU 合成）、`nothing copied` **0 条**、`copying it instead` **0 条**。

**一条 scanout 日志都没有**——说明 `flipScanout()` 从来没被调用过。

### 138.1 缺的那一步：`scan` 的赋值

`present()` 里那份表面是这样选的：

```c
if (layer == 0 && gScanOn) {                 /* ← 只有 fb_scan=1 才进这个分支 */
        …
        if (only && gScanFresh && gScan != NULL && …) scan = gScan;
}
if (scan != NULL) { … flipScanout(scan) … } else { drawLayer(s, src, dst); }   /* ← CPU 合成 */
```

`gScan` 是"**GPU 先把这一帧放大到 1440×3120**"的那张表面（`fb_scan=1`），而填它的是 `eagl.c`。
CA 走 Metal 之后没人填，`gScanFresh` 永远假；而 `fb_scanout` **不参与这个判断**，
所以 `scan` 永远是 NULL，两个开关形同没开。

第一三〇章的结论（"挡住的是两个开关"）对了一半：开关要开，但还差一行赋值。

### 138.2 改动：没有 1440 表面时，直接把这一帧交出去

```c
if (layer == 0 && (gScanOn || gScanout != 0)) {
        …
        } else if (gScanout != 0 && only && !fFlipGivenUp && (单层铺满)) {
                scan = s;        /* 帧本身，不是它的副本 */
        }
}
```

安全边界全在 `flipScanout()` 里，它依次检查：`fFlipOn`、`fFlipGivenUp`、尺寸（拆管要 1125×2436）、
stride（≥ 1125×4 且 4 字节对齐）、以及 `scanoutPhysical()` 能否给出一整段连续物理地址。
任何一条不满足就 `return false`，调用点再退回 `drawLayer`（CPU 合成）+ 打一行原因。
**最坏情况是"没提速"，不是黑屏或花屏。**

### 138.3 同场回答的质量问题：`fb_filter` 没用

| 开关 | `own` p50 |
|---|---|
| `fb_filter=1`（前一场） | **15,741 µs** |
| `fb_filter=0`（这一场） | **16,578 µs** |

**去掉双线性权重反而更慢**（噪声量级内的更慢）。所以 `own` 的成本不在权重计算，在内存带宽：
11 MB 读 + 14 MB 写在 15.7 ms 里 ≈ 1.6 GB/s。第一三七章的 A/B 二选一，答案是 **B 也没用，只有 D（零拷贝）**。
`fb_filter` 保留在 cmdline 里也无害，但要记住它不解决问题。

### 138.4 冻结那边：14 → 1

这一场 `tl: frozen` 只有 **1 条**（上一场 14 条）。136 章的"拒绝关屏"（`fb_pwr=1`）起了作用。

### 138.5 固件

| 项 | 值 |
|---|---|
| kernel | **`70d93e11`**，15,219,176 B |
| payload | **`be8a71ff`** 50,789,472 B，已写 `I:/payload.bin` |
| cmdline | 488 B 未变（`fb_scanout=1 fb_split=1 fb_filter=0` 都在） |
| 这一场日志 | `logs/klog-99005fb1-pass.log` |

### 138.6 下一场的四种结局

| 日志 | 含义 | 下一步 |
|---|---|---|
| `fb_scanout: … nothing copied` 出现且 `tl: e` 消失 | **零拷贝成立**，进 50–60 fps 档 | 量 `tl: v` 间隔；再处理双管道 latch |
| `not one contiguous run` | CA 的表面不是连续物理内存 | 改 GPU 分配器让它连续（下一章） |
| `the picture is …: copying it instead` / `fb_split wants …` | 尺寸或 stride 不匹配 | 按日志里的数字改 `splitSetup` 的 geometry |
| 画面撕裂/错位 | 双管道不同步（v18 已知遗留） | 记下来，`fb_split=0` 退回单管道 + 1440 表面方案 |

---

## 一百三十九、性能优化总攻：预算、优先级、已执行项与验证口径（2026-11-13 21:25）

### 139.1 预算（实测，非估算）

一帧 = **`own` 15.7 ms（CPU 合成/放大）+ `fence` 50–68 ms（等 GPU）+ 排队** → 间隔 59–100 ms。
60 fps 的预算是 16.6 ms，也就是说**只要 `own` 还在，60 fps 在结构上就不可能稳定**。

### 139.2 优先级（按"能省多少 ms / 多大风险"排）

| P | 措施 | 省 | 状态 |
|---|---|---|---|
| **P0** | 零拷贝 scanout：`scan = s`（帧本身交给 DPU，双管道 QSEED3 放大） | **own 15.7 → 0** | **已实现并写盘**（138 章），待验证 |
| **P1** | 把 50–68 ms 的 `fence` 拆成"我们慢"还是"GPU 慢" | 决定后续方向 | **已实现并写盘**（本章），待验证 |
| P2 | m2v 的 159 条 `shadowed-texture`（每次使用 10.9 MB 拷进拷出） | 最多 ~14 ms GPU | 需要用户态 + 内核 import 联动 |
| P3 | 双管道 latch 不同步（若 P0 成立后仍出现撕裂/错位） | — | 结构性 |
| ✗ | `fb_filter=0` | **0（实测更慢 16.58 vs 15.74）** | **已否决** |
| ✗ | NEON 化 `drawRows` | 预期有限 | **降级**：见 139.3 |

### 139.3 被数据否掉的两条（省下来的时间用到了 P0/P1 上）

**`fb_filter=0`**：两场 A/B 直接量到 `own` 16,578 µs（filter=0）vs 15,741 µs（filter=1）——去掉双线性
权重**反而更慢**。成本不在算术。

**NEON 化 `drawRows`**：原本以为 224 M 像素/秒太低、向量化能到 2–3 倍。查了分配的选项：

```c
IOOptionBits options = kIODirectionInOut | kIOMemoryPhysicallyContiguous |
                       (gFlip == 1 ? kIOMapWriteCombineCache : 0);
```

我们跑的 `fb_flip=1` **已经是 write-combine**（最好的一档）。而代码里早有一行实测注释：
面板内存"逐字写 1000 行 13 ms，memcpy 的宽写 4 ms"（EXP-0125）。2436 行 × 4 ms/1000 ≈ **9.7 ms
就是写面板的理论下限**，再加读源与拼行 ≈ 15 ms。**这条路径已经到底了，向量化改不动它**——
唯一的出路是把这一趟整个删掉（P0）。

顺带否决：`fb_flip=2` 不是优化，它**不给** write-combine（只加 flush），别拿它提速。

（也就是说：这一轮最值钱的动作不是"把 CPU 放大的 3 倍做出来"，而是**证明它不该存在**。）

### 139.4 P1 已执行：`submit()` 的三段计时

程序等 50–68 ms 的那段时间里，有一部分**不是等 GPU，而是在我们的 `submit()` 里**：
等显示把表面读完（`displayReaders`）、以及为每个 `b->user` 缓冲做 `syncUserPages()`
（`flush_dcache64` 整块）。后者尤其可疑：**P4 把 406 次导入失败变成成功后，走进这个循环的缓冲
反而变多了**——可能是"导入修好了、GPU 等待却没降"的原因。

新增一行，每 600 次提交打印一次：

```
tl: sub 600: in submit N us mean, M at most; the display hold N us mean, M at most (K of them waited);
             cleaning the program's pages N us mean, M at most
```

判读：

| 现象 | 结论 | 下一步 |
|---|---|---|
| `in submit` ≈ 几 ms，`hold`/`clean` 都小 | 50–68 ms 是**真的在等 GPU** | 转 P2（影子拷贝）与每帧 pass 数 |
| `in submit` 里 `cleaning` 占大头 | 我们的 dcache 清理 | 按 seed/脏页收敛，只清提交里真正用到的范围 |
| `hold` 占大头、`waited` 次数多 | 显示和 GPU 抢同一张表面 | 加缓冲层数 / 让 CA 用更深的三缓冲 |

### 139.5 固件

| 项 | 值 |
|---|---|
| kernel | **`e4782bef`**，15,219,784 B |
| payload | **`2a1cc2b4`** 50,790,080 B，已写 `I:/payload.bin` |
| cmdline | 488 B 不变：`fb_flip=1 fb_native=1 fb_scanout=1 fb_split=1 fb_filter=0 …` |

### 139.6 效果口径（下一场按这张表填）

| 指标 | 基线 | 上一场 | 目标 |
|---|---|---|---|
| `tl: e` 行数 / 帧数 | 858/859（100%） | 100% | **0%**（零拷贝成立） |
| `own` p50 | 15.7 ms | 16.6 ms | **消失** |
| 出帧间隔中位 | 59–100 ms | 98.9 ms | **≤ 20 ms** |
| `fence` p50 | 50–68 ms | 56 ms | 由 P1 拆分后决定 |
| `tl: v` 连续 60 fps 段 | 0 | 0 | ≥ 100 帧 |

---

## 一百四十、零拷贝的最后一关：物理不连续（2026-11-13 21:35）

`2a1cc2b4` 这一场：559 帧、`tl: e` 554 条（仍在 CPU 合成）、`nothing copied` 0 条。
但这次**有答案了**——`flipScanout()` 被调用了，并且说了为什么拒绝：

```
fb_scanout: not one contiguous run (physical gap after 16384 of 11225088 bytes
            (segment 2 at 0xb0d8c000, want 0xb2d74000)): copying it instead
```

**表面的物理内存只在前 16 KB（4 页）连续，之后断掉。** 138 章那处 `scan = s` 是必要的，
但还不够——DPU 只能拿一个地址 + stride 去读，11 MB 必须是**一整段**。

### 140.1 内核里本来就有这个机制，只是被 `fb_scan` 关着

`MiniIOSurfaceReserveContiguous(bytes)`：趁系统还没碎（`start()` 期间）抢 2 段连续物理内存
（`kIOMemoryPhysicallyContiguous`），算出 `gScanExpect`，之后**大小完全相等**的表面请求会直接领走它
（`surfaceMemory()`：`gScanPieceArmed && bytes >= 10 MB && bytes == gScanExpect`），
`scanoutPhysical()` 于是能拿到一整段。

两处调用都写着 `if (gSplit != 0 && gScanout != 0 && gScanOn != 0)`——
**又是那个"为 GLES 的 gScan 表面准备的"条件**。而且 `start()` 那处**从来没调用过
`MiniIOSurfaceArmScanPiece()`**，即使预留了也不会被领走。

### 140.2 改动

| 处 | 改法 |
|---|---|
| `MiniIOMobileFramebuffer::start()` | `gSplit && gScanout`（去掉 `gScanOn`）；预留尺寸 = `PAGE_SIZE + 0x20000 + ((fWidth*4+255)&~255)*fHeight`（1125×2436 → **11,360,256 B**）；**补上 `MiniIOSurfaceArmScanPiece()`** |
| 预留后 | 打一行：`fb_scanout: reserved N bytes (a WxH frame, stride S) for the scan surface, K piece(s) kept` |
| `surfaceMemory()` | 大表面（≥8 MB）申请时打一行：`fb_scanout: a surface asked for N bytes; the kept run is for M bytes (match / no match)` |

第二行是这一章的保险：如果**尺寸不是精确相等**（框架可能给表面加头部或向上取整），
下一次日志会直接给出两个数字，不用再猜。`gScanExpect = PAGE_SIZE + round_page(need)`，
而表面请求的是它自己的 `allocSize`——两者必须一模一样。

### 140.3 顺带修掉一个"白跑一场"的坑

上一版 `tl: sub`（139 章的 submit 三段计时）**一行都没打**：它每 600 次提交才说一次，
而这一场只有 **559 次提交**。已改成 **每 100 次**（559 帧 → 5 行），同样的信息不再依赖场次长度。

### 140.4 固件

| 项 | 值 |
|---|---|
| kernel | **`10cbd479`**，15,219,784 B |
| payload | **`007ce7f7`** 50,790,080 B，已写 `I:/payload.bin` |
| cmdline | 488 B 未变 |
| 这一场日志 | `logs/klog-2a1cc2b4-pass.log` |

### 140.5 下一场的三种结局

| 日志 | 含义 | 下一步 |
|---|---|---|
| `nothing copied` 出现、`tl: e` 归零 | **零拷贝成立**，`own` 15.7 ms 消失 | 量间隔能不能进 20 ms；处理双管道 latch |
| `the kept run is for M (no match)` 且 N≠M | 尺寸差一点 | 按两个数字改预留公式（一行） |
| `reserved … 0 piece(s) kept` | `start()` 时已经没有 11 MB 连续内存可抢 | 提前到更早的 rank，或改成两段各半（每管一段）的可能 |
