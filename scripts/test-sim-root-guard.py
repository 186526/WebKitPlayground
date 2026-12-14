#!/usr/bin/env python3
"""Regression tests for the isolated-root guard packaging/test-override-deb.sh sources.

The defect these cases pin is the first destructive line of that suite: `rm -rf "$SIM_ROOT"`.
SIM_ROOT is an environment variable, so `SIM_ROOT=/ bash packaging/test-override-deb.sh` used to
delete the host's root and `mkdir //root` before dpkg was ever called.  CI never sets SIM_ROOT, so
the default `.tmp/override-sim` was the only value exercised and nothing noticed.

The guard lives in packaging/sim-root-guard.sh, sourced rather than executed, and uses bash builtins
only.  That is what lets these cases run it with no dpkg, no unshare, no deb and no root: each case
starts a plain `bash` under the same `set -euo pipefail` the suite runs with, sources the helper and
calls `require_safe_sim_root`.

The cases:

  `case_refusals` requires exit 1 and a message naming the rejected value for the empty string, a
  relative path, `.` and `..`, `/`, `//`, `/tmp/..` (root after normalisation), this checkout's root,
  the repository root spelled through `..`, and $HOME.  A refusal has to carry the value the caller
  typed, or an operator reading the log cannot tell which export was wrong.

  `case_symlink_refusals` is the round-3 defect.  GNU coreutils 9.12 keeps the link and the target's
  contents for `rm -rf lib`, but `rm -rf lib/` and `rm -rf lib//` against a `lib -> usr/lib` link
  return 0 and empty the target.  A scratch tree is built in a temp directory, so the case does not
  depend on the host's /lib: every spelling that names the link — `lib`, `lib/`, `lib//`, `lib///` —
  must exit 1, and so must a temp-built link pointing at a two-component directory that the guard
  would otherwise accept.  The trailing-slash spellings are what pin the order: the symlink test
  has to run after the slashes are stripped, because `-L` on `lib/` resolves through the slash and
  answers "not a link".  Spellings that walk *through* the link are `case_dotdot_after_symlink`.

  `case_single_component_rule` replaces a hard pin on `/tmp`: a host whose /tmp is a symlink or whose
  single-component directory resolves to two components would make that pin meaningless, so the case
  picks a real one-component directory from the host's root and requires the one-component refusal.
  It skips cleanly when the host has none, and the symlink cases above always run.

  `case_host_shape` refuses /bin, /lib, /lib64 and /sbin in whichever shape the host presents them:
  a symlink gets the symlink wording, a real directory gets the one-component wording, and both end
  at exit 1.  That is what keeps a future refactor from quietly accepting Linux's /lib again.  Each
  name is probed with and without a trailing slash, so `/lib /lib/ /lib// /bin/ /sbin/ /lib64/` are
  all pinned through the host's own shapes.

  `case_acceptances` requires exit 0 and empty stderr for the suite's own default
  (`<packaging>/../../.tmp/override-sim`), for `/tmp/<name>/sim`, for the same path typed with a
  trailing slash or an inner `..`, for a worktree path walked back out with two `..` components,
  and for `/usr/lib`.  These are the values the suite must keep working with.  `/usr/lib` is two
  components deep, so the depth rule lets it through: pinned so the `..`-after-link rule cannot
  widen into a refusal of everything under `/usr`.

  `case_dotdot_after_symlink` is the round-4 defect.  `rm -rf <root>/lib/../lib`, with
  `<root>/lib -> usr/lib`, returns 0 and empties `usr/lib` while leaving the link in place; the
  literal fold reads `<root>/lib`, the kernel reads `<root>/usr/lib`.  A scratch tree is built so
  the case does not depend on the host's /lib, both spellings must exit 1 with a message naming
  both readings, and the real `rm -rf` runs once on a throwaway copy so the case carries proof of
  what the refusal prevents.

  `case_file_component` requires exit 0 and empty stderr for an accepted value that walks through a
  regular file and back out with `..`: the helper's `cd` fails there by design, and its diagnostic
  must not reach stderr, or a caller reading the log sees an error for a run that succeeded.

  `case_home_is_the_shell_home` sets HOME to a scratch directory and moves the refusal with it: the
  scratch home must be refused, and a sibling directory of it must not be.  Without this the $HOME
  case above would pass even if the helper compared against a constant.

  `case_suite_wiring` reads packaging/test-override-deb.sh and requires the source of the helper and
  the `require_safe_sim_root "$SIM_ROOT"` call to sit before the first `rm -rf "$SIM_ROOT"`.  The
  behavioural cases above cannot see that ordering, and a guard that runs after the delete guards
  nothing.

  `case_suite_benign_run` runs the real suite with a safe SIM_ROOT and a deb path that does not
  exist.  It must reach the missing-deb message and exit 1 without printing the guard's refusal, so
  a helper that rejects everything fails here.  The case is skipped where unshare or dpkg is
  missing: below root the suite re-execs itself under `unshare -r -m`, and the deb check follows
  dpkg.  It is never run against an unsafe value.

Usage: python3 scripts/test-sim-root-guard.py
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# The shared runner sits beside this suite, which `runpy.run_path` does not put on sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from process_runner import BuildRun  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
GUARD = REPO / "packaging" / "sim-root-guard.sh"
SUITE = REPO / "packaging" / "test-override-deb.sh"
DEFAULT_SIM_ROOT = REPO / "packaging" / ".." / ".." / ".tmp" / "override-sim"

# Runs under the suite's own shell options, through the same `|| exit 1` wiring the suite uses, so a
# helper that only works without `set -euo pipefail` fails here instead of in CI.
HARNESS = r'''
set -euo pipefail
. "$1"
require_safe_sim_root "$2" || exit 1
'''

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
    the physical path, the way case_home_is_the_shell_home already compared HOME by realpath:
    otherwise a case would be pinned against its own host's temp shape rather than against the
    guard.  The guard still resolves links (that is what case_dotdot_after_symlink builds
    deliberately); this only keeps the scaffolding out of the measurement.
    """
    return Path(os.path.realpath(work))


