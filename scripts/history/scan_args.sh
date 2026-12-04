#!/bin/bash
D=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev
for f in $D/redwood_*.c $D/mi8_*.c; do
  n=$(basename "$f")
  args=$(grep -o 'PE_parse_boot_argn("[a-z0-9_]*"' "$f" 2>/dev/null | sed 's/.*"\(.*\)"/\1/' | sort -u | tr '\n' ' ')
  if [ -n "$args" ]; then printf "%-24s %s\n" "$n" "$args"; fi
done
