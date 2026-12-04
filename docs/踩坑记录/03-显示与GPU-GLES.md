# 踩坑记录 · 显示与 GPU（GLES 路线）

> 来源：`docs/历史文献/gpu-fix-plan.md`（实际文件 `H:/xxnnuu/docs/gpu-fix-plan.md`）第 1–50 章，即原文件第 1 行至第五十章末（约 4,445 行），原始实验记录未改动。为覆盖 fbscale / 撕裂 / 缩放 等主题，另补入第 51、61–70 章中与显示链路直接相关的记录；正文每条都注明了原文章号。
> 时间范围：2026-11-04 前后起（正文记录集中在 2026-11-05 ～ 11-06）。
> 本文是按主题重排的整理稿；「（原记录未明确）」表示原文没有给出该结论或数据。

---

## 一、速查表

| 编号 | 症状 | 根因 | 出处 |
|---|---|---|---|
| K-01 | 突发操作时左右分界 / 错位，静止自愈 | 第二管道的 `SRC_ADDR` 不受 CTL0 的 shadow/flush 约束，两半差一帧 | 第二、三、四、七章 |
| K-02 | v15 误判「flush 掩码不是根因」 | flush 位按 stage 排布：LM0=bit0-5、LM1=bit6-11，`0x7f` 恰好漏掉 bit7 | 第四、七章 |
| K-03 | flush 读回值比写入多 `bit29` | bit29 是硬件常置位，不是写坏 | 第二、四章 |
| K-04 | 单管道方案卡蓝屏、只剩背景色 | 只改 SSPP0 不够：LM0 mixer 宽度只有 720，输出 1440 会 underflow | 第四、七章 |
| K-05 | 单管道每帧 flip 24.9 ms | 每帧全量重写 `scaleSet` 的几十个寄存器并等 flush，卡满 20 ms 超时 | 第四章 |
| K-06 | 一直以为「缺 LM 宽度寄存器位置」 | 读 LM0 的探针早在树里，16 份归档日志里一次没跑过 | 第四十五、四十六章 |
| K-07 | 画面被竖向切成 4 份、重复带条纹 | 行宽被当成 1/4（4608÷4=1152），同一行被扫 4 次；`OUT_XY` 从未被代码设置 | 第四章 |
| K-08 | 竖向花屏，但寄存器逐项都对 | 分割/缩放/行宽/双管道 flush 从编程值看自洽，怀疑硬件锁存时序或 GPU 内容横带 | 第三十八章 |
| K-09 | 表面注册后画面闪烁 / 扫到正在写的帧 | compositor 在命令缓冲「调度」时就提交 swap，必须等 GPU 写完再 flip | 第十二章 |
| K-10 | 每帧 30 个 IOSurface 里 26 个无法零拷贝导入 | `eagl.c` 的 `surface_shared()` / `surface_mirrored()` 白名单过严 | 第三十三章 |
| K-11 | 以为 286 MB/帧的 `glReadPixels` 回读是主因 | `frame_end()` 每张图一次 `glFlush`，一帧 26 次提交；合一后 CPU 拷贝只剩 11 us | 第三十四、三十六章 |
| K-12 | 48 个表面「非 BGRA」+ 22 个导入返 `0x501` | 前者是 `GL_RGBA`(0x1908)；后者 `IOSurfaceGetPixelFormat` 返回 0 | 第三十六、三十七章 |
| K-13 | 每帧一次 `IOSurfaceLock/Unlock` 疑似同步点 | 会触发 11.7 MB CPU cache 推送，注释标称 9.2 ms/帧（`glseed=0` 从未实测） | 第三十四章 |
| K-14 | 整屏 blit 4.0–12.2 ms | 每帧两次全屏 blit，第二次 1:1 却用 `GL_LINEAR`（缩放其实是内核 QSEED3 做的） | 第四、十四章 |
| K-15 | 把零拷贝 scanout 当瓶颈 | 它只有 0.04 ms 中位，等待 GPU 才是 6.1 ms | 第一、十四章 |
| K-16 | Metal 供帧版黑屏 | 空表面也能通过 `scanoutPhysical()`（只看内存连续），并顶掉 GLES 的 `gScan` | 第十一、十四章 |
| K-17 | 偶尔一次 `nothing copied`，之后一次都没有 | 每帧重复 `op=1` 注册：换 `gScan` + 清 `gScanFresh`，与内核 swap 线程有竞态 | 第二十三、二十四章 |
| K-18 | 不知道 `MiniIOScan` 四个拒绝点卡在哪 | 用户态把 `metal_scan_call()` 返回值全用 `(void)` 丢了 | 第二十三章 |
| K-19 | 「GPU 整帧全 0」连改三轮 shader / 供帧源 | 只采了开机前 3 帧（CA 初始化空帧），第 4 帧起整行 1125/1125 非零 | 第二十二、二十三章 |
| K-20 | 供帧选到了辅助附件（writeMask 0x0） | 每个 pass 有 colour 0/1 两个全尺寸附件，最后 import 的往往是辅助附件 | 第十九、二十四章 |
| K-21 | RGB 三色块、alpha 全 0、B 通道全 0 | 每个 draw 都复制了 pass 的 `_clears`，Mesa 每个 draw 清一次整个 framebuffer | 第二十五章 |
| K-22 | 1–2 秒/帧，帧间隔是 500 ms 整数倍 | 每个 draw 一次 `flush + fence_finish(2s)`，94% 时间在刷缓存 | 第二十六、二十七章 |
| K-23 | 去掉 per-draw 等待后 backboardd 崩 20 次 | GPU 仍引用 surface，CPU 已 `surface_destroy` → use-after-free | 第二十七章 |
| K-24 | 0.5 fps、帧间隔 500 ms 整数倍 | 每 draw 新建 surface + 解绑 = 每 draw 一个 render pass，整屏 tile store 11 MB | 第二十八章 |
| K-25 | `bind` 占 273 ms、与像素量无关 | 常量缓冲 `user_buffer` 分支 `want=left`，每次绑定 memcpy 整块 MB 级 buffer | 第三十一、三十二章 |
| K-26 | 64 KiB 钳制后仍想再降 | 真实读取窗口可从 NIR 的 `load_ubo` 常量 offset 读出（`cb_extents`，未上机） | 第三十二、三十三章 |
| K-27 | 整屏四边形只画出一个三角形（正好一半像素） | 索引正常、无背面剔除 → 只剩「某个角 NaN / w≤0」一种可能（原记录未验证） | 第三十、三十一、三十二、三十三章 |
| K-28 | 「2.3% 像素不同」被当成渲染结果 | 统计把行尾 padding 当像素：65772=(1152−1125)×2436 | 第二十六章 |
| K-29 | `PROF geom` 打印「索引 0 48768…」 | 探针自己重复加了 `index_start`，读到了索引后面的顶点数据 | 第三十一（31.4） |
| K-30 | 以为「上一版修改没生效」 | `klog.txt` 不截断覆盖写，尾部是上一次启动的残留 | 第十五、十六章 |
| K-31 | 一次开机只解决一个 selector 崩溃 | CA 直接发送 343 个协议外 selector，72 个实际被发送且都不做 `respondsToSelector:` | 第十五章 |
| K-32 | 「pipeline cache 加载失败」被判为无害 | 非致命 ≠ 画面正确：CA 的 uber shader 只在 `default.pipelinelib` 的 451 个 variant 里 | 第十五、十八、二十、二十一章 |
| K-33 | 花屏 / 半透明变黑 / 元素缺失 | BGRA 帧缓冲 + GMEM(tiled) 下 `fd6_pipe2swap()` 强制 `WZYX`，R/B 交换 | 第十七、六十五章 |
| K-34 | 「BGRA 强制 linear + 切 GMEM」上机失败 | alpha 画不出、帧率反降到 16.5 fps；有 backing 的 BGRA 就该 sysmem | 第六十五、六十七章 |
| K-35 | 画面撕裂 | `fb_flip=0`，帧直接画进正在被 DPU 扫描的单缓冲；CPU 缩放扫到一半就改画面 | 第六十一章 |
| K-36 | 给黄金基线加 `fb_flip=1` 反而花屏 | 11-04 的内核里没有双管道一起翻转的代码（`gFlipPipe1` 是 11-05 之后加的） | 第六十一章 |
| K-37 | 20 fps，卡在「CPU 缩放」 | 帧间隔 51 ms 里 24 ms（47%）是 1125→1440×3120 逐行 memcpy | 第六十二、六十三、六十四章 |
| K-38 | `fbscale` 在 fb_native 下不生效 | 内核早有 `fbscale=N`，但 fb_native 三缓冲硬编码 1125×2436、`splitSetup` 窗口硬编码 563 | 第六十六、六十八、六十九、七十章 |
| K-39 | fbscale=2 只从 32 fps 到 34 fps | 官方 89→118 fps 的收益没复现，瓶颈不在像素填充 | 第六十六、七十章 |
| K-40 | 手势期突发卡顿，但主线程很空闲 | XPC 失败查找洪泛 + 无 ALS 的 400 ms 亮度 fade + 场景重建 | 第七十章 |
| K-41 | 竖向花屏被怀疑是 DSC 压缩模式导致 | 结构上排除：DSC 在 DSI 块内部，内存里的帧永远未压缩；只剩「slice 宽与帧宽不匹配」这一半未经实测 | 第四十九、五十一章 |
| K-42 | 内核 fault / panic，且看起来「显示没映射上」 | `ml_io_map` 失败返回 0（不是 NULL），`0 + 偏移` 读写就是小地址 fault；`splitSetup` / `flipPresent` 也不判管道指针为空 | 第四十二、四十七章 |

