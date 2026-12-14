#!/usr/bin/env python3
"""Regression tests for the three steps that make packaging/build-override-deb.sh reproducible.

The defect these cases pin is that two runs of the build over one unchanged source tree produced
different packages. On eaf014a, which exported no epoch at all, every staged entry carried the
build-time mtime into the tar header: three consecutive builds of the same tree at umask 022 gave
40132, 40134 and 40136 bytes, and reading the two archives back showed the entries differed in the
mtime field and in nothing else (name, mode, owner, size and type all matched). Those sizes move
with the second the build ran in and with the umask, so they identify the defect's shape rather
than a fixed number.
dpkg-deb 1.23.12's documentation says
SOURCE_DATE_EPOCH is "used to clamp the mtime in the tar file entries", and clamping alone is not
enough: an entry already older than the epoch keeps its own mtime and that value lands in the
header verbatim. Staging a file touched to 2020-01-01 under FIXED_EPOCH still changed the package
(40090 to 40100 bytes), which is why the script forces every staged entry to the epoch with
`find "$STAGE" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +` instead of relying on the clamp.

A second leak sat in the directory modes: `mktemp -d` and `cp -a` hand the staging tree whatever
umask the build ran under, and the existing chmod block only normalised `-type f`. Measured at
FIXED_EPOCH before `find "$STAGE" -type d -exec chmod 0755 {} +` existed: umask 022, 077, 002 and
027 gave 40104, 40098, 40098 and 40100 bytes. Comparing the 022 and 002 packages entry by entry,
three directory entries carried different modes — `./var`,
`./var/jb/Library/PreferenceBundles/` and its `WebKitOverridePrefs.bundle/`, 755 under 022 against
775 under 002. All four give one 40090-byte package with one sha256 after the line was added, and
all 14 directory entries are 755.

Every absolute size below is quoted with the epoch it was measured at. The default epoch is the
checkout's HEAD commit time, so an absolute package size moves with every commit; only a size
measured at a pinned epoch is comparable across tips.

The cases:

  `case_fixed_epoch` builds twice with SOURCE_DATE_EPOCH fixed and requires the two packages to
  be byte-identical, so a second run of the same tree is the same artifact.

  `case_older_mtime` touches a tracked payload source file to 2020-01-01 — older than
  FIXED_EPOCH — and requires the package to be unchanged. This is the case clamping alone fails:
  at FIXED_EPOCH the header would carry 2020-01-01 and the package would grow by ten bytes
  (40090 to 40100 at FIXED_EPOCH). It also reads every tar header back and requires the
  epoch in all of them, which a run that had dropped the find but kept the export would not
  satisfy.

  `case_newer_mtime` touches the same file to 2030 and requires the package to be unchanged as
  well, which is what the clamp already guaranteed; it stays here so the fix cannot regress into
  "normalise only the older entries".

  `case_umask` builds the same prepared tree under umask 022, 077 and 002 and requires one sha256
  and one size. This is the only case that would notice a directory mode the staging tree
  inherited from the caller's umask, because every other case runs under whichever umask the
  suite was started with.

  `case_structure` reads the script and requires the export before the dpkg-deb call, the
  `chmod 0755` over the staged directories and the `touch -h` normalisation after the chmod block
  and before dpkg-deb, and the default epoch taken from `git log -1 --format=%ct`. The `-h` is
  asserted because five payload entries are symlinks to files that do not exist on the build
  host: a touch without `-h` fails on each of them, `find -exec` returns non-zero, `set -e`
  aborts step 7 and no package is produced.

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
# The umasks the umask case builds under. 022 is the common default, 077 leaves the staging tree
# with group and other write bits cleared entirely, and 002 leaves group write in place, which is
# what turned the directory entries 775 in the measurement that motivated the directory chmod.
UMASKS = (0o022, 0o077, 0o002)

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


class BuildRun(subprocess.CompletedProcess[str]):
    """One build's output, decoded as UTF-8 with undecodable bytes replaced, and its stderr kept.

    This is a CompletedProcess, so every call site reads `returncode`, `stdout` and `stderr` as it
    did when the runner asked subprocess for text. It does not ask subprocess: `text=True` decodes
    with the locale encoding and strict errors, so one byte outside UTF-8 raised UnicodeDecodeError
    out of the sibling suite scripts/test-build-override-deb-installed-size.py on macos-15 run
    49315709459 and took every later check with it. Decoding here turns such a byte into U+FFFD and
    keeps the raw bytes, which `detail` prints so a reader can see which byte arrived.
    """

    raw_stderr: bytes

    def __init__(self, result: subprocess.CompletedProcess[bytes]) -> None:
        stderr = result.stderr or b""
        super().__init__(result.args, result.returncode,
                         (result.stdout or b"").decode("utf-8", errors="replace"),
                         stderr.decode("utf-8", errors="replace"))
        self.raw_stderr = stderr

    def detail(self) -> str:
        """Both streams decoded, then the raw stderr as escaped bytes and as hex.

        The decoded text cannot carry the undecodable bytes: each one reads as U+FFFD. The repr
        escapes them, and the hex listing names each one as a byte value.
        """
        return "\n".join([f"exit {self.returncode}",
                          f"stdout:\n{self.stdout}",
                          f"stderr:\n{self.stderr}",
                          f"raw stderr ({len(self.raw_stderr)} bytes): {self.raw_stderr!r}",
                          f"raw stderr bytes: {self.raw_stderr.hex(' ')}"])


def run_build(out: Path, epoch: int | None, umask: int | None = None) -> subprocess.CompletedProcess[str]:
    """Run the real build into out, with SOURCE_DATE_EPOCH set to epoch or dropped entirely.

    umask, when given, is applied to the build process before it starts. The staging tree inherits
    the caller's umask through `mktemp -d` and `cp -a`, so this is how the umask case reproduces a
    build run under a different umask without changing the shell the suite runs in.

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
    if umask is None:
        argv = ["bash", str(SCRIPT), "--out", str(out)]
    else:
        # The umask is a shell builtin with no environment form, so it has to be set by the shell
        # that launches the build. `exec` keeps the build's pid and exit status the same.
        argv = ["bash", "-c", f'umask {umask:03o}; exec bash "$@"', "bash",
                str(SCRIPT), "--out", str(out)]
    try:
        # Bytes, not text: BuildRun decodes, so a child byte outside UTF-8 becomes U+FFFD in the
        # message instead of raising out of this call.
        return BuildRun(subprocess.run(argv, capture_output=True, env=environment, timeout=180))
    finally:
        if not preexisting and bundle.exists():
            shutil.rmtree(bundle)


