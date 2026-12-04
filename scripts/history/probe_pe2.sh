#!/bin/bash
SRC=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
cd "$SRC" || exit 1
sed -n '205,300p' iokit/Kernel/GenericARMPE.cpp
