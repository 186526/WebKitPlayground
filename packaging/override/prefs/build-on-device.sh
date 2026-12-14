#!/bin/bash
# 在真实 iPad 上链接 WebKitOverridePrefs 偏好 bundle。
#
# 为什么必须分成两段：
#   设置 App（Preferences）是 arm64e 进程，libobjc 的 readClass 对每个类的
#   isa / superclass 槽执行 autda，授权码对 superclass 固定为 0xB5AB、对 isa
#   固定为 0x6AE1、对 class_ro_t 固定为 0x61F8，key 都是 DA、addrDiv 都是 1。
#   bundle 里这些槽必须写成 auth_bind / auth_rebase 才过得去，裸 bind 会在
#   autda 处失败并 brk #0xc472（SIGBUS）。
#
#   设备的 Procursus clang 16 不给 arm64e 的 ObjC 元数据发认证编码，它的 IR 里
#   _class_t 的槽是裸 ptr，链接出来全是 bind。主机的 clang 21 及以上会发
#   （IR 里带 ptrauth 常量，diversity 与上面三个值逐位一致），但主机的
#   ld64.lld 拒绝在 arm64e 上用 -fixup_chains。
#
#   所以链路是：主机 clang 编 .o → 传到设备 → 设备上用 Apple ld64 加
#   -fixup_chains 链接 → 设备上 ldid -S 签名。两段各做各自能做的事。
#
# 幂等：每次重建同一份远程目录，产物覆盖本地同名文件。

set -euo pipefail

HOST=${WKO_DEVICE:?请先设置 WKO_DEVICE，例如 WKO_DEVICE=mobile@<设备地址>}
REMOTE_DIR=/tmp/wko-prefs-build
HERE=$(cd "$(dirname "$0")" && pwd)
SOURCES="WKOPrefsModel WKORootListController WKOAppListController WKOAppDetailController WKODiagnosticsController"
BINARY=WebKitOverridePrefs
OUT=$HERE/$BINARY

DEVICE_CLANG=/var/jb/usr/bin/clang
DEVICE_LD64=/var/jb/usr/bin/ld64
DEVICE_LDID=/var/jb/usr/bin/ldid
DEVICE_SDK=/var/jb/usr/share/SDKs/iPhoneOS.sdk
DEVICE_PYTHON=/var/jb/usr/bin/python3

# 主机编译器。clang 20 及以下不发 arm64e 的 ObjC 指针认证，必须 21 以上。
HOST_CLANG=${WKO_HOST_CLANG:-}
if [ -z "$HOST_CLANG" ]; then
    for candidate in /usr/lib/llvm-23/bin/clang /usr/lib/llvm-22/bin/clang \
                     /usr/lib/llvm-21/bin/clang; do
        if [ -x "$candidate" ]; then HOST_CLANG=$candidate; break; fi
    done
fi
if [ -z "$HOST_CLANG" ] || [ ! -x "$HOST_CLANG" ]; then
    echo "找不到带 arm64e ObjC 指针认证的主机 clang（需要 21 以上）" >&2
    exit 1
fi

ssh_run() { ssh -o BatchMode=yes "$HOST" "$@"; }

# 主机侧需要一份完整的 iPhoneOS SDK 头。设备的 SDK 有 195 个框架，直接
# 逐目录 scp 会漏掉符号链接，用 tar 打包才完整。
SDK_LOCAL=${WKO_SDK_LOCAL:-$HERE/.sdk/iPhoneOS.sdk}
if [ ! -d "$SDK_LOCAL/System/Library/Frameworks/Foundation.framework/Headers" ]; then
    echo "+ 从 $HOST 取 SDK 到 ${SDK_LOCAL}（约 128 MB）"
    mkdir -p "$(dirname "$SDK_LOCAL")"
    ssh_run "cd /var/jb/usr/share/SDKs && tar cf - iPhoneOS.sdk" \
        | tar xf - -C "$(dirname "$SDK_LOCAL")"
fi

for f in WKOPrefs.h WKOPrefsModel.h Info.plist; do
    if [ ! -f "$HERE/$f" ]; then
        echo "缺少文件: $HERE/$f" >&2
        exit 1
    fi
done
for f in $SOURCES; do
    if [ ! -f "$HERE/$f.m" ]; then
        echo "缺少文件: $HERE/$f.m" >&2
        exit 1
    fi
done

BUILD=$(mktemp -d "$HERE/.build.XXXXXX")
trap 'rm -rf "$BUILD"' EXIT

echo "+ 主机编译 arm64e 目标文件（${HOST_CLANG}）"
for f in $SOURCES; do
    printf '  %-30s ' "$f"
    "$HOST_CLANG" -target arm64e-apple-ios16.0 -isysroot "$SDK_LOCAL" \
        -iframework "$SDK_LOCAL/System/Library/Frameworks" \
        -iframework "$SDK_LOCAL/System/Library/PrivateFrameworks" \
        -I "$SDK_LOCAL/usr/include" -O1 -fobjc-arc -c \
        -I "$HERE" -o "$BUILD/$f.o" "$HERE/$f.m"
    echo ok
done

