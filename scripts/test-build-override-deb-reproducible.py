#!/usr/bin/env python3
"""Regression tests for the two steps that make packaging/build-override-deb.sh reproducible.

The defect these cases pin is that two runs of the build over one unchanged source tree produced
different packages. Measured on eaf014a before the fix: 40128 and 40130 bytes, 34523 differing
bytes under `cmp -l`, every difference inside a tar header mtime field. dpkg-deb 1.23.12's
documentation says SOURCE_DATE_EPOCH is "used to clamp the mtime in the tar file entries", and
clamping alone is not enough: an entry already older than the epoch keeps its own mtime and that
value lands in the header verbatim. Staging a file touched to 2020-01-01 under a fixed epoch
still changed the package here, which is why the script forces every staged entry to the epoch
with `find "$STAGE" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +` instead of relying on the
clamp.

The cases:

  `case_fixed_epoch` builds twice with SOURCE_DATE_EPOCH fixed and requires the two packages to
  be byte-identical, so a second run of the same tree is the same artifact.

  `case_older_mtime` touches a tracked payload source file to 2020-01-01 — older than the epoch —
  and requires the package to be unchanged. This is the case clamping alone fails: the header
  would carry 2020-01-01 and the package would grow by ten bytes. It also reads every tar header
  back and requires the epoch in all of them, which a run that had dropped the find but kept the
  export would not satisfy.

  `case_newer_mtime` touches the same file to 2030 and requires the package to be unchanged as
  well, which is what the clamp already guaranteed; it stays here so the fix cannot regress into
  "normalise only the older entries".

  `case_structure` reads the script and requires the export before the dpkg-deb call, the
  `touch -h` normalisation after the chmod block and before dpkg-deb, and the default epoch taken
  from `git log -1 --format=%ct`. `-h` is asserted because the payload holds five symlinks and a
  touch without it follows them instead of stamping the link itself.

  `case_default_epoch` runs the build with SOURCE_DATE_EPOCH unset and requires every tar header
  in the package to carry the checkout's commit time, so "stable per commit" is measured rather
  than inferred from the source text.

The suite restores any source mtime it touches, so a run leaves `git status` clean.

Usage: python3 scripts/test-build-override-deb-reproducible.py
"""
from __future__ import annotations

import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "packaging" / "build-override-deb.sh"

# A fixed epoch that is neither the commit time nor "now", so a run that leaked the real clock
# into the package cannot pass by coincidence. 2020-09-13T12:26:40Z.
FIXED_EPOCH = 1600000000
# Older than FIXED_EPOCH, which is the only direction the clamp does not cover.
OLDER_MTIME = 1577836800  # 2020-01-01T00:00:00Z
# Newer than FIXED_EPOCH and than any checkout, so the clamp is what applies to it.
NEWER_MTIME = 1893456000  # 2030-01-01T00:00:00Z

# A tracked payload source file: the build copies it with `cp -a`, so its mtime reaches the
# staging tree unchanged and then lands in the tar header.
PAYLOAD_FILE = REPO / "packaging/override/payload/usr/libexec/sunoaki/override_merge.py"

AR_MAGIC = b"!<arch>\n"

failures: list[str] = []


def check(label: str, condition: bool, detail: str) -> None:
    if condition:
        print(f"PASS {label}")
        return
    failures.append(f"{label}: {detail}")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ar_members(data: bytes) -> dict[str, bytes]:
    """Split a deb's ar container into name → member bytes, skipping the even-byte padding."""
    if not data.startswith(AR_MAGIC):
        raise ValueError("the package does not start with the ar magic")
    members: dict[str, bytes] = {}
    offset = len(AR_MAGIC)
    while offset + 60 <= len(data):
        header = data[offset:offset + 60]
        name = header[:16].decode("ascii").rstrip()
        size = int(header[48:58].decode("ascii").strip())
        body = data[offset + 60:offset + 60 + size]
        members[name] = body
        offset += 60 + size + (size % 2)
    return members


def deb_mtimes(deb: Path) -> list[int]:
    """Every mtime in data.tar, read back through the gzip member rather than `dpkg-deb -c`."""
    members = ar_members(deb.read_bytes())
    with tarfile.open(fileobj=io.BytesIO(members["data.tar.gz"]), mode="r:gz") as archive:
        return [member.mtime for member in archive.getmembers()]


