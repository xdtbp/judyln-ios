#!/bin/sh
# The probe's step 4: +alloc, the initialiser, and what ARC does with the receiver afterwards.
llvm-objdump --macho --disassemble /tmp/p2 > /tmp/p2.dis 2>/dev/null
awk '/^1000043f0:/{p=1} /^1000044c8:/{p=0} p' /tmp/p2.dis
