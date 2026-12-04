# 音频：现状、根因与分阶段路线（2026-11-07 11:08）

> 对应 `klog-full.txt`（`0bb9d52a`，211 s / 45,060 行）与 `docs/component-audit.md`。
> 用户："开始尝试修复音频相关的问题"。本文是**第一次系统排查**，不含"已经能出声"的结论。

## 一、先纠正一个容易误读的信号

启动自检第 620 行：

```
[ ok ] our audio device, not Apple's plug-ins
```

这只是 `init.c:210` 的
`check(bind_dir(in_image("/hal"), "/flash/System/Library/Audio/Plug-Ins/HAL"), ...)` 成功 ——
**把 ramdisk 的 `/hal` 目录绑到 iOS 的 HAL 插件路径**，并不代表 HAL 加载了我们的插件，
更不代表有声音。

## 二、软件其实已经写了很多

| 层 | 文件 / 路径 | 状态 |
|---|---|---|
| 内核设备节点 | `/dev/redwood-audio`（crw-rw-rw-） | ✅ 存在 |
| 内核驱动 | `bsd/dev/redwood_audio.c`（352 行） | ✅ 接收 iOS 写来的 PCM；带 `rec_sound=N` 录制能力 |
| HAL 插件 | `/redwood/lib/RedwoodAudio.driver/RedwoodAudio`（68,496 B）+ `Info.plist` | ✅ 已编进 ramdisk，是 `AudioServerPlugIn`（CFPlugInTypes `443ABAB8-...`） |
| 插件实现 | `userland/src/audio_plugin.c` | ✅ 把 "Speaker"/"Hawking" 等设备呈现给 VirtualAudio，输出写到 `/dev/redwood-audio` |
| 测试工具 | `/redwood/bin/sound_test`（69,216 B） | ✅ 能发 tone / system sound / raw / route |
| 播放后端 | `bsd/dev/redwood_virtio_sound.c` | ⚠️ **只给 QEMU**：注释原话 "the bus address is QEMU's and means nothing on the phone" |
| 手机端后端 | `redwood_speaker.c`（`redwood_audio.c` 注释提到） | ❌ "On the phone there is none yet" |

## 三、三个缺口

### 缺口 1（本轮修）：HAL 插件的 symlink 指向主机路径

日志 663 行：

```
lrwxrwxrwx 1  52 /redwood/hal/RedwoodAudio.driver -> /root/sda-boot/rootx/redwood/lib/RedwoodAudio.driver
```

这是 **WSL 构建机的路径**，在手机上根本不存在。HAL 通过
`/System/Library/Audio/Plug-Ins/HAL/RedwoodAudio.driver` 找到的是一条断链，插件加载不了。
真正的驱动在 `/redwood/lib/RedwoodAudio.driver/`（日志 721–725 行）。

**修法**：把 symlink 目标改成设备上的绝对路径 `/redwood/lib/RedwoodAudio.driver`
（不能用相对路径：bind 到 `/flash/System/Library/Audio/Plug-Ins/HAL` 后，相对路径会解析到
`/flash/.../lib/...`，那里没有东西）。
`tools/rebuild_ramdisk.py` 为此支持 `卷内路径=->新目标` 语法。

### 缺口 2：HAL 的宿主没起来，`com.apple.audio.AudioSession` 不存在

日志里 SpringBoard 反复查（约 15 次，08:01:27 → 08:03:14）：

```
failed lookup: name = com.apple.audio.AudioSession, flags = 0x8, requestor = SpringBoard[7],
error = 3: No such process
```

`mediaserverd` 虽然写在 `/etc/inject.conf`，但 **LaunchDaemons 清单里没有它的 plist**，
日志里也没有 mediaserverd / coreaudiod 的启动记录。iOS 的音频 HAL 跑在 mediaserverd 里，
宿主不启动，插件修好了也没人加载。

还有一批相关的失败查找：`com.apple.coremedia.routingcontext.xpc`、
`com.apple.coremedia.routediscoverer.xpc`、`com.apple.mediaremoted.xpc`、
`com.apple.coremedia.endpoint.xpc`、`com.apple.coremedia.systemcontroller.xpc` —— 都属同一层。

