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
| **cbextent (883e82c8)** | 二合一：① `cb_extents()` 在建 pipeline 时走一遍两个 stage 的 NIR，按 `nir_intrinsic_load_ubo` 的常量 offset 记下每个 `[[buffer(n)]]` 的**真实读取窗口**，`bind_stage` 的 `want` 因此从 64 KiB 降到该窗口（计算型 offset 才回退 64 KiB）；② 几何探针重写：打印 `vstate.element[]` 全部元素布局（buffer/off/fmt/attr）、每个顶点流的 stride/bytes/pervert，以及顶点 0..3 的全部浮点；③ `redwoodmetal.m` 的整帧 census 从每 300 帧改成每 40 帧 | 待测 | 待测 | `PROF cbuf` 显示只有 `fixed_frag_lph_cph` 与 `std_vert1_lph` 缺 `air.buffer_size`，而这两个恰好是全屏 quad 与标准顶点，每帧各 9 次；上传速率实测恒定 10.5 MB/s（704 KB/67 ms 与 6153 KB/601 ms 同速），所以字节数就是全部成本，真实窗口一到位就归零。半个三角形：索引已正常（`0 1 2 2 3 0`，min 0 max 3），必须是某个角的顶点坏了才能让一个三角形退化，本版直接转储四个角 |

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
