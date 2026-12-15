#!/usr/bin/env python3
"""Regression tests for scripts/check-xcode-meets-tree-floor.sh.

The defect these cases pin is the pair of CI runs 49386402332 (44m32s) and 49386428831 (65m04s).
Each asked for the 626 tree 2c78fb2b073dfc40602c0080f4707063b543b8d0 and left the `xcode` input out,
so `.github/workflows/build-webkit.yml`'s default `Xcode_16.4` was selected. That tree's
Tools/Scripts/webkitdirs.pm states its own floor at :2432:

    print "Xcode 26.2 or later is required to build WebKit.\\n";

inside `checkRequiredSystemConfig()`, which prints it and returns: it never dies, never sets an exit
code, and Tools/Scripts/build-webkit calls it at :53 and carries on. Both runs therefore built for
most of an hour under a toolchain the fetched tree had already rejected, and each ended on
"error: Driver threw unknown argument: -strict-memory-safety without emitting errors. (in target
JavaScriptCore from project JavaScriptCore)" rather than on the sentence that named the real problem.

The cases, all against fixture trees because the trees are read from disk and the versions are
passed in:

  `case_older` puts the 626 floor in a fixture and asks with 16.4, the value the workflow defaults
  to. It requires exit 1, an `::error::` line, and both versions in the message, because an operator
  reading the job log has to learn which toolchain was selected and which version the tree wants.

  `case_newer` and `case_equal` ask with 27.2 and with 26.2 and require exit 0 and the OK line, so
  the gate refuses only what the tree refuses. The equal case is the boundary the tree's own
  `lt` excludes.

  `case_no_floor` is the shape of a tree that states no Xcode floor and requires SKIP with exit 0,
  so such a tag stays green.

  `case_dotted_compare` is the load-bearing one of the comparison group: a fixture that asks for
  26.2, asked with 26.10. A string sort answers `26.10 < 26.2` and would refuse a toolchain the tree
  accepts, because Perl's `v26.10 lt v26.2` is false. The case requires exit 0. `case_dotted_compare_reverse`
  pins the other direction on the same shape, 26.9 against a 26.10 floor, which a string sort would
  accept and the tree would refuse: it requires exit 1.

  `case_trailing_zero_is_lower` and `case_trailing_zero_floor_is_met` pin the pair that separates this
  gate from a zero-padding compare, measured with the repository's own Perl: `v26.2 lt v26.2.0` is
  true and `v26.2.0 lt v26.2` is false. So 26.2 against a floor of 26.2.0 must refuse (exit 1), and
  26.2.0 against a floor of 26.2 must pass (exit 0). A compare that padded the shorter side with
  zeros would answer the first pair equal and let through a toolchain the tree refuses, so reverting
  the tie-break to padding fails `case_trailing_zero_is_lower`.

  `case_osx_floor_is_not_the_xcode_floor` holds a file carrying only the OS X sentence the 626 tree
  prints six lines above the Xcode one ("OS X Yosemite v10.10.5 or later is required to build
  WebKit."), which ends in the same words. A parser that anchored on "or later is required" instead
  of "Xcode " would read 10.10.5 as the Xcode floor and accept 16.4 for the wrong reason; the case
  requires SKIP.

  `case_floor_is_read_not_hardcoded` uses a fixture that asks for 62.4, the number the M167 fixture
  uses, so a script carrying the 26.2 literal cannot pass.

  `case_no_webkitdirs` and `case_missing_worktree` require SKIP and exit 1 respectively: a tree
  without the file states no floor, and a path that is not on disk is a caller mistake that must not
  read as a tree stating nothing.

  `case_xcodebuild_read` and `case_xcodebuild_failure` cover the default path: with no
  `--xcode-version`, the script reads the selected version out of `xcodebuild -version` the way
  `determineXcodeVersion()` does, so a stub `xcodebuild` on PATH has to be believed (exit 1 on 16.4
  against a 26.2 floor) and a stub that fails has to be reported (exit 1 naming it, not SKIP).

Usage: python3 scripts/test-check-xcode-meets-tree-floor.py
"""
from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-xcode-meets-tree-floor.sh"

