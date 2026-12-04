# 踩坑记录 · 用户态注入与 SpringBoard

> 来源（本次实际引用到的文件）：
> - `D:\zh\xun\docs\项目交接摘要.md`（§二 启动链、§三 模块划分、§七 构建环境、§八 方法论铁律）
> - `D:\zh\xun\docs\Metal-对照文档-缺口清单.md`（§二 P0、§三、§四）
> - `D:\zh\xun\docs\GPU渲染-诊断结论.md`（§一、§二，单帧时间构成）
> - `D:\zh\xun\docs\porting-status.md`（§0 概览、§2.4 充电、§4 教训）
> - `D:\zh\xun\docs\代码审查报告.md`（§二 确认的 bug、§三 可疑项）
> - `D:\zh\rexun\docs\02-component-audit.md`（§一 正常组件、§二 已知限制、§三 未接通、§四 launchd 服务缺口）
> - `D:\zh\rexun\docs\08-audio-route.md`（§一、§二、§三 三个缺口、§六 官方对照、§七 12:47 定案）
> - `D:\zh\rexun\docs\gpu-fix-plan.md`（第三十四～四十四、四十六～四十九、八十三～八十九 章；另用到 37/40/41/43/47/48 章内的具体小节）
> - `H:\xnu内核代码\port-judyln\PLAN-SYSTEM-A.md`（§一 两套模式、§三 内核机制）
> - `H:\xnu内核代码\port-judyln\uart\UART.md`（§3 黑匣子、§5 两个坑）
>
> 编号 K-xx 只收录输入文档里出现过的现象与结论；凡原记录没写到的，就地标注「（原记录未明确）」。

## 一、速查表

| 编号 | 症状 | 根因 | 出处 |
|---|---|---|---|
| K-01 | 库"明明注入了"某个 daemon，功能毫无变化 | 注入按进程名插库，宿主二进制在精简镜像里不存在，`library insertion` 那行只证明"注入了"不证明"生效" | 08-audio-route §三缺口2、§七；gpu-fix-plan 第八十五章 §85.1；第四十三章 §43.1 |
| K-02 | `native_daemon_probe()` 全 no，与"类明明存在"矛盾 | 库注入在 backboardd 里，它进程内的 `/` 就是 iOS root volume，不存在 `/flash` 前缀 | gpu-fix-plan 第八十四章 §84.2、第八十五章 §85.1 |
| K-03 | 改了内核代码，loader 日志里一行没有 | 内核正常跑时 `printf` 进 msgbuf，loader 读不到 | 项目交接摘要 §八 |
| K-04 | "只跑了 6 帧" / 全屏 print 消失 / 诊断数字打成 `lld` | 日志 rate-limit、`-v` 丢失、loader 的 print 只支持 `%s/%x/%d` | 项目交接摘要 §八 |
| K-05 | klog 被刷爆，早期启动日志被冲掉 | `com.apple.commcenter.xpc` 被紧循环查找 20 万次以上，折叠 273,634 行 | gpu-fix-plan 第四十章 §40.2、第四十一章 |
| K-06 | 挂上 stub 后 SpringBoard 卡住/被看门狗杀 | 沉默 peer 让"阻塞等待"的客户端永久等，而不是降级 | gpu-fix-plan 第四十一章 §41.2 |
| K-07 | 查询型服务被 stub 掉后反而更卡 | stub「占住不回」把"立即失败降级"变成"挂起" | 08-audio-route §三缺口2；02-component-audit §四 |
| K-08 | launchd 里有个"起来了"的 job，其实什么都没占住 | stub 一个 listener 都没建成仍然 `dispatch_main()` | gpu-fix-plan 第四十七章 §47.5 |
| K-09 | `Could not find job with label com.apple.chronod` 刷 4358 次 | 那是 job 标签查找，背后真正的 MachService 是 `com.apple.chronoservices` | gpu-fix-plan 第四十三章 §43.3 |
| K-10 | `Failed to bootstrap path`、`access(...) failed` | LaunchDaemons 里塞了二进制 bplist 当 daemon、plist 指向不存在的源码、编好的二进制没拷进 rootx | gpu-fix-plan 第四十章 §40.3–§40.4 |
| K-11 | 补上 mediaserverd 的 plist 也没用 | 精简镜像把 mediaserverd/coreaudiod/audiod 及三个 plist 全裁掉了 | 08-audio-route §七；gpu-fix-plan §85.1 |
| K-12 | HAL 插件加载不了 | `/redwood/hal/RedwoodAudio.driver` 的 symlink 指向 WSL 构建机路径 | 08-audio-route §三缺口1 |
| K-13 | 自检 `[ ok ] our audio device` 但没声音 | 那只是 `bind_dir` 成功 | 08-audio-route §一 |
| K-14 | 手电筒硬件通、驱动活，控制中心按钮无效 | 三道软件门：MG 报无相机、`coremedia.flashlight` 服务没起、FigFlashlight 到驱动这一段 | gpu-fix-plan §36.5、§43.1、§45.2、第七十八章 §78.1 |
| K-15 | 闪光灯能开不能关 | 锁屏/通知中心持有的 `AVFlashlight` 状态副本过期 | gpu-fix-plan 第七十九章 §79.1 |
| K-16 | 进系统后亮度"骤降"到几乎看不见 | 平方亮度曲线 + 没有 ALS → CoreBrightness 判全黑 → 自动调光到 0 | gpu-fix-plan §34.4、§36.4、§39.3 |
| K-17 | 亮度最大值仍暗 | 桥完全正常，是满量程抄错了机型（面板要 16 位 DBV） | gpu-fix-plan §79.2、§80.2、第八十三章 §83.1 |
| K-18 | 正规背光走不通 | 这块 LCD 的正规背光是 PMIC WLED，而 `redwood_pmic_init()` 被注释掉了 | gpu-fix-plan §49.3、§79.4、§80.3 |
| K-19 | 指南针服务建了、样本发了，指针不动 | 合成数据不是真数据；传感器不在 AP 侧 | gpu-fix-plan §78.2、§46.2、第八十八章 §88.2 |
| K-20 | delegate 回调 / KVO / 通知全打偏 | `CompassController` 与 `CompassPageViewController` 根本没有 `locationManager:didUpdateHeading:` | gpu-fix-plan §84.3、§86.6 |
| K-21 | `updateDisplay:` 调了 3000 次指针还是不转 | 它不是转指针那一行，是每帧杂务 | gpu-fix-plan 第八十六章 §86.1 |
| K-22 | 指针"会转，但一瞬间回 0" | 两个写者抢表盘：我们 10 Hz，App 每帧 69 Hz 把它按回 0 | gpu-fix-plan 第八十七章 §87.2、§88.1 |
| K-23 | hook 之后整个库加载失败 / App 被打崩 | 符号用 extern 硬引用、方法签名按猜的传参、ivar 指针跨 tick 缓存 | gpu-fix-plan §46.3、§86.2、§86.5 |
| K-24 | 离线拆 objc 元数据全是乱码 | 链式 fixup 当 uint64 读、方法名是 SEL 要两次解引用 | gpu-fix-plan 第八十六章 §86.6 |
| K-25 | 开机 4 分 22 秒后 SpringBoard SIGSEGV，此后 5 秒一崩 | 长期存在的崩溃，被"测试跑太短"掩盖；缺故障地址 | gpu-fix-plan 第三十七章 §37.2–§37.4 |
| K-26 | "这版改动没区别" | 上一版只跑了 2 分 40 秒，没跑到崩溃点 | gpu-fix-plan §37.3 |
| K-27 | 半成品 Metal 设备一开，SpringBoard 断言 → launchd 循环重启 | 门控缺失：`metal` 只当布尔，一次对所有人开放 | Metal-对照文档-缺口清单 §二 P0-4、§三、§四 |
| K-28 | 误设一个 boot-arg 就往错地址写寄存器 / cmdline 撞到 332 B 上限 | 驱动默认惰性靠 boot-arg 门控，而 332 B 是自设的假限制 | 代码审查报告 §二.1；gpu-fix-plan §35.2、§35.3、§48.1 |
| K-29 | —（原记录未明确） | 输入文档里 **grep `dtrace` 零命中** | 见 K-29 正文 |

