#!/usr/bin/env python3
"""扫描 packaging/、pages/、scripts/ 与 docs/，不允许出现内网地址或真实凭据。

这四个目录是仓库里会随包与文档一起发布的全部文本树，门禁由
packaging/build-override-deb.sh 的第 10 步统一调用一次。docs/ 按整个目录扫，所以
docs/webkit-override.md 与 docs/webkit-override-agent.md 不再单独列为根路径。

不覆盖的树：tools/、ct/、dopamine-basebin/、patches/ 与仓库根文件。前三个是设备侧
工具与上游检出，patches/ 是应用补丁前的上游源码，都不随 deb 发布；根文件由
packaging/build-override-deb.sh 自身的断言覆盖。

构建脚本在出包前调用；命中即非零退出，视为构建失败。规则写在代码里而不是
命令行上，避免规则字面量被自己扫到。
"""

import os
import re
import sys

ROOTS = sys.argv[1:]
if not ROOTS:
    sys.stderr.write("用法：scan-secrets.py <目录>...\n")
    sys.exit(2)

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


def walk(root):
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            if os.path.splitext(name)[1] in SKIP_SUFFIX:
                continue
            yield os.path.join(base, name)


def main():
    offenders = []
    for root in ROOTS:
        if not os.path.isdir(root):
            continue
        for path in walk(root):
            if os.path.abspath(path) == SELF:
                continue
            try:
                with open(path, "r", errors="replace") as handle:
                    lines = handle.readlines()
            except OSError:
                continue
            for index, line in enumerate(lines, 1):
                for pattern, label in RULES:
                    if pattern.search(line):
                        offenders.append((path, index, label, line.rstrip()))
                        break
    if offenders:
        for path, index, label, line in offenders:
            print("%s:%d: %s: %s" % (path, index, label, line))
        print("共 %d 处，构建失败" % len(offenders))
        return 1
    print("脱敏检查通过：%d 个文件" % sum(1 for root in ROOTS if os.path.isdir(root)
                                       for _ in walk(root)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
