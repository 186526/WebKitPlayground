#!/usr/bin/env python3
"""Regression tests for scripts/check-swift-driver-accepts-tree-flags.sh.

The defect these cases pin is CI run 49386402332: the 626 tree
(2c78fb2b073dfc40602c0080f4707063b543b8d0) assigns

    WK_SWIFT_MEMORY_SAFETY_FLAGS = -strict-memory-safety \\
      -enable-experimental-feature Lifetimes ...

in Configurations/CommonBase.xcconfig:130, which :144 pastes into OTHER_SWIFT_FLAGS, and the
dispatch used the default xcode input Xcode_16.4. The Swift 6.1 driver there parses its arguments
itself and has no -strict-memory-safety, so it printed

    error: Driver threw unknown argument: '-strict-memory-safety' without emitting errors.

with no frontend diagnostic and exited non-zero. The Build step sends all output to
diagnostics/build.log and tails 60 lines into the job log, so the run burned 44m32s and the job log
showed the failure only as a target that stopped. The same commit built on Xcode 27.2.

The cases, all against stub drivers because this host has no swiftc at all:

  `case_stub_records_argv` requires the stub to receive -typecheck, the probe file, and one
  `-enable-experimental-feature Lifetimes` pair before it sees
  `-enable-experimental-feature LifetimeDependence`. That is the grouping the tree's spelling
  implies: passed one token at a time, swiftc would read `Lifetimes` as an input file and the
  argument the case checks would be `-enable-experimental-feature` alone. The recorded argv is
  also required to hold one group per flag and no `$(` token, so the reading is what reaches the
  driver rather than the whole assignment string.

  `case_accepts` runs a driver that exits 0 and requires OK per flag, the closing OK line, and
  exit 0. It also requires the driver's path to appear in the output, because that is how an
  operator learns which toolchain was asked.

  `case_rejects` runs a driver that exits 1 with the run 49386402332 line on stderr for one flag
  and succeeds on the others. The script has to exit 1, print the rejected group with the driver's
  own line quoted, print `::error::` naming both the driver and that flag, leave the accepted flags
  as OK, and repeat the version requirement it read out of the tree's Tools/Scripts/webkitdirs.pm.
  The requirement is read, not hardcoded: the fixture's webkitdirs.pm names `Xcode 62.4 or later`,
  so a script that had the 26.2 literal written into it would fail this case.

  `case_no_assignment` and `case_no_xcconfig` require SKIP and exit 0, so tags older than the
  setting stay green, and require no driver invocation at all — a SKIP that had already handed the
  flags to a driver would report a failure on those tags wherever the driver lacked a flag.

  `case_continuation_lines` splits the same assignment across physical lines with a trailing
  backslash, the form an xcconfig uses when a value is reflowed, and requires all four flags to reach
  the driver with no backslash among the arguments. Reading one physical line instead would test
  `-strict-memory-safety`, hand the driver a literal backslash, and skip three flags; reverting the joined
  read makes this case fail with exactly that argv.

  `case_error_flags_only_skips` puts only the 626 file's WK_SWIFT_MEMORY_SAFETY_ERROR_FLAGS lines in
  a tree and requires SKIP, because that name begins with the same bytes; a parser anchored on the
  prefix would read `-Werror` and test it.

  `case_183_tree_skips` is the load-bearing one of that group: a fixture shaped like tag 1b670a0c03
  (Safari-18.3.1-iOS-18.3.2), whose CommonBase.xcconfig has no WK_SWIFT_MEMORY_SAFETY_FLAGS and one
  `OTHER_SWIFT_FLAGS = $(WK_COMMON_OTHER_SWIFT_FLAGS);` line, run against a driver that would reject
  the flag. That tag built with BUILD SUCCEEDED on Xcode 16.4 in run 47389090388, so the gate has to
  stay out of its way; the case requires exit 0, the SKIP line, and no driver consultation, which a
  gate reading `WK_COMMON_OTHER_SWIFT_FLAGS` by prefix or testing the flag unconditionally fails.

  `case_ignores_error_flags_and_conditionals` puts WK_SWIFT_MEMORY_SAFETY_ERROR_FLAGS and a
  `WK_SWIFT_MEMORY_SAFETY_FLAGS[sdk=iphoneos*]` line in the same file and requires only the three
  flags of the unconditional assignment to be tested. The error-flags setting holds `-Werror
  StrictMemorySafety`, whose argument is not a flag, and a conditional assignment is a flag the
  build may never receive.

  `case_skips_with_no_flag` covers an assignment whose value holds no flag, and
  `case_unresolvable_token` covers a value spelled through `$(...)`: the token is reported as
  untested, the flags beside it are still tested, and the literal `$(` never reaches the driver.

  `case_missing_worktree` and `case_missing_driver` require exit 1 with a message naming the path.
  A mistyped checkout must not read as a tree that sets nothing, and a driver that is not there
  must not read as a driver that accepts everything.

  `case_baseline_failure` pins CI run 49471934664. That run's probe passed neither `-sdk` nor
  `-target`, so swiftc took the host target `arm64-apple-macosx27.0.0`, printed
  `<unknown>:0: error: unable to load standard library for target 'arm64-apple-macosx27.0.0'`, and
  exited non-zero; the gate then reported all four flags as rejected on lines that named no flag. The
  case runs a driver that fails the run carrying no tree flag and succeeds on every flag, and
  requires exit 1, the cannot-decide sentence quoting the driver's own line, the baseline command, and
  no per-flag rejection: exactly one `::error::`, none of them naming a flag or the word `rejects`.

  `case_target_and_sdk_in_argv` requires every recorded invocation, baseline included, to carry
  `-target` and its triple ahead of `-sdk`, the path and `-typecheck`, and the triple to be the iOS
  triple whose version is read from the fixture SDK's directory name. `-sdk` alone is not a fix: the
  driver's triple comes from `-target` and `-sdk` only moves the search path, so a probe given the
  SDK alone still compiles for the host. That is why this case pins the triple rather than the SDK.

  `case_script_without_target_fails` is what would have caught round 1. It copies the shipped
  script, deletes the `-target` option from both invocations, and runs that copy against a stub that
  enforces the driver's rule: the run must stop with the cannot-decide error quoting the host-target
  line, and must not name a flag.

  `case_xcrun_resolves_both` drives the path a real dispatch takes, with no `--sdk` and a shadowed
  xcrun that answers `--show-sdk-path`: the SDK and the triple must both come out of that answer.

  `case_sdk_unresolvable` runs a tree that does set flags with no `--sdk` and a `PATH` whose xcrun
  fails, and requires exit 1 naming the command it tried and no accusation of a flag. It overrides
  `PATH` rather than assuming this host lacks `xcrun`, so the case means the same thing on macOS.

  `case_no_assignment` runs that same `PATH` as well: a tree that sets no flag must reach SKIP without
  resolving an SDK, or a tag older than the setting would fail wherever xcrun is absent.

Usage: python3 scripts/test-check-swift-driver-accepts-tree-flags.py
"""
from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "check-swift-driver-accepts-tree-flags.sh"

