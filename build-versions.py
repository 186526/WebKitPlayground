#!/usr/bin/env python3
"""把 WebKit 的 releases/Apple/*-iOS-* tag 转成版本区间数据。

    python3 pages/build-versions.py --repo /path/to/webkit > pages/versions.json

探针各对应一项 JS 或 WASM 能力，逐 tag 读文件匹配字符串。判据是
「源码里有实现」，不等于运行时默认启用；站点上必须把这句写出来。

探针按首次出现的 iOS 版本升序排列，相邻探针之间覆盖 iOS 15.4 / 16.0 /
16.4 / 17.0 / 17.4 / 18.0 / 18.2 这几个分界。函数体用 builtins/*.js 里
长期存在的定义，不依赖 OptionsList.h 的默认值：特性正式发布后对应选项会被
删除，用默认值判会得到「true 之后又变 false」的非单调特征。

--repo 没有默认值：本机的克隆路径不写进仓库。
"""

import argparse
import datetime
import json
import os
import re
import subprocess
import sys

# 每项：键名、候选路径、匹配串。任一候选路径命中即算该 tag 有实现。
PROBES = (
    {
        "key": "structuredClone",
        "paths": ("Source/WebCore/page/WindowOrWorkerGlobalScope.idl",),
        "needle": "structuredClone",
    },
    {
        "key": "changeArrayByCopy",
        "paths": ("Source/JavaScriptCore/builtins/ArrayPrototype.js",),
        "needle": "function toReversed",
    },
    {
        "key": "toSorted",
        "paths": ("Source/JavaScriptCore/builtins/ArrayPrototype.js",),
        "needle": "function toSorted",
    },
    {
        "key": "fromAsync",
        "paths": ("Source/JavaScriptCore/builtins/ArrayConstructor.js",),
        "needle": "function fromAsync",
    },
    {
        "key": "groupBy",
        "paths": ("Source/JavaScriptCore/builtins/ObjectConstructor.js",),
        "needle": "function groupBy",
    },
    {
        "key": "setUnion",
        "paths": ("Source/JavaScriptCore/builtins/SetPrototype.js",),
        "needle": "function union",
    },
    {
        "key": "withResolvers",
        "paths": ("Source/JavaScriptCore/builtins/PromiseConstructor.js",),
        "needle": "function withResolvers",
    },
    {
        "key": "arrayBufferTransfer",
        "paths": ("Source/JavaScriptCore/runtime/JSArrayBufferPrototype.cpp",),
        "needle": "JSC_DEFINE_HOST_FUNCTION(arrayBufferProtoFuncTransferToFixedLength",
    },
    {
        "key": "promiseTry",
        "paths": ("Source/JavaScriptCore/builtins/PromiseConstructor.js",),
        "needle": "function try",
    },
    {
        "key": "regExpEscape",
        "paths": ("Source/JavaScriptCore/runtime/OptionsList.h",),
        "needle": "RegExpEscape",
    },
    {
        "key": "float16Array",
        "paths": ("Source/JavaScriptCore/runtime/OptionsList.h",),
        "needle": "Float16Array",
    },
    {
        "key": "iterHelpers",
        "paths": ("Source/JavaScriptCore/runtime/OptionsList.h",),
        "needle": "IteratorHelpers",
    },
)

# 16.3 及更早把版本号放在 JavaScriptCore 自己的 Configurations 下，
# 16.4 起统一到仓库根的 Configurations。
VERSION_PATHS = (
    "Source/JavaScriptCore/Configurations/Version.xcconfig",
    "Configurations/Version.xcconfig",
)

TAG_PATTERN = "releases/Apple/*-iOS-*"


def git(repo, *args):
    return subprocess.run(
        ("git", "-C", repo) + args,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ).stdout