**不要把这些名字加进 xpc_stub**：stub「占住不回」会把查询型客户端的「立即失败降级」
变成挂起（第七十四章的教训），反而制造新卡顿。

### 缺口 3：手机上没有播放后端（最难）

`redwood_audio.c` 头部写得很清楚：

> to a sink — a driver that plays it: the virtio sound device under QEMU.
> **On the phone there is none yet (redwood_speaker.c is where it begins).**

所以即便 iOS 完整地把 PCM 写进 `/dev/redwood-audio`，也没有东西把它送到扬声器。
真正的通路是 WCD9341 编解码器（SLIMbus `slim-ngd@171c0000`）+ tfa98xx 功放
（i2c@a88000）+ es9218（耳机 DAC），见 `docs/judyln-dt-compat.txt` 的 C 档。
这是与蓝牙同级的独立子系统，不是"接线级"改动。

## 四、分阶段路线

| 阶段 | 做什么 | 验收判据 | 本轮 |
|---|---|---|---|
| 1 | 修 `/redwood/hal/RedwoodAudio.driver` 断链 | 日志出现 HAL 插件加载痕迹；`sound_test route` 能列出 Speaker | ✅ 已做 |
| 2 | ~~让 HAL 宿主跑起来：补 `LaunchDaemons` plist~~ **前提已证伪（12:47）**：`mediaserverd`/`coreaudiod`/`audiod` 二进制与三个 plist **在 rootfs 里都不存在**，补 plist 没有宿主可启动。改为「自己提供一个最小音频宿主 / 把 AudioSession 逻辑注入现有进程」，见第七节 | 不再有 `com.apple.audio.AudioSession` failed lookup；`sound_test tone 1` 不报错 | ⬜ 需重定方案 |
| 3 | **验证 PCM 真的产生**（不需要扬声器）：cmdline 加 `rec_sound=5`，`sound_test tone 1`，回 PC 用 `tools/sound.py` 把 loader 带回来的内存转 WAV | WAV 里有 1 kHz / 440 Hz 正弦波 | ⬜ 下一轮 |
| 4 | 接手机播放后端：`redwood_speaker.c` 或 WCD9341 + SLIMbus + tfa98xx | 扬声器真的出声 | ⬜ 大工程，单独排期 |

阶段 2 的前提已按 12:47 的探测结果修正（见第七节）；阶段 3 只动 ramdisk/cmdline，
不动内核，风险可控；阶段 4 需要新内核驱动。

## 五、诚实边界

**本轮只做阶段 1，不会让手机发出声音。** 它的价值是消除一个确定的、100% 会阻止插件加载的
路径错误，并让下一轮日志能给出"插件是否被加载"的信息。在阶段 2/4 完成前，
"音频已修复"这个说法不成立。

另：`com.apple.audio.AudioSession` 的失败查找目前不会造成卡顿（SpringBoard 查一次就降级），
优先级应排在「让宿主起来」之后，而不是单独去 stub 掉。

---

## 六、官方源码对照（2026-11-07 11:24，用户建议「结合官方文档」）

从 `oosexgang/hakios-xnu-kernel` 的 `drivers/audio/` 抓下**全套 7 个驱动 + conf + map**，
存档在 `docs/site/official_audio/`（约 350 KB）：

| 官方文件 | 大小 | 我们树里 |
|---|---|---|
| `hakios.audio.c` | 12,589 B | ✅ `redwood_audio.c`（12,053 B，几乎同源） |
| `hakios.guard.c` | 13,310 B | ✅ `redwood_guard.c`（13,018 B） |
| `hakios.virtio_sound.c` | 14,879 B | ✅ `redwood_virtio_sound.c`（14,477 B） |
| **`hakios.adsp.c`** | **123,950 B** | ❌ 缺（音频 DSP 加载器） |
| **`hakios.sound.c`** | **59,740 B** | ❌ 缺（`sound=N` 让扬声器播放） |
| **`hakios.speaker.c`** | **43,467 B** | ❌ 缺（两个功放） |
| `hakios.mic.c` | 73,999 B | ❌ 缺（麦克风） |

