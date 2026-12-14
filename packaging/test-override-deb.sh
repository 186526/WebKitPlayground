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

# 物理路径，不保留调用方拼写里的符号链接：默认 SIM_ROOT 由 HERE 拼出来，
# 检出目录本身经链接拼写时（macOS 的 /tmp、CI 里的临时目录都这样），默认值里会
# 带一个链接之后的 `..`，判据按设计拒绝它，套件跑不起来。
HERE=$(cd "$(dirname "$0")" && pwd -P)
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

# 下面第一个动作就是 rm -rf "$SIM_ROOT"，所以 SIM_ROOT 的合法性必须先于任何
# 文件操作确认。判据放在同目录的 sim-root-guard.sh，只要 source 就能单独测试。
# shellcheck source=packaging/sim-root-guard.sh
. "$HERE/sim-root-guard.sh"
require_safe_sim_root "$SIM_ROOT" || exit 1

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

# WebKitHelperProcesses 的条目数。systemhook 只给这份名单里的 helper 注入搜索
# 路径，关闭时写空数组，所以 4 与 0 是两个可以照直核对的读数。
helper_count() {
  "$ROOT/var/jb/usr/bin/python3" - "$ROOT" <<'PY'
import os, plistlib, sys
path = os.path.join(sys.argv[1], "var/jb/basebin/config.plist")
with open(path, "rb") as handle:
    data = plistlib.load(handle)
print(len(data.get("WebKitHelperProcesses") or []))
PY
}

# plist_value 只读顶层键，入口 plist 的 bundle 在 entry 字典里，单独取一次。
entry_bundle() {
  "$ROOT/var/jb/usr/bin/python3" - "$ROOT/var/jb/Library/PreferenceLoader/Preferences/net.sunoaki.webkit-override.plist" <<'PY'
import plistlib, sys
with open(sys.argv[1], "rb") as handle:
    data = plistlib.load(handle)
print((data.get("entry") or {}).get("bundle", "(缺键)"))
PY
}

# 未写 apps 域时应生效数与收录数相等。规则模块里的路径常量写死 /var/jb，导入后
# 逐项改到测试根，否则读到的是宿主真实目录。不改常量就只能读宿主的 apps.json。
counts_equal() {
  "$ROOT/var/jb/usr/bin/python3" - "$ROOT" <<'PY'
import sys
root = sys.argv[1]
sys.path.insert(0, root + "/var/jb/usr/libexec/sunoaki")
import override_merge as om
for name, rel in (
    ("APPS_JSON", "/var/jb/var/lib/sunoaki/webkit-override/apps.json"),
    ("APPS_PREFS", "/var/jb/var/mobile/Library/Preferences/net.sunoaki.webkit-override.apps.plist"),
    ("MAIN_PREFS", "/var/jb/var/mobile/Library/Preferences/net.sunoaki.webkit-override.plist"),
    ("BASEBIN_CONFIG", "/var/jb/basebin/config.plist"),
    ("OVERRIDE_DIR", "/var/jb/Library/WebKitOverride"),
):
    setattr(om, name, root + rel)
enabled, total, _disabled = om.describe_counts(om.load_apps(), om.read_plist(om.APPS_PREFS))
print("yes" if enabled == total else "no:%d/%d" % (enabled, total))
PY
}

# ---- 案例 0：appex 归属自己，不与宿主混配 ----
# 直接调用 app_scanner 的真实函数（不用 deb 里的副本，因为 payload 里的
# scanner 才是本轮验证对象）。
echo "== 案例 0：扫描器把 appex 归到自己 =="
APPEX_CASE=$SIM_ROOT/appex-case
rm -rf "$APPEX_CASE"
WECHAT=$APPEX_CASE/Cont/App/UUID-1/WeChat.app
WECHAT_EXT=$WECHAT/PlugIns/WeChatNotificationServiceExtension.appex
mkdir -p "$WECHAT_EXT"
cat > "$WECHAT/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleIdentifier</key>
	<string>com.tencent.xin</string>
	<key>CFBundleExecutable</key>
	<string>WeChat</string>
	<key>CFBundleDisplayName</key>
	<string>WeChat</string>
</dict>
</plist>
PLIST
cat > "$WECHAT_EXT/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleIdentifier</key>
	<string>com.tencent.xin.wxext</string>
	<key>CFBundleExecutable</key>
	<string>WeChatNotificationServiceExtension</string>
	<key>CFBundleDisplayName</key>
	<string>WeChatNotificationServiceExtension</string>
</dict>
</plist>
PLIST
: > "$WECHAT/WeChat"
: > "$WECHAT_EXT/WeChatNotificationServiceExtension"