---

## 二、逐条

### K-01 左右错位的真因：第二管道不受 CTL0 的 flush 约束

- **症状**：打开 App、快速滑动、界面切换时出现左右分界 / 左右错位，静止后自愈，伴随「卡一下」。
- **根因**：v15 把 flush 掩码放宽到 `0x7f` 后，两个管道 `SRC_ADDR` 读回都是新地址、flush 也写进去了，屏幕仍错位；v18 把掩码扩到 `0xfff`（覆盖 LM0+LM1 全部 12 个 stage），readback 命中 `0x20000fff`，**仍然错位**。说明第二管道的 latch 时刻不受 CTL0 这次 flush 约束（假设 B 确认）。
- **修法 / 结论**：掩码路线终结。结构性解法只有「单管道」，但那需要 LM 配置层的知识（见 K-04/K-06）。当时以 v18 为可用状态：59 fps、偶发错位。
- **出处**：第二、三、四章（阶段 0.7）、七章
- **别再犯**：readback 一致 + flush 到位，不等于两半同帧生效。

### K-02 flush 掩码：`0x7f` 恰好卡在 LM1 stage1 的前一位

- **症状**：v15 得出「掩码不是根因」的结论，方向被带偏一轮。
- **根因**：flush 位按 stage 排布，LM0 = bit0-5、LM1 = bit6-11；`0x7f` 只到 bit6，**漏掉 LM1 的 stage1（bit7）**。
- **修法 / 结论**：v18 改 `gFlushAll = 0xfff`，readback 从 `0x2000007f` 变成 `0x20000fff`，证明 bit7-11 真实存在（LM1 的 stage 在）。但错位依旧 → 掩码确实不是根因，v15 的结论对、理由错。
- **出处**：第四（阶段 0.6 / 0.7）、七章
- **别再犯**：掩码边界要按「LM 数 × stage 数」算，不要停在 `0x7f` 这种正好差一位的值上。

### K-03 flush 读回多出的 `bit29` 是硬件常置位

- **症状**：每帧写 `0x7f`，读回 `0x2000007f`，一度怀疑寄存器被别的模块改过。
- **根因**：`flipSetup` 时读 flush 就已经是 `0x20000000`，bit29 由硬件常置。
- **修法 / 结论**：判断写入是否成功要比对低位，不能拿整字相等。
- **出处**：第二、四（阶段 0.6）
- **别再犯**：MSM 的 flush 寄存器读回值本来就带硬件位。

### K-04 单管道不是「只改 SSPP0」：LM0 mixer 只有 720 宽

- **症状**：v19 摘掉 `CTL0 LAYER_1`、让 SSPP0 用 QSEED3 铺满 1440，结果卡在蓝屏、没有苹果 logo；系统其实在跑（SpringBoard 109 条、0 panic / 0 signal 11）。
- **根因**：`scaleSet` 把 SSPP0 输出设成 1440，而 split 配置下 **LM0 的 mixer 宽度只有 720**，输出超出 mixer → underflow，屏幕只剩 mixer 背景色。
- **修法 / 结论**：单管道还必须把 LM0 宽度从 720 改成 1440；该寄存器位置当时未定位，路线暂缓。已知面板的两条 DSI 可能分别由 LM0/LM1 驱动，摘掉 LAYER_1 会让右半没有 layer。
- **出处**：第四（阶段 2 / v19）、七章
- **别再犯**：改输出尺寸前先确认 mixer 的 OUT_SIZE。

### K-05 单管道路径每帧全量重写 scaler → 24.9 ms/帧

- **症状**：v19 每帧 flip 24.9 ms，而 v18 是 0.04 ms；`s2 wait_for_gpu 4642 copy 24901`。
- **根因**：单管道路径每帧都调 `scaleSet()` 全量重写 SSPP0 + QSEED3 的几十个寄存器，再等 flush，直接卡在 20 ms 超时上限。
- **修法 / 结论**：即使 LM 宽度问题解决，也必须「首帧配置一次、之后每帧只写 `SRC_ADDR`」。
- **出处**：第四（阶段 2 / v19）
- **别再犯**：静态缩放配置不要放进每帧 flip 路径。

### K-06 读 LM0 宽度的探针早就在树里，但一次都没跑过

- **症状**：从 v19 起一直把「LM 宽度寄存器位置未知」当成阻塞项。
- **根因**：`fb_native_probe=1`（EXP-0165）里的 `probeDump("LM0", lm + 0x5000, 0x0, 0x100)` 早就写好了，而 16 份归档日志里 `grep 'LM0'` **全空**，一次都没执行过。
- **修法 / 结论**：新增独立开关 `fb_lm=1`：只读 `+0x4000 / +0x5000 / +0x6000 / +0x7000` 四个候选块的前 8 个字，打印 `OP_MODE / OUT_SIZE / OUT_FP / BORDER`；`OUT_SIZE` 在 LM 的 `0x04`，编码是 `width | height << 16`。读四个块可以同时确认「基址是哪个」和「值是多少」。
- **注意**：LM 基址 `0x0ae45000` 是推算值，读错会踩到没上电的 tile，按 v16 的教训是挂总线、开不了机。所以它必须与 `fb_native_probe` 分开（后者会申请 5×45 MB 连续内存、对 splash 区做 10 MB 写测试），并且单独一次上机。
- **出处**：第四十五（45.5）、四十六（46.1）；（原记录未给出 `fb_lm` 的实测结果）
- **别再犯**：先 grep 一遍「已有探针是否真的跑过」，再写新的。

### K-07 「竖向 4 份重复」推翻了双管道不同步的假设

- **症状**（用户原话）：画面被竖向切成 4 份、边界明显的重复画面、条纹状；**静止时一直存在，只有画面刷新才恢复**。
- **根因判断**：如果是两管道 latch 不同步，只会在左右交界出现一条竖缝（2 份），不会是 4 份带条纹。新判断是画面的读取/绘制把行宽当成了实际的 1/4（`4608 ÷ 4 = 1152`），同一行数据被重复扫出四次。
- **「静止在、刷新才恢复」是关键**：寄存器写错的话刷新不会自己好；只有「某一帧的内容本身是错的」，才会在下一次 flip 换帧后自愈。嫌疑落在两处：内核 `splitSetup` 的 `stride / step / 窗口 / OUT_XY`，或 Mesa 把 scan 表面画成了 4 份。
- **另一个具体怀疑**：`OUT_XY`（`0x10`）**从未被代码设置**，注释说是「留给 boot loader 的值」；若为 0，两个管道都从面板最左列开始，右半就会显示左半的内容。
- **出处**：第四（阶段 2c）
- **别再犯**：先问清花屏的**几何形态**再选假设；「2 份竖缝」和「4 份重复」不是同一个 bug。

### K-08 竖向花屏时，寄存器编程值其实逐项自洽

- **症状**：竖向花屏 / 接缝，怀疑内核双管道配置写错。
- **逐项核对（实测日志）**：`p0 xy 0 / p1 xy 0x231(561) src 563x2436 out 720x3120`，与代码 `xoff = srcW/2 - 1 = 561`、窗口 563 一致；`step 0x190000` = 1125/1440 = 0.78125；`stride 0x1200` = 4608 B = 1152 px（1125×4=4500 对齐到 4608）；`flush 0x3` 同时置 stage0/1；两条管道都写 `fFlipPhys[drawn]`，之后只一次 CTL0 flush。
- **修法 / 结论**：分割、缩放、行宽、双管道 flush **从寄存器编程上看都是对的**。剩下两个怀疑（双管道硬件锁存时序、GPU 交出的内容本身有横带）都无法从寄存器层面确认，而乱改显示容易黑屏（铁律「至少保证开机有画面」）→ 本轮不动显示。建议做 `fb_split=0` 的 A/B：单管道能撑 1440 宽就整条问题消失，撑不住只会半屏、可改回。
- **出处**：第三十八（38.3）、三十四（34.8）
- **别再犯**：寄存器 dump 自洽时，别再盲改寄存器；换 A/B 实验。

### K-09 换帧的同步点不在 flush，而在「GPU 写完」

