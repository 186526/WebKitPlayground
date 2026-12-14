#!/usr/bin/env python3
"""Regression tests for the temporary paths packaging/build-override-deb.sh creates.

The defect these cases pin is one line of shell: bash keeps only the last EXIT trap.  The script
used to install `trap 'rm -rf "$STAGE"' EXIT` when it made the staging directory, then a second
`trap 'rm -f "$expected" "$actual_list"' EXIT` when it made the two read-back files.  The second
trap replaced the first, so every successful run — and every run that failed after the read-back
started — left one /tmp/tmp.* staging directory behind.  Cleaning up with a single handler had to
cover all three paths, because the last trap installed is the only one that runs.

The cases:

  `case_one_exit_trap` reads the script and requires exactly one EXIT trap, whose handler names the
  staging directory and both read-back files.  A second `trap ... EXIT` anywhere fails here first.

  `case_stubbed_success` runs the real script in place, with `--out` pointing at a fresh directory
  and TMPDIR pointing at another.  dpkg-deb is a stand-in on PATH that records the staged tree and
  serves it back in `-c`/`-f` form, so the run needs neither dpkg-deb nor a network.  Afterwards
  TMPDIR must be empty and the staging directory the stand-in recorded must be gone.

  `case_stubbed_failure` runs twice with a failure forced on each side of the second mktemp, which
  is where the old wiring went wrong: once it dies in step 8 with both read-back files on disk, once
  in step 7 with only the staging directory.  Both must still leave TMPDIR empty.

  `case_prefix_wiring` guards the cases above against passing for the wrong reason.  It copies the
  packaging tree, runs the copy unchanged as a control, then rewires the copy to the two-trap shape
  the script shipped before this fix and requires the leak to reappear, on the success path and on
  the step-8 failure path.  A TMPDIR assertion that had stopped noticing leftovers would fail here
  instead of going green.

  `case_real_dpkg_deb` runs the script with the host's dpkg-deb when one is installed, so the stub
  cannot hide a build step that has stopped working.

  `case_missing_gnu_tool` runs this suite twice under a PATH of its own making, once with nothing on
  it and once with only a link to the host's sha256sum.  Each run must exit 2 naming the tool the
  PATH lacks, and neither may print a traceback: a binary absent from PATH raises FileNotFoundError
  inside the probe, before the exit-2 message could be reached.

  `case_unbraced_multibyte` reads every tracked shell script as bytes and rejects an unbraced
  `$name` that sits directly against a non-ASCII byte.  macOS /bin/bash is 3.2.57, and in a UTF-8
  LC_CTYPE it scans a variable name with isalnum(), which Darwin answers true for 0xC0-0xFF minus
  0xD7/0xF7.  So `$installed_size（` reads the name `installed_size\\xef`, and under `set -u` the
  script aborts with `installed_size\\xef: unbound variable`.  That is what macos-15 run
  49346602753 step 4 reported.  `${installed_size}（` names the same variable on every bash.
  The scan is by shebang, not by extension: packaging/override/DEBIAN/postinst and postrm carry no
  .sh suffix and two sites each.  The byte test is done on the file's bytes, never on decoded text,
  so a multi-byte character cannot be split by a text decoder before the check.

GNU coreutils is required, not skipped: the script reads `sha256sum` and `stat -c %s`, and BSD
spellings make the script itself fail.  A host without them exits 2 with the reason, because a
skipped suite here would report success while testing nothing.

Usage: python3 scripts/test-build-override-deb-temp.py
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# The shared runner sits beside this suite, which `runpy.run_path` does not put on sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from process_runner import BuildRun  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "packaging" / "build-override-deb.sh"

# The stand-in records the staged tree into $STUB_LIST so `-c` can serve it back, and the Depends
# line from the staged control file into $STUB_DEPENDS so `-f` answers from the real metadata.
# `--build` writes a placeholder package, which is all the script's size line reads.  The stage is
# the second-to-last argument and the output package the last, which is the order the script calls
# with.  `stat` is deliberately left unresolved to the host: it is GNU coreutils, which the suite
# requires anyway.
STUB = r'''#!/bin/sh
set -eu
stage=
previous=
for argument in "$@"; do
  stage=$previous
  previous=$argument
done
output=$previous
case "$1" in
  --build)
    printf '%s\n' "$stage" >> "$STUB_LOG"
    if [ "${STUB_FAIL_BUILD:-0}" = 1 ]; then
      printf 'dpkg-deb: error: stand-in build failed\n' >&2
      exit 1
    fi
    : > "$STUB_LIST"
    find "$stage" -mindepth 1 -print | while IFS= read -r path; do
      relative=${path#"$stage"/}
      case "$relative" in
        DEBIAN|DEBIAN/*) continue;;
      esac
      mode=$(stat -c '%A' "$path")
      size=$(stat -c '%s' "$path") || size=0
      printf '%s root/root %s 2026-01-01 00:00 ./%s\n' "$mode" "$size" "$relative"
    done > "$STUB_LIST"
    if [ -n "${STUB_EXTRA:-}" ]; then
      printf '%s root/root 0 2026-01-01 00:00 %s\n' '-rw-r--r--' "$STUB_EXTRA" >> "$STUB_LIST"
    fi
    awk '/^Depends: /{sub(/^Depends: /, ""); print; exit}' \
      "$stage/DEBIAN/control" > "$STUB_DEPENDS"
    printf 'dpkg-deb stand-in\n' > "$output"
    ;;
  -c)
    cat "$STUB_LIST"
    ;;
  -f)
    cat "$STUB_DEPENDS"
    ;;
  *)
    printf 'dpkg-deb stand-in: unsupported call %s\n' "$*" >&2
    exit 2
    ;;
esac
'''


failures: list[str] = []

# `trap <handler> EXIT`, where the handler is whatever bash accepts: a bare function name, or a
# quoted string that holds spaces of its own.  The trailing anchor keeps a trap on another signal
# from matching, and the multi-line flag is off on purpose: the script writes each trap on one line.
TRAP_RE = re.compile(r"^[ \t]*trap[ \t]+(.+?)[ \t]+EXIT[ \t]*$", re.MULTILINE)


def exit_traps(text: str) -> list[str]:
    return TRAP_RE.findall(text)


def check(label: str, condition: bool, detail: str) -> None:
    if condition:
        print(f"PASS {label}")
        return
    failures.append(f"{label}: {detail}")


def run_probe(argv: list[str]) -> subprocess.CompletedProcess[str] | None:
    """Run one GNU-tool probe, or None when the binary is not on PATH at all.

    Bytes are captured and decoded by BuildRun for the same reason the build runners do it: a probe
    that raised on its output would abort the suite before it could name the missing tool.
    """
    try:
        return BuildRun(subprocess.run(argv, capture_output=True))
    except FileNotFoundError:
        return None


def missing_gnu_tool() -> str | None:
    """Name the GNU coreutils tool the script needs and this host lacks, or None."""
    with tempfile.NamedTemporaryFile() as probe:
        sha = run_probe(["sha256sum", "--version"])
        if sha is None:
            return "GNU coreutils sha256sum (not on PATH)"
        if sha.returncode != 0 or "GNU coreutils" not in sha.stdout:
            return "GNU coreutils sha256sum (its --version does not name GNU coreutils)"
        size = run_probe(["stat", "-c", "%s", probe.name])
        if size is None:
            return "GNU coreutils stat (not on PATH)"
        if size.returncode != 0 or not size.stdout.strip().isdigit():
            return "GNU coreutils stat (stat -c %s did not print a size)"
    return None


def write_stub(bin_dir: Path) -> None:
    path = bin_dir / "dpkg-deb"
    path.write_text(STUB, encoding="utf-8")
    path.chmod(0o755)


def run_build(root: Path, script: Path, *, stub: bool = True,
              extra: dict[str, str] | None = None) -> tuple[subprocess.CompletedProcess[str], Path, Path]:
    """Run the script against fresh TMPDIR and --out directories under root.

    The script copies the preference bundle into the payload tree it reads from, and that directory
    is ignored by git.  A run of the real script in place would therefore leave it in the checkout,
    so this removes it again when the run is what created it.
    """
    tmp = root / "tmp"
    out = root / "out"
    tmp.mkdir(parents=True)
    out.mkdir()
    bundle = script.parent / "override" / "payload" / "Library" / "PreferenceBundles"
    bundle_preexisting = bundle.exists()
    environment = dict(os.environ)
    environment["TMPDIR"] = str(tmp)
    if stub:
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_stub(bin_dir)
        environment["PATH"] = f"{bin_dir}:{environment.get('PATH', '')}"
        environment["STUB_LOG"] = str(root / "stub.log")
        environment["STUB_LIST"] = str(root / "stub.list")
        environment["STUB_DEPENDS"] = str(root / "stub.depends")
    environment.update(extra or {})
    try:
        result = BuildRun(subprocess.run(
            ["bash", str(script), "--out", str(out)],
            capture_output=True, env=environment, timeout=180,
        ))
    finally:
        if not bundle_preexisting and bundle.exists():
            shutil.rmtree(bundle)
    return result, tmp, out


def leftovers(tmp: Path) -> list[str]:
    return sorted(entry.name for entry in tmp.iterdir())


def staged_stage(root: Path) -> Path | None:
    """The staging directory the stand-in was handed, or None when it never ran."""
    log = root / "stub.log"
    if not log.is_file():
        return None
    lines = log.read_text(encoding="utf-8").splitlines()
    return Path(lines[0]) if lines else None


def failed(result: subprocess.CompletedProcess[str], expected: str) -> str:
    return f"expected {expected!r}\n{result.detail()}"


def case_one_exit_trap() -> None:
    label = "the script installs exactly one EXIT trap covering the stage and both read-back files"
    text = SCRIPT.read_text(encoding="utf-8")
    traps = exit_traps(text)
    if len(traps) != 1:
        check(label, False, f"found {len(traps)} EXIT trap(s): {traps}")
        return
    handler = traps[0].strip("'\"")
    definition = re.search(rf"^{re.escape(handler)}\(\) \{{\n(.*?)^\}}", text, re.MULTILINE | re.DOTALL)
    inspected = definition.group(1) if definition else traps[0]
    missing = [name for name in ("STAGE", "expected", "actual_list") if name not in inspected]
    check(label, not missing,
          f"the handler {handler!r} does not clean {missing}; it reads:\n{inspected}")


def case_stubbed_success() -> None:
    label = "a stubbed build leaves TMPDIR empty, using the repository shim and payload"
    with tempfile.TemporaryDirectory(prefix="override-deb-success-") as work:
        root = Path(work)
        result, tmp, out = run_build(root, SCRIPT)
        combined = result.stdout + result.stderr
        stage = staged_stage(root)
        problems = []
        if result.returncode != 0:
            check(label, False, failed(result, "exit 0"))
            return
        if leftovers(tmp):
            problems.append(f"the run left {leftovers(tmp)} in TMPDIR")
        if stage is None:
            problems.append("dpkg-deb was never handed a staging directory")
        elif stage.exists():
            problems.append(f"staging directory {stage} still exists")
        if "shim ok: 6534e5d5e75c35176809c152140555a964e8d6a3c5003e1734ec9eb264c2ca29" not in combined:
            problems.append("the run did not report the repository shim's sha256")
        if "包：" not in result.stdout or not any(out.iterdir()):
            problems.append(f"no package was reported in {out}")
        check(label, not problems, "\n".join(problems) + f"\n{combined}")


def case_stubbed_failure(extra: dict[str, str], expected: str) -> None:
    label = f"a stubbed failure ({expected}) leaves TMPDIR empty"
    with tempfile.TemporaryDirectory(prefix="override-deb-failure-") as work:
        root = Path(work)
        result, tmp, _out = run_build(root, SCRIPT, extra=extra)
        if result.returncode == 0:
            check(label, False, failed(result, "a non-zero exit"))
            return
        if expected not in result.stderr:
            check(label, False, failed(result, expected))
            return
        if "包：" in result.stdout:
            check(label, False, f"the run still reported a package:\n{result.stdout}")
            return
        stage = staged_stage(root)
        check(label, leftovers(tmp) == [], f"the run left {leftovers(tmp)} in TMPDIR")
        check(label + ", and the recorded stage is gone",
              stage is not None and not stage.exists(),
              f"staging directory {stage} still exists")


def prefix_wiring(text: str) -> str:
    """Rewire the script to the two-trap shape it shipped before this fix.

    Both trap statements are reinstated where the script used to put them: one right after the
    staging directory is made, one right after the two read-back files are made.  The single
    handler the script installs now is dropped, which is what leaves the staging directory
    unremoved once the second trap runs.
    """
    unwired, removed = re.subn(r"^[ \t]*trap[ \t]+.+?[ \t]+EXIT[ \t]*\n", "", text, flags=re.MULTILINE)
    if removed != 1:
        raise AssertionError(f"expected one EXIT trap to drop, found {removed}")
    stage_anchor = "STAGE=$(mktemp -d)\n"
    list_anchor = "actual_list=$(mktemp)\n"
    if unwired.count(stage_anchor) != 1 or unwired.count(list_anchor) != 1:
        raise AssertionError("the anchors the pre-fix wiring sits on are not unique")
    unwired = unwired.replace(
        stage_anchor,
        stage_anchor + "trap 'rm -rf \"$STAGE\"' EXIT\n", 1)
    unwired = unwired.replace(
        list_anchor,
        list_anchor + "trap 'rm -f \"$expected\" \"$actual_list\"' EXIT\n", 1)
    return unwired


def probe_tree(root: Path, text: str) -> Path:
    """Write a copy of the packaging tree with the given script text, and link the other roots.

    The script resolves its own directory and its payload from it, so a copy has to bring the
    whole packaging/ tree along.  pages/, scripts/ and docs/ are only read by the secret scan, so
    they can be links to the checkout.
    """
    probe = root / "probe"
    shutil.copytree(REPO / "packaging", probe / "packaging", symlinks=True)
    copy = probe / "packaging" / SCRIPT.name
    copy.write_text(text, encoding="utf-8")
    for tree in ("pages", "scripts", "docs"):
        (probe / tree).symlink_to(REPO / tree)
    return copy


def case_prefix_wiring() -> None:
    label = "the pre-fix two-trap wiring leaks the stage where the fixed script does not"
    text = SCRIPT.read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="override-deb-prefix-") as work:
        root = Path(work)
        control = probe_tree(root / "control", text)
        result, tmp, _out = run_build(root / "control", control)
        if result.returncode != 0:
            check(label + " (control run)", False, failed(result, "exit 0"))
            return
        check(label + " (control run)", leftovers(tmp) == [],
              f"the unchanged copy left {leftovers(tmp)} in TMPDIR, so the probe is not faithful")

        try:
            prefix = prefix_wiring(text)
        except AssertionError as error:
            check(label, False, str(error))
            return
        prefixed = probe_tree(root / "prefix", prefix)
        result, tmp, _out = run_build(root / "prefix", prefixed)
        if result.returncode != 0:
            check(label, False, failed(result, "exit 0"))
            return
        leaked = leftovers(tmp)
        check(label, len(leaked) == 1 and leaked[0].startswith("tmp."),
              f"the pre-fix wiring left {leaked} in TMPDIR instead of the one stage directory")

        # The same wiring on the failure path the old script also leaked through: both read-back
        # files exist by the time step 8 rejects the path set, so the second trap is the live one.
        result, tmp, _out = run_build(root / "prefix-failure", prefixed,
                                      extra={"STUB_EXTRA": "./var/jb/unexpected"})
        if result.returncode == 0:
            check(label + " on the failure path", False, failed(result, "a non-zero exit"))
            return
        leaked = leftovers(tmp)
        check(label + " on the failure path", len(leaked) == 1 and leaked[0].startswith("tmp."),
              f"the pre-fix wiring left {leaked} in TMPDIR instead of the one stage directory")


def run_suite_with_path(root: Path, directory: Path) -> subprocess.CompletedProcess[str]:
    """Run this suite with PATH reduced to directory, as the tower's reproduction does."""
    environment = {"PATH": str(directory), "HOME": str(root), "TMPDIR": str(root)}
    return BuildRun(subprocess.run([sys.executable, str(Path(__file__).resolve())],
                                   capture_output=True, env=environment, timeout=120))


