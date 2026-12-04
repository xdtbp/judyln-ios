from pathlib import Path

p = Path("/root/dipper-xnu/work/hackios/xnuloader/loader.c")
t = p.read_text(encoding="utf-8", errors="surrogateescape")

old = """\t\t/* \u5b9a\u65f6\u628a\u5185\u6838\u65e5\u5fd7\u5c3e\u90e8 dump \u5230 U \u76d8 loader-log.txt\uff1a\u5185\u6838\u6b63\u5e38\u8dd1\u3001\u4e0d panic \u65f6\uff0c
\t\t * \u8fd9\u662f\u552f\u4e00\u80fd\u62ff\u5230\u5185\u6838\u4fa7 printf\uff08\u5982 sw49410 \u89e6\u6478\u9a71\u52a8\uff09\u7684\u9014\u5f84\u3002\u53ea\u505a\u4e00\u6b21\u3002 */
\t\t{
\t\t\tstatic int klog_dumped = 0;
\t\t\tif (arrived && live != NULL && !klog_dumped && seconds_since(started) >= 12) {
\t\t\t\tklog_dumped = 1;
\t\t\t\tprint("== dumping the kernel log (still running, 12s) ==\\n");
\t\t\t\tcompose_live_log(live, slide);
\t\t\t\tlog_staged_to_disk("klog-dump");
\t\t\t}
\t\t}"""

new = """\t\t/* \u5b9a\u65f6\u628a\u5185\u6838\u65e5\u5fd7 dump \u5230 U \u76d8 klog.txt\uff1a\u5185\u6838\u6b63\u5e38\u8dd1\u3001\u4e0d panic \u65f6\uff0c
\t\t * \u8fd9\u662f\u552f\u4e00\u80fd\u62ff\u5230\u5185\u6838\u4fa7 printf\uff08\u5982 sw49410 \u89e6\u6478\u9a71\u52a8\uff09\u7684\u9014\u5f84\u3002\u6bcf 12 \u79d2 dump \u4e00\u6b21\uff0c
\t\t * \u6700\u540e\u4e00\u6b21\u5305\u542b\u7528\u6237\u89e6\u6478\u65f6\u7684\u6700\u65b0\u65e5\u5fd7\u3002 */
\t\t{
\t\t\tstatic int last_klog_at = 0;
\t\t\tint now = (int) seconds_since(started);

\t\t\tif (arrived && live != NULL && now >= 12 && now - last_klog_at >= 12) {
\t\t\t\tlast_klog_at = now;
\t\t\t\tcompose_live_log(live, slide);
\t\t\t\tlog_staged_to_disk("klog-dump");
\t\t\t}
\t\t}"""

assert old in t, "anchor missing"
t = t.replace(old, new, 1)
p.write_text(t, encoding="utf-8", errors="surrogateescape")
print("patched kdump to periodic (every 12s)")