- **症状**：帧交给面板后闪烁 / 扫到 GPU 还在写的表面。
- **根因（官方 `porting/display` 原文要点）**：两根 VIG 管道取同一个 32 位物理地址、右管道有自己的 source x；帧缓冲必须是 8-bit BGRA；swap 期间必须保留源帧与 IOSurface 直到完成。**「compositor 在命令缓冲被调度时就提交 swap，而不是 GPU 完成时」**，所以显示驱动必须等 GPU 把 swap 之前交给它的东西全写完才 flip，否则「pipes scan a surface the GPU is still writing and the panel flickers」。
- **修法 / 结论**：`metalscan` 在 `-(void)commit` 里就注册表面是错的，必须移到 GPU 完成回调 / completed fence 之后。
- **出处**：第十二章
- **别再犯**：注册/翻页的时机是「GPU 完成」，不是「命令提交」。

### K-10 30 个 IOSurface 里 26 个无法零拷贝导入 → `glReadPixels`

- **症状（据 `D:/zh/xun` 的《GPU渲染-诊断结论》）**：每帧 30 个 IOSurface 中 **26 个无法零拷贝导入**，被迫走 `glReadPixels`（GPU→CPU 回读），每帧约 **286 MB** 回读，是 **56 ms/帧** 的主因。
- **根因**：判定在 `eagl.c:746 surface_shared()` / `eagl.c:774 surface_mirrored()`，白名单过严：只接受 `BGRA + UNSIGNED_BYTE + plane 0 + 尺寸完全一致 + 非 alpha_first`。EGL 导入链是 `gl_osmesa.c:redwood_gl_surface_texture()` → `glEGLImageTargetTexture2DOES` → Mesa `freedreno-darwin.patch` 的 `osmesa_surface_resource()`。
- **修法 / 结论**：首选放宽零拷贝白名单（尺寸/格式不一致时在 GPU 侧做一次转换，而不是回读 CPU）。
- **出处**：第三十三（33.5）
- **别再犯**：白名单每多一条限制，就多一批表面掉进 CPU 回读。

### K-11 但回读不是主因：26 次 `glFlush` 合一后 CPU 拷贝只剩 11 us

- **症状**：把 56 ms/帧 全算在 `glReadPixels` 头上。
- **根因**：`frame_end()` 原来在「每个要拷回 surface 的图」后面都 `glFlush()` 一次；`glFlush` 是一次完整提交（ring 写 + 内核往返 + fence），一帧 **26 张图就是 26 次提交**，纯浪费。
- **修法 / 结论**：循环里只做 `glBlitFramebuffer`，出来后统一 `glFlush()` 一次。实测 800 帧：`30015 us a frame, of which 4113 handing on, 9599 waiting for the picture to be drawn, 11 copying out, 1025 making textures` —— **CPU 拷贝只剩 11 us**，主项变成 GPU 等待绘制 9.6 ms。
- **出处**：第三十四（34.5）、三十六（36.1）
- **别再犯**：先确认「回读」和「提交次数」是两笔账，别混在一起。

### K-12 白名单之外的两个具体拒因：`GL_RGBA` 与 `pixel_format = 0`

- **症状**：`surfaces not shared directly: ... 48 not BGRA ... 22 import failed`；`surface 0x11 was not taken as a texture: GL error 0x501`。
- **根因**（`probe_refused` 前 16 个）：`image->format 0x1908` = **GL_RGBA**（180×180、23×23 等 UI 图标），白名单只认 `GL_BGRA`；另一类是 `0x80e1` = **GL_BGRA**，但 `IOSurfaceGetPixelFormat` 返回 **0**（日志里是 `'' (00000000)`），Mesa 的 `osmesa_surface_resource()` 要求 pixel_format 为 0 或 `'BGRA'` 且 planes==0，仍拒，`glEGLImageTargetTexture2DOES` 返 `0x501`。
- **修法 / 结论**：RGBA 要收进白名单并加 `GL_TEXTURE_SWIZZLE_RGBA`（R↔B）；pixel_format=0 那 22 个要改 Mesa 侧。注意 `0x501` 是 `GL_INVALID_VALUE`，**不是**软渲染兜底（`renderer "FD630"` 已确认硬件路径）。
- **出处**：第三十六（36.1）、三十七（37.5）
- **别再犯**：`0x501` 先当「格式/参数不合法」查，不要当「掉到软件光栅器」。

### K-13 每帧一次 `IOSurfaceLock/Unlock` 会推 11.7 MB 缓存

- **症状**：`target_to_surface()` 对 shared 表面做的 `IOSurfaceLock/Unlock` 可能是同步点。
- **根因 / 数字**：会触发 **11.7 MB** 的 CPU cache 推送，代码注释标称 **9.2 ms/帧**。
- **修法 / 结论**：现成开关 `glseed=0` 可以关掉它，但**从未实测**；本轮不开。
- **出处**：第三十四（34.8）、一章（`IOSurfaceLock/Unlock` 每帧一次列为待评估）
- **别再犯**：锁一次 IOSurface 不是免费的。

### K-14 每帧两次全屏 blit，第二次 1:1 却付双线性代价

- **症状**：整屏 blit 4.0–12.2 ms；14.1 里 `waiting for the pictures` 中位 **8192 us**。
- **根因**：`target_to_surface()` 每帧两次 `glBlitFramebuffer`：第一次 texture → CA 表面自己的内存；第二次 texture → scan 表面，源/目标同尺寸（1125×2436），**缩放是内核 QSEED3 做的**，GPU 这次只是 1:1 拷贝，却用了 `GL_LINEAR`。
- **修法 / 结论**：同尺寸时改 `GL_NEAREST`（perf1），另加 `glmirror=0` 跳过第一次 blit 的开关。实测 **NEAREST 没有降低实际 blit 成本**（仍 8192 us），perf 统计里的 12 us 只是 CPU 提交耗时（GL 异步）。
- **出处**：第四（阶段 3）、十四（14.1）
- **别再犯**：CPU 侧的 `gl*` 调用耗时 ≠ GPU 实际执行耗时。

### K-15 零拷贝 scanout 本身很便宜，别把它当瓶颈

- **数字**：`fb_scanout` 的 `copy` 段中位 **0.04 ms**（14.1 实测 0.044 ms，max 0.2 ms）；同一份日志里 `wait_for_gpu` 中位 **6.1 ms**（p90 7.9、max 17.0），14.1 里 6.54 ms。
- **结论**：CPU 拷屏为 0（DPU 直读 GPU 表面）、split 拆装 0、scanout 失败 0。零拷贝、双管道、双缓冲、无崩溃都成立，唯一遗留是突发操作时的左右错位。
- **出处**：第一、十四章
- **别再犯**：优化前先分清「内核 scanout」和「GPU 渲染等待」两笔时间。

### K-16 Metal 侧注册的「空表面」也能被内核接受

- **症状**：`metalscan` 版可能黑屏，且看起来「链路全绿」。
- **根因**：内核 `MiniIOScan op=1` 有 `scanOwner` 主人锁且 `gScan` 全局唯一；Metal 侧若每帧都 `op=1` 注册，而 `drawable → scan` 的拷贝没发生（CA 没走 `iosurface:` 路径、尺寸不匹配、texture 导入失败），注册的就是**空表面**。`scanoutPhysical()` 只看内存是否连续，**看不出内容为空** → DPU 显示空表面。
- **修法 / 结论**：`metalscan=1` 与官方 `sheng-fb-gpu=1` 同构、**默认关闭**；只有 `texture_read → texture_write` 整帧成功才 `op=1/op=2`；失败只计数并打印 `N frames without a drawable; the GLES path keeps the display`，把显示权留给 GLES。同时恢复 `inject.c` 原版，保住 GLES 兜底。
- **出处**：第十一、十四章（复查三处风险）
- **别再犯**：显示驱动只验证「内存可用」，不验证「内容有效」；verdict 必须由用户态给。

### K-17 每帧重复 `op=1` 注册的竞态

- **症状**：21:04 版偶尔打出一次 `nothing copied`，之后所有版本一次都没有。
- **根因**：`op=1`（`MiniIOMobileFramebuffer.cpp:458-460`）每次都 `MiniIOSurfaceCopy(surface)`、换掉 `gScan`、把 `gScanFresh` 清成 `false`，`op=2` 再置回 `true`；中间没有锁保护内核 swap 线程的检查窗口。
- **修法 / 结论**：建立 surface 时注册一次（`op=1` 成功则置 `gMetalScanRegistered`），之后每帧**只**调 `op=2` 标记 fresh；只要内核从未接受过任何 surface，仍每帧重试 `op=1`。实测：`call op 0/3/1/2 -> ok`、`fb_scanout: 300 ... nothing copied`、`300 frames handed over, 300 of them blitted` —— **这是项目里第一次让 Metal 的帧真正上屏**。
- **出处**：第二十三、二十四章
- **别再犯**：静态注册与每帧刷新是两个操作，不要合并成每帧重注册。

