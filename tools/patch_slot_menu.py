# -*- coding: utf-8 -*-
"""
Patch JudylnStage.c for chapter 124:

  1. a third menu item "OTHER SLOT" that boots the firmware's own SwitchSlotsApp
     (slotsw.efi on the USB stick) instead of writing GPT attributes ourselves;
  2. a one-shot "passthrough" mode, so the reboot after a slot switch is not
     pulled back into this menu by the still-plugged USB stick;
  3. an unambiguous selection indicator (bright solid bar + dark text +
     the word SELECTED), replacing the old bright-text/dim-text distinction;
  4. closing the USB volume handle before entering the charge screen, which is
     what made unplugging the stick freeze the firmware (periodic charge.log
     writes held a FAT volume that disappeared).

Run inside WSL: python3 /mnt/h/xxnnuu/tools/patch_slot_menu.py
"""

import io

P = '/root/edk2/JudylnSd/Driver/JudylnStage/JudylnStage.c'
s = io.open(P, encoding='utf-8').read()


def rep(old, new):
    global s
    assert old in s, 'MISSING:\n' + old[:200]
    assert s.count(old) == 1, 'NOT UNIQUE (%d):\n%s' % (s.count(old), old[:200])
    s = s.replace(old, new, 1)


# ---- 1. the file header: four modes, not two -------------------------------
rep(r'''  两种模式（第一二二章）：

    ios     XNU + iOS 用户态。和以前完全一样：payload.bin -> 0xF0000000 -> loader.efi。
    charge  只充电。不进 XNU，停在固件里 —— 高通的充电驱动（QcomChargerDxeLA）还活着，电流上限、
            JEITA、快充协商都归它；XNU 那条路只读一份缓存（bsd/dev/redwood_battery.c 开头自己写着）。
''',
r'''  四种模式（第一二二、一二四章）：

    ios     XNU + iOS 用户态。和以前完全一样：payload.bin -> 0xF0000000 -> loader.efi。
    charge  只充电。不进 XNU，停在固件里 —— 高通的充电驱动（QcomChargerDxeLA）还活着，电流上限、
            JEITA、快充协商都归它；XNU 那条路只读一份缓存（bsd/dev/redwood_battery.c 开头自己写着）。
    slot    切到另一个 A/B 槽位（原厂 Android，有完整的 QC 快充）。不自己写 GPT：启动 U 盘上的
            slotsw.efi —— 与手机固件同源的 SwitchSlotsApp，它改 GPT 分区属性 + UFS Boot LUN 后温重启。
    passthrough  只放行一次：什么都不画，直接返回，让固件按 boot.default="continue" 启动 Android。
            切槽位前由本程序写入，放行时立刻写回 ios，所以 B 槽起不来也不会丢掉菜单。
''')

# ---- 2. constants ----------------------------------------------------------
rep(r'''#define MODE_FILE     L"boot.mode"
#define MENU_SECONDS  6
''',
r'''#define MODE_FILE     L"boot.mode"
#define SLOT_EFI      L"slotsw.efi"
#define MENU_SECONDS  8

#define MODE_IOS          0
#define MODE_CHARGE       1
#define MODE_SLOT         2
#define MODE_PASSTHROUGH  3
''')

# ---- 3. ReadModeFile: two new spellings ------------------------------------
rep(r'''  if (AsciiStrnCmp (Buf, "charge", 6) == 0) { return 1; }
  if (AsciiStrnCmp (Buf, "2", 1) == 0)      { return 1; }
  if (AsciiStrnCmp (Buf, "ios", 3) == 0)    { return 0; }
  if (AsciiStrnCmp (Buf, "1", 1) == 0)      { return 0; }
  return -1;
''',
r'''  if (AsciiStrnCmp (Buf, "passthrough", 11) == 0) { return MODE_PASSTHROUGH; }
  if (AsciiStrnCmp (Buf, "charge", 6) == 0)       { return MODE_CHARGE; }
  if (AsciiStrnCmp (Buf, "2", 1) == 0)           { return MODE_CHARGE; }
  if (AsciiStrnCmp (Buf, "slot", 4) == 0)        { return MODE_SLOT; }
  if (AsciiStrnCmp (Buf, "3", 1) == 0)           { return MODE_SLOT; }
  if (AsciiStrnCmp (Buf, "ios", 3) == 0)         { return MODE_IOS; }
  if (AsciiStrnCmp (Buf, "1", 1) == 0)           { return MODE_IOS; }
  return -1;
''')