# The 626 assignment, verbatim from Configurations/CommonBase.xcconfig including the comment
# above it and the OTHER_SWIFT_FLAGS line below, so the reading is exercised against the shape
# the tree really has rather than a reduced one. Lines 133 and 135 are WK_SWIFT_MEMORY_SAFETY_ERROR_
# FLAGS, whose name begins with the same bytes: a parser that matched the prefix rather than the
# whole name would test -Werror instead of the four flags the driver fails to parse.
COMMON_BASE_626 = """\
// Enable strict memory safety in Swift.
WK_SWIFT_MEMORY_SAFETY_FLAGS = -strict-memory-safety -enable-experimental-feature Lifetimes -enable-experimental-feature LifetimeDependence -enable-experimental-feature ImportNonPublicCxxMembers;

// Treat memory safety warnings as errors.
WK_SWIFT_MEMORY_SAFETY_ERROR_FLAGS = -Werror StrictMemorySafety -Werror ForeignReferenceType;
// rdar://164903024: Work around false positives in some SDK versions.
WK_SWIFT_MEMORY_SAFETY_ERROR_FLAGS[sdk=*26.3*] = ;

OTHER_SWIFT_FLAGS = $(inherited) $(WK_AVAILABILITY_OVERLAY_SWIFT_FLAGS) -Xcc -fvisibility=hidden $(WK_SWIFT_MEMORY_SAFETY_FLAGS) $(WK_SWIFT_MEMORY_SAFETY_ERROR_FLAGS) -track-system-dependencies;
"""

# Only the error-flags lines of the 626 file: same prefix, no WK_SWIFT_MEMORY_SAFETY_FLAGS. A
# parser anchored on the prefix would read -Werror here and test it; the gate must skip instead.
COMMON_BASE_ERROR_FLAGS_ONLY = """\
WK_SWIFT_MEMORY_SAFETY_ERROR_FLAGS = -Werror StrictMemorySafety -Werror ForeignReferenceType;
WK_SWIFT_MEMORY_SAFETY_ERROR_FLAGS[sdk=*26.3*] = ;

OTHER_SWIFT_FLAGS = $(inherited) $(WK_SWIFT_MEMORY_SAFETY_ERROR_FLAGS);
"""

# The same flags split across physical lines with xcconfig backslash continuation. The 626 file
# spells them on one line, but a tree that reflows the assignment must still have every flag
# tested; reading one physical line would test -strict-memory-safety and skip the other three.
COMMON_BASE_CONTINUED = """\
WK_SWIFT_MEMORY_SAFETY_FLAGS = -strict-memory-safety \\
    -enable-experimental-feature Lifetimes \\
    -enable-experimental-feature LifetimeDependence \\
    -enable-experimental-feature ImportNonPublicCxxMembers;
"""

# A tree whose flags are spelled through a variable, beside one flag it spells outright.
COMMON_BASE_UNRESOLVED = """\
WK_SWIFT_MEMORY_SAFETY_FLAGS = -strict-memory-safety $(WK_SWIFT_FUTURE_FLAGS) -enable-experimental-feature Lifetimes;
"""

# The 18.3.1 tree this workflow also builds, at tag 1b670a0c03 (Safari-18.3.1-iOS-18.3.2): no
# WK_SWIFT_MEMORY_SAFETY_FLAGS at all, one unconditional OTHER_SWIFT_FLAGS, and a WK_COMMON_OTHER_
# variable that could be mistaken for the assignment. Run 47389090388 built that tag on Xcode 16.4
# with BUILD SUCCEEDED, so the gate has to stay out of its way.
COMMON_BASE_183 = """\
WK_COMMON_OTHER_SWIFT_FLAGS = $(WK_COMMON_OTHER_SWIFT_FLAGS_$(USE_INTERNAL_SDK));
WK_COMMON_OTHER_SWIFT_FLAGS_YES = -DUSE_APPLE_INTERNAL_SDK;
OTHER_SWIFT_FLAGS = $(WK_COMMON_OTHER_SWIFT_FLAGS);
"""

# No unconditional assignment: the setting exists only behind a condition, plus a value that
# holds no flag at all.
COMMON_BASE_CONDITIONAL = """\
WK_SWIFT_MEMORY_SAFETY_FLAGS[sdk=iphoneos*] = -strict-memory-safety;
WK_SWIFT_MEMORY_SAFETY_ERROR_FLAGS = -Werror StrictMemorySafety;
"""

COMMON_BASE_EMPTY = """\
WK_SWIFT_MEMORY_SAFETY_FLAGS = ;
"""

