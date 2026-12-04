# 组件可用性全面排查（2026-11-06 23:35）

依据：`G:/klog-full.txt`（全程不截断日志，21,923 行 / 223 s，payload `9b9be78b`）、
`docs/judyln-dt-compat.txt`（344 条 compatible）、内核与用户态源码。
这是**按日志证据**做的清点，不把"没报错"等同于"能用"。

## 一、正常工作的组件

| 组件 | 证据 |
|---|---|
| 启动 / 内核 | 到 SpringBoard，0 SIGSEGV / 0 sending exception；`tl: a` 时间戳单调递增 |
| GPU 渲染 | `OpenGL ES 3.2 Mesa 25.0.7; FD630`（**硬件**）；`redwood-gl: asked for string 0x1f01: FD630` |
| 显示 | `fb_native=1: three buffers of 750 x 1624 (stride 3072)`；seam 0.024 源像素；0 花屏 0 撕裂 |
| 触摸 | 421 个 `tl: i` 样本、33 次 `presence: touching`；`no touch screen service` = 0 |
| 按键 | `buttons: ... 23093 reads of the bus, 7 us each ... 0 failed` |
| 振动 | `haptic: level 3: the motor for iOS` |
| UFS / 文件系统 | `=== 43 checks, 2 failed ===` 中 41 项通过（含 devfs、vnodes、mount、bind） |
| XPC stub | `xpc_stub: 5 of 5 names held`；`Last log repeated` 最大 113（原 3464/秒） |
| 传感器服务 | `4 of 4 services made`；`3600 samples, 0 were not taken` |

## 二、已知限制 / 设计上如此（不修）

| 现象 | 原因 | 影响 |
|---|---|---|
| `MiniIOMobileFramebuffer: selector 15/17/22/27/29/33/50/55/57/68/84 not implemented` | 11 个 FB selector 走默认分支「接受 + 清零」 | 不崩，部分高级显示查询返回空 |
| `kIOMFBSourceLimitsKey missing!` | framebuffer 未发布该属性 | 仅一条警告 |
| `Failed to Soft Linked: CarKit.framework` | 镜像未包含 CarPlay 框架 | CarPlay 不可用（无此硬件需求） |
| `PearlEventFilter::pearlConnect -> Unknown error` | 无原深感硬件 | 生物识别不可用 |
| `libignition: ignition blob not available` | 不做 Apple 激活 | 符合项目边界（不含 Apple 服务） |
| `IOSurfaceSharedEventAddEventListener failed: e00002c7` | 共享事件监听未实现 | 影响"更好看/省电"，非救命 |
| `redwood-gl: 24 not BGRA, 4 import failed` | Mesa `osmesa_surface_resource` 格式门 | 98 个 IOSurface 已直接当纹理，剩余为回落 |
| `CBU_ShouldWaitForALS timeout`（1 次，启动期） | CoreBrightness 要 display service 的 registry ID，我们的 HID 虚拟服务不匹配 | 0.46 s 后 `ALS sync ready` + 亮度 0.5，系统走降级路径；**优先级低** |
| `Setting minimum brightness level: 0.000000 with fade duration 0.4`（9 次） | 抬指 / 息屏 / 场景切换的渐暗动画（伴随 `soft cancel on display`、`contact presence: none`、`displayState: off`） | **不是 ALS bug**，见第七十五章 |

## 三、确实未接通的硬件 / 服务（按可修性排序）

