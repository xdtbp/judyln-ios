# 架构与关键事实

## 一、三个程序

1. **UEFI loader**（`xnuloader/`）：从 U 盘读 XNUP `payload.bin`，解出
   `kernel` / `bootdisk` / `ramdisk` / `cmdline`，启动内核，并在运行时
   监视内核日志环、写 U 盘日志。
2. **XNU 内核**（`xnu-src/xnu-8796.121.2` + `xnu/files/`）：自写驱动在
   `bsd/dev/` 与 `iokit/Kernel/`，通过 `conf/files` 与 `PE_parse_boot_argn` 门控。
3. **用户态**（`userland/`）：`init`、`libredwood*.dylib` 注入库、
   `eagl.c`（GLES）、`inject*.c`（SpringBoard / backboardd 注入）、launchd plist。

外加 **Mesa freedreno**（`xnu-deps/build/mesa/mesa-25.0.7`）提供 GLES → ir3 → Adreno。

## 二、显示链路（最容易被误判的部分）

| 项 | 值 |
|---|---|
| 物理面板 | **1440×3120**，DSC + cmd mode LCD，LGE 侧 `panel0-backlight` |
| DPU | 4.0，MDSS `0x0ae00000`；CTL0 `+0x2000`（FLUSH `+0x18`）；SSPP0(VIG0) `+0x5000`（QSEED3 `+0xa00`）；第二管道 `+0x7000` |
| 渲染分辨率 | `fbscale=2` → **750×1624**（`fWidth=375*N, fHeight=812*N`），stride `(fWidth*4+255)&~255` = 3072 |
| 输出 | **永远是 1440×3120**，DPU 硬件拉伸；降的是渲染分辨率，代价是画面变软 |
| 三缓冲 | `fb_native=1`，splash 区 `0x9d400000` 起，3 × 4,997,120 B |
| 双管道 | `splitSetup()`：`srcW=fWidth, srcH=fHeight, outW=fRealPanelWidth/2`；窗口宽 `srcW/2+1` |
| 接缝 | `seam 0.024 源像素`；若屏幕竖条明显 > 1 px，接缝假设即被证伪 |
| 未解 | 双管道无法同步是历史「左右错位」花屏根源；单管道受限于 LM0 mixer 宽 720，`fb_lm=1` 是只读探针 |

## 三、渲染后端

- 当前：**GLES + Mesa freedreno + sysmem**（`gl=1`，`glenv=FD_MESA_DEBUG=sysmem`）。
- `GL_RENDERER = FD630` 表示硬件渲染；
  `adreno: THE GPU IS NOT STARTED` 那条是 self-start 路径的提示，**不是**渲染器判据。
- GMEM 强切已验证失败（透明通道坏 + 32→16.5 fps），已回退。
- `ir3` 是 GLES 与 AIR 共用的后端；`ir3-round-default.patch` 是正确性修复，不是性能修复。

## 四、日志

内核日志环 = 256 KB 固定头 + 1 MB 环。loader 每 2 s 把新增字节
**追加**到 `klog-full.txt`（全程不截断）；`klog.txt` 仍是全量覆盖的环快照。
详见 `06-debug-guide.md`。

## 五、cmdline（当前 350 B / 上限 608 B）

```
metal_profile=1 debug=0x14e ufs=2 root_apfs=ufs_system_a
small_cores_after=0 bootcpu=4 sw49410=1 gpu=1 mi8gpu_gmuclk=1
mi8gpu_zap_keep=1 buttons=1 battery=1 mi8rp_step=1 haptic=3 torch=3
switcher_wallpaper=1 gl=1 cpus=6 glblit=1 gpu_push_ms=250 glcensus=1
glenv=FD_MESA_DEBUG=sysmem touch_lat=1 fb_flip=1 fb_native=1 fbscale=2
sensors=2 sensors_dbg=1
```

注意：`fb_threads=6` **不在** cmdline（内核默认 3）；
`ui_lite=1` / `wallpaper_freeze=1` 我们的 `inject_sb.c` 未实现。

## 六、已知边界

- 不含 Apple 专有文件、固件、密钥；不做激活与 Apple 服务。
- Metal 路线已归档（`v1.0/host/归档_metalapi/`），未解「半个三角形」。
- 官方 100–104 fps 是 POCO X5 Pro / Metal 的实测，不是本机目标。