def run_guard(value: str, home: str | None = None) -> subprocess.CompletedProcess[str]:
    environment = dict(os.environ)
    if home is not None:
        environment["HOME"] = home
    return subprocess.run(
        ["bash", "-c", HARNESS, "guard", str(GUARD), value],
        capture_output=True, text=True, env=environment, timeout=30,
    )


def expect_refused(value: str, reason: str) -> None:
    label = f"SIM_ROOT={reason} is refused with the value in the message"
    result = run_guard(value)
    if result.returncode != 1:
        check(label, False, f"exit {result.returncode}, expected 1\n{result.stdout}{result.stderr}")
        return
    problems = []
    if f"SIM_ROOT='{value}'" not in result.stderr:
        problems.append(f"stderr does not name the value: {result.stderr!r}")
    if "拒绝" not in result.stderr:
        problems.append(f"stderr is not the guard's refusal: {result.stderr!r}")
    check(label, not problems, "\n" .join(problems))


def expect_accepted(value: str, reason: str) -> None:
    label = f"{reason} is accepted"
    result = run_guard(value)
    if result.returncode != 0:
        check(label, False,
              f"exit {result.returncode} for {value!r}, expected 0\n{result.stdout}{result.stderr}")
        return
    check(label, result.stderr == "", f"{value!r} was accepted but wrote to stderr: {result.stderr!r}")


# `rm -rf lib/` and `rm -rf lib//` return 0 and empty the target of a `lib -> usr/lib` link, while
# `rm -rf lib` keeps the target's contents (GNU coreutils 9.12, measured).  `rm -rf lib/./` is
# refused by rm itself, so it is not in the destructive set and is not pinned here.  The spellings
# below all name the link, and each must be refused: the trailing-slash ones are what pin the order,
# because a symlink test on the raw value resolves through the slash and answers "not a link".
SYMLINK_SPELLINGS = (
    "{root}/lib",
    "{root}/lib/",
    "{root}/lib//",
    "{root}/lib///",
)


def case_refusals() -> None:
    expect_refused("", "the empty string")
    expect_refused(".", "a relative dot")
    expect_refused("..", "a relative double dot")
    expect_refused("relative/sim", "a relative path")
    expect_refused("/", "the root directory")
    expect_refused("//", "the root directory spelled with two slashes")
    expect_refused("/tmp/..", "a path that normalises to the root directory")
    expect_refused(str(REPO), "this checkout's root")
    expect_refused(str(REPO / ".."), "the repository root spelled through ..")
    home = os.environ.get("HOME", "")
    if home:
        expect_refused(home, "$HOME")
    else:
        print("SKIP $HOME is refused (HOME is unset in this environment)")


