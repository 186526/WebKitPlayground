#!/usr/bin/env python3
"""Regression tests for the Installed-Size packaging/build-override-deb.sh declares and gates.

The defect these cases pin is a hand-maintained number that had drifted. On ab452b9
packaging/override/DEBIAN/control declared `Installed-Size: 260` while extracting the built package
with `dpkg-deb -x` and reading it with `du -sk` gave 196 KiB: 33% high. dpkg reads the field only to
estimate free space, so installation stayed correct and nothing noticed the drift. Nothing in the
build looked at the field at all — step 9 asserted the Depends literal and no other control field.

The field cannot be taken from `du -sk`, which is what the device-deb pipeline does at
scripts/package-webkit-device-deb.sh:1549 and what the measurement above used. Block usage is a
property of the filesystem, not of the payload: the same staged tree reads 196 KiB on tmpfs and 216
KiB on btrfs (`/tmp` against `/var/tmp` on the host this was measured on), and the 20 KiB difference
is exactly the five framework symlinks — 0 blocks each on tmpfs, 8 blocks (4 KiB) each on btrfs. A
block-derived literal would put a different control file, and therefore a different package byte
stream, on different hosts, which is the byte-reproducibility
scripts/test-build-override-deb-reproducible.py pins.

So the script computes the field from file sizes alone: sum every regular file's byte count under
the staged payload and round the total up to KiB once. The payload as it stands is 176640 bytes, so
the field is 173. Rounding each file up first would give 178; the single rounding is the formula the
script states in its comment, and 173 is what these cases pin.

The cases:

  `case_real_package` builds with the host's own dpkg-deb and requires `dpkg-deb -f <deb>
  Installed-Size` to equal the byte total of the package's extracted tree rounded up once, and that
  total and the field to equal the pinned 176640 bytes and 173 KiB. This is the case that reads the
  field out of the artifact, so a build that computed the number and then failed to write it into
  the staged control cannot pass.

  `case_non_utf8_stderr` runs the same runner twice against bytes that are not UTF-8: once on a
  stub that writes b'before\xef\x41after\n' to stderr and exits 3, once on a copy of packaging/
  with that same printf and an `exit 1` inserted before the closing report. The stub half requires
  the call to return rather than raise, the exit status to be the stub's, the decoded text to hold
  a U+FFFD between `before` and `after`, and the failure detail to name the `ef 41` pair. The stub
  half runs with LC_ALL and LANG pinned to C, so the bytes are the same on every host; the pin
  reaches the child only, and this process decodes what it captured, so what that half proves is
  strict-versus-replace decoding and the raw-byte evidence, not locale-independence. The copy
  half requires the same of a real build, under the suite's own environment, so the detail a
  failing case prints is the one an operator would read on the runner. The runner decodes the
  child's bytes as UTF-8 with errors='replace' instead of subprocess's `text=True`, which decodes
  with the locale encoding and strict errors: on macos-15 run 49315709459 a single 0xef byte at
  offset 110 of the build's stderr raised UnicodeDecodeError out of this suite after one PASS,
  which took the other ten checks and every suite after it in the step with it. What wrote that
  byte is still unknown, so the point is that the next run reports it instead of aborting.

  `case_stale_declaration` ages the tracked control file to `Installed-Size: 260` on a copy of the
  tree and requires the build to fail naming both 260 and 173. The `sed` write still replaces the
  field with the computed value, so what fails here is the comparison against the tracked
  declaration.

  `case_missing_write` drops the `sed` write and ages the tracked control file the same way. The
  staged control then carries 260 into the package, and the build has to fail through the other
  comparison, the one that recomputes from the staged payload. Together with the case above it pins
  both comparisons rather than one that shadows the other.

  `case_filesystem` stages the same payload on each filesystem this host offers and requires one
  Installed-Size on all of them. It also extracts each package on that filesystem and prints the
  `du -sk` reading beside the field, so the divergence that rules `du` out stays visible: 196 or 216
  against 173 on the Linux host this was measured on. Those two numbers are printed, never asserted
  — they are properties of tmpfs and btrfs, not of the payload — and the case is skipped when the
  host offers only one filesystem to stage on, which is what macos-15 does.

  `case_umask` builds under umask 022, 077 and 002 and requires one Installed-Size and one sha256.
  The computation reads no mode, so the umask cannot move the number; the sha256 half is the M153
  property that a mode-dependent value would break.  When the digests do differ, the case reads
  both tar members of each package back through a small ar reader and Python's tarfile, and names
  the first entry whose (mode, uid, gid, uname, gname, mtime, size, type) differs from the 022
  build, with both sides.  A digest alone says a fixed-width header field drifted but not which
  one, and `dpkg-deb -c` prints neither the mtime nor the numeric owner, so the comparison reads
  the members rather than that listing.  macos-15 run 49346602753 reported three digests and one
  byte size, which is the shape this diagnostic names on the next run; on Linux the case passes
  and the diagnostic never prints.

  `case_symlink_modes` covers the five `Library/WebKitOverride/*.framework` symlinks, the entry
  macos-15 run 49369162718 named first. `find "$STAGE" -type d -exec chmod 0755` cannot match a
  symlink and `-type f` cannot either, so the link's own mode reached the tar header: 0755 under
  umask 022, 0700 under 077, 0775 under 002 — three sha256 values for one Installed-Size and one byte
  size. Linux's lstat reports 0777 for every symlink, which is why the same tree never drifted on
  this host; APFS stores the link's own bits, and `cp -a` creates each link at the destination under
  the build's umask, since `-p` does not restore a symlink's mode. The script now runs
  `find "$STAGE" -type l -exec chmod -h 0777 {} +`, so both platforms write the 0777 the Linux
  archive already carried. `-h` is required: without it chmod resolves the link, the target
  `../Frameworks/<name>.framework` does not exist on the build host, each of the five fails, `find
  -exec` returns non-zero and `set -e` aborts step 7.

  The mode equality itself is only observable on macOS, and the case says so rather than implying
  otherwise. `os.chmod(path, mode, follow_symlinks=False)` raises NotImplementedError on Linux, and
  lstat there always reports 0777, so any tar header written on this host carries 0777 for the link
  whatever the build did: an assertion on the mode, or on the three umask builds agreeing, passes
  here with or without the fix. What the case does prove on this host is the invocation, through a
  `chmod` shim first on PATH that records its arguments and refuses a spelling that would
  dereference a link. The build has to succeed through the shim, and the marker has to hold a call
  whose targets include one of the five links and that spells `-h 0777` in front of them, so both
  ways this line can be wrong fail here: deleting it records no such call, and dropping `-h` makes
  the shim refuse and the build stop. The modes are read back too, as a report rather than a claim.
  case_umask stays the authority for the drift, because only macOS can produce three different modes.

  Two structural cases pin the text as well: `case_symlink_structure` requires exactly one
  `find "$STAGE" -type l -exec chmod -h 0777` line, after the directory-mode line and before
  `dpkg-deb --build`, and `case_symlink_without_h` rewrites a copy of the packaging tree with that
  line minus `-h` and requires the build to fail without reporting a package, which is the
  dangling-target failure the comment claims rather than a reading of the text.

  `case_macos_surface` puts two shims first on PATH and builds through them: a `find` that rejects
  `-printf` the way BSD find does, and a `sed` that rejects a bare `-i` the way BSD sed does. The
  shim build has to succeed and produce the same bytes as a build without the shims in the same run
  — same size and same sha256, field 173 — because .github/workflows/build-webkit.yml runs every
  scripts/test-*.py suite on macos-15 with only `dpkg` and `coreutils` installed, and coreutils'
  gnubin supplies `stat`, `touch` and `mv` but not `find` or `sed`. Neither size nor digest is a
  constant: Apple's zlib writes OS_CODE 19 at offset 9 of every gzip member header where Linux
  writes 3, which changes the package digest without changing a payload byte, so only the
  same-host comparison carries meaning. Two more checks close the case from both sides: each shim
  appends its name to the file named by `M157_SHIM_SEEN`, and the case requires both names to be
  there, so a build that never resolved the shims fails even though its bytes match; and each shim
  is run directly to require that it still rejects the BSD-incompatible form, so a shim that had
  become a pass-through cannot make the use check vacuous.

  `case_structure` reads the script and requires the computation to sit after the payload copy and
  before the dpkg-deb call, to read file sizes rather than blocks through a spelling BSD find
  accepts, to write the control through a temp file and `mv` rather than `sed -i`, and the gate to
  compare the staged value with both the recomputation and the tracked declaration, with `die`
  messages that name both numbers.

The cases that need a wrong declaration or a missing write run a copy of the packaging tree, so the
tracked control file is never rewritten.

Usage: python3 scripts/test-build-override-deb-installed-size.py
"""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

