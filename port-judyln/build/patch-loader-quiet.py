#!/usr/bin/env python3
"""提速补丁：
1) 平台识别完就把屏幕输出静音（ConOut 每字符重画，极慢），日志继续写文件；
2) 日志文件不再每次删除重建，改成打开→回到开头→覆盖写（log_len 只增不减，不会有残留尾巴）。
"""
import sys
from pathlib import Path

SRC = Path('/root/dipper-xnu/work/hackios/xnuloader/loader.c')

OLD_STRUCT = '\tvoid *get_position, *set_position, *get_info, *set_info;'
NEW_STRUCT = (
    '\tvoid *get_position;\n'
    '\tefi_status (EFIAPI *set_position)(efi_file *self, uint64_t position);\n'
    '\tvoid *get_info, *set_info;'
)

OLD_WRITE = """	{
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
	}"""

NEW_WRITE = """	{
		char16 lname[] = { 'l','o','a','d','e','r','-','l','o','g','.','t','x','t',0 };
		/* 打开已有的直接覆盖；没有才新建。不删文件——删建一次在 U 盘上很慢。 */
		if (EFI_ERROR(log_root->open(log_root, &f, lname, FM_WRITE | FM_READ, 0)) || f == NULL) {
			if (EFI_ERROR(log_root->open(log_root, &f, lname, FM_CREATE | FM_WRITE | FM_READ, 0)) || f == NULL)
				return;
		}
		f->set_position(f, 0);
		sz = log_len;
		f->write(f, &sz, log_buf);
		f->flush(f);
		f->close(f);
	}"""


def main():
    text = SRC.read_text(encoding='utf-8', errors='surrogateescape')
    n = 0

    if OLD_STRUCT in text:
        text = text.replace(OLD_STRUCT, NEW_STRUCT, 1)
        n += 1
        print('typed set_position')

    if OLD_WRITE in text:
        text = text.replace(OLD_WRITE, NEW_WRITE, 1)
        n += 1
        print('rewrite in place')

    if 'ConOut 每字符重画' not in text:
        anchor = '\tlog_to_disk("payload");'
        assert anchor in text, 'anchor missing'
        text = text.replace(anchor, anchor + '\n\t/* ConOut 每字符重画，太慢；日志已落盘，之后只写文件。 */\n\tscreen_quiet = 1;', 1)
        n += 1
        print('screen_quiet')

    if n:
        SRC.write_text(text, encoding='utf-8', errors='surrogateescape')
    print('done, changed =', n)
    return 0


sys.exit(main())