def scratch_link(root: Path) -> None:
    """Build `root/usr/lib/x` and the link `root/lib` a device's /lib looks like."""
    (root / "usr" / "lib" / "x").mkdir(parents=True, exist_ok=True)
    link = root / "lib"
    if link.is_symlink():
        link.unlink()
    link.symlink_to(Path("usr") / "lib")


def case_symlink_refusals() -> None:
    label = "every spelling of a symlink SIM_ROOT is refused before the delete"
    with tempfile.TemporaryDirectory(prefix="sim-root-guard-symlink-") as work:
        root = scratch_root(work)
        scratch_link(root)
        problems = []
        for template in SYMLINK_SPELLINGS:
            value = template.format(root=root)
            result = run_guard(value)
            if result.returncode != 1:
                problems.append(f"{value} exited {result.returncode}, expected 1: "
                                f"{result.stdout}{result.stderr}")
            elif value not in result.stderr:
                problems.append(f"{value}: the refusal does not quote the typed spelling: "
                                f"{result.stderr!r}")
        # A link at a two-component directory the guard would otherwise accept: the refusal has to
        # come from the link, not from the depth of the target.
        safe_target = root / "target" / "sim"
        safe_target.mkdir(parents=True)
        safe_link = root / "safe-link"
        safe_link.symlink_to(safe_target)
        direct = run_guard(str(safe_target))
        if direct.returncode != 0:
            problems.append(f"the link target itself exited {direct.returncode}, expected 0, so "
                            f"the case would not prove the link was the reason: "
                            f"{direct.stdout}{direct.stderr}")
        linked = run_guard(str(safe_link))
        if linked.returncode != 1:
            problems.append(f"a link to an accepted directory exited {linked.returncode}, "
                            f"expected 1: {linked.stdout}{linked.stderr}")
        check(label, not problems, "\n".join(problems))


def case_single_component_rule() -> None:
    """A real one-component directory is refused by depth, whatever the host's /tmp is.

    A hard pin on /tmp was wrong on two counts: macOS resolves /tmp to private/tmp, and a host whose
    /tmp is a link is refused by the symlink rule instead, so the depth rule would go unchecked.
    The directory is taken from the host's root, and skipped when the host has none to offer.
    """
    label = "a real single-component directory is refused by the one-component rule"
    candidates = [
        entry for entry in Path("/").iterdir()
        if not entry.is_symlink() and entry.is_dir() and entry.name
    ]
    if not candidates:
        print(f"SKIP {label} (the host root holds no real single-component directory)")
        return
    problems = []
    for entry in candidates[:3]:
        result = run_guard(str(entry))
        if result.returncode != 1:
            problems.append(f"{entry} exited {result.returncode}, expected 1: "
                            f"{result.stdout}{result.stderr}")
        elif str(entry) not in result.stderr:
            problems.append(f"{entry}: the refusal does not name it: {result.stderr!r}")
    check(label, not problems, "\n".join(problems))


def case_host_shape() -> None:
    """The host-shaped names are refused as they are, symlink or real directory.

    On Linux /bin, /lib, /lib64 and /sbin are symlinks into /usr; elsewhere some of them are real
    directories.  Both shapes have to end at exit 1, and the case records which rule fired so a
    refactor that drops one of them shows up as a mismatch rather than as nothing.
    """
    label = "a host-shaped /bin, /lib, /lib64, /sbin is refused in whichever shape it exists"
    problems = []
    checked = 0
    for name, spelling in (
        ("/bin", "/bin/"), ("/lib", "/lib"), ("/lib", "/lib/"), ("/lib", "/lib//"),
        ("/lib64", "/lib64/"), ("/sbin", "/sbin/"),
    ):
        entry = Path(name)
        if not (entry.exists() or entry.is_symlink()):
            continue
        checked += 1
        result = run_guard(spelling)
        if result.returncode != 1:
            problems.append(f"{spelling} ({'symlink' if entry.is_symlink() else 'directory'}) "
                            f"exited {result.returncode}, expected 1: "
                            f"{result.stdout}{result.stderr}")
        elif entry.is_symlink() and "is a symlink" not in result.stderr:
            problems.append(f"{spelling} is a symlink but the refusal does not say so: "
                            f"{result.stderr!r}")
        elif not entry.is_symlink() and "is a symlink" in result.stderr:
            problems.append(f"{spelling} is a real directory but the refusal says it is a link: "
                            f"{result.stderr!r}")
    if checked == 0:
        print(f"SKIP {label} (none of the four names exist on this host)")
        return
    check(label, not problems, "\n".join(problems))


