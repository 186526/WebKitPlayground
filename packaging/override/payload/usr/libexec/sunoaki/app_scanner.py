#!/var/jb/usr/bin/python3
"""应用路径扫描，被安装脚本与守护进程共用。

两个来源：正在运行的进程（proc_pidpath 给真实路径）优先，静态枚举
/Applications 与容器根作为补充。容器路径同时产出 /var 与 /private/var 两种
前缀，因为名单比较是逐字节 strcmp，不做符号链接归一化。
"""

import ctypes
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import override_merge as om

APPLICATIONS_ROOT = "/Applications"
CONTAINER_ROOT = "/private/var/containers/Bundle/Application"
LIBPROC = ctypes.CDLL(None, use_errno=True)
# proc_pidpath 由 Darwin 的 libproc 提供，Linux 宿主上不存在；缺失时只做静态扫描。
HAS_PIDPATH = hasattr(LIBPROC, "proc_pidpath")


def log(message):
    sys.stdout.write("%s\n" % message)
    sys.stdout.flush()


def staging_root():
    """dpkg 用 --root 安装时，维护脚本看见的是根下的树，不是真实根。

    真机上 DPKG_ROOT 为空，逻辑路径与物理路径相同。
    """
    return os.environ.get("DPKG_ROOT", "").rstrip("/")


def scan_root_path(root):
    return staging_root() + root


def logical_path(physical):
    """去掉 DPKG_ROOT 前缀，写进名单的必须是设备上的真实路径。"""
    root = staging_root()
    if root and physical.startswith(root):
        return physical[len(root):]
    return physical


def running_pids():
    pids = []
    try:
        output = subprocess.check_output(["/bin/ps", "ax"])
    except Exception as error:
        log("无法读取进程表：%s" % error)
        return pids
    for line in output.decode("utf-8", "replace").splitlines():
        token = line.strip().split(" ")[0] if line.strip() else ""
        if token.isdigit():
            pids.append(int(token))
    return pids


def pid_path(pid):
    if not HAS_PIDPATH:
        return None
    buffer = ctypes.create_string_buffer(4096)
    length = LIBPROC.proc_pidpath(pid, buffer, ctypes.sizeof(buffer))
    if length <= 0:
        return None
    return buffer.value.decode("utf-8", "replace")


BUNDLE_SUFFIXES = (".app", ".appex")


def bundle_of_executable(path):
    """返回可执行文件所属的最内层包。

    `X.app/PlugIns/Y.appex/Y` 返回 `Y.appex`，普通应用返回 `X.app`。取最内层
    是必须的：只有扩展自己的 Info.plist 带它的 bundle id，落到宿主的 `.app`
    上会把扩展的可执行路径和宿主的 bundle id 配成一条记录。
    """
    parts = path.split("/")
    for index in range(len(parts) - 1, 0, -1):
        if parts[index].endswith(BUNDLE_SUFFIXES):
            return "/".join(parts[: index + 1])
    return None


def read_info(bundle_path):
    try:
        info = om.read_plist(bundle_path + "/Info.plist")
    except Exception as error:
        log("跳过 %s：Info.plist 解析失败（%s）" % (bundle_path, error))
        return None
    bundle_id = info.get("CFBundleIdentifier")
    if not isinstance(bundle_id, str) or not bundle_id:
        log("跳过 %s：没有 CFBundleIdentifier" % bundle_path)
        return None
    executable = info.get("CFBundleExecutable")
    if not isinstance(executable, str) or not executable:
        log("跳过 %s：没有 CFBundleExecutable" % bundle_path)
        return None
    display_name = info.get("CFBundleDisplayName") or info.get("CFBundleName") or bundle_id
    is_browser = bundle_id in om.BROWSER_BUNDLES or any(
        hint in display_name.lower() for hint in om.BROWSER_NAME_HINTS
    )
    return {
        "bundle_id": bundle_id,
        "name": display_name,
        "executable": executable,
        "displayName": display_name,
        "isBrowser": is_browser,
    }