### K-18 `metal_scan_call()` 的返回值被 `(void)` 丢掉

- **症状**：内核 `MiniIOScan(op=1)` 有四个拒绝点（surface 尺寸/格式不符、`scanoutPhysical()` 拿不到连续物理内存、`scanOwner` 被别的 task 先占、surface 不是内核预留的 scan piece），但日志里完全看不出是哪一种。
- **根因**：用户态每次调用的返回值都用 `(void)` 丢了。
- **修法 / 结论**：加 `metal_scan_call_log()`，每次打印 `metal scan: call op N surface M -> ok/REFUSED (w W h H)`（前 24 次 + 每 300 次），`SCAN_RET` 宏覆盖全部 5 个返回点。
- **出处**：第二十三章
- **别再犯**：跨内核的调用一定要记返回值。

### K-19 只采前 3 帧，把「GPU 画得对」误判成「整帧全 0」

- **症状**：`census 0/2806272 nonzero`、源像素与 scan 回读全 `00000000`，据此连改三轮 shader / 供帧源。
- **根因**：开机最初 3 帧 CA 还在初始化，本来就是空的；第 4 帧 `candidate pass colour 0 row0 1125/1125 nonzero, first 0500ffff 0e00ffff` —— **GPU 一直画得对**，之前所有「整帧全 0」都是采样窗口偏差。
- **修法 / 结论**：判据必须覆盖稳态（前 3 帧 + 每 300 帧不够，后来改成每 40 帧 census）。真正的遗留问题变成「帧没送到面板」（K-17）。
- **出处**：第二十二、二十三（23.1）
- **别再犯**：开机头几帧不能代表稳态画面。

### K-20 两个全尺寸 colour 附件：最后 import 的往往是辅助附件

- **症状**：供帧源选到了 `writeMask 0x0` 的 colour 1，画面是中间产物。
- **根因**：日志显示每个 pass 有 **colour 0 与 colour 1 两个 1125×2436 附件**，`blend: attachment 1 ... writeMask 0x0` 很常见 → 最后 import 的往往是空/不写的辅助附件。官方文档也写过同一现象：「a second, non-linear attachment is in the pass」。
- **修法 / 结论**：`last imported drawable` 才是 CoreAnimation 最终呈现的 IOSurface，colour 0 可能只是合成中间附件。供帧优先级改为 `last imported drawable` → `pass colour 0` → `pass colour 1`，同分时选 drawable。
- **出处**：第十九（19.3）、二十四（24.3）
- **别再犯**：pass 里 ≥2 个同尺寸 colour 附件时，别用「最后 import」当画面。

### K-21 RGB 色块的真正根因：每个 draw 都在重复清屏

- **症状**：色块是 RGB 三色居多；整帧 `alpha0 100%`、`B0 100%`、`97.7%` 像素是同一个 `00ffff00`，只有 2 种像素值。
- **根因**：`recordDraw` 每次 `drawPrimitives:` 都新建一个 `RedwoodMetalWork`，并把 render pass descriptor 的 `_clears` / `_clearColor` **原样复制**进去；而 Mesa 的 `rwa_render_draw` 是「一次 clear + 一次 draw」的原子调用，`pipe->clear` 作用于**整个 framebuffer**。于是一个 pass 里的 8 个 draw 清 8 次屏，前 7 个 draw 的结果全被抹掉，只剩最后一个 draw + 满屏 clear 色。
- **修法 / 结论**：`recordDraw` 复制完 `_clears` / `_clearsDepth` / `_clearsStencil` 后把这三个 encoder 状态置 `NO`，同一 encoder 只在第一个 draw 清一次；日志 `clear once: pass clear on its first draw, ...`。Metal 语义上 loadAction 属于 render pass，不属于 pass 里的每个 draw。
- **这个 bug 从 Metal 第一版（`fe669054`）就存在**，解释了整条排查史：shader variant、供帧源、scan 注册都修对了，但每帧内容本身是「清屏色 + 最后一个 draw」。
- **出处**：第二十五章
- **别再犯**：pass 级状态不要复制给 draw 级 work。

### K-22 每个 draw 一次 `flush + fence_finish(2s)`：94% 时间在刷缓存

- **症状**：1–2 秒/帧；帧间隔是 500 ms 的整数倍（误导成某个超时）。
- **数字**：`mi8gpu: cost: 3712 submissions: 123809 us in the ring code, 2039445 us flushing 6373984 KB in 4298 calls` —— 命令编码只占 6%，**cache flush 2.04 s / 6.37 GB / 4298 次，占 94%**；flush 次数 ≈ submission 数，说明每次提交都在刷缓存。
- **根因**：`air_metal.c:3088 finish_or_say_why()` 在 `rwa_render_draw` 结尾（每个 draw）、`rwa_dispatch` 结尾（每个 compute）、`rwa_finish`（commit 一次）都做 `pipe->flush() + screen->fence_finish(2s)`；一个 pass N 个 draw 就 N 次提交 + N 次阻塞等 GPU。
- **修法 / 结论**：`rwa_render_draw` 结尾不再等（改 `rc = 0`），命令留在流水线里，由 `-commit → waitUntilCompleted → rwa_finish` 一次帧级屏障统一等待；保留 compute dispatch 的等待（调用方可能立即读映射缓冲）与 `rwa_finish`。实测 flush 从 2.04 s 降到 **4 us**。
- **出处**：第二十六（26.1 / 26.2 / 26.5）、二十七章
- **别再犯**：帧级屏障本来就有一次，per-draw 的等待是纯重复开销。

### K-23 去掉 per-draw 等待必须同时改 surface 生命周期，否则 UAF

- **症状**：性能修好后系统起不来：`plugin image` 20 次、`signal 11` 18 次、`signal 6` 1 次；`malloc: Incorrect checksum for freed object ... Corrupt value: 0x80000000ffffffff`，backboardd pid 12→118 连续重启。
- **根因**：`rwa_render_draw` 结尾 `set_framebuffer_state({0})` 后逐个 `surface_destroy`，原来安全是因为同一函数结尾的 `fence_finish` 已经等 GPU 画完；把等待去掉后 GPU 命令还在流水线里，CPU 立刻销毁 surface，freedreno 的 batch 仍持有引用 → 释放后写入 → 堆损坏。
- **修法 / 结论**：不能只删等待。加可增长的 `rwa_pending_surfaces[]` + `rwa_surface_defer()`，`rwa_render_draw` 结尾改为延迟销毁；`rwa_finish` 先 `flush + 帧 fence` 再 `rwa_surfaces_release()`；创建失败的错误路径仍即时销毁（那些 surface 从未被 GPU 引用）。实测 0 崩溃。
- **出处**：第二十七章
- **别再犯**：删同步点时，先找「谁依赖这次同步保证资源生命周期」。

### K-24 每 draw 一个 render pass：Gallium batch 以 framebuffer state 为键

- **症状**：0.5 fps（20 帧/40 秒），帧间隔几乎都是 500 ms 整数倍；整帧只有 2 个像素值、正好 50/50（清屏色 + 一条带）。
- **根因**：每个 draw 开头 `create_surface(...)`（每次新指针）+ `set_framebuffer_state(fb)`，结尾 `set_framebuffer_state({0})` + 销毁 surface。Gallium 的 batch 以 framebuffer state 为键，`util_framebuffer_state_equal` **按指针**比较 surface → 每个 draw 都是「新 framebuffer」→ freedreno 结束当前 batch、开新 pass；每个 pass 结束整屏 tile store（**1125×2436×4 = 11 MB**），一帧 N 个 draw 就是 N 次；新 pass 的 load 不接上一 pass 的内容 → 除最后一个 draw 外全部丢弃。
- **修法 / 结论**：`rwa_texture` 加 `rt_surface`，一个 texture 一个 render surface，首次使用创建、随 texture 销毁；draw 结尾**不再解绑、不再销毁**；设备级记录已绑定 surface，`rwa_texture_destroy` 先摘绑定再销毁。原则：一个 Metal render pass 落进一个 Gallium batch，只在 commit 时 flush 一次。
- **出处**：第二十八、二十九章
- **别再犯**：pointer-equal 的 state key 上，别每 draw 重建对象。

### K-25 常量缓冲整块上传：`user_buffer` 分支 `want = left`