def run_build(out: Path, epoch: int | None) -> subprocess.CompletedProcess[str]:
    """Run the real build into out, with SOURCE_DATE_EPOCH set to epoch or dropped entirely.

    The script copies the preference bundle into the payload tree it reads from, and that
    directory is ignored by git. A run of the real script in place would therefore leave it in
    the checkout, so this removes it again when the run is what created it.
    """
    bundle = REPO / "packaging/override/payload/Library/PreferenceBundles"
    preexisting = bundle.exists()
    environment = dict(os.environ)
    if epoch is None:
        environment.pop("SOURCE_DATE_EPOCH", None)
    else:
        environment["SOURCE_DATE_EPOCH"] = str(epoch)
    try:
        return subprocess.run(
            ["bash", str(SCRIPT), "--out", str(out)],
            capture_output=True, text=True, env=environment, timeout=180,
        )
    finally:
        if not preexisting and bundle.exists():
            shutil.rmtree(bundle)


def build_once(work: Path, name: str, epoch: int | None) -> tuple[Path, str] | None:
    """Build into work/name and return the package path and combined output, or None on failure."""
    out = work / name
    out.mkdir()
    result = run_build(out, epoch)
    if result.returncode != 0:
        return None
    packages = sorted(out.glob("*.deb"))
    if len(packages) != 1:
        return None
    return packages[0], result.stdout + result.stderr


def failed_build(detail: str) -> None:
    print(detail, file=sys.stderr)


def with_mtime(path: Path, seconds: int, action):
    """Run action with path's mtime set to seconds, restoring the original mtime afterwards."""
    original = path.stat().st_mtime
    os.utime(path, (seconds, seconds))
    try:
        return action()
    finally:
        os.utime(path, (original, original))


def case_fixed_epoch() -> None:
    label = "two builds at a fixed epoch are byte-identical"
    with tempfile.TemporaryDirectory(prefix="override-deb-epoch-") as work:
        root = Path(work)
        first = build_once(root, "first", FIXED_EPOCH)
        second = build_once(root, "second", FIXED_EPOCH)
        if first is None or second is None:
            check(label, False, "one of the two builds exited non-zero")
            return
        (one, _), (two, _) = first, second
        problems = []
        if one.stat().st_size != two.stat().st_size:
            problems.append(f"sizes differ: {one.stat().st_size} and {two.stat().st_size}")
        if sha256(one) != sha256(two):
            problems.append(f"sha256 differs: {sha256(one)} and {sha256(two)}")
        check(label, not problems, "\n".join(problems))


def case_older_mtime() -> None:
    label = "a payload file older than the epoch does not change the package"
    with tempfile.TemporaryDirectory(prefix="override-deb-older-") as work:
        root = Path(work)
        baseline = build_once(root, "baseline", FIXED_EPOCH)
        if baseline is None:
            check(label, False, "the baseline build exited non-zero")
            return
        before, _ = baseline

        def build_older():
            return build_once(root, "older", FIXED_EPOCH)

        after = with_mtime(PAYLOAD_FILE, OLDER_MTIME, build_older)
        if after is None:
            check(label, False, "the build with the older mtime exited non-zero")
            return
        older, _ = after
        problems = []
        if sha256(older) != sha256(before):
            problems.append(
                f"sha256 changed from {sha256(before)} to {sha256(older)}")
        # Every header, not just the touched file's: the find stamps the whole staged tree, and a
        # run that stamped only files would leave the five symlinks at their source mtime.
        unexpected = sorted({mtime for mtime in deb_mtimes(older) if mtime != FIXED_EPOCH})
        if unexpected:
            problems.append(f"tar headers carry {unexpected} instead of {FIXED_EPOCH}")
        check(label, not problems, "\n".join(problems))