appex_scan_ok() {
  python3 - "$HERE/override/payload/usr/libexec/sunoaki" "$APPEX_CASE" <<'PY'
import os
import sys

scanner_dir, root = sys.argv[1], sys.argv[2]
sys.path.insert(0, scanner_dir)
import app_scanner

failures = []


def expect(condition, message):
    if not condition:
        failures.append(message)


wechat = os.path.join(root, "Cont/App/UUID-1/WeChat.app")
appex = os.path.join(wechat, "PlugIns/WeChatNotificationServiceExtension.appex")
wechat_exe = os.path.join(wechat, "WeChat")
appex_exe = os.path.join(appex, "WeChatNotificationServiceExtension")

expect(
    app_scanner.bundle_of_executable(wechat_exe) == wechat,
    "bundle_of_executable 没返回宿主包：%r" % app_scanner.bundle_of_executable(wechat_exe),
)
expect(
    app_scanner.bundle_of_executable(appex_exe) == appex,
    "bundle_of_executable 没返回 appex：%r" % app_scanner.bundle_of_executable(appex_exe),
)

# 运行中进程那条路径：bundle_of_executable → read_info → add_app。
running = {}
for executable in (wechat_exe, appex_exe):
    bundle = app_scanner.bundle_of_executable(executable)
    info = app_scanner.read_info(bundle)
    expect(info is not None, "read_info(%s) 失败" % bundle)
    if info is not None:
        app_scanner.add_app(running, info, executable, "running")

host = running.get("com.tencent.xin")
extension = running.get("com.tencent.xin.wxext")
expect(host is not None, "运行中扫描缺 com.tencent.xin")
expect(extension is not None, "运行中扫描缺 com.tencent.xin.wxext")
if host is not None:
    expect(host["paths"] == [wechat_exe], "宿主 paths 不纯：%r" % host["paths"])
    expect(
        not any(".appex/" in path for path in host["paths"]),
        "宿主 paths 混入 appex：%r" % host["paths"],
    )

# 静态扫描：容器根 depth 2 与 depth 1 都要看到 appex。
static_apps = {}
app_scanner.scan_root(static_apps, os.path.join(root, "Cont/App"), 2)
static_host = static_apps.get("com.tencent.xin")
static_ext = static_apps.get("com.tencent.xin.wxext")
expect(static_host is not None, "静态 depth 2 缺 com.tencent.xin")
expect(static_ext is not None, "静态 depth 2 缺 com.tencent.xin.wxext")
if static_host is not None:
    expect(
        static_host["paths"] == [wechat_exe],
        "静态宿主 paths 不纯：%r" % static_host["paths"],
    )
if static_ext is not None:
    expect(
        static_ext["paths"] == [appex_exe],
        "静态 appex paths 不纯：%r" % static_ext["paths"],
    )

if extension is not None:
    expect(extension["paths"] == [appex_exe], "appex paths 不纯：%r" % extension["paths"])

bundle_root = os.path.join(root, "Cont/App/UUID-1")
depth_one = app_scanner.collect_bundles(bundle_root, 1)
expect(wechat in depth_one, "depth 1 漏掉宿主包：%r" % depth_one)
expect(appex in depth_one, "depth 1 漏掉 appex：%r" % depth_one)

# 任何条目的每条路径都必须指向该条目自己的包。
for source_name, apps in (("running", running), ("static", static_apps)):
    for bundle_id, entry in apps.items():
        for path in entry["paths"]:
            owner = app_scanner.bundle_of_executable(path)
            owner_info = app_scanner.read_info(owner) if owner else None
            expect(
                owner_info is not None and owner_info["bundle_id"] == bundle_id,
                "%s 的 %s 路径 %s 归属 %r" % (
                    source_name,
                    bundle_id,
                    path,
                    owner_info["bundle_id"] if owner_info else None,
                ),
            )

if failures:
    for message in failures:
        sys.stdout.write("  断言失败：%s\n" % message)
    raise SystemExit(1)
print("ok")
PY
}
check "appex 与宿主各自成对" appex_scan_ok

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
check "helper 名单写满四条" test "$(helper_count)" = "4"
check "没有物化逐应用偏好" absent "$ROOT/var/jb/var/mobile/Library/Preferences/net.sunoaki.webkit-override.apps.plist"
check "入口 plist 指向偏好 bundle" test "$(entry_bundle)" = "WebKitOverridePrefs"
check "daemon plist 已装" present "$ROOT/var/jb/Library/LaunchDaemons/net.sunoaki.webkit-override-sync.plist"
check "launchctl bootstrap 被调用" grep -q 'bootstrap system' "$ROOT/var/jb/var/log/stub-launchctl.log"
check "偏好 bundle 的 Info.plist 在位" present "$ROOT/var/jb/Library/PreferenceBundles/WebKitOverridePrefs.bundle/Info.plist"
check "偏好 bundle 的二进制在位" present "$ROOT/var/jb/Library/PreferenceBundles/WebKitOverridePrefs.bundle/WebKitOverridePrefs"
check "未写 apps 域时生效数与收录数相等" test "$(counts_equal)" = "yes"