三个已有文件与官方版本归一化命名后 **diff 只有 54 行**，说明本项目的音频基础就是从官方移植的，
只是**后面四个驱动没搬过来**。

### 官方 `conf` 给出的依赖链（照抄）

```
standard bsd/dev/hakios.audio.c
driver ADSP     file hakios.adsp.c      help Needs the DSP's firmware from the phone (fw-audio/)
driver SPEAKER  file hakios.speaker.c
driver SOUND    file hakios.sound.c
                file hakios.guard.c
                requires ADSP SPEAKER
driver MIC      file hakios.mic.c       requires ADSP SOUND
driver VIRTIO_SOUND                     QEMU only
```

`drivers/README.md`：`audio/ = the audio DSP loader, /dev/hakios-audio, the speaker amplifiers
and their guard, the microphone, QEMU's virtio sound`，boot-arg `adsp=`, `sound=`, `mic=`。

官方 `docs/boot-args.md` 列了 33 个音频/电池参数；`sound=N` 分四级：
`1` 只配 TDM port → `2` 加 stream 写测试音 → `3` 开功放（注释标 "Audible."）→
`4` 播放 Darwin 从 `/dev/hakios-audio` 写入的内容直到运行结束。
**前置条件 `adsp=1`**，否则 DSP 不起来、`hakios_sound_dsp_up()` 不会被调用。

### 为什么不能直接编译进 judyln 内核

`hakios.sound.c` 头部第一句：

> "Every address and number below belongs to the **POCO X5 Pro (redwood)**"

它的 AFE port `0x9000` / group `0x9100`、GPIO 97/100/98/99 的 TDM pin 配置、
`pinctrl-yupik.c`、`asoc/lahaina.c`、aw882xx 功放固件 `/fw/aw882xx_acf.bin`
全是 POCO（骁龙 782G 级平台）的。judyln 是 **SDM845**，DTB 里是
`qcom,tavil-slim-pgd`(WCD9341) + `slim@171c0000` + `nxp,tfa98xx` + `dac,es9218`。

**但有个好消息**：judyln 的 DTB 里同样有 `qcom,msm-dai-tdm-pri-rx` /
`qcom,msm-dai-q6-tdm-pri-rx-0`（`docs/judyln-dt-compat.txt` 第 169 行），
以及 `qcom,msm-dai-slim`。所以官方的 **AFE→ADM→ASM→功放** 分层架构可以照搬，
需要重写的是**地址表、pinmux、功放驱动和固件**。

### 官方 `audio.c` 里一处可直接借鉴的安全修复

官方 `hakios.audio.c` 相对我们 `redwood_audio.c` 多两处实质改动：

1. `#define REDWOOD_AUDIO_BELOW_MAX (90 * 8)`，`REDWOOD_AUDIO_SET_VOLUME` ioctl 里把
   `volume->below` clamp 到这个上限。注释说明：功放最低只到 -90 dB，
   更大的值会让 `sound_below + below` 回绕成**比要求响得多**的电平；
   而 `/dev/redwood-audio` 是 `crw-rw-rw-`（所有用户可写），这是个真实的溢出风险。
2. `redwood_audio_init()` 末尾多了 `redwood_speaker_init()` / `redwood_camera_init()`
   （并把 `mi8_haptic_init` / `mi8_torch_init` 换成 redwood 命名）——
   说明我们这份是**更早的快照**，speaker/camera 的初始化钩子还没接。

**本轮没有把这两处搬进内核**：动内核会改变 `.text` 大小，可能移动
`XNULIVE!` 偏移（历史上「内核多 272 B 导致启动失败」），而音频驱动此刻还没有播放后端，
为几行音量 clamp 冒启动风险不划算。留作下一轮和 ADSP/sound 集成时一并做，
并强制校验 `XNULIVE!` 偏移与大小。

### 修订后的阶段 4（按官方架构）