## 二、逐条

### K-01 注入库要靠宿主进程活着，才谈得上生效

- **症状**：`libredwood-media.dylib`（含 `camera_device.c` 假相机）"确实注入了 mediaserverd"，日志有 `init: library insertion: …libredwood-media.dylib mediaserverd`；但相机 App 打不开、闪光灯按钮不出现。`com.apple.audio.AudioSession` 也被 SpringBoard 反复查了 22 次，全部 `No such process`。
- **根因**：注入是**按进程名**插动态库（名单在 `/etc/inject.conf`）。而 `mediaserverd` / `coreaudiod` / `audiod` 的**二进制在精简镜像里根本不存在**，没有宿主进程可注；相机另有一道 MobileGestalt 门。
- **修法 / 结论**：先证明宿主存在，再谈 hook。`inject.c` 加了 `native_daemon_probe()`（纯 `access()`，不改行为），开机打一行 `redwood: daemons: libexec=root locationd=no mediaserverd=no …`。
- **出处**：`08-audio-route.md` §三缺口2、§七；`gpu-fix-plan.md` 第八十五章 §85.1、第四十三章 §43.1；`02-component-audit.md` §三。
- **别再犯**：`library insertion: <库> <进程>` 这行只证明"注入动作发生了"，**不证明被注入的东西被谁用过**。

### K-02 注入库里的路径要按"进程视角"写，不是 init 的视角

- **症状**：`native_daemon_probe()` 打出 `locationd=no mediaserverd=no coreaudiod=no … CoreLocation=no`，但 `CLLocationManager` / `CLHeading` 类明明存在——直接自相矛盾。
- **根因**：`init.c:197` 用 `mount("apfs", "/flash", MNT_RDONLY, devpath)` 把 iOS root 挂到 `/flash`；但 `libredwood.dylib` 注入在 **backboardd 进程里**，backboardd 的根目录**就是那个卷**。进程内的正确路径是 `/usr/libexec/…`、`/System/Library/…`，**不带 `/flash`**。框架二进制在 dyld shared cache 里通常没有独立文件，所以 `CoreLocation.framework=no` 本来就不代表类不存在。
- **修法 / 结论**：每个逻辑路径同时试 `/` 与 `/flash` 两个视图，输出 `root` / `flash` / `no` 三态。用正确路径重新定案：三个目录（`/usr/libexec`、`/System/Library/LaunchDaemons`、`CoreLocation.framework`）都在，但四个 daemon 二进制与三个 plist 全 no。
- **出处**：`gpu-fix-plan.md` 第八十四章 §84.2、第八十五章 §85.1。
- **别再犯**：注入库里的路径一律按"被注入进程的根"算；`/flash/...` 只在 init 自己的命名空间里成立。

### K-03 内核 `printf` 不会进 loader 日志

- **症状**：内核里加了打印、重编、打包、上机，`loader-log.txt` / `klog.txt` 里一行都找不到。
- **根因**：**内核正常跑时 `printf` 进的是 msgbuf，loader 读不到**。
- **修法 / 结论**：要看日志必须改走 `loader_log_line()`。
- **出处**：`项目交接摘要.md` §八「方法论铁律」。
- **别再犯**：改内核观测代码前先问"这条日志的消费者是谁"。

### K-04 日志三件套：rate-limit、`-v`、格式符，每一样都能让你看错

- **症状**（三个独立现象）：
  1. 日志里"只有 6 帧"，以为显示没更新；
  2. 重打包后"全屏 print 消失"；
  3. 诊断数字被打成字面量 `lld`。
- **根因**：
  1. `begin_update` 只打前 6 次 —— **"只有 6 帧"是假象**；判断显示是否更新要**看用户屏幕**，不能只看日志。
  2. `-v` 决定日志上不上屏：loader 靠 cmdline 里**有没有 `-v`** 设 `v_display=0/1`，重打包极易丢。
  3. loader 的 `print` **只支持 `%s/%x/%d`**，`%02x/%lld/%c` 会原样输出。
