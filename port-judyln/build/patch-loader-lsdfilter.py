from pathlib import Path

p = Path("/root/dipper-xnu/work/hackios/xnuloader/loader.c")
t = p.read_text(encoding="utf-8", errors="surrogateescape")

anchor_func = "write_logs(const char *klog, uint64_t klog_len)\n{"
helper = """static int
str_has(const char *s, uint64_t len, const char *needle)
{
\tuint64_t n = 0;

\twhile (needle[n] != '\\0') {
\t\tn++;
\t}
\tif (n == 0 || len < n) {
\t\treturn 0;
\t}
\tfor (uint64_t i = 0; i + n <= len; i++) {
\t\tuint64_t k = 0;

\t\twhile (k < n && s[i + k] == needle[k]) {
\t\t\tk++;
\t\t}
\t\tif (k == n) {
\t\t\treturn 1;
\t\t}
\t}
\treturn 0;
}

"""
if anchor_func in t and "str_has" not in t:
    t = t.replace(anchor_func, helper + anchor_func, 1)
    print("added str_has")

old = """\t\t\t\t\tif (j > i && bad * 8 > j - i) {
\t\t\t\t\t\tleft_out += j - i + 1;
\t\t\t\t\t} else {
\t\t\t\t\t\tif (left_out != 0) {"""
new = """\t\t\t\t\tif (j > i && bad * 8 > j - i) {
\t\t\t\t\t\tleft_out += j - i + 1;
\t\t\t\t\t} else if (str_has(klog + i, j - i, "escape CPU monitor")) {
\t\t\t\t\t\tif (left_out == 0) {
\t\t\t\t\t\t\tprint("[repeated \\"escape CPU monitor\\" lines skipped]\\n");
\t\t\t\t\t\t}
\t\t\t\t\t\tleft_out += j - i + 1;
\t\t\t\t\t} else {
\t\t\t\t\t\tif (left_out != 0) {"""
assert old in t, "dump anchor missing"
t = t.replace(old, new, 1)
print("patched lsd noise filter")

p.write_text(t, encoding="utf-8", errors="surrogateescape")
