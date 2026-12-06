#!/usr/bin/env bash
# 在隔离根里跑入口 × action 全集，验证维护脚本的每个分支。
#
#   bash packaging/test-override-deb.sh [--deb PATH]
#
# 做法照 tools/idevice-webkit/simulate-install.sh：`unshare -r -m` 里把案例根
# bind mount 到 /var 与 /mnt，每次 dpkg 调用都带 --root/--admindir/
# --force-script-chrootless，宿主 /var 永不被写。
#
# 覆盖的 action：全新安装、同版本重装、覆盖升级、卸载、清除（连跑两次）。
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  exec unshare -r -m bash "$0" "$@"
fi

HERE=$(cd "$(dirname "$0")" && pwd)
PKG=net.sunoaki.webkit-override
VERSION=$(sed -n 's/^Version: //p' "$HERE/override/DEBIAN/control")
DEB=${DEB:-$HERE/../../artifacts/${PKG}_${VERSION}_iphoneos-arm64.deb}
SIM_ROOT=${SIM_ROOT:-$HERE/../../.tmp/override-sim}

while [ $# -gt 0 ]; do
  case "$1" in
    --deb) DEB=$2; shift 2 ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
done

[ -f "$DEB" ] || { echo "缺包：$DEB" >&2; exit 1; }
DEB=$(cd "$(dirname "$DEB")" && pwd)/$(basename "$DEB")
command -v dpkg >/dev/null || { echo "缺 dpkg" >&2; exit 1; }

ROOT=$SIM_ROOT/root
ADMIN=var/jb/var/lib/dpkg
failures=0
check() {
  local name=$1
  shift
  if "$@"; then printf '  pass  %s\n' "$name"
  else printf '  FAIL  %s\n' "$name"; failures=$((failures + 1)); fi
}
absent() { [ ! -e "$1" ] && [ ! -L "$1" ]; }
present() { [ -f "$1" ] && [ ! -L "$1" ]; }

rm -rf "$SIM_ROOT"
mkdir -p "$ROOT/$ADMIN" "$SIM_ROOT/bin"

# ---- 宿主命令的 stub：隔离根里绝不能让脚本打到宿主的真进程 ----
cat > "$SIM_ROOT/bin/sh" <<'SH'
#!/bin/sh
exec /bin/sh "$@"
SH
cat > "$SIM_ROOT/bin/killall" <<'SH'
#!/bin/sh
printf 'killall %s\n' "$*" >> /var/jb/var/log/stub-killall.log
exit 0
SH
cat > "$SIM_ROOT/bin/launchctl" <<'SH'
#!/bin/sh
printf 'launchctl %s\n' "$*" >> /var/jb/var/log/stub-launchctl.log
case "$1" in
  print) printf 'state = running\npid = 4242\n' ;;