# The 626 checkRequiredSystemConfig(), verbatim from Tools/Scripts/webkitdirs.pm:2418-2438 including
# the OS X sentence above the Xcode one, so the reading is exercised against the shape the tree has
# rather than a reduced one.
WEBKITDIRS_626 = """\
sub checkRequiredSystemConfig
{
    if (isDarwin()) {
        chomp(my $productVersion = `sw_vers -productVersion`);
        if (eval "v$productVersion" lt v10.10.5) {
            print "*************************************************************\\n";
            print "OS X Yosemite v10.10.5 or later is required to build WebKit.\\n";
            print "You have " . $productVersion . ", thus the build will most likely fail.\\n";
            print "*************************************************************\\n";
        }
        determineXcodeVersion();
        if (eval "v$xcodeVersion" lt v26.2) {
            print "*************************************************************\\n";
            print "Xcode 26.2 or later is required to build WebKit.\\n";
            print "You have an earlier version of Xcode, thus the build will\\n";
            print "most likely fail. The latest Xcode is available from the App Store.\\n";
            print "*************************************************************\\n";
        }
    }
}
"""

# The OS X sentence alone: same trailing words as the Xcode one, no Xcode floor at all.
WEBKITDIRS_OSX_ONLY = """\
sub checkRequiredSystemConfig
{
    if (isDarwin()) {
        chomp(my $productVersion = `sw_vers -productVersion`);
        if (eval "v$productVersion" lt v10.10.5) {
            print "OS X Yosemite v10.10.5 or later is required to build WebKit.\\n";
            print "You have " . $productVersion . ", thus the build will most likely fail.\\n";
        }
    }
}
"""

# A tree that states no floor at all, the shape of a tag predating the sentence.
WEBKITDIRS_NO_FLOOR = """\
sub checkRequiredSystemConfig
{
    if (isDarwin()) {
        print "checking the system configuration\\n";
    }
}
"""


def floor_sentence(version: str) -> str:
    """The 626 shape with its floor replaced, so a hardcoded literal cannot pass."""
    return WEBKITDIRS_626.replace(
        'if (eval "v$xcodeVersion" lt v26.2) {',
        f'if (eval "v$xcodeVersion" lt v{version}) {{',
    ).replace(
        'print "Xcode 26.2 or later is required to build WebKit.\\n";',
        f'print "Xcode {version} or later is required to build WebKit.\\n";',
    )


failures: list[str] = []


