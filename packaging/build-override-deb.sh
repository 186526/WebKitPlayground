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
[ "$actual" = "$SHIM_EXPECT" ] || die "$source_path 的 sha256 是 ${actual}，期望 $SHIM_EXPECT"
mkdir -p "$(dirname "$SHIM_DEST")"
cp -f "$source_path" "$SHIM_DEST"
chmod 755 "$SHIM_DEST"
say "shim ok: $actual"

say "== 1b. 装入偏好 bundle =="
PREFS_SRC=$HERE/override/prefs
for name in WebKitOverridePrefs Info.plist expected-sha256; do
  [ -f "$PREFS_SRC/$name" ] || die "缺少 $PREFS_SRC/$name"
done
BUNDLE_DEST=$PAYLOAD/Library/PreferenceBundles/WebKitOverridePrefs.bundle
mkdir -p "$BUNDLE_DEST"
cp -f "$PREFS_SRC/WebKitOverridePrefs" "$BUNDLE_DEST/WebKitOverridePrefs"
cp -f "$PREFS_SRC/Info.plist" "$BUNDLE_DEST/Info.plist"
chmod 644 "$BUNDLE_DEST/WebKitOverridePrefs" "$BUNDLE_DEST/Info.plist"
bundle_expect=$(head -n 1 "$PREFS_SRC/expected-sha256" | awk '{print $1}')
bundle_actual=$(sha256sum "$BUNDLE_DEST/WebKitOverridePrefs" | cut -d' ' -f1)
[ "$bundle_actual" = "$bundle_expect" ] || die "偏好 bundle 的 sha256 是 ${bundle_actual}，期望 $bundle_expect"
say "偏好 bundle ok: $bundle_actual"

say "== 2. 校验符号链接 =="
for name in WebKit WebCore JavaScriptCore WebGPU WebKitLegacy; do
  link=$PAYLOAD/Library/WebKitOverride/$name.framework
  [ -L "$link" ] || die "$link 不是符号链接"
  [ "$(readlink "$link")" = "../Frameworks/$name.framework" ] || die "$link 指向 $(readlink "$link")"
done
[ -e "$PAYLOAD/Library/WebKitOverride/usr/lib" ] && die "payload 里不应出现 usr/lib，设备上的库由 Frameworks 下的五个 .framework 提供"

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

say "== 5. 读回设置页与偏好 bundle 并断言 =="
python3 - "$PAYLOAD/Library/PreferenceLoader/Preferences/net.sunoaki.webkit-override.plist" \
         "$PAYLOAD/Library/PreferenceBundles/WebKitOverridePrefs.bundle" \
         "$HERE/override/prefs/expected-sha256" \
         "$PAYLOAD" <<'PY'
import hashlib, os, plistlib, struct, sys
path, bundle_dir, expect_path, payload = sys.argv[1:5]
with open(path, "rb") as handle:
    data = plistlib.load(handle)

def check(condition, message):
    if not condition:
        raise SystemExit("设置页断言失败：%s" % message)

check(set(data) == {"entry"}, "顶层键为 %s" % sorted(data))
entry = data["entry"]
check(entry.get("cell") == "PSLinkCell", "entry.cell 不是 PSLinkCell")
check(entry.get("bundle") == "WebKitOverridePrefs", "entry.bundle 不是 WebKitOverridePrefs")
check(entry.get("detail") == "WKORootListController", "entry.detail 不是 WKORootListController")
base = os.path.basename(path)[:-len(".plist")]
check(isinstance(entry.get("label"), str) and entry["label"] and entry["label"] != base,
      "entry.label 为空或等于文件基名")
check("items" not in data and "title" not in data, "顶层含 items 或 title")

info_path = os.path.join(bundle_dir, "Info.plist")
binary_path = os.path.join(bundle_dir, "WebKitOverridePrefs")
check(os.path.isfile(info_path) and not os.path.islink(info_path), "bundle 缺 Info.plist")
check(os.path.isfile(binary_path) and not os.path.islink(binary_path), "bundle 缺 WebKitOverridePrefs")
with open(info_path, "rb") as handle:
    info = plistlib.load(handle)