def case_missing_gnu_tool() -> None:
    label = "a PATH without a GNU tool makes the suite exit 2 naming it, not raise"
    with tempfile.TemporaryDirectory(prefix="override-deb-missing-") as work:
        root = Path(work)
        # The empty PATH lacks both tools; the second PATH holds sha256sum but not stat, which is
        # where a probe that only handled the non-GNU case still raised before returning the name.
        # main() has already required both tools of this host, so sha256sum is there to link.
        empty = root / "empty"
        empty.mkdir()
        partial = root / "partial"
        partial.mkdir()
        (partial / "sha256sum").symlink_to(shutil.which("sha256sum"))
        for name, directory in (("sha256sum", empty), ("stat", partial)):
            result = run_suite_with_path(root, directory)
            combined = result.stdout + result.stderr
            problems = []
            if result.returncode != 2:
                problems.append(f"exit {result.returncode}, expected 2")
            if f"GNU coreutils {name} (not on PATH)" not in combined:
                problems.append(f"no message naming {name} (not on PATH)")
            if "Traceback" in combined:
                problems.append("a traceback replaced the message")
            check(f"{label} ({name})", not problems, "\n".join(problems) + f"\n{combined}")


def shell_scan_targets() -> list[Path]:
    """Every tracked shell script in the checkout, found by shebang as well as by suffix.

    `git ls-files` keeps the list to tracked files, so a stray script in a build tree is not read.
    A file counts as shell when its name ends in .sh or .zsh, or when its first line is a shebang
    naming one of the shells.  The suffix test alone would miss packaging/override/DEBIAN/postinst
    and postrm, where four of the eighteen sites this scan guards used to sit.
    """
    tracked = subprocess.run(["git", "-C", str(REPO), "ls-files", "-z"],
                             capture_output=True, check=True).stdout.split(b"\0")
    shell = re.compile(rb"\b(bash|/sh|dash|ksh|zsh)\b")
    targets = []
    for name in tracked:
        if not name:
            continue
        path = REPO / name.decode()
        if name.endswith((b".sh", b".zsh")):
            targets.append(path)
            continue
        try:
            with open(path, "rb") as handle:
                first = handle.readline()
        except OSError:
            continue
        if first.startswith(b"#!") and shell.search(first):
            targets.append(path)
    return targets


