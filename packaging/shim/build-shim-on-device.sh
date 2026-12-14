#!/usr/bin/env bash
# 编译并（可选）安装 BrowserEngineCore shim。
#
# 为什么必须在设备上编译：arm64e 切片要 Apple 的 ld 加 -lSystem 才走
# LC_DYLD_INFO_ONLY，产物的 cpusubtype 才是 0x80000002。主机的 ld64.lld
# 编出来是 0x0 + LC_DYLD_CHAINED_FIXUPS，形态不同，不可替代。
#
# 为什么签名不能重跑：设备上的 ldid -S 在安装目录里会被 SIGKILL，
# 且对已签名文件重签会改变产物（33968 → 33984 字节，sha256 也变）。
# 所以装机的唯一来源是同目录下这份已验收的二进制，脚本只做哈希校验。
#
# 用法：
#   DEVICE=mobile@<设备地址> bash build-shim-on-device.sh
#   DEVICE=mobile@<设备地址> bash build-shim-on-device.sh install
#
# install 需要 root 权限写 /var/jb，脚本从环境变量 IPAD_SUDO_PASSWORD 取口令，
# 不读任何文件、不落盘。
set -euo pipefail

DEVICE=${DEVICE:?请设置 DEVICE=mobile@<设备地址>}
HERE=$(cd "$(dirname "$0")" && pwd)
INSTALL_DIR=/var/jb/Library/WebKitOverride/BrowserEngineCore.framework
EXPECT=6534e5d5e75c35176809c152140555a964e8d6a3c5003e1734ec9eb264c2ca29

if [ "$(sha256sum "$HERE/BrowserEngineCore" | cut -d' ' -f1)" != "$EXPECT" ]; then
  echo "同目录下的 $HERE/BrowserEngineCore 不是已验收的那份，停止" >&2
  exit 1
fi

cat > "$HERE/.build-on-device.sh" <<'SH'
#!/var/jb/usr/bin/bash
set -euo pipefail
SDK=/var/jb/usr/share/SDKs/iPhoneOS.sdk
SRC=/var/mobile/tmpx/bec/BEMemoryStub.c
OUT=/var/mobile/tmpx/bec
/var/jb/usr/bin/clang -target arm64e-apple-ios16.1 -isysroot "$SDK" \
  -O2 -fPIC -shared -nostdlib \
  -Wl,-install_name,/var/jb/Library/WebKitOverride/BrowserEngineCore.framework/BrowserEngineCore \
  -lSystem \
  -o "$OUT/BrowserEngineCore" "$SRC" 2>&1 | tail -20
echo "--- cpusubtype / minos / sdk / code signature ---"
/var/jb/usr/bin/python3 -c "
import struct
d = open('$OUT/BrowserEngineCore','rb').read(4096)
_m, _ct, cs, _ft, nc, _sc, _fl = struct.unpack('<IiiIIII', d[:28])
print('cpusubtype=0x%08x ncmds=%d' % (cs & 0xffffffff, nc))
off = 32
for _ in range(nc):
    cmd, cmdsz = struct.unpack('<II', d[off:off+8])
    if cmd == 0x32:
        plat, minos, sdk, _nt = struct.unpack('<IIII', d[off+8:off+24])
        print('LC_BUILD_VERSION plat=%d minos=0x%x sdk=0x%x' % (plat, minos, sdk))
    if cmd == 0x1d:
        dataoff, datasize = struct.unpack('<II', d[off+8:off+16])
        print('LC_CODE_SIGNATURE off=%d size=%d' % (dataoff, datasize))
    off += cmdsz
"
echo "--- exports ---"
/var/jb/usr/bin/rabin2 -s "$OUT/BrowserEngineCore" 2>/dev/null | grep be_memory
echo "--- libs ---"
/var/jb/usr/bin/rabin2 -l "$OUT/BrowserEngineCore" 2>/dev/null | grep -v '^$'
echo "--- size ---"
wc -c < "$OUT/BrowserEngineCore"
SH

ssh -o BatchMode=yes "$DEVICE" 'mkdir -p /var/mobile/tmpx/bec'
scp -o BatchMode=yes "$HERE/BEMemoryStub.c" "$DEVICE:/var/mobile/tmpx/bec/BEMemoryStub.c"
scp -o BatchMode=yes "$HERE/.build-on-device.sh" "$DEVICE:/var/mobile/tmpx/bec/build-on-device.sh"
ssh -o BatchMode=yes "$DEVICE" '/var/jb/usr/bin/bash /var/mobile/tmpx/bec/build-on-device.sh'

if [ "${1:-}" != "install" ]; then
  echo "只编译，未改动 ${INSTALL_DIR}。要安装跑：bash build-shim-on-device.sh install"
  exit 0
fi

: "${IPAD_SUDO_PASSWORD:?install 需要 IPAD_SUDO_PASSWORD}"
scp -o BatchMode=yes "$HERE/BrowserEngineCore" "$DEVICE:/var/mobile/tmpx/bec/BrowserEngineCore.verified"
printf '%s\n' "$IPAD_SUDO_PASSWORD" | ssh -o BatchMode=yes "$DEVICE" "sudo -S -p '' /var/jb/usr/bin/bash -c '
set -e
F=$INSTALL_DIR/BrowserEngineCore
cp /var/mobile/tmpx/bec/BrowserEngineCore.verified \$F
chmod 755 \$F
chown root:wheel \$F
sha256sum \$F
'"

ACTUAL=$(ssh -o BatchMode=yes "$DEVICE" "sha256sum $INSTALL_DIR/BrowserEngineCore | cut -d' ' -f1")
if [ "$ACTUAL" = "$EXPECT" ]; then
  echo "match: $ACTUAL"
else
  echo "MISMATCH: $ACTUAL  期望 $EXPECT" >&2
  exit 1
fi