- **修法 / 结论**：三条都写进了项目铁律；`porting-status.md` 记录 `-v` 已从 cmdline 移除。
- **出处**：`项目交接摘要.md` §八；`porting-status.md` §1。
- **别再犯**：日志本身的可靠性要先验证一遍，再拿它当证据。

### K-05 一次 run 里 20 万次失败查找，把 klog 冲干净了

- **症状**：`klog.txt` 只有 9,504 行，但 `Last log repeated N times` 加起来 **273,634 行被折叠**，真实日志约 28 万行、其中 96.6% 是几条消息重复；早期启动日志被冲掉（"启动截断刷屏"）。
- **根因**：`com.apple.commcenter.xpc` 一个人刷了 20 万次以上（多段各约 3500 次）——没有 modem 时 SpringBoard（和 wifid）对 telephony 服务做**紧循环查找**；`com.apple.sleepd.sleepserver` 593+，`com.apple.chronod` 4358。每分钟上万次 launchd 往返，本身就是 CPU 黑洞。
- **修法 / 结论**：XPC stub 占住服务名（见 K-06/K-08）。日志指标：`grep -c 'commcenter.xpc'` 应从 595 掉到接近 0；`xpc_stub: holding "…"` 出现；同样时长下日志行数大幅下降。
- **出处**：`gpu-fix-plan.md` 第四十章 §40.2、§40.3，第四十一章 §41.1、§41.5。
- **别再犯**：先量化"谁在刷"，再改代码；`Last log repeated` 的折叠数才是真实日志量。

### K-06 XPC stub 的正确姿势：建 listener、挂着、不回复、不关

- **症状**：需要让一个永远不在的服务名"能解析"，否则客户端紧循环重试。
- **根因**：`bootstrap_look_up` 失败 → 客户端重试；只要名字在 launchd 里能解析，循环就停。
- **修法 / 结论**：`src/xpc_stub.c` 对 argv 里每个名字 `xpc_connection_create_mach_service(name, NULL, XPC_CONNECTION_MACH_SERVICE_LISTENER)`，对每个连进来的 peer 设一个**什么都不做**的 handler 并 resume —— **连接一直开着、不回复、不关**。客户端挂在一个活的、沉默的 peer 上会**等**而不是**重试**。SDK 没有 `<xpc/xpc.h>`，XPC 函数按 `inject_fairplay.c` 的做法手写 extern；编成动态可执行（libxpc/libdispatch 在 dyld 共享缓存里），配 `com.redwood.xpcstub.plist` 的 `MachServices` + `RunAtLoad`。
- **风险**：若客户端是**阻塞**等待（而非异步），挂沉默 peer 会让它卡住 → 看门狗再杀。判据：出现"SpringBoard 一直重启"或"卡在锁屏"就用 `payload-previous.bin` 回退。
- **出处**：`gpu-fix-plan.md` 第四十一章 §41.1–§41.2。
- **别再犯**：stub 是"让客户端别重试"，不是"提供服务"；它天然带着把失败变挂起的风险。

### K-07 stub 不能滥用：查询型服务加了反而制造新卡顿

- **症状**：`com.apple.audio.AudioSession`、`com.apple.coremedia.routingcontext.xpc`、`com.apple.mediaremoted.xpc` 等一批服务失败查找。
- **根因**：它们属于"查一次就降级"的查询型客户端。
- **修法 / 结论**：**不要把这些名字加进 xpc_stub** —— stub「占住不回」会把查询型客户端的"立即失败降级"变成挂起，反而制造新卡顿。同理剩下的 launchd 报错属于"缺服务的正常降级"，**不宜批量占名**。
- **出处**：`08-audio-route.md` §三缺口2；`02-component-audit.md` §四。
- **别再犯**：加 stub 前先分清"紧循环重试"与"一次查询后降级"，只有前者值得占名。

### K-08 一个名字都没占住的 stub 不该继续挂着

- **症状**：launchd 里留着一个"起来了"的 job，日志显示它活着，实际一个服务名都没注册上。
- **根因**：原逻辑是所有 listener 都建失败后，打完 stderr 仍 `dispatch_main()` 永久挂着。
- **修法 / 结论**：统计 `held`，为 0 就 `return 1`；成功则打 `xpc_stub: 3 of 3 names held`（后续日志里是 `5 of 5 names held`）。
- **出处**：`gpu-fix-plan.md` 第四十七章 §47.5；`02-component-audit.md` §一；第八十三章 §83.1。
- **别再犯**："进程活着"不等于"事情做成了"，守护进程要自报成功率。

### K-09 `chronod` 是 job 标签，不是 MachService —— 两条报错要分开治

- **症状**：`Could not find job with label com.apple.chronod` 刷了 4358 次。
- **根因**：SpringBoard 查的是 **MachService `com.apple.chronoservices`**（`failed lookup: name = com.apple.chronoservices` 紧挨着它）；launchd 找不到该服务背后的 job（`com.apple.chronod`）就把两条一起打。挂同名 LaunchDaemon 与占 MachService 是**两种不同机制**。
- **修法 / 结论**：把 `com.apple.chronoservices` 加进 `com.redwood.xpcstub.plist` 的 `MachServices` 与 `xpc_stub` 参数。名字一解析，两条都应停。
- **出处**：`gpu-fix-plan.md` 第四十三章 §43.3、§41.3。
- **别再犯**：一条报错可能是"服务名 + 服务背后的 job"两件事拼出来的，先看清被查的是哪个命名空间。

### K-10 LaunchDaemons 清单里最容易混进的三种垃圾

- **症状**：`Failed to bootstrap path = /redwood/LaunchDaemons/RWA_PACKED16`（`error 108 Invalid path`）；`access(/redwood/bin/var_store, X_OK) failed`、`access(/redwood/bin/thermald, X_OK) failed`。
- **根因**：
  1. `RWA_PACKED16` 是**一个 AirDropUI 的二进制 bplist 被错名**塞进 LaunchDaemons，launchd 当 daemon 加载；
  2. `com.redwood.thermald.plist` 指向 `/redwood/bin/thermald`，而**源码 thermald.c 根本不存在**；
  3. `/redwood/bin/var_store`：`obj/var_store`（arm64，52,816 B）早就编好，却**没拷进 rootx/bin**。