- **症状**：2.2 秒里 `bind` 占 273 ms（97%）；`bind` 一臂七段后 `texF 176.1 + texV 95.8 = 271.9 ms`，其余五段合计 <1 ms；且**与像素量无关**（128×64 也要 33–39 ms），每个 draw 的开销是它自己的常数（19.7 / 29.3 / 45.4 / 48.8 / 53.8 ms）。
- **根因**：`bind_stage()` 对常量缓冲在 `boffset` 不对齐时走 `user_buffer` 分支，`size_t want = r->size && r->size <= left ? r->size : left;`，而 `nir_air.h:118` 写明 `air.buffer_size when given, else 0`；CA 的 specialized variant 大多不带这个 metadata → `r->size == 0` → `want = left` = 整个 CA uniform buffer（MB 级）。freedreno 的 `fd_set_constant_buffer` 每次绑定都 `u_upload_data(..., cb->buffer_size, ...)`，把整块 memcpy 一遍。
- **修法 / 结论**：`want` 钳到 64 KiB（`MIN2(left, 65536)`）。实测 `cbuf` 从 271 ms 降到 67 ms，帧时间 275 → 70–98 ms，帧率 0.4–3 → 约 10 fps，0 崩溃。
- **数字**：上传速率是硬上限 **9.8–10.5 MB/s**，成本与字节数严格线性——只有「减少字节」这一条路。
- **出处**：第三十一、三十二章
- **别再犯**：`want = left` 这种兜底在 MB 级 buffer 上就是灾难。

### K-26 64 KiB 仍是保守值：真实窗口可从 NIR 读出来

- **内容**：`air_to_nir.c:514` 把每个常量读降成 `nir_intrinsic_load_ubo(binding, offset)`，非数组下标访问时 `offset` 是常量。于是建 pipeline 时走一遍两个 stage，`cb_extents(nir, extent)` 记下每个 `[[buffer(n)]]` 读到的最高字节；`bind_stage` 按 `air.buffer_size → cb_extents → 64 KiB（不可知）→ 4 KiB（该 stage 不读它）` 取值。
- **结论**：`PROF cbuf` 显示只有 `fixed_frag_lph_cph`（全屏 quad 片元）与 `std_vert1_lph`（标准顶点）缺 `air.buffer_size`，每帧各出现约 9 次；其余 shader 只花 6–64 字节，**同一份代码成本差三个数量级**。本版未上机即随 Metal 路线归档。
- **出处**：第三十二（32.3）、三十三（33.6）
- **别再犯**：驱动缺 metadata 时，可以在编译期从 IR 里补。

### K-27 半个三角形：索引正常，只剩「某个角坏了」这一种可能

- **症状**：整屏四边形只画出一个三角形；缩略图是一条从左上到右下的直线切开的半个屏，`1370250 / 2740500` 正好一半，2 个像素值。
- **已排除**：索引是干净的四边形 `0 1 2` + `2 3 0`（`min 0 max 3`，无 base_vertex、非生成顶点）；`cull_face` 建默认光栅化状态时就是 `PIPE_FACE_NONE`，不做背面剔除；`draw` 段稳态 0.2 ms，不是 ir3 编译；stride 错会是整行平移/剪切，不会正好一半。
- **结论**：消失那个三角形的三个角里有一个落到了别处（NaN / w≤0 / 与另一个角重合），于是退化成零面积。下一步是打印 `PROF elem / PROF strm / PROF v0..v3` 看四个角的坐标。**原记录未完成验证**，随 Metal 路线归档。
- **出处**：第三十、三十一（31.4）、三十二（32.4）、三十三（33.6）
- **别再犯**：几何故障先用「索引 + 剔除 + 顶点」三件事排除，再怀疑着色器。

### K-28 census 把行尾 padding 当像素，2.3% 的「渲染结果」是假的

- **症状**：`census 2740500/2806272 nonzero, 65772 differ`，被解读成「最后一个 draw 留下 2.3% 像素」。
- **根因**：`census` 用 `total = (row/4)*height = 1152*2436`，而每行只有 1125 个有效像素 + 27 个 padding（scratch 复用后的残留）。(1152−1125)×2436 = **65772**，与日志的 `differ` 完全相同；2,806,272 − 65,772 = 2,740,500，与 `nonzero` 完全相同。
- **结论**：**所有有效像素 100% 是清屏色**，一个 draw 的结果都没留下——比原判断更严重，也更支持 K-21 的重复清屏根因。修法：`per_row = row/4`、`total = width*height`、按 padded stride 索引。
- **出处**：第二十六（26.3）
- **别再犯**：stride ≠ width×bpp 时，统计一定要按有效宽算。

### K-29 探针自己重复加偏移，把顶点数据当成了索引

- **症状**：`PROF geom` 打出 `0 48768 0 0 0 0`，被判成「索引数据错」。
- **根因**：`__ix = rwa_buffer_map(...) + draw->index_buffer_offset` 已经包含 offset，打印时又加了 `index_start`，等于偏移两次，读到索引后面的顶点 / half-float 数据。
- **结论**：`index_range()` 从同一块内存算出的 `min 0 max 3` / `min 0 max 15` 才是真索引范围（四边形的 4 个顶点 / 16 个顶点），索引本身正常。去掉重复偏移、补打印 `index_buffer_offset` 后，探针结果才可信。
- **出处**：第三十一（31.4）
- **别再犯**：探针的指针算术自己也要 review。

### K-30 版本错配：`klog.txt` 不截断覆盖写，尾部是上一次启动

- **症状**：「上次无法正常开机」，几乎误判为「19:42 修的 selector 没生效」。
- **根因**：`klog.txt` 是不截断覆盖写，旧启动的行留在文件尾部；两条启动的 `plugin image ... built` 时间混在一起。三条独立证据（`payload entry 'ramdisk' size`、`plugin image built` 时间、`stage.txt` 的 `payload size`）都指向「这次开机根本没用到最新 payload」。
- **修法 / 结论**：写盘后清空日志，下次日志必然只含本次启动；盘上只留「当前 + 两个明确用途的回退」，其余过期 payload 归档后删除；每次上机前用 `payload size` / `ramdisk size` / `built` 时间三处对齐。
- **出处**：第十五（15.1）、十六章
- **别再犯**：先证明「设备真的跑了我这一版」，再分析日志。

### K-31 CA 直接发送私有 selector，从不问 `respondsToSelector:`

- **症状**：一次开机只解决一个 selector 崩溃：先 `copyFromTexture:...toTexture:`，补完崩在 `generateMipmapsForTexture:`，backboardd 重启 34 次。
- **根因（项目源码注释原文）**：协议里没列的 selector 都声明在 Apple 的私有类（`AGXA11FamilyDevice` / `IOGPUMetalDevice`）上，我们的 device 不继承它们；这类 selector 共 **343 个**，**72 个在这份镜像里真的被发送，且 72 个都没有 `respondsToSelector:` 保护**——QuartzCore 不问，直接发，每一个都是 `terminate()`。
- **修法 / 结论**：不要一次只补一个。给 14 个 `RedwoodMetal*` 类加 `-methodSignatureForSelector:`（super 返回 nil 时给 `"@@:"` 通用签名）与 `-forwardInvocation:`（每个 selector 全局只打印一次，返回 nil/0），把剩余缺口一次列全；`respondsToSelector:` 不受影响。
- **出处**：第十五（15.3）、十四（14.3 / 14.4）
- **别再犯**：SDK 协议面统计不出私有类发送的 selector。

### K-32 「pipeline cache 加载失败」非致命，但不等于画面正确

- **症状**：每次启动都有 `[Metal] Metal failed to load pipeline library: Could not open pipeline cache file: .../default.pipelinelib/pipelines.Adreno7c+Gen3(chip0x6030001,Redwood)`，先被源码注释判为无害（`0x18847f6f0` 是 `cbnz` 不是 assert，且 A11 机器码本来也跑不了）。
- **为什么错**：对「预编译二进制」成立，对「variants 里的 AIR 模块」不成立。官方文档明确写：CA 的 uber shader 只以 specialized variant 形式存在于 `default.pipelinelib`；插件若不自己打开这个库并给 `targetDeviceInfo`，**「the pictures came out as grey shapes」**；且「The plug-in picks the variant by the pipeline's label」。
- **修法 / 结论**：从原始 iOS 16.5 IPSW 导出 QuartzCore 的 `default.metallib`（141 个函数）、`functions`（451 个单函数 MTLB）、`pipelines.desc`（section 1 函数 label、section 7 draw→vert/frag），移植 `hm_ca_load()` / `hm_bitcode_for()` 为 `rwm_ca_load()` / `rwm_bitcode_for()`，在建 pipeline 时按 label 选 variant。实测真机生效：`451 labelled variants, 986 pipelines`，前 20 个 pipeline label 各不相同；但**画面问题不在 shader**（见第四节）。
- **注意**：iOS 16.5 的库是 **thin MTLB**，不是 `0xCAFEBABE` universal，官方 `ca-metallib.py` 的 `air64_slice()` 不能直接用。不需要外部更高版本 CA 库——原始 16.5 镜像自己就有完整一套，同版本更匹配。
- **出处**：第十五（15.2）、十八（18.2）、二十、二十一、二十二章
- **别再犯**：「不崩」和「画对」是两件事。

### K-33 BGRA + GMEM(tiled)：硬件强制 `WZYX`，R/B 交换

