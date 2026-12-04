## @file
#  最小平台描述：只编 judyln SD 卡相关的那三个 AArch64 PE 模块。
#
#  为什么不用 Renegade 的整包 DSC：我们只需要三个 .efi，整包编还要 xbl/abl 那套
#  工具链和几 GB 中间产物。这三个模块对固件的唯一要求就是 EDK2 的启动服务 ABI，
#  跟具体平台无关，所以可以单独编、再注入到现有 boot.img 的固件卷里。
#
#  用法：
#    cd edk2 && source edksetup.sh
#    build -p JudylnSd/JudylnSd.dsc -a AARCH64 -t GCC5 -b RELEASE
#
#  产物：
#    Build/JudylnSd/RELEASE_GCC5/AARCH64/MmcDxe.efi
#    Build/JudylnSd/RELEASE_GCC5/AARCH64/SdhciMmcDxe.efi
#    Build/JudylnSd/RELEASE_GCC5/AARCH64/SdProbe.efi
##

[Defines]
  PLATFORM_NAME           = JudylnSd
  PLATFORM_GUID           = 8c1f0e42-5a3b-4d61-9f2e-0b7c4a1d6e55
  PLATFORM_VERSION        = 0.1
  DSC_SPECIFICATION       = 0x00010005
  OUTPUT_DIRECTORY        = Build/JudylnSd
  SUPPORTED_ARCHITECTURES = AARCH64
  BUILD_TARGETS           = RELEASE|DEBUG
  SKUID_IDENTIFIER        = DEFAULT

[Packages]
  MdePkg/MdePkg.dec
  MdeModulePkg/MdeModulePkg.dec
  EmbeddedPkg/EmbeddedPkg.dec
  ArmPkg/ArmPkg.dec

#
# 1) 固件里不能用浮点/SIMD 寄存器（中断上下文没有保存它们），AArch64 一律关掉。
# 2) Ubuntu 的 gcc 默认开 -fstack-protector-strong 且默认 PIE，而 EDK2 不链接 libssp、
#    也不按 PIE 布局，必须显式关掉，否则链接阶段会报 __stack_chk_guard 未定义。
#
[BuildOptions]
  GCC:*_*_AARCH64_CC_FLAGS = -mgeneral-regs-only -fno-stack-protector -fno-pie
  GCC:*_*_AARCH64_DLINK_FLAGS = -no-pie

[LibraryClasses]
  #
  # gcc 会把结构体拷贝/清零优化成 memcpy/memset 调用，而 EDK2 不链接 C 运行库。
  # ArmPkg 的这个库就是补这几个符号的（Renegade 的平台 DSC 也是这么干的）。
  #
  NULL|ArmPkg/Library/CompilerIntrinsicsLib/CompilerIntrinsicsLib.inf
  BaseLib|MdePkg/Library/BaseLib/BaseLib.inf
  BaseMemoryLib|MdePkg/Library/BaseMemoryLib/BaseMemoryLib.inf
  CacheMaintenanceLib|MdePkg/Library/BaseCacheMaintenanceLib/BaseCacheMaintenanceLib.inf
  CpuLib|MdePkg/Library/BaseCpuLib/BaseCpuLib.inf
  RegisterFilterLib|MdePkg/Library/RegisterFilterLibNull/RegisterFilterLibNull.inf
  SynchronizationLib|MdePkg/Library/BaseSynchronizationLib/BaseSynchronizationLib.inf
  DebugLib|MdePkg/Library/BaseDebugLibNull/BaseDebugLibNull.inf
  DebugPrintErrorLevelLib|MdePkg/Library/BaseDebugPrintErrorLevelLib/BaseDebugPrintErrorLevelLib.inf
  DevicePathLib|MdePkg/Library/UefiDevicePathLib/UefiDevicePathLib.inf
  DxeServicesTableLib|MdePkg/Library/DxeServicesTableLib/DxeServicesTableLib.inf
  HobLib|MdePkg/Library/DxeHobLib/DxeHobLib.inf
  IoLib|MdePkg/Library/BaseIoLibIntrinsic/BaseIoLibIntrinsic.inf
  MemoryAllocationLib|MdePkg/Library/UefiMemoryAllocationLib/UefiMemoryAllocationLib.inf
  PcdLib|MdePkg/Library/BasePcdLibNull/BasePcdLibNull.inf
  PerformanceLib|MdePkg/Library/BasePerformanceLibNull/BasePerformanceLibNull.inf
  PrintLib|MdePkg/Library/BasePrintLib/BasePrintLib.inf
  ReportStatusCodeLib|MdePkg/Library/BaseReportStatusCodeLibNull/BaseReportStatusCodeLibNull.inf
  TimerLib|MdePkg/Library/BaseTimerLibNullTemplate/BaseTimerLibNullTemplate.inf
  UefiApplicationEntryPoint|MdePkg/Library/UefiApplicationEntryPoint/UefiApplicationEntryPoint.inf
  UefiBootServicesTableLib|MdePkg/Library/UefiBootServicesTableLib/UefiBootServicesTableLib.inf
  UefiDriverEntryPoint|MdePkg/Library/UefiDriverEntryPoint/UefiDriverEntryPoint.inf
  UefiLib|MdePkg/Library/UefiLib/UefiLib.inf
  UefiRuntimeServicesTableLib|MdePkg/Library/UefiRuntimeServicesTableLib/UefiRuntimeServicesTableLib.inf

[Components]
  #
  # 消费者：SD/MMC 协议栈。原厂固件的固件卷里没有它，所以必须一起编、一起注入。
  #
  EmbeddedPkg/Universal/MmcDxe/MmcDxe.inf

  #
  # 生产者：SDHCI 主机控制器驱动（judyln SDCC2）
  #
  JudylnSd/Driver/SdhciMmcDxe/SdhciMmcDxe.inf

  #
  # 自检工具：Shell 里单独跑，用来定位"卡在哪一步"
  #
  JudylnSd/Driver/SdhciMmcDxe/SdProbe.inf
  JudylnSd/Driver/SdhciMmcDxe/JudylnHello.inf
  JudylnSd/Driver/SdhciMmcDxe/SdProbeDxe.inf

  #
  # 零交互诊断落盘：ReadyToBoot 时把 memmap.txt 写到 U 盘
  #
  JudylnSd/Driver/AutoDumpDxe/AutoDumpDxe.inf

  #
  # 从 U 盘直接运行的探测程序（改名 judyln-run.efi 放 U 盘根目录即可）
  #
  JudylnSd/Driver/JudylnProbe/JudylnProbe.inf

  #
  # XNU 启动链的 staging：把 payload.bin 搬到 0xF0000000 再起 loader.efi
  #
  JudylnSd/Driver/JudylnStage/JudylnStage.inf
