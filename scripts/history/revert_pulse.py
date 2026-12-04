#!/usr/bin/env python3
# 移除 MiniIOMobileFramebuffer.cpp 里的 pulse 改动（4 处），恢复干净状态。
path = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/iokit/Kernel/MiniIOMobileFramebuffer.cpp"
s = open(path, encoding="utf-8").read()

removals = []

# 1) 声明行
decl = "\tvoid pulseMark(void);            /* fb_pulse: a bar across the top that moves every frame */\n"
if decl in s:
    removals.append(decl)

# 2) 调用行
call = "\tpulseMark();                            /* fb_pulse: 活着就在动的进度条 */\n"
if call in s:
    removals.append(call)

# 3) 注释块 + gPulse + pulseMark 函数（从 /* fb_pulse 到 drawRows 前的 }）
start_marker = "/*\n * fb_pulse (default 1):"
end_marker = "}\n\nvoid\nIOMobileFramebuffer::drawRows"
i = s.find(start_marker)
j = s.find(end_marker)
if i != -1 and j != -1 and j > i:
    block = s[i:j] + "}\n\n"   # 含函数结尾的 } 和两个换行
    removals.append(block)
else:
    print("WARN: pulseMark function block not found (i=%d j=%d)" % (i, j))

for r in removals:
    if r in s:
        s = s.replace(r, "", 1)
    else:
        print("WARN: a removal target was not found")

open(path, "w", encoding="utf-8").write(s)

# 验证
s2 = open(path, encoding="utf-8").read()
left = s2.count("pulseMark") + s2.count("gPulse") + s2.count("fb_pulse")
print("done. remaining pulse refs:", left)