# The shared runner sits beside this suite, which `runpy.run_path` does not put on sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from process_runner import BuildRun  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "packaging" / "build-override-deb.sh"
CONTROL = REPO / "packaging" / "override" / "DEBIAN" / "control"

# The formula the script states and this suite pins: every regular file's size under the staged
# payload, summed, rounded up to KiB once.
PAYLOAD_BYTES = 176640
PAYLOAD_SIZE = 173
STALE_SIZE = 260

# Two bytes no UTF-8 decoder accepts: 0xEF opens a three-byte sequence and 0x41 is not a
# continuation byte. The text on either side stays readable, so the case can require both, and the
# runner has to turn the pair into U+FFFD instead of raising.
INVALID_SEQUENCE = b"before\xef\x41after\n"

# One fixed epoch, so the package size and sha256 are comparable across the builds one case makes.
# No package size or digest is pinned as a constant: dpkg-deb's two gzip members carry zlib's
# OS_CODE at offset 9 of each member header, 3 on Linux and 19 on Apple, so the same payload
# compresses to different bytes on the two platforms this suite runs on. Every size and digest
# this file checks is compared against another build made on the same host.
FIXED_EPOCH = 1600000000

failures: list[str] = []


def check(label: str, condition: bool, detail: str) -> None:
    if condition:
        print(f"PASS {label}")
        return
    failures.append(f"{label}: {detail}")


def regular_file_bytes(tree: Path) -> int:
    """Every regular file's size under tree, summed. Symlinks and directories contribute nothing."""
    return sum(path.stat().st_size for path in tree.rglob("*") if path.is_file())


def rounded_kib(total: int) -> int:
    return (total + 1023) // 1024


def run_build(script: Path, out: Path, *, umask: int | None = None,
              tmpdir: Path | None = None,
              environment: dict[str, str] | None = None,
              extra_environment: dict[str, str] | None = None
              ) -> subprocess.CompletedProcess[str]:
    """Run one build of script into out.

    umask is applied by the shell that launches the build, since it is a builtin with no environment
    form. tmpdir, when given, becomes TMPDIR, which is where the script stages the tree; that is how
    the filesystem case moves the staging tree onto another filesystem. environment replaces the
    inherited environment entirely, which is how the macOS-surface case puts its shims first on PATH.
    extra_environment is applied over whichever of those two the run starts from, so a case can pin
    one variable without restating the environment: the non-UTF-8 case uses it to force LC_ALL and
    LANG to C.

    The script copies the preference bundle into the payload tree it reads from, and that directory
    is ignored by git. A run of the real script in place would therefore leave it in the checkout,
    so this removes it again when the run is what created it.
    """
    if environment is None:
        environment = dict(os.environ)
        if tmpdir is not None:
            environment["TMPDIR"] = str(tmpdir)
    environment["SOURCE_DATE_EPOCH"] = str(FIXED_EPOCH)
    environment.update(extra_environment or {})
    if umask is None:
        argv = ["bash", str(script), "--out", str(out)]
    else:
        argv = ["bash", "-c", f'umask {umask:03o}; exec bash "$@"', "bash",
                str(script), "--out", str(out)]
    bundle = script.parent / "override" / "payload" / "Library" / "PreferenceBundles"
    preexisting = bundle.exists()
    try:
        # Bytes, not text: the decoding is BuildRun's, so a child byte outside UTF-8 becomes U+FFFD
        # in the message instead of raising out of this call.
        return BuildRun(subprocess.run(argv, capture_output=True, env=environment, timeout=180))
    finally:
        if not preexisting and bundle.exists():
            shutil.rmtree(bundle)


def one_package(out: Path) -> Path | None:
    packages = sorted(out.glob("*.deb"))
    return packages[0] if len(packages) == 1 else None


