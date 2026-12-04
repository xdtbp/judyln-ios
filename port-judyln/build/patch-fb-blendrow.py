from pathlib import Path

p = Path("/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/iokit/Kernel/MiniIOMobileFramebuffer.cpp")
t = p.read_text(encoding="utf-8", errors="surrogateescape")

old_cond = "\tif (fBlendRowSize < 2 * (uint32_t) sw) {"
new_cond = (
    "\t/* the blend row has two halves: the first is the blended source row (indexed by source\n"
    "\t * columns, < sw), the second the finished panel row (indexed by panel columns, up to\n"
    "\t * fPanelWidth).  So it must hold the larger of the two.  judyln's panel is wider than the\n"
    "\t * phone's points (1440 vs 1125): that is an upscale, and the panel side is the larger one --\n"
    "\t * sizing this for sw alone made line[x] write past the row and fault (a data abort in\n"
    "\t * drawRows). */\n"
    "\tuint32_t blend_need = 2 * (uint32_t) (sw > (int32_t) fPanelWidth ? sw : (int32_t) fPanelWidth);\n"
    "\tif (fBlendRowSize < blend_need) {"
)
assert old_cond in t, "cond anchor missing"
t = t.replace(old_cond, new_cond, 1)

old_assign = "\t\tfBlendRowSize = 2 * (uint32_t) sw;"
new_assign = "\t\tfBlendRowSize = blend_need;"
assert old_assign in t, "assign anchor missing"
t = t.replace(old_assign, new_assign, 1)

p.write_text(t, encoding="utf-8", errors="surrogateescape")
print("patched fBlendRowSize = 2 * max(sw, fPanelWidth)")