def build_once(work: Path, name: str, epoch: int | None,
               umask: int | None = None) -> tuple[Path | None, str]:
    """Build into work/name and return the package path, or None, plus the run's detail.

    The detail is the runner's decoded output with the raw stderr beside it, so a case that fails
    on a non-zero exit reports the bytes the build wrote rather than only its exit status.
    """
    out = work / name
    out.mkdir()
    result = run_build(out, epoch, umask)
    packages = sorted(out.glob("*.deb"))
    if result.returncode != 0 or len(packages) != 1:
        return None, result.detail()
    return packages[0], result.detail()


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
        one, one_detail = build_once(root, "first", FIXED_EPOCH)
        two, two_detail = build_once(root, "second", FIXED_EPOCH)
        if one is None or two is None:
            check(label, False, "one of the two builds exited non-zero or made no package:\n"
                                f"first:\n{one_detail}\nsecond:\n{two_detail}")
            return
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
        before, baseline_detail = build_once(root, "baseline", FIXED_EPOCH)
        if before is None:
            check(label, False, "the baseline build exited non-zero or made no package:\n"
                                f"{baseline_detail}")
            return

        def build_older():
            return build_once(root, "older", FIXED_EPOCH)

        older, older_detail = with_mtime(PAYLOAD_FILE, OLDER_MTIME, build_older)
        if older is None:
            check(label, False, f"the build with the older mtime exited non-zero or made no "
                                f"package:\n{older_detail}")
            return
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
        before, baseline_detail = build_once(root, "baseline", FIXED_EPOCH)
        if before is None:
            check(label, False, "the baseline build exited non-zero or made no package:\n"
                                f"{baseline_detail}")
            return

        def build_newer():
            return build_once(root, "newer", FIXED_EPOCH)

        newer, newer_detail = with_mtime(PAYLOAD_FILE, NEWER_MTIME, build_newer)
        if newer is None:
            check(label, False, f"the build with the newer mtime exited non-zero or made no "
                                f"package:\n{newer_detail}")
            return
        check(label, sha256(newer) == sha256(before),
              f"sha256 changed from {sha256(before)} to {sha256(newer)}")