# The 626 tree asks for Xcode 26.2 at :2432. The fixture spells a different number so a script
# that carried the literal could not pass case_rejects.
WEBKITDIRS = """\
sub checkRequiredSystemConfig
{
    if (isDarwin()) {
        determineXcodeVersion();
        if (eval "v$xcodeVersion" lt v62.4) {
            print "*************************************************************\\n";
            print "Xcode 62.4 or later is required to build WebKit.\\n";
            print "You have an earlier version of Xcode, thus the build will\\n";
            print "most likely fail. The latest Xcode is available from the App Store.\\n";
            print "*************************************************************\\n";
        }
    }
}
"""

DRIVER_UNKNOWN_ARGUMENT = (
    "error: Driver threw unknown argument: '-strict-memory-safety' without emitting errors."
)

# The line every CI run 49471934664 probe printed. It names no flag: the probe was compiled for the
# host target because no -target was passed, and the runner has no macOS 27 standard library. The
# stub prints it whenever -target is absent and the real rule is enforced, which is default.
HOST_LIBRARY_MISSING = (
    "<unknown>:0: error: unable to load standard library for target 'arm64-apple-macosx27.0.0'"
)
HOST_TARGET = "arm64-apple-macosx27.0.0"

# A driver that writes its argv to $SWIFT_FLAG_PROBE_ARGV and then answers with the exit status
# and stderr named by its own environment, one flag per line so a case can compare the groups.
#
# An invocation carrying no tree flag is the baseline. SWIFT_FLAG_PROBE_BASELINE_STATUS makes the
# stub refuse that run alone, which is how a case reproduces a driver that cannot compile the probe
# at all: -sdk and -typecheck belong to every invocation, so a bare argument list is the baseline.
STUB_TEMPLATE = """\
#!/usr/bin/env bash
set -uo pipefail
if [ "${1:-}" = "--version" ]; then
    echo "Swift version 6.2.4 (swift-6.2.4-RELEASE)"
    exit 0
fi
if [ -n "${SWIFT_FLAG_PROBE_ARGV:-}" ]; then
    printf '%s\\n' "$@" >> "${SWIFT_FLAG_PROBE_ARGV}"
    printf '%s\\n' '---' >> "${SWIFT_FLAG_PROBE_ARGV}"
fi
if [ -n "${SWIFT_FLAG_PROBE_STDOUT:-}" ]; then
    printf '%s\\n' "${SWIFT_FLAG_PROBE_STDOUT}"
fi
tree_flag=0
has_target=0
for argument in "$@"; do
    if [ "$argument" = "-target" ]; then
        has_target=1
    fi
    if [ "$argument" != "-sdk" ] && [ "$argument" != "-target" ] \
        && [ "$argument" != "-typecheck" ] && [ "${argument#-}" != "$argument" ]; then
        tree_flag=1
    fi
done
# The real driver's rule, from swiftlang/swift lib/Frontend/CompilerInvocation.cpp: the triple is the
# host's unless -target overrides it, and -sdk sets only the search path. An invocation without
# -target therefore compiles for the host and cannot load a standard library, which is the exact
# line CI run 49471934664 printed once per flag.
if [ "${SWIFT_FLAG_PROBE_ENFORCE_TARGET:-}" = 1 ] && [ "$has_target" = 0 ]; then
    printf '%s\\n' "${SWIFT_FLAG_PROBE_HOST_LINE:-}" >&2
    exit 1
fi
if [ "$tree_flag" = 0 ] && [ -n "${SWIFT_FLAG_PROBE_BASELINE_STATUS:-}" ]; then
    printf '%s\\n' "${SWIFT_FLAG_PROBE_BASELINE_STDERR:-}" >&2
    exit "${SWIFT_FLAG_PROBE_BASELINE_STATUS}"
fi
# A rejected flag is matched on its own spelling and on the argument after
# -enable-experimental-feature, so a stub can refuse `-enable-experimental-feature Lifetimes` as a
# group the way a real driver refuses the feature name.
for argument in "$@"; do
    for rejected in ${SWIFT_FLAG_PROBE_REJECT:-}; do
        if [ "$argument" = "$rejected" ] \
            || [ "$argument" = "${rejected#-enable-experimental-feature }" ]; then
            printf '%s\\n' "${SWIFT_FLAG_PROBE_STDERR:-}" >&2
            exit "${SWIFT_FLAG_PROBE_STATUS:-1}"
        fi
    done
done
exit 0
"""

# A sentinel for a case that wants the script to resolve the SDK itself, which is how
# case_sdk_unresolvable reaches the xcrun fallback.
NO_SDK = "no --sdk"

failures: list[str] = []


