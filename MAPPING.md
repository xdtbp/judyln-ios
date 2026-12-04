# 来源与取舍：五个工作目录 → 本仓库

> 这份文件回答「东西是哪来的、为什么放这儿、为什么有些没放」。
> 本仓库不是从零写的，是把散在五处（其中一处 40 GB 级）的工作目录收敛成一份能读能发的东西。
> **每一次「没搬」都写了理由**，因为这些理由本身也是踩坑记录的一部分（许可证、体积、二进制）。

---

## 一、五个来源

| 来源 | 体积 | 是什么 | 时间口径 |
|---|---|---|---|
| `D:\zh\xun` | 0.9 MB | `judyln-xnu` 仓库的**整理版**（单提交，无一次性脚本） | 2026-11-04 |
| `D:\zh\xun - 副本` | 1.5 MB | 同一仓库的**更早快照**，但**多了 `scripts/` 285 个一次性脚本** | 2026-11-04 |
| `D:\zh\rexun` | 5.0 GB | 工作版本：统一后的目录结构 + `v1.0/` 全量快照（含 WSL 源码树） | 2026-11-06 ～ 11-07 |
| `H:\xxnnuu` | 6.9 GB | 主机工作目录：payload 产物、日志、工具、`归档_metalapi/` | 11-04 ～ 11-13 |
| `H:\Hackios` | 12.0 GB | 固件 dump、iOS 提取物、platform-tools、板级设备树片段 | 10 月 ～ 11 月 |

**另有一处不在名单内但必须交代**：WSL 发行版 `Hackios` 里的 `/root/judyln-work/`（最新那条 Metal 路线的源码）。它的**原创部分已被搬进** `gpu/metal-m2v/`，因为「最新代码里用了 Metal API」指的是它，不搬这份，「图像驱动」这一章就缺最新的一半。**这一点在下面第三节单独列出，请留意。**

---

## 二、逐目录映射

### 2.1 `kernel/` ← `D:\zh\rexun\v1.0\source\xnu\`