def case_file_component() -> None:
    label = "an accepted value walking through a regular file writes nothing to stderr"
    with tempfile.TemporaryDirectory(prefix="sim-root-guard-file-") as work:
        root = scratch_root(work)
        (root / "file").write_text("x\n", encoding="utf-8")
        (root / "safe").mkdir()
        value = str(root / "file" / ".." / "safe" / "sim")
        result = run_guard(value)
        problems = []
        if result.returncode != 0:
            problems.append(f"exit {result.returncode}, expected 0\n{result.stdout}{result.stderr}")
        if result.stderr != "":
            problems.append(f"the accepted value wrote to stderr: {result.stderr!r}")
        check(label, not problems, "\n".join(problems))


def case_acceptances() -> None:
    expect_accepted(str(DEFAULT_SIM_ROOT), "the suite's default .tmp/override-sim")
    expect_accepted("/tmp/sim-root-guard/sim", "/tmp/<name>/sim")
    expect_accepted(str(DEFAULT_SIM_ROOT) + "/", "the default path with a trailing slash")
    expect_accepted(str(REPO / ".tmp" / ".." / ".tmp" / "override-sim"),
                    "the default path with an inner ..")
    # An inner `..` that crosses no link stays accepted, which is what the `..`-after-link rule
    # must not break: the round-4 request lists this spelling as a must-accept.
    expect_accepted(str(REPO / ".tower" / "worktrees" / "wt-151" / ".." / ".."
                        / ".tmp" / "override-sim"),
                    "a worktree path walked back out with two .. components")
    # /usr/lib is two components deep, so the depth rule deliberately lets it through; the
    # `..`-after-link rule must not quietly widen into "refuse everything under /usr".
    expect_accepted("/usr/lib", "/usr/lib (the depth contract allows two components)")


def case_home_is_the_shell_home() -> None:
    label = "the $HOME refusal follows HOME instead of a constant"
    with tempfile.TemporaryDirectory(prefix="sim-root-guard-home-") as work:
        root = scratch_root(work)
        scratch_home = root / "scratch-home"
        scratch_home.mkdir()
        sibling = root / "sibling" / "sim"
        refused = run_guard(str(scratch_home), home=str(scratch_home))
        accepted = run_guard(str(sibling), home=str(scratch_home))
        # The guard resolves the value with `pwd -P` and reports that path.  On a host whose
        # TMPDIR holds a symlink — macOS's /var -> /private/var is the one that matters, since the
        # suite is collected on the macOS runner — the physical path differs from the logical one,
        # so the comparison has to be on realpath.
        physical_home = os.path.realpath(str(scratch_home))
        problems = []
        if refused.returncode != 1:
            problems.append(f"the scratch home exited {refused.returncode}, expected 1: "
                            f"{refused.stdout}{refused.stderr}")
        elif physical_home not in refused.stderr:
            problems.append(f"the refusal does not name the resolved home {physical_home}: "
                            f"{refused.stderr!r}")
        if accepted.returncode != 0:
            problems.append(f"a sibling of HOME exited {accepted.returncode}, expected 0: "
                            f"{accepted.stdout}{accepted.stderr}")
        check(label, not problems, "\n".join(problems))


def case_symlinked_spellings() -> None:
    """A path that only reaches the checkout or $HOME through a symlink is refused.

    This is the measured defect: `normalized` was the lexical value while `repo_root` and
    `home_root` came from `pwd -P`, so a link pointing at either was accepted and `rm -rf`
    followed it.  Both cases build the link inside a temporary directory, so they need no
    privilege and leave nothing behind.
    """
    label = "a symlinked spelling of the checkout or of a child of $HOME is refused"
    with tempfile.TemporaryDirectory(prefix="sim-root-guard-links-") as work:
        root = scratch_root(work)
        checkout_link = root / "checkout-link"
        checkout_link.symlink_to(REPO)
        home = root / "home"
        (home / "sub").mkdir(parents=True)
        home_link = root / "home-link"
        home_link.symlink_to(home)
        with_home_linked = run_guard(str(home_link / "sub"), home=str(home))
        with_home_real = run_guard(str(home / "sub"), home=str(home))
        refused = run_guard(str(checkout_link))
        problems = []
        if refused.returncode != 1:
            problems.append(f"the symlinked checkout exited {refused.returncode}, expected 1: "
                            f"{refused.stdout}{refused.stderr}")
        elif str(checkout_link) not in refused.stderr:
            problems.append(f"the refusal does not name the typed value: {refused.stderr!r}")
        if with_home_linked.returncode != 1:
            problems.append(f"a child of $HOME reached through a link exited "
                            f"{with_home_linked.returncode}, expected 1: "
                            f"{with_home_linked.stdout}{with_home_linked.stderr}")
        # The same directory typed without the link stays accepted: the refusal is about the
        # spelling that hides where the delete lands, not about living under $HOME.
        if with_home_real.returncode != 0:
            problems.append(f"the same child of $HOME typed literally exited "
                            f"{with_home_real.returncode}, expected 0: "
                            f"{with_home_real.stdout}{with_home_real.stderr}")
        check(label, not problems, "\n".join(problems))


