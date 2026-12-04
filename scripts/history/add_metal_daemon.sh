#!/bin/bash
set -e
R=/root/sda-boot/rootx
cat > "$R/LaunchDaemons/com.redwood.metal.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>Label</key>
	<string>com.redwood.metal</string>
	<!-- Metal's discovery composes /System/Library/Extensions/<name>.bundle from the
	     MetalPluginName property of the IOAcceleratorES service, and that property is
	     only writable when the kernel was booted with metal=1. Setting it at boot is
	     what makes the RedwoodMetal.bundle in /redwood/lib reachable; before this job
	     existed nothing ever set it (src/metal_props.c). -->
	<key>ProgramArguments</key>
	<array>
		<string>/redwood/bin/metal_props</string>
		<string>on</string>
	</array>
	<key>RunAtLoad</key>
	<true/>
	<!-- retried until it succeeds: the service may not be in the registry yet when
	     launchd first starts this job, and metal_props exits 1 in that case -->
	<key>KeepAlive</key>
	<dict>
		<key>SuccessfulExit</key>
		<false/>
	</dict>
	<key>ThrottleInterval</key>
	<integer>2</integer>
	<key>StandardOutPath</key>
	<string>/dev/console</string>
	<key>StandardErrorPath</key>
	<string>/dev/console</string>
</dict>
</plist>
PLIST
echo "=== plist 写入 ==="
ls -la "$R/LaunchDaemons/com.redwood.metal.plist"
python3 -c "import plistlib; plistlib.load(open('$R/LaunchDaemons/com.redwood.metal.plist','rb')); print('plist 语法 OK')"
echo
echo "=== 重新打包 ramdisk ==="
cd /root/dipper-xnu/work/hackios
python3 tools/apfs/mkapfs.py -z --plain fw -o /root/sda-boot/root-metal.apfs "redwood=$R" 2>&1 | tail -3
ls -la /root/sda-boot/root-metal.apfs
cp /root/sda-boot/root-metal.apfs /mnt/c/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out/root-metal.apfs
echo "copied to workspace"
