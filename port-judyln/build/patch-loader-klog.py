#!/usr/bin/env python3
# 1) 加 log_staged_to_disk：把 compose_live_log 还原的线性内核日志（out_buf）写到 U 盘 klog.txt。
# 2) 改 kdump：12 秒触发，用 compose_live_log 正确处理 ring wrap。
import sys

P = "/root/dipper-xnu/work/hackios/xnuloader/loader.c"

with open(P, encoding="utf-8", errors="surrogateescape") as f:
    t = f.read()

# --- 1) 加 log_staged_to_disk（在 compose_logs 之后，所有依赖已定义） ---
anchor1 = (
    "\tstaged_len = n;\n"
    "}\n"
    "\n"
    "static int hc_list_is_uefis(void);\n"
)

inject1 = (
    "\tstaged_len = n;\n"
    "}\n"
    "\n"
    "/* 把 compose_live_log 还原出的线性内核日志（out_buf/staged_len）写到 U 盘 klog.txt。 */\n"
    "static void\n"
    "log_staged_to_disk(const char *why)\n"
    "{\n"
    "\tefi_file *f = NULL;\n"
    "\tchar16 kname[] = { 'k','l','o','g','.','t','x','t',0 };\n"
    "\tuint64_t sz;\n"
    "\n"
    "\tprint(\"[dump: %s]\\n\", why);\n"
    "\tif (log_root == NULL)\n"
    "\t\treturn;\n"
    "\tif (EFI_ERROR(log_root->open(log_root, &f, kname, FM_WRITE | FM_READ, 0)) || f == NULL) {\n"
    "\t\tif (EFI_ERROR(log_root->open(log_root, &f, kname, FM_CREATE | FM_WRITE | FM_READ, 0)) || f == NULL)\n"
    "\t\t\treturn;\n"
    "\t}\n"
    "\tf->set_position(f, 0);\n"
    "\tsz = staged_len;\n"
    "\tf->write(f, &sz, out_buf);\n"
    "\tf->flush(f);\n"
    "\tf->close(f);\n"
    "}\n"
    "\n"
    "static int hc_list_is_uefis(void);\n"
)

if anchor1 not in t:
    print("ANCHOR1 NOT FOUND", file=sys.stderr)
    sys.exit(1)
t = t.replace(anchor1, inject1, 1)

# --- 2) 改 kdump ---
anchor2 = (
    "\t\t{\n"
    "\t\t\tstatic int klog_dumped = 0;\n"
    "\t\t\tif (arrived && live != NULL && !klog_dumped && seconds_since(started) >= 45) {\n"
    "\t\t\t\tconst char *klog;\n"
    "\t\t\t\tuint32_t klen, kstart;\n"
    "\t\t\t\tklog_dumped = 1;\n"
    "\t\t\t\tklog = (const char *)(live->log + slide);\n"
    "\t\t\t\tflush_dcache(live->log_len + slide, live->log_len + slide + 4);\n"
    "\t\t\t\tklen = *(volatile uint32_t *)(live->log_len + slide);\n"
    "\t\t\t\tif (klen > live->log_head + live->log_ring) {\n"
    "\t\t\t\t\tklen = 0;\n"
    "\t\t\t\t}\n"
    "\t\t\t\tprint(\"\\n== KERNEL LOG DUMP (head, still running, %d bytes) ==\\n\", klen);\n"
    "\t\t\t\tkstart = 0;\n"
    "\t\t\t\tif (klen > 26000) {\n"
    "\t\t\t\t\tklen = 26000;\n"
    "\t\t\t\t}\n"
    "\t\t\t\tflush_dcache((uint64_t)(uintptr_t)klog + kstart, (uint64_t)(uintptr_t)klog + klen);\n"
    "\t\t\t\tfor (uint32_t i = kstart; i < klen; i++) {\n"
    "\t\t\t\t\tchar c = klog[i];\n"
    "\t\t\t\t\tput_char((c >= 0x20 && c < 0x7f) ? c : (c == '\\n' ? '\\n' : '.'));\n"
    "\t\t\t\t}\n"
    "\t\t\t\tprint(\"\\n== END KERNEL LOG DUMP ==\\n\");\n"
    "\t\t\t\tlog_to_disk(\"klog-dump\");\n"
    "\t\t\t}\n"
    "\t\t}\n"
)

inject2 = (
    "\t\t{\n"
    "\t\t\tstatic int klog_dumped = 0;\n"
    "\t\t\tif (arrived && live != NULL && !klog_dumped && seconds_since(started) >= 12) {\n"
    "\t\t\t\tklog_dumped = 1;\n"
    "\t\t\t\tprint(\"== dumping the kernel log (still running, 12s) ==\\n\");\n"
    "\t\t\t\tcompose_live_log(live, slide);\n"
    "\t\t\t\tlog_staged_to_disk(\"klog-dump\");\n"
    "\t\t\t}\n"
    "\t\t}\n"
)

if anchor2 not in t:
    print("ANCHOR2 NOT FOUND", file=sys.stderr)
    sys.exit(1)
t = t.replace(anchor2, inject2, 1)

with open(P, "w", encoding="utf-8", errors="surrogateescape") as f:
    f.write(t)
print("patched: log_staged_to_disk added; kdump uses compose_live_log at 12s")