def write_file(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def make_worktree(root: Path, webkitdirs: str | None) -> Path:
    worktree = root / "WebKit"
    worktree.mkdir(parents=True, exist_ok=True)
    if webkitdirs is not None:
        write_file(worktree / "Tools/Scripts/webkitdirs.pm", webkitdirs)
    return worktree


def run(worktree: Path, *extra: str, xcodebuild: Path | None = None,
        environment: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    settings = dict(os.environ)
    if environment:
        settings.update(environment)
    if xcodebuild is not None:
        settings["PATH"] = f"{xcodebuild.parent}{os.pathsep}{settings.get('PATH', '')}"
    return subprocess.run(
        ["bash", str(SCRIPT), "--worktree", str(worktree), *extra],
        capture_output=True,
        text=True,
        check=False,
        env=settings,
    )


def check(label: str, result: subprocess.CompletedProcess[str], expected_status: int,
          expected: str | tuple[str, ...], *, absent: str | tuple[str, ...] = ()) -> None:
    combined = result.stdout + result.stderr
    if result.returncode != expected_status:
        failures.append(f"{label}: exit {result.returncode}, expected {expected_status}\n{combined}")
        return
    for fragment in (expected,) if isinstance(expected, str) else expected:
        if fragment not in combined:
            failures.append(f"{label}: {fragment!r} missing from output\n{combined}")
            return
    for fragment in (absent,) if isinstance(absent, str) else absent:
        if fragment in combined:
            failures.append(f"{label}: {fragment!r} should not be in the output\n{combined}")
            return
    print(f"PASS {label}")


def case_older() -> None:
    with tempfile.TemporaryDirectory(prefix="xcode-floor-test-") as directory:
        worktree = make_worktree(Path(directory), WEBKITDIRS_626)
        result = run(worktree, "--xcode-version", "16.4", "--xcode-app", "Xcode_16.4")
    check("the Xcode 16.4 the workflow defaults to fails against the 626 floor", result, 1,
          ("::error::", "16.4", "26.2", "Xcode_16.4"),
          absent=("OK:", "SKIP:"))


def case_newer() -> None:
    with tempfile.TemporaryDirectory(prefix="xcode-floor-test-") as directory:
        worktree = make_worktree(Path(directory), WEBKITDIRS_626)
        result = run(worktree, "--xcode-version", "27.2", "--xcode-app", "Xcode_27.2")
    check("the Xcode 27.2 the 626 build uses passes", result, 0,
          ("OK:", "27.2", "26.2"),
          absent=("::error::", "SKIP:"))


def case_equal() -> None:
    with tempfile.TemporaryDirectory(prefix="xcode-floor-test-") as directory:
        worktree = make_worktree(Path(directory), WEBKITDIRS_626)
        result = run(worktree, "--xcode-version", "26.2")
    check("the floor version itself passes", result, 0,
          ("OK:", "26.2"), absent=("::error::", "SKIP:"))


def case_no_floor() -> None:
    with tempfile.TemporaryDirectory(prefix="xcode-floor-test-") as directory:
        worktree = make_worktree(Path(directory), WEBKITDIRS_NO_FLOOR)
        result = run(worktree, "--xcode-version", "16.4")
    check("a tree that states no floor skips", result, 0, ("SKIP:", "webkitdirs.pm"),
          absent=("::error::", "OK:"))


def case_dotted_compare() -> None:
    """A string sort answers 26.10 < 26.2 and would refuse a toolchain the tree accepts."""
    with tempfile.TemporaryDirectory(prefix="xcode-floor-test-") as directory:
        worktree = make_worktree(Path(directory), WEBKITDIRS_626)
        result = run(worktree, "--xcode-version", "26.10")
    check("26.10 sorts above a 26.2 floor", result, 0,
          ("OK:", "26.10", "26.2"), absent=("::error::", "SKIP:"))


def case_dotted_compare_reverse() -> None:
    """A string sort answers 26.9 > 26.10 and would accept what the tree refuses."""
    with tempfile.TemporaryDirectory(prefix="xcode-floor-test-") as directory:
        worktree = make_worktree(Path(directory), floor_sentence("26.10"))
        result = run(worktree, "--xcode-version", "26.9")
    check("26.9 sorts below a 26.10 floor", result, 1,
          ("::error::", "26.9", "26.10"), absent=("OK:", "SKIP:"))


def case_trailing_zero_is_lower() -> None:
    """Perl: v26.2 lt v26.2.0 is true, so the gate must refuse 26.2 against a 26.2.0 floor."""
    with tempfile.TemporaryDirectory(prefix="xcode-floor-test-") as directory:
        worktree = make_worktree(Path(directory), floor_sentence("26.2.0"))
        result = run(worktree, "--xcode-version", "26.2")
    check("26.2 is below a 26.2.0 floor, as Perl's v-string compare says", result, 1,
          ("::error::", "26.2", "26.2.0"), absent=("OK:", "SKIP:"))


def case_trailing_zero_floor_is_met() -> None:
    """The other direction: v26.2.0 lt v26.2 is false, so 26.2.0 meets a 26.2 floor."""
    with tempfile.TemporaryDirectory(prefix="xcode-floor-test-") as directory:
        worktree = make_worktree(Path(directory), WEBKITDIRS_626)
        result = run(worktree, "--xcode-version", "26.2.0")
    check("26.2.0 meets a 26.2 floor", result, 0,
          ("OK:", "26.2.0", "26.2"), absent=("::error::", "SKIP:"))


def case_osx_floor_is_not_the_xcode_floor() -> None:
    """The OS X sentence ends in the same words; reading it as the Xcode floor is wrong."""
    with tempfile.TemporaryDirectory(prefix="xcode-floor-test-") as directory:
        worktree = make_worktree(Path(directory), WEBKITDIRS_OSX_ONLY)
        result = run(worktree, "--xcode-version", "16.4")
    check("the OS X sentence alone is not a floor", result, 0, "SKIP:",
          absent=("::error::", "10.10.5"))


def case_floor_is_read_not_hardcoded() -> None:
    with tempfile.TemporaryDirectory(prefix="xcode-floor-test-") as directory:
        worktree = make_worktree(Path(directory), floor_sentence("62.4"))
        result = run(worktree, "--xcode-version", "27.2")
    check("a floor of 62.4 refuses 27.2, so the number came from the tree", result, 1,
          ("::error::", "62.4", "27.2"), absent=("OK:", "SKIP:"))


def case_no_webkitdirs() -> None:
    with tempfile.TemporaryDirectory(prefix="xcode-floor-test-") as directory:
        worktree = make_worktree(Path(directory), None)
        result = run(worktree, "--xcode-version", "16.4")
    check("a tree without webkitdirs.pm skips", result, 0, "SKIP:",
          absent=("::error::", "OK:"))


def case_missing_worktree() -> None:
    with tempfile.TemporaryDirectory(prefix="xcode-floor-test-") as directory:
        missing = Path(directory) / "no-such-checkout"
        result = run(missing, "--xcode-version", "16.4")
    check("a worktree that is not on disk fails naming the path", result, 1,
          ("::error::", str(missing), "is not a directory"),
          absent=("SKIP:", "OK:"))


def case_xcodebuild_read() -> None:
    """With no --xcode-version the selected version comes from xcodebuild -version."""
    with tempfile.TemporaryDirectory(prefix="xcode-floor-test-") as directory:
        root = Path(directory)
        stub = root / "bin/xcodebuild"
        write_file(stub, """\
#!/usr/bin/env bash
cat <<'EOF'
Xcode 16.4
Build version 16F6
EOF
""")
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        worktree = make_worktree(root, WEBKITDIRS_626)
        result = run(worktree, xcodebuild=stub)
    check("the default path reads the version out of xcodebuild -version", result, 1,
          ("::error::", "16.4", "26.2", "xcodebuild -version"),
          absent=("SKIP:", "OK:"))


def case_xcodebuild_failure() -> None:
    with tempfile.TemporaryDirectory(prefix="xcode-floor-test-") as directory:
        root = Path(directory)
        stub = root / "bin/xcodebuild"
        write_file(stub, """\
#!/usr/bin/env bash
echo "xcode-select: error: tool 'xcodebuild' requires Xcode" >&2
exit 1
""")
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        worktree = make_worktree(root, WEBKITDIRS_626)
        result = run(worktree, xcodebuild=stub)
    check("an xcodebuild that fails is reported, not read as a tree without a floor", result, 1,
          ("::error::", "xcodebuild -version exited non-zero", "requires Xcode"),
          absent=("SKIP:", "OK:"))


def case_two_upper_bounds() -> None:
    """A tree stating the sentence twice must not die of SIGPIPE under pipefail."""
    with tempfile.TemporaryDirectory(prefix="xcode-floor-test-") as directory:
        duplicated = WEBKITDIRS_626 + "\n// Xcode 26.4 or later is required to build WebKit.\n"
        worktree = make_worktree(Path(directory), duplicated)
        result = run(worktree, "--xcode-version", "16.4")
    check("a file stating the sentence twice still refuses cleanly", result, 1,
          ("::error::", "16.4", "26.2"), absent=("SKIP:", "OK:"))


def case_usage() -> None:
    result = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, check=False)
    check("a call with no --worktree is a usage error", result, 2, "--worktree is required")
    result = subprocess.run(["bash", str(SCRIPT), "--help"], capture_output=True, text=True,
                            check=False)
    check("--help documents every argument", result, 0,
          ("--worktree", "--xcode-version", "--xcode-app"))


def main() -> int:
    case_older()
    case_newer()
    case_equal()
    case_no_floor()
    case_dotted_compare()
    case_dotted_compare_reverse()
    case_trailing_zero_is_lower()
    case_trailing_zero_floor_is_met()
    case_osx_floor_is_not_the_xcode_floor()
    case_floor_is_read_not_hardcoded()
    case_no_webkitdirs()
    case_missing_worktree()
    case_xcodebuild_read()
    case_xcodebuild_failure()
    case_two_upper_bounds()
    case_usage()

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