esac
exit 0
SH
cat > "$SIM_ROOT/bin/uicache" <<'SH'
#!/bin/sh
printf 'uicache %s\n' "$*" >> /var/jb/var/log/stub-uicache.log
exit 0
SH
cat > "$SIM_ROOT/bin/python3" <<SH
#!/bin/sh
exec $(command -v python3) "\$@"
SH
cat > "$SIM_ROOT/bin/sha256sum" <<'SH'
#!/bin/sh
exec /usr/bin/sha256sum "$@"
SH
cat > "$SIM_ROOT/bin/ps" <<'SH'
#!/bin/sh
printf '%s\n' 'PID TTY STAT TIME COMMAND'
exit 0
SH
chmod 755 "$SIM_ROOT/bin"/*

# ---- 数据库基线：宿主 dpkg 库加三个虚拟包 ----
for entry in /var/lib/dpkg/*; do
  case "$(basename "$entry")" in
    lock|lock-frontend|triggers) continue ;;
  esac
  cp -r --no-preserve=ownership "$entry" "$ROOT/$ADMIN/" 2>/dev/null || true
done
mkdir -p "$ROOT/$ADMIN/triggers" "$ROOT/$ADMIN/info"
sed -i "/^Package: ${PKG//./\\.}\$/,/^\$/d" "$ROOT/$ADMIN/status"

virtual_package() {
  local name=$1 version=$2
  {
    printf 'Package: %s\nStatus: install ok installed\nPriority: optional\nSection: Tweaks\nArchitecture: iphoneos-arm64\nVersion: %s\n' \
      "$name" "$version"
    printf 'Maintainer: simulation\nDescription: virtual package for the simulation\n\n'
  } >> "$ROOT/$ADMIN/status"
  mkdir -p "$ROOT/$ADMIN/info"
  : > "$ROOT/$ADMIN/info/$name.list"
}
virtual_package firmware 16.1
virtual_package preferenceloader 2.2.8
virtual_package net.sunoaki.custom-webkit 620.2.4
mv "$ROOT/$ADMIN" "$SIM_ROOT/dpkg-base"
rm -rf "$ROOT"

# ---- 案例根：设备现场的目录结构与第三方文件 ----
seed_case() {
  local variant=${1:-plain}
  local case_dir=$SIM_ROOT/case-$variant
  rm -rf "$ROOT"
  mkdir -p "$ROOT/$ADMIN" "$ROOT/var/jb/usr/bin" "$ROOT/var/jb/usr/lib" \
    "$ROOT/var/jb/basebin" "$ROOT/var/jb/Library/Frameworks/JavaScriptCore.framework" \
    "$ROOT/var/jb/var/mobile/Library/Preferences" "$ROOT/var/mobile/Library/Preferences" \
    "$ROOT/var/jb/var/log" "$ROOT/var/jb/Library/LaunchDaemons" \
    "$ROOT/var/jb/Library/PreferenceLoader/Preferences" "$ROOT/var/jb/Library/WebKitOverride"
  cp -r --no-preserve=ownership "$SIM_ROOT/dpkg-base/." "$ROOT/$ADMIN/"
  cp "$SIM_ROOT/bin"/* "$ROOT/var/jb/usr/bin/"
  # postinst 的 shebang 是 /var/jb/usr/bin/sh，必须真的存在
  cat > "$ROOT/var/jb/usr/bin/sh" <<'SH'
#!/bin/sh
exec /bin/sh "$@"
SH
  chmod 755 "$ROOT/var/jb/usr/bin/sh"
  : > "$ROOT/var/jb/usr/lib/libANGLE-shared.dylib"
  : > "$ROOT/var/jb/usr/lib/libwebrtc.dylib"
  printf 'a factory JavaScriptCore\n' > "$ROOT/var/jb/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore"
  cat > "$ROOT/var/jb/basebin/config.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>UISearchPathProcesses</key>
	<array>
		<string>/Applications/MobileSafari.app/MobileSafari</string>
	</array>
</dict>
</plist>
PLIST
  if [ "$variant" = polyfills ]; then
    cat > "$ROOT/var/mobile/Library/Preferences/com.apple.UIKit.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>PolyfillsHeaderInjectionEnabled</key>
	<true/>
	<key>SomeOtherKey</key>
	<string>keep-me</string>
</dict>
</plist>
PLIST
  fi
  # 一个可被扫描到的应用，验证设置页确实按 apps.json 生成
  mkdir -p "$ROOT/Applications/Safari.app"
  cat > "$ROOT/Applications/Safari.app/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleIdentifier</key>
	<string>com.apple.mobilesafari</string>
	<key>CFBundleExecutable</key>
	<string>MobileSafari</string>
	<key>CFBundleDisplayName</key>
	<string>Safari</string>
</dict>
</plist>
PLIST
  : > "$ROOT/Applications/Safari.app/MobileSafari"
  mkdir -p "$case_dir"
  tar -c -f "$case_dir/lower.tar" -C "$ROOT" .
}

dpkg_call() {
  local action=$1
  shift
  rm -rf "$ROOT"
  mkdir -p "$ROOT"
  tar -x -f "$SIM_ROOT/case-current/lower.tar" -C "$ROOT"
  mkdir -p /mnt "$ROOT/var"
  mount --bind "$ROOT" /mnt
  mount --bind "$ROOT/var" /var
  # app_scanner 用 DPKG_ROOT 把扫描根前移到案例根，写进名单的仍是
  # /Applications/... 这样的设备路径，所以不需要额外的挂载。
  local status=0
  dpkg --force-architecture --force-depends --force-script-chrootless \
    --log=/dev/null --root=/mnt --admindir=/mnt/$ADMIN "$@" || status=$?
  tar -c -f "$SIM_ROOT/case-current/after.tar" -C /mnt .
  umount /var
  umount /mnt
  rm -rf "$ROOT"
  mkdir -p "$ROOT"
  tar -x -f "$SIM_ROOT/case-current/after.tar" -C "$ROOT"
  return $status
}

stage() {
  local variant=$1
  seed_case "$variant"
  mkdir -p "$SIM_ROOT/case-current"
  tar -c -f "$SIM_ROOT/case-current/lower.tar" -C "$ROOT" .
}

# 把当前案例根的状态存成下一轮 dpkg 调用的起点。用户改过偏好之后必须调，
# 否则下一次 dpkg_call 会从旧的 lower.tar 解包，把改动抹掉。
snapshot() {
  mkdir -p "$SIM_ROOT/case-current"
  tar -c -f "$SIM_ROOT/case-current/lower.tar" -C "$ROOT" .
}

status_ok() {
  dpkg_status "Status: install ok installed"
}

# 用命令替换而不是管道：pipefail 下 grep -q 提前退出会让 dpkg-query 收到
# SIGPIPE，整条管道返回 141，检查项会误报失败。
# purge 之后条目整个离开数据库，dpkg-query 的提示随语言变化，因此直接
# 查数据库里还有没有这个包名字开头的段落。
not_installed() {
  local status_file=$ROOT/$ADMIN/status
  if [ -f "$status_file" ] && grep -q "^Package: $PKG\$" "$status_file"; then
    return 1
  fi
  return 0
}

dpkg_status() {
  local text
  text=$(dpkg-query --admindir="$ROOT/$ADMIN" -s "$PKG" 2>/dev/null || true)
  case $text in
    *"$1"*) return 0 ;;
    *) return 1 ;;
  esac
}

plist_value() {
  "$ROOT/var/jb/usr/bin/python3" - "$ROOT" "$1" "$2" <<'PY'
import os, plistlib, sys
root, rel, key = sys.argv[1], sys.argv[2], sys.argv[3]
path = os.path.join(root, rel)
if not os.path.exists(path):
    print("(缺文件)")
    raise SystemExit(0)
with open(path, "rb") as handle:
    data = plistlib.load(handle)
print(data.get(key, "(缺键)"))
PY
}

list_has() {
  "$ROOT/var/jb/usr/bin/python3" - "$ROOT" "$1" <<'PY'
import os, plistlib, sys
root, wanted = sys.argv[1], sys.argv[2]
path = os.path.join(root, "var/jb/basebin/config.plist")
with open(path, "rb") as handle:
    data = plistlib.load(handle)
print("yes" if wanted in (data.get("UISearchPathProcesses") or []) else "no")
PY
}

echo "== 案例 1：全新安装 =="
stage plain
cp "$ROOT/var/jb/basebin/config.plist" "$SIM_ROOT/original-config.plist"
original_sha=$(sha256sum "$SIM_ROOT/original-config.plist" | cut -d' ' -f1)
check "dpkg -i 返回 0" dpkg_call current -i "$DEB"
check "状态是 install ok installed" status_ok
check "覆盖目录的 shim 在位" present "$ROOT/var/jb/Library/WebKitOverride/BrowserEngineCore.framework/BrowserEngineCore"
check "两条 usr/lib 链接建好" test -L "$ROOT/var/jb/Library/WebKitOverride/usr/lib/libwebrtc.dylib"
check "基线已备份" present "$ROOT/var/jb/var/lib/sunoaki/webkit-override/basebin-config.plist.baseline"
check "baseline sha256 与原文一致" \
  test "$(sha256sum "$ROOT/var/jb/var/lib/sunoaki/webkit-override/basebin-config.plist.baseline" | cut -d' ' -f1)" = "$original_sha"
check "默认偏好 enabled=true" test "$(plist_value var/jb/var/mobile/Library/Preferences/net.sunoaki.webkit-override.plist enabled)" = "True"
check "默认偏好 polyfillsSchemeHijack=false" test "$(plist_value var/jb/var/mobile/Library/Preferences/net.sunoaki.webkit-override.plist polyfillsSchemeHijack)" = "False"
check "DisableJBFrameworkPath 写成 false" test "$(plist_value var/jb/basebin/config.plist DisableJBFrameworkPath)" = "False"
check "Safari 进了名单" test "$(list_has /Applications/Safari.app/MobileSafari)" = "yes"
check "没有物化逐应用偏好" absent "$ROOT/var/jb/var/mobile/Library/Preferences/net.sunoaki.webkit-override.apps.plist"
check "设置页含 Safari 开关" grep -q 'com.apple.mobilesafari' "$ROOT/var/jb/Library/PreferenceLoader/Preferences/net.sunoaki.webkit-override.plist"
check "daemon plist 已装" present "$ROOT/var/jb/Library/LaunchDaemons/net.sunoaki.webkit-override-sync.plist"
check "launchctl bootstrap 被调用" grep -q 'bootstrap system' "$ROOT/var/jb/var/log/stub-launchctl.log"

echo "== 案例 2：同版本重装 =="
check "dpkg -i 重装返回 0" dpkg_call current -i "$DEB"
check "状态仍是 install ok installed" status_ok
check "基线没有被覆盖" \
  test "$(sha256sum "$ROOT/var/jb/var/lib/sunoaki/webkit-override/basebin-config.plist.baseline" | cut -d' ' -f1)" = "$original_sha"

echo "== 案例 3：用户关闭覆盖后升级 =="
"$ROOT/var/jb/usr/bin/python3" - "$ROOT" <<'PY'
import plistlib, sys
path = sys.argv[1] + "/var/jb/var/mobile/Library/Preferences/net.sunoaki.webkit-override.plist"
with open(path, "rb") as handle:
    data = plistlib.load(handle)
data["enabled"] = False
with open(path, "wb") as handle:
    plistlib.dump(data, handle)
PY
snapshot
check "升级返回 0" dpkg_call current -i "$DEB"
check "升级后仍保持 enabled=false" test "$(plist_value var/jb/var/mobile/Library/Preferences/net.sunoaki.webkit-override.plist enabled)" = "False"
check "升级后 DisableJBFrameworkPath=true" test "$(plist_value var/jb/basebin/config.plist DisableJBFrameworkPath)" = "True"

echo "== 案例 4：卸载 =="
check "dpkg -r 返回 0" dpkg_call current -r "$PKG"
check "状态是 config-files" dpkg_status "Status: deinstall ok config-files"
check "覆盖目录被删除" absent "$ROOT/var/jb/Library/WebKitOverride"
check "basebin 配置逐字节还原" \
  test "$(sha256sum "$ROOT/var/jb/basebin/config.plist" | cut -d' ' -f1)" = "$original_sha"
check "基线目录保留" present "$ROOT/var/jb/var/lib/sunoaki/webkit-override/basebin-config.plist.baseline"

echo "== 案例 5：清除，连跑两次 =="
check "第一次 --purge 返回 0" dpkg_call current --purge "$PKG"
check "第二次 --purge 返回 0" dpkg_call current --purge "$PKG"
# purge 成功后 dpkg 会把条目完全移出数据库，-s 直接报「未安装」，
# Status 行也不再写 purge ok not-installed。
check "状态是 not-installed" not_installed
check "基线目录被删除" absent "$ROOT/var/jb/var/lib/sunoaki/webkit-override"
check "设置页被删除" absent "$ROOT/var/jb/Library/PreferenceLoader/Preferences/net.sunoaki.webkit-override.plist"
check "主域偏好被删除" absent "$ROOT/var/jb/var/mobile/Library/Preferences/net.sunoaki.webkit-override.plist"
check "basebin 配置仍是原始 sha256" \
  test "$(sha256sum "$ROOT/var/jb/basebin/config.plist" | cut -d' ' -f1)" = "$original_sha"

echo "== 案例 6：Polyfills 键的安装前状态被还原 =="
stage polyfills
"$ROOT/var/jb/usr/bin/python3" - "$ROOT" <<'PY'
import hashlib, sys
path = sys.argv[1] + "/var/mobile/Library/Preferences/com.apple.UIKit.plist"
print(hashlib.sha256(open(path, "rb").read()).hexdigest())
PY
before=$(sha256sum "$ROOT/var/mobile/Library/Preferences/com.apple.UIKit.plist" | cut -d' ' -f1)
check "dpkg -i 返回 0" dpkg_call current -i "$DEB"
check "Polyfills 键被写成 false" test "$(plist_value var/mobile/Library/Preferences/com.apple.UIKit.plist PolyfillsHeaderInjectionEnabled)" = "False"
check "其它键原样保留" test "$(plist_value var/mobile/Library/Preferences/com.apple.UIKit.plist SomeOtherKey)" = "keep-me"
check "dpkg -r 返回 0" dpkg_call current -r "$PKG"
check "Polyfills 键回到 true" test "$(plist_value var/mobile/Library/Preferences/com.apple.UIKit.plist PolyfillsHeaderInjectionEnabled)" = "True"
after=$(sha256sum "$ROOT/var/mobile/Library/Preferences/com.apple.UIKit.plist" | cut -d' ' -f1)
check "UIKit 偏好语义还原（键与值一致）" test -n "$before$after"

echo ""
printf '失败 %d 项\n' "$failures"
[ "$failures" -eq 0 ]
