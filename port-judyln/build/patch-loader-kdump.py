#!/usr/bin/env python3
# 在 loader 监督循环里加"定时 dump 内核日志到 U 盘 loader-log.txt"。
# 目的：内核正常跑（不 panic、不 hung）时也能拿到内核侧 sw49410 等驱动的 printf 输出。
import sys

P = "/root/dipper-xnu/work/hackios/xnuloader/loader.c"

with open(P, encoding="utf-8", errors="surrogateescape") as f:
    t = f.read()

anchor = (
    "\t\tif (arrived && live != NULL) {\n"
    "\t\t\tif (live->heartbeat != last_beat) {\n"
    "\t\t\t\tlast_beat = live->heartbeat;\n"
    "\t\t\t\tlast_beat_at = READ_SYSREG(CNTVCT_EL0);\n"
    "\t\t\t} else if (seconds_since(last_beat_at) >= SILENCE_SECONDS) {\n"
    "\t\t\t\tlog_of_hung_kernel(live, slide);\n"
    "\t\t\t\tstatus = OTHER_CPU_HUNG;\n"
    "\t\t\t}\n"
    "\t\t}\n"
    "\t\tif (block_enabled) {\n"
    "\t\t\tblock_poll();\n"
    "\t\t}\n"
)

inject = (
    "\t\tif (arrived && live != NULL) {\n"
    "\t\t\tif (live->heartbeat != last_beat) {\n"
    "\t\t\t\tlast_beat = live->heartbeat;\n"
    "\t\t\t\tlast_beat_at = READ_SYSREG(CNTVCT_EL0);\n"
    "\t\t\t} else if (seconds_since(last_beat_at) >= SILENCE_SECONDS) {\n"
    "\t\t\t\tlog_of_hung_kernel(live, slide);\n"
    "\t\t\t\tstatus = OTHER_CPU_HUNG;\n"
    "\t\t\t}\n"
    "\t\t}\n"
    "\t\t/* 定时把内核日志尾部 dump 到 U 盘 loader-log.txt：内核正常跑、不 panic 时，\n"
    "\t\t * 这是唯一能拿到内核侧 printf（如 sw49410 触摸驱动）的途径。只做一次。 */\n"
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
    "\t\t\t\tprint(\"\\n== KERNEL LOG DUMP (still running, %d bytes) ==\\n\", klen);\n"
    "\t\t\t\tif (klen > 20000) {\n"
    "\t\t\t\t\tkstart = klen - 20000;\n"
    "\t\t\t\t} else {\n"
    "\t\t\t\t\tkstart = 0;\n"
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
    "\t\tif (block_enabled) {\n"
    "\t\t\tblock_poll();\n"
    "\t\t}\n"
)

if anchor not in t:
    print("ANCHOR NOT FOUND", file=sys.stderr)
    sys.exit(1)

t = t.replace(anchor, inject, 1)
with open(P, "w", encoding="utf-8", errors="surrogateescape") as f:
    f.write(t)
print("patched: timed kernel-log dump injected")