def declared_size(deb: Path) -> str | None:
    # Every helper here decodes through BuildRun too: a strict decode of dpkg-deb's or du's output
    # would abort the suite exactly as the build runner's did, and these read the same tree.
    result = BuildRun(subprocess.run(["dpkg-deb", "-f", str(deb), "Installed-Size"],
                                     capture_output=True))
    return result.stdout.strip() if result.returncode == 0 else None


def extract(deb: Path, into: Path) -> bool:
    into.mkdir(parents=True, exist_ok=True)
    result = BuildRun(subprocess.run(["dpkg-deb", "-x", str(deb), str(into)], capture_output=True))
    return result.returncode == 0


def block_usage(tree: Path) -> int | None:
    result = BuildRun(subprocess.run(["du", "-sk", str(tree)], capture_output=True))
    if result.returncode != 0:
        return None
    return int(result.stdout.split()[0])


def sha256(path: Path) -> str:
    result = BuildRun(subprocess.run(["sha256sum", str(path)], capture_output=True))
    return result.stdout.split()[0] if result.returncode == 0 else ""


def probe_tree(root: Path, control_text: str) -> tuple[Path, Path]:
    """A copy of the packaging tree with control_text as its control file.

    The script resolves its payload from its own directory, so a copy has to bring packaging/ along
    whole. pages/, scripts/ and docs/ are only read by the secret scan and can stay links to the
    checkout. The second return value is a TMPDIR beside the copy, so its staging tree is cleaned up
    with the rest of the case.
    """
    probe = root / "probe"
    shutil.copytree(REPO / "packaging", probe / "packaging", symlinks=True)
    (probe / "packaging" / "override" / "DEBIAN" / "control").write_text(control_text,
                                                                        encoding="utf-8")
    for tree in ("pages", "scripts", "docs"):
        (probe / tree).symlink_to(REPO / tree)
    tmp = root / "tmp"
    tmp.mkdir()
    return probe / "packaging" / SCRIPT.name, tmp


def aged_control(control: Path) -> str | None:
    """The tracked control text with its Installed-Size line set to STALE_SIZE."""
    text = control.read_text(encoding="utf-8")
    stale, replaced = re.subn(r"^Installed-Size: \d+$", f"Installed-Size: {STALE_SIZE}", text,
                              count=1, flags=re.MULTILINE)
    return stale if replaced == 1 else None


def case_real_package() -> None:
    label = "the built package declares the payload's bytes rounded up once"
    with tempfile.TemporaryDirectory(prefix="override-size-real-") as work:
        root = Path(work)
        out = root / "out"
        out.mkdir()
        result = run_build(SCRIPT, out)
        if result.returncode != 0:
            check(label, False, result.detail())
            return
        package = one_package(out)
        if package is None:
            check(label, False, f"expected one package in {out}, found "
                                f"{[p.name for p in out.glob('*.deb')]}")
            return
        tree = root / "extracted"
        if not extract(package, tree):
            check(label, False, f"dpkg-deb -x {package} failed")
            return
        measured = declared_size(package)
        total = regular_file_bytes(tree)
        check("the declared field equals the extracted payload's bytes rounded up",
              measured == str(rounded_kib(total)),
              f"the package declares {measured}; {total} bytes round up to {rounded_kib(total)}")
        check("the extracted payload and the field match the pinned numbers",
              total == PAYLOAD_BYTES and measured == str(PAYLOAD_SIZE),
              f"the payload is {total} bytes and declares {measured}; the suite pins "
              f"{PAYLOAD_BYTES} bytes and {PAYLOAD_SIZE} KiB, so payload and control have to be "
              f"updated together")


def case_non_utf8_stderr() -> None:
    label = "a non-UTF-8 stderr returns a failed run carrying the bytes, instead of raising"
    with tempfile.TemporaryDirectory(prefix="override-size-bytes-") as work:
        root = Path(work)
        stub = root / "stub.sh"
        escaped = "".join(f"\\{byte:03o}" for byte in INVALID_SEQUENCE)
        stub.write_text(f"printf '{escaped}' >&2\nexit 3\n", encoding="ascii")
        out = root / "stub-out"
        out.mkdir()
        try:
            # The stub runs with LC_ALL and LANG pinned to C, so the bytes it writes are the same
            # on every host. The pin reaches the child only: this process decodes what it captured,
            # so a runner that consulted the preferred encoding would still pass here on a UTF-8
            # host. What this half pins is strict-versus-replace decoding and the raw-byte evidence.
            result = run_build(stub, out, extra_environment={"LC_ALL": "C", "LANG": "C"})
        except UnicodeDecodeError as error:
            check(label, False, f"the runner raised instead of returning: {error}")
            return
        detail = result.detail()
        problems = []
        if result.returncode != 3:
            problems.append(f"the exit status is {result.returncode}, the stub exits 3")
        if "before" not in result.stderr or "after" not in result.stderr:
            problems.append(f"the decoded text loses the readable part: {result.stderr!r}")
        if "\ufffdAafter" not in result.stderr:
            problems.append(f"the invalid bytes are not U+FFFD followed by 'A': {result.stderr!r}")
        if "ef 41" not in detail:
            problems.append(f"the failure detail does not name the ef 41 pair:\n{detail}")
        if result.raw_stderr != INVALID_SEQUENCE:
            problems.append(f"the kept bytes are {result.raw_stderr!r}, not {INVALID_SEQUENCE!r}")
        check(label + " (stub)", not problems, "\n".join(problems))

        # The same runner on the real build, forced to write those bytes: the detail a failing case
        # prints has to be the one an operator reads on the runner, not only the stub's.
        script, tmp = probe_tree(root, CONTROL.read_text(encoding="utf-8"))
        # Escaped octal, so the injected line stays valid UTF-8 shell: the bytes are produced by
        # printf at run time, and the script text around them stays ASCII.
        escaped = "".join(f"\\{byte:03o}" for byte in INVALID_SEQUENCE)
        forced_line = f"printf '{escaped}' >&2\nexit 1\n"
        text = script.read_text(encoding="utf-8")
        injected = text.replace("say \"包：$DEB\"\n", forced_line + "say \"包：$DEB\"\n", 1)
        if injected == text:
            check(label + " (real build)", False,
                  "the suite could not find the closing report to insert the printf above")
            return
        script.write_text(injected, encoding="utf-8")
        real_out = root / "real-out"
        real_out.mkdir()
        try:
            forced = run_build(script, real_out, tmpdir=tmp)
        except UnicodeDecodeError as error:
            check(label + " (real build)", False,
                  f"the runner raised instead of returning: {error}")
            return
        real_detail = forced.detail()
        real_problems = []
        if forced.returncode != 1:
            real_problems.append(f"the exit status is {forced.returncode}, the forced byte exits 1")
        if "\ufffdAafter" not in forced.stderr:
            real_problems.append(f"the decoded text lost the invalid bytes: {forced.stderr!r}")
        if "ef 41" not in real_detail:
            real_problems.append(f"the failure detail does not name the ef 41 pair:\n{real_detail}")
        # Contained, not equal: the real build may write warnings of its own to stderr, and this
        # case must fail only when the forced sequence is missing from the evidence.
        if INVALID_SEQUENCE not in forced.raw_stderr:
            real_problems.append(f"the kept bytes {forced.raw_stderr!r} do not contain "
                                 f"{INVALID_SEQUENCE!r}")
        # The build has to fail here because of the forced exit, so the package is not reported:
        # a case that only checked the decoding would pass on a run that had kept going.
        if "包：" in forced.stdout:
            real_problems.append(f"the run still reported a package:\n{forced.stdout}")
        check(label + " (real build)", not real_problems, "\n".join(real_problems))