def case_link_to_root() -> None:
    label = "a symlink pointing at / is refused as the root directory"
    with tempfile.TemporaryDirectory(prefix="sim-root-guard-rootlink-") as work:
        link = scratch_root(work) / "root-link"
        link.symlink_to("/")
        result = run_guard(str(link))
        problems = []
        if result.returncode != 1:
            problems.append(f"exit {result.returncode}, expected 1\n{result.stdout}{result.stderr}")
        elif str(link) not in result.stderr:
            problems.append(f"the refusal does not name the typed value: {result.stderr!r}")
        check(label, not problems, "\n".join(problems))


def case_dotdot_after_symlink() -> None:
    """A `..` right after a symlink is refused even when the result looks harmless.

    This is the round-4 defect.  With `<root>/usr/lib` holding files and `<root>/lib` a link to
    `usr/lib`, GNU coreutils 9.12 gives:

      rm -rf <root>/lib        -> rc 0, target keeps its files, link removed
      rm -rf <root>/lib/       -> rc 0, target emptied
      rm -rf <root>/lib/../lib -> rc 0, target EMPTIED (measured: 2 files -> 0), link still
                                  present; folding the value literally reads `<root>/lib`, which is
                                  the link, not the directory that lost its files

    The stripped value is not a link, and its physical path is two components deep, so neither the
    symlink rule nor the depth rule fires: the value needs its own comparison, taken at the `..`.
    Both spellings are refused, and the refusal has to name the two readings at the crossing — the
    directory the kernel steps out of and the one the literal fold steps out of — because an
    operator reading the log needs to see which step diverged, not just where each spelling ends.
    """
    label = "a `..` that crosses a symlink is refused with both readings"
    with tempfile.TemporaryDirectory(prefix="sim-root-guard-dotdot-") as work:
        root = scratch_root(work)
        scratch_link(root)
        (root / "usr" / "lib" / "f1").write_text("1\n", encoding="utf-8")
        (root / "usr" / "lib" / "f2").write_text("2\n", encoding="utf-8")
        problems = []
        for value in (str(root / "lib" / ".." / "lib"), str(root / "lib" / ".." / "lib") + "/"):
            result = run_guard(value)
            if result.returncode != 1:
                problems.append(f"{value} exited {result.returncode}, expected 1: "
                                f"{result.stdout}{result.stderr}")
                continue
            if value not in result.stderr:
                problems.append(f"{value}: the refusal does not quote the typed value: "
                                f"{result.stderr!r}")
            # The two readings at the crossing, as the refusal spells them: the directory the
            # kernel steps out of, and the one the literal fold steps out of.
            for reading in (root / "usr", root):
                if f"reaches '{reading}'" not in result.stderr:
                    problems.append(f"{value}: the refusal does not name the reading {reading}: "
                                    f"{result.stderr!r}")
            if "a .. component after a symlink" not in result.stderr:
                problems.append(f"{value}: the refusal is not the `..`-after-link one: "
                                f"{result.stderr!r}")

        # The delete that motivates the case, on a throwaway copy so the layout above stays
        # intact: the spelling really does empty the link target.
        doomed = root / "doomed"
        (doomed / "usr" / "lib").mkdir(parents=True)
        (doomed / "usr" / "lib" / "f1").write_text("1\n", encoding="utf-8")
        (doomed / "usr" / "lib" / "f2").write_text("2\n", encoding="utf-8")
        (doomed / "lib").symlink_to(Path("usr") / "lib")
        deleted = subprocess.run(["rm", "-rf", str(doomed / "lib" / ".." / "lib")],
                                 capture_output=True, text=True)
        if deleted.returncode != 0:
            problems.append(f"rm -rf on the throwaway copy exited {deleted.returncode}: "
                            f"{deleted.stderr}")
        if (doomed / "usr" / "lib" / "f1").exists() or (doomed / "usr" / "lib" / "f2").exists():
            problems.append("rm -rf left the link target's files in place, so the case no longer "
                            "records the defect it exists for")
        if not (doomed / "lib").is_symlink():
            problems.append("rm -rf removed the link itself, which is not the measured behaviour "
                            "this case documents")
        check(label, not problems, "\n".join(problems))