- **症状**：花屏 / 半透明变黑 / 元素缺失；「很多规则色块，贴图大体可辨」。
- **根因**：`fd6_pipe2swap()`（`fdl/fd6_format_table.c:364`）里 `if (tile_mode && !is_mutable) return WZYX;` —— A6xx CCU 在 tiled 时**硬件强制 WZYX**；而 BGRA（`B8G8R8A8_UNORM`）正确的 swap 是 `WXYZ`（不交换），于是 tiled 下 R/B 通道被交换。sysmem（linear）走 `formats[BGRA].swap = WXYZ`，所以正确。
- **临时解**：`FD_MESA_DEBUG=sysmem`（关 GMEM）。GLES 侧由 `eagl.c` 读 `glenv=FD_MESA_DEBUG=sysmem` 后 `setenv`；但 Metal 侧是另一份 Mesa 实例（`libredwoodair.dylib` 惰性 `dlopen`），freedreno 的 debug flag 在 screen 创建时读取并缓存。
- **出处**：第十七（17.2）、六十五（65.2）
- **别再犯**：同一个 `FD_MESA_DEBUG` 在两份 Mesa 实例里不一定都生效。

### K-34 「BGRA 强制 linear + 切 GMEM」上机失败（已回退）

- **做法**：在 `fd6_tile_mode_for_format()` 里对 BGRA 系列返回 `TILE6_LINEAR`，让 BGRA 附件走 linear、GMEM 渲染 + linear resolve，从而去掉 sysmem，同时把 cmdline 从 sysmem 切 GMEM。
- **症状**：**透明通道（alpha）无法渲染**；帧率反而更慢，帧间隔中位 60.5 ms（16.5 fps），比 32 fps 稳定版更慢；GL 内耗时中位 31.4 ms（之前 17–20 ms）。
- **根因 / 结论**：linear resolve 逐像素写（无硬件 tile 加速），抵消了 GMEM on-chip 渲染的收益；GMEM 渲染路径的 alpha blend 与 linear resolve 组合有问题。官方思路是「有 backing 的 BGRA 附件就该走 sysmem，GMEM 只用于 transient/memoryless 附件」——把两件事混为一谈是错的。已回退到 `7ee11e6b`（32 fps 稳定版：fb_native + sysmem），patch 保留但不应用。
- **出处**：第六十五、六十七章
- **别再犯**：一次改两个变量（BGRA→linear + sysmem→gmem），失败后无法归因。

### K-35 撕裂的根因：单缓冲 + CPU 缩放

- **症状**：黄金基线（`3e620c09`）能启动进 SpringBoard、无花屏，但**有画面撕裂**。
- **根因**：cmdline 里 `fb_flip=0`（默认关闭）→ 帧直接画进 boot framebuffer（正在被 DPU 扫描的单缓冲），CPU 缩放拷屏时扫描线扫到一半画面更新 → 撕裂。
- **修法 / 结论**：解决撕裂的唯一正确法 = `fb_flip=1`（三缓冲翻转，DPU 在两次刷新间切换）。实测「没毛病，除了卡之外没问题」：能启动、无花屏、无撕裂，只剩卡顿。
- **出处**：第六十一（61.1 / 61.2）、六十二（62.1）
- **别再犯**：撕裂先看是不是单缓冲直写。

### K-36 给黄金基线加 `fb_flip=1` 会花屏：内核里没有双管道翻转代码

- **症状**：以为只改 cmdline 就能开三缓冲，结果会回到「只翻 SSPP0、右半屏花屏」。
- **根因**：用 python 数黄金基线内核二进制里的字符串：`two pipes` / `flipped with SSPP0` / `splitSetup` / `SSPP1` / `fb_split` **全为 0 次** —— 11-04 的内核**没有 dual-DSI 双管道一起翻转的代码**（`gFlipPipe1` 是 11-05 之后才加的）。
- **修法 / 结论**：必须重编译带双管道翻转的内核，再只追加 `fb_flip=1`（`tools/pack_fbflip_only.py` 从 U 盘黄金基线出发，只换 kernel + 追加参数）。
- **出处**：第六十一（61.3 / 61.4 / 61.5）
- **别再犯**：cmdline 开关只对「内核里真的有这段代码」的版本有效。

### K-37 20 fps 的账：CPU 缩放 24 ms 是最大瓶颈

- **数字**：帧间隔中位 51 ms（约 20 fps）：**CPU 缩放拷屏 24 ms（47%）**（`tl: e own` 中位 24378 us，rows 3120，1125→1440×3120 逐行 memcpy）、GL 渲染 20 ms（39%，54 draws/242 triangles）、翻转+其他 7 ms（14%，fb_flip 等待 21 us/flip）。
- **结论**：卡是长期存在的（黄金基线也卡，CPU 缩放一直在），`fb_flip` 只解决撕裂、不解决卡。
- **修法**：`fb_native=1` 三缓冲存 1125×2436 原生图，DPU QSEED3 硬件缩放，CPU 只 1:1 拷贝 11 MB。实测帧间隔 49→31 ms（20→32 fps），CPU 缩放 24→11.9 ms，无花屏无撕裂；决定性日志是 `rows 2436`（非 3120）与 `seam ... -0.218 source pixels backwards -- a hairline at most`。
- **坑**：fb_native 会把 `fPanelWidth` 改成 1125（让 CPU 1:1 拷贝），而 `splitSetup` 需要真实面板宽 1440 来算 `stepX = srcW << 21 / fRealPanelWidth` → 新增 `fRealPanelWidth` / `fRealPanelHeight`，在 `flipSetup` 开头保存真实尺寸。
- **出处**：第六十二、六十三、六十四章
- **别再犯**：硬件缩放接管后，CPU 只该做 1:1 拷贝。

### K-38 `fbscale` 内核早就支持，卡在 fb_native 的硬编码

- **症状**：以为要给内核加「降分辨率渲染」。
- **根因**：`MiniIOMobileFramebuffer.cpp` 已有完整 `fbscale` 支持：`gFBScale` TUNABLE 默认 0；`fbscale=N` → `fWidth = 375*N, fHeight = 812*N`，`display-scale=N`。但 fb_native 的三缓冲**硬编码 1125×2436**（`4608*2436`、`fPanelWidth=1125`），`splitSetup` 的窗口宽也硬编码 `563`，都不跟随 `fWidth/fHeight`。
- **修法 / 结论**：三处改动——三缓冲 piece 改成 `(fWidth*4 对齐 256) * fHeight`；`fPanelWidth/fPanelHeight/fRowBytes` 跟随 `fWidth/fHeight/nativeStride`；`splitSetup` 窗口宽改成 `srcW/2+1`（750 时是 376）。实测 `fbscale=2` 上机成功：`three buffers of 750 x 1624 (stride 3072)`、backboardd `main display width 750 height 1624 ... scale 2`、`seam ... join 0.024 source pixels short`。
- **出处**：第六十六、六十八、六十九、七十章
- **别再犯**：加参数前先看内核里是不是已经有另一半实现。

### K-39 fbscale 的收益没有复现：瓶颈不在像素填充

- **症状 / 数字**：官方 `metal-run.sh` 默认 `fbscale=2`（750×1624），全尺寸 1125×2436 scroll 90 fps → 750×1624 时 118–120 fps；本机 `fbscale=2` 只有 p50 29.3 ms ≈ **34 fps**（32 fps 稳定版小幅提升），减 55% 像素却几乎无感。
- **结论**：持续帧率卡在 GPU fence 等待 / 合成结构，不在像素填充；fbscale 的代价是画面变软（750×1624 拉伸）。
- **出处**：第六十六（66.3）、七十（70.1 / 70.3）
- **别再犯**：别把「少画 55% 像素」当成必然的帧率杠杆。

### K-40 手势期突发卡顿不是渲染：XPC 洪泛 + 无 ALS 的亮度 fade + 场景重建

- **症状**：突发卡顿，但主线程其实很空闲：28194 圈 `tl: a` 中位 265 us、commit 本身中位仅 1 us；卡顿全落在「唤醒→CA commit」段（max 491969 us），不在 commit、不在 GPU。
- **三个根因**：A. XPC 失败查找洪泛：`failed lookup: com.apple.commcenter.xpc ...` 每秒约 3460 次，与主线程唤醒间隔逐圈对应（每秒一次约 11 ms 周期卡顿，同时 85 KB/s 日志把 1 MiB 环十几秒撑爆）；B. 无 ALS 的亮度 fade：`Setting minimum brightness level: 0.000000 with fade duration 0.400000` 对应 437 ms 大卡顿；C. 系统手势 / 场景失活：`cancel clients due to system gesture stealing the touches` + 场景 `foreground -> inactive` 对应 492 ms（图层树重建）。两次大卡顿累计 0.369 s，占手势期 1.93 s 的 19.1%。
- **坑**：A 的 stub 没生效——ramdisk 的 `/redwood/LaunchDaemons/` 清单里没有 `com.redwood.xpcstub.plist`，`src/xpc_stub.c` 与 plist 写好了但没打进 rootx，名字没占住，客户端一直重试。
- **出处**：第七十（70.2）
- **别再犯**：卡顿先分「渲染」与「主线程等待」两本账。

