#!/bin/bash
cd /tmp || exit 1
python3 /tmp/unpack_now.py
K=/tmp/payload_entries/kernel
echo "=== kernel file ==="
ls -la "$K"
echo "=== psci strings ==="
strings -a "$K" | grep -i 'psci' | head -40
echo "=== key phrases ==="
strings -a "$K" | grep -iE 'CPU_ON by|firmware is called|core is started at' | head -20
echo "=== sha ==="
sha256sum "$K"