check(isinstance(info.get("NSPrincipalClass"), str) and info["NSPrincipalClass"], "NSPrincipalClass 为空")
check(info.get("CFBundleExecutable") == "WebKitOverridePrefs", "CFBundleExecutable 不符")
check(info.get("CFBundlePackageType") == "BNDL", "CFBundlePackageType 不符")

with open(expect_path, "r") as handle:
    expect = handle.readline().split()[0]
with open(binary_path, "rb") as handle:
    blob = handle.read()
actual = hashlib.sha256(blob).hexdigest()
check(actual == expect, "bundle 二进制 sha256 是 %s，期望 %s" % (actual, expect))

MH_MAGIC_64 = 0xFEEDFACF
MH_CIGAM_64 = 0xCFFAEDFE
FAT_MAGIC = 0xCAFEBABE
FAT_CIGAM = 0xBEBAFECA
CPU_TYPE_ARM64 = 0x0100000C
CPU_TYPE_ARM64_32 = 0x0200000C
MH_DYLIB = 6
MH_BUNDLE = 8


def thin_header(chunk, where):
    """读 thin Mach-O 头。返回 (cputype, filetype)。"""
    head = struct.unpack("<IiiIIIII", chunk[:32])
    magic, cputype, _cpusubtype, filetype = head[:4]
    check(magic == MH_MAGIC_64, "%s 不是 MH_MAGIC_64（magic 0x%08x）" % (where, magic))
    return cputype, filetype


def check_slices(chunk, where):
    """逐条切片校验架构与类型。

    实测：设备上能在设置里加载的 bundle 全是 arm64e fat（cpusubtype 0x0 与
    0x80000002 两条切片），且都带 LC_CODE_SIGNATURE；主 agent 的实验产物
    wkoexp.bundle 是 arm64 thin、filetype 8（MH_BUNDLE）。所以判据只取
    「arm64 家族 + filetype 6 或 8」，不写死架构、不限制签名。

    这里只做形态检查，不证明产物能被 Preferences 的 dlopen 接受。那件事只能
    在设备上打开设置页验证。
    """
    magic = struct.unpack(">I", chunk[:4])[0]
    if magic not in (FAT_MAGIC, FAT_CIGAM):
        verify_one(chunk, where)
        return
    # 大端是 FAT_MAGIC（0xCAFEBABE），小端是 FAT_CIGAM（0xBEBAFECA）。切片数与
    # 切片表必须跟着同一个端序读，否则小端包会被读成天文数字并抛 struct.error。
    order = ">" if magic == FAT_MAGIC else "<"
    count = struct.unpack(order + "I", chunk[4:8])[0]
    check(count >= 1, "%s 的 fat 头里没有切片" % where)
    offset = 8
    for index in range(count):
        _cputype, _cpusub, start, size, _align = struct.unpack(order + "iiIII",
                                                               chunk[offset:offset + 20])
        verify_one(chunk[start:start + size], "%s 第 %d 条切片" % (where, index + 1))
        offset += 20


def verify_one(chunk, where):
    cputype, filetype = thin_header(chunk, where)
    check(cputype in (CPU_TYPE_ARM64, CPU_TYPE_ARM64_32),
          "%s 的 cputype 是 0x%08x" % (where, cputype))
    check(filetype in (MH_DYLIB, MH_BUNDLE), "%s 的 filetype 是 %d" % (where, filetype))


check_slices(blob, "WebKitOverridePrefs")

for root, _dirs, names in os.walk(payload):
    for name in names:
        check(not name.endswith(".png"), "载荷里有 png：%s" % os.path.join(root, name))
