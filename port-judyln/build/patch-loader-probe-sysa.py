#!/usr/bin/env python3
"""给 loader 加 system_a 前一块读取验证：判断 9008 刷入是否正确（偏移32应为 NXSB）。"""
from pathlib import Path

p = Path("/root/dipper-xnu/work/hackios/xnuloader/loader.c")
t = p.read_text(encoding="utf-8", errors="surrogateescape")

old = '''		if (name[0] == 'u' && name[1] == 's' && name[2] == 'e' && name[3] == 'r' && name[4] == 'd' &&
		    name[5] == 'a' && name[6] == 't' && name[7] == 'a' && name[8] == 0) {
			ufs_dump_userdata(bio);
		}
	}'''
new = '''		if (name[0] == 'u' && name[1] == 's' && name[2] == 'e' && name[3] == 'r' && name[4] == 'd' &&
		    name[5] == 'a' && name[6] == 't' && name[7] == 'a' && name[8] == 0) {
			ufs_dump_userdata(bio);
		}
		if (name[0] == 's' && name[1] == 'y' && name[2] == 's' && name[3] == 't' && name[4] == 'e' &&
		    name[5] == 'm' && name[6] == '_' && name[7] == 'a' && name[8] == 0) {
			uint64_t bs = bio->media->block_size;
			uint8_t probe[4096];
			efi_status s;
			memset(probe, 0, sizeof(probe));
			s = bio->read_blocks(bio, bio->media->media_id, 0, bs, probe);
			print("ufs: system_a block0 read %s: off0=%02x%02x%02x%02x off32=%02x%02x%02x%02x (%c%c%c%c)\\n",
			    EFI_ERROR(s) ? "FAILED" : "ok",
			    probe[0], probe[1], probe[2], probe[3],
			    probe[32], probe[33], probe[34], probe[35],
			    probe[32], probe[33], probe[34], probe[35]);
		}
	}'''
assert old in t, "anchor missing"
t = t.replace(old, new, 1)
p.write_text(t, encoding="utf-8", errors="surrogateescape")
print("patched: system_a block0 probe")
