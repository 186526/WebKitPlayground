#!/usr/bin/env python3
"""Regression tests for the SIM_ROOT guard tools/idevice-webkit/simulate-install.sh sources.

The defect these cases pin is that simulation's first file operation, `rm -rf "$sim_root"`, ran
on whatever SIM_ROOT the caller exported.  Measured before the fix, with `<root>/lib -> usr/lib`
and two files in `<root>/usr/lib`:

  SIM_ROOT=<root>/lib          -> rc 0, target keeps its files, link removed
  SIM_ROOT=<root>/lib/         -> rc 0, usr/lib emptied, link survives
  SIM_ROOT=<root>/lib//        -> rc 0, usr/lib emptied, link survives
  SIM_ROOT=<root>/lib/../lib   -> rc 0, usr/lib emptied, link survives

The suite is human-run — it needs dpkg, unshare and a built deb — so nothing in CI ever set
SIM_ROOT and nothing noticed.  The guard is packaging/sim-root-guard.sh, shared with
packaging/test-override-deb.sh, and these cases pin this script's call site rather than a second
copy of the rules.

Two routes reach the call site, because the script itself is not runnable everywhere:

  The seam route runs the script's own two lines — the sim_root assignment and the sourced
  guard — under `set -euo pipefail` in a plain bash, with the guard reached through the script's
  relative path.  It needs no unshare, no dpkg and no root, so the refusal and acceptance cases
  keep running on the macOS runner that collects scripts/test-*.py, where the script would
  re-exec under `unshare -r -m` and fail.  The assignment line is held to the script's own
  spelling by `case_wiring`, so the seam cannot drift from the file it stands for.

  The live route runs the real script with a deb path that does not exist.  It is the only route
  that can show the delete not happening, so its cases also require a sentinel file under the
  link target to survive.  They skip where the script cannot reach its guard: below root it
  re-execs under `unshare -r -m` before it reads SIM_ROOT, so an absent unshare or a kernel that
  refuses the namespace means `case_wiring`, `case_guard_is_not_copied` and the seam cases are
  the coverage.  The missing deb is deliberate: the guard runs before the check for it.

The cases:

  `case_wiring` reads the script: the source of the guard and the call have to sit before the
  first `rm -rf "$sim_root"` that is not a comment.  The behavioural cases cannot see that
  ordering, and a guard that runs after the delete guards nothing.

  `case_guard_is_not_copied` requires the script to hold no copy of the rules: a reimplementation
  would drift from packaging/sim-root-guard.sh the first time either side is corrected.

  `case_seam_refusals` and `case_seam_acceptances` drive the call site through the seam, which is
  what runs on every host.  Refusals name the value the caller typed; acceptances print nothing
  and create nothing.

  `case_live_refusals` and `case_live_acceptances` run the real script.  Each refusal also
  requires the sentinel under the link target to survive, which is what separates "the script
  refused" from "the script refused after emptying the directory".

  `case_raw_rm_proof` takes the delete once on a throwaway tree, so the case records what the
  refusal prevents instead of asserting it.

  `case_help_is_unchanged` requires `--help` to print the usage and exit 0 with a value the guard
  would refuse.  The guard call sits after the argument loop for that reason: an operator asking
  for usage should not have to fix an environment variable first.

Usage: python3 scripts/test-idevice-simulate-install-guard.py
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "tools" / "idevice-webkit" / "simulate-install.sh"
GUARD = REPO / "packaging" / "sim-root-guard.sh"
MISSING_DEB_MESSAGE = "missing package"
REFUSAL = "拒绝"

# The script's own line fragments.  The seam below is built from the lines these name, taken out
# of the script itself rather than copied here, so a script whose guard is removed makes the seam
# fail instead of leaving it to pass against a copy of rules the script no longer runs.
SIM_ROOT_LINE = 'sim_root="${SIM_ROOT:-'
GUARD_SOURCE_LINE = '. "$here/../../packaging/sim-root-guard.sh"'
GUARD_CALL_LINE = 'require_safe_sim_root "$sim_root"'


def script_statement(fragment: str) -> str | None:
    """The first non-comment line of the script holding fragment, or None.

    The script's header explains the delete in prose, so a plain substring search would compare
    against a comment.  Comments are the lines whose first non-blank character is `#`.
    """
    for line in SCRIPT.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("#"):
            continue
        if fragment in line:
            return line
    return None


def seam_program() -> tuple[str | None, list[str]]:
    """The script's own assignment, guard source and guard call, as a runnable snippet.

    `$1` is the script's directory; the runner derives it with Python's os.path rather than with
    `dirname`, so this harness needs nothing from the host but bash.  SIM_ROOT and TMPDIR arrive
    in the environment.  A line the script no longer holds is reported, not papered over.
    """
    lines: list[str] = []
    problems: list[str] = []
    for fragment in (SIM_ROOT_LINE, GUARD_SOURCE_LINE, GUARD_CALL_LINE):
        line = script_statement(fragment)
        if line is None:
            problems.append(f"the script no longer holds a line for {fragment!r}")
            continue
        lines.append(line)
    if problems:
        return None, problems
    return "\n".join(("set -euo pipefail", "here=$1", *lines)), []


failures: list[str] = []


def check(label: str, condition: bool, detail: str) -> None:
    if condition:
        print(f"PASS {label}")
        return
    failures.append(f"{label}: {detail}")


def scratch_root(work: str) -> Path:
    """The physical path of a TemporaryDirectory.

    macOS's TMPDIR is /var/folders/... and /var is a symlink to private/var, so the path
    TemporaryDirectory hands back is spelled through a link.  Every scratch value is built from
    the physical path: a case pinned against its own host's temp shape measures the host, not the
    guard.  The guard still follows links (the refusal cases build one deliberately).
    """
    return Path(os.path.realpath(work))


def environment_for(sim_root: str | None, tmpdir: str) -> dict[str, str]:
    environment = {key: item for key, item in os.environ.items() if key != "SIM_ROOT"}
    environment["TMPDIR"] = tmpdir
    if sim_root is not None:
        environment["SIM_ROOT"] = sim_root
    return environment


def run_seam(sim_root: str | None, tmpdir: str) -> subprocess.CompletedProcess[str]:
    """Run the script's own guarded lines, or fail the way a script without them would."""
    program, problems = seam_program()
    if program is None:
        return subprocess.CompletedProcess(["bash"], 1, "", "\n".join(problems))
    return subprocess.run(
        ["bash", "-c", program, "seam", str(SCRIPT.parent)],
        capture_output=True, text=True, env=environment_for(sim_root, tmpdir), timeout=30,
    )