# ---- 4. three helpers before the menu -------------------------------------
marker = r'''/** 六秒菜单：大字；按键可用就按，否则按 boot.mode / 默认。 */'''
helpers = r'''/* 覆盖写 boot.mode。先删再建：CREATE 打开一个已存在的文件不会截断，而 "passthrough" 比 "ios"
 * 长，直接覆盖会留下 "...ugh" 这样的尾巴。切槽位前必须写成 passthrough，否则重启后 U 盘又会把
 * 自己拉回菜单，永远进不了另一个槽位的 Android。 */
STATIC
EFI_STATUS
WriteModeFile (
  IN EFI_FILE_PROTOCOL  *Root,
  IN CONST CHAR8        *Text
  )
{
  EFI_FILE_PROTOCOL *Old = NULL;
  EFI_FILE_PROTOCOL *File = NULL;
  EFI_STATUS         Status;
  UINTN              Len;

  if (!EFI_ERROR (Root->Open (Root, &Old, MODE_FILE,
          EFI_FILE_MODE_READ | EFI_FILE_MODE_WRITE, 0)) && (Old != NULL)) {
    Old->Delete (Old);                  /* Delete 会关掉这个句柄 */
  }
  Status = Root->Open (Root, &File, MODE_FILE,
      EFI_FILE_MODE_READ | EFI_FILE_MODE_WRITE | EFI_FILE_MODE_CREATE, 0);
  if (EFI_ERROR (Status) || (File == NULL)) {
    return EFI_NOT_FOUND;
  }
  Len    = AsciiStrLen (Text);
  Status = File->Write (File, &Len, (VOID *)Text);
  if (!EFI_ERROR (Status)) {
    File->Flush (File);
  }
  File->Close (File);
  return Status;
}

/* 选中项不再靠"字更亮"表示 —— 那条路分不清到底是亮的是选中、还是暗的是选中（第一二四章）。
 * 现在选中项是一整条亮色横条 + 深色字 + 条上写着 SELECTED；未选中项只有暗字、没有任何底。
 * 屏幕顶端还有一行 BRIGHT BAR = SELECTED，把规则直接写出来。 */
STATIC
VOID
DrawMenuItem (
  IN UINTN    X,
  IN UINTN    Y,
  IN CHAR16  *Label,
  IN BOOLEAN  Selected
  )
{
  if (Selected) {
    FillRect (X - 16, Y - 20, 1240, 180, RGB32 (255, 214, 80));
    DrawText (X, Y, Label, 10, RGB32 (20, 20, 30));
    DrawText (X + 860, Y + 16, L"SELECTED", 5, RGB32 (20, 20, 30));
  } else {
    DrawText (X, Y, Label, 10, RGB32 (95, 100, 135));
  }
}

/* 切到另一个槽位。GPT 分区条目的 priority / active / successful / unbootable 位，以及 UFS 的
 * Boot LUN，都由固件自己的 BootSlotLib 管（GPLDrivers/Library/BootSlotLib/PartitionTableUpdate.c
 * 的 SetActiveSlot + UfsGetSetBootLun）—— 自己写错一位就开不了机。所以这里只是把 U 盘上那份
 * 与手机固件同源、已经编好的 SwitchSlotsApp.efi（改名 slotsw.efi）LoadImage 起来；它做完切槽
 * 会自己调 ResetSystem(EfiResetWarm)。 */
STATIC
EFI_STATUS
SwitchSlot (
  IN EFI_FILE_PROTOCOL  *Root,
  IN EFI_HANDLE          VolHandle,
  IN EFI_HANDLE          ImageHandle
  )
{
  EFI_DEVICE_PATH_PROTOCOL *Dp;
  EFI_STATUS                Status;
  EFI_HANDLE                Child = NULL;
  CHAR16                    Text[96];

  Status = WriteModeFile (Root, "passthrough\n");
  UnicodeSPrint (Text, sizeof (Text), L"stage: slot switch, boot.mode write %s",
      EFI_ERROR (Status) ? L"FAILED" : L"ok");
  LogToUsb (Root, Text);
  if (EFI_ERROR (Status)) {
    return Status;                    /* 宁可不切，也不要切完回不来 */
  }

  Dp = FileDevicePath (VolHandle, SLOT_EFI);
  if (Dp == NULL) {
    return EFI_NOT_FOUND;
  }
  Status = gBS->LoadImage (FALSE, ImageHandle, Dp, NULL, 0, &Child);
  if (EFI_ERROR (Status)) {
    return Status;
  }
  Status = gBS->StartImage (Child, NULL, NULL);  /* 成功的话它自己重启，不返回 */
  return Status;
}

/** 八秒菜单：大字；按键可用就按，否则按 boot.mode / 默认。 */'''
rep(marker, helpers)