- **修法 / 结论**：前两个直接删；第三个把二进制拷就位。`var_store` 正是**关机前把 `/private/var` 写回闪存**的持久化程序，它缺失 = 持久化是断的（设置、偏好每次重启都丢）。注意现在只是"找得到二进制"（无 `var_store=1` 时它立刻退出）；真开持久化要 `var_store=1` + 内核写路径（`ufs_write=1`）+ init 开机 `var_store load` 三处一起，且关机要写 ~百 MB 到闪存。
- **出处**：`gpu-fix-plan.md` 第四十章 §40.3–§40.4、第四十一章 §41.3。
- **别再犯**：LaunchDaemons 目录里"能加载的文件"都必须先是合法 plist；每个 plist 指向的二进制要用 `access(X_OK)` 验一遍。

### K-11 精简镜像把原生 daemon 裁掉了 —— 补 plist 这条路的前提不成立

- **症状**：`redwood: daemons: libexec=root locationd=no mediaserverd=no coreaudiod=no audiod=no / LaunchDaemons=root com.apple.locationd.plist=no com.apple.mediaserverd.plist=no com.apple.coreaudiod.plist=no CoreLocation.framework=root`。
- **根因**：探针方式有效（三个目录都是 `root`），但**四个 daemon 二进制与三个 plist 全部不存在**。也就是说这个精简 iOS 镜像把 `mediaserverd` / `coreaudiod` / `audiod` **裁掉了**，不是"有二进制、缺 plist"。
- **修法 / 结论**：原"阶段 2 补一个 LaunchDaemons plist 让 mediaserverd 起来"**作废**（没有宿主可启动）。音频改走"自己提供一个最小 `com.apple.audio.AudioSession` 宿主，或把 `AVAudioSession` 的设置请求注入现有进程后直接转成 `/dev/redwood-audio` 写入"。同理指南针也不能靠启动系统 `locationd` 走原生 CoreLocation。
- **出处**：`08-audio-route.md` §七、§四阶段2；`gpu-fix-plan.md` 第八十五章 §85.1、§85.3。
- **别再犯**：先 `access()` 二进制，再决定"补 plist"还是"自己写宿主"；否则会白写一个 plist 并等一次上机。

### K-12 HAL 插件的 symlink 指向了构建机路径

- **症状**：日志 663 行 `lrwxrwxrwx 1 52 /redwood/hal/RedwoodAudio.driver -> /root/sda-boot/rootx/redwood/lib/RedwoodAudio.driver` —— HAL 通过 `/System/Library/Audio/Plug-Ins/HAL/RedwoodAudio.driver` 找到的是一条断链。
- **根因**：那是 **WSL 构建机的路径**，在手机上根本不存在。真正的驱动在 `/redwood/lib/RedwoodAudio.driver/`。
- **修法 / 结论**：把 symlink 目标改成设备上的绝对路径 `/redwood/lib/RedwoodAudio.driver`。**不能用相对路径**：bind 到 `/flash/System/Library/Audio/Plug-Ins/HAL` 后，相对路径会解析到 `/flash/.../lib/...`，那里没有东西。`tools/rebuild_ramdisk.py` 为此支持 `卷内路径=->新目标` 语法。
- **出处**：`08-audio-route.md` §三缺口1、§四阶段1；`gpu-fix-plan.md` §83.1（`-> /redwood/lib/RedwoodAudio.driver` 已确认）。
- **别再犯**：镜像里任何 symlink 的目标都要按"设备上的绝对路径"审一遍，构建机路径是隐形雷。

### K-13 `[ ok ] our audio device` 是一个会误导人的自检行

- **症状**：启动自检第 620 行 `[ ok ] our audio device, not Apple's plug-ins`，容易读成"HAL 加载了我们的插件"。
- **根因**：那只是 `init.c:210` 的 `check(bind_dir(in_image("/hal"), "/flash/System/Library/Audio/Plug-Ins/HAL"), ...)` 成功 —— **把 ramdisk 的 `/hal` 目录绑到 iOS 的 HAL 插件路径**。
- **修法 / 结论**：绑目录成功 ≠ 插件被加载 ≠ 有声音。判定要另找证据（`sound_test route` 能否列出 Speaker、日志有无插件加载痕迹）。
- **出处**：`08-audio-route.md` §一。
- **别再犯**：自检项的措辞要写成"我做了什么"，不要写成"系统认了什么"。

### K-14 手电筒：桥通了但不生效 —— 三道门要一层层证伪

- **症状**：`/dev/redwood-torch` 存在、驱动认领 `THE LIGHT IS IOS'S`、PMIC flash LED 模块（`0x103d300`）识别正常（type 0x18，三通道），但控制中心闪光灯按钮无效、iOS 从不请求。
- **根因**：三道**互相独立**的门：
  1. MobileGestalt 报无相机（`mg_test: rear-facing-camera = false` / `still-camera = false`），而闪光灯 UI 依赖相机存在（`cameras = 0`）；
  2. 闪光灯服务没起来（`failed lookup: name = com.apple.coremedia.flashlight, requestor = SpringBoard[7]`）；
  3. FigFlashlight → `/dev/redwood-torch` 这一段（若前两门都过、`level 0.5` 后 `state` 仍 0，才是我们自己的代码）。
- **修法 / 结论**：`torch_selftest=2` 开机点亮 LED，把"硬件链没问题"钉死；`torch_test` 第一行打 `hasFlashlight`、`level 0.5` 绕过控制中心直接请 iOS 点灯、`state` 再问内核"现在亮着什么"——三句把三扇门分开。
- **出处**：`gpu-fix-plan.md` §36.5、第八十八章 §38.1、第四十三章 §43.1、第四十五章 §45.1–§45.2、第七十八章 §78.1。
- **别再犯**："驱动能在 `/dev` 上工作"与"用户在 UI 上能按到"之间至少隔着一道 MobileGestalt。

### K-15 闪光灯能开不能关：状态副本过期

