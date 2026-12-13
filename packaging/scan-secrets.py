#!/usr/bin/env python3
"""扫描 packaging/、pages/、scripts/ 与 docs/，不允许出现内网地址或真实凭据。

这四个目录是仓库里会随包与文档一起发布的全部文本树，门禁由
packaging/build-override-deb.sh 的第 10 步统一调用一次。docs/ 按整个目录扫，
docs/webkit-override.md 与 docs/webkit-override-agent.md 因此不再单独列入根路径；
旧版把这两份文档列为根路径，但当时的扫描器对非目录的根直接跳过，它们从未被读过。

不覆盖的树：tools/、ct/、dopamine-basebin/、patches/ 与仓库根文件。前三个是设备侧
工具与上游检出，patches/ 是上游源码的补丁，都不随 deb 发布；根文件不在任何
根路径之下，门禁不读它们。

根路径可以是目录，也可以是单个文件。根路径不存在、既不是目录也不是普通文件、
或者以 - 开头（`--help` 之类）时，本脚本把事情报到 stderr 并以 2 退出，不当成
通过；所有根路径加起来一个文件也没读到时同样以 2 退出。命中规则以 1 退出。

退出码：0 读到文件且没有命中，1 有命中，2 调用本身有问题。
构建脚本在第 10 步、出包之后调用；命中时 deb 已经写出，由失败信息点明路径。
规则写在代码里而不是命令行上，避免规则字面量被自己扫到。
"""

import os
import re
import sys

RULES = [
    (re.compile(r"\b192\.168\.\d{1,3}\.\d{1,3}\b"), "内网地址 192.168.x.x"),
    (re.compile(r"\b172\.20\.10\.\d{1,3}\b"), "热点地址 172.20.10.x"),
    (re.compile(r"\b10\.\d{1,3}\.\d{1,3}\.\d{1,3}\b"), "私有地址 10.x.x.x"),
    (re.compile(r"""(?i)\b(?:sudo_?)?pass(?:word|wd)\s*=\s*['"]?[^\s'"]{6,}"""), "疑似口令赋值"),
    (re.compile(r"sudo\s+-S[^\n]*<<<"), "内联口令"),
]

SKIP_DIRS = {".git", "__pycache__", "node_modules"}
SKIP_SUFFIX = {".pyc", ".deb", ".png", ".jpg", ".woff", ".woff2"}

# The scanner's own file is exempt because its RULES list spells every pattern out. The exemption
# is by exact path, not by suffix: a suffix match also hides scripts/test-scan-secrets.py, which
# carries a planted address on purpose and must therefore be scanned like any other file.
SELF = os.path.abspath(__file__)


def bad_root(root):
    """说出 root 不能扫描的原因；能扫描时返回 None。"""
    if root.startswith("-"):
        return "根路径不能是一个选项：%s" % root
    if not os.path.exists(root):
        return "根路径不存在：%s" % root
    if not (os.path.isdir(root) or os.path.isfile(root)):
        return "根路径既不是目录也不是普通文件：%s" % root
    return None


def files_under(root):
    """列出 root 下要读的普通文件。

    目录遍历只收普通文件：包载荷里的悬空符号链接指向尚未安装的框架，没有内容可读，
    旧版在读取失败时跳过它们，这里在收集阶段就跳过，只有指名给出的根路径才要求可读。
    """
    if os.path.isfile(root):
        return [root]
    paths = []
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            path = os.path.join(base, name)
            if os.path.splitext(name)[1] in SKIP_SUFFIX or not os.path.isfile(path):
                continue
            paths.append(path)
    return paths


def offences(path, lines):
    found = []
    for index, line in enumerate(lines, 1):
        for pattern, label in RULES:
            if pattern.search(line):
                found.append((path, index, label, line.rstrip()))
                break
    return found


def scan_root(root):
    """读一个根路径下的文件，返回 (读到的文件数, 命中列表)。

    有一个文件读不了就返回 (None, None)，因为这次运行没有验完它该验的东西。
    """
    count = 0
    found = []
    for path in files_under(root):
        if os.path.abspath(path) == SELF:
            continue
        try:
            with open(path, "r", errors="replace") as handle:
                lines = handle.readlines()
        except OSError as error:
            sys.stderr.write("读不了 %s：%s\n" % (path, error))
            return None, None
        count += 1
        found.extend(offences(path, lines))
    return count, found


def breakdown(scanned):
    return "，".join("%s %d" % (root, count) for root, count in scanned)


def main():
    roots = sys.argv[1:]
    if not roots:
        sys.stderr.write("用法：scan-secrets.py <目录或文件>...\n")
        return 2
    for root in roots:
        problem = bad_root(root)
        if problem is not None:
            sys.stderr.write(problem + "\n")
            return 2

    scanned = []
    offenders = []
    for root in roots:
        count, found = scan_root(root)
        if count is None:
            return 2
        scanned.append((root, count))
        offenders.extend(found)

    if offenders:
        for path, index, label, line in offenders:
            print("%s:%d: %s: %s" % (path, index, label, line))
        print("共 %d 处，构建失败" % len(offenders))
        return 1

    total = sum(count for _, count in scanned)
    if total == 0:
        sys.stderr.write("脱敏检查一个文件也没有扫到，不能算通过\n")
        sys.stderr.write("各根路径读数：%s\n" % breakdown(scanned))
        return 2
    print("脱敏检查通过：%d 个文件（%s）" % (total, breakdown(scanned)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
