#!/bin/bash
B=/root/dipper-xnu/work/hackios/userland/obj/RedwoodMetal
echo "=== blit 相关字符串 ==="
strings -a "$B" | grep -i blit | head
echo "=== blit 选择器 ==="
strings -a "$B" | grep -E 'copyFromBuffer|fillBuffer|synchronizeResource' | head
echo "=== 行数/大小 ==="
ls -la "$B"