- **症状**：能点亮，关不掉。
- **根因**：锁屏/通知中心持有的 `AVFlashlight` **状态副本过期**。
- **修法 / 结论**：第三轮修完后 `taking it as OFF` 0 次，第七十九章判为已修（`80.1 闪光灯修复已确认`）。
- **出处**：`gpu-fix-plan.md` 第七十九章 §79.1、§80.1、§83.1。
- **别再犯**：同一个硬件被多个 UI 宿主各持一份状态时，"关"往往死在状态副本而不是驱动。

### K-16 亮度"骤降"不是坏了，是被要得太低

- **症状**：一进系统屏幕骤降到几乎看不见；用户以为是渲染后端（Metal/GLES）的问题。
- **根因**：两层叠加。
  1. level 算法是**平方**（`2 + lroundf(1021.0f * b * b)`）—— 平方是照 OLED 感知刻度抄的，这块是 **LCD**，平方把中间段压得太狠（滑杆 50% → 面板 25%）。
  2. 更狠的一层：没有 ALS → iOS 判房间全黑 → 自动调光到 0（日志 13 次 `backboardd [Backlight] Setting minimum brightness level: 0.000000`）。
- **修法 / 结论**：曲线依次改成 `0.35·p + 0.65·p²`、再改 `0.20 + 0.80p`（滑杆 0.5 → 614/1023 = 60%），下限抬到 ~205；DSI 就绪判定抽成 `mi8_dsi_ready()` 并打印 CTRL / TRIG_CTRL 实际值与期望值；新增 `brightness=N`（2..1023）把"DSI 通路不通"和"iOS 要的档位太低"一刀切开。
- **出处**：`gpu-fix-plan.md` §34.4、§36.4、§39.3、§34.7 判定表。
- **别再犯**：OLED 的感知曲线不能直接搬到 LCD；"没坏但很暗"要先问"是谁把值设成这么低的"。

### K-17 亮度"最大值仍暗"：桥完全正常，是满量程抄错了机型

- **症状**：滑杆拉到最大仍然偏暗。
- **根因**：4095 有效但不是顶，面板要的是 **16 位 DBV**，满量程 65535。
- **修法 / 结论**：推到 16 位满量程后日志实测 `slider 1.000 → 65535 of 65535`、`slider 0.000 → 655 of 65535`，**两端都达标，收工**。
- **出处**：`gpu-fix-plan.md` 第七十九章 §79.2、第八十章 §80.2、第八十二章 §82.1、第八十三章 §83.1。
- **别再犯**："通路正常"和"量程正确"是两件事，分别验。

### K-18 这块 LCD 的正规背光是 PMIC WLED，而那条路被注释掉了

- **症状**：亮度一直走 DSI 的 DCS `0x51`，用户抱怨偏暗/下限怪。
- **根因**：面板节点名 `qcom,mdss_dsi_sw49410_dsc_1440_3120_cmd`，LGE 的 Android 侧背光节点是 `panel0-backlight` —— **这块是 LCD，正规背光走 PMIC 的 WLED**（DTB `leds@d800`），不是 DSI `0x51`。`0x51` 能改亮度只说明面板驱动 IC 也接受它。另：**`redwood_pmic_init()` 被注释掉了**，WLED 暂时走不通。
- **修法 / 结论**：WLED 只差一个 `leds@d800` 的初始化序列（`reg <0xd800 0x100 0xd900 0x100>`）；在 PMIC 普查后写寄存器，**不能猜**。
- **出处**：`gpu-fix-plan.md` 第四十九章 §49.3、§49.4、第七十九章 §79.4、第八十章 §80.3；`02-component-audit.md` §三（WLED 背光一行）。
- **别再犯**：能改亮度 ≠ 走的是设计上的那条路；线性度与下限都可能不同。

### K-19 指南针：服务建了、样本送了，指针还是不动

- **症状**：`redwood: sensors: 4 of 4 services made`、`3600 samples, 0 were not taken`，指南针"服务有，数据恒为 0"。
- **根因**：送的是**合成样本**（重力向下、无旋转、磁场指北、300 lux），真数据在 SLPI 后面；AP 的 I2C 上一颗传感器都没有。
- **修法 / 结论**：`sensors=1` 只发布四个服务、`sensors=2` 每 50 ms 发一份样本、`sensors=3` 留给 SLPI 真样本。四个 usage（HID Sensors page 0x20）：`0x73` 加速度、`0x76` 陀螺仪、`0x83` 指南针、`0x41` 环境光。环境光这一项最有价值：`CBU_ShouldWaitForALS` 超时与"亮度骤降到 0"本来就是同一件事。
- **出处**：`gpu-fix-plan.md` 第四十六章 §46.2、§46.5；第七十八章 §78.2；`02-component-audit.md` §一、§二。
- **别再犯**："服务被收下"只证明事件服务器认了我们的 usage，不证明数据是真的。

### K-20 指南针的 delegate 投递路径根本不存在

- **症状**：`CLHeading` getter 已 hook、KVO 与 NSNotification 都发了，日志显示 `tick 1/2/3: heading 1.0/2.0/3.0, 0 delegate callback(s)`。
- **根因**：delegate 是 `CompassController`，**它压根没有 `locationManager:didUpdateHeading:`**；它响应的是 `locationManagerDidChangeAuthorization:` 与 `locationManager:didUpdateLocations:`。离线把 `Compass` 二进制拆开证实：`CompassPageViewController` 36 个方法里**没有** `locationManager:didUpdateHeading:`。
- **修法 / 结论**：不是"投递没送达"，而是**那条路径不存在**。真正的入口是 `CADisplayLink` 每帧调 `-updateDisplay:`，更下层是 `-setCompassToAngle:force:`（`v28@0:8d16B24`）与四个表盘视图的 `-setCompassHeading:`（参数都是 `d`）。
- **出处**：`gpu-fix-plan.md` 第八十三章 §83.4、第八十四章 §84.3、第八十六章 §86.6。
- **别再犯**：hook 之前先把目标类的方法表打全（过滤版会把关键方法藏起来，`dump_page()` 打全部 36 个）。

### K-21 `updateDisplay:` 调了 3000 次，指针还是不转