def case_stale_declaration() -> None:
    label = f"a tracked Installed-Size of {STALE_SIZE} fails the build, naming both numbers"
    with tempfile.TemporaryDirectory(prefix="override-size-stale-") as work:
        root = Path(work)
        stale = aged_control(CONTROL)
        if stale is None:
            check(label, False, f"{CONTROL} has no `Installed-Size: <digits>` line to age")
            return
        script, tmp = probe_tree(root, stale)
        out = root / "out"
        out.mkdir()
        result = run_build(script, out, tmpdir=tmp)
        combined = result.detail()
        problems = []
        if result.returncode == 0:
            problems.append("the build exited 0 with a stale declaration in the control file")
        if "失败：" not in result.stderr:
            problems.append(f"the failure does not use the script's `失败：` prefix:\n{result.stderr}")
        if str(STALE_SIZE) not in combined or str(PAYLOAD_SIZE) not in combined:
            problems.append(f"the failure does not name both numbers:\n{combined}")
        # The `sed` write makes the staged field 173 whatever the tracked file says, so the
        # comparison that fires here is the one against the declaration. Naming it keeps this case
        # from passing through the other branch.
        if "声明的是" not in combined:
            problems.append(f"the failure is not the declaration comparison:\n{combined}")
        if "包：" in result.stdout:
            problems.append(f"the run reported a package:\n{result.stdout}")
        check(label, not problems, "\n".join(problems))


def case_missing_write() -> None:
    label = "without the sed write a stale declaration still fails, through the payload comparison"
    with tempfile.TemporaryDirectory(prefix="override-size-nowrite-") as work:
        root = Path(work)
        stale = aged_control(CONTROL)
        if stale is None:
            check(label, False, f"{CONTROL} has no `Installed-Size: <digits>` line to age")
            return
        script, tmp = probe_tree(root, stale)
        text = script.read_text(encoding="utf-8")
        # Drop the whole write: the sed into the temp file and the mv that puts it in place. What
        # remains builds from the tracked control, so the package carries the stale value.
        stripped, removed = re.subn(
            r'^\s*sed "s/\^Installed-Size: .*\n\s*> "\$STAGE/DEBIAN/control\.new"\n'
            r'\s*mv -f "\$STAGE/DEBIAN/control\.new".*\n',
            "", text, count=1, flags=re.MULTILINE)
        if removed != 1:
            check(label, False,
                  "the suite could not find the temp-file write of Installed-Size to drop")
            return
        script.write_text(stripped, encoding="utf-8")
        out = root / "out"
        out.mkdir()
        result = run_build(script, out, tmpdir=tmp)
        combined = result.detail()
        problems = []
        if result.returncode == 0:
            problems.append("the build exited 0 with the stale value carried into the package")
        if "暂存载荷算出来" not in combined:
            problems.append(f"the failure is not the payload comparison:\n{combined}")
        if str(STALE_SIZE) not in combined or str(PAYLOAD_SIZE) not in combined:
            problems.append(f"the failure does not name both numbers:\n{combined}")
        check(label, not problems, "\n".join(problems))


def filesystems() -> dict[str, Path]:
    """One writable base directory per filesystem this host offers, keyed by an identity for it.

    /tmp, /var/tmp and /dev/shm are the three a Linux host is likely to put on different
    filesystems; the temporary directory the suite runs under is the fallback. Two paths on the same
    filesystem are collapsed, because staging on both of them measures the same thing.

    The identity comes from os.stat().st_dev, not from `stat -f -c %T`: the suite runs on the
    macos-15 runner too, where GNU stat is the only stat and its `-f` means "filesystem" rather
    than BSD's format flag. The device number is what tells two paths on different mounts apart,
    and it needs no external tool at all.
    """
    bases: dict[str, Path] = {}
    candidates = [Path("/tmp"), Path("/var/tmp"), Path("/dev/shm"), Path(tempfile.gettempdir())]
    for candidate in candidates:
        if not candidate.is_dir() or not os.access(candidate, os.W_OK):
            continue
        try:
            device = os.stat(candidate).st_dev
        except OSError:
            continue
        bases.setdefault(str(device), candidate)
    return bases


