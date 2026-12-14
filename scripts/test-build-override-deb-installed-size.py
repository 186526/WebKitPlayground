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
  property that a mode-dependent value would break.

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

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "packaging" / "build-override-deb.sh"
CONTROL = REPO / "packaging" / "override" / "DEBIAN" / "control"

# The formula the script states and this suite pins: every regular file's size under the staged
# payload, summed, rounded up to KiB once.
PAYLOAD_BYTES = 176640
PAYLOAD_SIZE = 173
STALE_SIZE = 260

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
              environment: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run one build of script into out.

    umask is applied by the shell that launches the build, since it is a builtin with no environment
    form. tmpdir, when given, becomes TMPDIR, which is where the script stages the tree; that is how
    the filesystem case moves the staging tree onto another filesystem. environment replaces the
    inherited environment entirely, which is how the macOS-surface case puts its shims first on PATH.

    The script copies the preference bundle into the payload tree it reads from, and that directory
    is ignored by git. A run of the real script in place would therefore leave it in the checkout,
    so this removes it again when the run is what created it.
    """
    if environment is None:
        environment = dict(os.environ)
        if tmpdir is not None:
            environment["TMPDIR"] = str(tmpdir)
    environment["SOURCE_DATE_EPOCH"] = str(FIXED_EPOCH)
    if umask is None:
        argv = ["bash", str(script), "--out", str(out)]
    else:
        argv = ["bash", "-c", f'umask {umask:03o}; exec bash "$@"', "bash",
                str(script), "--out", str(out)]
    bundle = script.parent / "override" / "payload" / "Library" / "PreferenceBundles"
    preexisting = bundle.exists()
    try:
        return subprocess.run(argv, capture_output=True, text=True, env=environment, timeout=180)
    finally:
        if not preexisting and bundle.exists():
            shutil.rmtree(bundle)


def one_package(out: Path) -> Path | None:
    packages = sorted(out.glob("*.deb"))
    return packages[0] if len(packages) == 1 else None


def declared_size(deb: Path) -> str | None:
    result = subprocess.run(["dpkg-deb", "-f", str(deb), "Installed-Size"],
                            capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else None


def extract(deb: Path, into: Path) -> bool:
    into.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(["dpkg-deb", "-x", str(deb), str(into)], capture_output=True, text=True)
    return result.returncode == 0


def block_usage(tree: Path) -> int | None:
    result = subprocess.run(["du", "-sk", str(tree)], capture_output=True, text=True)
    if result.returncode != 0:
        return None
    return int(result.stdout.split()[0])


def sha256(path: Path) -> str:
    result = subprocess.run(["sha256sum", str(path)], capture_output=True, text=True)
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
            check(label, False, f"exit {result.returncode}\n{result.stdout}{result.stderr}")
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
        combined = result.stdout + result.stderr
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
        combined = result.stdout + result.stderr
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
                    check(f"{label} ({kind})", False,
                          f"exit {result.returncode}\n{result.stdout}{result.stderr}")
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


def case_umask() -> None:
    label = "umask 022, 077 and 002 give one Installed-Size and one sha256"
    with tempfile.TemporaryDirectory(prefix="override-size-umask-") as work:
        root = Path(work)
        seen: dict[int, tuple[str | None, str]] = {}
        for umask in (0o022, 0o077, 0o002):
            out = root / f"out-{umask:03o}"
            out.mkdir()
            result = run_build(SCRIPT, out, umask=umask)
            if result.returncode != 0:
                check(f"{label} (umask {umask:03o})", False,
                      f"exit {result.returncode}\n{result.stdout}{result.stderr}")
                return
            package = one_package(out)
            if package is None:
                check(f"{label} (umask {umask:03o})", False, f"expected one package in {out}")
                return
            seen[umask] = (declared_size(package), sha256(package))
        sizes = {umask: entry[0] for umask, entry in seen.items()}
        digests = {umask: entry[1] for umask, entry in seen.items()}
        problems = []
        if set(sizes.values()) != {str(PAYLOAD_SIZE)}:
            problems.append(f"the declared sizes are {sizes}, the suite pins {PAYLOAD_SIZE}")
        if len(set(digests.values())) != 1:
            problems.append(f"the sha256 values differ: {digests}")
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
            check(label, False, f"the baseline build failed: exit {baseline.returncode}\n"
                                f"{baseline.stdout}{baseline.stderr}")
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
        combined = result.stdout + result.stderr
        problems = []
        if result.returncode != 0:
            check(label, False, f"exit {result.returncode}\n{combined}")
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
        used = subprocess.run([str(bin_dir / "find"), ".", "-printf", "%s\n"],
                              capture_output=True, text=True)
        check("the find shim rejects -printf as BSD does",
              used.returncode != 0 and "unknown primary" in used.stderr,
              f"exit {used.returncode}, stderr {used.stderr!r}")
        used = subprocess.run([str(bin_dir / "sed"), "-i", "s/x/y/", str(CONTROL)],
                              capture_output=True, text=True)
        check("the sed shim rejects a bare -i as BSD does",
              used.returncode != 0, f"exit {used.returncode}, stderr {used.stderr!r}")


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
    for name in ("$installed_size", "$computed_size", "$declared_size"):
        if name not in gate:
            problems.append(f"the gate never reads {name}")
    messages = [line.strip() for line in lines
                if "die " in line and "Installed-Size" in line]
    if not messages:
        problems.append("no die message mentions Installed-Size")
    for message in messages:
        if "$installed_size" not in message:
            problems.append(f"a die message omits the packaged number: {message}")

    check(label, not problems, "\n".join(problems))


def main() -> int:
    for tool in ("dpkg-deb", "sha256sum", "du"):
        if shutil.which(tool) is None:
            print(f"{tool} is required: the build and the measurements here run it, and a skip "
                  f"would report success while testing nothing", file=sys.stderr)
            return 2

    case_structure()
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