# ---- 5. replace AskMode body ----------------------------------------------
rep(r'''  Selected = (FromFile == 1) ? 1 : 0;
  HaveKeys = (BOOLEAN)(gST->ConIn != NULL);
  if (HaveKeys) {
    gST->ConIn->Reset (gST->ConIn, FALSE);
  }

  for (Tick = 0; Tick < MENU_SECONDS * 10; Tick++) {
    if ((Tick % 10) == 0) {
      FillScreen (RGB32 (0, 0, 40));
      DrawCentred (200, L"JUDYLN BOOT MENU", 10, RGB32 (0, 200, 255));
      DrawText (120, 600, (Selected == 0) ? L"> 1  IOS" : L"  1  IOS", 14,
                (Selected == 0) ? RGB32 (255, 255, 255) : RGB32 (90, 90, 130));
      DrawText (120, 820, (Selected == 1) ? L"> 2  CHARGE" : L"  2  CHARGE", 14,
                (Selected == 1) ? RGB32 (255, 255, 255) : RGB32 (90, 90, 130));
      UnicodeSPrint (Text, sizeof (Text), L"%d S", (INT32)(MENU_SECONDS - Tick / 10));
      DrawCentred (2500, Text, 12, RGB32 (120, 170, 220));
      DrawCentred (2800, L"VOL OR 1 2 TO CHOOSE", 5, RGB32 (60, 90, 130));
    }
    if (HaveKeys) {
      if (!EFI_ERROR (gST->ConIn->ReadKeyStroke (gST->ConIn, &Key))) {
        if ((Key.ScanCode == SCAN_UP) || (Key.UnicodeChar == L'1')) {
          Selected = 0;
        } else if ((Key.ScanCode == SCAN_DOWN) || (Key.UnicodeChar == L'2')) {
          Selected = 1;
        } else if (Key.UnicodeChar == L'\r') {
          break;
        }
      }
    }
    gBS->Stall (100000);
  }

  UnicodeSPrint (Text, sizeof (Text), L"stage: menu done, mode=%s, boot.mode=%d, ConIn=%d",
                 (Selected == 1) ? L"charge" : L"ios", (INT32)FromFile, (INT32)HaveKeys);
  LogToUsb (Root, Text);
  return Selected;
''',
r'''  Selected = (FromFile == MODE_CHARGE) ? MODE_CHARGE
           : (FromFile == MODE_SLOT) ? MODE_SLOT : MODE_IOS;
  HaveKeys = (BOOLEAN)(gST->ConIn != NULL);
  if (HaveKeys) {
    gST->ConIn->Reset (gST->ConIn, FALSE);
  }

  for (Tick = 0; Tick < MENU_SECONDS * 10; Tick++) {
    if ((Tick % 10) == 0) {
      FillScreen (RGB32 (0, 0, 40));
      DrawCentred (160, L"JUDYLN BOOT MENU", 10, RGB32 (0, 200, 255));
      DrawCentred (360, L"BRIGHT BAR = SELECTED", 6, RGB32 (180, 200, 230));
      DrawMenuItem (120, 560,  L"1  IOS",        (BOOLEAN)(Selected == MODE_IOS));
      DrawMenuItem (120, 820,  L"2  CHARGE",     (BOOLEAN)(Selected == MODE_CHARGE));
      DrawMenuItem (120, 1080, L"3  OTHER SLOT", (BOOLEAN)(Selected == MODE_SLOT));
      UnicodeSPrint (Text, sizeof (Text), L"%d S", (INT32)(MENU_SECONDS - Tick / 10));
      DrawCentred (2500, Text, 12, RGB32 (120, 170, 220));
      DrawCentred (2800, L"VOL OR 1 2 3 TO CHOOSE", 5, RGB32 (60, 90, 130));
      DrawCentred (2950, L"ENTER TO BOOT NOW", 5, RGB32 (60, 90, 130));
    }
    if (HaveKeys) {
      if (!EFI_ERROR (gST->ConIn->ReadKeyStroke (gST->ConIn, &Key))) {
        if (Key.UnicodeChar == L'1') {
          Selected = MODE_IOS;
        } else if (Key.UnicodeChar == L'2') {
          Selected = MODE_CHARGE;
        } else if (Key.UnicodeChar == L'3') {
          Selected = MODE_SLOT;
        } else if (Key.ScanCode == SCAN_UP) {
          Selected = (Selected + 2) % 3;
        } else if (Key.ScanCode == SCAN_DOWN) {
          Selected = (Selected + 1) % 3;
        } else if ((Key.UnicodeChar == L'\r') || (Key.UnicodeChar == L'\n')) {
          break;
        }
      }
    }
    gBS->Stall (100000);
  }

  UnicodeSPrint (Text, sizeof (Text), L"stage: menu done, mode=%s, boot.mode=%d, ConIn=%d",
                 (Selected == MODE_SLOT) ? L"slot" :
                 (Selected == MODE_CHARGE) ? L"charge" : L"ios",
                 (INT32)FromFile, (INT32)HaveKeys);
  LogToUsb (Root, Text);
  return Selected;
''')

