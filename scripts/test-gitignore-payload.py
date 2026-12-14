#!/usr/bin/env python3
"""Regression tests for the payload rule in .gitignore.

The trap these cases guard against: the Python template section of .gitignore writes its directory
rules without a leading slash (``build/``, ``lib/``, ``var/``), so they match that name at any depth.
``packaging/override/payload/`` is a copy of the device filesystem, so ``payload/var/jb/var/log`` and
``payload/lib`` are real install paths (on device /var/jb/var/log and /var/jb/usr/lib). Before the fix
``git check-ignore`` named ``.gitignore:67 (var/)`` and ``.gitignore:63 (lib/)`` for those paths, and
because git never descends into an ignored directory, ``git add`` silently dropped every file a future
payload put there. ``payload/etc/`` was trackable, which is what made the trap invisible.

The cases pin both directions, because a rule that ignores nothing would pass the first two alone:

  lib/var/build/etc  a payload path whose first directory is lib, var, build or etc is trackable, and
                     appears in ``git status --untracked-files=all``. Checked without -v: a negation
                     match makes ``check-ignore -v`` exit 0 and print the ``!`` rule, so exit status
                     alone cannot tell "excluded" from "re-included", and only the untracked listing
                     reveals the parent-directory exclusion that is the real trap;
  nested             a path whose *second* directory is one of them (payload/usr/lib/x.dylib,
                     payload/var/jb/var/log/x) is trackable too, because the rule matches at any depth,
                     not only as the first segment;
  bundle             packaging/override/payload/Library/PreferenceBundles/ stays ignored, and the
                     comment naming it as the deliberate build-output exception stays in place;
  root               a root-level build/ directory is still ignored, as are root lib/ and var/, and
                     the nested __pycache__/ directories the template is there for;
  real               the committed .gitignore in this checkout passes the same probes, so the cases
                     above cannot pass against a copy while the shipped file regressed.

Every synthetic case builds its own throwaway repository, so no case depends on this checkout having a
payload directory, and each writes the .gitignore it is testing instead of mutating the real one.

Usage: python3 scripts/test-gitignore-payload.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parent.parent
GITIGNORE = REPOSITORY / ".gitignore"

PAYLOAD = "packaging/override/payload"

# The install paths a payload can hold. Every one of these was ignored before the fix except etc.
PAYLOAD_TRACKABLE = [
    f"{PAYLOAD}/lib/libfoo.dylib",
    f"{PAYLOAD}/var/jb/var/log/a.txt",
    f"{PAYLOAD}/build/x.o",
    f"{PAYLOAD}/etc/c.conf",
    f"{PAYLOAD}/usr/lib/libwebkit.dylib",
    f"{PAYLOAD}/usr/libexec/sunoaki/x.log",
    f"{PAYLOAD}/dist/x",
    f"{PAYLOAD}/share/x.mo",
]

# The one deliberate exception: build-override-deb.sh assembles this bundle from packaging/override/
# prefs/, and the tracked sources live there.
PAYLOAD_IGNORED = [
    f"{PAYLOAD}/Library/PreferenceBundles/WebKitOverridePrefs.bundle/Info.plist",
]

# Root-level build outputs the template section exists to ignore, plus a nested one whose ignore a
# reviewer might be tempted to drop along with the payload rules.
ROOT_IGNORED = [
    "build/out.o",
    "lib/x.so",
    "var/x",
    "scripts/__pycache__/x.cpython-312.pyc",
]

failures: list[str] = []


def fail(label: str, message: str) -> None:
    failures.append(f"{label}: {message}")


def run(root: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(root), *arguments],
                          capture_output=True, text=True, timeout=60)


def init(root: Path) -> None:
    """A repository with no user identity, so a commit never needs git config to be present."""
    run(root, "init", "--quiet")
    run(root, "config", "user.email", "test@example.invalid")
    run(root, "config", "user.name", "test")
    run(root, "config", "commit.gpgsign", "false")


def touch(root: Path, relative: str) -> None:
    destination = root / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text("", encoding="utf-8")


def check_ignored(root: Path, relative: str) -> bool:
    """True when git excludes the path.

    ``-q`` without ``-v`` and without ``--no-index``: the exit status is 0 only for an exclusion.
    ``--no-index`` is not used on purpose, because these repositories track nothing, and a path git
    does not know cannot be a tracked-file exception.
    """
    return run(root, "check-ignore", "--quiet", relative).returncode == 0


def untracked(root: Path) -> set[str]:
    result = run(root, "status", "--porcelain", "--untracked-files=all")
    if result.returncode != 0:
        raise SystemExit(f"git status failed in {root}: {result.stderr}")
    return {line[3:] for line in result.stdout.splitlines() if line.startswith("?? ")}


def expecting(label: str, ignore_text: str) -> None:
    """One synthetic repository: write ignore_text, create every probe, assert both directions."""
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        init(root)
        (root / ".gitignore").write_text(ignore_text, encoding="utf-8")
        for relative in PAYLOAD_TRACKABLE + PAYLOAD_IGNORED + ROOT_IGNORED:
            touch(root, relative)

        for relative in PAYLOAD_TRACKABLE:
            if check_ignored(root, relative):
                detail = run(root, "check-ignore", "-v", "--no-index", relative).stdout.strip()
                fail(label, f"{relative} is ignored ({detail or 'no rule printed'})")
        for relative in PAYLOAD_IGNORED:
            if not check_ignored(root, relative):
                fail(label, f"{relative} is trackable, but it is the deliberate build-output exception")
        for relative in ROOT_IGNORED:
            if not check_ignored(root, relative):
                detail = run(root, "check-ignore", "-v", "--no-index", relative).stdout.strip()
                fail(label, f"{relative} is trackable, but the template rule should still ignore it"
                            f"{'' if detail else ' (no rule matched)'}")

        visible = untracked(root)
        for relative in PAYLOAD_TRACKABLE:
            if relative not in visible:
                fail(label, f"{relative} is missing from git status --untracked-files=all, "
                            f"so git add would not see a file there")
        for relative in PAYLOAD_IGNORED + ROOT_IGNORED:
            if relative in visible:
                fail(label, f"{relative} appears as untracked, so the exclusion stopped working")


def case_payload_paths() -> None:
    expecting("payload", GITIGNORE.read_text(encoding="utf-8"))


def case_without_the_payload_rule() -> None:
    """The negative control: without the rule the suite fails, so it is testing the rule.

    The template lines are written here as the toptal template writes them — unanchored, matching at
    any depth — which is the state that produced the trap. Only the probes whose name a rule in this
    short template actually matches are here; the payload rules elsewhere in the suite cover the rest.
    """
    template = "\n".join(["build/", "dist/", "lib/", "var/", "target/",
                          f"{PAYLOAD}/Library/PreferenceBundles/", ""])
    swallows = [
        f"{PAYLOAD}/lib/libfoo.dylib",
        f"{PAYLOAD}/usr/lib/libwebkit.dylib",
        f"{PAYLOAD}/var/jb/var/log/a.txt",
        f"{PAYLOAD}/build/x.o",
        f"{PAYLOAD}/dist/x",
        f"{PAYLOAD}/target/x",
    ]
    survives = [f"{PAYLOAD}/etc/c.conf"]
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        init(root)
        (root / ".gitignore").write_text(template, encoding="utf-8")
        for relative in swallows + survives:
            touch(root, relative)
        swallowed = [relative for relative in swallows + survives if check_ignored(root, relative)]
    if swallowed != swallows:
        fail("control", f"the bare template should swallow {swallows} and nothing else, "
                        f"it swallowed {swallowed}")


def case_rule_precedes_the_bundle_exception() -> None:
    """The re-include has to come before the bundle rule: git applies the last matching rule."""
    text = GITIGNORE.read_text(encoding="utf-8")
    reinclude = f"!/{PAYLOAD}/**"
    bundle = f"{PAYLOAD}/Library/PreferenceBundles/"
    try:
        payload = text.index(reinclude)
        exception = text.index(bundle)
    except ValueError as error:
        fail("order", f"a rule the suite pins is gone from .gitignore: {error}")
        return
    if payload > exception:
        fail("order", "the payload re-include sits after the PreferenceBundles rule, so the "
                      "bundle rule would be overridden by it instead of the other way round")


def case_bundle_comment_names_the_exception() -> None:
    lines = GITIGNORE.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        if line.strip() == f"{PAYLOAD}/Library/PreferenceBundles/":
            preceding = "\n".join(lines[max(0, index - 6):index])
            if "build-override-deb.sh" not in preceding:
                fail("comment", "the PreferenceBundles rule no longer says it is a build output "
                                "assembled by build-override-deb.sh")
            return
    fail("comment", f"the PreferenceBundles rule is gone from .gitignore")


def case_real_checkout() -> None:
    """Probe the committed file through this checkout, not a copy.

    git check-ignore --no-index is what makes this safe: the paths need not exist, and nothing here
    is staged or committed.
    """
    if run(REPOSITORY, "rev-parse", "--git-dir").returncode != 0:
        print("not inside a git checkout, skipping the real-tree case", file=sys.stderr)
        return
    for relative in PAYLOAD_TRACKABLE:
        result = run(REPOSITORY, "check-ignore", "-v", "--no-index", relative)
        # A negation match exits 0 and prints the ! rule; only a non-! rule is a real exclusion.
        rule = result.stdout.strip()
        if rule and not rule.split(":", 2)[-1].lstrip().startswith("!"):
            fail("real", f"{relative} is ignored by {rule}")
    for relative in PAYLOAD_IGNORED:
        if not check_ignored(REPOSITORY, relative):
            fail("real", f"{relative} is trackable in this checkout, but it is a build output")


def main() -> int:
    case_payload_paths()
    case_without_the_payload_rule()
    case_rule_precedes_the_bundle_exception()
    case_bundle_comment_names_the_exception()
    case_real_checkout()

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