print("设置页与偏好 bundle 八条断言通过")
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
# 同一个源码树在同一台机器上要打出逐字节相同的包，靠三步：给 dpkg-deb 一个固定的
# SOURCE_DATE_EPOCH，把暂存树的目录权限固定下来，再把每个条目的 mtime 都改成这个值。
# 只做第一步不够：dpkg-deb 1.23.12 的手册说这个变量「used to clamp the mtime in the tar
# file entries」，也就是只把更新的时间压到该值，本来就更旧的 mtime 会原样落进 tar 头。在
# SOURCE_DATE_EPOCH=1600000000 下实测：把 override_merge.py 改成 2020-01-01 后，包从
# 40100 变成 40110 字节（cmp -l 差 5683 字节），data.tar 里这一条的 mtime 就是
# 2020-01-01；改成 2030 年则被压下、包不变。绝对大小随 epoch 变，这里只是同一时间下的对比。
#
# 默认取检出 HEAD 的提交时间：同一台机器上重复打包逐字节相同。调用方若已
# 设了 SOURCE_DATE_EPOCH 就用它的，发版时可以据此把包钉到某个时间点。git -C 向上级
# 目录找仓库，所以复制出来的 packaging/ 若落在另一个仓库里，取到的是那个仓库的提交
# 时间；只有放在任何 git 仓库之外才退回 0 并说明。0 仍然是常量，两次构建照样逐字节相同。
SOURCE_DATE_EPOCH_FALLBACK=0
if [ -z "${SOURCE_DATE_EPOCH:-}" ]; then
  if epoch_from_git=$(git -C "$REPO" log -1 --format=%ct 2>/dev/null) && [ -n "$epoch_from_git" ]; then
    SOURCE_DATE_EPOCH=$epoch_from_git
  else
    SOURCE_DATE_EPOCH=$SOURCE_DATE_EPOCH_FALLBACK
    say "提示：$REPO 里取不到提交时间，SOURCE_DATE_EPOCH 退回 $SOURCE_DATE_EPOCH"
  fi
fi
case $SOURCE_DATE_EPOCH in
  ''|*[!0-9]*) die "SOURCE_DATE_EPOCH 必须是秒数，当前是 $SOURCE_DATE_EPOCH" ;;
esac
export SOURCE_DATE_EPOCH
# 第 7 步到第 9 步的临时路径都登记在这里，由唯一的一个 EXIT trap 删除。bash 只保留
# 最后安装的那个 EXIT trap，所以第二个 trap 语句会悄悄丢掉第一个的清理，出包阶段的
# 暂存目录就会留在 /tmp 里。清理函数在 trap 安装时就已定义，后面再新增临时文件只需
# 往变量里赋值；未赋值的变量在这里展开成空串，rm -f 对空参数无动作。
STAGE=
expected=
actual_list=
cleanup() {
  rm -rf "${STAGE:-}"
  rm -f "${expected:-}" "${actual_list:-}"
}
trap cleanup EXIT
STAGE=$(mktemp -d)
cp -a "$HERE/override/DEBIAN" "$STAGE/DEBIAN"
# 设备是 rootless 布局：包内路径带 var/jb 前缀。payload 里不写 var/，因为设备上
# 的安装位置就是 /var/jb/var/...，这段前缀由打包这一步统一拼上。
mkdir -p "$STAGE/var/jb"
cp -a "$PAYLOAD/." "$STAGE/var/jb/"
# Installed-Size 由载荷算出来，不再手写：把暂存载荷里每个普通文件的字节数相加，再整体向上取整
# 到 KiB。公式只读文件大小，不读块数、目录自身大小和权限位，所以同一棵载荷在任何文件系统、任何
# umask 下都得到同一个值。块数不能用：同一棵树 du -sk 在 tmpfs 上读 196 KiB、在 btrfs 上读
# 216 KiB，写进 control 会让同一个检出在不同机器上打出不同的包。向上取整只做一次，逐文件取整会
# 多算 5 KiB（178 对 173）。这一行排在 chmod 与 touch 之前，权限位与 mtime 由后面两步统一。
#
# 写法要在 macOS 上也成立：BSD find 没有 -printf，BSD sed 的 -i 要求扩展名参数，两者都会让
# 这一步在 .github/workflows/build-webkit.yml 的 macos-15 上失败。求和改用 coreutils 的
# stat（这个脚本本来就依赖它，第 7 步末尾用 stat -c %s 读包大小，CI 的 gnubin 里有它），
# 写入改成写临时文件再 mv 替换；紧随其后的 chmod 644 把权限定回原样。
INSTALLED_SIZE=$(find "$STAGE/var/jb" -type f -exec stat -c %s {} + \
  | awk '{sum += $1} END {print int((sum + 1023) / 1024)}')