### K-41 DSC 不是接缝的原因：压缩发生在 DSI 内部，不在内存里

- **症状 / 由来**：设备树里面板节点叫 `qcom,mdss_dsi_sw49410_dsc_1440_3120_cmd`，名字里写着 **DSC**（Display Stream Compression）与 **cmd mode**；而 LGE 的 Android 侧背光节点是 `panel0-backlight`（这块是 LCD，正规背光走 PMIC WLED，不是一直在用的 DSI `0x51`）。于是产生假设：DSC 面板在压缩模式下，DPU 若送未压缩的 1440×3120，解码器会出乱码 → 竖向花屏。
- **为什么错（架构事实）**：**DSC 在 DSI 块内部**，位置是「DPU 写进内存的像素 → DSI 读 →（若启用）压成 DSC 码流 → 上线到面板」。**内存里的帧永远是未压缩的**，压缩只发生在 DSI 的输入与线之间。所以「DPU 送未压缩画面给一个期待 DSC 的面板」在结构上不可能发生；如果两侧真的不一致，面板解出来会是彻头彻尾的乱码，而不是「大体正确、接缝处有竖条」。另外这个移植**从来不动 DSI**（`mi8_adreno.c` 的注释：只在 DSI0 仍是 bootloader 留下的样子时才用），DSC 开关由 bootloader 决定，而面板现在放得出画面，说明它是对的。
- **还剩哪一半要读**：DSC 把每行切成若干**竖向 slice**（1440 常见是 2 片 720，或 4 片 360）；如果编码器的 slice 宽与帧宽不匹配，那正是**竖向条带**的来源。为此加只读探针 `fb_dsi=1`：读 DSI0 `0x00..0xff` 共 64 个字 + PHY `0x00..0x3f` 共 16 个字，数 1440 / 3120 / 720 / 360 各出现几次。做法是**不猜寄存器布局**——DSC 的参数集（PPS）里 `pic_width`、`slice_width`、`slice_count` 都是普通数字，写进寄存器就是原值。
- **结论**：DSC 不是接缝的原因；压缩是否开启、切片几何是什么，要靠 `fb_dsi` 的读数定（原记录未给出该探针的实测读数）。顺带记下：亮度走 `0x51` 能改说明面板驱动 IC 也接受它，但 WLED 才是设计上的通路，线性度与下限都可能不同。
- **出处**：第四十九（49.3）、五十一（51.1–51.4）
- **别再犯**：先分清「压缩发生在链路哪一段」，再怀疑它导致画面错。

### K-42 `ml_io_map` 失败返回 0，不是 NULL——「没映射上就往上写」= 小地址 fault

- **症状**：内核 fault / panic，日志里看不出是显示还是别的模块；`ml_io_map` 在地址空间耗尽时甚至直接 panic（EXP-0106），于是「显示没映射上」会在很久以后以别处的 panic 收场。
- **根因**：`ml_io_map` 失败返回 **0**，之后 `0 + 0x94008` 这种小地址一读就是 fault。复查找到六处「映射没拿到就往上写」，其中三处（UFS、手电筒、振动）开机就会走到；显示/GPU 侧的具体位置：
  - `mi8_adreno.c`：整个文件 **525 次**寄存器访问（338 rd / 187 wr）全走 `rd()` / `wr()`，其中约 12 处 `ml_io_map` 结果没判空就直接加偏移。
  - `dpu_va()` 三个洞：`off >> 16` 越界（≥ 0x100000）会读写 `piece[16]` 之外、踩坏相邻静态数据；映射失败后每次访问都重试；失败时返回 `0 + (off & 0xffff)`。
  - `MiniIOMobileFramebuffer.cpp`：`splitSetup()` 的 `pipes[2] = { fDpuPipe, gFlipPipe1 }` 不判空，而 `flipScanout()` 在 `gSplit != 0 && !fSplitOn` 时直接调它 → `splitPipe(NULL, ...)` 写 `pipe[0x00]` = **内核 panic**；`flipPresent()` 也一样，`flipSetup()` 拒绝后留下 NULL 时 present 就是写地址 0。而 `fb_split=1` 一直在 cmdline 里，「第二管道没识别出来」取决于 bootloader 留了什么寄存器，是会踩到的分支。
- **修法 / 结论**：与其在十几处各加判空，不如在 `rd()` / `wr()` 里判一次：地址低于内核半区（`KERNEL_VA_FLOOR = 0xffff000000000000`）就返回 0 / 不写（这个移植的 `ml_io_map` 给的是内核地址，日志里是 `mi8dpu: MDSS +0 mapped at 0xfffffffbff4b0000` 这种值）。`dpu_va()` 加 `tried[]` 只试一次、`n` 越界返回 0、失败返回 0；`splitSetup()` 任一管道为 NULL 就记一行日志并返回（不 split，面板保持原样）；`flipPresent()` 开头判 `fDpuCtl == NULL || fDpuPipe == NULL` 则返回（帧留在绘制缓冲，不呈现）。代价是内核大了 **16,768 字节**（525 × 约 30 字节内联守卫）。
- **出处**：第四十二（42.2）、四十七（47.1 / 47.2）
- **别再犯**：`ml_io_map` 的失败值是 0，0 是合法地址，读它必 fault。

---

## 三、关键数字（实测）

| 指标 | 值 | 出处 |
|---|---|---|
| 零拷贝 scanout 内核侧耗时 | 中位 0.04 ms；14.1 实测 0.044 ms，max 0.2 ms | 第一、十四章 |
| GPU fence 等待 | 中位 6.1 ms（p90 7.9，max 17.0）；14.1 中位 6.54 ms / p90 7.55 | 第一、十四章 |
| 轻负载帧间隔 | 15.5 ms ≈ 59 fps | 第一章 |
| 重负载帧间隔 | 36.6 / 40.6 / 50.3 ms | 第一章 |
| GL 内耗时（重负载） | 20–26 ms；14.1 为 21,839 us/帧（416 calls / 80 draws / 338 triangles） | 第一、十四章 |
| 整屏 blit | 4.0–12.2 ms；14.1 实测 8,192 us/帧 | 第一、十四章 |
| 每帧 flush 总量 | 2.04 s / 6.37 GB / 4,298 次（占整场 94%） | 第二十六章 |
| 去掉 per-draw 等待后 | flush 4 us / 0 KB / 64 calls | 第二十七章 |
| 常量缓冲修复 | `cbuf` 271 → 67 ms；帧 275 → 70–98 ms（约 10 fps） | 第三十一、三十二章 |
| 常量缓冲上传速率 | 9.8 / 10.5 MB/s（成本与字节线性） | 第三十二章 |
| 每 draw 整屏 tile store | 1125×2436×4 = 11 MB | 第二十八章 |
| 回读账（据 `D:/zh/xun`） | 30 个 IOSurface 中 26 个不能零拷贝；约 286 MB/帧；56 ms/帧 | 第三十三章 |
| 实际 CPU 拷贝 | 11 us/帧（`glFlush` 合一前是每帧 26 次提交） | 第三十四、三十六章 |
| 白名单拒因 | 800 帧内 48 个非 BGRA + 22 个导入失败 | 第三十六章 |
| 「4 份重复」的算术 | stride 4608 ÷ 4 = 1152 | 第四章 |
| 全帧像素数 | 2,806,272（1125×2436 按 4608 B/row 取整）；有效 2,740,500；padding 65,772 = 27×2436 | 第二十二、二十六章 |
| CA variant | 451 个 labeled variant / 986 个 pipeline；原始 `qc-original.metallib` 141 个函数 | 第二十一、二十二章 |
| Metal 交接 | `300 frames handed over, 300 of them blitted` | 第十七、二十四章 |
| CPU 缩放瓶颈 | 24 ms（47%），帧间隔 51 ms ≈ 20 fps | 第六十二章 |
| fb_native 后 | 31 ms ≈ 32 fps，CPU 1:1 拷贝 11.9 ms | 第六十四章 |
| fbscale=2 | 750×1624 / stride 3072，p50 29.3 ms ≈ 34 fps | 第七十章 |
| 官方 fbscale 参考 | 1125×2436 scroll 90 fps → 750×1624 118–120 fps | 第六十六章 |
| cmdline 沙箱上限 | 332 B（第十三章按 328 B 打包） | 第九、十三章 |
| 寄存器访问守卫的代价 | 内核 +16,768 字节（525 次访问 × 约 30 字节） | 第四十七章 |

---

## 四、被证伪的假设

1. **「flush 掩码漏位是左右错位的原因」**
   - 当时怎么想：第二管道 stage 没被 mask 带上，放宽到 `0x7f` 甚至 `0xfff` 就能同步。
   - 为什么错：v18 的 readback `0x20000fff` 证明 12 个 stage 全部被接受，屏幕仍错位；第二管道的 latch 不受 CTL0 这次 flush 约束。
   - 怎么证伪的：v15/v18 两次真机 + 地址/flush readback。
   - 出处：第二、三、四、七章

