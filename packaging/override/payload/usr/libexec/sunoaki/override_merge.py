#!/var/jb/usr/bin/python3
"""net.sunoaki.webkit-override 的共用规则。

设置页生成、守护进程应用、安装脚本写默认值都从这里取规则，避免三处各写
一份而产生分歧。三个函数在全仓库各只存在一份：

    default_for()              用户的开关从没碰过时，这个应用该不该勾选
    effective_applications()   apps.json 与偏好域合并成生效名单
    write_polyfills_flag()     写 com.apple.UIKit 域那个键的唯一实现
"""

import json
import os
import plistlib
import pwd
import grp
import shutil
import subprocess
import tempfile

JB_ROOT = "/var/jb"
STATE_DIR = JB_ROOT + "/var/lib/sunoaki/webkit-override"
APPS_JSON = STATE_DIR + "/apps.json"
BASEBIN_CONFIG = JB_ROOT + "/basebin/config.plist"
OVERRIDE_DIR = JB_ROOT + "/Library/WebKitOverride"
PREFS_DIR = JB_ROOT + "/var/mobile/Library/Preferences"
MAIN_PREFS = PREFS_DIR + "/net.sunoaki.webkit-override.plist"
APPS_PREFS = PREFS_DIR + "/net.sunoaki.webkit-override.apps.plist"
SETTINGS_PLIST = (
    JB_ROOT + "/Library/PreferenceLoader/Preferences/net.sunoaki.webkit-override.plist"
)
UIKIT_PREFS = "/var/mobile/Library/Preferences/com.apple.UIKit.plist"
KILLALL = JB_ROOT + "/usr/bin/killall"
PYTHON = JB_ROOT + "/usr/bin/python3"

MAIN_DOMAIN = "net.sunoaki.webkit-override"
APPS_DOMAIN = "net.sunoaki.webkit-override.apps"
NOTIFICATION = "net.sunoaki.webkit-override/preferencesChanged"
TITLE = "WebKit 覆盖"

SEARCH_KEY = "UISearchPathProcesses"
HELPER_KEY = "WebKitHelperProcesses"
DISABLE_KEY = "DisableJBFrameworkPath"
POLYFILLS_KEY = "PolyfillsHeaderInjectionEnabled"

# systemhook 只给这份名单里的 helper 进程注入框架搜索路径。名单是四个 XPC
# 服务可执行文件的真身路径，与 UI 名单各自独立：UI 进程不在 UISearchPathProcesses
# 里时，它的 helper 也不在这里，两端就都跑系统自带的 WebKit。
HELPER_NAMES = ("GPU", "Networking", "WebContent", "WebContent.CaptivePortal")
HELPER_TAIL = (
    "/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.%s.xpc/com.apple.WebKit.%s"
)


def helper_paths():
    """四个 helper 可执行文件的真身路径。

    /var/jb 是符号链接，realpath 把路径展开成 preboot 下 procursus 目录里的
    实际位置。launchd 可能以 /System/Library、cryptex 或这个目录为根启动同一个
    helper，systemhook 比较的是从 /WebKit.framework 起的尾部，所以任一种根都
    能匹配。
    """
    return [
        os.path.realpath(JB_ROOT + HELPER_TAIL % (name, name))
        for name in HELPER_NAMES
    ]

BROWSER_BUNDLES = (
    "com.apple.mobilesafari",
    "com.apple.SafariViewService",
    "com.google.chrome.ios",
    "com.google.chrome.ios.canary",
    "com.brave.ios.browser",
    "com.microsoft.edgemac",
    "org.mozilla.ios.Firefox",
    "com.operasoftware.OperaMini",
    "com.operasoftware.Opera",
    "com.duckduckgo.mobile.ios",
    "company.thebrowser.Browser",
    "com.vivaldi.Vivaldi",
)

BROWSER_NAME_HINTS = (
    "safari",
    "chrome",
    "chromium",
    "firefox",
    "edge",
    "brave",
    "opera",
    "duckduckgo",
    "vivaldi",
    "arc",
    "browser",
)


def default_for(bundle_id, name):
    """缺键等于跟随默认，默认全开；只有显式 false 才关闭。

    apps.json 收录应用包与包内 PlugIns 下的扩展，每个条目是「自己的 bundle
    id 配上自己的可执行路径」，扩展不会借宿主的 id 进名单。默认值对两者一视
    同仁，全局 hook 由 basebin 的 DisableJBFrameworkPath 控制。
    """
    return True


def effective_applications(apps, overrides):
    """apps.json 里每个应用的实际生效值。

    偏好域里存在该 bundle id 的键就用键值，缺键表示「用默认值」。
    """
    result = {}
    for bundle_id in apps:
        if bundle_id in overrides:
            result[bundle_id] = bool(overrides[bundle_id])
        else:
            result[bundle_id] = default_for(bundle_id, apps[bundle_id].get("name", ""))
    return result


def sort_key(bundle_id, info):
    """浏览器排最前，其余按显示名。"""
    is_browser = info.get("isBrowser")
    if is_browser is None:
        label = (info.get("displayName") or info.get("name") or "").lower()
        is_browser = bundle_id in BROWSER_BUNDLES or any(
            hint in label for hint in BROWSER_NAME_HINTS
        )
    label = info.get("displayName") or info.get("name") or bundle_id
    return (0 if is_browser else 1, label.lower(), bundle_id)


def describe_counts(apps, overrides):
    """返回 (生效数, 收录数, 显式关闭数)。"""
    effective = effective_applications(apps, overrides)
    enabled_count = sum(1 for value in effective.values() if value)
    disabled_count = sum(
        1
        for bundle_id in apps
        if bundle_id in overrides and not overrides[bundle_id]
    )
    return enabled_count, len(apps), disabled_count


