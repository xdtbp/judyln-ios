# 第三方组件与许可证说明

本仓库是**整理稿**，把散在多处的工作目录收敛成可读的源码与文档。判断「某个文件能不能发到 GitHub」的标准只有一条：
**它是不是本项目的原创改动，或者是不是按许可证允许再分发的内容。**

逐项列在下面。凡是「不在仓库内」的，都写明了原因与替代获取方式。

---

## 一、本仓库自己的许可

| 范围 | 许可 | 文件 |
|---|---|---|
| 本项目原创的脚本、文档、驱动适配代码 | **MIT** | [`LICENSE`](LICENSE) |
| `kernel/`（对 XNU 的改动与新增文件） | **APSL 2.0**（XNU 的衍生作品） | 见下文第二节 |

---

## 二、内核：`kernel/`

- **性质**：XNU（`xnu-8796.121.2`）的衍生作品。
- **包含**：只包含本项目的**改动**——`kernel/redwood.patch`（对 Apple 文件的修改）与 `kernel/files/`（新增文件，按它们在 XNU 树里的路径摆放）。
- **不包含**：完整 XNU 源码树（约 506 MB）。它按 **Apple Public Source License (APSL) 2.0** 发布，请从 Apple 官方获取：`apple-oss-distributions/xnu`，tag `xnu-8796.121.2`。
- **用法**：`kernel/apply.sh` 会拉取该 tag、应用补丁、拷贝新增文件。改动的许可证跟随 XNU（APSL 2.0）。

`kernel/UPSTREAM-README.md` 是上游工程（UniXNU / hakios 系列）的原始 README，说明了整个 `redwood` 内核层的构成。

---

## 三、图形栈

### 3.1 Mesa / freedreno / Turnip

| 组件 | 许可 | 在本仓库中的形态 |
|---|---|---|
| Mesa（`freedreno` Gallium、`ir3`、`osmesa`） | **MIT** | 只含**补丁**：`gpu/gles/mesa-patches/*.patch` |
| Mesa 的 `air` 编译器后端（路线 A 新增的 `src/compiler/air`） | **MIT** | 含**完整源码**：`gpu/metal-air/mesa-air/`（本项目对该后端做了大量原创改动，故一并保留） |
| Turnip（Vulkan 驱动） | **MIT** | 只含**补丁**：`gpu/metal-m2v/patches/turnip-darwin*.patch` |

Mesa 完整源码树不在仓库内。取用方式：拿到 Mesa 25.0.7（或对应版本），按 `gpu/gles/mesa-patches/` 里的补丁顺序打上。

### 3.2 metal2vulkan（`m2v`）

- **许可**：**双许可 GPL-3.0 / LGPL-3.0**（按上游 `LICENSE` 声明，使用者任选其一）。
- **在本仓库中的形态**：**只含本项目的移植改动**（`gpu/metal-m2v/patches/metal2vulkan-hakios.patch`、`ios16-compat.h`、`mk-m2v.sh`）与前端/探针源码。
- **不 vendoring**：上游完整源码**不在仓库内**。原因有两层：一是体积（含构建产物约 3.4 GB），二是许可证隔离——GPL 代码混进 MIT 仓库会让整仓的许可语义变复杂。

> ⚠️ **如果你要再分发整仓**：注意 `gpu/metal-m2v/` 的**补丁**是对 GPL/LGPL 代码的修改。按 GPL 的传染性，**修改本身**需要以 GPL 兼容的条款提供。仓库里把它单独放在一个子目录，就是为了让许可证边界清楚。若要严格隔离，可以把这个子目录整体换成一个 submodule。

### 3.3 AdrenoMetal

- **许可**：**MIT**（`Copyright (c) 2026 NativeMetal contributors`，来自 UniXNU 生态）。
- **在本仓库中的形态**：**不在仓库内**。`gpu/metal-m2v/src/judyln_metal_ca.mm` 的文件头说明了它是什么、以及在链路里的位置（`NativeBridgeMetalFrontend.mm`，4,939 行）。适配补丁在 `gpu/metal-m2v/patches/adrenometal-ios16.patch`。
- **理由**：这是可复用的上游库，vendoring 会让仓库变成上游的镜像。取用方式见补丁与 `build/build-m2v.sh`。

### 3.4 Apple 侧内容

**不在仓库内**：

| 内容 | 为什么 |
|---|---|
| `QuartzCore.framework/default.metallib` 等 Apple 着色器产物（`ca-share/`，13 MB） | Apple 专有二进制 |
| `iPhoneOS16.5.sdk`、Theos SDK | Apple 专有 |
| iOS 16.5 系统镜像 / `.ipsw` / `system.apfs` / `bootdisk.apfs` / `ramdisk` | Apple 专有 |
| `libOSMesa.8.dylib`、`libredwoodair.dylib`、`libredwoodmetal.dylib`、`RedwoodMetal.bundle` 等**编译产物** | 衍生自上述，且属二进制 |

---

## 四、固件与设备侧内容

**不在仓库内**：

| 内容 | 为什么 | 原位置 |
|---|---|---|
| `payload.bin` 与全部 payload 快照（约 472 MB） | 内含 Apple 系统镜像片段 | `D:\zh\rexun\out\`、`H:\xxnnuu\out\` |
| U 盘固件集（约 352 MB） | 同上 | `D:\zh\rexun\firmware\` |
| Adreno / GMU / ZAP / WiFi / ADSP 固件 dump | Qualcomm 专有 | `H:\Hackios\device\fw-*`、`firmware/` |
| `abl`（bootloader）、`dts` 提取物、`platform-tools`（adb/fastboot） | 第三方/Google，且体积大 | `H:\Hackios\device\`、`tools\platform-tools\` |
| iOS 16.5 提取物（`起步文件\ios165-artifacts`） | Apple 专有 | `H:\Hackios\起步文件\` |
| Metal 路线归档（约 190 MB，含 5 个 payload 与三个二进制库） | 二进制 | `H:\xxnnuu\归档_metalapi\` |
| `metal2vulkan` 上游全量 + 构建产物（约 3.4 GB） | 体积 + 许可证隔离 | WSL `/root/judyln-work/m2v/metal2vulkan` |
| `xnu-deps/`（约 589 MB，Apple SDK 架构库与依赖源码） | Apple 专有 | `v1.0/source/xnu-deps/` |

这些内容在文档里被引用（sha、大小、章节），**但文件本身不在仓库里**。文档中出现的 sha256 前缀可以直接用来校验你本机的副本。

---

## 五、工具链

| 组件 | 许可 | 说明 |
|---|---|---|
| EDK2（`port-judyln/drivers/` 依赖） | BSD-2-Clause-Patent | 只含本项目新增的 DXE 驱动源码，不含 EDK2 本体 |
| Theos | MIT | 不包含；需自行安装（提供 `ld64`、`iPhoneOS16.5.sdk`） |
| cctools / `ld64` | APSL | 随 Theos 提供 |
| Rust 工具链、`clang`、`lld` | Apache-2.0 / MIT / LLVM | 不包含；由系统安装 |

---

## 六、一句话总结

**仓库里只有「人写的东西」**：源码、补丁、脚本、文档。
**凡是「机器产出的」或「别人的二进制」都不在里面** —— 那既是许可证问题，也是 40 GB 和 2 MB 的区别。