echo "== 案例 2：同版本重装 =="
# 不先存快照，重装会从案例 1 之前的 lower.tar 解包，等于又做一次全新安装：
# 基线由本次重装自己写出来，后面对基线的断言就失去了意义。
snapshot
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

echo "== 案例 3b：显式关闭的应用不进名单 =="
"$ROOT/var/jb/usr/bin/python3" - "$ROOT" <<'PY'
import plistlib, sys
path = sys.argv[1] + "/var/jb/var/mobile/Library/Preferences/net.sunoaki.webkit-override.apps.plist"
with open(path, "wb") as handle:
    plistlib.dump({"com.apple.mobilesafari": False}, handle)
PY
snapshot
check "重装返回 0" dpkg_call current -i "$DEB"
check "Safari 不在名单里" test "$(list_has /Applications/Safari.app/MobileSafari)" = "no"
check "名单空了所以 DisableJBFrameworkPath=true" test "$(plist_value var/jb/basebin/config.plist DisableJBFrameworkPath)" = "True"
check "helper 名单同时清空" test "$(helper_count)" = "0"

echo "== 案例 4：卸载 =="
check "dpkg -r 返回 0" dpkg_call current -r "$PKG"
check "状态是 config-files" dpkg_status "Status: deinstall ok config-files"
check "覆盖目录被删除" absent "$ROOT/var/jb/Library/WebKitOverride"
check "偏好 bundle 目录被删除" absent "$ROOT/var/jb/Library/PreferenceBundles/WebKitOverridePrefs.bundle"
check "basebin 配置逐字节还原" \
  test "$(sha256sum "$ROOT/var/jb/basebin/config.plist" | cut -d' ' -f1)" = "$original_sha"
check "基线目录保留" present "$ROOT/var/jb/var/lib/sunoaki/webkit-override/basebin-config.plist.baseline"

echo "== 案例 5：清除，连跑两次 =="
snapshot
check "第一次 --purge 返回 0" dpkg_call current --purge "$PKG"
# 同理：不存快照，第二次 purge 会拿第一次 purge 之前的包状态重跑，测不到
# 「已清除之后再清除一次」。
snapshot
check "第二次 --purge 返回 0" dpkg_call current --purge "$PKG"
# purge 成功后 dpkg 会把条目完全移出数据库，-s 直接报「未安装」，
# Status 行也不再写 purge ok not-installed。
check "状态是 not-installed" not_installed
check "基线目录被删除" absent "$ROOT/var/jb/var/lib/sunoaki/webkit-override"
check "设置页被删除" absent "$ROOT/var/jb/Library/PreferenceLoader/Preferences/net.sunoaki.webkit-override.plist"
check "偏好 bundle 目录被删除" absent "$ROOT/var/jb/Library/PreferenceBundles/WebKitOverridePrefs.bundle"
check "主域偏好被删除" absent "$ROOT/var/jb/var/mobile/Library/Preferences/net.sunoaki.webkit-override.plist"
check "basebin 配置仍是原始 sha256" \
  test "$(sha256sum "$ROOT/var/jb/basebin/config.plist" | cut -d' ' -f1)" = "$original_sha"

echo "== 案例 6：Polyfills 键的安装前状态被还原 =="
stage polyfills
before=$(sha256sum "$ROOT/var/mobile/Library/Preferences/com.apple.UIKit.plist" | cut -d' ' -f1)
check "dpkg -i 返回 0" dpkg_call current -i "$DEB"
check "Polyfills 键被写成 false" test "$(plist_value var/mobile/Library/Preferences/com.apple.UIKit.plist PolyfillsHeaderInjectionEnabled)" = "False"
check "其它键原样保留" test "$(plist_value var/mobile/Library/Preferences/com.apple.UIKit.plist SomeOtherKey)" = "keep-me"
# dpkg_call 每次都用 lower.tar 重建案例根，所以卸载前要先 snapshot：不存的话
# dpkg -r 解出来的是装之前的状态，数据库里没有本包，dpkg 报「没有安装该软件包」
# 直接返回 0，postrm 根本不跑，下面两条还原断言就全部空转。
snapshot
check "dpkg -r 返回 0" dpkg_call current -r "$PKG"
check "Polyfills 键回到 true" test "$(plist_value var/mobile/Library/Preferences/com.apple.UIKit.plist PolyfillsHeaderInjectionEnabled)" = "True"
after=$(sha256sum "$ROOT/var/mobile/Library/Preferences/com.apple.UIKit.plist" | cut -d' ' -f1)
# 安装前后的文件必须逐字节相同：postrm 若有任一条还原分支没走，这里就会变红。
check "UIKit 偏好文件逐字节还原" test "$after" = "$before"

echo ""
printf '失败 %d 项\n' "$failures"
[ "$failures" -eq 0 ]
