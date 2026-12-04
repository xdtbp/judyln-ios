#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
echo "=== loader.c: CPU_ON / HVC / SMC ==="
grep -n "CPU_ON\|by HVC\|by SMC\|hvc\|smc" xnuloader/loader.c | head -40
echo
echo "=== loader.c: KERNEL HUNG / klog dump ==="
grep -n "KERNEL HUNG\|KERNEL LOG\|END OF LOG\|no sign of life" xnuloader/loader.c | head -20
echo
echo "=== loader.c: 心跳 / checkpoint ==="
grep -n "checkpoint\|heartbeat\|watchdog\|hang" xnuloader/loader.c | head -30