# A `$` and an identifier, with no braces.  `$$`, `$1` and `${...}` do not match, and the scan only
# reports a match whose very next byte is non-ASCII, which is the byte bash 3.2 folds into the name.
UNBRACED_VAR_RE = re.compile(rb"\$[A-Za-z_][A-Za-z0-9_]*")


def unbraced_multibyte_sites(data: bytes) -> list[tuple[int, bytes]]:
    """(line number, matched `$name`) for every unbraced variable against a byte >= 0x80."""
    sites = []
    for match in UNBRACED_VAR_RE.finditer(data):
        following = data[match.end():match.end() + 1]
        if following and following[0] >= 0x80:
            sites.append((data[:match.start()].count(b"\n") + 1, match.group()))
    return sites


def case_unbraced_multibyte() -> None:
    label = "no tracked shell script reads a variable against a byte >= 0x80 without braces"
    targets = shell_scan_targets()
    found = []
    for path in targets:
        with open(path, "rb") as handle:
            for line, variable in unbraced_multibyte_sites(handle.read()):
                found.append(f"{path.relative_to(REPO)}:{line}: {variable.decode()}")
    check(label, not found,
          "brace these, or bash 3.2 in a UTF-8 locale folds the next byte into the name:\n  "
          + "\n  ".join(found))


