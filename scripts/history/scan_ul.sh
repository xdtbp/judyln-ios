#!/bin/bash
S=/root/dipper-xnu/work/hackios/userland/src
for f in $S/inject.c $S/inject_sb.c $S/inject_media.c $S/inject_tweaks.c; do
  n=$(basename "$f")
  echo "--- $n ---"
  grep -o '"[a-z0-9_]*=[^"]*"' "$f" 2>/dev/null | sort -u | head -20
  grep -o 'getenv("[A-Za-z_]*")' "$f" 2>/dev/null | sort -u | head -10
done