def case_filesystem() -> None:
    label = "the same payload declares one Installed-Size on every filesystem it can be staged on"
    bases = filesystems()
    if len(bases) < 2:
        print(f"SKIP {label} ({list(bases) or 'no candidate'} is the only filesystem here; "
              f"a host with one filesystem cannot show that the field is not filesystem-derived)")
        return
    with tempfile.TemporaryDirectory(prefix="override-size-fs-") as work:
        root = Path(work)
        readings: dict[str, tuple[str | None, int | None]] = {}
        for kind, base in bases.items():
            stage = Path(tempfile.mkdtemp(prefix="override-size-stage-", dir=base))
            out = root / f"out-{kind}"
            out.mkdir()
            try:
                result = run_build(SCRIPT, out, tmpdir=stage)
                if result.returncode != 0:
                    check(f"{label} ({kind})", False, result.detail())
                    return
                package = one_package(out)
                if package is None:
                    check(f"{label} ({kind})", False, f"expected one package in {out}")
                    return
                # Extracted on the same filesystem, so the du reading is that filesystem's block
                # usage for this payload rather than a mixture of two.
                tree = Path(tempfile.mkdtemp(prefix="override-size-tree-", dir=base))
                try:
                    if not extract(package, tree):
                        check(f"{label} ({kind})", False, "dpkg-deb -x failed")
                        return
                    readings[kind] = (declared_size(package), block_usage(tree))
                finally:
                    shutil.rmtree(tree, ignore_errors=True)
            finally:
                shutil.rmtree(stage, ignore_errors=True)

        measured = {kind: entry[0] for kind, entry in readings.items()}
        blocks = {kind: entry[1] for kind, entry in readings.items()}
        print(f"  declared {measured}, du -sk of the extracted tree {blocks}")
        problems = []
        if set(measured.values()) != {str(PAYLOAD_SIZE)}:
            problems.append(f"the declared sizes are {measured}, the suite pins {PAYLOAD_SIZE}")
        if len(set(blocks.values())) > 1:
            # Not a failure: it is the measurement that rules `du` out as the source, and printing
            # it beside the one declared value is what keeps a later reader from reintroducing it.
            print(f"  note: du -sk disagrees across these filesystems ({blocks}), the field does not")
        check(label, not problems, "\n".join(problems))


AR_MAGIC = b"!<arch>\n"

# Every tar header field a differing byte stream can come from while the package size stays put.
# dpkg-deb -c prints the mode and the owner but not the mtime or the owner's numeric uid/gid, so
# the comparison reads the tar members directly instead of that listing.
TAR_FIELDS = ("mode", "uid", "gid", "uname", "gname", "mtime", "size", "type")


def ar_members(data: bytes) -> dict[str, bytes]:
    """Split a deb's ar container into member name → bytes, skipping the even-byte padding."""
    if not data.startswith(AR_MAGIC):
        raise ValueError("the package does not start with the ar magic")
    members: dict[str, bytes] = {}
    offset = len(AR_MAGIC)
    while offset + 60 <= len(data):
        header = data[offset:offset + 60]
        if header[58:60] != b"`\n":
            raise ValueError(f"the ar member header at {offset} has no terminator")
        name = header[:16].decode("ascii").rstrip()
        size = int(header[48:58].decode("ascii").strip())
        members[name] = data[offset + 60:offset + 60 + size]
        offset += 60 + size + (size % 2)
    return members


def package_entries(deb: Path) -> list[tuple[str, tuple[object, ...]]]:
    """(member, tar entry name, field values) for both tar members of a package, in tar order.

    The member prefix keeps control.tar.gz and data.tar.gz apart: the same relative name can exist
    in both, and a difference in one is not a difference in the other.
    """
    entries = []
    for member, body in ar_members(deb.read_bytes()).items():
        if member not in ("control.tar.gz", "data.tar.gz"):
            continue
        with tarfile.open(fileobj=io.BytesIO(body), mode="r:gz") as archive:
            for info in archive.getmembers():
                entries.append((member, info.name, tuple(getattr(info, field) for field in TAR_FIELDS)))
    return entries


def describe_entry(entry: tuple[str, str, tuple[object, ...]]) -> str:
    member, name, values = entry
    # The mode is printed in octal, the way tar and every other listing shows it; its decimal form
    # would read as 493 for 0755 and hide which bit changed.
    rendered = [f"{field}={value:04o}" if field == "mode" else f"{field}={value}"
                for field, value in zip(TAR_FIELDS, values)]
    return f"{member}:{name} ({', '.join(rendered)})"


def first_entry_difference(reference: Path, other: Path) -> str:
    """The first tar entry that differs between two packages, with both sides, or a note.

    The CI report this suite got from macos-15 run 49346602753 was three different sha256 values
    and one byte size, which says a fixed-width header field drifted; the listing the case printed
    could not say which. This names the entry and the fields instead.
    """
    left = package_entries(reference)
    right = package_entries(other)
    for index, (one, two) in enumerate(zip(left, right)):
        if one != two:
            return "\n".join([
                f"first differing tar entry at index {index}:",
                f"  {reference.name}: {describe_entry(one)}",
                f"  {other.name}: {describe_entry(two)}"])
    if len(left) != len(right):
        return f"{reference.name} has {len(left)} tar entries, {other.name} has {len(right)}"
    return f"every tar entry matches; the difference is in the gzip or ar framing of {other.name}"


def case_umask() -> None:
    label = "umask 022, 077 and 002 give one Installed-Size and one sha256"
    with tempfile.TemporaryDirectory(prefix="override-size-umask-") as work:
        root = Path(work)
        seen: dict[int, tuple[str | None, str]] = {}
        packages: dict[int, Path] = {}
        for umask in (0o022, 0o077, 0o002):
            out = root / f"out-{umask:03o}"
            out.mkdir()
            result = run_build(SCRIPT, out, umask=umask)
            if result.returncode != 0:
                check(f"{label} (umask {umask:03o})", False, result.detail())
                return
            package = one_package(out)
            if package is None:
                check(f"{label} (umask {umask:03o})", False, f"expected one package in {out}")
                return
            packages[umask] = package
            seen[umask] = (declared_size(package), sha256(package))
        sizes = {umask: entry[0] for umask, entry in seen.items()}
        digests = {umask: entry[1] for umask, entry in seen.items()}
        problems = []
        if set(sizes.values()) != {str(PAYLOAD_SIZE)}:
            problems.append(f"the declared sizes are {sizes}, the suite pins {PAYLOAD_SIZE}")
        if len(set(digests.values())) != 1:
            problems.append(f"the sha256 values differ: {digests}")
            # The digest alone says a fixed-width header field drifted, not which one. Name it, so
            # the macOS runner's next failure is the evidence rather than a third digest.
            reference = packages[0o022]
            for umask, package in packages.items():
                if digests[umask] == digests[0o022]:
                    continue
                try:
                    problems.append(f"umask {umask:03o} against 022: "
                                    + first_entry_difference(reference, package))
                except (OSError, ValueError, tarfile.TarError) as error:
                    problems.append(f"could not read the two packages back to name the "
                                    f"difference (umask {umask:03o}): {error!r}")
        check(label, not problems, "\n".join(problems))