| 组件 | 日志证据 | 状态 | 可修性 |
|---|---|---|---|
| WiFi | `wifid PPM Error: No matching driver found` | `mi8_rproc.c` 全套被 `mi8rp_*` boot-arg 门控，从没传过；16 次归档日志命中 0 | **中**：dipper 与 judyln 同为 SDM845，地址全对上，是「开开关 + 放固件」；需分级上机 |
| 相机 | `mg_test: rear-facing-camera = false` | 用户态假设备 + 内核 `/dev/redwood-camera` 分级已实现；真传感器需 RPMh/MCLK/CCI/CSIPHY/IFE；MG 门未开 | **中**：先开 MG + `cam_stage` 测试图，真传感器另排 |
| 手电筒 | 硬件通（`/dev/redwood-torch`、PMIC flash LED 0x103d300），iOS 不请求 | `cameras=0` 使闪光灯 UI 未启用 | **低**：随相机门一起开 |
| 传感器插件 | `OrientationDevice missing accel HID service plugin` | 服务已发布、样本已送达，但 CoreMotion/方向设备要的是**插件**不是虚拟服务 | **中**：需补 IOHIDService 插件属性 |
| RTC | 每次开机时间 1970 | DTB `pm8998_rtc_rw@6000` 未接（A 档，走已有 SPMI） | **低**：`redwood_pmic.c` 已有框架，`rtc_set=1` |
| WLED 背光 | 用 DSI DCS 0x51 而非正规通路 | DTB `leds@d800` 未接 | **低**：PMIC 普查后写寄存器，不能猜 |
| 音频 | 无 | WCD9341 + SLIMbus@171c0000 + tfa98xx/es9218 未接 | **难**：需整套 SLIMbus + 编解码器 |
| 蓝牙 | 无 | btfmslim@17240000 与音频同体系 | **难**：与音频一起排期 |
| USB / SD / NFC / 视频解码 / DP | 无 | 设备树有节点、无驱动 | **难** |
| 蜂窝 | 无 | 即使 modem 启动也打不了电话（需 CommCenter + Apple 签名基带） | **不做** |
| 指纹 / wil6210 / wsa881x / PCIe | 无 | 需 SEP / DTB disabled | **不做** |

## 四、launchd 服务缺口（量化）

最新日志 525 条错误/警告里 455 条来自 launchd：

- `failed lookup`：258 次，分散在 ~90 个名字，多数 1–2 次（App 启动时查一次）
- `Could not find job with label`：18 次（主要是 `com.apple.chronod`）
- `Failed to bootstrap path`：6 次（`RWA_PACKED16` 不是 plist）
- 其他 Error 88 / Warning 80（多为服务状态通知，非故障）

**判断**：xpc_stub 已解决唯一的紧循环洪泛源。剩余属于"缺服务的正常降级"，
不宜批量占名（stub「占住不回」会把同步查询挂住）。
`RWA_PACKED16` 是 mkjobs 产物残留、不是 plist，可从 ramdisk 的 LaunchDaemons 里清掉以消 6 条报错。

## 五、本次修复（源码已改，未写 U 盘）

1. `userland/src/init.c` `synthetic_dir()`：`kern.apfs_synthetic` 返回 `EEXIST` 视为成功。
   修掉每次启动的假 `[FAIL] a synthetic /redwood`（目录其实在、绑定全正常）。
2. `xnu/files/bsd/dev/redwood_adreno.c` `start_by_itself()`：更正误导日志。
   原文在硬件 GPU 正常工作时仍断言 `the system draws with its software renderer`，
   而实际 `GL_RENDERER = FD630`；改为中性说明并提示核对渲染器字符串。
3. `init.c` 的 `[FAIL] the first boot's applications in /Applications`：
   `0 applications waiting to be installed` 是**首次启动后重复启动**的正常状态
   （App 已装过），检查条件 `apps > 0` 过严；列为待修，需配合 App 安装流程一起改。

## 六、验证方式

- 启动 / 显示 / 触摸：`python H:/xxnnuu/tools/gpu_log.py G:/klog-full.txt`
- 组件自检：日志里 `=== 43 checks, N failed ===` 与 `[FAIL]` 行
- GPU 是否硬件：`GL_RENDERER` 必须是 `FD630`，**不要**用 `adreno: THE GPU IS NOT STARTED` 判断
- 每个分级开关的判据见 `docs/gpu-fix-plan.md` 第四十八章