def case_real_dpkg_deb() -> None:
    label = "the script still builds a package with the host's dpkg-deb"
    if shutil.which("dpkg-deb") is None:
        print(f"SKIP {label} (no dpkg-deb on PATH; the stubbed cases cover the cleanup)")
        return
    with tempfile.TemporaryDirectory(prefix="override-deb-real-") as work:
        root = Path(work)
        result, _tmp, out = run_build(root, SCRIPT, stub=False)
        if result.returncode != 0:
            check(label, False, failed(result, "exit 0"))
            return
        packages = sorted(out.glob("*.deb"))
        check(label, len(packages) == 1 and packages[0].stat().st_size > 0,
              f"expected one package in {out}, found {[p.name for p in packages]}\n{result.stdout}")


def main() -> int:
    missing = missing_gnu_tool()
    if missing is not None:
        print(f"this host lacks {missing}, which packaging/build-override-deb.sh requires; "
              f"the suite cannot be skipped into a pass", file=sys.stderr)
        return 2

    case_one_exit_trap()
    case_missing_gnu_tool()
    case_unbraced_multibyte()
    case_stubbed_success()
    case_stubbed_failure({"STUB_EXTRA": "./var/jb/unexpected"}, "载荷路径集合与预期不一致")
    case_stubbed_failure({"STUB_FAIL_BUILD": "1"}, "stand-in build failed")
    case_prefix_wiring()
    case_real_dpkg_deb()

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