def run_script(sim_root: str | None, tmpdir: str, arguments: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), *arguments],
        capture_output=True, text=True, env=environment_for(sim_root, tmpdir), timeout=120,
    )


def script_runs() -> bool:
    """Whether the script can reach its guard on this host.

    Below root the script re-execs itself under `unshare -r -m` before it reads SIM_ROOT, so a
    host without unshare, or one whose kernel refuses a superuser namespace, never gets there.
    """
    if os.getuid() == 0:
        return True
    try:
        probe = subprocess.run(["unshare", "-r", "-m", "true"], capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


def scratch_link(root: Path) -> Path:
    """Build `root/usr/lib` holding a sentinel, and the link `root/lib` a device's /lib looks like."""
    target = root / "usr" / "lib"
    target.mkdir(parents=True, exist_ok=True)
    (target / "sentinel").write_text("keep\n", encoding="utf-8")
    link = root / "lib"
    if link.is_symlink() or link.exists():
        link.unlink()
    link.symlink_to(Path("usr") / "lib")
    return link


def seam_refusal_problems(value: str) -> list[str]:
    result = run_seam(value, str(Path(value).parent))
    combined = result.stdout + result.stderr
    problems = []
    if result.returncode != 1:
        problems.append(f"exit {result.returncode}, expected 1\n{combined}")
    if f"SIM_ROOT='{value}'" not in result.stderr:
        problems.append(f"the refusal does not name the typed value: {result.stderr!r}")
    if REFUSAL not in result.stderr:
        problems.append(f"the refusal is not the guard's: {result.stderr!r}")
    return problems


def case_seam_refusals() -> None:
    """The call site refuses the measured unsafe shapes, on any host.

    Each value is built in a scratch tree so the case never touches the host's /lib.  The
    trailing-slash spellings are the destructive ones and the ones a caller reaches by
    tab-completing a path: GNU coreutils 9.12 empties the target for `lib/` and `lib//` and keeps
    it for the bare `lib`, so all three are pinned.
    """
    with tempfile.TemporaryDirectory(prefix="idevice-sim-seam-") as work:
        root = scratch_root(work)
        scratch_link(root)
        for spelling in ("lib", "lib/", "lib//", "lib///"):
            problems = seam_refusal_problems(f"{root}/{spelling}")
            check(f"the call site refuses SIM_ROOT spelled {spelling!r}", not problems,
                  "\n".join(problems))

        # The two readings at the crossing: the directory the kernel steps out of and the one the
        # literal fold steps out of.  An operator reading the log needs both.
        dotdot = f"{root}/lib/../lib"
        result = run_seam(dotdot, str(root))
        problems = []
        if result.returncode != 1:
            problems.append(f"exit {result.returncode}, expected 1\n{result.stdout}{result.stderr}")
        if f"SIM_ROOT='{dotdot}'" not in result.stderr:
            problems.append(f"the refusal does not quote the typed value: {result.stderr!r}")
        if "a .. component after a symlink" not in result.stderr:
            problems.append(f"the refusal is not the `..`-after-link one: {result.stderr!r}")
        for reading in (root / "usr", root):
            if f"reaches '{reading}'" not in result.stderr:
                problems.append(f"the refusal does not name the {reading} reading: "
                                f"{result.stderr!r}")
        check("the call site refuses SIM_ROOT with a `..` after a link, naming both readings",
              not problems, "\n".join(problems))


def case_seam_acceptances() -> None:
    """The default root and an explicit safe root pass the call site, on any host."""
    with tempfile.TemporaryDirectory(prefix="idevice-sim-seam-accept-") as work:
        root = scratch_root(work)
        tmpdir = root / "tmp"
        tmpdir.mkdir()
        problems = []
        default_root = tmpdir / "idevice-webkit-sim"
        default_run = run_seam(None, str(tmpdir))
        default_out = default_run.stdout + default_run.stderr
        if default_run.returncode != 0:
            problems.append(f"the default root exited {default_run.returncode}, expected 0\n"
                            f"{default_out}")
        if default_out != "":
            problems.append(f"the default root wrote to the output: {default_out!r}")
        if default_root.exists():
            problems.append(f"the acceptance case created {default_root}, which the harness "
                            f"never does")
        check("the call site accepts its default root under an unset SIM_ROOT",
              not problems, "\n".join(problems))

        explicit = str(root / "sim")
        explicit_run = run_seam(explicit, str(root))
        explicit_out = explicit_run.stdout + explicit_run.stderr
        problems = []
        if explicit_run.returncode != 0:
            problems.append(f"exit {explicit_run.returncode}, expected 0\n{explicit_out}")
        if explicit_out != "":
            problems.append(f"the accepted value wrote to the output: {explicit_out!r}")
        check("the call site accepts an explicit safe SIM_ROOT", not problems, "\n".join(problems))


def expect_symlink_refused(spelling: str) -> None:
    label = f"the script refuses SIM_ROOT spelled {spelling!r} and the link target survives"
    if not script_runs():
        print(f"SKIP {label} (no usable unshare; the script cannot reach its guard here)")
        return
    with tempfile.TemporaryDirectory(prefix="idevice-sim-live-") as work:
        root = scratch_root(work)
        scratch_link(root)
        value = f"{root}/{spelling}"
        result = run_script(value, str(root), ["--deb", str(root / "absent.deb")])
        combined = result.stdout + result.stderr
        problems = []
        if result.returncode != 1:
            problems.append(f"exit {result.returncode}, expected 1\n{combined}")
        if f"SIM_ROOT='{value}'" not in result.stderr:
            problems.append(f"the refusal does not name the typed value: {result.stderr!r}")
        if REFUSAL not in result.stderr:
            problems.append(f"the refusal is not the guard's: {result.stderr!r}")
        # Reaching the missing-deb message means the script got past the guard and would have
        # deleted the root before reading the deb.
        if MISSING_DEB_MESSAGE in combined:
            problems.append(f"the script reached its own missing-deb check\n{combined}")
        if not (root / "usr" / "lib" / "sentinel").is_file():
            problems.append(f"the sentinel under the link target is gone, so the refusal came "
                            f"after a delete\n{combined}")
        if not (root / "lib").is_symlink():
            problems.append(f"the link itself was removed\n{combined}")
        check(label, not problems, "\n".join(problems))


def case_live_refusals() -> None:
    for spelling in ("lib", "lib/", "lib//"):
        expect_symlink_refused(spelling)

    label = "the script refuses a `..` after a link and the link target survives"
    if not script_runs():
        print(f"SKIP {label} (no usable unshare; the script cannot reach its guard here)")
        return
    with tempfile.TemporaryDirectory(prefix="idevice-sim-live-dotdot-") as work:
        root = scratch_root(work)
        scratch_link(root)
        value = f"{root}/lib/../lib"
        result = run_script(value, str(root), ["--deb", str(root / "absent.deb")])
        combined = result.stdout + result.stderr
        problems = []
        if result.returncode != 1:
            problems.append(f"exit {result.returncode}, expected 1\n{combined}")
        if f"SIM_ROOT='{value}'" not in result.stderr:
            problems.append(f"the refusal does not quote the typed value: {result.stderr!r}")
        if "a .. component after a symlink" not in result.stderr:
            problems.append(f"the refusal is not the `..`-after-link one: {result.stderr!r}")
        if MISSING_DEB_MESSAGE in combined:
            problems.append(f"the script reached its own missing-deb check\n{combined}")
        if not (root / "usr" / "lib" / "sentinel").is_file():
            problems.append(f"the sentinel under the link target is gone\n{combined}")
        check(label, not problems, "\n".join(problems))


def case_live_acceptances() -> None:
    """The script reaches its own missing-deb check with a safe root, so the guard lets it through.

    The deb check sits before every file operation, so a run that stops there has written nothing:
    a guard that only passes by accepting a value it then deletes would show up as a created root.
    """
    for value, reason in ((None, "its default root under an unset SIM_ROOT"),
                          ("explicit", "an explicit safe SIM_ROOT")):
        label = f"the script accepts {reason} and reaches the missing deb"
        if not script_runs():
            print(f"SKIP {label} (no usable unshare; the script cannot reach its guard here)")
            continue
        with tempfile.TemporaryDirectory(prefix="idevice-sim-live-accept-") as work:
            root = scratch_root(work)
            tmpdir = root / "tmp"
            tmpdir.mkdir()
            chosen = None if value is None else str(root / "sim")
            result = run_script(chosen, str(tmpdir), ["--deb", str(root / "absent.deb")])
            combined = result.stdout + result.stderr
            problems = []
            if result.returncode != 1:
                problems.append(f"exit {result.returncode}, expected 1\n{combined}")
            if REFUSAL in combined:
                problems.append(f"the value was refused\n{combined}")
            if MISSING_DEB_MESSAGE not in combined:
                problems.append(f"the run did not reach the missing-deb message\n{combined}")
            if (tmpdir / "idevice-webkit-sim").exists() or (root / "sim").exists():
                problems.append(f"the run created a root before rejecting the missing deb\n"
                                f"{combined}")
            check(label, not problems, "\n".join(problems))


def case_raw_rm_proof() -> None:
    """The delete each refusal prevents still does what the cases above say it does.

    Run on a throwaway tree so a host whose coreutils change behaviour fails here, where the
    reason is legible, rather than silently weakening the sentinel assertions above.
    """
    label = "the raw `rm -rf` on a `..`-after-link spelling empties the link target"
    with tempfile.TemporaryDirectory(prefix="idevice-sim-rm-") as work:
        root = scratch_root(work)
        doomed = root / "doomed"
        (doomed / "usr" / "lib").mkdir(parents=True)
        (doomed / "usr" / "lib" / "f1").write_text("1\n", encoding="utf-8")
        (doomed / "usr" / "lib" / "f2").write_text("2\n", encoding="utf-8")
        (doomed / "lib").symlink_to(Path("usr") / "lib")
        deleted = subprocess.run(["rm", "-rf", f"{doomed}/lib/../lib"],
                                 capture_output=True, text=True, timeout=30)
        problems = []
        if deleted.returncode != 0:
            problems.append(f"rm -rf exited {deleted.returncode}: {deleted.stderr}")
        if (doomed / "usr" / "lib" / "f1").exists() or (doomed / "usr" / "lib" / "f2").exists():
            problems.append("rm -rf left the link target's files, so the cases above no longer "
                            "record a delete")
        if not (doomed / "lib").is_symlink():
            problems.append("rm -rf removed the link itself, which is not the measured behaviour")
        check(label, not problems, "\n".join(problems))


def case_help_is_unchanged() -> None:
    """`--help` prints the usage and exits 0 even with a value the guard would refuse.

    The guard call sits after the argument loop so an operator asking for usage does not have to
    fix an environment variable first.  The usage is the script's own header, lines 2-36.
    """
    label = "--help prints the usage and exits 0 with an unsafe SIM_ROOT"
    if not script_runs():
        print(f"SKIP {label} (no usable unshare; the script cannot reach its argument loop here)")
        return
    with tempfile.TemporaryDirectory(prefix="idevice-sim-help-") as work:
        root = scratch_root(work)
        scratch_link(root)
        result = run_script(f"{root}/lib", str(root), ["--help"])
        combined = result.stdout + result.stderr
        problems = []
        if result.returncode != 0:
            problems.append(f"exit {result.returncode}, expected 0\n{combined}")
        if REFUSAL in combined:
            problems.append(f"--help was refused\n{combined}")
        if "simulate-install.sh [--deb PATH]" not in result.stdout:
            problems.append(f"--help did not print the usage line\n{combined}")
        check(label, not problems, "\n".join(problems))


def statement_line(text: str, fragment: str) -> int:
    """Line number of the first non-comment line holding fragment, or -1.

    The script's header explains the delete in prose, so a plain substring search would compare
    against a comment.  Comments are the lines whose first non-blank character is `#`.
    """
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.lstrip()
        if stripped.startswith("#"):
            continue
        if fragment in line:
            return number
    return -1


def case_wiring() -> None:
    label = "the script sources the guard and calls it before its first rm -rf of sim_root"
    text = SCRIPT.read_text(encoding="utf-8")
    source_at = statement_line(text, GUARD_SOURCE_LINE)
    call_at = statement_line(text, GUARD_CALL_LINE)
    assignment_at = statement_line(text, SIM_ROOT_LINE)
    delete_at = statement_line(text, 'rm -rf "$sim_root"')
    problems = []
    if assignment_at < 0:
        problems.append(f"the script no longer holds the line {SIM_ROOT_LINE}, so the seam "
                        f"stands for a line the script does not run")
    if source_at < 0:
        problems.append(f"the script does not hold the line {GUARD_SOURCE_LINE}")
    if call_at < 0:
        problems.append(f"the script does not hold the line {GUARD_CALL_LINE}")
    if delete_at < 0:
        problems.append('the line rm -rf "$sim_root" is gone, so this case no longer guards it')
    if not problems and not assignment_at < source_at < call_at < delete_at:
        problems.append(
            f"ordering is assignment on line {assignment_at}, source on line {source_at}, "
            f"call on line {call_at}, rm -rf on line {delete_at}")
    check(label, not problems, "\n".join(problems))


def case_guard_is_not_copied() -> None:
    """The script holds no second implementation of the rules.

    The refusal function is defined in packaging/sim-root-guard.sh; a copy here would drift the
    first time either caller is corrected, and the drift would only show on an unsafe value.
    """
    label = "the script reuses the guard's refusal function instead of defining one"
    text = SCRIPT.read_text(encoding="utf-8")
    definitions = [line for line in text.splitlines()
                   if line.lstrip().startswith(("require_safe_sim_root()", "sim_root_reject()"))]
    problems = []
    if definitions:
        problems.append(f"the script defines the guard's own function: {definitions!r}")
    if GUARD.read_text(encoding="utf-8").count("require_safe_sim_root()") != 1:
        problems.append(f"{GUARD} no longer defines require_safe_sim_root() exactly once, so "
                        f"this case is measuring the wrong file")
    check(label, not problems, "\n".join(problems))


def main() -> int:
    case_wiring()
    case_guard_is_not_copied()
    case_raw_rm_proof()
    case_seam_refusals()
    case_seam_acceptances()
    case_live_refusals()
    case_live_acceptances()
    case_help_is_unchanged()

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