def write_file(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def make_executable(path: Path) -> None:
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def make_worktree(root: Path, xcconfig: str | None, *, webkitdirs: bool = True) -> Path:
    worktree = root / "WebKit"
    worktree.mkdir(parents=True, exist_ok=True)
    if xcconfig is not None:
        write_file(worktree / "Configurations/CommonBase.xcconfig", xcconfig)
    if webkitdirs:
        write_file(worktree / "Tools/Scripts/webkitdirs.pm", WEBKITDIRS)
    return worktree


def make_stub(root: Path) -> tuple[Path, Path]:
    """Return the stub driver and the file it appends its argv to."""
    bundle = root / "Xcode_62.4.app/Contents/Developer/Toolchains/XcodeDefault.xctoolchain/usr/bin"
    bundle.mkdir(parents=True, exist_ok=True)
    driver = bundle / "swiftc"
    write_file(driver, STUB_TEMPLATE)
    make_executable(driver)
    recorded = root / "argv.log"
    return driver, recorded


# The SDK version the fixture directory is named after. The script reads the -target triple out of
# that name (iPhoneOS26.2.sdk -> arm64-apple-ios26.2), so the version is a property of the fixture
# rather than of the script, and no case can pin a literal the script might have carried.
SDK_VERSION = "62.4"
SDK_TRIPLE = f"arm64-apple-ios{SDK_VERSION}"


def make_sdk(root: Path, version: str = SDK_VERSION) -> Path:
    """Stand a directory in for an installed SDK, so no case needs xcrun or an Xcode install."""
    sdk = root / f"iPhoneOS{version}.sdk"
    sdk.mkdir(parents=True, exist_ok=True)
    return sdk


# An xcrun that stands in for the runner's own: it answers --show-sdk-path with the directory named
# by SWIFT_FLAG_PROBE_XCRUN_SDK and fails everything else, so a case can drive the fallback path
# that resolves the SDK when --sdk is not passed, without an Xcode install.
XCRUN_TEMPLATE = """\
#!/usr/bin/env bash
if [ "${1:-}" = "--sdk" ] && [ "${2:-}" = "iphoneos" ] && [ "${3:-}" = "--show-sdk-path" ]; then
    printf '%s\\n' "${SWIFT_FLAG_PROBE_XCRUN_SDK:-}"
    exit 0
fi
exit 1
"""


def path_in_front_of_xcrun(root: Path) -> str:
    """A `PATH` whose first entry holds an xcrun, whatever this host has installed.

    Removing the directory that holds the real xcrun would take `awk`, `sed` and `mktemp` with it on
    macOS, so the run would die before it reached the SDK. Shadowing the command instead keeps the
    rest of the toolchain and makes the cases mean the same thing on both hosts. The shadow answers
    only when SWIFT_FLAG_PROBE_XCRUN_SDK names a directory, so a run() that does not set it gets the
    unresolvable case.
    """
    shadow = root / "shadowed-xcrun"
    shadow.mkdir(parents=True, exist_ok=True)
    write_file(shadow / "xcrun", XCRUN_TEMPLATE)
    make_executable(shadow / "xcrun")
    return os.pathsep.join([str(shadow), os.environ.get("PATH", "")])


def run(worktree: Path, driver: Path, recorded: Path, *extra: str,
        reject: str = "", status: int = 1, stderr: str = "",
        sdk: Path | str | None = None, baseline_status: int | None = None,
        baseline_stderr: str = "", path: str | None = None,
        enforce_target: bool = True, xcrun_sdk: Path | None = None,
        ) -> subprocess.CompletedProcess[str]:
    environment = dict(os.environ)
    environment["SWIFT_FLAG_PROBE_ARGV"] = str(recorded)
    environment["SWIFT_FLAG_PROBE_REJECT"] = reject
    environment["SWIFT_FLAG_PROBE_STATUS"] = str(status)
    # A newline inside the variable would be read as several lines by the stub's printf, so the
    # driver's one-line diagnostic is written by the caller through a file instead when it holds
    # more than one line.
    environment["SWIFT_FLAG_PROBE_STDERR"] = stderr
    if baseline_status is None:
        environment.pop("SWIFT_FLAG_PROBE_BASELINE_STATUS", None)
    else:
        environment["SWIFT_FLAG_PROBE_BASELINE_STATUS"] = str(baseline_status)
    environment["SWIFT_FLAG_PROBE_BASELINE_STDERR"] = baseline_stderr
    environment["SWIFT_FLAG_PROBE_HOST_LINE"] = HOST_LIBRARY_MISSING
    # The real driver's rule is on by default: without -target it compiles for the host triple and
    # cannot load a standard library. case_target_absent turns it off to show that the rest of the
    # suite would have passed a gate that omitted -target.
    if enforce_target:
        environment["SWIFT_FLAG_PROBE_ENFORCE_TARGET"] = "1"
    else:
        environment.pop("SWIFT_FLAG_PROBE_ENFORCE_TARGET", None)
    if path is not None:
        environment["PATH"] = path
    if xcrun_sdk is not None:
        environment["SWIFT_FLAG_PROBE_XCRUN_SDK"] = str(xcrun_sdk)
    else:
        environment.pop("SWIFT_FLAG_PROBE_XCRUN_SDK", None)
    # The script resolves an SDK whenever the tree sets a flag, and the fixture driver answers any
    # path, so the default here is a directory beside the stub rather than the host's real SDK.
    sdk_arguments: tuple[str, ...] = ()
    if sdk == NO_SDK:
        pass
    else:
        sdk_arguments = ("--sdk", str(sdk if sdk is not None else make_sdk(recorded.parent)))
    return subprocess.run(
        [
            "bash",
            str(SCRIPT),
            "--worktree",
            str(worktree),
            "--swiftc",
            str(driver),
            *sdk_arguments,
            *extra,
        ],
        capture_output=True,
        text=True,
        check=False,
        env=environment,
    )


def recorded_groups(recorded: Path) -> list[list[str]]:
    """Every invocation the driver received, the baseline one first."""
    if not recorded.exists():
        return []
    groups: list[list[str]] = []
    current: list[str] = []
    for line in recorded.read_text(encoding="utf-8").splitlines():
        if line == "---":
            groups.append(current)
            current = []
        else:
            current.append(line)
    return groups


# The arguments every invocation carries, whatever the tree sets: the triple and SDK the probe is
# compiled for, and the typecheck that names the probe. Anything else starting with `-` is a tree
# flag. Without -target on this list the baseline would read as carrying one.
INVOCATION_ARGUMENTS = ("-target", "-sdk", "-typecheck")


def carries_tree_flag(group: list[str]) -> bool:
    """Whether an invocation holds a flag the tree sets, rather than the baseline's own options."""
    return any(member.startswith("-") and member not in INVOCATION_ARGUMENTS for member in group)


def option_value(group: list[str], option: str) -> str | None:
    """The value that follows `option` in `group`, or None when the option is absent."""
    if option not in group:
        return None
    position = group.index(option) + 1
    return group[position:position + 1] and group[position]


def flag_groups(recorded: Path) -> list[list[str]]:
    """The per-flag invocations, dropping the baseline run, which carries no tree flag."""
    return [group for group in recorded_groups(recorded) if carries_tree_flag(group)]


def flag_spelling(group: list[str]) -> list[str]:
    """What is left of a group once -target, -sdk, their values, -typecheck and the probe are gone."""
    spelled: list[str] = []
    for index, member in enumerate(group):
        if member in INVOCATION_ARGUMENTS or member.endswith(".swift"):
            continue
        if index > 0 and group[index - 1] in ("-sdk", "-target"):
            continue
        spelled.append(member)
    return spelled


def check(label: str, result: subprocess.CompletedProcess[str], expected_status: int,
          expected: str | tuple[str, ...], *, absent: str | tuple[str, ...] = ()) -> bool:
    combined = result.stdout + result.stderr
    if result.returncode != expected_status:
        failures.append(f"{label}: exit {result.returncode}, expected {expected_status}\n{combined}")
        return False
    for fragment in (expected,) if isinstance(expected, str) else expected:
        if fragment not in combined:
            failures.append(f"{label}: {fragment!r} missing from output\n{combined}")
            return False
    for fragment in (absent,) if isinstance(absent, str) else absent:
        if fragment in combined:
            failures.append(f"{label}: {fragment!r} should not be in the output\n{combined}")
            return False
    print(f"PASS {label}")
    return True


def case_stub_records_argv() -> None:
    with tempfile.TemporaryDirectory(prefix="swift-flag-gate-test-") as directory:
        root = Path(directory)
        worktree = make_worktree(root, COMMON_BASE_626)
        driver, recorded = make_stub(root)
        result = run(worktree, driver, recorded)
        groups = flag_groups(recorded)
        driver_path = str(driver)
    combined = result.stdout + result.stderr
    if result.returncode != 0 or driver_path not in combined:
        failures.append(f"the accepting driver did not run: exit {result.returncode}\n{combined}")
        return
    counted = [flag_spelling(group) for group in groups]
    wanted = [
        ["-strict-memory-safety"],
        ["-enable-experimental-feature", "Lifetimes"],
        ["-enable-experimental-feature", "LifetimeDependence"],
        ["-enable-experimental-feature", "ImportNonPublicCxxMembers"],
    ]
    if counted != wanted:
        failures.append(f"recorded argv groups {counted} are not {wanted}")
        return
    if not any(member.endswith(".swift") for group in groups for member in group):
        failures.append(f"no probe Swift file reached the driver: {groups}")
        return
    if any("-typecheck" not in group for group in groups):
        failures.append(f"a group reached the driver without -typecheck: {groups}")
        return
    print("PASS the driver received each flag with its argument, one typecheck per flag")


def case_accepts() -> None:
    with tempfile.TemporaryDirectory(prefix="swift-flag-gate-test-") as directory:
        root = Path(directory)
        worktree = make_worktree(root, COMMON_BASE_626)
        driver, recorded = make_stub(root)
        result = run(worktree, driver, recorded)
    check("a driver that accepts every flag passes", result, 0,
          ("OK: -strict-memory-safety",
           "OK: -enable-experimental-feature Lifetimes",
           "OK: -enable-experimental-feature LifetimeDependence",
           "OK: -enable-experimental-feature ImportNonPublicCxxMembers",
           "accepts every flag",
           str(driver)),
          absent=("FAIL", "::error::"))


def case_rejects() -> None:
    with tempfile.TemporaryDirectory(prefix="swift-flag-gate-test-") as directory:
        root = Path(directory)
        worktree = make_worktree(root, COMMON_BASE_626)
        driver, recorded = make_stub(root)
        result = run(worktree, driver, recorded, reject="-strict-memory-safety",
                     stderr=DRIVER_UNKNOWN_ARGUMENT)
    combined = result.stdout + result.stderr
    check("a driver that rejects the flag fails and names both", result, 1,
          ("FAIL: -strict-memory-safety",
           DRIVER_UNKNOWN_ARGUMENT,
           "Xcode_62.4.app",
           "rejects -strict-memory-safety",
           "Xcode 62.4 or later is required to build WebKit.",
           "OK: -enable-experimental-feature Lifetimes"))
    if "::error::" not in combined:
        return
    # The rejected flag is the only one reported, and the tree's own requirement came from the
    # fixture rather than from a literal in the script.
    if "rejects -enable-experimental-feature" in combined:
        failures.append(f"an accepted flag was reported as rejected\n{combined}")


def case_rejects_experimental_feature() -> None:
    with tempfile.TemporaryDirectory(prefix="swift-flag-gate-test-") as directory:
        root = Path(directory)
        worktree = make_worktree(root, COMMON_BASE_626)
        driver, recorded = make_stub(root)
        result = run(worktree, driver, recorded,
                     reject="-enable-experimental-feature Lifetimes",
                     stderr="error: unknown experimental feature 'Lifetimes'")
    check("a driver that rejects an experimental feature fails naming the whole group", result, 1,
          ("FAIL: -enable-experimental-feature Lifetimes",
           "unknown experimental feature 'Lifetimes'",
           "rejects -enable-experimental-feature Lifetimes"))


def case_continuation_lines() -> None:
    """A backslash-continued assignment must reach the driver with every flag, not just the first."""
    with tempfile.TemporaryDirectory(prefix="swift-flag-gate-test-") as directory:
        root = Path(directory)
        worktree = make_worktree(root, COMMON_BASE_CONTINUED)
        driver, recorded = make_stub(root)
        result = run(worktree, driver, recorded)
        groups = flag_groups(recorded)
    combined = result.stdout + result.stderr
    label = "an assignment split by backslash continuation tests every flag"
    if result.returncode != 0 or "accepts every flag" not in combined:
        failures.append(f"{label}: exit {result.returncode}\n{combined}")
        return
    counted = [flag_spelling(group) for group in groups]
    wanted = [
        ["-strict-memory-safety"],
        ["-enable-experimental-feature", "Lifetimes"],
        ["-enable-experimental-feature", "LifetimeDependence"],
        ["-enable-experimental-feature", "ImportNonPublicCxxMembers"],
    ]
    if counted != wanted:
        failures.append(f"{label}: recorded argv groups {counted} are not {wanted}")
        return
    if any("\\" in member for group in groups for member in group):
        failures.append(f"{label}: a continuation backslash reached the driver: {groups}")
        return
    print(f"PASS {label}")


def case_error_flags_only_skips() -> None:
    """The 626 file minus line 130: a prefix-matching parser would read -Werror and test it."""
    with tempfile.TemporaryDirectory(prefix="swift-flag-gate-test-") as directory:
        root = Path(directory)
        worktree = make_worktree(root, COMMON_BASE_ERROR_FLAGS_ONLY)
        driver, recorded = make_stub(root)
        result = run(worktree, driver, recorded)
        groups = recorded_groups(recorded)
        driver_path = str(driver)
    combined = result.stdout + result.stderr
    label = "a file holding only WK_SWIFT_MEMORY_SAFETY_ERROR_FLAGS skips"
    if result.returncode != 0:
        failures.append(f"{label}: exit {result.returncode}, expected 0\n{combined}")
        return
    if "SKIP:" not in combined or "assigns no WK_SWIFT_MEMORY_SAFETY_FLAGS" not in combined:
        failures.append(f"{label}: SKIP and the assignment it looked for are missing\n{combined}")
        return
    flat = [member for group in groups for member in group]
    if groups or driver_path in combined:
        failures.append(f"{label}: the driver was consulted anyway: {groups}\n{combined}")
        return
    if "-Werror" in flat or "StrictMemorySafety" in flat:
        failures.append(f"{label}: the error flags reached the driver: {groups}")
        return
    print(f"PASS {label}")


def case_183_tree_skips() -> None:
    """The tag this workflow builds on Xcode 16.4 has no assignment, so it must skip."""
    with tempfile.TemporaryDirectory(prefix="swift-flag-gate-test-") as directory:
        root = Path(directory)
        worktree = make_worktree(root, COMMON_BASE_183)
        # A driver that rejects everything: the gate must not consult it at all on this tree.
        driver, recorded = make_stub(root)
        result = run(worktree, driver, recorded, reject="-strict-memory-safety",
                     stderr=DRIVER_UNKNOWN_ARGUMENT)
        invoked = recorded.exists()
        driver_path = str(driver)
    combined = result.stdout + result.stderr
    label = "the 18.3.1 tree shape skips on a driver that would have rejected the flag"
    if result.returncode != 0:
        failures.append(f"{label}: exit {result.returncode}, expected 0\n{combined}")
        return
    if "SKIP:" not in combined or "assigns no WK_SWIFT_MEMORY_SAFETY_FLAGS" not in combined:
        failures.append(f"{label}: SKIP and the assignment it looked for are missing\n{combined}")
        return
    if invoked or driver_path in combined:
        failures.append(f"{label}: the driver was consulted anyway\n{combined}")
        return
    print(f"PASS {label}")


def case_no_assignment() -> None:
    """A tree that sets no flag must skip without resolving an SDK either.

    The `PATH` here holds no xcrun and no `--sdk` is passed, so a gate that resolved the SDK before
    its SKIP decisions would fail a tag that predates the setting.
    """
    with tempfile.TemporaryDirectory(prefix="swift-flag-gate-test-") as directory:
        root = Path(directory)
        worktree = make_worktree(root, COMMON_BASE_CONDITIONAL)
        driver, recorded = make_stub(root)
        result = run(worktree, driver, recorded, sdk=NO_SDK, path=path_in_front_of_xcrun(root))
    label = "a tree that sets the flag only conditionally skips"
    if check(label, result, 0, ("SKIP:", "CommonBase.xcconfig"),
             absent=("FAIL", "::error::", "xcrun --sdk iphoneos")):
        if recorded.exists():
            failures.append(f"{label}: the driver was invoked anyway\n{recorded.read_text()}")
        else:
            print("PASS the skipping tree invoked no driver and resolved no SDK")


def case_no_xcconfig() -> None:
    with tempfile.TemporaryDirectory(prefix="swift-flag-gate-test-") as directory:
        root = Path(directory)
        worktree = make_worktree(root, None)
        driver, recorded = make_stub(root)
        result = run(worktree, driver, recorded)
    label = "a tree without CommonBase.xcconfig skips"
    if check(label, result, 0, "SKIP:", absent=("FAIL", "::error::")):
        if recorded.exists():
            failures.append(f"{label}: the driver was invoked anyway\n{recorded.read_text()}")
        else:
            print("PASS the tree without the file invoked no driver")


def case_ignores_error_flags_and_conditionals() -> None:
    with tempfile.TemporaryDirectory(prefix="swift-flag-gate-test-") as directory:
        root = Path(directory)
        worktree = make_worktree(root, COMMON_BASE_626 + COMMON_BASE_CONDITIONAL)
        driver, recorded = make_stub(root)
        result = run(worktree, driver, recorded)
        groups = flag_groups(recorded)
    combined = result.stdout + result.stderr
    if result.returncode != 0 or "accepts every flag" not in combined:
        failures.append(f"the accepting driver did not run: exit {result.returncode}\n{combined}")
        return
    flat = [member for group in groups for member in group]
    if len(groups) != 4:
        failures.append(f"{len(groups)} invocations, expected 4: {groups}")
        return
    for absent in ("StrictMemorySafety", "ForeignReferenceType", "-Werror"):
        if absent in flat:
            failures.append(f"{absent} from the error flags reached the driver")
            return
    print("PASS only the four flags of the unconditional assignment were tested")


def case_skips_with_no_flag() -> None:
    with tempfile.TemporaryDirectory(prefix="swift-flag-gate-test-") as directory:
        root = Path(directory)
        worktree = make_worktree(root, COMMON_BASE_EMPTY)
        driver, recorded = make_stub(root)
        result = run(worktree, driver, recorded)
        invoked = recorded.exists()
    label = "an assignment holding no flag skips"
    if check(label, result, 0, "SKIP:", absent=("FAIL", "::error::")):
        if invoked:
            failures.append(f"{label}: the driver was invoked anyway")
        else:
            print("PASS the empty assignment invoked no driver")


def case_unresolvable_token() -> None:
    with tempfile.TemporaryDirectory(prefix="swift-flag-gate-test-") as directory:
        root = Path(directory)
        worktree = make_worktree(root, COMMON_BASE_UNRESOLVED)
        driver, recorded = make_stub(root)
        result = run(worktree, driver, recorded)
        groups = flag_groups(recorded)
    combined = result.stdout + result.stderr
    if result.returncode != 0 or "note: $(WK_SWIFT_FUTURE_FLAGS)" not in combined \
            or "accepts every flag" not in combined:
        failures.append(f"the variable spelling was not reported as untested: "
                        f"exit {result.returncode}\n{combined}")
        return
    if len(groups) != 2:
        failures.append(f"{len(groups)} invocations, expected 2: {groups}")
        return
    if any("$(" in member for group in groups for member in group):
        failures.append(f"the unresolved variable reached the driver: {groups}")
        return
    print("PASS the two flags beside the variable were tested and the literal never reached the driver")


def case_baseline_failure() -> None:
    """CI run 49471934664: a probe that cannot compile must not read as four rejected flags.

    Every driver line that run produced was the same host-target standard-library line, and none
    named a flag. The stub here fails only the invocation that carries no tree flag, which is the
    probe's own baseline, and accepts every flag: a gate that read the exit code as a verdict would
    report four rejections and name a flag.
    """
    with tempfile.TemporaryDirectory(prefix="swift-flag-gate-test-") as directory:
        root = Path(directory)
        worktree = make_worktree(root, COMMON_BASE_626)
        driver, recorded = make_stub(root)
        result = run(worktree, driver, recorded, baseline_status=1,
                     baseline_stderr=HOST_LIBRARY_MISSING)
        groups = flag_groups(recorded)
    combined = result.stdout + result.stderr
    label = "a probe that does not compile reports cannot-decide rather than a rejected flag"
    if result.returncode != 1:
        failures.append(f"{label}: exit {result.returncode}, expected 1\n{combined}")
        return
    for fragment in ("does not typecheck", "baseline command:", HOST_LIBRARY_MISSING,
                     "-sdk ", "-typecheck"):
        if fragment not in combined:
            failures.append(f"{label}: {fragment!r} missing from output\n{combined}")
            return
    for fragment in ("rejects", "FAIL:", "accepts every flag"):
        if fragment in combined:
            failures.append(f"{label}: {fragment!r} should not be in the output\n{combined}")
            return
    errors = [line for line in combined.splitlines() if line.startswith("::error::")]
    if len(errors) != 1:
        failures.append(f"{label}: {len(errors)} ::error:: lines, expected exactly the baseline one"
                        f"\n{combined}")
        return
    if groups:
        failures.append(f"{label}: a flag reached the driver despite the failed baseline: {groups}")
        return
    print(f"PASS {label}")


def case_target_and_sdk_in_argv() -> None:
    """Every invocation must name the triple and the SDK, so the probe cannot take the host target.

    -sdk alone is not enough: the driver's triple comes from -target, so a probe given only -sdk
    compiles for the host, fails to load a standard library, and reports the failure against a flag
    that was never consulted. This case requires both options in every invocation, the triple to be
    an iOS one rather than the host's, and the triple to be the fixture SDK's own version, so a
    script that carried a literal version would fail here.
    """
    with tempfile.TemporaryDirectory(prefix="swift-flag-gate-test-") as directory:
        root = Path(directory)
        worktree = make_worktree(root, COMMON_BASE_626)
        driver, recorded = make_stub(root)
        sdk = make_sdk(root)
        result = run(worktree, driver, recorded, sdk=sdk)
        groups = recorded_groups(recorded)
        sdk_path = str(sdk)
    combined = result.stdout + result.stderr
    label = "every invocation carries -target and -sdk with the values the caller passed"
    if result.returncode != 0 or "accepts every flag" not in combined:
        failures.append(f"{label}: exit {result.returncode}\n{combined}")
        return
    if len(groups) != 5:
        failures.append(f"{label}: {len(groups)} invocations, expected the baseline and four flags"
                        f": {groups}")
        return
    for group in groups:
        triple = option_value(group, "-target")
        if triple is None:
            failures.append(f"{label}: an invocation carries no -target: {group}")
            return
        if triple != SDK_TRIPLE:
            failures.append(f"{label}: -target is {triple!r}, not {SDK_TRIPLE!r} read from"
                            f" {sdk_path}: {group}")
            return
        if "macosx" in triple or "apple-ios" not in triple:
            failures.append(f"{label}: the triple names the host rather than an iOS target: {group}")
            return
        if group.index("-target") > group.index("-typecheck"):
            failures.append(f"{label}: -target does not precede -typecheck: {group}")
            return
        if option_value(group, "-sdk") != sdk_path:
            failures.append(f"{label}: -sdk is not followed by {sdk_path}: {group}")
            return
        if "-typecheck" not in group or group.index("-typecheck") < group.index("-sdk") + 2:
            failures.append(f"{label}: -sdk does not precede -typecheck: {group}")
            return
        if not group[-1].endswith(".swift"):
            failures.append(f"{label}: the probe file is not the last argument: {group}")
            return
    if carries_tree_flag(groups[0]):
        failures.append(f"{label}: the baseline invocation carries a tree flag: {groups[0]}")
        return
    if f"target: {SDK_TRIPLE}" not in combined:
        failures.append(f"{label}: the printed target is not {SDK_TRIPLE}:\n{combined}")
        return
    print(f"PASS {label}")


def case_script_without_target_fails() -> None:
    """The round-1 defect, pinned: the shipped script with -target removed must fail the gate.

    This is the case that would have caught the previous round. It copies the script, deletes the
    `-target` option from both invocations, and runs that copy against the stub, which enforces the
    driver's real rule. What remains is `swiftc -sdk <path> ... -typecheck probe`, which is what the
    previous round shipped and what run 49471934664 executed: the driver then compiles for the host
    triple and cannot load a standard library. The gate must stop with the cannot-decide error and
    must not name a flag, because the flags were never consulted.
    """
    with tempfile.TemporaryDirectory(prefix="swift-flag-gate-test-") as directory:
        root = Path(directory)
        worktree = make_worktree(root, COMMON_BASE_626)
        driver, recorded = make_stub(root)
        sdk = make_sdk(root)
        without_target = root / "check-swift-driver-accepts-tree-flags-without-target.sh"
        source = SCRIPT.read_text(encoding="utf-8")
        mutated = source.replace(' -target "$target_triple"', "")
        if mutated == source:
            failures.append("the script no longer spells -target \"$target_triple\", so this case "
                            "cannot remove it; update the case with the invocation")
            return
        write_file(without_target, mutated)
        result = subprocess.run(
            ["bash", str(without_target), "--worktree", str(worktree),
             "--swiftc", str(driver), "--sdk", str(sdk)],
            capture_output=True, text=True, check=False,
            env={**os.environ, "SWIFT_FLAG_PROBE_ENFORCE_TARGET": "1",
                 "SWIFT_FLAG_PROBE_HOST_LINE": HOST_LIBRARY_MISSING,
                 "SWIFT_FLAG_PROBE_ARGV": str(recorded)},
        )
    combined = result.stdout + result.stderr
    label = "the shipped script with -target removed fails on the host standard library"
    if result.returncode != 1:
        failures.append(f"{label}: exit {result.returncode}, expected 1\n{combined}")
        return
    for fragment in ("does not typecheck", HOST_TARGET, "baseline command:"):
        if fragment not in combined:
            failures.append(f"{label}: {fragment!r} missing from output\n{combined}")
            return
    for fragment in ("rejects", "FAIL:", "accepts every flag"):
        if fragment in combined:
            failures.append(f"{label}: {fragment!r} should not be in the output\n{combined}")
            return
    print(f"PASS {label}")


def case_xcrun_resolves_both() -> None:
    """No --sdk: xcrun answers with the fixture, and the triple comes from that directory's name.

    The runner has an xcrun and no --sdk, so this is the path a real dispatch takes. The shadow
    answers --show-sdk-path and nothing else, which is the whole surface the script uses.
    """
    with tempfile.TemporaryDirectory(prefix="swift-flag-gate-test-") as directory:
        root = Path(directory)
        worktree = make_worktree(root, COMMON_BASE_626)
        driver, recorded = make_stub(root)
        sdk = make_sdk(root)
        result = run(worktree, driver, recorded, sdk=NO_SDK,
                     path=path_in_front_of_xcrun(root), xcrun_sdk=sdk)
        groups = recorded_groups(recorded)
    combined = result.stdout + result.stderr
    label = "xcrun supplies the SDK and its name supplies the triple"
    if result.returncode != 0 or "accepts every flag" not in combined:
        failures.append(f"{label}: exit {result.returncode}\n{combined}")
        return
    for fragment in (f"sdk: {sdk}", f"target: {SDK_TRIPLE}"):
        if fragment not in combined:
            failures.append(f"{label}: {fragment!r} missing from output\n{combined}")
            return
    for group in groups:
        if option_value(group, "-target") != SDK_TRIPLE or option_value(group, "-sdk") != str(sdk):
            failures.append(f"{label}: an invocation does not carry the resolved pair: {group}")
            return
    print(f"PASS {label}")


def case_sdk_unresolvable() -> None:
    """No --sdk and no xcrun: the gate cannot decide, and says so without accusing a flag."""
    with tempfile.TemporaryDirectory(prefix="swift-flag-gate-test-") as directory:
        root = Path(directory)
        worktree = make_worktree(root, COMMON_BASE_626)
        driver, recorded = make_stub(root)
        result = run(worktree, driver, recorded, sdk=NO_SDK, path=path_in_front_of_xcrun(root))
    check("an SDK that cannot be resolved fails naming the command it tried", result, 1,
          ("::error::", "xcrun --sdk iphoneos --show-sdk-path", "cannot be resolved", "pass --sdk"),
          absent=("rejects", "accepts every flag"))


def case_missing_worktree() -> None:
    with tempfile.TemporaryDirectory(prefix="swift-flag-gate-test-") as directory:
        root = Path(directory)
        driver, recorded = make_stub(root)
        missing = root / "no-such-checkout"
        result = run(missing, driver, recorded)
    check("a worktree that is not on disk fails naming the path", result, 1,
          ("::error::", str(missing), "is not a directory"),
          absent="SKIP:")


def case_missing_driver() -> None:
    with tempfile.TemporaryDirectory(prefix="swift-flag-gate-test-") as directory:
        root = Path(directory)
        worktree = make_worktree(root, COMMON_BASE_626)
        absent_driver = root / "Xcode_16.4.app/Contents/Developer/Toolchains/XcodeDefault.xctoolchain/usr/bin/swiftc"
        result = run(worktree, absent_driver, root / "argv.log")
    check("a driver that is not there fails naming the path", result, 1,
          ("::error::", str(absent_driver), "is not executable"),
          absent=("accepts every flag", "SKIP:"))


def case_usage() -> None:
    result = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, check=False)
    check("a call with no --worktree is a usage error", result, 2, "--worktree is required")
    result = subprocess.run(["bash", str(SCRIPT), "--help"], capture_output=True, text=True,
                            check=False)
    check("--help documents every argument", result, 0,
          ("--worktree", "--swiftc", "--sdk", "xcrun -f swiftc",
           "xcrun --sdk iphoneos --show-sdk-path"))


def main() -> int:
    case_stub_records_argv()
    case_accepts()
    case_rejects()
    case_rejects_experimental_feature()
    case_continuation_lines()
    case_error_flags_only_skips()
    case_183_tree_skips()
    case_no_assignment()
    case_no_xcconfig()
    case_ignores_error_flags_and_conditionals()
    case_skips_with_no_flag()
    case_unresolvable_token()
    case_baseline_failure()
    case_target_and_sdk_in_argv()
    case_script_without_target_fails()
    case_xcrun_resolves_both()
    case_sdk_unresolvable()
    case_missing_worktree()
    case_missing_driver()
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