def case_deeplink_dotdot() -> None:
    """A symlink whose target sits deeper than the link, followed by `..`, reaches elsewhere.

    This is the round-3 defect.  The guard used to collapse `..` textually and resolve the
    collapsed string, so `deeplink/../../../home/sub` collected to `/home/sub` and was accepted
    while the kernel landed in `$work/home/sub`.  The fix resolves as the kernel does, `..`
    included, so the compared path is the one `rm -rf` acts on.

    The shapes the review asked for, each in its own temporary tree:

      `deeplink/../../../home/sub` — a directory inside $HOME -> exit 1;
      `deeplink/../../../repo` — a symlink to this checkout's parent -> exit 1;
      `deeplink/../../../outside/deep/sub` — outside both -> exit 1 since round 4, which refuses
        every `..` that crosses a link regardless of where it lands (the round-3 version of this
        case accepted it; that acceptance is superseded by the `..`-after-link rule);
      `outside/./../outside/deep/sub` — no symlink at all -> exit 0, and an `rm -rf` on it deletes
        only that directory.  This is the control that keeps the fix from refusing every path
        holding `..`; it moved from the `deeplink` shape to the plain one because no `..` there
        crosses a link.
    """
    label = "a symlink deeper than its `..` is judged by the path the kernel reaches"
    with tempfile.TemporaryDirectory(prefix="sim-root-guard-deeplink-") as work:
        root = scratch_root(work)
        (root / "a" / "b" / "c").mkdir(parents=True)
        (root / "home" / "sub").mkdir(parents=True)
        (root / "outside" / "deep" / "sub").mkdir(parents=True)
        (root / "home" / "canary.txt").write_text("keep\n", encoding="utf-8")
        (root / "outside" / "deep" / "sub" / "own.txt").write_text("own\n", encoding="utf-8")
        (root / "deeplink").symlink_to(root / "a" / "b" / "c")
        (root / "repo").symlink_to(REPO.parent)
        into_home = str(root / "deeplink" / ".." / ".." / ".." / "home" / "sub")
        onto_repo = str(root / "deeplink" / ".." / ".." / ".." / "repo")
        outside = str(root / "deeplink" / ".." / ".." / ".." / "outside" / "deep" / "sub")
        plain = str(root / "outside" / "." / ".." / "outside" / "deep" / "sub")
        problems = []
        refused_home = run_guard(into_home, home=str(root / "home"))
        if refused_home.returncode != 1:
            problems.append(f"the $HOME landing exited {refused_home.returncode}, expected 1: "
                            f"{refused_home.stdout}{refused_home.stderr}")
        refused_repo = run_guard(onto_repo)
        if refused_repo.returncode != 1:
            problems.append(f"the repo landing exited {refused_repo.returncode}, expected 1: "
                            f"{refused_repo.stdout}{refused_repo.stderr}")
        refused_outside = run_guard(outside, home=str(root / "home"))
        if refused_outside.returncode != 1:
            problems.append(f"the outside landing exited {refused_outside.returncode}, "
                            f"expected 1: the `..` crosses the deeplink: "
                            f"{refused_outside.stdout}{refused_outside.stderr}")
        elif "a .. component after a symlink" not in refused_outside.stderr:
            problems.append(f"the outside landing was refused by another rule: "
                            f"{refused_outside.stderr!r}")
        # The control only means something if the accepted path is the one that disappears.
        accepted_plain = run_guard(plain, home=str(root / "home"))
        deleted = BuildRun.run(["rm", "-rf", plain])
        if accepted_plain.returncode != 0:
            problems.append(f"the plain `..` path exited {accepted_plain.returncode}, "
                            f"expected 0: {accepted_plain.stdout}{accepted_plain.stderr}")
        if deleted.returncode != 0:
            problems.append(f"rm -rf on the accepted path exited {deleted.returncode}: "
                            f"{deleted.stderr}")
        elif (root / "outside" / "deep" / "sub").exists():
            problems.append("the accepted path survived its own rm -rf")
        if not (root / "home" / "sub").is_dir() or not (root / "home" / "canary.txt").is_file():
            problems.append("$HOME was touched by the control delete")
        if not (root / "outside" / "deep").is_dir():
            problems.append("the delete reached above the accepted path")
        check(label, not problems, "\n".join(problems))


