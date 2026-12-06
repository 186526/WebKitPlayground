#!/usr/bin/env bash
# 构建 net.sunoaki.webkit-override 并逐项读回校验。
#
#   bash packaging/build-override-deb.sh [--out DIR]
#
# 退出码 0 只表示「包建出来了，载荷与预期逐项一致」。装到设备上能不能跑是
# 另一件事，验收命令见 docs/webkit-override-agent.md。
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/.." && pwd)
OUT_DIR=${1:-$REPO/../artifacts}
if [ "${1:-}" = "--out" ]; then
  OUT_DIR=${2:?--out 需要目录}
fi
mkdir -p "$OUT_DIR"

PKG=net.sunoaki.webkit-override
VERSION=$(sed -n 's/^Version: //p' "$HERE/override/DEBIAN/control")
DEB=$OUT_DIR/${PKG}_${VERSION}_iphoneos-arm64.deb
SHIM_EXPECT=6534e5d5e75c35176809c152140555a964e8d6a3c5003e1734ec9eb264c2ca29
PAYLOAD=$HERE/override/payload
SHIM_LOCAL=$HERE/shim/BrowserEngineCore
SHIM_FALLBACK=${SHIM_SOURCE:-$REPO/../artifacts/jsc-jit-fix/bec/BrowserEngineCore}
SHIM_DEST=$PAYLOAD/Library/WebKitOverride/BrowserEngineCore.framework/BrowserEngineCore

say() { printf '%s\n' "$*"; }
die() { printf '失败：%s\n' "$*" >&2; exit 1; }

say "== 1. 校验 shim =="
if [ -f "$SHIM_LOCAL" ]; then
  source_path=$SHIM_LOCAL
elif [ -f "$SHIM_FALLBACK" ]; then
  source_path=$SHIM_FALLBACK
  say "提示：改用回落来源 $SHIM_FALLBACK"
else
  die "找不到 BrowserEngineCore，既没有 $SHIM_LOCAL 也没有 $SHIM_FALLBACK"
fi
actual=$(sha256sum "$source_path" | cut -d' ' -f1)
[ "$actual" = "$SHIM_EXPECT" ] || die "$source_path 的 sha256 是 $actual，期望 $SHIM_EXPECT"
mkdir -p "$(dirname "$SHIM_DEST")"
cp -f "$source_path" "$SHIM_DEST"
chmod 755 "$SHIM_DEST"
say "shim ok: $actual"

say "== 2. 校验符号链接 =="
for name in WebKit WebCore JavaScriptCore WebGPU WebKitLegacy; do
  link=$PAYLOAD/Library/WebKitOverride/$name.framework
  [ -L "$link" ] || die "$link 不是符号链接"
  [ "$(readlink "$link")" = "../Frameworks/$name.framework" ] || die "$link 指向 $(readlink "$link")"
done
[ -e "$PAYLOAD/Library/WebKitOverride/usr/lib" ] && die "payload 里不应出现 usr/lib，内层 .gitignore 会吞掉它"

say "== 3. 语法检查 =="
for script in "$HERE/override/DEBIAN/postinst" "$HERE/override/DEBIAN/prerm" "$HERE/override/DEBIAN/postrm"; do
  sh -n "$script" || die "$script 语法错误"
done
py_files=$(find "$PAYLOAD/usr/libexec/sunoaki" -maxdepth 1 -type f ! -name '*.pyc')
for script in $py_files; do
  python3 -m py_compile "$script" || die "$script 编译失败"
done
find "$PAYLOAD/usr/libexec/sunoaki" -name '__pycache__' -type d -exec rm -rf {} + 2>/dev/null || true

say "== 4. 断言规则只有一份 =="
merge=$PAYLOAD/usr/libexec/sunoaki/override_merge.py
for name in effective_applications default_for write_polyfills_flag; do
  count=$(grep -c "def $name" "$merge")
  [ "$count" = "1" ] || die "$merge 里 def $name 出现 $count 次"
done

say "== 5. 读回设置页并断言 =="
python3 - "$PAYLOAD/Library/PreferenceLoader/Preferences/net.sunoaki.webkit-override.plist" <<'PY'
import os, plistlib, sys
path = sys.argv[1]
with open(path, "rb") as handle:
    data = plistlib.load(handle)

def check(condition, message):
    if not condition:
        raise SystemExit("设置页断言失败：%s" % message)

check(set(data) == {"entry", "title", "items"}, "顶层键为 %s" % sorted(data))
check(data["entry"].get("cell") == "PSLinkCell", "entry.cell 不是 PSLinkCell")
check("bundle" not in data["entry"], "entry 含 bundle")
check("detail" not in data["entry"], "entry 含 detail")
base = os.path.basename(path)[:-len(".plist")]
check(data["title"] and data["title"] != base, "title 为空或等于文件基名")
switches = [i for i in data["items"] if i.get("cell") == "PSSwitchCell"]
check(len(switches) == 2, "标量开关数为 %d" % len(switches))
check({s["key"] for s in switches} == {"enabled", "polyfillsSchemeHijack"}, "开关键不符")
check(not any(i.get("cell") == "PSChildPaneSpecifier" for i in data["items"]), "含 PSChildPaneSpecifier")
for spec in switches:
    for field in ("defaults", "key", "label"):
        check(isinstance(spec.get(field), str) and spec[field], "开关缺 %s" % field)
check(not any(name.endswith(".png") for name in os.listdir(os.path.dirname(path))), "目录里有 png")
print("设置页八条断言通过")
PY

