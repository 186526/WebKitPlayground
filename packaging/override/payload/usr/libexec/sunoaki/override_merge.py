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
DISABLE_KEY = "DisableJBFrameworkPath"
POLYFILLS_KEY = "PolyfillsHeaderInjectionEnabled"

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
    """用户从没碰过这个应用的开关时，默认勾选与否。"""
    if bundle_id in BROWSER_BUNDLES:
        return True
    lowered = (name or "").lower()
    if "webkit" in lowered:
        return False
    for hint in BROWSER_NAME_HINTS:
        if hint in lowered:
            return True
    return False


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
    is_browser = default_for(bundle_id, info.get("name", ""))
    return (0 if is_browser else 1, (info.get("name") or bundle_id).lower(), bundle_id)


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
    """把 enabled 与名单写到 basebin/config.plist 的两个键。

    名单为空按关闭处理。其余键原样保留。内容相同就不写，避免无谓地扰动
    launchdhook 的 mtime 缓存。
    """
    if not enabled or not paths:
        want_disable = True
        want_paths = []
    else:
        want_disable = False
        want_paths = list(paths)
    data = read_plist(BASEBIN_CONFIG)
    if data.get(DISABLE_KEY) is want_disable and list(data.get(SEARCH_KEY) or []) == want_paths:
        return False
    data[DISABLE_KEY] = want_disable
    data[SEARCH_KEY] = want_paths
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


def describe_status():
    parts = []
    parts.append("覆盖目录在位" if os.path.isdir(OVERRIDE_DIR) else "覆盖目录缺失")
    prefs = read_plist(MAIN_PREFS)
    if prefs.get("enabled", True):
        parts.append("已启用")
    else:
        parts.append("已关闭")
    data = read_plist(BASEBIN_CONFIG)
    paths = data.get(SEARCH_KEY) or []
    parts.append("名单 %d 条路径" % len(paths))
    apps = load_apps()
    parts.append("已收录 %d 个应用" % len(apps))
    return " · ".join(parts)


def render_settings(apps, effective, status_text):
    """生成单文件平铺设置页。

    顶层 entry 只有 cell 与 label：带 bundle 会去 PreferenceBundles 找编译
    产物，带 detail 会要求一个真实存在的控制器类，两者都会让详情页变成空页。
    """
    post = NOTIFICATION
    items = [
        {"cell": "PSGroupCell"},
        {
            "cell": "PSSwitchCell",
            "label": "启用 18.3 WebKit",
            "defaults": MAIN_DOMAIN,
            "key": "enabled",
            "default": True,
            "PostNotification": post,
        },
        {
            "cell": "PSGroupCell",
            "footerText": "关闭后所有应用回到系统 16.1。修改后需重新打开应用。",
        },
        {"cell": "PSGroupCell", "label": "网页请求"},
        {
            "cell": "PSSwitchCell",
            "label": "Polyfills 接管网页请求",
            "defaults": MAIN_DOMAIN,
            "key": "polyfillsSchemeHijack",
            "default": False,
            "PostNotification": post,
        },
        {
            "cell": "PSGroupCell",
            "footerText": (
                "开启后 Polyfills 接管 http/https。18.3 下会让 Safari 崩溃，"
                "只在需要它补齐 JS API 时开启。"
            ),
        },
        {
            "cell": "PSGroupCell",
            "label": "应用",
            "footerText": (
                "只勾选确实要用 18.3 的应用。浏览器必须勾选："
                "界面走 16.1、渲染进程走 18.3 会跨代 IPC 崩溃。"
            ),
        },
    ]
    for bundle_id in sorted(apps, key=lambda key: sort_key(key, apps[key])):
        info = apps[bundle_id]
        items.append(
            {
                "cell": "PSSwitchCell",
                "label": info.get("name") or bundle_id,
                "defaults": APPS_DOMAIN,
                "key": bundle_id,
                "default": bool(effective.get(bundle_id, False)),
                "PostNotification": post,
            }
        )
    items.append({"cell": "PSGroupCell", "label": "状态", "footerText": status_text})
    return {
        "entry": {"cell": "PSLinkCell", "label": TITLE},
        "title": TITLE,
        "items": items,
    }


def refresh_settings_page():
    """把当前状态渲染进设置页 plist。内容相同就不写。"""
    apps = load_apps()
    overrides = read_plist(APPS_PREFS)
    effective = effective_applications(apps, overrides)
    wanted = render_settings(apps, effective, describe_status())
    current = read_plist(SETTINGS_PLIST)
    if current == wanted:
        return False
    write_plist(SETTINGS_PLIST, wanted)
    return True
