#!/bin/bash
# Build AdrenoMetal's frontend + the metal2vulkan bridge for the iOS 16.5 userland (judyln port).
# Mirrors UniXNU's tools/mk-m2v.sh, with local paths and llvm-as-20 (LLVM 21 is not in Ubuntu 24.04).
set -e
B=/root/judyln-work/m2v
P=/root/judyln-work/m2v-patches
A=$B/AdrenoMetal
S=$B/metal2vulkan
SDK=/root/dipper-xnu/local/theos/sdks/iPhoneOS16.5.sdk
MESA=/root/dipper-xnu/work/hackios/xnu-deps/build/mesa/mesa-25.0.7
LLVM_AS=$(command -v llvm-as-20 || command -v llvm-as)
export PATH=/root/.cargo/bin:$PATH

[ -d "$S" ] || { echo "no metal2vulkan tree at $S" >&2; exit 1; }
[ -d "$A" ] || { echo "no AdrenoMetal tree at $A" >&2; exit 1; }

# 1) the 30 runtime patches, then the diagnostics patch (idempotent: skip if already applied)
if ! grep -q "host memory refused at" "$S/crates/metal2vulkan-runtime/src/host_memory.rs" 2>/dev/null; then
	for p in "$A"/bridge/patches/00*.patch; do
		patch -d "$S" -p1 -s --batch --forward < "$p"
	done
	patch -d "$S" -p1 -s --batch --forward < "$P/metal2vulkan-hakios.patch"
	echo "metal2vulkan: 31 patches applied"
fi

# 2) AIR fixtures
mkdir -p "$B/obj"
"$LLVM_AS" -o "$B/obj/runtime_examples.air" "$S/crates/metal2vulkan-validation/fixtures/public/examples/runtime_examples.ll"
"$LLVM_AS" -o "$B/obj/function_constant.air" "$S/crates/metal2vulkan-validation/fixtures/public/kernel_function_constant_gate_fold.ll"
"$LLVM_AS" -o "$B/obj/scanout_convert.air" "$A/shaders/scanout_convert.ll"

# 3) the bridge crate
mkdir -p "$B/bridge" "$B/out"
cat > "$B/bridge/Cargo.toml" <<EOF
[package]
name = "adreno-metal-bridge"
version = "0.1.0"
edition = "2024"
rust-version = "1.98"
[workspace]
[lib]
crate-type = ["staticlib"]
path = "$A/bridge/NativeMetalBridge.rs"
[dependencies]
metal2vulkan = { path = "$S/crates/metal2vulkan", features = ["ash"] }
metal2vulkan-runtime = { path = "$S/crates/metal2vulkan-runtime" }
libc = "0.2"
sha2 = { version = "0.10", features = ["asm"] }
[profile.release]
panic = "unwind"
debug = 1
lto = "fat"
codegen-units = 1
EOF

# 4) build
cd "$B"
CC_aarch64_apple_ios=clang CFLAGS_aarch64_apple_ios="-target arm64-apple-ios16.0 -isysroot $SDK" \
AR_aarch64_apple_ios=$(command -v llvm-ar-20 || command -v llvm-ar) IPHONEOS_DEPLOYMENT_TARGET=16.0 SDKROOT=$SDK \
NMB_RUNTIME_ID=624bab3918de5b978e1101517abca2b4fa4265 \
NMB_FIXTURE_AIR=$B/obj/runtime_examples.air NMB_FC_AIR=$B/obj/function_constant.air \
NMB_SCANOUT_AIR=$B/obj/scanout_convert.air \
	cargo build --release --manifest-path bridge/Cargo.toml --target aarch64-apple-ios --target-dir target \
	> cargo.log 2>&1 || { tail -40 cargo.log >&2; exit 1; }
cp target/aarch64-apple-ios/release/libadreno_metal_bridge.a out/

# 5) the Metal frontend
clang++ -target arm64-apple-ios16.0 -isysroot $SDK -O2 -std=c++17 -fobjc-arc -Wno-deprecated-declarations \
	-include "$P/ios16-compat.h" -I "$A" -I "$MESA/include" \
	-x objective-c++ -c "$A/NativeBridgeMetalFrontend.mm" -o out/frontend.o

ls -la out/frontend.o out/libadreno_metal_bridge.a
echo "m2v build done"