echo "+ 传到 $HOST:$REMOTE_DIR"
ssh_run "rm -rf $REMOTE_DIR && mkdir -p $REMOTE_DIR"
scp -o BatchMode=yes -q "$BUILD"/*.o "$HOST:$REMOTE_DIR/"

echo "+ 设备链接（Apple ld64 + -fixup_chains）"
ssh_run "cd $REMOTE_DIR && $DEVICE_LD64 -arch arm64e -platform_version ios 16.0 16.1 \
    -dylib -undefined dynamic_lookup -fixup_chains -syslibroot $DEVICE_SDK \
    -o $BINARY *.o -lSystem -framework Foundation -framework UIKit"

echo "+ 自检：16 个类的 isa/super/class_ro_t 必须全部带认证位"
# 判据不是「链接成功」，而是槽的编码。裸 bind 也能链接成功，但设置 App 会在
# autda 处 SIGBUS，所以这一步是必须的。
if ! ssh_run "cd $REMOTE_DIR && $DEVICE_PYTHON - <<'PY'
import struct
import sys

AUTH_ISA = 0x6AE1
AUTH_SUPER = 0xB5AB
AUTH_RO = 0x61F8


def find_objc_data(blob):
    ncmds = struct.unpack('<I', blob[16:20])[0]
    off = 32
    while ncmds:
        cmd, size = struct.unpack('<II', blob[off:off + 8])
        if cmd == 0x19:
            nsects = struct.unpack('<I', blob[off + 64:off + 68])[0]
            soff = off + 72
            for _ in range(nsects):
                name = blob[soff:soff + 16].split(b'\0')[0].decode('latin1')
                if name == '__objc_data':
                    addr, sz, foff = struct.unpack('<QQI', blob[soff + 32:soff + 52])
                    return foff, sz
                soff += 80
        off += size
        ncmds -= 1
    return None, 0


def decode(raw):
    auth = (raw >> 63) & 1
    bind = (raw >> 62) & 1
    if auth and bind:
        return 'auth_bind', (raw >> 32) & 0xFFFF, (raw >> 48) & 1, (raw >> 49) & 3
    if bind:
        return 'bind', None, None, None
    if auth:
        return 'auth_rebase', (raw >> 32) & 0xFFFF, (raw >> 48) & 1, (raw >> 49) & 3
    return 'rebase', None, None, None


data = open('$BINARY', 'rb').read()
magic, cputype, cpusubtype, _ft = struct.unpack('<IiiI', data[:16])
if magic != 0xFEEDFACF:
    print('FAIL: 不是 64 位 Mach-O')
    sys.exit(1)
if cputype & 0xFFFFFFFF != 0x0100000C or cpusubtype & 0xFFFFFFFF != 0x80000002:
    print('FAIL: 切片不是 arm64e（cputype %#x cpusubtype %#x）' % (cputype, cpusubtype))
    sys.exit(1)

foff, size = find_objc_data(data)
if not foff:
    print('FAIL: 没有 __objc_data 段')
    sys.exit(1)

classes = size // 40
bad = []
for index in range(classes):
    base = foff + index * 40
    isa, sup = struct.unpack('<QQ', data[base:base + 16])
    ro = struct.unpack('<Q', data[base + 32:base + 40])[0]
    for label, raw, want in (('isa', isa, AUTH_ISA), ('super', sup, AUTH_SUPER), ('ro', ro, AUTH_RO)):
        kind, div, addr_div, key = decode(raw)
        if kind not in ('auth_bind', 'auth_rebase'):
            bad.append('[%d].%s 是 %s，缺认证位' % (index, label, kind))
        elif div != want:
            bad.append('[%d].%s diversity %#x，应为 %#x' % (index, label, div, want))
        elif addr_div != 1 or key != 2:
            bad.append('[%d].%s addrDiv=%s key=%s，应为 1 / 2（DA）'
                       % (index, label, addr_div, key))

if bad:
    print('FAIL: %d 处不合格' % len(bad))
    for line in bad[:12]:
        print('  ' + line)
    sys.exit(1)
print('  16 项检查通过：%d 个类的 isa/super/class_ro_t 全带认证位' % classes)
PY
" 2>&1; then
    echo "自检失败，不拷回产物" >&2
    ssh_run "rm -rf $REMOTE_DIR" || true
    exit 1
fi

echo "+ 设备签名"
ssh_run "cd $REMOTE_DIR && $DEVICE_LDID -S $BINARY"

echo "+ 取回 $OUT"
scp -o BatchMode=yes -q "$HOST:$REMOTE_DIR/$BINARY" "$OUT"
chmod 644 "$OUT"

sha256sum "$OUT" | awk '{print $1}' > "$HERE/expected-sha256"
echo "sha256: $(cat "$HERE/expected-sha256")"

echo "+ 读回 Mach-O 头"
ssh_run "$DEVICE_PYTHON - <<'PY'
import struct
data = open('$REMOTE_DIR/$BINARY', 'rb').read()
magic, cputype, cpusubtype, filetype = struct.unpack('<IiiI', data[:16])
print('  cputype %#x cpusubtype %#x filetype %d' % (cputype, cpusubtype, filetype))
ncmds = struct.unpack('<I', data[16:20])[0]
off = 32
seen = []
for _ in range(ncmds):
    cmd, size = struct.unpack('<II', data[off:off + 8])
    if cmd in (0x80000034, 0x1D):
        seen.append({0x80000034: 'LC_DYLD_CHAINED_FIXUPS', 0x1D: 'LC_CODE_SIGNATURE'}[cmd])
    off += size
print('  ' + ', '.join(seen) if seen else '  无 fixup 与签名命令')
PY"

echo "+ 清理 $HOST:$REMOTE_DIR"
ssh_run "rm -rf $REMOTE_DIR"
echo "完成: $OUT"