- **症状**：`updateDisplay: called 3000 times`（41 s，约 73 次/秒）、`clock tick 420 (heading 300.8)`、heading 1.2°→332°→绕回 12°、0 SIGSEGV，但用户目视"没转"。
- **根因**：`-updateDisplay:` 是每帧杂务（度数/方位文字、水平仪气泡），**不是转指针那一行**。
- **修法 / 结论**：放弃 `updateDisplay:`，直驱 `-[CompassPageViewController setCompassToAngle:force:]`，签名用 `method_getArgumentType` 运行时解析（`'f'` 走 float，其余走 double）；再补一条更底层的 `drive_dial_views()` 对响应 `setCompassHeading:` 的视图写绝对值（两条路都写绝对值 → 幂等，不会转两倍快）。
- **出处**：`gpu-fix-plan.md` 第八十六章 §86.1、§86.2、§86.6。
- **别再犯**："这个函数一直在被调用"不等于"它负责你要的那个效果"；用"调了也不生效"来反证。

### K-22 两个写者抢表盘：10 Hz 打不过 69 Hz

- **症状**：指针"会转，但一瞬间又回到 0"（用户直觉：没传感器数据自动回正 —— 这个直觉是对的）。
- **根因**：我们 10 Hz 写 `137°`，14 ms 后 App 在自己的 `updateDisplay:` 里按它以为的 heading（永远是 0，因为唯一数据源 locationd 被裁掉）把表盘重画成 `0°`。人眼只捕捉到"闪一下"然后停在北。
- **修法 / 结论**：**赢下每一帧的最后一笔** —— 驱动搬进 `-updateDisplay:` 的 hook 并且放在原实现**之后**；角度改由墙钟（`mach_absolute_time`）推进，谁调都不影响速度；把 `setCompassToAngle:force:` 包一层，任何与我们的 heading 相差 > 2° 的写入都被替换；`setCompassHeading:` 之后对视图 `layer` 调 `removeAllAnimations`（只改值杀不掉 CA 的隐式动画）；整段驱动套 `CATransaction` + `setDisableActions:YES`。
- **实测**：最终 `897 overrides / 900 frames = 99.7%` —— 几乎每一帧 App 都在写 0；`900 frames (775 from the link)`。
- **出处**：`gpu-fix-plan.md` 第八十七章 §87.2–§87.3、第八十八章 §88.1。
- **别再犯**：往一个"别人每帧都在重画"的 UI 上灌值时，频率比机制更重要；顺带要处理隐式动画。

### K-23 objc runtime hook 的三条硬限制

- **症状**：库一 hook 要么整个加载失败（触摸/亮度/按键全没了），要么 App 直接被打崩，且崩法从日志里极难与"被 hook 方自己崩"区分。
- **根因**（三件独立的事）：
  1. **符号**：用 `extern` 引用一个不存在的符号（或签名记错导致的调用约定不符）会让 **dyld 整个库加载失败** —— 而这个库正是让触摸屏工作的那个库。
  2. **签名**：arm64 上把 `float` 当 `double` 传会把垃圾塞进浮点寄存器，能直接把 App 打崩。
  3. **持有**：`object_getIvar()` 取出来的是**非持有**引用，缓存在静态变量里跨 tick 使用 → App 释放后下一 tick 的 `objc_msgSend` 就是野指针。
- **修法 / 结论**：
  1. 事件创建函数用**运行时 `dlsym`**，不用 extern —— 取不到就只是这项功能不做，日志 `events: accel yes/gyro yes/compass NO/light yes` 一行看出是哪一个缺。"一处新功能不许有本事拖垮已经能用的东西"。
  2. 用 `method_getArgumentType(m, 2/3, …)` 读出真实编码再分派（实测 `setCompassToAngle:force:` 是 `v28@0:8d16B24`）。
  3. 每 tick 从 owner 重新读一次 ivar（`ivar_object()` 辅助函数），取到 nil 就把缓存清成 nil，**不跨 tick 信任任何指针**。
- **出处**：`gpu-fix-plan.md` 第四十六章 §46.3、第八十六章 §86.2 第 3 条、§86.5。
- **别再犯**：新功能的失败模式必须是"这项不做"，不能是"整库加载失败"。

### K-24 离线拆 objc 元数据的两个坑（比上机便宜得多的一条路）

- **症状**：`llvm-objdump --objc-meta-data` 对 `Compass.app/Compass`（129,184 B，Mach-O 64-bit arm64）**给不出东西**；自己写的解析器拿到的地址与方法名都是乱码。
- **根因**：
  1. 该二进制没有 bind 表，用的是 `LC_DYLD_CHAINED_FIXUPS` —— 链式 fixup 直接当 `uint64` 读会得到 `0x100000000177b8` 这种地址（**高位还藏着 next 步长**）；
  2. `method_list` 的 `name` 是 **SEL**（指向 `__objc_selrefs` 槽位），要**两次解引用**才是字符串，只解一次得到的就是乱码方法名。
- **修法 / 结论**：新写 `tools/objc_dump.py`：按段表走 `__objc_classlist → class_t → class_ro_t → method_list_t → {selref, types, imp}`，链式指针按"低 36 位 + preferred base `0x100000000`"还原。一次离线就把 `setCompassToAngle:force:` / `updateDisplay:` / `_updateHeadingLabels:` 的真实签名和四个表盘视图的 `-setCompassHeading:` 全拿到了，省掉好几轮上机。
- **出处**：`gpu-fix-plan.md` 第八十六章 §86.6。
- **别再犯**：能离线回答的问题不要用一次开机去换。

### K-25 SpringBoard SIGSEGV 与 launchd 循环重启

- **症状**：
  ```
  08:04:48.892  SpringBoard [7]  exited due to SIGSEGV
  08:04:53.356  SpringBoard [47] exited due to SIGSEGV
  08:04:58.178  SpringBoard [49] exited due to SIGSEGV
  08:05:04.122  SpringBoard [50] exited due to SIGSEGV
  ```
  pid 7→47→49→50→51，每次重启约 5 秒后又崩。这就是"软重启"的真身。