# ---- 6. ChargeScreen: close USB, never touch it again ----------------------
rep(r'''  FillScreen (RGB32 (0, 0, 0));
  DrawCentred (200, L"CHARGING", 22, RGB32 (0, 255, 160));''',
r'''  /* 进屏之前最后碰一次 U 盘，然后立刻把卷句柄关掉。第一二二/一二三章的版本每 30 秒写一行
   * charge.log：只要还持有 FAT 卷，拔盘时 USB 设备消失，那次 I/O 就会把这条循环挂死 —— 这正是
   * 「拔下 U 盘就卡死」。这一屏不需要 U 盘：画面在帧缓冲里，节拍在定时器事件里。 */
  UnicodeSPrint (Text, sizeof (Text), L"charge: entered, USB closed, unplug is safe");
  LogToUsb (Root, Text);
  Root->Close (Root);

  FillScreen (RGB32 (0, 0, 0));
  DrawCentred (200, L"CHARGING", 22, RGB32 (0, 255, 160));''')

rep(r'''    if ((Index % 30) == 0) {
      UnicodeSPrint (Text, sizeof (Text), L"charge: %d s on this screen, alive", (UINT32)Index);
      LogToUsb (Root, Text);
    }
''', '')

# ---- 7. main: passthrough, slot switch, word "charge" screen unchanged -----
rep(r'''  EFI_DEVICE_PATH_PROTOCOL *Dp;
  EFI_HANDLE                LoaderHandle;
  INTN                      FromFile;
  UINTN                     Mode;
''',
r'''  EFI_DEVICE_PATH_PROTOCOL *Dp;
  EFI_HANDLE                LoaderHandle;
  INTN                      FromFile;
  UINTN                     Mode;
  CHAR16                    Note[96];
''')

rep(r'''  FromFile = ReadModeFile (Root);
  Mode     = AskMode (Root, FromFile);
  if (Mode == 1) {
    ChargeScreen (Root);                 /* 不返回 */
    return EFI_SUCCESS;
  }
''',
r'''  FromFile = ReadModeFile (Root);

  /* 上一次切了槽位：这一趟什么都不做，让固件按 logfs-simpleinit.cfg 的 boot.default="continue"
   * 去启动另一个槽位的 Android。只放行一次 —— 立刻写回 ios，所以哪怕那个槽位起不来，下次开机
   * 菜单还在，还能切回来（不会把自己锁在外面）。 */
  if (FromFile == MODE_PASSTHROUGH) {
    WriteModeFile (Root, "ios\n");
    LogToUsb (Root, L"stage: passthrough once, handing over; boot.mode reset to ios");
    Root->Close (Root);
    return EFI_SUCCESS;
  }

  Mode = AskMode (Root, FromFile);
  if (Mode == MODE_SLOT) {
    Status = SwitchSlot (Root, VolHandle, ImageHandle);
    /* 能走到这里就是没切成（成功的话 SwitchSlotsApp 自己重启了）。把模式写回、画个红屏说清楚，
     * 不要静默 —— 静默会让人以为切成功了，然后反复重启。 */
    WriteModeFile (Root, "ios\n");
    UnicodeSPrint (Note, sizeof (Note), L"stage: slot switch FAILED 0x%x; mode reset to ios",
        (UINT32)Status);
    LogToUsb (Root, Note);
    FillScreen (RGB32 (170, 0, 0));
    DrawCentred (1200, L"SLOT SWITCH FAILED", 12, RGB32 (255, 255, 255));
    Root->Close (Root);
    gBS->Stall (6000000);
    return Status;
  }
  if (Mode == MODE_CHARGE) {
    ChargeScreen (Root);                 /* 不返回；内部会关闭 Root */
    return EFI_SUCCESS;
  }
''')

io.open(P, 'w', encoding='utf-8', newline='\n').write(s)
print('patched: %d lines, %d bytes' % (s.count('\n'), len(s.encode('utf-8'))))