say "== 6. 校验 daemon plist =="
python3 - "$PAYLOAD/Library/LaunchDaemons/net.sunoaki.webkit-override-sync.plist" <<'PY'
import plistlib, sys
with open(sys.argv[1], "rb") as handle:
    data = plistlib.load(handle)
assert data["Label"] == "net.sunoaki.webkit-override-sync", data["Label"]
assert data["ProgramArguments"][0] == "/var/jb/usr/bin/python3", data["ProgramArguments"]
assert data["ProgramArguments"][2] == "--daemon", data["ProgramArguments"]
assert data["RunAtLoad"] is True
assert data["KeepAlive"] == {"SuccessfulExit": False}
assert data["StandardErrorPath"] == "/var/jb/var/log/sunoaki-webkit-override.log"
print("daemon plist 断言通过")
PY

say "== 7. 出包 =="
rm -f "$DEB"
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
cp -a "$HERE/override/DEBIAN" "$STAGE/DEBIAN"
# 设备是 rootless 布局：包内路径带 var/jb 前缀。payload 里不写 var/，因为内层
# .gitignore 的 var/ 会吞掉它，所以在这里组装。
mkdir -p "$STAGE/var/jb"
cp -a "$PAYLOAD/." "$STAGE/var/jb/"
# 维护脚本必须可执行；plist 与普通文件被 launchd 要求不能有组写位，
# 否则 bootstrap 返回 122。仓库里的权限位可能带着 664，这里统一收紧。
chmod 755 "$STAGE"/DEBIAN/postinst "$STAGE"/DEBIAN/prerm "$STAGE"/DEBIAN/postrm
chmod 644 "$STAGE/DEBIAN/control"
find "$STAGE/var/jb" -type f -exec chmod 644 {} +
find "$STAGE/var/jb" -type f \( -name 'webkit-override-*' -o -name '*.py' \) -exec chmod 755 {} +
find "$STAGE/var/jb" -type f -perm -u+x -exec chmod 755 {} +
dpkg-deb --build --root-owner-group -Zgzip "$STAGE" "$DEB" >/dev/null
say "$(basename "$DEB") $(stat -c %s "$DEB") 字节"

say "== 8. 读回路径集合 =="
expected=$(mktemp)
actual_list=$(mktemp)
trap 'rm -f "$expected" "$actual_list"' EXIT
cat > "$expected" <<'LIST'
./var/jb/Library/LaunchDaemons/net.sunoaki.webkit-override-sync.plist
./var/jb/Library/PreferenceLoader/Preferences/net.sunoaki.webkit-override.plist
./var/jb/Library/WebKitOverride/BrowserEngineCore.framework/BrowserEngineCore
./var/jb/Library/WebKitOverride/JavaScriptCore.framework
./var/jb/Library/WebKitOverride/WebCore.framework
./var/jb/Library/WebKitOverride/WebGPU.framework
./var/jb/Library/WebKitOverride/WebKit.framework
./var/jb/Library/WebKitOverride/WebKitLegacy.framework
./var/jb/usr/libexec/sunoaki/app_scanner.py
./var/jb/usr/libexec/sunoaki/override_merge.py
./var/jb/usr/libexec/sunoaki/webkit-override-apps
./var/jb/usr/libexec/sunoaki/webkit-override-status
./var/jb/usr/libexec/sunoaki/webkit-override-sync
LIST
dpkg-deb -c "$DEB" | awk '$1 !~ /^d/ {print $6}' | sort > "$actual_list"
if ! diff -u "$expected" "$actual_list"; then
  die "载荷路径集合与预期不一致"
fi
say "路径集合 $(wc -l < "$actual_list") 条，逐项一致"

# launchd 拒绝属组可写的 plist：bootstrap 返回 122，`Path had bad ownership/permissions`。
for path in ./var/jb/Library/LaunchDaemons/net.sunoaki.webkit-override-sync.plist \
            ./var/jb/Library/PreferenceLoader/Preferences/net.sunoaki.webkit-override.plist; do
  mode=$(dpkg-deb -c "$DEB" | awk -v p="$path" '$6 == p {print $1}')
  case $mode in
    -rw-r--r--) ;;
    *) die "$path 权限是 $mode，必须是 -rw-r--r--" ;;
  esac
done
for path in ./var/jb/usr/libexec/sunoaki/webkit-override-sync \
            ./var/jb/usr/libexec/sunoaki/webkit-override-apps \
            ./var/jb/usr/libexec/sunoaki/webkit-override-status; do
  mode=$(dpkg-deb -c "$DEB" | awk -v p="$path" '$6 == p {print $1}')
  case $mode in
    -rwxr-xr-x) ;;
    *) die "$path 权限是 $mode，必须是 -rwxr-xr-x" ;;
  esac
done
say "包的权限位符合 launchd 与入口脚本要求"

say "== 9. 校验 Depends 字面量 =="
depends=$(dpkg-deb -f "$DEB" Depends)
case "$depends" in
  *"net.sunoaki.custom-webkit | com.82flex.custom-webkit"*) ;;
  *) die "Depends 缺少备选依赖：$depends" ;;
esac
say "Depends: $depends"

say "== 10. 脱敏检查 =="
python3 "$HERE/scan-secrets.py" "$HERE" "$REPO/pages" \
  "$REPO/docs/webkit-override.md" "$REPO/docs/webkit-override-agent.md"

say ""
say "包：$DEB"
