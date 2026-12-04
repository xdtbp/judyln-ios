#!/bin/bash
set -e
cd /root/dipper-xnu/work/hackios/userland
export THEOS=/root/dipper-xnu/local/theos
source ../xnu-env.sh
SDK=$THEOS/sdks/iPhoneOS16.5.sdk

xnu-clang -arch arm64 -isysroot "$SDK" -O1 -bundle \
	-framework Foundation -framework IOKit -framework Metal -lobjc \
	-o obj/RedwoodMetal src/redwoodmetal.m src/redwooddrawable.m

xnu-clang -arch arm64 -isysroot "$SDK" -O1 -dynamiclib \
	-install_name /redwood/lib/libredwoodmetal.dylib \
	-framework Foundation -framework IOKit -framework Metal -lobjc \
	-o obj/libredwoodmetal.dylib src/redwoodmetal.m src/redwooddrawable.m

xnu-clang -arch arm64 -isysroot "$SDK" -O1 \
	-framework CoreFoundation -framework IOKit \
	-o obj/metal_props src/metal_props.c

ls -la obj/RedwoodMetal obj/libredwoodmetal.dylib obj/metal_props
echo '--- origin string present? ---'
strings -a obj/RedwoodMetal | grep -c 'plugin image'
echo '--- gate string present? ---'
strings -a obj/metal_props | grep -c 'metal_clients='