def case_newer_mtime() -> None:
    label = "a payload file newer than the epoch does not change the package"
    with tempfile.TemporaryDirectory(prefix="override-deb-newer-") as work:
        root = Path(work)
        baseline = build_once(root, "baseline", FIXED_EPOCH)
        if baseline is None:
            check(label, False, "the baseline build exited non-zero")
            return
        before, _ = baseline

        def build_newer():
            return build_once(root, "newer", FIXED_EPOCH)

        after = with_mtime(PAYLOAD_FILE, NEWER_MTIME, build_newer)
        if after is None:
            check(label, False, "the build with the newer mtime exited non-zero")
            return
        newer, _ = after
        check(label, sha256(newer) == sha256(before),
              f"sha256 changed from {sha256(before)} to {sha256(newer)}")


def case_structure() -> None:
    label = "the script exports the epoch and normalises the staged tree before dpkg-deb"
    text = SCRIPT.read_text(encoding="utf-8")
    lines = text.splitlines()
    problems = []

    build_at = [index for index, line in enumerate(lines)
                if re.match(r"^\s*dpkg-deb\s+--build\b", line)]
    export_at = [index for index, line in enumerate(lines)
                 if re.match(r"^\s*export\s+SOURCE_DATE_EPOCH\s*$", line)]
    find_at = [index for index, line in enumerate(lines)
               if re.match(r'^\s*find\s+"\$STAGE"[^\n]*\btouch\b', line)]

    if len(build_at) != 1:
        problems.append(f"expected one dpkg-deb --build line, found {len(build_at)}")
    if len(export_at) != 1:
        problems.append(f"expected one `export SOURCE_DATE_EPOCH`, found {len(export_at)}")
    if len(find_at) != 1:
        problems.append(f"expected one normalisation find over $STAGE, found {len(find_at)}")
    if problems:
        check(label, False, "; ".join(problems))
        return

    build, export, find = build_at[0], export_at[0], find_at[0]
    if export > build:
        problems.append("the export sits after the dpkg-deb call")
    if find > build:
        problems.append("the normalisation find sits after the dpkg-deb call")
    if find < export:
        problems.append("the normalisation find sits before the epoch is resolved")

    normalise = lines[find]
    if "-h" not in normalise.split():
        problems.append(f"the normalisation find does not carry -h: {normalise.strip()}")
    if '"@$SOURCE_DATE_EPOCH"' not in normalise:
        problems.append(
            f"the normalisation find does not stamp @$SOURCE_DATE_EPOCH: {normalise.strip()}")

    # The stamp has to come after the chmod block: a chmod does not change mtime, but the later
    # `chmod 644` on the bundle binary is the last statement that touches the hatched tree, and a
    # find placed above the copies would leave the copied files' mtimes in place.
    copies = [index for index, line in enumerate(lines) if line.startswith("cp -a ")]
    if not copies:
        problems.append("no `cp -a` into the staging tree was found to anchor the copy order")
    elif find < max(copies):
        problems.append("the normalisation find sits before the last copy into $STAGE")

    if "git -C \"$REPO\" log -1 --format=%ct" not in text:
        problems.append("the default epoch is not taken from `git log -1 --format=%ct`")

    check(label, not problems, "\n".join(problems))


def commit_time() -> int | None:
    result = subprocess.run(["git", "-C", str(REPO), "log", "-1", "--format=%ct"],
                            capture_output=True, text=True)
    if result.returncode != 0:
        return None
    stamp = result.stdout.strip()
    return int(stamp) if stamp.isdigit() else None


def case_default_epoch() -> None:
    label = "with SOURCE_DATE_EPOCH unset the package carries the commit time"
    expected = commit_time()
    if expected is None:
        check(label, False, f"{REPO} has no git commit time to default to")
        return
    with tempfile.TemporaryDirectory(prefix="override-deb-default-") as work:
        built = build_once(Path(work), "default", None)
        if built is None:
            check(label, False, "the build exited non-zero with SOURCE_DATE_EPOCH unset")
            return
        package, _ = built
        unexpected = sorted({mtime for mtime in deb_mtimes(package) if mtime != expected})
        check(label, not unexpected,
              f"tar headers carry {unexpected} instead of the commit time {expected}")


def main() -> int:
    if shutil.which("dpkg-deb") is None:
        print("dpkg-deb is not on PATH, so the build under test cannot run; "
              "the suite cannot be skipped into a pass", file=sys.stderr)
        return 2

    case_structure()
    case_fixed_epoch()
    case_older_mtime()
    case_newer_mtime()
    case_default_epoch()

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