def symlink_entries(deb: Path) -> list[tuple[str, int, bytes]]:
    """(name, mode, type) for every symlink entry in a package's data.tar.gz, in tar order."""
    body = ar_members(deb.read_bytes())["data.tar.gz"]
    with tarfile.open(fileobj=io.BytesIO(body), mode="r:gz") as archive:
        return [(info.name, info.mode, info.type) for info in archive.getmembers()
                if info.type == tarfile.SYMTYPE]


# The chmod shim case_symlink_modes puts first on PATH. It records every call it forwards, so the
# case can witness that a chmod reached the staged symlinks, and it refuses to dereference one:
# chmod without -h follows the link to ../Frameworks/<name>.framework, which does not exist on the
# build host, so the real chmod fails there with "No such file or directory". Failing the same way
# here means a build that dropped -h stops in this case instead of quietly succeeding because Linux
# cannot show the difference in a link's mode.
# The five payload symlinks. The bare names are what the shim case matches a recorded target against;
# the prefixed paths are how the entries appear inside the package after the var/jb prefix is added.
FRAMEWORK_LINK_NAMES = ("JavaScriptCore.framework", "WebCore.framework", "WebGPU.framework",
                        "WebKit.framework", "WebKitLegacy.framework")
FRAMEWORK_LINKS = [f"./var/jb/Library/WebKitOverride/{name}" for name in FRAMEWORK_LINK_NAMES]

# The one staged-symlink chmod the script has to carry: `-type l` over $STAGE, `chmod -h 0777`.
SYMLINK_CHMOD = r'^\s*find\s+"\$STAGE"\s+-type\s+l\s+-exec\s+chmod\s+-h\s+0?777\s'

CHMOD_SHIM = r'''#!/bin/sh
if [ -n "${M166_CHMOD_SEEN:-}" ]; then
  printf '%s\n' "$*" >> "$M166_CHMOD_SEEN"
fi
dereference=yes
for argument in "$@"; do
  case $argument in
    -h|--no-dereference|-hR|-Rh) dereference=no ;;
  esac
done
if [ "$dereference" = yes ]; then
  for argument in "$@"; do
    if [ -L "$argument" ]; then
      printf 'chmod: cannot operate on dangling symlink %s\n' "$argument" >&2
      exit 1
    fi
  done
fi
exec {{REAL_CHMOD}} "$@"
'''


def case_symlink_modes() -> None:
    """The build must invoke a chmod that reaches symlinks; the mode itself is macOS-only evidence.

    Linux cannot put this case's subject on trial. os.chmod(follow_symlinks=False) raises
    NotImplementedError here, and lstat on a symlink always reports 0777, so every tar header this
    host writes carries mode=0777 for the link whatever the build did. An assertion on the link's
    mode after a build therefore passes here with or without the fix, and the equality between the
    three umask builds is equally vacuous: it is the host, not the script, that makes them agree.
    The macOS-only fact this cannot show is the one macos-15 run 49369162718 measured: 0755 under
    umask 022, 0700 under 077, 0775 under 002 for the five
    Library/WebKitOverride/<name>.framework links.

    What this host can prove is the invocation. A `chmod` shim goes first on PATH, appends its
    arguments to a marker, and refuses a call that names a symlink without carrying -h or
    --no-dereference anywhere in the arguments — the failure the dangling target produces on macOS.
    The build has to succeed through the shim, and the marker has to hold a call whose targets
    include one of the five links and that spells `-h 0777` in front of them. That catches the two
    ways this line can be wrong on this host: the line disappearing (no such call is recorded) and
    the line losing `-h` (the shim refuses, the build stops). The link modes are read back and
    required to be 0777 as well; that assertion is trivially true here, so it guards against a header
    from some other source rather than against the drift. case_umask remains the authority for the
    drift itself, since only macOS can produce three different modes.
    """
    label = "the build runs a chmod that reaches the five staged symlinks and dereferences none"
    host_chmod = shutil.which("chmod")
    if host_chmod is None:
        print(f"SKIP {label} (no chmod on PATH to forward the shim to)")
        return
    with tempfile.TemporaryDirectory(prefix="override-size-linkchmod-") as work:
        root = Path(work)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        shim = bin_dir / "chmod"
        shim.write_text(CHMOD_SHIM.replace("{{REAL_CHMOD}}", host_chmod), encoding="utf-8")
        shim.chmod(0o755)
        marker = root / "chmod-seen"
        out = root / "out"
        out.mkdir()
        environment = dict(os.environ)
        environment["PATH"] = f"{bin_dir}:{environment.get('PATH', '')}"
        environment["M166_CHMOD_SEEN"] = str(marker)
        result = run_build(SCRIPT, out, tmpdir=None, environment=environment)
        combined = result.detail()
        problems = []
        if result.returncode != 0:
            check(label, False, combined)
            return
        if one_package(out) is None:
            check(label, False, f"expected one package in {out}\n{combined}")
            return

        calls = marker.read_text(encoding="utf-8").splitlines() if marker.exists() else []

        def names_a_link(call: str) -> bool:
            # A target, not a substring: the chmod on the regular file inside
            # BrowserEngineCore.framework/ also mentions a .framework path, and it must not count as
            # having reached a link. Only a target whose last component is one of the five does.
            return any(token.endswith("/" + name) for token in call.split()
                       for name in FRAMEWORK_LINK_NAMES)

        reached = [call for call in calls if names_a_link(call)]
        if not reached:
            problems.append(f"the marker {marker} records no chmod naming one of the five framework "
                            f"links, so no chmod reached the staged symlinks; recorded calls: {calls}")
        elif not any(re.match(r"-h\s+0?777\s", call) for call in reached):
            problems.append(f"a chmod reached the links but none spells `-h 0777` in front of them, "
                            f"which is the only form that leaves the target alone: {reached}")
        # The modes are read back as well. On this host they are 0777 whatever happened upstream, so
        # this passes with or without the fix — it is stated here to catch a header from elsewhere,
        # not to claim the drift is covered. The invocation checks above are what carry the case here.
        package = one_package(out)
        modes = {name: f"{mode:04o}" for name, mode, _kind in symlink_entries(package)}
        unexpected = {name: mode for name, mode in modes.items() if mode != "0777"}
        if unexpected:
            problems.append(f"the package carries {unexpected}; on this host every symlink reads "
                            f"0777, so a different mode would mean the header came from elsewhere")
        check(label, not problems, "\n".join(problems))