sed "s/^Installed-Size: .*/Installed-Size: $INSTALLED_SIZE/" "$STAGE/DEBIAN/control" \
  > "$STAGE/DEBIAN/control.new"
mv -f "$STAGE/DEBIAN/control.new" "$STAGE/DEBIAN/control"
# 维护脚本必须可执行；plist 与普通文件被 launchd 要求不能有组写位，
# 否则 bootstrap 返回 122。仓库里的权限位可能带着 664，这里统一收紧。
chmod 755 "$STAGE"/DEBIAN/postinst "$STAGE"/DEBIAN/prerm "$STAGE"/DEBIAN/postrm
chmod 644 "$STAGE/DEBIAN/control"
find "$STAGE/var/jb" -type f -exec chmod 644 {} +
find "$STAGE/var/jb" -type f \( -name 'webkit-override-*' -o -name '*.py' \) -exec chmod 755 {} +
find "$STAGE/var/jb" -type f -perm -u+x -exec chmod 755 {} +
chmod 644 "$STAGE/var/jb/Library/PreferenceBundles/WebKitOverridePrefs.bundle/WebKitOverridePrefs"
# 目录权限也要固定：上面的 mktemp -d 与 cp -a 让暂存树继承构建时的 umask，`-type d` 不在
# 上面那几条 chmod 的范围内，于是同一棵树在不同 umask 下打出不同的包。在
# SOURCE_DATE_EPOCH=1600000000 与 18 个花括号都到位之后实测：去掉这一行，022、077、002、027
# 四种 umask 各给一个包（40114、40112、40110、40116 字节），彼此只差目录条目的权限位；加上
# 这一行后四种都是 40100 字节、同一个 sha256。归档根条目也从 mktemp -d 的 700 变成 755。
# scripts/package-webkit-device-deb.sh 对设备包做同样的事。
find "$STAGE" -type d -exec chmod 0755 {} +
# 符号链接的权限位也要单独固定：暂存树里那五条 Library/WebKitOverride/<name>.framework 是链接，
# `-type f` 与 `-type d` 都不匹配它们，于是链接自己的权限位原样落进 tar 头。Linux 的 lstat 对
# 符号链接恒报 0777，同一棵树在任何 umask 下都一样；macOS 的 APFS 保存链接自身的权限位，而
# `cp -a` 在目标处新建链接时用的是这次构建的 umask，-p 不回填链接的权限位，所以同一棵树在
# umask 022、077、002 下分别给出 0755、0700、0775。macos-15 运行 49369162718 就是这样失败的：
# 三种 umask 一个 Installed-Size、一个字节数、三个 sha256，逐条比对时第一条差异是
# ./var/jb/Library/WebKitOverride/JavaScriptCore.framework 的 type=b'2'（符号链接）与 mode，
# 022 下 0755、077 下 0700、002 下 0775。
# -h 必须有：不带 -h 的 chmod 解引用链接，去改 ../Frameworks/<name>.framework，那五个目标在
# 构建机上不存在，chmod 每一条都报 No such file or directory，find -exec 返回非零，set -e 中止。
# 0777 与 Linux 上 lstat 的读数相同，这一行在 Linux 上不改任何字节，两个平台的同一条目一致。
find "$STAGE" -type l -exec chmod -h 0777 {} +
# 上面两条 cp 把源码树的 mtime 一起带进暂存树，这一行把它们全部改成同一个时间。
# -h 必须带上：载荷里有五条指向 Frameworks 的符号链接，不带 -h 的 touch 会去改链接的
# 目标，而那个目标在构建机上不存在，touch 报 No such file or directory，find -exec
# 返回非零，set -e 在第 7 步中止，一个包也不会产出。
find "$STAGE" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
dpkg-deb --build --root-owner-group -Zgzip "$STAGE" "$DEB" >/dev/null
say "$(basename "$DEB") $(stat -c %s "$DEB") 字节"