def list_tags(repo):
    # 不是 git 仓库时 git 直接返回 128，先把它当成「没有 tag」处理，
    # 让调用方给出同一句提示。
    result = subprocess.run(
        ("git", "-C", repo, "tag", "-l", TAG_PATTERN),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    if result.returncode != 0:
        return []
    output = result.stdout.decode("utf-8", "replace")
    return sorted(line for line in output.splitlines() if line.strip())


def read_file(repo, tag, path):
    result = subprocess.run(
        ("git", "-C", repo, "cat-file", "-e", "%s:%s" % (tag, path)),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if result.returncode != 0:
        return None
    return git(repo, "show", "%s:%s" % (tag, path)).decode("utf-8", "replace")


def webkit_version(repo, tag):
    """取 WebKit 版本号。

    16.4 起的 Version.xcconfig 写一行 WEBKIT_VERSION；更早的版本把它拆成
    MAJOR/MINOR/TINY/MICRO/NANO 五个键。
    """
    for path in VERSION_PATHS:
        text = read_file(repo, tag, path)
        if text is None:
            continue
        match = re.search(r"^\s*WEBKIT_VERSION\s*=\s*(\S+)\s*$", text, re.MULTILINE)
        if match:
            return match.group(1)
        parts = []
        for key in ("MAJOR_VERSION", "MINOR_VERSION", "TINY_VERSION", "MICRO_VERSION", "NANO_VERSION"):
            found = re.search(
                r"^\s*%s\s*=\s*(\d+)\s*;?\s*$" % key, text, re.MULTILINE
            )
            if not found:
                parts = []
                break
            parts.append(found.group(1))
        if parts:
            return ".".join(parts)
    return None


VERSION_SUFFIX = re.compile(r"(-iPad|-iPadOS|-iPhone-14|-a)$")


def ios_version(tag):
    """从 tag 名取 iOS 版本号。

    releases/Apple/Safari-15.6,2-iOS-15.7 带逗号，按字面保留；
    15.5 系列之后有 -iPad、-a 之类的后缀，剥掉。
    """
    marker = "-iOS-"
    index = tag.rfind(marker)
    if index < 0:
        return None
    value = tag[index + len(marker):]
    while True:
        stripped = VERSION_SUFFIX.sub("", value)
        if stripped == value:
            break
        value = stripped
    return value or None


def safari_version(tag):
    """从 tag 名取 Safari 版本号。

    releases/Apple/Safari-18.2-iOS-18.2          -> 18.2
    releases/Apple/Safari-15.6,2-iOS-15.7        -> 15.6,2
    releases/Apple/Safari-16-iOS-16.0-iPhone-14  -> 16
    """
    name = tag.rsplit("/", 1)[-1]
    prefix = "Safari-"
    if not name.startswith(prefix):
        return None
    rest = name[len(prefix):]
    index = rest.find("-iOS-")
    if index < 0:
        return None
    return rest[:index] or None


def numeric_key(text):
    parts = []
    for chunk in re.split(r"[.,]", text or ""):
        if chunk.isdigit():
            parts.append(int(chunk))
        else:
            parts.append(-1)
    return tuple(parts)


def probe(repo, tag):
    features = {}
    for item in PROBES:
        found = False
        for path in item["paths"]:
            text = read_file(repo, tag, path)
            if text is not None and item["needle"] in text:
                found = True
                break
        features[item["key"]] = found
    return features


def load_macos_availability(path):
    """读 Safari 版本到 macOS 的可用性表。

    这份数据由人从 developer.apple.com 的发布说明逐条抄录，脚本不负责
    生成，也不负责联网核对。文件不存在时返回空字典，输出里就不带
    macOS 字段，站点按「没有这一维」渲染。
    """
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    return data.get("releases") or {}


def lookup_macos(table, safari):
    """把 tag 里的 Safari 版本对到发布说明的键，返回 (命中的键, 记录)。

    tag 名有两种与发布说明不一致的写法：省略末尾的 .0（Safari-17-iOS-17.0
    在发布说明里叫 17.0），以及带安全更新号（Safari-15.6.3 属于 15.6 那一版，
    Apple 不为每个小版本单发说明）。回退命中时把实际用到的键一起返回，
    站点据此标注 macOS 名单的沿用来源。
    """
    if not safari:
        return None, None
    if safari in table:
        return safari, table[safari]
    if safari + ".0" in table:
        return safari + ".0", table[safari + ".0"]
    parts = re.split(r"[.,]", safari)
    while len(parts) > 1:
        parts.pop()
        candidate = ".".join(parts)
        if candidate in table:
            return candidate, table[candidate]
    return None, None


def build(repo, macos_table=None):
    tags = list_tags(repo)
    if not tags:
        sys.stderr.write(
            "找不到 %s tag。--repo 要指向 WebKit 的克隆目录。\n" % TAG_PATTERN
        )
        raise SystemExit(1)
    macos_table = macos_table or {}
    versions = []
    for tag in tags:
        safari = safari_version(tag)
        matched, availability = lookup_macos(macos_table, safari)
        availability = availability or {}
        versions.append(
            {
                "tag": tag,
                "safari": safari,
                "ios": ios_version(tag),
                "macos": availability.get("macos") or [],
                "macosFrom": matched,
                "webkitVersion": webkit_version(repo, tag),
                "features": probe(repo, tag),
            }
        )
    versions.sort(key=lambda item: (numeric_key(item["ios"]), numeric_key(item["webkitVersion"])))
    return {
        "generatedAt": None,
        "source": {"tags": len(tags)},
        "versions": versions,
    }


def check_monotonic(versions):
    """按 iOS 版本顺序检查每个探针单调非递减，并打印首次为 true 的版本。

    违反时打印「探针 X 在 <tagA> 为 true、<tagB> 为 false，非单调」并抛
    SystemExit(1)，调用方不会写出 versions.json。
    """
    errors = []
    firsts = []
    for item in PROBES:
        key = item["key"]
        seen_true_tag = None
        first_true = None
        for entry in versions:
            value = entry["features"][key]
            if value:
                if first_true is None:
                    first_true = entry["ios"]
                seen_true_tag = entry["tag"]
            elif seen_true_tag is not None:
                errors.append(
                    "探针 %s 在 %s 为 true、%s 为 false，非单调"
                    % (key, seen_true_tag, entry["tag"])
                )
        firsts.append((key, first_true))
    if errors:
        for message in errors:
            sys.stderr.write(message + "\n")
        raise SystemExit(1)
    sys.stderr.write("探针首次为 true 的 iOS 版本：\n")
    for key, first_true in firsts:
        sys.stderr.write("  %-20s %s\n" % (key, first_true or "（从未为 true）"))


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, help="WebKit 克隆目录")
    parser.add_argument(
        "--macos",
        default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "macos-availability.json"),
        help="Safari 版本到 macOS 的可用性表，默认取同目录的 macos-availability.json",
    )
    args = parser.parse_args(argv)
    macos_table = load_macos_availability(args.macos)
    if not macos_table:
        sys.stderr.write("没有读到 %s，输出不带 macOS 字段。\n" % args.macos)
    data = build(args.repo, macos_table)
    data["generatedAt"] = datetime.datetime.now(datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    check_monotonic(data["versions"])
    json.dump(data, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