def case_symlink_structure() -> None:
    label = "the script pins the staged symlinks to 0777 with -h, before dpkg-deb"
    lines = SCRIPT.read_text(encoding="utf-8").splitlines()
    problems = []

    link_at = [index for index, line in enumerate(lines) if re.match(SYMLINK_CHMOD, line)]
    dir_at = [index for index, line in enumerate(lines)
              if re.match(r'^\s*find\s+"\$STAGE"\s+-type\s+d\s+-exec\s+chmod\s+0?755\s', line)]
    build_at = [index for index, line in enumerate(lines)
                if re.match(r"^\s*dpkg-deb\s+--build\b", line)]
    if len(link_at) != 1:
        problems.append(f"expected one `find \"$STAGE\" -type l -exec chmod -h 0777`, "
                        f"found {len(link_at)}; the five framework symlinks keep the mode cp -a "
                        f"copied on macOS without it")
    if len(dir_at) != 1:
        problems.append(f"expected one directory-mode find, found {len(dir_at)}")
    if len(build_at) != 1:
        problems.append(f"expected one dpkg-deb --build line, found {len(build_at)}")
    if problems:
        check(label, False, "; ".join(problems))
        return

    link, directory, build = link_at[0], dir_at[0], build_at[0]
    if link > build:
        problems.append("the symlink-mode find sits after the dpkg-deb call")
    if link < directory:
        problems.append("the symlink-mode find sits before the directory-mode find")
    check(label, not problems, "\n".join(problems))


def case_symlink_without_h() -> None:
    label = "a symlink chmod without -h fails the build instead of reporting a package"
    with tempfile.TemporaryDirectory(prefix="override-size-noh-") as work:
        root = Path(work)
        script, tmp = probe_tree(root, CONTROL.read_text(encoding="utf-8"))
        text = script.read_text(encoding="utf-8")
        stripped, removed = re.subn(r"chmod -h 0777", "chmod 0777", text, count=1)
        if removed != 1:
            check(label, False, "the suite could not find the `chmod -h 0777` line to strip")
            return
        script.write_text(stripped, encoding="utf-8")
        out = root / "out"
        out.mkdir()
        result = run_build(script, out, tmpdir=tmp)
        combined = result.detail()
        problems = []
        if result.returncode == 0:
            problems.append("the build exited 0 with a chmod that resolves the dangling targets")
        if one_package(out) is not None:
            problems.append(f"the build still wrote a package: {[p.name for p in out.glob('*.deb')]}")
        # The failure has to come from the five missing targets, not from the recipe going missing:
        # anchoring on the path keeps a copy that never ran the chmod from passing this case.
        if "JavaScriptCore.framework" not in combined and "No such file" not in combined:
            problems.append(f"the failure does not name a dangling symlink target:\n{combined}")
        check(label, not problems, "\n".join(problems))


BSD_FIND_SHIM = r'''#!/bin/sh
# BSD find has no -printf primary. Reject it the way it does, and pass everything else through to
# the host find so the rest of the script keeps working. Before either, record that the build
# reached this shim: the case needs to witness use, not only that the shim rejects a spelling.
if [ -n "${M157_SHIM_SEEN:-}" ]; then
  printf 'find\n' >> "$M157_SHIM_SEEN"
fi
for argument in "$@"; do
  case $argument in
    -printf|-printf=*)
      printf 'find: -printf: unknown primary or operator\n' >&2
      exit 1
      ;;
  esac
done
exec %(real_find)s "$@"
'''

BSD_SED_SHIM = r'''#!/bin/sh
# BSD sed's -i takes a required extension argument, so `sed -i "s/..."` consumes the expression as
# the extension and then has no script to run. Reject the bare form the same way.
if [ -n "${M157_SHIM_SEEN:-}" ]; then
  printf 'sed\n' >> "$M157_SHIM_SEEN"
fi
if [ "${1:-}" = "-i" ]; then
  printf 'sed: 1: "%%s": invalid command code\n' "${2:-}" >&2
  exit 1
fi
exec %(real_sed)s "$@"
'''


def case_macos_surface() -> None:
    label = "the build succeeds when find rejects -printf and sed -i demands an extension"
    host_find = shutil.which("find")
    host_sed = shutil.which("sed")
    if host_find is None or host_sed is None:
        print(f"SKIP {label} (no find or sed on PATH to forward the shims to)")
        return
    with tempfile.TemporaryDirectory(prefix="override-size-bsd-") as work:
        root = Path(work)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        (bin_dir / "find").write_text(BSD_FIND_SHIM % {"real_find": host_find}, encoding="utf-8")
        (bin_dir / "sed").write_text(BSD_SED_SHIM % {"real_sed": host_sed}, encoding="utf-8")
        for name in ("find", "sed"):
            (bin_dir / name).chmod(0o755)

        # The baseline runs first, in the same process and with the same epoch: what the shim
        # build is compared against is another build on this host, never a constant measured on
        # one platform. Apple's zlib puts OS_CODE 19 in each gzip member header where Linux puts
        # 3, so a pinned digest or size would fail on macos-15 for reasons the fix never touches.
        baseline_out = root / "baseline"
        baseline_out.mkdir()
        baseline = run_build(SCRIPT, baseline_out, tmpdir=None)
        baseline_package = one_package(baseline_out)
        if baseline.returncode != 0 or baseline_package is None:
            check(label, False, f"the baseline build failed:\n{baseline.detail()}")
            return
        baseline_size = baseline_package.stat().st_size
        baseline_digest = sha256(baseline_package)

        out = root / "out"
        out.mkdir()
        marker = root / "shim-seen"
        environment = dict(os.environ)
        environment["PATH"] = f"{bin_dir}:{environment.get('PATH', '')}"
        environment["M157_SHIM_SEEN"] = str(marker)
        result = run_build(SCRIPT, out, tmpdir=None, environment=environment)
        combined = result.detail()
        problems = []
        if result.returncode != 0:
            check(label, False, combined)
            return
        package = one_package(out)
        if package is None:
            check(label, False, f"expected one package in {out}\n{combined}")
            return
        size = package.stat().st_size
        digest = sha256(package)
        field = declared_size(package)
        baseline_field = declared_size(baseline_package)
        if size != baseline_size:
            problems.append(f"the shim build is {size} bytes, the baseline is {baseline_size}")
        if digest != baseline_digest:
            problems.append(f"the shim build has sha256 {digest}, the baseline has {baseline_digest}")
        if field != str(PAYLOAD_SIZE):
            problems.append(f"Installed-Size is {field}, the suite pins {PAYLOAD_SIZE}")
        if baseline_field != field:
            problems.append(f"the baseline declares {baseline_field}, the shim build declares {field}")
        check(label, not problems, "\n".join(problems) + f"\n{combined}")

        # The marker is written by the shims themselves, so a build that never resolved them (a
        # case whose PATH injection is missing, or one that reaches a host tool some other way)
        # leaves it empty and fails here rather than passing on the baseline comparison alone.
        seen = marker.read_text(encoding="utf-8").split() if marker.exists() else []
        check("the build ran under the shims, and both were used",
              {"find", "sed"} <= set(seen),
              f"the marker {marker} records {sorted(set(seen))}; the build has to invoke both "
              f"shimmed tools, and either a name missing here or no marker file at all means PATH "
              f"never reached the shims")

        # Rejection is the other half: a shim that stopped rejecting would let a build with
        # `-printf` or `sed -i` through, and the use above would then prove nothing about spellings.
        used = BuildRun(subprocess.run([str(bin_dir / "find"), ".", "-printf", "%s\n"],
                                       capture_output=True))
        check("the find shim rejects -printf as BSD does",
              used.returncode != 0 and "unknown primary" in used.stderr,
              f"exit {used.returncode}, stderr {used.stderr!r}")
        used = BuildRun(subprocess.run([str(bin_dir / "sed"), "-i", "s/x/y/", str(CONTROL)],
                                       capture_output=True))
        check("the sed shim rejects a bare -i as BSD does",
              used.returncode != 0, f"exit {used.returncode}, stderr {used.stderr!r}")