def path_variants(executable_path):
    variants = [executable_path]
    if executable_path.startswith("/private/var/"):
        variants.append(executable_path[len("/private"):])
    elif executable_path.startswith("/var/"):
        variants.append("/private" + executable_path)
    return variants


def add_app(apps, info, executable_path, source):
    bundle_id = info["bundle_id"]
    entry = apps.get(bundle_id)
    wanted = path_variants(executable_path)
    if entry is None:
        apps[bundle_id] = {
            "name": info["displayName"],
            "displayName": info["displayName"],
            "isBrowser": info["isBrowser"],
            "path": executable_path,
            "paths": wanted,
            "source": source,
        }
        return
    if source == "running" and entry.get("source") != "running":
        entry["source"] = source
        entry["name"] = info["displayName"]
        entry["displayName"] = info["displayName"]
        entry["isBrowser"] = info["isBrowser"]
        entry["path"] = executable_path
        entry["paths"] = wanted
        return
    if entry.get("source") == "running" and source != "running":
        return
    entry["name"] = info["displayName"]
    entry["displayName"] = info["displayName"]
    entry["isBrowser"] = info["isBrowser"]
    for variant in wanted:
        if variant not in entry["paths"]:
            entry["paths"].append(variant)


def scan_running(apps):
    if not HAS_PIDPATH:
        log("当前环境没有 proc_pidpath，只做静态扫描")
        return
    found = 0
    for pid in running_pids():
        path = pid_path(pid)
        if not path or not path.startswith("/"):
            continue
        bundle = bundle_of_executable(path)
        if bundle is None:
            continue
        info = read_info(bundle)
        if info is None:
            continue
        add_app(apps, info, path, "running")
        found += 1
    log("运行中的进程命中 %d 个应用路径" % found)


def extensions_of(bundle_path):
    """列出包内 PlugIns 下的 .appex，按路径排序。"""
    plugin_dir = os.path.join(bundle_path, "PlugIns")
    if not os.path.isdir(plugin_dir):
        return []
    try:
        entries = sorted(os.listdir(plugin_dir))
    except OSError as error:
        log("无法读取 %s：%s" % (plugin_dir, error))
        return []
    return [
        os.path.join(plugin_dir, entry)
        for entry in entries
        if entry.endswith(".appex")
    ]


def bundles_in(directory):
    """directory 下一层的每个 .app 及它 PlugIns 里的 .appex。"""
    try:
        entries = sorted(os.listdir(directory))
    except OSError as error:
        log("无法读取 %s：%s" % (directory, error))
        return []
    found = []
    for entry in entries:
        if not entry.endswith(".app"):
            continue
        bundle = os.path.join(directory, entry)
        found.append(bundle)
        found.extend(extensions_of(bundle))
    return found


def collect_bundles(root, depth):
    """depth 1 扫 root 下一层；depth 2 再进一层的容器目录。

    两层都收录应用包内 PlugIns/*.appex，和运行中进程那边的识别口径保持
    一致：扩展的可执行路径永远与扩展自己的 bundle id 成对出现。
    """
    if not os.path.isdir(root):
        return []
    if depth == 1:
        return bundles_in(root)
    bundles = []
    try:
        containers = sorted(os.listdir(root))
    except OSError as error:
        log("无法读取 %s：%s" % (root, error))
        return bundles
    for entry in containers:
        container = os.path.join(root, entry)
        if not os.path.isdir(container):
            continue
        bundles.extend(bundles_in(container))
    return bundles


def scan_root(apps, root, depth):
    physical = scan_root_path(root)
    for bundle in collect_bundles(physical, depth):
        info = read_info(bundle)
        if info is None:
            continue
        add_app(
            apps,
            info,
            logical_path(bundle) + "/" + info["executable"],
            "scan",
        )


def scan_applications():
    apps = {}
    scan_running(apps)
    scan_root(apps, APPLICATIONS_ROOT, 1)
    scan_root(apps, CONTAINER_ROOT, 2)
    log("扫描后共 %d 个应用" % len(apps))
    return apps