say "== 8. 读回路径集合 =="
expected=$(mktemp)
actual_list=$(mktemp)
cat > "$expected" <<'LIST'
./var/jb/Library/LaunchDaemons/net.sunoaki.webkit-override-sync.plist
./var/jb/Library/PreferenceBundles/WebKitOverridePrefs.bundle/Info.plist
./var/jb/Library/PreferenceBundles/WebKitOverridePrefs.bundle/WebKitOverridePrefs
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
    *) die "$path 权限是 ${mode}，必须是 -rw-r--r--" ;;
  esac
done
for path in ./var/jb/usr/libexec/sunoaki/webkit-override-sync \
            ./var/jb/usr/libexec/sunoaki/webkit-override-apps \
            ./var/jb/usr/libexec/sunoaki/webkit-override-status; do
  mode=$(dpkg-deb -c "$DEB" | awk -v p="$path" '$6 == p {print $1}')
  case $mode in
    -rwxr-xr-x) ;;
    *) die "$path 权限是 ${mode}，必须是 -rwxr-xr-x" ;;
  esac
done
bundle_bin=./var/jb/Library/PreferenceBundles/WebKitOverridePrefs.bundle/WebKitOverridePrefs
mode=$(dpkg-deb -c "$DEB" | awk -v p="$bundle_bin" '$6 == p {print $1}')
case $mode in
  -rw-r--r--) ;;
  *) die "$bundle_bin 权限是 ${mode}，必须是 -rw-r--r--" ;;
esac
say "包的权限位符合 launchd 与入口脚本要求"

say "== 9. 校验 Depends 字面量与 Installed-Size =="
depends=$(dpkg-deb -f "$DEB" Depends)
case "$depends" in
  *"net.sunoaki.custom-webkit | com.82flex.custom-webkit"*) ;;
  *) die "Depends 缺少备选依赖：$depends" ;;
esac
say "Depends: $depends"
# Installed-Size 两边都要对：暂存的 control（dpkg-deb 逐字节收进 control.tar.gz 的那份）必须
# 等于暂存载荷算出来的值，也必须等于仓库里 packaging/override/DEBIAN/control 声明的那一行。
# 这里不调 dpkg-deb -f 读回：scripts/test-build-override-deb-temp.py 用替身顶替 dpkg-deb，
# 替身对任何 -f 都只回 Depends 那一行，读回会把每个构建都判成失败。读真实 deb 的字段由
# scripts/test-build-override-deb-installed-size.py 覆盖，那一次构建用的是宿主真正的 dpkg-deb。
installed_size=$(sed -n 's/^Installed-Size: //p' "$STAGE/DEBIAN/control")
computed_size=$(find "$STAGE/var/jb" -type f -exec stat -c %s {} + \
  | awk '{sum += $1} END {print int((sum + 1023) / 1024)}')
declared_size=$(sed -n 's/^Installed-Size: //p' "$HERE/override/DEBIAN/control")
[ "$installed_size" = "$computed_size" ] \
  || die "包里的 Installed-Size 是 ${installed_size}，暂存载荷算出来是 $computed_size KiB"
[ "$installed_size" = "$declared_size" ] \
  || die "包里的 Installed-Size 是 ${installed_size}，packaging/override/DEBIAN/control 声明的是 $declared_size"
say "Installed-Size: ${installed_size}（暂存载荷算出 ${computed_size}）"

say "== 10. 脱敏检查 =="
# 退出码 1 是有命中，2 是检查本身没跑起来（根路径不存在或一个文件也没扫到）。两者都停
# 构建，分开报是为了让人知道该清内容还是该修调用。四个根路径覆盖会随包发布的全部文本树：
# docs/ 整体在范围内，所以两份 override 文档不再单独列。
# 这一步排在第 7 步出包、第 8 和第 9 步读回之后，所以失败时 $DEB 已经在输出目录里，只是
# 没有通过检查：脚本不删它，由失败信息点明路径，免得它被当成可发布的产物。
scan_status=0
python3 "$HERE/scan-secrets.py" "$HERE" "$REPO/pages" "$REPO/scripts" "$REPO/docs" \
  || scan_status=$?
case "$scan_status" in
  0) ;;
  1) die "脱敏检查命中，包已建出但没有通过检查：$DEB" ;;
  *) die "脱敏检查没有跑起来（退出码 ${scan_status}），包已建出但没有通过检查：$DEB" ;;
esac

say ""
say "包：$DEB"
