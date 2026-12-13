#!/usr/bin/env python3
"""Regression tests for packaging/scan-secrets.py.

The cases pin the two ways the pre-package gate could report a pass without having read the files
it was told to read: a root that does not exist (or is a bare flag, or is neither a directory nor
a regular file) used to be skipped silently, and the pass line counted the files walked across the
roots that did exist, so "scanned nothing" and "scanned everything cleanly" printed the same line
and exited 0.

The file-root cases pin the other half: packaging/build-override-deb.sh names
docs/webkit-override.md and docs/webkit-override-agent.md as roots, and those two documents were
dropped by the isdir test on every package build. The first file case plants a 192.168 address and
requires exit 1 naming the file; the second requires exit 0 with a scanned count of 1.

Every fixture is written into its own temporary directory, so nothing here reads the checkout, and
the checkout is never scanned by these cases.

Usage: python3 scripts/test-scan-secrets.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "packaging/scan-secrets.py"

# 192.168.1.1 is the planted address; the label the rule prints is the same text the rule carries.
OFFENDING_LINE = "host = 192.168.1.1\n"
CLEAN_LINES = "host = example.invalid\nmodel = iPad14,4\n"

failures: list[str] = []


def run(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *arguments],
        capture_output=True,
        text=True,
        check=False,
    )


def check(label: str, result: subprocess.CompletedProcess[str], expected_status: int,
          expected: str | tuple[str, ...] = (), absent: str | None = None) -> None:
    combined = result.stdout + result.stderr
    if result.returncode != expected_status:
        failures.append(f"{label}: exit {result.returncode}, expected {expected_status}\n{combined}")
        return
    for fragment in (expected,) if isinstance(expected, str) else expected:
        if fragment not in combined:
            failures.append(f"{label}: {fragment!r} missing from output\n{combined}")
            return
    if absent is not None and absent in combined:
        failures.append(f"{label}: {absent!r} should not be in the output\n{combined}")
        return
    print(f"PASS {label}")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="scan-secrets-test-") as directory:
        root = Path(directory)

        # The invocation itself is wrong: each of these used to print 脱敏检查通过：0 个文件 and
        # exit 0, which turned the gate off for the run.
        missing = root / "does-not-exist"
        check("a nonexistent root exits 2 and names it",
              run(str(missing)), 2,
              [str(missing), "根路径不存在"], "脱敏检查通过")
        check("a bare flag exits 2 instead of scanning nothing",
              run("--help"), 2, ["根路径不能是一个选项：--help"], "脱敏检查通过")
        check("a root that is neither directory nor file exits 2",
              run("/dev/null"), 2, ["/dev/null", "既不是目录也不是普通文件"], "脱敏检查通过")
        check("no root at all exits 2",
              run(), 2, "用法", "脱敏检查通过")

        # A single file root is read. This is the shape build-override-deb.sh passes at step 10
        # for the two override documents.
        offending = root / "offending.txt"
        offending.write_text(OFFENDING_LINE, encoding="utf-8")
        check("a file root with a planted 192.168 address exits 1 naming the file and line",
              run(str(offending)), 1,
              [f"{offending}:1: 内网地址 192.168.x.x", "共 1 处，构建失败"], "脱敏检查通过")

        clean = root / "clean.txt"
        clean.write_text(CLEAN_LINES, encoding="utf-8")
        check("a clean file root exits 0 with a scanned count of 1",
              run(str(clean)), 0, [f"脱敏检查通过：1 个文件（{clean} 1）"])

        # A clean directory passes and reports a non-zero count.
        clean_dir = root / "clean-dir"
        clean_dir.mkdir()
        (clean_dir / "one.txt").write_text(CLEAN_LINES, encoding="utf-8")
        (clean_dir / "two.md").write_text(CLEAN_LINES, encoding="utf-8")
        check("a clean directory exits 0 with a non-zero scanned count",
              run(str(clean_dir)), 0, [f"脱敏检查通过：2 个文件（{clean_dir} 2）"])

        dirty_dir = root / "dirty-dir"
        dirty_dir.mkdir()
        (dirty_dir / "planted.md").write_text(OFFENDING_LINE, encoding="utf-8")
        check("a directory with a planted address exits 1",
              run(str(dirty_dir)), 1,
              [f"{dirty_dir}/planted.md:1: 内网地址 192.168.x.x", "共 1 处，构建失败"],
              "脱敏检查通过")

        # Zero files scanned is a failure even though every root exists and is a directory.
        empty = root / "empty"
        empty.mkdir()
        check("a directory with no files exits 2 and reports zero scanned",
              run(str(empty)), 2,
              [f"{empty} 0", "一个文件也没有扫到"], "脱敏检查通过")

        # One root that scans files and one that scans none has to show both numbers, so a gate
        # that lost a root cannot hide behind the other's count.
        check("the passing line reports the scanned count per root",
              run(str(clean_dir), str(empty)), 0,
              [f"脱敏检查通过：2 个文件（{clean_dir} 2，{empty} 0）"])

        # scan-secrets.py is exempt from its own rules, so a root naming it alone scans zero and
        # must not report a pass.
        check("the scan-secrets.py exemption leaves zero scanned files and exits 2",
              run(str(SCRIPT)), 2, [f"{SCRIPT} 0", "一个文件也没有扫到"], "脱敏检查通过")

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