2. **「花屏是两条管道 latch 不同步」**
   - 当时怎么想：左右分界 = 左半切新帧、右半还在旧帧。
   - 为什么错：用户描述的形态是「竖向切 4 份、重复带条纹、静止时一直在」，两只管道不同步只会在交界出现一条竖缝。
   - 怎么证伪的：按几何形态反推「行宽被当成 1/4（4608÷4=1152）」。
   - 出处：第四（阶段 2c）

3. **「单管道只要改 SSPP0 + QSEED3 就能出整幅」**
   - 当时怎么想：一条管道输出 1440 宽，结构上就不存在左右同步问题。
   - 为什么错：LM0 mixer 宽度只有 720，SSPP0 输出 1440 → underflow，只剩背景色；且每帧全量 `scaleSet` 自身要 24.9 ms。
   - 怎么证伪的：v19 真机卡蓝屏（系统在跑、0 panic，屏幕只有 mixer 背景色）。
   - 出处：第四（阶段 2 / v19）、七章

4. **「Metal 侧色块是 `sysmem` 环境变量的竞态」**
   - 当时怎么想：`libredwoodair.dylib` 惰性 `dlopen` 可能早于 `eagl.c` 的 `setenv`，导致 freedreno 建 screen 时没读到 sysmem。
   - 为什么错：`inject.c:1362` 在 backboardd constructor 就调 `opengl_es()`，`eagl.c:4759` 在其中 `setenv`，整个进程环境变量在 Metal 设备创建之前就设好了。
   - 怎么证伪的：归档日志行 1819 `FD_MESA_DEBUG=sysmem` 早于行 2201 `the compiler library FD630`。
   - 出处：第十七、十八（18.2 ①）

5. **「色块是 `MTLLoadActionDontCare` 未清屏」**
   - 当时怎么想：tiled pass 未绘制区域保持 tile 旧内容 → 规则色块。
   - 为什么错：24 行 `render pass:` 诊断显示主屏 pass 的 colour 0 几乎全是 `Load(1)` 或 `Clear(2)`，`DontCare(0)` 只出现在 776×24 小纹理和 colour 1 上。
   - 怎么证伪的：改 DontCare 也清屏后上机「没有区别」。
   - 出处：第十八、十九（19.1）

6. **「供帧源读错了附件（应改读 render pass colour 0）」**
   - 当时怎么想：`last imported drawable` 是辅助附件，colour 0 才是画面。
   - 为什么错：改到 colour 0 后源与 scan 回读逐像素一致，但源本身整帧单色；后来发现是只采了开机前 3 帧，第 4 帧起 colour 0 整行非零。
   - 怎么证伪的：五候选探测 + frame 4 的 `1125/1125 nonzero`。
   - 出处：第十九、二十二、二十三（23.1）

7. **「色块 = QuartzCore specialized variant 缺口（grey shapes）」**
   - 当时怎么想：缺 `default.pipelinelib` 的 451 个 variant，CA 编的是未特化 uber shader → 整帧常量色。
   - 为什么错：variant 修复真机生效（451 variants / 986 pipelines、前 20 个 pipeline label 各异、2800 draws / 0 dropped），画面仍是 RGB 色块；真正根因是每个 draw 重复清屏。
   - 怎么证伪的：`cavariantfix` 上机 + 像素普查（alpha0 100% / B0 100% / 2 种像素值）。
   - 出处：第二十、二十一、二十二（22.2）、二十五章

8. **「那 2.3% 不同像素是最后一个 draw 留下的」**
   - 当时怎么想：`65772 differ` 说明还有 2.3% 的 draw 结果存活。
   - 为什么错：65772 正好是 (1152−1125)×2436，即行尾 padding 垃圾；所有有效像素 100% 是清屏色。
   - 怎么证伪的：把 census 口径从 `row/4` 改成 `width*height` 后，两个数都消失了。
   - 出处：第二十五（25.1）、二十六（26.3）

9. **「帧间隔是 500 ms 整数倍，说明某个 500 ms 超时被反复触发」**
   - 当时怎么想：`SWAP_GPU_MS = 500` 的内核等待是主因。
   - 为什么错：batch 版帧时间是 275 / 381 / 979 / 2210 / 2634 ms，不是 500 的倍数；GPU 整场只编码 67 ms、刷 166 ms 缓存，完全空闲；时间 100% 在 CPU 的 `-commit` 循环里。
   - 怎么证伪的：`mi8gpu: cost` 增量 + `frame N timing` 分段。
   - 出处：第二十六、二十八、二十九（29.1）

10. **「每帧 286 MB 的 `glReadPixels` 回读是性能主因」**
    - 当时怎么想：26 个表面无法零拷贝导入，CPU 回读 56 ms/帧。
    - 为什么错：`frame_end()` 的 26 次 `glFlush` 才是提交开销；合成一次后 `copying out` 只剩 11 us，主项变成 GPU 等待绘制 9.6 ms；19 ms/帧 时回读已不是瓶颈。
    - 怎么证伪的：34.5 的 `glFlush` 合一 + 36.1 的 `after 800 frames` 账目。
    - 出处：第三十三（33.5）、三十四（34.5）、三十六（36.1）

11. **「BGRA 强制 linear + 切 GMEM 能提速」**
    - 当时怎么想：让 BGRA 附件走 linear（字节序正确），再用 GMEM on-chip 渲染提速。
    - 为什么错：linear resolve 逐像素写抵消收益；GMEM + linear 下 alpha blend 出错，帧率反降到 16.5 fps。
    - 怎么证伪的：真机实测（alpha 画不出、帧间隔 60.5 ms）。
    - 出处：第六十五、六十七章

12. **「fbscale 能复现官方的 89→118 fps」**
    - 当时怎么想：少画 55% 像素，GPU 画图与 CPU 拷贝同步下降。
    - 为什么错：本机只从 32 fps 到 34 fps；说明持续帧率的瓶颈在 GPU fence 等待 / 合成结构，不在像素填充。
    - 怎么证伪的：`fbscale=2` 上机（750×1624、0 次 SIGSEGV、890 s 长跑）。
    - 出处：第六十六、七十（70.1 / 70.3）

13. **「`pipeline cache` 加载失败可以排除（非致命）」**
    - 当时怎么想：项目源码注释说 `0x18847f6f0` 是 `cbnz` 不是 assert，且预编译 pipeline 是 A11 机器码、本来也跑不了。
    - 为什么错：这条只对「预编译二进制」成立；CA 需要的是 `default.pipelinelib` 里按 label 取的 specialized AIR variant，缺了就是 grey shapes / 整帧常量色。
    - 怎么证伪的：官方 `reference/metal` 原文 + 从原始 IPSW 取出 `functions` / `pipelines.desc` 并跑通 451 个 variant。
    - 出处：第十五（15.2）、十八（18.2 ②）、二十、二十一章

14. **「`PROF geom` 打出的 `0 48768 …` 是索引数据错」**
    - 当时怎么想：索引值异常，四边形画不全。
    - 为什么错：探针自己重复加了 `index_start`，读到的是索引后面的顶点数据；真索引是 `0 1 2 2 3 0`，`min 0 max 3`。
    - 怎么证伪的：`index_range()` 从同一块内存算出范围 + 去掉重复偏移后重打。
    - 出处：第三十（30.3）、三十一（31.4）

15. **「Metal 是解决帧率的银弹」**
    - 当时怎么想：换掉 GLES 后端就能显著提速。
    - 为什么错：官方 Adreno 642L 的两种 Metal 实现都没到 120 fps，拖动手势时同样有 8–14 ms 的 GPU fence 等待（「The cause of the wait is not established」）；本项目 Metal 路线最后卡在「半个三角形」并回退。
    - 怎么证伪的：官方 metal.md 数据 + 本项目 11-05～11-06 的 Metal 全程（归档 `归档_metalapi/`）。
    - 出处：第三十三、六十六（66.1 / 66.2）

16. **「DSC 压缩模式导致竖向花屏」**
    - 当时怎么想：面板节点名里有 DSC，若 DPU 送未压缩帧给压缩模式的面板，解码器会出乱码。
    - 为什么错：DSC 在 DSI 块内部，内存里的帧永远是未压缩的；不一致时会是彻底乱码，而不是「大体正确、接缝竖条」。DSC 开关由 bootloader 定，移植本身不动 DSI。
    - 怎么证伪的：按链路结构排除；再加 `fb_dsi=1` 只读 DSI/PHY 寄存器数 1440 / 3120 / 720 / 360，把「压缩是否开启、切片几何」变成可读事实（原记录未给出该探针的实测读数）。
    - 出处：第四十九（49.3）、五十一（51.1–51.4）