| 来源 | 去向 | 说明 |
|---|---|---|
| `xnu\files\`（104 个文件） | `kernel/files/` | 按它们在 XNU 树里的原始路径摆放，直接可覆盖 |
| `xnu\redwood.patch`（122 KB） | `kernel/redwood.patch` | 对 Apple 文件的修改 |
| `xnu\apply.sh` / `export.sh` | `kernel/` | 应用/反向导出 |
| `xnu\README.md` | `kernel/UPSTREAM-README.md` | 上游工程的原始说明（含「两个陷阱」那节） |

**没搬**：`xnu-src/xnu-8796.121.2`（506 MB，Apple 的 XNU 本体，APSL 2.0，应从 Apple 官方取）。

> ⚠️ **这是 11-06 的快照。** 路线 B 的内核改动（GPU 隔离重构、`GMEM_BASE=0x100000`、userptr）**不在里面**，只以 `gpu/metal-m2v/patches/` 的补丁与 `mi8_adreno.c.orig` 基线形式存在。要用最新内核请从 WSL 树取。

### 2.2 `loader/` ← `v1.0/source/xnuloader/`

搬了 `loader.c`（0.2 MB）、`efi.h`、`identity.h`、`build.sh`、`mkidentity.py`、`mkpayload.py`。
**没搬** `loader.efi` / `loader.obj`（二进制产物）。

### 2.3 `userland/` ← `v1.0/source/userland/`

| 来源 | 去向 |
|---|---|
| `src\*`（去掉 `.before-*` 与 GPU 专属文件） | `userland/src/`（67 个文件） |
| `libmini\` | `userland/libmini/` |
| `build.sh`、`rc.*`（全部）、`*.plist`、`*.py` | `userland/` |
| `root\etc\motd`、`root\LaunchDaemons\*.plist` | `userland/root/` |

**没搬**：
- `src\*.before-*`（18 个近重复备份，约 5 MB）——它们是同一次迭代的历史快照，`git` 历史能替代；关键结论都已写进踩坑记录。
- `obj\`（34 MB 构建产物）、`var\`、`root.apfs`（4 MB 镜像）、`root\bin\*` 与 `root\sbin\init`（iOS 形态的可执行文件）。
- GPU 专属文件（`eagl.c` / `redwood_gl.h` / `gl_osmesa.c` / `gl_test.c` / `eagl_slots.txt`）**移到 `gpu/gles/userland/`**，避免两处各一份。

### 2.4 `gpu/gles/` ← 三处凑出来

| 来源 | 去向 |
|---|---|
| `v1.0/source/userland/src/{eagl.c, redwood_gl.h, gl_osmesa.c, gl_test.c, eagl_slots.txt, drawable_test.c}` | `gpu/gles/userland/` |
| `v1.0/source/tools/mesa/redwood-drm/`（`redwood_drm.c` 253 行 + `xf86drm.h`） | `gpu/gles/drm-shim/` |
| `v1.0/source/tools/mesa/*.patch` 中非 `air*` 的 6 个（`freedreno-darwin`、`freedreno-bgra-linear`、`osmesa-es-profile`、`ir3-*` 三个） | `gpu/gles/mesa-patches/` |

**Mesa 完整源码树不在仓库内**（太大且是上游），只保留补丁。

### 2.5 `gpu/metal-air/` ← `H:\xxnnuu\归档_metalapi\`

| 来源 | 去向 |
|---|---|
| `归档_metalapi\源码\kernel\*`（3 个 Metal 版内核文件） | `gpu/metal-air/kernel/` |
| `归档_metalapi\源码\mesa-air\*`（去掉三个 `.before-*`） | `gpu/metal-air/mesa-air/`（17 个文件） |
| `归档_metalapi\源码\userland\*` | `gpu/metal-air/userland/` |
| `归档_metalapi\补丁\*.py`（26 个） | `gpu/metal-air/patches/` |
| `v1.0/source/tools/mesa/air*.patch` | `gpu/metal-air/mesa-patches/` |

**没搬**：同目录下的 `payload/`（5 × 30 MB）、`二进制/lib/`（3 个 dylib）、`ca-share/`（13 MB Apple 着色器产物）、`日志/`（4.7 MB klog）。理由见 `NOTICE.md`。
**搬走了**：`归档_metalapi\README.md` 与它那一版 `gpu-fix-plan.md`（33 章）→ `docs/历史文献/metal-api-archive/`。

### 2.6 `gpu/metal-m2v/` ← **WSL `/root/judyln-work/`**（不在五处名单内）

| 来源 | 去向 | 为什么搬 |
|---|---|---|
| `judyln_metal_ca.mm`（309 行）、`m2v_ca_probe.mm`、`Info.plist` | `src/` | 路线 B 的 CA 插件本体 |
| `judyln_metal.m`（8,656 行） | `src/` | 直发 PM4 那一支的接口层，Metal 契约的实测清单位于文件头 |
| `vk_probe.c`、`vk_submit.c`、`m2v/m2v_test.m` | `src/` | 三个探针 |
| `turnip-darwin*.patch`、`xf86drm-hakios.h`、`m2v-patches/*`、`mi8_adreno.c.orig` | `patches/` | Turnip 移植、libdrm 扩展、内核改动前基线 |
| `build-m2v.sh`、`cross-judyln.ini`、`m2v/bridge/Cargo.{toml,lock}` | `build/` | 交叉编译入口 |
| `rc.jobs.*`（7 个） | `rc.jobs/` | 注入 job 描述的演进快照 |

**没搬**：`m2v/metal2vulkan/`（1.8 GB，上游 Rust 项目，GPL/LGPL 双许可）、`m2v/AdrenoMetal/`（1.7 MB，上游 MIT 库）、`m2v/target/`（1.3 GB 构建产物）、`m2v/out/`（279 MB）、`metal-ca/RedwoodMetal`（21 MB bundle）、`m2v/*.tar.gz`（上游源码包）。

**取舍理由**：上游第三方库不 vendoring（体积 + 许可证隔离）；本项目的原创部分（约 780 KB）全部保留，足够复现与阅读。

### 2.7 `port-judyln/` ← `D:\zh\xun - 副本\judyln-port\`（68 个文件）

**从「副本」而不是「xun」取**：副本的 `build/` 多了 19 个 `patch-*.py`（loader / register 的精确补丁），而两边的其余文件内容一致（只有 README.md 不同，`xun` 的那份更新 —— 但 `judyln-port/README.md` 两者相同）。

**新增**：`port-judyln/dts/` ← `H:\Hackios\device\dts\`（6 个 `.dtsi`，GPL-2.0，Qualcomm/Linux Foundation 版权头原样保留，见 `NOTICE.md`）。

### 2.8 `tools/` ← 三处合并，**按文件名去重，以 rexun 的版本为准**

| 来源 | 数量 | 说明 |
|---|---|---|
| `v1.0/source/tools/`（除 `mesa/`） | 约 40 | 上游工程工具：`apfs/`、`android/`、`qmi-test/`、`wpa-test/`、`air/`、`metal/` 与一批 `.sh`/`.py` |
| `D:\zh\rexun\tools\` | 18 + `archive/` | **整理后的唯一权威版本**：路径不再写死 `H:/xxnnuu`，支持 `REXUN_*` 环境变量 |
| `H:\xxnnuu\tools\` | 约 65 | 只补 rexun 没有的（Metal 时代的 `metal_test.m`、`metal_watch.c`、`build_*.sh`、`ca_log.py`、`patch_*` 独有项等） |

> ⚠️ **同名不同版本的问题**：`clean_usb.py`、`pack_payload.py` 在三处都有。这里**以 rexun 的为准**，但 `clean_usb.py` 里仍写死 `G:/` 与 `H:/xxnnuu/out`（`pack_payload.py` 已改成 `REXUN_*` 可覆盖）。用之前请自己改路径。

### 2.9 `scripts/` ← 三处

| 来源 | 去向 |
|---|---|
| `D:\zh\rexun\scripts\`（`build.sh`、`verify.sh` 等 5 个） | `scripts/`（统一入口） |
| `v1.0/source/{xnu-build.sh, xnu-env.sh, mkxnuimg.py, xl}` + `common/` | `scripts/` |
| `D:\zh\xun - 副本\scripts\`（**285 个一次性脚本**） | `scripts/history/` |

`scripts/history/` 是**开发过程的真实记录**：`patch_*.py` 做精确字符串替换（每处都带 `assert`，不匹配立即失败）、`pack_*.py` 按 XNUP 格式重打 payload、`probe_*.sh` 是真机一次性探针。**它们比任何总结都更接近当时的思考过程**，所以整批保留，没有筛。

> 注意：这些脚本里的路径是**脱敏后的占位路径**（形如 `C:/Users/user/WorkBuddy/<project>`），实际使用前要替换。

### 2.10 `docs/历史文献/` ← 原文归档，**一个字没改**

| 文件 | 来源 |
|---|---|
| `gpu-fix-plan.md`（787,798 B / 140 章） | `H:\xxnnuu\docs\` |
| `metal-migration-plan.md` | `H:\xxnnuu\docs\` |
| `m2v-turnip-plan.md` | `H:\xxnnuu\docs\` |
| `metal-api-archive/README.md` | `H:\xxnnuu\归档_metalapi\README.md` |
| `metal-api-archive/gpu-fix-plan-metal-era.md`（187,668 B / 33 章） | 归档里的那一版 |
| `metal-api-archive/metal-migration-plan.md` | 归档里的那一版 |
| `gles-baseline/` 7 份 | `D:\zh\xun\docs\` |
| `docs-2026-11/` 10 份 | `D:\zh\rexun\docs\` |

**没搬**：`docs/site/`（21 个文件 1.7 MB）—— 是**官方文档与参考实现**的存档（`official_HakiosMetalCA.m` 408 KB、`official_inject.c`、`official_air.md`、`reference_metal*.html` 等），属第三方版权，且与正文重复。正文凡引用它们的地方都已写明来源。

---

## 三、明确不在仓库里的东西（含理由）

| 内容 | 体积 | 理由 |
|---|---|---|
| `v1.0/source/xnu-src/`（完整 XNU 树） | 506 MB | APSL，从 Apple 官方取 |
| `v1.0/source/xnu-deps/` | 589 MB | Apple SDK 架构库与依赖源码 |
| `D:\zh\rexun\out\` + `firmware\v1.0\firmware\` | 472 + 353 MB | payload / U 盘固件，含 Apple 系统镜像片段 |
| `H:\xxnnuu\out\` | ~1.5 GB | 全部 payload 快照 |
| `H:\xxnnuu\归档_metalapi\` | 190 MB | payload + 三个 dylib + Apple 着色器产物 |
| `H:\Hackios\` 其余 | ~12 GB | 固件 dump、`.img` 测试镜像、iOS 提取物、`platform-tools`、上游源码 zip |
| WSL `/root/judyln-work/m2v/{metal2vulkan,target,out,AdrenoMetal}` | ~3.4 GB | 上游第三方 + 构建产物 |
| `v1.0/host/`（2.9 GB） | 2.9 GB | 历史 payload 与日志归档 |

**判断标准只有一条**：仓库里只留「人写的东西」。机器产出的、别人的二进制、Apple/Qualcomm 的专有内容，一律不进。文档里需要引用它们时，**写 sha 与大小**，不写文件。

---

## 四、如果你要自己重建

1. **内核**：`kernel/apply.sh` → `./xnu-build.sh -j8 -k`（`-k` 必需，见 `docs/踩坑记录/01-工具链与构建.md`）。
2. **用户态**：`userland/build.sh`，先 `source xnu-env.sh`（否则 `xnu-clang: command not found`）。
3. **Mesa**：拿 Mesa 25.0.7 + `gpu/gles/mesa-patches/` 的补丁；路线 A 另需 `gpu/metal-air/mesa-air/` 整套放进 `src/compiler/air`。
4. **路线 B**：拿 `metal2vulkan` + `AdrenoMetal` 上游，打 `gpu/metal-m2v/patches/` 的补丁，用 `build/build-m2v.sh`。
5. **payload**：`tools/pack_payload.py`（默认只预演，`--apply` 才写），写盘后 `tools/clean_usb.py --apply`。
6. **验证**：`scripts/verify.sh`（离线静态检查，不编译、不上机）。

---

## 五、一句话

**整理的目标不是「把 26 GB 拷过来」，是让下一个人不用再读 26 GB 才能开始。**
所以：源码保原创、文档保全文（`历史文献/`）、结论另做一层索引（`docs/踩坑记录/`）、二进制全部留在外面并记下 sha。