def reads_variable(text: str, name: str) -> bool:
    """Whether text reads the shell variable name, in either the bare or the braced spelling.

    The script braces a variable wherever it sits against a non-ASCII byte, because bash 3.2 in a
    UTF-8 locale folds that byte into the name; everywhere else it keeps the bare spelling. A
    structural check that only accepted one spelling would fail on a correct script, so both count.
    """
    return bool(re.search(rf"\$(?:{re.escape(name)}\b|\{{{re.escape(name)}\}})", text))


def case_structure() -> None:
    label = "the script computes the field from file sizes and gates it on both comparisons"
    lines = SCRIPT.read_text(encoding="utf-8").splitlines()
    problems = []

    build_at = [index for index, line in enumerate(lines)
                if re.match(r"^\s*dpkg-deb\s+--build\b", line)]
    compute_at = [index for index, line in enumerate(lines) if "INSTALLED_SIZE=$(find" in line]
    write_at = [index for index, line in enumerate(lines)
                if re.match(r'^\s*sed .*Installed-Size', line)]
    if len(build_at) != 1:
        problems.append(f"expected one dpkg-deb --build line, found {len(build_at)}")
    if len(compute_at) != 1:
        problems.append(f"expected one INSTALLED_SIZE computation, found {len(compute_at)}")
    if len(write_at) != 1:
        problems.append(f"expected one sed write of Installed-Size, found {len(write_at)}")
    if problems:
        check(label, False, "; ".join(problems))
        return

    build, compute, write = build_at[0], compute_at[0], write_at[0]
    if compute > build:
        problems.append("the computation sits after dpkg-deb --build")
    if write > build:
        problems.append("the sed write sits after dpkg-deb --build")
    if write < compute:
        problems.append("the sed write sits before the computation it writes")

    # File sizes, not blocks: `stat -c %s` is the byte count under coreutils, which the script
    # already depends on for `stat -c %s` at its step 7. `-printf` is deliberately not accepted
    # here even though it reads the same numbers: BSD find rejects it, and this script runs on the
    # macos-15 runner that way. `-exec ... +` keeps one stat call per batch instead of one per file.
    computation = "\n".join(lines[compute:compute + 2])
    if "-type f" not in computation or "stat -c %s" not in computation:
        problems.append(f"the computation does not read regular-file byte sizes: {computation}")
    if "-printf" in computation:
        problems.append(f"the computation uses BSD-unknown find -printf: {computation}")
    if "du " in computation or "%b" in computation:
        problems.append(f"the computation reads block usage: {computation}")

    # The in-place update has to be an explicit temp file plus mv: BSD sed's -i takes a required
    # extension argument, so `sed -i "s/..."` is a usage error there and the build stops.
    write_line = lines[write]
    if re.search(r"\bsed\s+-i", write_line):
        problems.append(f"the sed write uses BSD-incompatible -i: {write_line.strip()}")
    # The write spans three lines: the sed with its continuation, and the mv that puts the temp
    # file in place. Reading a window rather than one line keeps this from failing on the wrap.
    if "mv " not in "\n".join(lines[write:write + 3]):
        problems.append(f"the sed write does not move a temp file over the control: "
                        f"{write_line.strip()}")

    gate = "\n".join(lines[compute:])
    if not re.search(r'\[ "\$installed_size" = "\$computed_size" \]', gate):
        problems.append("the gate does not compare the staged value with the recomputation")
    if not re.search(r'\[ "\$installed_size" = "\$declared_size" \]', gate):
        problems.append("the gate does not compare the staged value with the tracked declaration")
    for name in ("installed_size", "computed_size", "declared_size"):
        if not reads_variable(gate, name):
            problems.append(f"the gate never reads ${name}")
    messages = [line.strip() for line in lines
                if "die " in line and "Installed-Size" in line]
    if not messages:
        problems.append("no die message mentions Installed-Size")
    for message in messages:
        if not reads_variable(message, "installed_size"):
            problems.append(f"a die message omits the packaged number: {message}")

    check(label, not problems, "\n".join(problems))


def main() -> int:
    for tool in ("dpkg-deb", "sha256sum", "du"):
        if shutil.which(tool) is None:
            print(f"{tool} is required: the build and the measurements here run it, and a skip "
                  f"would report success while testing nothing", file=sys.stderr)
            return 2

    case_structure()
    case_symlink_modes()
    case_symlink_structure()
    case_symlink_without_h()
    case_non_utf8_stderr()
    case_real_package()
    case_stale_declaration()
    case_missing_write()
    case_macos_surface()
    case_filesystem()
    case_umask()

    if failures:
        print(f"\n{len(failures)} failure(s):", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