| 步 | 做什么 | 判据 |
|---|---|---|
| 4a | 把 `fw-audio/`（ADSP 固件，13 MB）与 judyln 的 tfa98xx 配置打包进 ramdisk | 日志里 `adsp_step` 能读到固件 |
| 4b | 按官方 `conf` 加 `CONFIG_ADSP` / `CONFIG_SPEAKER` / `CONFIG_SOUND`，移植 `adsp.c` 并按 judyln DTB 改地址 | `adsp=1` 后 DSP services up |
| 4c | 移植 `sound.c` 的 AFE/ADM/ASM 分层，按 judyln 的 `msm-dai-tdm-pri-rx` / SLIMbus 改 port 与 pinmux | `sound=2` 能看到 DSP "written" events 按 48 kHz 取样本 |
| 4d | 把 `speaker.c` 的 aw882xx 换成 tfa98xx（i2c@a88000），接 guard | `sound=3` 播放测试音 → 扬声器出声 |
| 4e | `sound=4` 接 `/dev/redwood-audio`，同步官方 audio.c 的音量 clamp | iOS 播放的声音从扬声器出来 |

在此之前，阶段 2/3（mediaserverd 启动 + `rec_sound` 验证 PCM）是**不依赖硬件**的，
应先做完，确保 iOS 侧真的有音频数据再动 DSP。

> 官方源码存档路径：`docs/site/official_audio/`（新项目同样位置）。
> 这些文件是**参考实现**，禁止未经地址核对直接编进 judyln 内核。

---

## 七、12:47 定案：原生音频宿主根本不在镜像里（阶段 2 前提证伪）

第八十四章给 `inject.c` 加了 `native_daemon_probe()`，第八十五章用**正确路径**（backboardd
进程内 `/` 即 iOS root volume，不是 `/flash/...`）拿到了确定结果：

```
redwood: daemons: libexec=root locationd=no mediaserverd=no coreaudiod=no audiod=no
         LaunchDaemons=root com.apple.locationd.plist=no com.apple.mediaserverd.plist=no
         com.apple.coreaudiod.plist=no CoreLocation.framework=root
```

`/usr/libexec`、`/System/Library/LaunchDaemons`、`CoreLocation.framework` **三个目录都存在**
（探测方式有效），但下面四个 daemon 二进制和三个 LaunchDaemons plist **全部不存在**。
也就是说：这个精简 iOS 镜像把 `mediaserverd` / `coreaudiod` / `audiod` **裁掉了**，
不是「有二进制、缺 plist 导致没启动」。

→ 原阶段 2「补一个 LaunchDaemons plist 让 mediaserverd 起来」**没有宿主可启动，作废**。
同理，指南针也不能靠启动系统 `locationd` 走原生 CoreLocation。

### 修订后的音频路线

| 顺序 | 做什么 | 依赖 | 风险 |
|---|---|---|---|
| **A（先做）** | **阶段 3 提前**：cmdline 加 `rec_sound=5`，`sound_test tone 1`，回 PC 用 `tools/sound.py` 把 loader 带回来的内存转 WAV，验证 `/dev/redwood-audio` 里真的有 PCM | 不需要 mediaserverd、不需要扬声器、不动内核 | 低 |
| **B** | 提供最小 `com.apple.audio.AudioSession` 宿主：写一个注册该 Mach 服务、回答 SpringBoard 查询的 daemon，或把 `AVAudioSession` 的设置请求注入现有进程后直接转成 `/dev/redwood-audio` 写入 | 需要逆向 AudioSession 的 XPC 消息格式；**不能加进 xpc_stub**（占住不回会把查询型客户端变成挂起） | 中高 |
| **C** | 阶段 4：接手机播放后端（WCD9341 + SLIMbus + tfa98xx + es9218），按官方 `AFE→ADM→ASM→功放` 架构适配 judyln 地址表 | 官方 `sound.c`/`speaker.c` 是 POCO X5 Pro 平台，**禁止直接编译** | 高，单独排期 |

**建议先做 A**：它独立、低风险、能立刻回答「iOS 侧到底有没有音频数据」，
避免在一个连 PCM 都还没验证的系统上先去写宿主。A 通过后，B 的目标才明确。

> 相关：`docs/gpu-fix-plan.md` 第八十五章；官方源码存档 `docs/site/official_audio/`。