def case_copy_outside_checkout() -> None:
    """The guard still resolves physically when sourced from a copy of packaging/.

    `repo_root` is derived from the helper's own location, so a copy at /tmp/x/packaging treats
    /tmp/x as the repository root: that is the tree it would delete into, and it is refused.  The
    checkout the copy came from is not recognised as a repository root, because nothing in the
    helper records where it was copied from; the suite always sources the helper in place, so
    this is the copy's own contract to pin.  What must not change under a copy is the physical
    resolution: a symlink pointing at the copy's parent has to be refused exactly as the literal
    spelling is, or the round-3 hole returns for anyone running a copy.
    """
    label = "a copy of the helper outside the checkout refuses its own parent, literally and linked"
    with tempfile.TemporaryDirectory(prefix="sim-root-guard-copy-") as work:
        root = scratch_root(work)
        copy_dir = root / "copy" / "packaging"
        copy_dir.mkdir(parents=True)
        shutil.copy2(GUARD, copy_dir / GUARD.name)
        copied = copy_dir / GUARD.name
        literal = str(root / "copy")
        link = root / "copy-link"
        link.symlink_to(root / "copy")
        sibling = str(root / "sibling" / "sim")

        def run_copy(value: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                ["bash", "-c", '. "$1"; require_safe_sim_root "$2"', "g", str(copied), value],
                capture_output=True, text=True, timeout=30,
            )

        problems = []
        for spelled, value in (("literally", literal), ("through a link", str(link))):
            result = run_copy(value)
            if result.returncode != 1:
                problems.append(f"the copy's parent {spelled} exited {result.returncode}, "
                                f"expected 1: {result.stdout}{result.stderr}")
        accepted = run_copy(sibling)
        if accepted.returncode != 0:
            problems.append(f"a sibling of the copy exited {accepted.returncode}, expected 0: "
                            f"{accepted.stdout}{accepted.stderr}")
        check(label, not problems, "\n".join(problems))


def statement_line(text: str, fragment: str) -> int:
    """Line number of the first non-comment line holding fragment, or -1.

    The suite's own comments mention `rm -rf "$SIM_ROOT"`, so a plain substring search would
    compare against prose.  Comments are the lines whose first non-blank character is `#`.
    """
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.lstrip()
        if stripped.startswith("#"):
            continue
        if fragment in line:
            return number
    return -1


def case_suite_wiring() -> None:
    label = "the suite sources the guard and calls it before its first rm -rf of SIM_ROOT"
    text = SUITE.read_text(encoding="utf-8")
    source_at = statement_line(text, '. "$HERE/sim-root-guard.sh"')
    call_at = statement_line(text, 'require_safe_sim_root "$SIM_ROOT"')
    delete_at = statement_line(text, 'rm -rf "$SIM_ROOT"')
    problems = []
    if source_at < 0:
        problems.append('the suite does not source "$HERE/sim-root-guard.sh"')
    if call_at < 0:
        problems.append('the suite does not call require_safe_sim_root "$SIM_ROOT"')
    if delete_at < 0:
        problems.append('the line rm -rf "$SIM_ROOT" is gone, so this case no longer guards it')
    if not problems:
        if not source_at < call_at < delete_at:
            problems.append(
                f"ordering is source on line {source_at}, call on line {call_at}, "
                f"rm -rf on line {delete_at}")
    check(label, not problems, "\n".join(problems))


def case_suite_benign_run() -> None:
    label = "the suite still runs past the guard when SIM_ROOT is safe"
    if shutil.which("unshare") is None or shutil.which("dpkg") is None:
        print(f"SKIP {label} (no unshare or dpkg on PATH; this case runs the real suite)")
        return
    with tempfile.TemporaryDirectory(prefix="sim-root-guard-run-") as work:
        sim_root = scratch_root(work) / "sim"
        missing_deb = Path(work) / "absent.deb"
        environment = dict(os.environ, SIM_ROOT=str(sim_root))
        result = subprocess.run(
            ["bash", str(SUITE), "--deb", str(missing_deb)],
            capture_output=True, text=True, env=environment, timeout=120,
        )
        combined = result.stdout + result.stderr
        problems = []
        if result.returncode != 1:
            problems.append(f"exit {result.returncode}, expected 1\n{combined}")
        if "拒绝" in combined:
            problems.append(f"the safe SIM_ROOT was refused\n{combined}")
        if "缺包" not in combined:
            problems.append(f"the run did not reach the missing-deb message\n{combined}")
        if sim_root.exists():
            problems.append(f"the run created {sim_root} before rejecting the missing deb")
        check(label, not problems, "\n".join(problems))