def case_umask() -> None:
    label = "builds under different umasks give one sha256 and one size"
    with tempfile.TemporaryDirectory(prefix="override-deb-umask-") as work:
        root = Path(work)
        built = {}
        for umask in UMASKS:
            package, detail = build_once(root, f"umask-{umask:03o}", FIXED_EPOCH, umask)
            if package is None:
                check(f"{label} (umask {umask:03o})", False,
                      f"the build exited non-zero or made no package:\n{detail}")
                return
            built[umask] = package

        reference = built[UMASKS[0]]
        problems = []
        for umask, package in built.items():
            if package.stat().st_size != reference.stat().st_size:
                problems.append(
                    f"umask {umask:03o} gives {package.stat().st_size} bytes, "
                    f"umask {UMASKS[0]:03o} gives {reference.stat().st_size}")
            if sha256(package) != sha256(reference):
                problems.append(
                    f"umask {umask:03o} gives sha256 {sha256(package)}, "
                    f"umask {UMASKS[0]:03o} gives {sha256(reference)}")
        check(label, not problems, "\n".join(problems))


def case_structure() -> None:
    label = "the script fixes the epoch and the directory modes, then normalises mtimes, before dpkg-deb"
    text = SCRIPT.read_text(encoding="utf-8")
    lines = text.splitlines()
    problems = []

    build_at = [index for index, line in enumerate(lines)
                if re.match(r"^\s*dpkg-deb\s+--build\b", line)]
    export_at = [index for index, line in enumerate(lines)
                 if re.match(r"^\s*export\s+SOURCE_DATE_EPOCH\s*$", line)]
    find_at = [index for index, line in enumerate(lines)
               if re.match(r'^\s*find\s+"\$STAGE"[^\n]*\btouch\b', line)]
    # The directory-mode fix has to be its own statement over $STAGE: normalising `-type f` is
    # what left the directory entries to the caller's umask in the first place.
    dir_at = [index for index, line in enumerate(lines)
              if re.match(r'^\s*find\s+"\$STAGE"\s+-type\s+d\s+-exec\s+chmod\s+0?755\s', line)]

    if len(build_at) != 1:
        problems.append(f"expected one dpkg-deb --build line, found {len(build_at)}")
    if len(export_at) != 1:
        problems.append(f"expected one `export SOURCE_DATE_EPOCH`, found {len(export_at)}")
    if len(find_at) != 1:
        problems.append(f"expected one normalisation find over $STAGE, found {len(find_at)}")
    if len(dir_at) != 1:
        problems.append(f"expected one `find \"$STAGE\" -type d -exec chmod 0755`, found {len(dir_at)}")
    if problems:
        check(label, False, "; ".join(problems))
        return

    build, export, find, directory = build_at[0], export_at[0], find_at[0], dir_at[0]
    if export > build:
        problems.append("the export sits after the dpkg-deb call")
    if find > build:
        problems.append("the normalisation find sits after the dpkg-deb call")
    if find < export:
        problems.append("the normalisation find sits before the epoch is resolved")
    if directory > build:
        problems.append("the directory-mode find sits after the dpkg-deb call")
    if directory > find:
        problems.append("the directory-mode find sits after the mtime normalisation")

    normalise = lines[find]
    if "-h" not in normalise.split():
        problems.append(f"the normalisation find does not carry -h: {normalise.strip()}")
    if '"@$SOURCE_DATE_EPOCH"' not in normalise:
        problems.append(
            f"the normalisation find does not stamp @$SOURCE_DATE_EPOCH: {normalise.strip()}")

    # The stamp has to come after the chmod block: a chmod does not change mtime, but the later
    # `chmod 644` on the bundle binary is the last statement that touches the staged tree, and a
    # find placed above the copies would leave the copied files' mtimes in place.
    copies = [index for index, line in enumerate(lines) if line.startswith("cp -a ")]
    if not copies:
        problems.append("no `cp -a` into the staging tree was found to anchor the copy order")
    elif find < max(copies):
        problems.append("the normalisation find sits before the last copy into $STAGE")
    elif directory < max(copies):
        problems.append("the directory-mode find sits before the last copy into $STAGE")

    if "git -C \"$REPO\" log -1 --format=%ct" not in text:
        problems.append("the default epoch is not taken from `git log -1 --format=%ct`")

    check(label, not problems, "\n".join(problems))


def commit_time() -> int | None:
    # Decoded by BuildRun like the build runner: a strict decode here would abort the suite the
    # same way, and this reads a child's output as that runner does.
    result = BuildRun(subprocess.run(["git", "-C", str(REPO), "log", "-1", "--format=%ct"],
                                     capture_output=True))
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
        package, detail = build_once(Path(work), "default", None)
        if package is None:
            check(label, False, f"the build exited non-zero with SOURCE_DATE_EPOCH unset, or made "
                                f"no package:\n{detail}")
            return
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
    case_umask()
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