def plist_format(path):
    try:
        with open(path, "rb") as handle:
            head = handle.read(8)
    except OSError:
        return plistlib.FMT_XML
    if head == b"bplist00":
        return plistlib.FMT_BINARY
    return plistlib.FMT_XML


def read_plist(path):
    if not os.path.exists(path):
        return {}
    with open(path, "rb") as handle:
        return plistlib.load(handle)


def _resolve_owner(owner):
    if not owner:
        return None
    user, group = owner
    try:
        uid = pwd.getpwnam(user).pw_uid
    except KeyError:
        return None
    try:
        gid = grp.getgrnam(group).gr_gid
    except KeyError:
        gid = -1
    return (uid, gid)


def write_plist(path, data, owner=None):
    """原子写入 plist，保留原文件的权限与属主。"""
    directory = os.path.dirname(path)
    if not os.path.isdir(directory):
        os.makedirs(directory)
    fmt = plist_format(path)
    previous = None
    try:
        previous = os.stat(path)
    except OSError:
        previous = None
    handle, temp_path = tempfile.mkstemp(dir=directory, prefix=".sunoaki-", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as stream:
            plistlib.dump(data, stream, fmt=fmt)
        if previous is not None:
            os.chmod(temp_path, previous.st_mode & 0o7777)
            try:
                os.chown(temp_path, previous.st_uid, previous.st_gid)
            except OSError:
                pass
        else:
            os.chmod(temp_path, 0o644)
            resolved = _resolve_owner(owner)
            if resolved is not None:
                try:
                    os.chown(temp_path, resolved[0], resolved[1])
                except OSError:
                    pass
        os.replace(temp_path, path)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def write_json(path, data):
    directory = os.path.dirname(path)
    if not os.path.isdir(directory):
        os.makedirs(directory)
    handle, temp_path = tempfile.mkstemp(dir=directory, prefix=".sunoaki-", suffix=".tmp")
    try:
        with os.fdopen(handle, "w") as stream:
            json.dump(data, stream, indent=2, sort_keys=True, ensure_ascii=False)
            stream.write("\n")
        os.chmod(temp_path, 0o644)
        os.replace(temp_path, path)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def load_apps():
    if not os.path.exists(APPS_JSON):
        return {}
    with open(APPS_JSON, "r") as handle:
        raw = json.load(handle)
    if not isinstance(raw, dict):
        return {}
    return raw


def save_apps(apps):
    write_json(APPS_JSON, apps)


def selected_paths(apps, effective):
    """按生效名单拼出 UISearchPathProcesses 的内容，去重且保持稳定顺序。"""
    paths = []
    seen = set()
    for bundle_id in sorted(apps, key=lambda key: sort_key(key, apps[key])):
        if not effective.get(bundle_id):
            continue
        info = apps[bundle_id]
        candidates = info.get("paths") or [info.get("path")]
        for candidate in candidates:
            if not candidate or candidate in seen:
                continue
            seen.add(candidate)
            paths.append(candidate)
    return paths


def apply_basebin(enabled, paths):
    """把 enabled、UI 名单与 helper 名单写到 basebin/config.plist 的三个键。

    名单为空按关闭处理。关闭时 helper 名单也写空，于是每个进程都留在系统
    自带的 WebKit 上。其余键原样保留。内容相同就不写，避免无谓地扰动
    launchdhook 的 mtime 缓存。
    """
    if not enabled or not paths:
        want_disable = True
        want_paths = []
        want_helpers = []
    else:
        want_disable = False
        want_paths = list(paths)
        want_helpers = helper_paths()
    data = read_plist(BASEBIN_CONFIG)
    if (
        data.get(DISABLE_KEY) is want_disable
        and list(data.get(SEARCH_KEY) or []) == want_paths
        and list(data.get(HELPER_KEY) or []) == want_helpers
    ):
        return False
    data[DISABLE_KEY] = want_disable
    data[SEARCH_KEY] = want_paths
    data[HELPER_KEY] = want_helpers
    write_plist(BASEBIN_CONFIG, data)
    return True


def write_polyfills_flag(value):
    """写 com.apple.UIKit 的 PolyfillsHeaderInjectionEnabled，值相同就不写。

    返回是否实际写入。这个函数是全仓库唯一的写入点。
    """
    wanted = bool(value)
    data = read_plist(UIKIT_PREFS)
    current = data.get(POLYFILLS_KEY)
    if isinstance(current, bool) and current is wanted:
        return False
    data[POLYFILLS_KEY] = wanted
    write_plist(UIKIT_PREFS, data)
    return True


def kill_cfprefsd():
    if not os.path.exists(KILLALL):
        return False
    subprocess.call([KILLALL, "-9", "cfprefsd"])
    return True


def render_root_plist():
    """固定入口 plist：整页交给偏好 bundle 渲染。

    entry.bundle 一旦设置，Settings 就去找 PreferenceBundles 下同名的
    编译产物并用它的控制器渲染整页，本文件的 items 不再被读取。
    """
    return {
        "entry": {
            "cell": "PSLinkCell",
            "bundle": "WebKitOverridePrefs",
            "detail": "WKORootListController",
            "label": TITLE,
            "isController": True,
        }
    }


def refresh_settings_page():
    """写入口 plist。内容相同就不写。"""
    wanted = render_root_plist()
    current = read_plist(SETTINGS_PLIST)
    if current == wanted:
        return False
    write_plist(SETTINGS_PLIST, wanted)
    return True