- **根因**：klog 里只有 `exited due to SIGSEGV`，**没有故障地址**，等于瞎猜。内核里有现成的可写 tunable 可以打开：`osfmk/kern/exception.c:144` 的 `TUNABLE_WRITEABLE(unsigned int, exception_log_max_pid, ...)`，`:814` 当 `pid <= exception_log_max_pid` 时把 `sending exception %d (0x%llx 0x%llx)` 经 `record_system_event` 打进 klog；对 `EXC_BAD_ACCESS`，第二个 code 就是**故障地址（far）**。
- **修法 / 结论**：cmdline 加 `exception_log_max_pid=200`（**TUNABLE，不用重编内核**）。上机后 `grep 'System Event'` 就能看到 `pid 7 (SpringBoard): sending exception 1 (0x2 0x<故障地址>)`；`exception 1` = `EXC_BAD_ACCESS`，`0x2` = `KERN_PROTECTION_FAILURE`。拿不到地址就别再猜。
- **出处**：`gpu-fix-plan.md` 第三十七章 §37.2–§37.4、§37.7。
- **别再犯**：没有故障地址的 SIGSEGV 不是线索；先把内核的异常日志开关打开，再复现。

### K-26 "改动没区别"的真实原因：测试跑得不够久

- **症状**：用户说"并没有什么区别"，但日志证明亮度翻了一倍多、每帧耗时 30 ms → 19 ms、回拷 26 张 → 0 张、98 个 IOSurface 直接当纹理。
- **根因**：设备跑 4 分钟后进入 SpringBoard 崩溃循环，用户根本没能用够时间去看差别；而**上一版只跑了 2 分 40 秒，在崩溃点之前就关机了**。更早的 Metal 长跑（5 分钟）里是 `backboardd` SIGSEGV —— 同一个"几分钟后必崩"的病，跨后端。
- **修法 / 结论**：这是**长期存在、被短测试掩盖**的问题，不是那一版引入的。判据要按"运行时长"对齐，而不是按"版本"比。
- **出处**：`gpu-fix-plan.md` 第三十七章 §37.1、§37.3。
- **别再犯**：两次对比的**运行时长**必须写进结论；短跑的结果不能当"没退化"的证据。

### K-27 Metal：一个半成品设备就能让 SpringBoard → launchd 循环重启

- **症状**：`metal_props on` 一开，之后启动的所有进程都拿到设备；SpringBoard 的 MPS 拿到半成品设备 → 断言 → launchd 循环重启。
- **根因**：**分级门控缺失**。文档的 step 7 原话是 `metal=1` 只给 `metal_test`、`metal=2` 除窗口服务器、`metal=3` 才给所有人；而我们的内核**只把 `metal` 当布尔**（`MiniIOMobileFramebuffer.cpp` 1489、1600 附近），一开全开。文档把这条写成 "a half-made device does not degrade, it aborts"，我们正好撞上。
- **修法 / 结论**：① 门控先行 —— `metal_props` 加进程名单（等价 `HakiosMetal.clients`），窗口服务器默认不给，先只给 `metal_drv_test` 再逐个放；② 我们的属性是运行时 `IOAcceleratorES::setProperties` 写进 registry 的，`metal_props off` **立刻对新进程生效、不用重启**（比文档的 boot-arg 一次性开强）。配套还缺：blit 命令编码器（0 处实现）、MTLFence/MTLEvent 空壳、MSAA resolve 未实现、presented/dropped 帧计数没有。
- **出处**：`Metal-对照文档-缺口清单.md` §二 P0-1/2/3/4、§三、§四。
- **别再犯**：任何"新后端"的第一次开门必须只给测试程序；别让窗口服务器当第一只小白鼠。

### K-28 门控开关的两种形态，以及一个自设的 332 B 假限制

- **症状**：① 误设一个 boot-arg 就往错误地址写寄存器；② 加一个开关就要删掉另一个开关才能塞进 cmdline。
- **根因**：
  1. **驱动默认惰性靠 boot-arg 门控**：`redwood_cpufreq_init()`（`redwood_input.c:217`，每次启动）与 `redwood_ddr_quiesce()`（`loader_return.c:427`，每次关机/panic 返回 loader）被**无条件挂进启动/关机路径**，只靠"`cpufreq`/`ddr`/`ddr_vote` 没设"让它们惰性 —— 只要有人误设一个就往错地址写（见 08 号文档 H-27）。`mi8_rproc` 同样只认 `mi8rp_step` / `mi8rp_mss` / `mi8rp_wlan`，所以 `grep -c "mi8rp\|wlfw\|QRTR"` 在 16 次归档日志上全是 0，**这套代码一次都没被执行过**。
  2. **332 B 是自设的保险值**，没有任何实现对应它：`loader.c:51` 是 `#define BOOT_LINE_LENGTH 608`，`kern_sysctl.c:2163` 的 `sysctl_sysctl_bootargs` 也是 `char buf[BOOT_LINE_LENGTH]`，用户态读 `kern.bootargs` 的缓冲是 1024。全树 grep `332` 没有实现命中。
- **修法 / 结论**：改成 `CMDLINE_MAX = 600`（留 8 字节余量）；cmdline **只写还有人读的东西** —— `metal=2` / `metal_clients=1` / `gpu_push_ms=250` 三个已经没人读，删掉（439 B → 399 B），因为每次看日志都要先排除"这版是不是还跑 Metal"，这已经让人走过一次弯路。
- **出处**：`代码审查报告.md` §二.1；`gpu-fix-plan.md` §35.2、§35.3、§48.1、§60.1。
- **关于 `fps_clamp`**：（原记录未明确）—— 本次全部输入 grep `fps_clamp` **零命中**；本项目的"门控开关"实际形态就是上面两种（驱动惰性 boot-arg / `metal` 分级 + cmdline 开关本身），没有名为 `fps_clamp` 的参数。
- **别再犯**：门控参数既要有白名单也要有"谁在读它"的清单；没人读的开关比说谎更贵。

### K-29 dtrace / 内核侧跟踪：原记录未明确

