#!/usr/bin/env python3
"""给 dipper 的 loader.c 打补丁：把 print 的日志落到 U 盘的 loader-log.txt。

为什么：loader 只往 UEFI ConOut 写，judyln 上看不到任何输出，
无法判断它卡在哪一步。UEFI 常驻（loader 不退出 boot services），
所以文件系统一直可用 —— 直接写文件是最可靠的观测通道。
"""
import re
import shutil
import sys
from pathlib import Path

SRC = Path('/root/dipper-xnu/work/hackios/xnuloader/loader.c')

BLOCK = r'''
/* ------------------------------------------------------------------ *
 * 日志落盘：把 log_buf 写到 U 盘根目录的 loader-log.txt。
 *
 * dipper 的 loader 只用 UEFI ConOut 输出；换了设备一旦看不到屏幕，
 * 就没有任何观测手段。这里直接走 SimpleFileSystem（UEFI 常驻，没有
 * ExitBootServices），每到一个检查点就把整份日志覆盖写一次。
 * ------------------------------------------------------------------ */
typedef struct efi_file efi_file;
struct efi_file {
	uint64_t revision;
	efi_status (EFIAPI *open)(efi_file *self, efi_file **newh, char16 *name, uint64_t mode, uint64_t attr);
	efi_status (EFIAPI *close)(efi_file *self);
	efi_status (EFIAPI *delete)(efi_file *self);
	efi_status (EFIAPI *read)(efi_file *self, uint64_t *size, void *buf);
	efi_status (EFIAPI *write)(efi_file *self, uint64_t *size, void *buf);
	void *get_position, *set_position, *get_info, *set_info;
	efi_status (EFIAPI *flush)(efi_file *self);
};

typedef struct {
	uint64_t revision;
	efi_status (EFIAPI *open_volume)(void *self, efi_file **root);
} efi_simple_fs;

static const efi_guid fs_guid = { 0x964e5b22, 0x6459, 0x11d2, { 0x8e, 0x39, 0x00, 0xa0, 0xc9, 0x69, 0x72, 0x3b } };

#define FM_READ   1ULL
#define FM_WRITE  2ULL
#define FM_CREATE 0x8000000000000000ULL

static efi_file *log_root;	/* 找到一次就记住 */

static void
log_to_disk(const char *why)
{
	efi_handle *handles = NULL;
	uint64_t n = 0, i, sz;
	efi_file *f = NULL;

	print("[dump: %s]\n", why);

	if (log_root == NULL) {
		if (EFI_ERROR(BS->locate_handle_buffer(2 /* ByProtocol */, &fs_guid, NULL, &n, &handles)) || handles == NULL)
			return;
		for (i = 0; i < n && log_root == NULL; i++) {
			efi_simple_fs *fs = NULL;
			efi_file *r = NULL, *t = NULL;
			char16 pname[] = { 'p','a','y','l','o','a','d','.','b','i','n',0 };
			if (EFI_ERROR(BS->handle_protocol(handles[i], &fs_guid, (void **)&fs)) || fs == NULL)
				continue;
			if (EFI_ERROR(fs->open_volume(fs, &r)) || r == NULL)
				continue;
			if (!EFI_ERROR(r->open(r, &t, pname, FM_READ, 0)) && t != NULL) {
				t->close(t);
				log_root = r;
			} else {
				r->close(r);
			}
		}
		BS->free_pool(handles);
	}
	if (log_root == NULL)
		return;

	{
		char16 lname[] = { 'l','o','a','d','e','r','-','l','o','g','.','t','x','t',0 };
		efi_file *old = NULL;
		if (!EFI_ERROR(log_root->open(log_root, &old, lname, FM_READ | FM_WRITE, 0)) && old != NULL)
			old->delete(old);
		if (EFI_ERROR(log_root->open(log_root, &f, lname, FM_CREATE | FM_WRITE | FM_READ, 0)) || f == NULL)
			return;
		sz = log_len;
		f->write(f, &sz, log_buf);
		f->flush(f);
		f->close(f);
	}
}
'''

def main():
    text = SRC.read_text(encoding='utf-8', errors='surrogateescape')
    if 'log_to_disk' in text:
        print('already patched')
        return 0

    anchor = '#define READ_SYSREG(name)'
    idx = text.index(anchor)
    text = text[:idx] + BLOCK + '\n' + text[idx:]

    a2 = '\tprint("platform %s\\n", PLAT->name);'
    assert a2 in text, 'anchor2 not found'
    text = text.replace(a2, a2 + '\n\tlog_to_disk("platform");', 1)

    a3 = '\tint have_payload = parse_payload(&pi, 0);'
    assert a3 in text, 'anchor3 not found'
    text = text.replace(a3, a3 + '\n\tlog_to_disk("payload");', 1)

    shutil.copy2(SRC, str(SRC) + '.orig')
    SRC.write_text(text, encoding='utf-8', errors='surrogateescape')
    print('patched; backup at', str(SRC) + '.orig')
    return 0

sys.exit(main())