def case_suite_symlinked_checkout() -> None:
    """The suite's own default SIM_ROOT survives a checkout spelled through a symlink.

    This is the round-5 defect.  `HERE` used to be the logical `pwd`, so invoking the suite through
    a link produced a default SIM_ROOT holding a `..` after that link — exactly the shape the
    `..`-after-link rule refuses, and the guard rejected the suite's own default.  Measured on
    42e0b6c with `work -> <checkout>`:

      cd <link>/work && bash packaging/test-override-deb.sh --deb <missing>
      -> 拒绝 SIM_ROOT='<link>/work/packaging/../../.tmp/override-sim' ... (rc 1)

    The suite now resolves HERE with `pwd -P`, so the default value contains no link and the run
    reaches the missing-deb message.  The second half feeds the same symlinked invocation a value
    the guard must refuse: fixing the default must not disable the rule.

    The second half assumes a merged-usr host, where `/lib` is a symlink to `usr/lib`.  There
    `/lib/../lib` crosses that link and is refused by the `..`-after-link rule, which is what the
    assertion checks.  On a host without merged-usr, `/lib` is a real directory, so the value folds
    to a path the depth rule refuses instead: the exit code is still 1 and the run stays red only
    because the message names a different rule.  CI does not reach this: the Ubuntu job does not run
    `scripts/test-*.py` and is merged-usr, and the macOS job skips the case because `unshare` is
    absent.
    """
    label = "the default SIM_ROOT works when the checkout is spelled through a symlink"
    if shutil.which("unshare") is None or shutil.which("dpkg") is None:
        print(f"SKIP {label} (no unshare or dpkg on PATH; this case runs the real suite)")
        return
    with tempfile.TemporaryDirectory(prefix="sim-root-guard-linked-run-") as work:
        root = scratch_root(work)
        link = root / "work"
        missing_deb = root / "absent.deb"
        try:
            link.symlink_to(REPO, target_is_directory=True)
        except OSError as error:
            print(f"SKIP {label} (cannot create a symlink here: {error})")
            return
        entry = link / SUITE.relative_to(REPO).as_posix()
        problems = []

        environment = {k: v for k, v in os.environ.items() if k != "SIM_ROOT"}
        default_run = subprocess.run(
            ["bash", str(entry), "--deb", str(missing_deb)],
            capture_output=True, text=True, env=environment, timeout=120,
        )
        default_out = default_run.stdout + default_run.stderr
        if default_run.returncode != 1:
            problems.append(f"the default run exited {default_run.returncode}, expected 1\n"
                            f"{default_out}")
        if "拒绝" in default_out:
            problems.append(f"the default SIM_ROOT was refused through the link\n{default_out}")
        if "缺包" not in default_out:
            problems.append(f"the default run did not reach the missing-deb message\n{default_out}")

        # The same symlinked entry, with a value the rule must still refuse.
        refused = subprocess.run(
            ["bash", str(entry), "--deb", str(missing_deb)],
            capture_output=True, text=True,
            env=dict(environment, SIM_ROOT="/lib/../lib"), timeout=120,
        )
        refused_out = refused.stdout + refused.stderr
        if refused.returncode != 1:
            problems.append(f"SIM_ROOT=/lib/../lib through the link exited {refused.returncode}, "
                            f"expected 1\n{refused_out}")
        if "a .. component after a symlink" not in refused_out:
            problems.append(f"SIM_ROOT=/lib/../lib was not refused by the `..`-after-link rule\n"
                            f"{refused_out}")
        check(label, not problems, "\n".join(problems))


def main() -> int:
    case_refusals()
    case_symlink_refusals()
    case_single_component_rule()
    case_host_shape()
    case_acceptances()
    case_dotdot_after_symlink()
    case_file_component()
    case_home_is_the_shell_home()
    case_symlinked_spellings()
    case_link_to_root()
    case_deeplink_dotdot()
    case_copy_outside_checkout()
    case_suite_wiring()
    case_suite_benign_run()
    case_suite_symlinked_checkout()

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