- **症状**：无。
- **根因**：本次给定输入（`D:\zh\xun\docs\` 7 份、`H:\xnu内核代码\port-judyln\` 9 份、`D:\zh\rexun\docs\` 3 份）内 **grep `dtrace` 零命中**，也没有任何"用 DTrace provider / 内核跟踪"的记录。
- **修法 / 结论**：（原记录未明确）。原记录里承担同类角色的观测手段是：cmdline 分级探针（`fb_lm=1`、`touch_probe=1`、`sensors_dbg=1`、`cam_stage=N`、`fb_dsi=1` 等）、`exception_log_max_pid` 拿故障地址、`loader_log_line` / U 盘 `klog-full.txt`。
- **出处**：本次全部输入的检索结果（无命中）。
- **别再犯**：不要把"没记录的机制"当成"已验证可用"；要在文档里显式写"未涉及"。

## 三、注入链路图（谁被注入、注入到哪、日志从哪出）

```
U 盘 FAT32 (G:)
 ├ judyln-run.efi   → payload.bin → loader.efi
 └ payload.bin（XNUP 容器：kernel / bootdisk / ramdisk / cmdline）
      ├ kernel  ── printf ──► msgbuf ──loader 定期 dump──► G:/klog-full.txt
      │              （要看日志必须改走 loader_log_line()，见 K-03）
      └ ramdisk(root.apfs，卷名 redwood) 挂 /redwood
           ├ /sbin/init (init.c)
           │    ├ mount("apfs", "/flash", …) ← iOS root，仅 init 视角（K-02）
           │    ├ /etc/inject.conf         ← 按进程名注入的名单
           │    └ sysctl kern.redwood_switch_root → exec /sbin/launchd.ios
           ├ LaunchDaemons/*.plist → 真 launchd（= /sbin/launchd.ios）
           │    ├ com.redwood.xpcstub.plist  → xpc_stub（占名，K-05/K-06/K-08）
           │    └ 垃圾 plist：RWA_PACKED16 / com.redwood.thermald（K-10）
           └ /lib/libredwood*.dylib
                ├ libredwood.dylib          → backboardd（触摸/传感器/亮度 sysctl/hook）
                ├ libredwood-sb.dylib       → SpringBoard  ※
                ├ libredwood-compass.dylib  → Compass
                └ libredwood-media.dylib    → mediaserverd（宿主已被裁掉，K-11）

日志三条出口：
 ① G:/klog-full.txt（loader 全程 dump，含注入库打的 redwood: … 行）
 ② loader-log.txt（loader 侧自身；内核跑起来后读不到内核 printf）
 ③ 屏幕（受 cmdline 里有没有 -v 控制，v_display=0/1）
```

※ `libredwood-sb.dylib` 的目标进程按库名与 `inject_sb.c`（CoreAnimation/SpringBoard 注入）推断；原记录只给出产物名与 sha（`83.5` 表里 `d74cd3ea`、未变），未描述其 hook 内容 ——（原记录未明确）。

## 四、可用 / 不可用的系统服务清单

**可用（有日志证据）**

| 服务 / 机制 | 证据 | 出处 |
|---|---|---|
| XPC stub 占名 | `xpc_stub: 5 of 5 names held` | 02-component-audit §一；gpu-fix-plan §83.1 |
| 其中明确点名的三个 | `com.apple.commcenter.xpc`、`com.apple.sleepd.sleepserver`、`com.apple.chronoservices` | gpu-fix-plan §41.1、§43.3 |
| 合成传感器服务 | `4 of 4 services made`；`2700 samples, 0 were not taken` | gpu-fix-plan §84.1、§85.4 |
| 指南针表盘驱动（注入） | `897 overrides / 900 frames`、`5 of 31 view(s)` | gpu-fix-plan §88.1、§88.7 |
| 闪光灯内核侧 | `/dev/redwood-torch`、`torch_selftest=2` 点亮、70 条 flashlight 行 | gpu-fix-plan §36.5、§83.1 |
| 亮度链路（DSI DCS 0x51） | `slider 1.000 → 65535 of 65535` | gpu-fix-plan §83.1 |
| UFS / 文件系统自检 | `=== 43 checks, 2 failed ===` 中 41 项通过 | 02-component-audit §一 |
| 启动到 SpringBoard | 0 SIGSEGV / 0 sending exception（该轮） | 02-component-audit §一 |

**不可用（缺失或裁剪）**

| 服务 / 机制 | 现象 | 出处 |
|---|---|---|
| `com.apple.audio.AudioSession` | SpringBoard 反复查，`error = 3: No such process`（一轮 22 次） | 08-audio-route §三缺口2；gpu-fix-plan §83.1 |
| `mediaserverd` / `coreaudiod` / `audiod` | 二进制与三个 plist 全不存在（被裁掉） | 08-audio-route §七；§85.1 |
| HAL 插件加载 | symlink 断链修好后仍无宿主（K-11、K-12） | 08-audio-route §三、§四 |
| `com.apple.coremedia.flashlight` | `failed lookup`，闪光灯 UI 的门 | gpu-fix-plan §38.1 |
| `com.apple.mscamerad-xpc` | 只有 service stub | gpu-fix-plan §43.1 |
| `com.apple.locationd.synchronous` | Compass 直接查一次并 `No such process` | gpu-fix-plan §83.4 |
| `com.apple.nfcd.hwmanager` / `com.apple.accountsd.accountmanager` | `failed lookup`（NFC/账户服务缺） | gpu-fix-plan §40.5 |
| `locationd` | 二进制不存在 → 指南针只能进程内注入 | §85.1、§88.2 |
| CarPlay / 原深感 / libignition | 框架不在镜像、无硬件、不做 Apple 激活 | 02-component-audit §二 |
| `IOSurfaceSharedEventAddEventListener` | `e00002c7` 未实现 | 02-component-audit §二；gpu-fix-plan §110.3 |
| 11 个 FB selector（`15/17/22/27/29/33/50/55/57/68/84`） | 走"接受 + 清零"默认分支，不崩但高级显示查询返回空 | 02-component-audit §二；gpu-fix-plan §45.4 |

**判读纪律（原记录反复强调）**

- 不能把"没报错"等同于"能用"（`02-component-audit.md` 开篇原话）。
- GPU 是否硬件：`GL_RENDERER` 必须是 `FD630`，**不要**用 `adreno: THE GPU IS NOT STARTED` 判断（`02-component-audit.md` §六）。
- `xpc_stub` 已解决唯一的紧循环洪泛源；剩余 launchd 报错属于"缺服务的正常降级"，不宜批量占名（`02-component-audit.md` §四）。
