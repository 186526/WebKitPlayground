#!/usr/bin/env python3
"""Regression tests for scripts/package-webkit-device-deb.sh.

The cases pin the layout run 45117186601 shipped and the reason it was broken:

  the build product keeps the real libWebKitSwift.dylib at top level and puts a symlink to it at
  WebKit.framework/Frameworks/libWebKitSwift.dylib.  The packaging script copied WebKit.framework
  only, and libWebKitSwift.dylib was in none of its artifact lists, so the symlink had no target in
  the payload and STEP 2 deleted it ("Warning: removing broken symlink").  The package therefore
  carried no overlay, while WebKit opens it through the bundle-relative path
  "Frameworks/libWebKitSwift.dylib".

  STEP 4's exclusion and the stray-copy case guard the shape where a top-level copy would reach the
  payload; in run 45117186601 no such copy existed, so STEP 4 never swept one to usr/lib.

The load-path cases pin the second defect.  A built WebKit links to the system frameworks by
absolute path, and production dyld answers an absolute path out of the shared cache without ever
looking on disk, so a package that keeps those paths never loads its own copies.  STEP 5 rewrites
each such command to "@rpath/<Name>.framework/<Name>" and adds the two LC_RPATH entries that
resolve it; STEP 7 refuses to ship an image that still names a system path.

Fixtures are real thin arm64 Mach-O images: a header, one LC_SEGMENT_64 carrying __text, and the
dylib load commands the case needs.  A 32-byte header with ncmds=0 is not a legal image and would
give the rewrite a payload no linker can produce, so the fixtures do not use one.

Each case writes a fixture product tree and runs the real script against it.  ditto and ldid are
stand-ins on Linux; dpkg-deb, zsh, file and python3 are the host's.  The cases that need a broken
payload put a cp stand-in first on PATH, so the script itself stays free of test switches.

The cases that end in `_lc_str`, `_rejected`, `_atomicity` and `_image` drive the Mach-O tool the
script embeds directly, because the script deletes its work directory on exit and those cases need
to see the tree the tool was handed.  They read the tool out of the script rather than keeping a
copy, so they test the shipped code.

The reproducibility cases pin a separate defect: two runs over one unchanged staging tree made two
packages.  Measured on this host with SOURCE_DATE_EPOCH unset, two runs two seconds apart gave 6854
and 6848 bytes, and reading both archives back showed 26 differing data.tar entries that differed in
their mtime field and in nothing else; control.tar.gz differed the same way.  After the fix the same
pair gives one 6834-byte package.  The script exported no epoch, touched no staged entry, and its
chmod block covered only `-type d` and `-type f`, so every entry kept the mtime it had in the product
tree.  dpkg-deb 1.23.12 documents SOURCE_DATE_EPOCH as "used to clamp the mtime in the tar file
entries", and clamping alone is not enough: an entry already older than the epoch keeps its own
mtime, which is why the script stamps every staged entry with the epoch rather than leaving it to
the clamp.  A symbolic link is matched by neither `-type f` nor `-type d`, so its own mode reached
the header too; on this host lstat reports 0777 for a link whatever its mode, but a filesystem that
stores link modes hands the run's umask through, which is what the link case builds under three
umasks to catch.

  `case_reproducibility_structure` reads the script and requires the epoch export, the
  `chmod -h 0777` over the links, the directory chmod and the python3 stamp over the whole staged
  tree, in that order and all before dpkg-deb, plus the default taken from
  `git log -1 --format=%ct`.  It also requires that no line except a comment invokes `touch`: the
  macOS runner has no coreutils, so that spelling is the regression this suite now pins.

  `case_fixed_epoch` builds twice at a fixed epoch and requires one sha256.

  `case_unset_epoch` builds twice with SOURCE_DATE_EPOCH dropped from the environment and requires
  one sha256 and every data.tar mtime to equal the checkout's commit time.  This is the shape the
  defect was measured in, and what it pins is the artifact: with the variable absent the default
  still has to reach the headers and both builds have to agree.  The version is pinned by
  `run_reproducible`, so control.tar.gz matching here says nothing about the suffix;
  `case_version_follows_the_epoch` is the case for that.

  `case_umask` builds the same product tree under umask 022, 077 and 002 and requires one sha256.

  `case_payload_umask` does the same in --payload mode, whose tree is the only one that keeps its
  symbolic links: product mode resolves every link in STEP 2.  It also reads the six link entries
  back and requires mode 0777 and the epoch on each.  The links are relative and one of them names a
  framework absent on this host, so a `chmod` without `-h` fails the run.

  `case_epoch_is_validated` passes a value that is not digits and requires the run to stop, name the
  value and write no package.

  `case_bsd_touch_shim` puts a `touch` first on PATH that refuses an `@`-epoch the way macOS does,
  then requires the build under it to produce the same package as a baseline taken in the same
  process, with no rejected argument recorded, and requires the shim to still refuse the old
  argument list when called directly.  That is the macOS shape of the defect: the stamp used to be
  `touch -h -d "@<epoch>"`, which is GNU-only, and the only caller runs on macOS without coreutils.

Usage: python3 scripts/test-package-webkit-device-deb.py
"""
from __future__ import annotations

import errno
import hashlib
import io
import os
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

# The shared runner sits beside this suite, which `runpy.run_path` does not put on sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from process_runner import BuildRun, checked_output  # noqa: E402

SCRIPT = Path(__file__).resolve().parent / "package-webkit-device-deb.sh"
CP = shutil.which("cp") or "/bin/cp"

# The checkout the script takes its default epoch from, which is the repository this suite lives in.
REPO = SCRIPT.parent.parent
# A fixed epoch that is neither the commit time nor "now", so a package that leaked the real clock
# into its headers cannot pass by coincidence. 2020-09-13T12:26:40Z, the value the measurement that
# motivated these cases used.
FIXED_EPOCH = 1600000000
# The umasks the umask cases build under. 022 is the common default, 077 clears group and other
# bits entirely, and 002 leaves group write in place.
UMASKS = (0o022, 0o077, 0o002)

OVERLAY = "libWebKitSwift.dylib"
OVERLAY_REL = f"WebKit.framework/Frameworks/{OVERLAY}"

WEBKIT = "/System/Library/Frameworks/WebKit.framework/WebKit"
WEBCORE = "/System/Library/PrivateFrameworks/WebCore.framework/WebCore"
WEBCORE_PREFIX = "/System/Library/PrivateFrameworks/WebCore.framework/"
JSC = "/System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore"
WEBKITLEGACY = "/System/Library/Frameworks/WebKitLegacy.framework/WebKitLegacy"
# The shipped WebKit re-exports WebKitLegacy from PrivateFrameworks, not from
# Frameworks, while WebCore links the Frameworks one.
WEBKITLEGACY_PRIVATE = "/System/Library/PrivateFrameworks/WebKitLegacy.framework/WebKitLegacy"
WEBKITLEGACY_PRIVATE_PREFIX = "/System/Library/PrivateFrameworks/WebKitLegacy.framework/"
WEBGPU = "/System/Library/Frameworks/WebGPU.framework/WebGPU"
# WebCore reaches WebGPU through PrivateFrameworks with LC_LOAD_WEAK_DYLIB, while
# WebGPU's own install name is the Frameworks one.  The gap the WebGPU case guards
# is this second spelling.
WEBGPU_PRIVATE = "/System/Library/PrivateFrameworks/WebGPU.framework/WebGPU"
WEBGPU_PRIVATE_PREFIX = "/System/Library/PrivateFrameworks/WebGPU.framework/"
WEBRTC = WEBCORE_PREFIX + "Frameworks/libwebrtc.dylib"
ANGLE = WEBCORE_PREFIX + "Frameworks/libANGLE-shared.dylib"

SYSTEM_PREFIXES = (
    "/System/Library/Frameworks/WebKit.framework/",
    "/System/Library/Frameworks/WebCore.framework/",
    "/System/Library/Frameworks/JavaScriptCore.framework/",
    "/System/Library/Frameworks/WebKitLegacy.framework/",
    "/System/Library/Frameworks/WebGPU.framework/",
    WEBGPU_PRIVATE_PREFIX,
    WEBCORE_PREFIX,
    WEBKITLEGACY_PRIVATE_PREFIX,
)

LIBSYSTEM = "/usr/lib/libSystem.B.dylib"

MH_EXECUTE, MH_DYLIB = 2, 6
MH_MAGIC_64, CPU_TYPE_ARM64 = 0xFEEDFACF, 0x0100000C
LC_SEGMENT_64, LC_LOAD_DYLIB = 0x19, 0xC
LC_ID_DYLIB = 0xD
LC_LOAD_WEAK_DYLIB, LC_REEXPORT_DYLIB = 0x80000018, 0x8000001F
LC_LOAD_UPWARD_DYLIB = 0x80000023
LC_CODE_SIGNATURE = 0x1D

TEXT_OFFSET = 0x1000
IMAGE_SIZE = 0x8000

failures: list[str] = []


def _pad(blob: bytes) -> bytes:
    return blob + b"\0" * (-len(blob) % 8)


def _segment_command(text_offset: int = TEXT_OFFSET) -> bytes:
    segname = b"__TEXT".ljust(16, b"\0")
    section = _pad(
        b"__text".ljust(16, b"\0") + segname
        + struct.pack("<QQIIIIIIII", 0, 0x40, text_offset, 2, 0, 0, 0x80000400, 0, 0, 0)
    )
    return struct.pack("<II", LC_SEGMENT_64, 72 + len(section)) + segname + struct.pack(
        "<QQQQiiII", 0, IMAGE_SIZE, 0, IMAGE_SIZE, 7, 5, 1, 0
    ) + section


def _dylib_command(kind: int, name: str, lc_str: int = 24) -> bytes:
    """One dylib load command whose name sits at lc_str bytes into the command.

    24 is the layout Xcode 14 emits, but it is a field, not a constant: the shipped
    WebKit carries a 28 there for its CoreTelephony dependency, with four unused
    bytes between the fixed part and the name.  A fixture set that only ever builds
    24 cannot tell a reader that honours the field from a writer that does not.
    """
    encoded = name.encode() + b"\0"
    # cmdsize counts everything through the terminator and then the padding.
    size = -(-(lc_str + len(encoded)) // 8) * 8
    body = struct.pack("<IIIIII", kind, 0, lc_str, 0, 0x10000, 0x10000)
    body += b"\0" * (lc_str - 24) + encoded
    body += b"\0" * (size - len(body))
    return body[:4] + struct.pack("<I", size) + body[8:]


WEBKIT_SPAWN_MARKERS = (
    b"posix_spawnattr_set_registered_ports_np\0"
    b"Exiting: no XPC client connection from registered ports\0"
    b"Could not mark helper %d debugged\0"
)


def build_macho(
    dependencies: tuple[tuple[int, str], ...] = (),
    *,
    filetype: int = MH_DYLIB,
    signature: bool = False,
    lc_str: int = 24,
    header_pad: bool = True,
) -> bytes:
    """Write one thin arm64 Mach-O carrying the given dylib load commands.

    Every image links libSystem the way any linked image does.  It is not decoration: rabin2 -l
    reports "ERROR: Missing bin header libs" and exits 0 for an image with no dylib command at all,
    and a fixture the rewrite would never see in a real product must not be what the check is tested
    against.

    lc_str is the offset each dylib command puts its name at.  header_pad=False starts __text
    immediately after the load commands, which is the shape whose header pad cannot take another
    LC_RPATH.
    """
    loaded = list(dependencies)
    if not loaded:
        loaded.append((LC_LOAD_DYLIB, LIBSYSTEM))
    commands = b"".join(_dylib_command(kind, name, lc_str) for kind, name in loaded)
    signature_offset = 0
    if signature:
        signature_offset = IMAGE_SIZE - 0x100
        commands += _pad(struct.pack("<IIII", LC_CODE_SIGNATURE, 16, signature_offset, 0x40))
    leading = _segment_command()
    text_offset = TEXT_OFFSET if header_pad else 32 + len(leading) + len(commands)
    if text_offset + 0x100 > IMAGE_SIZE:
        raise ValueError("the fixture's load commands leave no room for section data")
    commands = _segment_command(text_offset) + commands
    header = struct.pack(
        "<IiiIIIII", MH_MAGIC_64, CPU_TYPE_ARM64, 0, filetype,
        1 + len(loaded) + (1 if signature else 0), len(commands), 0x00200085, 0,
    )
    image = bytearray(header + commands + b"\0" * (IMAGE_SIZE - 32 - len(commands)))
    if signature:
        image[signature_offset:signature_offset + 4] = b"\xfa\xde\x0c\xc0"
    return bytes(image)


def write_macho(path: Path, data: bytes | None = None, payload: bytes = b"") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if data is not None else build_macho() + payload)


def build_product(root: Path, with_top_level_overlay: bool = True, with_dependencies: bool = True) -> Path:
    """Write the product tree the packaging script reads.

    The overlay follows the real build shape: a top-level real file plus a relative symlink inside
    WebKit.framework pointing back at it.  The dependencies the cases rewrite are the same ones the
    shipped package carries, including the asymmetric ones: WebCore lives under PrivateFrameworks on
    the system and under Library/Frameworks here, and libwebrtc/libANGLE sit under the system WebCore
    bundle while the package lays them flat in usr/lib.
    """
    product = root / "WebKit" / "WebKitBuild" / "Release-iphoneos"

    deps = with_dependencies
    write_macho(product / "WebKit.framework" / "WebKit",
                build_macho(
                    ((LC_LOAD_DYLIB, JSC), (LC_LOAD_DYLIB, WEBCORE),
                     (LC_LOAD_WEAK_DYLIB, WEBRTC), (LC_REEXPORT_DYLIB, WEBKITLEGACY_PRIVATE))
                    if deps else (),
                    filetype=MH_EXECUTE)[:TEXT_OFFSET] + WEBKIT_SPAWN_MARKERS +
                b"\0" * (IMAGE_SIZE - TEXT_OFFSET - len(WEBKIT_SPAWN_MARKERS)))
    (product / "WebKit.framework" / "Info.plist").write_text("<plist/>", encoding="utf-8")
    write_macho(product / "WebCore.framework" / "WebCore",
                build_macho(
                    ((LC_LOAD_DYLIB, JSC), (LC_LOAD_WEAK_DYLIB, ANGLE),
                     (LC_LOAD_WEAK_DYLIB, WEBRTC), (LC_LOAD_DYLIB, WEBKITLEGACY)) if deps else ()))
    write_macho(product / "WebKitLegacy.framework" / "WebKitLegacy",
                build_macho(((LC_LOAD_DYLIB, JSC), (LC_LOAD_DYLIB, WEBCORE)) if deps else ()))
    write_macho(product / "JavaScriptCore.framework" / "JavaScriptCore", build_macho())
    write_macho(product / "libwebrtc.dylib", build_macho())
    write_macho(product / "libANGLE-shared.dylib", build_macho())
    if deps:
        # A re-export and an executable outside the frameworks exercise the other
        # two command kinds and the shapes that ship as a plain executable.
        write_macho(product / "WebGPU.framework" / "WebGPU",
                    build_macho(((LC_LOAD_DYLIB, JSC), (LC_REEXPORT_DYLIB, WEBCORE))))
        write_macho(product / "webpushd",
                    build_macho(((LC_LOAD_DYLIB, WEBKIT), (LC_LOAD_DYLIB, WEBCORE)),
                                filetype=MH_EXECUTE, signature=True))
        write_macho(product / "JavaScriptCore.framework" / "Helpers" / "jsc",
                    build_macho(((LC_LOAD_DYLIB, JSC),), filetype=MH_EXECUTE))
    else:
        # With every dependency removed the payload names no system path at all;
        # the rewrite must refuse it rather than ship an unrewritten package.
        write_macho(product / "WebGPU.framework" / "WebGPU", build_macho())
        write_macho(product / "webpushd", build_macho(filetype=MH_EXECUTE))
        write_macho(product / "JavaScriptCore.framework" / "Helpers" / "jsc",
                    build_macho(filetype=MH_EXECUTE))

    frameworks = product / "WebKit.framework" / "Frameworks"
    frameworks.mkdir(parents=True, exist_ok=True)
    (frameworks / OVERLAY).symlink_to(f"../../{OVERLAY}")

    if with_top_level_overlay:
        write_macho(product / OVERLAY, build_macho(((LC_LOAD_DYLIB, WEBKIT),) if deps else ()),
                    payload=b"swift-overlay")

    return product


def write_stand_in(bin_dir: Path, name: str, body: str) -> None:
    path = bin_dir / name
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)


def write_shims(bin_dir: Path, cp_body: str | None = None) -> None:
    """Write ditto and ldid stand-ins.

    ditto copies recursively without following symlinks, which is how the real one behaves and why
    the framework's relative link survives into the payload.  ldid ad-hoc signs each Mach-O through
    this module's own signer, so the packaging script's post-condition reads a seal that covers the
    bytes rather than the `exit 0` that used to stand in for one.  Before signing it records, per
    image, whether the file it was handed carries an @rpath load command, in $LDID_LOG when that is
    set, which is how a case proves the rewrite ran before the signing pass.  The optional cp body
    replaces the overlay copy, which is how the negative cases reintroduce a broken payload.
    """
    write_stand_in(bin_dir, "ditto", f'exec {CP} -R "$@"')
    write_stand_in(
        bin_dir, "ldid",
        'for last; do :; done; '
        'if [ -n "${LDID_LOG:-}" ]; then '
        'printf "%s %s\\n" "$(grep -a -c "@rpath/" "$last" || true)" "$last" >> "$LDID_LOG"; '
        'fi; '
        f'exec {sys.executable} {Path(__file__).resolve()} --sign "$@"',
    )
    write_stand_in(bin_dir, "cp", cp_body or f'exec {CP} "$@"')


def run_script(product: Path, output: Path, mode: str, bin_dir: Path,
               ldid_log: Path | None = None, *, targets: dict[str, str] | None = None) -> BuildRun:
    environment = dict(os.environ)
    if targets is not None:
        environment.pop("WK_BUILD_DEPLOYMENT_TARGET", None)
        environment.pop("IPHONEOS_DEPLOYMENT_TARGET", None)
        environment.update(targets)
    environment["PATH"] = f"{bin_dir}:{environment['PATH']}"
    if ldid_log is not None:
        environment["LDID_LOG"] = str(ldid_log)
    command = ["zsh", str(SCRIPT), "--product", str(product), "--output", str(output)]
    if mode:
        command.append(mode)
    return BuildRun.run(command, env=environment, timeout=60)


def case_firmware_dependency(mode: str, targets: dict[str, str], expected: str) -> None:
    label = f"{mode or 'rootful'} firmware dependency with {targets}"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        product = build_product(root)
        if mode != "--rootless":
            shutil.rmtree(product / "WebGPU.framework")
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        deb = root / "webkit.deb"
        result = run_script(product, deb, mode, bin_dir, targets=targets)
        if result.returncode:
            failures.append(f"{label}: exit {result.returncode}\n{result.stdout}{result.stderr}")
            return
        depends = checked_output(["dpkg-deb", "-f", str(deb), "Depends"], timeout=10).strip()
        if depends != expected:
            failures.append(f"{label}: got {depends!r}, expected {expected!r}")
            return
    print(f"PASS {label}")


ENHANCED_SECURITY = "com.apple.WebKit.WebContent.EnhancedSecurity"
XPC_SERVICES = Path("WebKit.framework/XPCServices")


def case_enhanced_security(embedded: bool) -> None:
    label = f"EnhancedSecurity ships from {'embedded bundle' if embedded else 'relative link'}"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        product = build_product(root)
        services = product / XPC_SERVICES
        services.mkdir()
        bundle = f"{ENHANCED_SECURITY}.xpc"
        write_macho((services if embedded else product) / bundle / ENHANCED_SECURITY,
                    build_macho(((LC_LOAD_DYLIB, WEBKIT),), filetype=MH_EXECUTE))
        if not embedded:
            (services / bundle).symlink_to(f"../../{bundle}")
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        deb = root / "webkit.deb"
        result = run_script(product, deb, "--rootless", bin_dir)
        if result.returncode:
            failures.append(f"{label}: exit {result.returncode}\n{result.stdout}{result.stderr}")
            return
        unpack(deb, root / "unpacked")
        frameworks = root / "unpacked/var/jb/Library/Frameworks"
        shipped = frameworks / XPC_SERVICES / bundle
        executable = shipped / ENHANCED_SECURITY
        if (shipped.is_symlink() or not executable.is_file() or executable.is_symlink()
                or (frameworks / bundle).exists() or load_commands(executable)[1] != ["@rpath/WebKit.framework/WebKit"]):
            failures.append(f"{label}: missing or invalid packaged executable {executable}")
            return
    print(f"PASS {label}")


def case_bad_product(label: str, expected: str, *, targets: dict[str, str] | None = None) -> None:
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        product = build_product(root)
        if label == "missing WebGPU":
            shutil.rmtree(product / "WebGPU.framework")
        elif label == "empty WebGPU":
            (product / "WebGPU.framework/WebGPU").unlink()
        elif label == "dangling EnhancedSecurity":
            services = product / XPC_SERVICES
            services.mkdir()
            bundle = f"{ENHANCED_SECURITY}.xpc"
            (services / bundle).symlink_to(f"../../{bundle}")
        elif label == "empty EnhancedSecurity":
            (product / f"{ENHANCED_SECURITY}.xpc").mkdir()
        elif label == "dylib EnhancedSecurity":
            # The same file the positive case ships, with one header field changed: an
            # XPC service's main executable is launched by launchd, which refuses an
            # image that is not MH_EXECUTE.
            executable = product / XPC_SERVICES / f"{ENHANCED_SECURITY}.xpc" / ENHANCED_SECURITY
            write_macho(executable,
                        build_macho(((LC_LOAD_DYLIB, WEBKIT),), filetype=MH_DYLIB))
            executable.chmod(0o755)
        elif label == "execute WebGPU":
            # The mirror image: a framework's binary is dlopen'ed, and dyld refuses to
            # load an MH_EXECUTE in that role.
            binary = product / "WebGPU.framework" / "WebGPU"
            write_macho(binary, build_macho(((LC_LOAD_DYLIB, JSC),), filetype=MH_EXECUTE))
            binary.chmod(0o755)
        elif label in ("non-binary EnhancedSecurity", "aliased EnhancedSecurity"):
            bundle = product / XPC_SERVICES / f"{ENHANCED_SECURITY}.xpc"
            bundle.mkdir(parents=True)
            if label == "aliased EnhancedSecurity":
                (bundle / ENHANCED_SECURITY).symlink_to("../../WebKit")
            else:
                (bundle / ENHANCED_SECURITY).write_bytes(b"not an executable")
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        deb = root / "webkit.deb"
        log = root / "ldid.log"
        result = run_script(product, deb, "--rootless", bin_dir, log, targets=targets)
        if not result.returncode or expected not in result.stderr or deb.exists() or log.exists():
            failures.append(f"{label}: expected rejection naming {expected} before signing; "
                            f"exit {result.returncode}, deb={deb.exists()}, signed={log.exists()}\n{result.stderr}")
            return
    print(f"PASS rejected {label}")


def case_device_contract() -> None:
    case_firmware_dependency("--rootless", {"WK_BUILD_DEPLOYMENT_TARGET": "16.1", "IPHONEOS_DEPLOYMENT_TARGET": "15.0"},
                             "firmware (>= 16.1), coreutils")
    case_firmware_dependency("--roothide", {"IPHONEOS_DEPLOYMENT_TARGET": "17.2.1"}, "firmware (>= 17.2.1)")
    case_firmware_dependency("", {}, "firmware (>= 14.0)")
    case_bad_product("invalid firmware", "DEPLOYMENT_TARGET", targets={"WK_BUILD_DEPLOYMENT_TARGET": "16.1)\nFoo: ("})
    case_bad_product("missing WebGPU", "WebGPU.framework/WebGPU")
    case_bad_product("empty WebGPU", "WebGPU.framework/WebGPU")
    case_enhanced_security(embedded=False)
    case_enhanced_security(embedded=True)
    case_bad_product("dangling EnhancedSecurity", ENHANCED_SECURITY)
    case_bad_product("empty EnhancedSecurity", ENHANCED_SECURITY)
    case_bad_product("aliased EnhancedSecurity", ENHANCED_SECURITY)
    case_bad_product("non-binary EnhancedSecurity", ENHANCED_SECURITY)
    case_bad_product("dylib EnhancedSecurity", "requires MH_EXECUTE")
    case_bad_product("execute WebGPU", "requires MH_DYLIB")


def case_archive_failure(package_type: str, failure: str, stale: bool = True) -> None:
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        product = build_product(root)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        if package_type == "tar":
            write_stand_in(bin_dir, "ldid", "exit 0")
        if failure == "copy":
            write_stand_in(bin_dir, "ditto", f'''case "$1" in
  */libANGLE-shared.dylib) echo 'stub copy failed' >&2; exit 42;;
esac
exec {CP} -R "$@"''')
        elif package_type == "deb":
            write_stand_in(bin_dir, "dpkg-deb", '''for last; do :; done
printf partial > "$last"
echo 'stub archive failed root-owner-group' >&2
exit 43''')
        else:
            write_stand_in(bin_dir, "gtar", '''printf partial > "$2"
echo 'stub archive failed' >&2
exit 43''')
        output = root / f"output.{package_type}"
        if stale:
            output.write_bytes(b"old archive")
        if package_type == "deb":
            result = run_script(product, output, "--rootless", bin_dir)
        else:
            result = BuildRun.run(
                ["zsh", str(SCRIPT.with_name("package-webkit-device-artifacts.sh")),
                 "--product", str(product), "--output", str(output)],
                env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}, timeout=30,
            )
        combined = result.stdout + result.stderr
        label = f"{package_type}: {failure} failure with {'existing' if stale else 'absent'} output"
        expected = "stub copy failed" if failure == "copy" else "stub archive failed"
        preserved = output.read_bytes() == b"old archive" if stale and output.is_file() else not stale and not output.exists()
        if result.returncode == 0 or expected not in combined or "Package created" in combined or not preserved:
            failures.append(f"{label}: exit {result.returncode}, previous state preserved={preserved}\n{combined}")
            return
        print(f"PASS {label}")


def case_tar_replaces_old_output() -> None:
    label = "TAR succeeds and replaces an old output with the new payload"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        product = build_product(root)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        write_stand_in(bin_dir, "ldid", "exit 0")
        output = root / "webkit.tar.gz"
        output.write_bytes(b"old archive")
        result = BuildRun.run(
            ["zsh", str(SCRIPT.with_name("package-webkit-device-artifacts.sh")),
             "--product", str(product), "--output", str(output)],
            env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}, timeout=30,
        )
        if result.returncode != 0:
            failures.append(f"{label}: exit {result.returncode}\n{result.stdout}{result.stderr}")
            return
        with tarfile.open(output, "r:gz") as archive:
            relative = "WebKit.framework/WebKit"
            with archive.extractfile(f"payload/{relative}") as image:
                if image.read() != (product / relative).read_bytes():
                    failures.append(f"{label}: archive does not carry the prepared fixture image")
                    return
        print(f"PASS {label}")


def unpack(deb: Path, destination: Path) -> None:
    subprocess.run(["dpkg-deb", "-x", str(deb), str(destination)], check=True)


TOOL_HEREDOC = "MACHO_LOAD_PATHS_PYTHON"


def extract_tool(destination: Path) -> Path:
    """Write the Mach-O tool the script embeds, so a case can drive it directly.

    The script writes it into its own mktemp work directory and deletes that on exit, so a case that
    needs to see the payload tree it was given a partially-rewritten image of cannot go through the
    script.  Reading the tool out of the script, rather than keeping a second copy, is what makes
    these cases test the shipped code.
    """
    text = SCRIPT.read_text(encoding="utf-8")
    opening = f"<<'{TOOL_HEREDOC}'\n"
    start = text.index(opening) + len(opening)
    end = text.index(f"\n{TOOL_HEREDOC}\n", start)
    destination.write_text(text[start:end] + "\n", encoding="utf-8")
    return destination


def run_tool(tool: Path, mode: str, root: Path, prefix: str = "/var/jb") -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(tool), mode, str(root), prefix],
                          capture_output=True, text=True)


def is_macho(path: Path) -> bool:
    with open(path, "rb") as handle:
        head = handle.read(4)
    return head in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe")


def load_commands(path: Path) -> tuple[list[int], list[str]]:
    """Return every dylib command kind and name in one thin 64-bit image."""
    data = path.read_bytes()
    count, size = struct.unpack_from("<II", data, 16)
    cursor, kinds, names = 32, [], []
    for _ in range(count):
        kind, command_size = struct.unpack_from("<II", data, cursor)
        if kind in (LC_LOAD_DYLIB, LC_LOAD_WEAK_DYLIB, LC_REEXPORT_DYLIB):
            offset = struct.unpack_from("<I", data, cursor + 8)[0]
            names.append(data[cursor + offset:cursor + command_size].split(b"\0", 1)[0].decode())
            kinds.append(kind)
        cursor += command_size
    return kinds, names


def rpaths(path: Path) -> list[str]:
    data = path.read_bytes()
    count = struct.unpack_from("<I", data, 16)[0]
    cursor, values = 32, []
    for _ in range(count):
        kind, command_size = struct.unpack_from("<II", data, cursor)
        if kind == 0x8000001C:
            offset = struct.unpack_from("<I", data, cursor + 8)[0]
            values.append(data[cursor + offset:cursor + command_size].split(b"\0", 1)[0].decode())
        cursor += command_size
    return values


def expect_layout(label: str, unpacked: Path, prefix: str, product: Path) -> None:
    frameworks = unpacked / prefix / "Library" / "Frameworks"
    usr_lib = unpacked / prefix / "usr" / "lib"

    overlay = frameworks / OVERLAY_REL
    if overlay.is_symlink():
        failures.append(f"{label}: {OVERLAY_REL} is a symlink, not a regular file")
    elif not overlay.is_file():
        failures.append(f"{label}: {OVERLAY_REL} is missing from the package")
    elif overlay.read_bytes() != (product / OVERLAY).read_bytes():
        # The overlay links WebKit, so STEP 5 rewrites its command; everything
        # else about the file must be the product's bytes.
        _, names = load_commands(overlay)
        if names != ["@rpath/WebKit.framework/WebKit"]:
            failures.append(f"{label}: {OVERLAY_REL} is not the product's {OVERLAY} rewritten "
                            f"to load its own WebKit (it loads {names})")

    for name in ("libwebrtc.dylib", "libANGLE-shared.dylib"):
        if not (usr_lib / name).is_file():
            failures.append(f"{label}: usr/lib/{name} is missing")
        if (frameworks / name).exists():
            failures.append(f"{label}: {name} was left in Library/Frameworks")
    for stray in (frameworks / OVERLAY, usr_lib / OVERLAY):
        if stray.exists() or stray.is_symlink():
            failures.append(f"{label}: stray {stray.relative_to(unpacked)}")


def expect_load_paths(label: str, unpacked: Path, prefix: str) -> None:
    """Every shipped image names its own copy of each framework, and nothing system-wide.

    A dependency the rewrite did not touch must keep its original form: /usr/lib/libSystem.B.dylib
    and the other system paths outside this package's frameworks stay absolute on purpose, and only
    the frameworks this package ships are reached through @rpath.
    """
    frameworks_dir = f"/{prefix}/Library/Frameworks".replace("//", "/")
    usr_lib_dir = f"/{prefix}/usr/lib".replace("//", "/")
    wanted_rpaths = (frameworks_dir, usr_lib_dir)
    expected = {
        f"{frameworks_dir}/WebKit.framework/WebKit": {
            "@rpath/JavaScriptCore.framework/JavaScriptCore",
            "@rpath/WebCore.framework/WebCore",
            "@rpath/libwebrtc.dylib",
            "@rpath/WebKitLegacy.framework/WebKitLegacy",
        },
        f"{usr_lib_dir}/libwebrtc.dylib": set(),
        f"{usr_lib_dir}/libANGLE-shared.dylib": set(),
    }
    images = 0
    for path in sorted(unpacked.rglob("*")):
        if not path.is_file() or not is_macho(path):
            continue
        images += 1
        relative = "/" + str(path.relative_to(unpacked))
        kinds, names = load_commands(path)
        for kind, name in zip(kinds, names):
            if name.startswith(SYSTEM_PREFIXES):
                failures.append(f"{label}: {relative} still loads the system path {name}")
        rewritten = [name for name in names if name.startswith("@rpath/")]
        if not rewritten:
            continue
        for want in wanted_rpaths:
            if want not in rpaths(path):
                failures.append(f"{label}: {relative} has no LC_RPATH {want}")
        for name in rewritten:
            target = name[len("@rpath/"):]
            if not any((unpacked / value.lstrip("/") / target).exists() for value in wanted_rpaths):
                failures.append(f"{label}: {relative} @rpath name {name} resolves to no shipped file")
        if relative.lstrip("/") in expected:
            missing = expected[relative.lstrip("/")] - set(rewritten)
            if missing:
                failures.append(f"{label}: {relative} lost the rewritten command(s) {sorted(missing)}")
    if images < 8:
        failures.append(f"{label}: only {images} Mach-O images reached the package")


def case_shipped_layout(label: str, mode: str, prefix: str) -> None:
    before = len(failures)
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        product = build_product(root)
        deb = root / "webkit.deb"
        ldid_log = root / "ldid.log"
        result = run_script(product, deb, mode, bin_dir, ldid_log)
        combined = result.stdout + result.stderr
        if result.returncode != 0:
            failures.append(f"{label}: exit {result.returncode}\n{combined}")
            return
        if "removing broken symlink" in combined:
            failures.append(f"{label}: the overlay link was deleted instead of kept\n{combined}")
            return
        if f"Verified {OVERLAY_REL} is a regular file" not in combined:
            failures.append(f"{label}: the payload assertion did not run\n{combined}")
            return
        if "Rewrote 16 load command(s) across 7 image(s)." not in combined:
            failures.append(f"{label}: the load-path rewrite did not run as expected\n{combined}")
            return
        if "Verified 10 Mach-O image(s) carry no system framework load path." not in combined:
            failures.append(f"{label}: the load-path verification did not run as expected\n{combined}")
            return
        # The ldid stand-in records, per image, how many times the install prefix
        # appeared in the bytes it was handed.  A non-zero count proves the rewrite
        # ran before signing, not after.
        signed = ldid_log.read_text(encoding="utf-8").splitlines() if ldid_log.exists() else []
        rewritten_before_signing = [line for line in signed if line.split()[0] != "0"]
        if len(signed) != 10 or len(rewritten_before_signing) != 7:
            failures.append(f"{label}: signing saw {len(signed)} image(s), of which "
                            f"{len(rewritten_before_signing)} carried an @rpath command: {signed}")
            return
        unpacked = root / "unpacked"
        unpack(deb, unpacked)
        expect_layout(label, unpacked, prefix, product)
        expect_load_paths(label, unpacked, prefix)
    if len(failures) == before:
        print(f"PASS {label}")


def case_broken_payload(label: str, cp_body: str, expected_text: str) -> None:
    """A payload without a real overlay must stop the script, not ship a package missing it."""
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir, cp_body)
        product = build_product(root)
        deb = root / "webkit.deb"
        result = run_script(product, deb, "--rootless", bin_dir)
        combined = result.stdout + result.stderr
        if result.returncode == 0:
            failures.append(f"{label}: exit 0, the packaging should have failed\n{combined}")
            return
        if expected_text not in combined:
            failures.append(f"{label}: output lacks {expected_text!r}\n{combined}")
            return
        if deb.exists():
            failures.append(f"{label}: a package was written despite the failed check")
            return
    print(f"PASS {label}")


def case_no_system_dependencies() -> None:
    """A payload that names no system framework path must fail, not ship unrewritten."""
    label = "a payload whose images name no system framework path fails"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        product = build_product(root, with_dependencies=False)
        deb = root / "webkit.deb"
        result = run_script(product, deb, "--rootless", bin_dir)
        combined = result.stdout + result.stderr
        if result.returncode == 0:
            failures.append(f"{label}: exit 0, the packaging should have failed\n{combined}")
            return
        if "the install table matched nothing" not in combined:
            failures.append(f"{label}: output lacks the zero-hit error\n{combined}")
            return
        if deb.exists():
            failures.append(f"{label}: a package was written despite the failed check")
            return
    print(f"PASS {label}")


def case_debug_marker_missing() -> None:
    """A build that lost the debug-marking call must fail, not ship a helper that dies in JSC.

    The fixture carries every marker, so the only difference is the format string the marking call
    logs with: an empty specifier is what a build without markHelperDebuggable() looks like.
    """
    label = "a WebKit binary without the helper debug-marking call is rejected"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        product = build_product(root)
        binary = product / "WebKit.framework" / "WebKit"
        content = binary.read_bytes()
        stripped = content.replace(b"Could not mark helper %d debugged\0",
                                   b"Could not mark helper uid debugged\0")
        if stripped == content:
            failures.append(f"{label}: the fixture carries no debug-mark marker to strip")
            return
        binary.write_bytes(stripped)
        deb = root / "webkit.deb"
        result = run_script(product, deb, "--rootless", bin_dir)
        combined = result.stdout + result.stderr
        if result.returncode == 0:
            failures.append(f"{label}: exit 0, the packaging should have failed\n{combined}")
            return
        if "Missing: debug-mark: Could not mark helper %d debugged" not in combined:
            failures.append(f"{label}: output does not name the debug-mark marker\n{combined}")
            return
        if deb.exists():
            failures.append(f"{label}: a package was written despite the failed check")
            return
    print(f"PASS {label}")


def case_unparseable_image() -> None:
    """An image whose load commands overrun the file must fail, not be skipped."""
    label = "an unparseable Mach-O fails the packaging instead of being skipped"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        product = build_product(root)
        broken = product / "webpushd"
        data = bytearray(broken.read_bytes())
        struct.pack_into("<I", data, 20, 0xFFFF)
        broken.write_bytes(bytes(data))
        deb = root / "webkit.deb"
        result = run_script(product, deb, "--rootless", bin_dir)
        combined = result.stdout + result.stderr
        if result.returncode == 0:
            failures.append(f"{label}: exit 0, the packaging should have failed\n{combined}")
            return
        if "sizeofcmds says" not in combined:
            failures.append(f"{label}: output lacks the unparseable-image error\n{combined}")
            return
        if deb.exists():
            failures.append(f"{label}: a package was written despite the failed check")
            return
    print(f"PASS {label}")


def case_filetype_check() -> None:
    """The filetype reader must judge every slice, not just the first.

    `file` prints "Mach-O" for one header filetype as for another, and the loader picks how it may
    open a file from that field, so the packaging script asks the Mach-O tool for the shape it needs.
    The 64-bit universal header keeps the same offset and filetype fields in one big-endian wrapper,
    and a universal image is accepted only when every slice has the wanted type: a package whose
    arm64e slice is right and whose arm64 slice is not is still a package the device can refuse.
    """
    label = "the filetype reader accepts a matching thin image and rejects every wrong slice"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        tool = extract_tool(root / "macho-load-paths.py")

        execute = root / "execute"
        execute.write_bytes(build_macho(((LC_LOAD_DYLIB, WEBKIT),), filetype=MH_EXECUTE))
        dylib = root / "dylib"
        dylib.write_bytes(build_macho(((LC_LOAD_DYLIB, WEBKIT),), filetype=MH_DYLIB))

        def universal(slices: list[bytes]) -> bytes:
            header = struct.pack(">II", 0xCAFEBABF, len(slices))
            offset = 8 + 32 * len(slices)
            entries = b""
            body = b""
            for blob in slices:
                entries += struct.pack(">iiQQII", CPU_TYPE_ARM64, 3, offset, len(blob), 14, 0)
                offset += len(blob)
                body += blob
            return header + entries + body

        dylib_slices = root / "dylib-slices"
        dylib_slices.write_bytes(universal([build_macho(filetype=MH_DYLIB),
                                            build_macho(filetype=MH_DYLIB)]))
        mixed_slices = root / "mixed-slices"
        mixed_slices.write_bytes(universal([build_macho(filetype=MH_DYLIB),
                                            build_macho(filetype=MH_EXECUTE)]))

        def filetype_result(image: Path, wanted: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run([sys.executable, str(tool), "filetype", str(image), wanted],
                                  capture_output=True, text=True)

        wanted_cases = [
            (execute, "MH_EXECUTE", True),
            (dylib, "MH_DYLIB", True),
            (dylib, "MH_EXECUTE", False),
            (execute, "MH_DYLIB", False),
            (dylib_slices, "MH_DYLIB", True),
            (mixed_slices, "MH_DYLIB", False),
        ]
        for image, wanted, accepted in wanted_cases:
            result = filetype_result(image, wanted)
            combined = result.stdout + result.stderr
            if accepted and result.returncode != 0:
                failures.append(f"{label}: {image.name} as {wanted} was rejected\n{combined}")
                return
            if not accepted and (result.returncode == 0 or "requires" not in combined):
                failures.append(f"{label}: {image.name} as {wanted} was accepted\n{combined}")
                return
            if not accepted and image is mixed_slices and "slice 1" not in combined:
                failures.append(f"{label}: the mixed universal image does not name the wrong slice\n{combined}")
                return
    print(f"PASS {label}")


def case_missing_table_destination() -> None:
    """A dependency whose install row points at a file the payload lacks must fail."""
    label = "a dependency whose install row has no shipped file fails"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        # libANGLE-shared.dylib is a recommended artifact, so dropping it from the
        # product only warns; WebCore's weak load command then names a path the
        # install table resolves to a file the payload does not carry.  libwebrtc
        # cannot be used here because it is a required artifact and the run would
        # stop at STEP 1 for a different reason.
        write_shims(bin_dir)
        product = build_product(root)
        (product / "libANGLE-shared.dylib").unlink()
        deb = root / "webkit.deb"
        result = run_script(product, deb, "--rootless", bin_dir)
        combined = result.stdout + result.stderr
        if result.returncode == 0:
            failures.append(f"{label}: exit 0, the packaging should have failed\n{combined}")
            return
        if "is not in the payload" not in combined:
            failures.append(f"{label}: output lacks the missing-destination error\n{combined}")
            return
        if deb.exists():
            failures.append(f"{label}: a package was written despite the failed check")
            return
    print(f"PASS {label}")


def case_stray_top_level_copy() -> None:
    """A top-level copy that reaches the payload must be dropped, not moved to usr/lib."""
    label = "a stray top-level overlay copy is dropped instead of moved to usr/lib"
    before = len(failures)
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        # The overlay copy also leaves a sibling under Library/Frameworks, which is the top-level
        # shape STEP 4 sweeps.  Without the exclusion it lands in usr/lib, where WebKit never
        # looks for it.
        frameworks_dir = "${argument%/WebKit.framework/Frameworks/" + OVERLAY + "}"
        write_shims(bin_dir, f'''for argument in "$@"; do
  case "$argument" in
    */{OVERLAY_REL})
      {CP} -fL "$2" "$argument" || exit 1
      {CP} -fL "$2" "{frameworks_dir}/{OVERLAY}" || exit 1
      exit 0;;
  esac
done
exec {CP} "$@"''')
        product = build_product(root)
        deb = root / "webkit.deb"
        result = run_script(product, deb, "--rootless", bin_dir)
        combined = result.stdout + result.stderr
        if result.returncode != 0:
            failures.append(f"{label}: exit {result.returncode}\n{combined}")
            return
        if "dropping the top-level copy" not in combined:
            failures.append(f"{label}: STEP 4 did not drop the top-level copy\n{combined}")
            return
        unpacked = root / "unpacked"
        unpack(deb, unpacked)
        expect_layout(label, unpacked, "var/jb", product)
    if len(failures) == before:
        print(f"PASS {label}")


def case_absent_overlay() -> None:
    """A product without the overlay legitimately has none, and building must still succeed."""
    label = "a product without the overlay is packaged without one"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        product = build_product(root, with_top_level_overlay=False)
        deb = root / "webkit.deb"
        result = run_script(product, deb, "--rootless", bin_dir)
        combined = result.stdout + result.stderr
        if result.returncode != 0:
            failures.append(f"{label}: exit {result.returncode}\n{combined}")
            return
        unpacked = root / "unpacked"
        unpack(deb, unpacked)
        overlay = unpacked / "var/jb/Library/Frameworks" / OVERLAY_REL
        if overlay.exists() or overlay.is_symlink():
            failures.append(f"{label}: {OVERLAY_REL} should not be in the package")
            return
    print(f"PASS {label}")


def write_destination_tree(root: Path, images: dict[str, bytes]) -> Path:
    """Write the files an install-table row checks for, plus the given images, under root/var/jb.

    Keys are payload-relative paths.  The six extra binaries are the destinations the install rows
    named by the fixture depend on, so the rewrite's destination check passes; they carry a single
    libSystem command and are never the image under test.
    """
    payload = root / "var" / "jb"
    for relative in ("Library/Frameworks/WebKit.framework/WebKit",
                     "Library/Frameworks/JavaScriptCore.framework/JavaScriptCore",
                     "Library/Frameworks/WebCore.framework/WebCore",
                     "Library/Frameworks/WebGPU.framework/WebGPU",
                     "usr/lib/libANGLE-shared.dylib",
                     "usr/lib/libwebrtc.dylib"):
        write_macho(payload / relative)
    for relative, data in images.items():
        write_macho(payload / relative, data)
    return payload


def case_nonstandard_lc_str() -> None:
    """A dylib command with lc_str=28 must be rewritten at 28, not at the usual 24.

    24 is the layout Xcode 14 emits for these commands and the only one the fixtures used to build,
    so a writer that hard-coded 24 passed everything while leaving lc_str=28 pointing at the tail of
    the name it wrote.  The shipped WebKit carries such a command for CoreTelephony, so the shape is
    reachable; here it names a framework the package ships, which is the reachable failure.
    """
    label = "a load command with lc_str=28 is rewritten at its own offset"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        tool = extract_tool(root / "macho-load-paths.py")
        image = "Library/Frameworks/WebKit.framework/WebKit"
        write_destination_tree(root, {image: build_macho(((LC_LOAD_DYLIB, WEBKIT),), lc_str=28)})
        before = (root / "var/jb" / image).read_bytes()

        result = run_tool(tool, "rewrite", root)
        combined = result.stdout + result.stderr
        if result.returncode != 0:
            failures.append(f"{label}: exit {result.returncode}\n{combined}")
            return
        data = (root / "var/jb" / image).read_bytes()
        count, size = struct.unpack_from("<II", data, 16)
        cursor, rewritten = 32, []
        for _ in range(count):
            kind, command_size = struct.unpack_from("<II", data, cursor)
            if kind in (LC_LOAD_DYLIB, LC_LOAD_WEAK_DYLIB, LC_REEXPORT_DYLIB):
                rewritten.append((cursor, command_size,
                                  struct.unpack_from("<I", data, cursor + 8)[0]))
            cursor += command_size
        if len(rewritten) != 1:
            failures.append(f"{label}: expected one dylib command, found {len(rewritten)}")
            return
        offset, command_size, lc_str = rewritten[0]
        if lc_str != 28:
            failures.append(f"{label}: the rewrite changed lc_str from 28 to {lc_str}")
            return
        resolved = data[offset + lc_str:offset + command_size].split(b"\0", 1)[0]
        if resolved != b"@rpath/WebKit.framework/WebKit":
            failures.append(f"{label}: at lc_str=28 the command resolves {resolved!r}, not the "
                            f"@rpath name; the writer used a fixed offset")
            return
        # Nothing before lc_str may move.  A name written at 24 lands four bytes early and ends up
        # as the tail "th/WebKit.framework/WebKit" once the loader applies lc_str=28.
        untouched = before[offset + 24:offset + lc_str]
        if data[offset + 24:offset + lc_str] != untouched:
            failures.append(f"{label}: the rewrite changed the bytes between the fixed part and "
                            f"lc_str into {data[offset + 24:offset + lc_str]!r}")
            return
        if "no system load paths" not in run_tool(tool, "verify", root).stdout:
            failures.append(f"{label}: verify rejected an image that should be clean")
            return
    print(f"PASS {label}")


def case_corrupted_name_is_rejected() -> None:
    """verify must reject a load command whose name resolves to the tail of a name.

    This is the check whose absence let the fixed-offset write ship silently: a name like
    "th/WebKit.framework/WebKit" starts with neither a forbidden prefix nor "@rpath/", so the
    prefix test, the dependency list and the resolution loop all passed it.
    """
    label = "verify rejects a load command whose name resolves to a path tail"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        tool = extract_tool(root / "macho-load-paths.py")
        image = "Library/Frameworks/WebKit.framework/WebKit"
        write_destination_tree(root, {image: build_macho(((LC_LOAD_DYLIB, WEBKIT),), lc_str=28)})
        path = root / "var/jb" / image
        # Write the @rpath name at 24 and leave lc_str at 28: exactly what a fixed-offset writer
        # produced, byte for byte, without relying on the writer still being broken.
        data = bytearray(path.read_bytes())
        count = struct.unpack_from("<I", data, 16)[0]
        cursor = 32
        for _ in range(count):
            kind, command_size = struct.unpack_from("<II", data, cursor)
            if kind == LC_LOAD_DYLIB:
                lc_str = struct.unpack_from("<I", data, cursor + 8)[0]
                encoded = b"@rpath/WebKit.framework/WebKit\0"
                data[cursor + 24:cursor + command_size] = encoded + b"\0" * (command_size - 24 - len(encoded))
                struct.pack_into("<I", data, cursor + 8, lc_str)
            cursor += command_size
        path.write_bytes(bytes(data))

        result = run_tool(tool, "verify", root)
        combined = result.stdout + result.stderr
        if result.returncode == 0:
            failures.append(f"{label}: verify passed a corrupted load command\n{combined}")
            return
        if "neither an absolute path nor @-prefixed" not in combined:
            failures.append(f"{label}: the failure does not name the corrupted command\n{combined}")
            return
    print(f"PASS {label}")


def case_rewrite_already_rpath_linked(kind: int = LC_LOAD_DYLIB) -> None:
    label = "rewrite repairs missing LC_RPATH and is byte-identical on repeat"
    if kind == LC_LOAD_UPWARD_DYLIB:
        label += " for an upward dependency"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        tool = extract_tool(root / "macho-load-paths.py")
        helper = "Library/Frameworks/WebKit.framework/XPCServices/helper"
        dependency = "@rpath/WebKit.framework/WebKit"
        payload = write_destination_tree(root, {
            helper: build_macho(((kind, dependency), (LC_LOAD_DYLIB, LIBSYSTEM)), filetype=MH_EXECUTE),
        })
        result = run_tool(tool, "verify", root)
        if result.returncode != 1 or "resolves to no file inside the payload" not in result.stderr:
            failures.append(f"{label}: verify accepted absent LC_RPATH or failed unexpectedly: {result}")
            return
        result = run_tool(tool, "rewrite", root)
        if result.returncode != 0:
            failures.append(f"{label}: initial rewrite failed: {result}")
            return
        if rpaths(payload / helper) != ["/var/jb/Library/Frameworks", "/var/jb/usr/lib"]:
            failures.append(f"{label}: rewrite did not add both LC_RPATH entries")
            return
        before = {path: path.read_bytes() for path in payload.rglob("*") if path.is_file()}
        for mode in ("verify", "rewrite"):
            result = run_tool(tool, mode, root)
            if result.returncode != 0:
                failures.append(f"{label}: {mode} failed on the repaired payload: {result}")
                return
            after = {path: path.read_bytes() for path in payload.rglob("*") if path.is_file()}
            if after != before:
                failures.append(f"{label}: {mode} modified the repaired payload")
                return
    print(f"PASS {label}")


def case_rewrite_rejects_malformed_name(kind: int = LC_LOAD_DYLIB) -> None:
    label = "rewrite rejects a malformed load name without writing any image"
    if kind == LC_LOAD_UPWARD_DYLIB:
        label += " for an upward dependency"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        tool = extract_tool(root / "macho-load-paths.py")
        dependency = "@rpath/WebKit.framework/WebKit"
        payload = write_destination_tree(root, {
            "Library/Frameworks/adattributiond": build_macho(((LC_LOAD_DYLIB, WEBKIT),)),
            "Library/Frameworks/webpushd": build_macho(
                ((LC_LOAD_DYLIB, dependency), (kind, "bad-tail"))),
        })
        before = {path: path.read_bytes() for path in payload.rglob("*") if path.is_file()}
        result = run_tool(tool, "rewrite", root)
        after = {path: path.read_bytes() for path in payload.rglob("*") if path.is_file()}
        if result.returncode != 1 or "absolute path nor @-prefixed: 'bad-tail'" not in result.stderr:
            failures.append(f"{label}: unexpected rewrite result: {result}")
            return
        if after != before:
            failures.append(f"{label}: rewrite changed the payload")
            return
    print(f"PASS {label}")


def case_rpath_symlink_containment() -> None:
    label = "rewrite and verify reject an @rpath symlink outside the payload"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        tool = extract_tool(root / "macho-load-paths.py")
        helper = "Library/Frameworks/webpushd"
        payload = write_destination_tree(root / "payload", {
            helper: build_macho(((LC_LOAD_DYLIB, "@rpath/external.dylib"),)),
        })
        dependency = payload / "Library/Frameworks/external.dylib"
        dependency.write_bytes(b"fixture")
        result = run_tool(tool, "rewrite", root / "payload")
        if result.returncode != 0:
            failures.append(f"{label}: regular-file control failed: {result}")
            return
        external = root / "external.dylib"
        dependency.rename(external)
        dependency.symlink_to(external)
        before = (payload / helper).read_bytes()
        for mode in ("rewrite", "verify"):
            result = run_tool(tool, mode, root / "payload")
            if result.returncode != 1 or "@rpath/external.dylib resolves to no file inside the payload" not in result.stderr:
                failures.append(f"{label}: unexpected {mode} result: {result}")
                return
            if (payload / helper).read_bytes() != before:
                failures.append(f"{label}: {mode} changed the helper")
                return
    print(f"PASS {label}")


def case_rpath_intermediate_directory(directory: str, traversable: bool) -> None:
    label = f"rewrite and verify {'accept' if traversable else 'reject'} @rpath through {directory}/.."
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        tool = extract_tool(root / "macho-load-paths.py")
        helper = "Library/Frameworks/webpushd"
        dependency = f"@rpath/{directory}/../WebKit.framework/WebKit"
        payload = write_destination_tree(root, {
            helper: build_macho(((LC_LOAD_DYLIB, dependency),)),
        })
        path = payload / helper
        if not traversable:
            # Install the normal search paths first so verify cannot fail just for missing LC_RPATH.
            (payload / "Library/Frameworks" / directory).mkdir()
            result = run_tool(tool, "rewrite", root)
            if result.returncode != 0:
                failures.append(f"{label}: setup rewrite failed: {result}")
                return
            (payload / "Library/Frameworks" / directory).rmdir()
        before = path.read_bytes()
        for mode in ("rewrite", "verify"):
            result = run_tool(tool, mode, root)
            if result.returncode != (0 if traversable else 1) or (
                not traversable and f"{dependency} resolves to no file inside the payload" not in result.stderr
            ):
                failures.append(f"{label}: unexpected {mode} result: {result}")
                return
        if not traversable and path.read_bytes() != before:
            failures.append(f"{label}: rejected rewrite modified the helper")
            return
    print(f"PASS {label}")


def case_header_pad_atomicity() -> None:
    """A payload rejected for header-pad exhaustion must be left byte-identical.

    adattributiond has room for the two LC_RPATH entries and sorts before webpushd, whose __text
    starts immediately after its load commands.  Before the capacity check moved into the planning
    phase, the first image was written and then the second failed the run, leaving a half-rewritten
    tree behind a non-zero exit.
    """
    label = "a payload whose header pad is too small is left untouched"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        tool = extract_tool(root / "macho-load-paths.py")
        roomy = "Library/Frameworks/adattributiond"
        tight = "Library/Frameworks/webpushd"
        write_destination_tree(root, {
            roomy: build_macho(((LC_LOAD_DYLIB, WEBKIT),), filetype=MH_EXECUTE),
            tight: build_macho(((LC_LOAD_DYLIB, "@rpath/WebKit.framework/WebKit"),),
                               filetype=MH_EXECUTE, header_pad=False),
        })
        before = {relative: (root / "var/jb" / relative).read_bytes() for relative in (roomy, tight)}

        result = run_tool(tool, "rewrite", root)
        combined = result.stdout + result.stderr
        if result.returncode == 0:
            failures.append(f"{label}: exit 0, the exhausted header pad should have failed\n{combined}")
            return
        if "no room for" not in combined:
            failures.append(f"{label}: the failure is not the header-pad one\n{combined}")
            return
        after = {relative: (root / "var/jb" / relative).read_bytes() for relative in (roomy, tight)}
        for relative in (roomy, tight):
            if before[relative] != after[relative]:
                failures.append(f"{label}: {relative} was modified even though the run failed")
                return
    print(f"PASS {label}")


def case_truncated_image() -> None:
    """A Mach-O whose command area runs past the end of the file must fail with a payload error.

    The shape matters.  A file whose command list happens to end before the truncation point still
    parses, and the old tool reported the size mismatch cleanly.  The defect appears when the
    command walk itself reaches the end of the buffer: struct.unpack_from then raises struct.error,
    which main() never caught, so the packager printed a traceback instead of a payload error.
    """
    label = "a truncated Mach-O fails with a payload error, not a traceback"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        tool = extract_tool(root / "macho-load-paths.py")
        image = "Library/Frameworks/WebKit.framework/WebKit"
        write_destination_tree(root, {})
        whole = bytearray(build_macho(((LC_LOAD_DYLIB, WEBKIT),)))
        # Fill the command area with 8-byte commands and claim far more of them than the truncated
        # file holds, so the parse walks off the end of the buffer.
        for offset in range(32, 1000, 8):
            struct.pack_into("<II", whole, offset, LC_CODE_SIGNATURE, 8)
        struct.pack_into("<II", whole, 16, 1000, 0x2000)
        (root / "var/jb" / image).write_bytes(bytes(whole[:1000]))

        result = run_tool(tool, "rewrite", root)
        combined = result.stdout + result.stderr
        if result.returncode == 0:
            failures.append(f"{label}: exit 0, a truncated image should fail\n{combined}")
            return
        if "Traceback" in combined:
            failures.append(f"{label}: the failure is an uncaught traceback\n{combined}")
            return
        if "is truncated" not in combined:
            failures.append(f"{label}: the failure is not the truncation error\n{combined}")
            return
    print(f"PASS {label}")


def sign_fixture(path: Path) -> None:
    """Sign one fixture image the way `ldid -S` does, so the check has something real to read.

    The packaging script's post-condition rejects an image that ships unsigned, so a stand-in that
    only logs like the old one would make every full-script case fail.  This writes a CodeDirectory
    that covers the image, which is what the check verifies.

    The signature has to start exactly where the covered range ends and reach the end of the file,
    so the covered length and the signature size are solved together: a longer signature shortens
    the covered range, which can change the page count, which changes the signature size.  Two
    passes settle it for images this size.
    """
    data = bytearray(path.read_bytes())
    count, _size = struct.unpack_from("<II", data, 16)
    existing = None
    cursor = 32
    for index in range(count):
        kind, command_size = struct.unpack_from("<II", data, cursor)
        if kind == LC_CODE_SIGNATURE:
            existing = cursor
            break
        cursor += command_size

    identifier = path.name.encode() + b"\0"
    page = 4096
    code_limit = len(data)
    if existing is None:
        # Appending a command grows the header, so the covered range starts after it and the
        # command is rewritten once the final size is known.
        count += 1
    for _ in range(4):
        pages = (code_limit + page - 1) // page
        directory_length = 44 + pages * 20 + len(identifier)
        signature_size = 12 + 8 + directory_length
        candidate = len(data) - signature_size
        if candidate == code_limit:
            break
        code_limit = candidate
    pages = (code_limit + page - 1) // page
    directory_length = 44 + pages * 20 + len(identifier)
    signature_size = 12 + 8 + directory_length
    code_limit = len(data) - signature_size

    command = struct.pack("<IIII", LC_CODE_SIGNATURE, 16, code_limit, signature_size)
    if existing is None:
        insert_at = 32 + struct.unpack_from("<I", data, 20)[0]
        data[insert_at:insert_at] = command
        struct.pack_into("<I", data, 16, count)
        struct.pack_into("<I", data, 20, struct.unpack_from("<I", data, 20)[0] + 16)
    else:
        data[existing:existing + 16] = command

    body = bytes(data[:code_limit])
    digests = b"".join(
        hashlib.sha1(body[slot * page:min((slot + 1) * page, code_limit)]).digest()
        for slot in range(pages)
    )
    header_size = 44
    ident_offset = header_size + len(digests)
    directory = struct.pack(
        ">IIIIIIIIIBBBBBBBB",
        0xFADE0C02, directory_length, 0x20400, 0x2, header_size, ident_offset, 0,
        pages, code_limit, 20, 1, 0, 12, 0, 0, 0, 0,
    )
    code_directory = directory + digests + identifier
    superblob = struct.pack(">III", 0xFADE0CC0, 12 + 8 + directory_length, 1)
    superblob += struct.pack(">II", 0, 12 + 8) + code_directory
    if len(superblob) != signature_size:
        raise AssertionError(f"fixture signature is {len(superblob)}, planned {signature_size}")
    path.write_bytes(body + superblob)


def write_rcodesign(bin_dir: Path) -> None:
    """Swap the ldid stand-in for an rcodesign one.

    The script prefers ldid and only looks for rcodesign when no ldid is on PATH, so the fallback
    is unreachable while the ldid stand-in exists.  rcodesign takes an output path instead of
    editing in place, and it is the signer a Linux host uses, which is the branch whose
    "reported success but wrote no output" guard would otherwise never run.
    """
    (bin_dir / "ldid").unlink()
    write_stand_in(bin_dir, "rcodesign", f'''input=""
output=""
while [ $# -gt 0 ]; do
  case "$1" in
    sign) shift;;
    --entitlements-xml-file) shift 2;;
    *) input="$output"; output="$1"; shift;;
  esac
done
{CP} "$input" "$output" && exec {sys.executable} {Path(__file__).resolve()} --sign "$output"''')


def signature_state(path: Path) -> str:
    """Ask the packaging script's own checker what seal one image ships."""
    checker = Path(__file__).resolve().parent / "macho-code-signature.py"
    with tempfile.TemporaryDirectory() as work:
        target = Path(work) / path.name
        shutil.copyfile(path, target)
        result = subprocess.run(
            [sys.executable, str(checker), "survey", work], capture_output=True, text=True,
        )
        for line in result.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) >= 4:
                return parts[3]
    return "absent"


def case_signer_that_does_nothing() -> None:
    """A signer that reports success without signing must fail the run, not ship.

    This is the defect the check exists for: `ldid -S` with no post-condition made a signing pass
    that did nothing indistinguishable from one that worked.  The fixture product ships unsigned
    images, so a signer that leaves them alone has to stop the run.
    """
    label = "a signer that leaves images unsigned fails the run"
def run_verify_deb(deb: Path, mode: str, bin_dir: Path) -> BuildRun:
    """Run the script's --verify-deb mode over an already built package.

    It takes neither a build product nor a signer, so the PATH it gets holds none of the packaging
    stand-ins: the mode has to work on a machine that only has dpkg-deb and python3, which is what
    the workflow step relies on.
    """
    environment = dict(os.environ)
    environment["PATH"] = f"{bin_dir}:{environment['PATH']}"
    command = ["zsh", str(SCRIPT), "--verify-deb", str(deb)]
    if mode:
        command.append(mode)
    return BuildRun.run(command, env=environment)


def skip_without_dpkg_deb(label: str) -> bool:
    """Report a skip instead of a failure where dpkg-deb is not installed.

    The mode cannot be exercised without it, and an absence on the host says nothing about the
    code.  main() also refuses to run any case without dpkg-deb, so this guard only matters when
    one of these cases is driven on its own.
    """
    if shutil.which("dpkg-deb") is not None:
        return False
    print(f"SKIP {label} (dpkg-deb not installed)")
    return True


def skip_without_non_utf8_name(label: str, directory: Path) -> bool:
    """Report a skip instead of a failure where the filesystem refuses a name that is not UTF-8.

    The case has to create a file whose name holds a byte outside UTF-8, which is the input both
    tools mishandled.  APFS refuses such a name at creation with OSError EILSEQ ("Illegal byte
    sequence"), and that is by design rather than a host quirk: CPython skips its own
    test_undecodable_filename on macOS for the same reason.  The CI job runs every
    scripts/test-*.py suite on macos-15, so without this guard the OSError would escape main() and
    take the other cases with it.

    A skip costs no coverage here: the defect is the escaping of a name the filesystem would not
    let the packaging script read either, so a filesystem that cannot hold the name cannot reach
    the code under test.  Linux, where the name can exist, runs the case.
    """
    probe = os.path.join(os.fsencode(directory), b"probe\xef.dylib")
    try:
        with open(probe, "wb"):
            pass
    except OSError as error:
        if error.errno != errno.EILSEQ:
            raise
        print(f"SKIP {label} (this filesystem refuses a name that is not UTF-8)")
        return True
    os.unlink(probe)
    return False


def make_deb(root: Path, images: dict[str, bytes], prefix: str = "var/jb") -> Path:
    """Write a package holding the given images under the install prefix.

    The control files are written directly rather than copied out of a real package: dpkg-deb only
    needs a DEBIAN/control to build, and the cases care about the payload, not the metadata.
    """
    staging = root / "staging"
    for relative, data in images.items():
        destination = staging / prefix / relative if prefix else staging / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
    (staging / "DEBIAN").mkdir(parents=True, exist_ok=True)
    (staging / "DEBIAN" / "control").write_text(
        "Package: com.example.verify\nVersion: 1.0\nArchitecture: iphoneos-arm64\n"
        "Maintainer: t <t@example>\nDescription: fixture\n",
        encoding="utf-8",
    )
    deb = root / "fixture.deb"
    subprocess.run(["dpkg-deb", "--build", "--root-owner-group", str(staging), str(deb)],
                   check=True, capture_output=True)
    return deb


def case_verify_deb_rejects_unrewritten() -> None:
    """--verify-deb must reject a package whose images still name the system frameworks.

    This is the state a skipped STEP 5 leaves, and the check exists so that package cannot be
    uploaded.  A mode that passed here would be a log line, not a gate.
    """
    label = "--verify-deb rejects a package whose images still name system frameworks"
    if skip_without_dpkg_deb(label):
        return
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        # The old `exit 0` stand-in, which is the shape of the real defect.
        write_stand_in(bin_dir, "ldid", "exit 0")
        product = build_product(root)
        deb = root / "webkit.deb"
        result = run_script(product, deb, "--rootless", bin_dir)
        combined = result.stdout + result.stderr
        if result.returncode == 0:
            failures.append(f"{label}: exit 0, an unsigned payload was shipped\n{combined}")
            return
        if "no code signature" not in combined:
            failures.append(f"{label}: the check did not name the unsigned images\n{combined}")
            return
        if deb.exists():
            failures.append(f"{label}: a package was written despite the failed check")
        deb = make_deb(root, {
            "Library/Frameworks/WebKit.framework/WebKit":
                build_macho(((LC_LOAD_DYLIB, JSC), (LC_LOAD_DYLIB, WEBCORE)), filetype=MH_EXECUTE),
            "Library/Frameworks/WebCore.framework/WebCore": build_macho(((LC_LOAD_DYLIB, JSC),)),
        })
        result = run_verify_deb(deb, "--rootless", bin_dir)
        combined = result.stdout + result.stderr
        if result.returncode == 0:
            failures.append(f"{label}: exit 0, an unrewritten package must be rejected\n{combined}")
            return
        if JSC not in combined:
            failures.append(f"{label}: the error does not name the offending system path\n{combined}")
            return
    print(f"PASS {label}")


def case_resign_is_recorded() -> None:
    """The run must list the cdhashes it changed, because the device admits by cdhash."""
    label = "a re-signing pass lists the cdhashes it changed"
def case_verify_deb_accepts_rewritten() -> None:
    """--verify-deb must accept a package STEP 5 left consistent, or the gate blocks every build."""
    label = "--verify-deb accepts a package whose images resolve inside it"
    if skip_without_dpkg_deb(label):
        return
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        product = build_product(root)
        deb = root / "webkit.deb"
        result = run_script(product, deb, "--rootless", bin_dir)
        combined = result.stdout + result.stderr
        if result.returncode != 0:
            failures.append(f"{label}: exit {result.returncode}\n{combined}")
            return
        if "carry a new signature after STEP 5's rewrite" not in combined:
            failures.append(f"{label}: the run did not report the new signatures\n{combined}")
            return
        if "->" not in combined:
            failures.append(f"{label}: the run did not list any cdhash\n{combined}")
            return
    print(f"PASS {label}")


def case_rcodesign_path() -> None:
    """The rcodesign dispatch has to sign, and its output has to reach the payload.

    ldid is preferred and rcodesign is only consulted when no ldid is on PATH, so without a case
    that removes the ldid stand-in the branch a Linux host takes never runs.  rcodesign also writes
    an output path rather than editing in place, which is the file the script moves back.
    """
    label = "a package signed through rcodesign passes the seal check"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        write_rcodesign(bin_dir)
        product = build_product(root)
        deb = root / "webkit.deb"
        result = run_script(product, deb, "--rootless", bin_dir)
        combined = result.stdout + result.stderr
        if result.returncode != 0:
            failures.append(f"{label}: exit {result.returncode}\n{combined}")
            return
        if "Signing Mach-O binaries with rcodesign" not in combined:
            failures.append(f"{label}: the rcodesign branch did not run\n{combined}")
            return
        if "carry a new signature after STEP 5's rewrite" not in combined:
            failures.append(f"{label}: the rcodesign pass did not re-sign the payload\n{combined}")
            return
        unpacked = root / "unpacked"
        unpack(deb, unpacked)
        for path in unpacked.rglob("*"):
            if path.is_file() and is_macho(path) and signature_state(path) != "valid":
                failures.append(f"{label}: {path.relative_to(unpacked)} ships no valid seal")
                return
    print(f"PASS {label}")


def case_rcodesign_writes_no_output() -> None:
    """An rcodesign that exits 0 without writing its file must fail, not pass a stale image.

    Without the guard the script moves nothing, the image keeps its pre-rewrite seal, and the
    comparison reads bytes that were never re-signed.
    """
    label = "an rcodesign that writes no output fails the run"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        write_rcodesign(bin_dir)
        write_stand_in(bin_dir, "rcodesign", "exit 0")
        product = build_product(root)
        deb = root / "webkit.deb"
        result = run_script(product, deb, "--rootless", bin_dir)
        combined = result.stdout + result.stderr
        if result.returncode == 0:
            failures.append(f"{label}: exit 0, the run passed without signing\n{combined}")
            return
        if "wrote no output" not in combined:
            failures.append(f"{label}: the failure is not the missing-output one\n{combined}")
            return
        if deb.exists():
            failures.append(f"{label}: a package was written despite the failed signing pass")
            return
    print(f"PASS {label}")


def case_byte_identical_note() -> None:
    """A signer that leaves every image unchanged has to say so out loud.

    This is the other half of the silent-pass diagnosis: a pass that changed nothing is not an
    error, because a payload can already be correctly sealed, but the operator has to be told the
    run cannot distinguish that from a signer that did nothing at all.

    Driven against `macho-code-signature.py compare` directly.  A full-script run cannot produce
    this shape: STEP 5's rewrite edits the command area of every image it touches, so the signing
    pass always changes those cdhashes, and the case would be asserting a state the pipeline never
    reaches.
    """
    label = "a run that changes no cdhash says it cannot tell a signer ran"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        payload = root / "payload"
        image = payload / "Image.dylib"
        write_macho(image, payload=b"code")
        sign_fixture(image)
        checker = Path(__file__).resolve().parent / "macho-code-signature.py"
        survey = subprocess.run(
            [sys.executable, str(checker), "survey", str(payload)],
            capture_output=True, text=True,
        )
        before = root / "before.txt"
        before.write_text(survey.stdout, encoding="utf-8")
        if "\tvalid\t" not in survey.stdout:
            failures.append(f"{label}: the signed fixture did not survey as valid\n{survey.stdout}")
            return
        compare = subprocess.run(
            [sys.executable, str(checker), "compare", "--before", str(before), str(payload)],
            capture_output=True, text=True,
        )
        combined = compare.stdout + compare.stderr
        if compare.returncode != 0:
            failures.append(f"{label}: exit {compare.returncode} on an unchanged payload\n{combined}")
            return
        if "byte-identical to the pre-signing survey" not in combined:
            failures.append(f"{label}: the note did not name the byte-identical state\n{combined}")
            return
        if "cannot tell that a signer ran" not in combined:
            failures.append(f"{label}: the note did not say what it cannot tell\n{combined}")
            return
    print(f"PASS {label}")


def case_stale_seal_is_rejected() -> None:
    """The checker itself must reject a seal that no longer covers the file.

    Driven directly against `macho-code-signature.py compare`, so the rule is pinned without
    depending on which signer the host has.
    """
    label = "a stale seal is reported as a violation"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        image = root / "payload" / "Image.dylib"
        write_macho(image, payload=b"code")
        sign_fixture(image)
        checker = Path(__file__).resolve().parent / "macho-code-signature.py"
        survey = subprocess.run(
            [sys.executable, str(checker), "survey", str(root / "payload")],
            capture_output=True, text=True,
        )
        if survey.returncode != 0:
            failures.append(f"{label}: survey failed\n{survey.stderr}")
            return
        before = root / "before.txt"
        before.write_text(survey.stdout, encoding="utf-8")
        if "\tvalid\t" not in survey.stdout:
            failures.append(f"{label}: the signed fixture did not survey as valid\n{survey.stdout}")
            return
        # Change a byte the seal covers.
        data = bytearray(image.read_bytes())
        data[40] ^= 0xFF
        image.write_bytes(bytes(data))
        compare = subprocess.run(
            [sys.executable, str(checker), "compare", "--before", str(before), str(root / "payload")],
            capture_output=True, text=True,
        )
        if compare.returncode == 0:
            failures.append(f"{label}: a stale seal was accepted\n{compare.stdout}{compare.stderr}")
            return
        if "does not cover" not in compare.stderr:
            failures.append(f"{label}: the violation did not explain the seal\n{compare.stderr}")
            return
    print(f"PASS {label}")


def case_non_utf8_name_is_reported() -> None:
    """A payload whose name is not UTF-8 must still be reported, not end the run in a traceback.

    os.walk decodes names with surrogateescape, so a byte that is not UTF-8 arrives as a str
    holding a lone surrogate.  Printing that to a UTF-8 stdout with strict errors raises
    UnicodeEncodeError, which is what both tools did: the rewriter's verify died on its
    "no system load paths" line, macho-code-signature.py survey died printing its row, and the
    resigned line of compare died the same way.  The exit was 1 in each case either way, so the
    gate could not tell a violation from a lost report, and STEP 6 reads that report.

    Three checks, one per crash site: the rewriter's verify prints its line and exits 0, survey
    prints a row and exits 0, and compare prints its resigned line and exits 0.  Each child is
    captured as bytes so this case fails exactly as the tool did rather than through a decode in
    the suite.  The escaped field has to read back as the original byte, not U+FFFD, which is
    what tells escaping apart from replacing the name.

    The fixture name is the input under test, and a filesystem that refuses it cannot hold the
    file either, so the case reports a skip there instead of failing; see
    skip_without_non_utf8_name.
    """
    label = "a name that is not UTF-8 is escaped in the report, not raised"
    escaped = b"Lib\\xef.dylib"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        if skip_without_non_utf8_name(label, root):
            return
        tool = extract_tool(root / "macho-load-paths.py")

        # The rewriter: one clean image, so verify has a reading to print for it.  rabin2 is off
        # PATH because its own reading of the name is a separate question from this one.
        tree = root / "verify"
        tree.mkdir()
        open(os.path.join(os.fsencode(tree), b"Lib\xef.dylib"), "wb").write(build_macho())
        verify = subprocess.run([sys.executable, str(tool), "verify", str(tree), "/var/jb"],
                                capture_output=True, env={**os.environ, "PATH": "/nonexistent"})
        if b"Traceback" in verify.stderr:
            failures.append(f"{label}: the rewriter raised\n{verify.stderr!r}")
            return
        if verify.returncode != 0 or b"no system load paths" not in verify.stdout:
            failures.append(f"{label}: the rewriter printed no reading\n{verify!r}")
            return
        if escaped not in verify.stdout:
            failures.append(f"{label}: the rewriter reported the name as something else\n{verify.stdout!r}")
            return

        # The signature tool.  survey prints the row, and compare prints the resigned line built
        # from the same field, so both have to carry the escaped name.  A file whose name is not
        # UTF-8 cannot be signed by sign_fixture (it encodes the name into the CodeDirectory
        # identifier), so each version is signed at a plain name and then moved into place.
        checker = Path(__file__).resolve().parent / "macho-code-signature.py"
        signed = root / "signed"
        signed.mkdir()
        odd = os.path.join(os.fsencode(signed), b"Lib\xef.dylib")

        def seal_named(identifier: str) -> bytes:
            scratch = root / identifier
            write_macho(scratch, build_macho())
            sign_fixture(scratch)
            return scratch.read_bytes()

        open(odd, "wb").write(seal_named("A.dylib"))
        survey = subprocess.run([sys.executable, str(checker), "survey", str(signed)],
                                capture_output=True)
        if b"Traceback" in survey.stderr:
            failures.append(f"{label}: survey raised\n{survey.stderr!r}")
            return
        if survey.returncode != 0 or b"\tvalid\t" not in survey.stdout:
            failures.append(f"{label}: survey printed no valid row\n{survey!r}")
            return
        if escaped not in survey.stdout:
            failures.append(f"{label}: survey reported the name as something else\n{survey.stdout!r}")
            return
        before = root / "before.txt"
        before.write_bytes(survey.stdout)
        # The same seal shape under a different identifier is a new cdhash, which is the change
        # compare reports on its resigned line.
        open(odd, "wb").write(seal_named("B.dylib"))
        compare = subprocess.run(
            [sys.executable, str(checker), "compare", "--before", str(before), str(signed)],
            capture_output=True,
        )
        if b"Traceback" in compare.stderr:
            failures.append(f"{label}: compare raised on the resigned line\n{compare.stderr!r}")
            return
        if compare.returncode != 0 or b"resigned\t" + escaped not in compare.stdout:
            failures.append(f"{label}: compare printed no resigned line for the name\n{compare!r}")
            return
        # The escaped name occupies one line, which is what keeps the tab-separated report parseable.
        if len(compare.stdout.splitlines()) != 1:
            failures.append(f"{label}: the report line was split\n{compare.stdout!r}")
            return
    print(f"PASS {label}")


def case_survey_follows_the_rewrite() -> None:
    """The seal survey has to bracket the signing pass, which means it runs after the rewrite.

    This is the merged order, and the reason it is asserted rather than assumed: the rewrite edits
    the command area, which sits inside the pages a seal hashes, so a survey taken before it
    reports a seal that is valid at the time and broken once the rewrite lands.  A check in that
    order goes green while the shipped image is broken.  The script's own output names the step it
    credits for the rewrite, so a comment that drifts back to the wrong step fails here too.
    """
    label = "the seal survey runs after STEP 5's rewrite"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        product = build_product(root)
        deb = root / "webkit.deb"
        result = run_script(product, deb, "--rootless", bin_dir)
        combined = result.stdout + result.stderr
        if result.returncode != 0:
            failures.append(f"{label}: exit {result.returncode}\n{combined}")
            return
        # Every image the rewrite touched has to be re-signed, and the run says so.  If the survey
        # had run before the rewrite this count would be zero and the seals would be stale.
        if "carry a new signature after STEP 5's rewrite" not in combined:
            failures.append(f"{label}: no image carries a signature from after the rewrite\n{combined}")
            return
        unpacked = root / "unpacked"
        unpack(deb, unpacked)
        # The shipped bytes are what the seal has to cover: survey them again and require valid.
        checker = Path(__file__).resolve().parent / "macho-code-signature.py"
        shipped = subprocess.run(
            [sys.executable, str(checker), "survey", str(unpacked)],
            capture_output=True, text=True,
        )
        if shipped.returncode != 0:
            failures.append(f"{label}: surveying the shipped package failed\n{shipped.stderr}")
            return
        rows = [line.split("\t") for line in shipped.stdout.splitlines() if "\t" in line]
        broken = [row[0] for row in rows if len(row) >= 4 and row[3] != "valid"]
        if broken:
            failures.append(f"{label}: the shipped package carries seal(s) that do not cover it: "
                            f"{broken}")
            return
    print(f"PASS {label}")


def case_step_banners_are_ordered() -> None:
    """The script's step banners have to be numbered without gaps or reuse.

    The merged script is the one the pipeline runs.  A banner that numbers a step differently from
    the step that performs it is what makes a comment credit the wrong step: the rewrite is STEP 5,
    so a duplicated number anywhere leaves two steps claiming one ordinal.
    """
    label = "the step banners are numbered once each, in order"
    text = SCRIPT.read_text(encoding="utf-8")
    numbers = [int(match) for match in re.findall(r"^# STEP (\d+) —", text, re.MULTILINE)]
    if numbers != list(range(1, len(numbers) + 1)):
        failures.append(f"{label}: the banners are {numbers}")
        return
    # TOTAL_STEPS is declared as 0 next to STEP_INDEX and assigned its real value after the
    # argument parsing, so the effective number is the last assignment in the file.
    assignments = [int(value) for value in re.findall(r"^TOTAL_STEPS=(\d+)$", text, re.MULTILINE)]
    if not assignments or assignments[-1] != len(numbers):
        failures.append(f"{label}: TOTAL_STEPS assignments are {assignments} but there are "
                        f"{len(numbers)} banner(s)")
        return
    print(f"PASS {label}")


PAYLOAD_IMAGES = (
    ("Library/Frameworks/JavaScriptCore.framework/JavaScriptCore",
     "/System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore", ()),
    ("Library/Frameworks/WebCore.framework/WebCore",
     "/System/Library/PrivateFrameworks/WebCore.framework/WebCore",
     ((LC_LOAD_WEAK_DYLIB, "/System/Library/PrivateFrameworks/WebGPU.framework/WebGPU"),
      (LC_LOAD_WEAK_DYLIB,
       "/System/Library/PrivateFrameworks/WebCore.framework/Frameworks/libANGLE-shared.dylib"),
      (LC_LOAD_WEAK_DYLIB,
       "/System/Library/PrivateFrameworks/WebCore.framework/Frameworks/libwebrtc.dylib"),
      (LC_LOAD_DYLIB, "/System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore"))),
    ("Library/Frameworks/WebKitLegacy.framework/WebKitLegacy",
     "/System/Library/PrivateFrameworks/WebKitLegacy.framework/WebKitLegacy",
     ((LC_LOAD_DYLIB, "/System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore"),
      (LC_LOAD_DYLIB, "/System/Library/PrivateFrameworks/WebCore.framework/WebCore"))),
    ("Library/Frameworks/WebGPU.framework/WebGPU",
     "/System/Library/PrivateFrameworks/WebGPU.framework/WebGPU",
     ((LC_LOAD_DYLIB, "/System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore"),)),
    ("usr/lib/libwebrtc.dylib",
     "/System/Library/PrivateFrameworks/WebCore.framework/Frameworks/libwebrtc.dylib", ()),
    ("usr/lib/libANGLE-shared.dylib",
     "/System/Library/PrivateFrameworks/WebCore.framework/Frameworks/libANGLE-shared.dylib", ()),
    ("Library/Frameworks/WebKit.framework/WebKit",
     "/System/Library/Frameworks/WebKit.framework/WebKit",
     ((LC_REEXPORT_DYLIB,
       "/System/Library/PrivateFrameworks/WebKitLegacy.framework/WebKitLegacy"),
      (LC_LOAD_WEAK_DYLIB,
       "/System/Library/PrivateFrameworks/WebCore.framework/Frameworks/libwebrtc.dylib"),
      (LC_LOAD_DYLIB, "/System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore"),
      (LC_LOAD_DYLIB, "/System/Library/PrivateFrameworks/WebCore.framework/WebCore"))),
)


def build_signed_macho(identity: str, dependencies: tuple[tuple[int, str], ...]) -> bytes:
    """One of the seven as the installed package carries it, with a CodeDirectory over its pages.

    The page hashes are real: the rewrite changes the load commands, which lie in the first hashed
    page, so a package built from an image whose hashes were already wrong would make the rewrite's
    own repair invisible.
    """
    signature_offset = IMAGE_SIZE - 0x200
    commands = [
        _segment_command(TEXT_OFFSET),
        _dylib_command(LC_ID_DYLIB, identity),
        *(_dylib_command(kind, name) for kind, name in dependencies),
        _dylib_command(LC_LOAD_DYLIB, "/usr/lib/libSystem.B.dylib"),
        _pad(struct.pack("<IIII", LC_CODE_SIGNATURE, 16, signature_offset, 32)),
    ]
    body = b"".join(commands)
    header = struct.pack("<IiiIIIII", MH_MAGIC_64, CPU_TYPE_ARM64, 0, MH_DYLIB,
                         len(commands), len(body), 0x00200085, 0)
    image = bytearray(header + body + b"\0" * (IMAGE_SIZE - 32 - len(body)))
    if identity == WEBKIT:
        image[TEXT_OFFSET:TEXT_OFFSET + len(WEBKIT_SPAWN_MARKERS)] = WEBKIT_SPAWN_MARKERS
    blob = build_code_directory(bytes(image), signature_offset)
    image[signature_offset:signature_offset + len(blob)] = blob
    return bytes(image)


def build_code_directory(code: bytes, code_limit: int, page: int = 0x1000) -> bytes:
    """A SuperBlob with one SHA-256 CodeDirectory whose page hashes describe `code`.

    Only the SHA-256 slot is written: the rewrite recomputes whichever algorithms the file carries,
    and one is enough to prove it reads the file it is about to ship.
    """
    hash_size = 32
    pages = (code_limit + page - 1) // page
    hash_offset = 44 + 2 * hash_size
    body = bytearray(44)
    struct.pack_into(">IIIIIIIII", body, 0, 0xFADE0C02, 0, 0x20001, 0, hash_offset,
                     0, 2, pages, code_limit)
    struct.pack_into(">BBBB", body, 36, hash_size, 2, 0, page.bit_length() - 1)
    body += b"\0" * (2 * hash_size)
    for index in range(pages):
        body += hashlib.sha256(code[index * page:min((index + 1) * page, code_limit)]).digest()
    struct.pack_into(">II", body, 4, len(body), 4096)
    index = struct.pack(">II", 4096, 12 + 8)
    return struct.pack(">III", 0xFADE0CC0, 12 + len(index) + len(body), 1) + index + bytes(body)


def write_manifest(root: Path, paths: list[str]) -> Path:
    """The file --expect-manifest reads: one device absolute path per line."""
    manifest = root / "installed-manifest.txt"
    manifest.write_text("".join(f"{path}\n" for path in paths), encoding="utf-8")
    return manifest


def case_payload_mode() -> None:
    """--payload rewrites the installed tree in place and the .deb carries those bytes.

    This is the mode the mission adds: the rewrite target is the directory the ellekit filter loads,
    not a second tree.  The case checks the package the way a reader would: unpack it and read the
    seven load-command tables back.
    """
    label = "--payload rewrites the installed tree and ships those bytes"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        source = root / "installed"
        for relative, identity, dependencies in PAYLOAD_IMAGES:
            path = source / "var/jb" / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(build_signed_macho(identity, dependencies))
        before = {relative: hashlib.sha256((source / "var/jb" / relative).read_bytes()).hexdigest()
                  for relative, _, _ in PAYLOAD_IMAGES}
        # The integrity check needs a list to compare against. This machine has no
        # dpkg database for the package, so the case supplies the list explicitly,
        # which is also the path a build host without a device takes.
        manifest = write_manifest(root, [f"/var/jb/{relative}" for relative, _, _ in PAYLOAD_IMAGES])

        output = root / "payload.deb"
        result = BuildRun.run(
            ["zsh", str(SCRIPT), "--payload", str(source), "--rootless",
             "--version", "0.0.0-test", "--expect-manifest", str(manifest),
             "--output", str(output)],
            env={**os.environ, "PATH": os.environ["PATH"]},
        )
        combined = result.stdout + result.stderr
        if result.returncode != 0:
            failures.append(f"{label}: exit {result.returncode}\n{combined}")
            return
        if not output.exists():
            failures.append(f"{label}: no package was written\n{combined}")
            return
        # The source tree is an input; a rewrite that edited it would make a second
        # run start from a moved tree.
        after = {relative: hashlib.sha256((source / "var/jb" / relative).read_bytes()).hexdigest()
                 for relative, _, _ in PAYLOAD_IMAGES}
        if before != after:
            failures.append(f"{label}: the --payload tree was modified in place")
            return
        if "all seven images in the .deb are the bytes the rewrite produced" not in combined:
            failures.append(f"{label}: the package self-check did not run\n{combined}")
            return

        unpacked = root / "unpacked"
        subprocess.run(["dpkg-deb", "-x", str(output), str(unpacked)], check=True)
        edges = 0
        for relative, identity, _ in PAYLOAD_IMAGES:
            data = (unpacked / "var/jb" / relative).read_bytes()
            commands = load_commands_bytes(data)
            identities = [name for kind, name in commands if kind == LC_ID_DYLIB]
            if identities != [identity]:
                failures.append(f"{label}: {relative} identity is {identities}, not {identity}")
                return
            edges += sum(1 for kind, name in commands
                         if kind != LC_ID_DYLIB and name and name.startswith("/var/jb/"))
            stale = [name for kind, name in commands
                     if kind != LC_ID_DYLIB and name in {row[1] for row in PAYLOAD_IMAGES}
                     and not name.startswith("/var/jb/")]
            if stale:
                failures.append(f"{label}: {relative} still names {stale}")
                return
        if edges != 11:
            failures.append(f"{label}: {edges} /var/jb edge(s), expected 11")
            return
        if "11 /var/jb edge(s) among the seven, 11 expected" not in combined:
            failures.append(f"{label}: the self-check did not report eleven edges\n{combined}")
            return
    print(f"PASS {label}")


def case_payload_mode_wrong_root() -> None:
    """A --payload root with none of the seven fails instead of shipping an empty package."""
    label = "--payload fails when the tree lacks the seven"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        (root / "installed" / "var/jb").mkdir(parents=True)
        manifest = write_manifest(root, ["/var/jb/usr/lib/libwebrtc.dylib"])
        result = BuildRun.run(
            ["zsh", str(SCRIPT), "--payload", str(root / "installed"), "--rootless",
             "--version", "0.0.0-test", "--expect-manifest", str(manifest),
             "--output", str(root / "out.deb")],
        )
        combined = result.stdout + result.stderr
        if result.returncode == 0:
            failures.append(f"{label}: exit 0 on a tree with none of the seven\n{combined}")
            return
        if "is not in the payload" not in combined:
            failures.append(f"{label}: the failure does not name the missing image\n{combined}")
            return
        if (root / "out.deb").exists():
            failures.append(f"{label}: a package was written anyway")
            return
    print(f"PASS {label}")


def case_payload_drops_a_listed_file() -> None:
    """A payload that lacks a file the installed package carries must not be packaged.

    dpkg installs an upgrade by writing the new file list and removing every file the
    old list names and the new one does not, so a payload built without a listed file
    deletes that file from the device.  The shipped package lost webpushd and
    adattributiond exactly this way, and the packager accepted it.
    """
    label = "--payload fails when it drops a file the installed package carries"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        source = root / "installed"
        for relative, identity, dependencies in PAYLOAD_IMAGES:
            path = source / "var/jb" / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(build_signed_macho(identity, dependencies))
        daemon = "Library/Frameworks/webpushd"
        manifest = write_manifest(
            root, [f"/var/jb/{relative}" for relative, _, _ in PAYLOAD_IMAGES]
            + [f"/var/jb/{daemon}"])
        output = root / "out.deb"
        result = BuildRun.run(
            ["zsh", str(SCRIPT), "--payload", str(source), "--rootless",
             "--version", "0.0.0-test", "--expect-manifest", str(manifest),
             "--output", str(output)],
        )
        combined = result.stdout + result.stderr
        if result.returncode == 0:
            failures.append(f"{label}: exit 0 on a payload missing {daemon}\n{combined}")
            return
        if f"/var/jb/{daemon}" not in combined:
            failures.append(f"{label}: the failure does not name {daemon}\n{combined}")
            return
        if "the payload is missing 1 of the" not in combined:
            failures.append(f"{label}: the failure does not count the missing file\n{combined}")
            return
        if output.exists():
            failures.append(f"{label}: a package was written anyway")
            return

        # The same tree with the file back must pass, so the case proves the check
        # reads the payload rather than refusing everything the manifest names.
        (source / "var/jb" / daemon).write_bytes(b"a stand-in, this case never loads it")
        result = BuildRun.run(
            ["zsh", str(SCRIPT), "--payload", str(source), "--rootless",
             "--version", "0.0.0-test", "--expect-manifest", str(manifest),
             "--output", str(output)],
        )
        combined = result.stdout + result.stderr
        if result.returncode != 0:
            failures.append(f"{label}: exit {result.returncode} with the file back\n{combined}")
            return
        if "the payload carries all" not in combined:
            failures.append(f"{label}: the check did not report a complete payload\n{combined}")
            return
    print(f"PASS {label}")


def case_payload_needs_version() -> None:
    """--payload without --version must stop: this mode cannot derive one.

    The mode has no Version.xcconfig to read, so a default here once produced
    0.0.1-<timestamp>, below the installed 620.2.4, and the install was a downgrade.
    """
    label = "--payload without --version fails instead of guessing one"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        source = root / "installed"
        for relative, identity, dependencies in PAYLOAD_IMAGES:
            path = source / "var/jb" / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(build_signed_macho(identity, dependencies))
        manifest = write_manifest(root, [f"/var/jb/{relative}" for relative, _, _ in PAYLOAD_IMAGES])
        output = root / "out.deb"
        result = BuildRun.run(
            ["zsh", str(SCRIPT), "--payload", str(source), "--rootless",
             "--expect-manifest", str(manifest), "--output", str(output)],
        )
        combined = result.stdout + result.stderr
        if result.returncode == 0:
            failures.append(f"{label}: exit 0 without --version\n{combined}")
            return
        if "--payload needs --version" not in combined:
            failures.append(f"{label}: the failure does not ask for --version\n{combined}")
            return
        if output.exists():
            failures.append(f"{label}: a package was written anyway")
            return
    print(f"PASS {label}")


def case_payload_needs_a_manifest() -> None:
    """--payload with no list to compare against must stop, not skip the check.

    Silently skipping would ship whatever the caller passed, which is the state that
    lost the two daemons. This machine has no dpkg entry for the package, so the
    fallback cannot answer, and the case pins that as a refusal.
    """
    label = "--payload with no file list fails instead of skipping the check"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        source = root / "installed"
        for relative, identity, dependencies in PAYLOAD_IMAGES:
            path = source / "var/jb" / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(build_signed_macho(identity, dependencies))
        output = root / "out.deb"
        result = BuildRun.run(
            ["zsh", str(SCRIPT), "--payload", str(source), "--rootless",
             "--id", "com.example.no-such-package", "--version", "0.0.0-test",
             "--output", str(output)],
        )
        combined = result.stdout + result.stderr
        if result.returncode == 0:
            failures.append(f"{label}: exit 0 with no list to check against\n{combined}")
            return
        if "No file list to check the payload against" not in combined:
            failures.append(f"{label}: the failure does not explain the missing list\n{combined}")
            return
        if output.exists():
            failures.append(f"{label}: a package was written anyway")
            return
    print(f"PASS {label}")


def case_payload_rootful_prefix() -> None:
    """A rootful --payload tree has no prefix, and the shell must pass it as empty.

    "${PREFIX:-/var/jb}" substitutes when the value is empty, so the rootful run used to
    hand /var/jb to the rewriter while the tree sat at the root, and every image was
    reported absent.  Rootful is the default mode, so this is the plain invocation.
    """
    label = "--payload in rootful mode passes an empty prefix, not /var/jb"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        source = root / "rootful"
        for relative, identity, dependencies in PAYLOAD_IMAGES:
            path = source / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(build_signed_macho(identity, dependencies))
        manifest = write_manifest(root, [f"/{relative}" for relative, _, _ in PAYLOAD_IMAGES])
        output = root / "out.deb"
        result = BuildRun.run(
            ["zsh", str(SCRIPT), "--payload", str(source),
             "--version", "0.0.0-test", "--expect-manifest", str(manifest),
             "--output", str(output)],
        )
        combined = result.stdout + result.stderr
        if result.returncode != 0:
            failures.append(f"{label}: exit {result.returncode}\n{combined}")
            return
        if "is not in the payload" in combined:
            failures.append(f"{label}: the rewriter was given a prefix the tree lacks\n{combined}")
            return
        if "Rootful mode: install prefix = /" not in combined:
            failures.append(f"{label}: the run did not take the rootful branch\n{combined}")
            return
        if not output.exists():
            failures.append(f"{label}: no package was written\n{combined}")
            return
        unpacked = root / "unpacked"
        subprocess.run(["dpkg-deb", "-x", str(output), str(unpacked)], check=True)
        if not (unpacked / PAYLOAD_IMAGES[0][0]).exists():
            failures.append(f"{label}: the package did not install at the root")
            return
    print(f"PASS {label}")


def package_with_manifest(root: Path, manifest_lines: list[str]):
    """Run --payload against a complete tree with a manifest the caller controls.

    The tree is complete, so nothing about the payload can be the reason to stop:
    whatever the run does, it did because of the manifest.
    """
    source = root / "installed"
    for relative, identity, dependencies in PAYLOAD_IMAGES:
        path = source / "var/jb" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(build_signed_macho(identity, dependencies))
    manifest = write_manifest(root, manifest_lines)
    output = root / "out.deb"
    result = BuildRun.run(
        ["zsh", str(SCRIPT), "--payload", str(source), "--rootless",
         "--version", "0.0.0-test", "--expect-manifest", str(manifest),
         "--output", str(output)],
    )
    return result, output


def case_manifest_of_directories_only() -> None:
    """A manifest that lists only directories compares no file and must stop.

    The guard used to count listed paths, and a path is either a file or a
    directory, so a list of nothing but directories passed it and the run printed
    "carries all 0 file(s)" — a success line for a check that read no file. The
    real dpkg -L does list directories alongside files, so this input is one
    --expect-manifest hands the script as written.
    """
    label = "--payload fails on a manifest that lists only directories"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        directories = ["/var/jb/Library/Frameworks",
                       "/var/jb/Library/Frameworks/WebKit.framework",
                       "/var/jb/usr/lib",
                       "/var"]
        result, output = package_with_manifest(root, directories)
        combined = result.stdout + result.stderr
        if result.returncode == 0:
            failures.append(f"{label}: exit 0 on a manifest with no file in it\n{combined}")
            return
        if "not one file" not in combined:
            failures.append(f"{label}: the failure does not say no file was listed\n{combined}")
            return
        if "carries all" in combined:
            failures.append(f"{label}: it still printed the success line\n{combined}")
            return
        if output.exists():
            failures.append(f"{label}: a package was written anyway")
def case_verify_deb_prefix_guard() -> None:
    """A wrong --rootless must fail closed rather than scan an empty tree and pass.

    The mode reads the prefix out of the archive.  Without that, --rootless against a rootful
    package would look under var/jb, find no images, and either report a vacuous success or a
    confusing zero-image error instead of saying the flag is wrong.
    """
    label = "--verify-deb refuses a flag that disagrees with the package's prefix"
    if skip_without_dpkg_deb(label):
        return
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        # A rootful package: images at the archive root, no var/jb.
        deb = make_deb(root, {
            "Library/Frameworks/WebKit.framework/WebKit":
                build_macho(((LC_LOAD_DYLIB, LIBSYSTEM),), filetype=MH_EXECUTE),
        }, prefix="")
        result = run_verify_deb(deb, "--rootless", bin_dir)
        combined = result.stdout + result.stderr
        if result.returncode == 0:
            failures.append(f"{label}: exit 0, a wrong prefix must fail\n{combined}")
            return
        if "prefix" not in combined:
            failures.append(f"{label}: the error does not explain the prefix mismatch\n{combined}")
            return
    print(f"PASS {label}")


def case_manifest_of_root_only() -> None:
    """A manifest holding only the install root is the same emptiness, one level up.

    dpkg -L prints the root as "/.", which is neither a file to look for nor a
    directory worth counting. Before, the filter meant to drop it tested
    path.rstrip("/") against ".", which "/." does not equal, so it was kept,
    counted as a directory, and the run printed "carries all 0 file(s)".
    """
    label = "--payload fails on a manifest that lists only the install root"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        result, output = package_with_manifest(root, ["/."])
        combined = result.stdout + result.stderr
        if result.returncode == 0:
            failures.append(f"{label}: exit 0 on a manifest holding only /.\n{combined}")
            return
        if "not one file" not in combined:
            failures.append(f"{label}: the failure does not say no file was listed\n{combined}")
            return
        if "carries all" in combined:
            failures.append(f"{label}: it still printed the success line\n{combined}")
            return
        if output.exists():
            failures.append(f"{label}: a package was written anyway")
            return
    print(f"PASS {label}")


def case_manifest_root_line_is_dropped() -> None:
    """The root line must not be counted as a directory entry.

    dpkg -L always prints "/." first, so counting it made every real run report one
    directory more than the package has. Dropping it is what makes that count mean
    "the directories the payload lacks", which is the number a reader acts on.
    """
    label = "a real dpkg -L list counts its directories, not its root line"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        entries = [f"/var/jb/{relative}" for relative, _, _ in PAYLOAD_IMAGES]
        entries.append("/var/jb/usr/lib")
        result, output = package_with_manifest(root, ["/."] + entries)
        combined = result.stdout + result.stderr
        if result.returncode != 0:
            failures.append(f"{label}: exit {result.returncode}\n{combined}")
            return
        # One listed directory exists in the payload (/var/jb/usr/lib), so the
        # count reads 1. Reading 2 means "/." was counted as a second one.
        if "1 directory entry(s)" not in combined:
            failures.append(f"{label}: the directory count is not 1\n{combined}")
            return
    print(f"PASS {label}")


def case_webgpu_private_frameworks_spelling() -> None:
    """WebCore loads WebGPU from PrivateFrameworks, and that spelling must be rewritten too.

    WebGPU's own install name is /System/Library/Frameworks/WebGPU.framework/WebGPU, while
    WebCore reaches it through the PrivateFrameworks path with LC_LOAD_WEAK_DYLIB.  The prefix
    list held only the Frameworks spelling, so this load command was filtered out before the
    install table was consulted and the shipped WebCore kept a system path to the very image the
    package ships.  `verify` did not catch it because the prefix list it tests against was the
    same incomplete one.  The fixture is WebCore with the four edges the real image has inside
    this package; before the fix the run reported three, because the fourth never got past the
    prefix filter.
    """
    label = "WebCore's PrivateFrameworks WebGPU load command is rewritten to @rpath"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        tool = extract_tool(root / "macho-load-paths.py")
        image = "Library/Frameworks/WebCore.framework/WebCore"
        write_destination_tree(root, {image: build_macho(
            ((LC_LOAD_WEAK_DYLIB, WEBGPU_PRIVATE),
             (LC_LOAD_WEAK_DYLIB, ANGLE),
             (LC_LOAD_WEAK_DYLIB, WEBRTC),
             (LC_LOAD_DYLIB, JSC)))})

        result = run_tool(tool, "rewrite", root)
        combined = result.stdout + result.stderr
        if result.returncode != 0:
            failures.append(f"{label}: exit {result.returncode}\n{combined}")
            return
        if "Rewrote 4 load command(s) across 1 image(s)." not in combined:
            failures.append(f"{label}: the private spelling was not rewritten\n{combined}")
            return
        names = [name for _, name in load_commands_bytes((root / "var/jb" / image).read_bytes())]
        if WEBGPU_PRIVATE in names:
            failures.append(f"{label}: WebCore still names {WEBGPU_PRIVATE}")
            return
        if "@rpath/WebGPU.framework/WebGPU" not in names:
            failures.append(f"{label}: WebCore does not name @rpath/WebGPU.framework/WebGPU "
                            f"(it names {names})")
            return
        verified = run_tool(tool, "verify", root)
        if verified.returncode != 0 or "Error" in verified.stdout + verified.stderr:
            failures.append(f"{label}: verify rejected the rewritten tree\n"
                            f"{verified.stdout}{verified.stderr}")
            return
    print(f"PASS {label}")


def load_commands_bytes(data: bytes) -> list[tuple[int, str | None]]:
    """Every load command kind paired with its name, or None for a command with no lc_str."""
    count, _ = struct.unpack_from("<II", data, 16)
    commands: list[tuple[int, str | None]] = []
    offset = 32
    for _ in range(count):
        kind, size = struct.unpack_from("<II", data, offset)
        name = None
        if kind in (LC_LOAD_DYLIB, LC_ID_DYLIB, LC_LOAD_WEAK_DYLIB, LC_REEXPORT_DYLIB):
            name_offset, = struct.unpack_from("<I", data, offset + 8)
            start = offset + name_offset
            name = data[start:data.index(b"\0", start)].decode()
        commands.append((kind, name))
        offset += size
    return commands


def case_override_lifecycle() -> None:
    with tempfile.TemporaryDirectory() as work:
        # The same physical path this case's sibling takes: the generated init_owner writes
        # os.path.realpath, and on macOS TMPDIR lives under /var/folders behind a link to
        # private/var, so a spelling built from TemporaryDirectory's own string would compare the
        # hook's canonical output against a path with a link in it.
        root = Path(os.path.realpath(work))
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        for command in ("chown", "uicache"):
            shim = bin_dir / command
            shim.write_text("#!/bin/sh\nexit 0\n")
            shim.chmod(0o755)
        product = build_product(root)
        installed = root / "installed"
        library = installed / "var/jb/Library"
        override = library / "WebKitOverride"
        env = dict(os.environ, DPKG_ROOT=str(installed), PATH=f"{bin_dir}:{os.environ['PATH']}")

        def hook(control: Path, name: str, *args: str, check: bool = True) -> BuildRun:
            # The maintainer scripts echo paths out of the install tree, so the streams are read
            # as bytes.  This call also needs check and a new session, which BuildRun.run does
            # not take.
            completed = subprocess.run(["sh", str(control / name), *args], env=env,
                                       check=check, capture_output=True, timeout=10,
                                       start_new_session=True)
            return BuildRun(completed)

        def interrupt_configure(control: Path, commands: tuple[str, ...],
                                when_staged: bool = False) -> None:
            """Kill the configure process group while it runs one of these commands.

            The private publish runs through mkdir and python3 now that the GNU-only flags are
            gone.  python3 also runs before the staging directory exists, in init_owner, so
            `when_staged` only kills on the call that runs while a WebKitOverride.deb-stage.*
            directory is present: that is the remnant the retry contract is about.
            """
            staged_guard = ("staged = glob.glob(os.environ['DPKG_ROOT'] + "
                            "'/var/jb/Library/WebKitOverride.deb-stage.*')\n"
                            "if staged:\n"
                            "    os.killpg(os.getpgrp(), signal.SIGKILL)\n"
                            if when_staged else "")
            for command in commands:
                shim = bin_dir / command
                shim.write_text(f"#!{sys.executable}\n"
                                "import glob, os, signal, subprocess, sys\n"
                                f"subprocess.run([{shutil.which(command)!r}, *sys.argv[1:]], check=True)\n"
                                + staged_guard
                                + ("" if when_staged else
                                   "os.killpg(os.getpgrp(), signal.SIGKILL)\n"))
                shim.chmod(0o755)
            try:
                result = hook(control, "postinst", "configure", check=False)
                assert result.returncode == -9, result.stderr
                assert not override.exists()
            finally:
                for command in commands:
                    (bin_dir / command).unlink()
            hook(control, "postinst", "configure")
            assert (override / "WebKit.framework/WebKit").is_file()
            hook(control, "prerm", "remove")
            assert not override.exists()

        for version in (1, 2):
            contents = f"WebKit version {version}".encode()
            (product / "WebKit.framework" / "version-test.txt").write_bytes(contents)
            deb = root / f"webkit-{version}.deb"
            result = run_script(product, deb, "--rootless", bin_dir, root / "ldid.log")
            assert result.returncode == 0, result.stdout + result.stderr
            control = root / f"control-{version}"
            subprocess.run(["dpkg-deb", "-e", deb, control], check=True, timeout=10)
            if version == 2:
                hook(root / "control-1", "prerm", "upgrade", "2")
                assert override.is_dir()
            required = [f"{name}.framework/{name}" for name in
                        ("WebKit", "WebCore", "JavaScriptCore", "WebKitLegacy", "WebGPU")]
            if version == 1:
                library.mkdir(parents=True)
                result = hook(control, "postinst", "configure", check=False)
                assert result.returncode != 0 and not override.exists()
                assert all(str(library / "Frameworks" / rel) in result.stderr for rel in required)
            unpack(deb, installed)
            if version == 1:
                missing = [library / "Frameworks" / rel for rel in required[:2]]
                for path in missing:
                    path.rename(path.with_suffix(".saved"))
                result = hook(control, "postinst", "configure", check=False)
                assert result.returncode != 0 and not override.exists()
                assert all(str(path) in result.stderr for path in missing)
                for path in missing:
                    path.with_suffix(".saved").rename(path)
                interrupt_configure(control, ("mkdir", "mktemp"))
                interrupt_configure(control, ("python3",), when_staged=True)
            else:
                stale = override / "WebKit.framework"
                stale.unlink()
                stale.symlink_to("../old/WebKit.framework")
            hook(control, "postinst", "configure", *(["1"] if version == 2 else []))
            hook(control, "postinst", "configure")
            assert (override / "WebKit.framework/version-test.txt").read_bytes() == contents
            for name in ("WebKit", "WebCore", "JavaScriptCore", "WebKitLegacy", "WebGPU"):
                rel = Path(f"{name}.framework/{name}")
                assert (override / rel).read_bytes() == (library / "Frameworks" / rel).read_bytes()
            for name in ("libwebrtc.dylib", "libANGLE-shared.dylib"):
                assert (override / "usr/lib" / name).read_bytes() == (installed / "var/jb/usr/lib" / name).read_bytes()
        marker = library / "WebKitOverride.deb-owner"
        owner_record = marker.read_bytes()
        unrelated = override / "user-link"
        unrelated.symlink_to("../user-framework")
        hook(control, "postinst", "configure")
        hook(control, "prerm", "remove")
        assert unrelated.readlink() == Path("../user-framework")
        assert marker.read_bytes() == owner_record
        unrelated.unlink()
        hook(control, "prerm", "remove")
        assert not override.exists() and not marker.exists()
        marker.write_bytes(owner_record)
        hook(control, "prerm", "remove")
        assert not marker.exists()
        override.mkdir()
        (override / ".webkit-deb-owner").write_text("com.82flex.custom-webkit\n")
        foreign_link = override / "WebKit.framework"
        foreign_link.symlink_to("../old/WebKit.framework")
        foreign = override / "keep-me"
        foreign.write_bytes(b"user data")
        result = hook(control, "postinst", "configure", check=False)
        assert result.returncode != 0 and str(override) in result.stderr
        hook(control, "prerm", "remove")
        assert foreign.read_bytes() == b"user data"
        assert foreign_link.readlink() == Path("../old/WebKit.framework")
    print("PASS rootless override lifecycle")


def case_maintainer_scripts_survive_a_device_path() -> None:
    """The generated hooks must run under the PATH dpkg gives them, not this host's.

    dpkg runs a maintainer script with PATH=/usr/bin:/bin:/usr/sbin:/sbin, which holds no jailbreak
    root.  On a device the BSD tools underneath rejected the GNU-only flags the header passed:
    `realpath: illegal option -- m`, configure exited 1, and no override directory appeared.  With a
    GNU PATH the same script exited 0 and wrote the ownership record, so PATH alone decided it.

    This case puts realpath, stat, ln, mv and mktemp in front of the host's PATH, each rejecting the
    exact flags the header used to pass the way BSD does, and runs the generated postinst with that
    PATH.  That run proves the GNU-only flags are gone but cannot prove the export exists: the shims
    resolve through shutil.which to the real tools, and bin_dir is on PATH, so deleting the export
    whole would still pass it.  The shipped postinst and prerm are therefore also read for the
    export line, which is the separate regression a device hits first.
    """
    label = "configure and prerm succeed under dpkg's PATH"
    with tempfile.TemporaryDirectory() as work:
        # macOS's TMPDIR is /var/folders/... and /var is a symlink to private/var, so the path
        # TemporaryDirectory hands back is spelled through a link while the generated init_owner
        # writes os.path.realpath of it. Taking the physical path here keeps every derived value
        # spelled the way the ownership record spells it, so the comparison below measures the
        # script rather than this host's temp layout.
        root = Path(os.path.realpath(work))
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        for command in ("chown", "uicache"):
            shim = bin_dir / command
            shim.write_text("#!/bin/sh\nexit 0\n")
            shim.chmod(0o755)
        # Each shim refuses the flags this defect was about, and passes everything else through so
        # that a script which stops using them still works.
        bsd_rejections = {
            "realpath": ("-m",),
            "stat": ("-c",),
            "ln": ("-T",),
            "mv": ("-nT",),
            "mktemp": ("--",),
        }
        for command, options in bsd_rejections.items():
            rejected = "|".join(options)
            write_stand_in(bin_dir, command, f'''for argument in "$@"; do
    case "$argument" in
        {rejected}) printf '%s: illegal option -- %s\\n' {command} "${{argument#-}}" >&2; exit 1;;
    esac
done
exec {shutil.which(command)} "$@"''')

        product = build_product(root)
        installed = root / "installed"
        deb = root / "webkit.deb"
        result = run_script(product, deb, "--rootless", bin_dir, root / "ldid.log")
        if result.returncode != 0:
            failures.append(f"{label}: the package build failed\n{result.stdout}{result.stderr}")
            return
        control = root / "control"
        subprocess.run(["dpkg-deb", "-e", deb, control], check=True, timeout=10)
        # The run below cannot observe the export on its own: the shims resolve through
        # shutil.which to the real tools, and bin_dir is on PATH, so the hook would succeed even
        # with no export at all.  Reading the shipped control scripts is what pins it, and it is a
        # different regression from the GNU-only flags: this one is "the jailbreak PATH is never
        # named", which is what a device hits first.
        expected_export = ('export PATH="/var/jb/usr/bin:/var/jb/usr/sbin:/var/jb/bin:'
                           '/var/jb/sbin:${PATH:-}"')
        for name in ("postinst", "prerm"):
            shipped = (control / name).read_text().splitlines()
            if expected_export not in shipped:
                failures.append(f"{label}: {name} does not export the jailbreak PATH; it reads "
                                f"{shipped[:6]!r}")
                return
        unpack(deb, installed)
        override = installed / "var/jb/Library/WebKitOverride"
        marker = installed / "var/jb/Library/WebKitOverride.deb-owner"
        # dpkg's PATH exactly: the shims, then the host's own /usr/bin:/bin.  The host tools the
        # hook needs and does not shadow (sh, python3, head, readlink, dirname) are here, and $HOME
        # is not on it, which is the shape a device run has.
        environment = {"PATH": f"{bin_dir}:/usr/bin:/bin", "DPKG_ROOT": str(installed),
                       "DPKG_MAINTSCRIPT_PACKAGE": "net.sunoaki.webkit-override"}
        hook = BuildRun.run(["sh", str(control / "postinst"), "configure"], env=environment)
        if hook.returncode != 0:
            failures.append(f"{label}: configure exited {hook.returncode}\n"
                            f"{hook.stdout}{hook.stderr}")
            return
        if not override.is_dir():
            failures.append(f"{label}: configure created no override directory\n{hook.stdout}")
            return
        if not marker.is_file():
            failures.append(f"{label}: configure wrote no ownership record\n{hook.stdout}")
            return
        record = marker.read_text().splitlines()
        if record[:2] != ["net.sunoaki.webkit-override", str(override)] or not re.fullmatch(
                r"\d+:\d+", record[2] if len(record) > 2 else ""):
            failures.append(f"{label}: the ownership record reads {record!r}")
            return
        removal = BuildRun.run(["sh", str(control / "prerm"), "remove"], env=environment)
        if removal.returncode != 0 or override.exists() or marker.exists():
            failures.append(f"{label}: prerm exited {removal.returncode} and left "
                            f"override={override.exists()} marker={marker.exists()}\n"
                            f"{removal.stdout}{removal.stderr}")
            return
    print(f"PASS {label}")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def utc_stamp(epoch: int) -> str:
    """The YYYYMMDDHHMMSS rendering the script's epoch_stamp produces, in UTC."""
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y%m%d%H%M%S")


def control_field(deb: Path, field: str) -> str:
    """One control field of a built package, as dpkg-deb reads it back."""
    return checked_output(["dpkg-deb", "-f", str(deb), field], timeout=10).strip()


def write_version_xcconfig(product: Path, version: tuple[str, str, str] = ("620", "2", "4")) -> Path:
    """Write the Version.xcconfig the script probes, beside the product's build directory.

    --product points SOURCE_DIR at the directory two levels above the product, so that is where the
    script looks for Configurations/Version.xcconfig.  Without it the run falls back to 0.0.1, which
    would let the case pass while the real composition went untested.
    """
    configurations = product.parent.parent / "Configurations"
    configurations.mkdir(parents=True, exist_ok=True)
    major, minor, tiny = version
    path = configurations / "Version.xcconfig"
    path.write_text(f"MAJOR_VERSION = {major};\nMINOR_VERSION = {minor};\nTINY_VERSION = {tiny};\n",
                    encoding="utf-8")
    return path


def run_auto_version(product: Path, output: Path, bin_dir: Path, epoch: int | None) -> BuildRun:
    """Build with no --version, so the script auto-detects it, at the epoch the caller names.

    run_reproducible pins --version, which is exactly what hides the defect these cases are about.
    This entry point leaves it off and lets the script compose the version itself.
    """
    environment = dict(os.environ)
    environment.pop("SOURCE_DATE_EPOCH", None)
    if epoch is not None:
        environment["SOURCE_DATE_EPOCH"] = str(epoch)
    environment["PATH"] = f"{bin_dir}:{environment['PATH']}"
    return BuildRun.run(["zsh", str(SCRIPT), "--product", str(product), "--output", str(output),
                         "--rootless"], env=environment, timeout=180)


def case_version_follows_the_epoch() -> None:
    """With no --version and no epoch, two builds must agree on one Version and one sha256.

    This is the production shape: .github/workflows/build-webkit.yml's "Package rootless deb" step
    passes neither --version nor SOURCE_DATE_EPOCH, so the suffix used to come from
    `date +%Y%m%d%H%M%S` and two runs a couple of seconds apart wrote two control files.  The tower
    measured that pair at epoch 1600000000 as differing only in Version.  The suffix now renders the
    resolved epoch, which without the variable is the checkout's HEAD commit time, so the Version is
    a function of the tree rather than of when the run started.
    """
    label = "with no --version two builds share one Version and one sha256"
    epoch = commit_time()
    if epoch is None:
        failures.append(f"{label}: {REPO} has no git commit time to default to")
        return
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        product = build_product(root)
        write_version_xcconfig(product)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        built: list[Path | None] = []
        details: list[str] = []
        for name in ("first", "second"):
            output = root / name
            output.mkdir()
            package = output / "webkit.deb"
            result = run_auto_version(product, package, bin_dir, None)
            details.append(result.detail())
            built.append(package if result.returncode == 0 and package.is_file() else None)
        if any(package is None for package in built):
            failures.append(f"{label}: a build exited non-zero or wrote no package:\n"
                            + "\n".join(details))
            return
        one, two = built[0], built[1]
        expected = f"620.2.4-{utc_stamp(epoch)}"
        problems = []
        versions = []
        for name, package in (("first", one), ("second", two)):
            version = control_field(package, "Version")
            versions.append(version)
            if version != expected:
                problems.append(f"the {name} Version is {version!r}, expected {expected!r}")
        if not re.fullmatch(r"\d+\.\d+\.\d+-\d{14}", versions[0] if versions else ""):
            problems.append(f"the Version {versions[0] if versions else ''!r} does not carry a "
                            f"14-digit suffix after a hyphen")
        if sha256(one) != sha256(two):
            problems.append(f"sha256 differs: {sha256(one)} and {sha256(two)}")
        if not problems:
            print(f"PASS {label}")
            return
        failures.append(f"{label}: " + "; ".join(problems))


def case_version_differs_per_epoch() -> None:
    """Two different epochs must give two different Versions, the later one sorting higher.

    Sharing a Version is only safe because the suffix is the epoch: a caller that needs a rebuild the
    device will accept as an upgrade raises SOURCE_DATE_EPOCH, and this case requires that to move
    the Version.  The comparison is lexicographic on the fixed-width stamp, which matches the order
    dpkg reads for a one-syllable revision.  A variable-width stamp would break that: the lengths
    differ, so two stamps of different width cannot be compared as strings at all, which is why the
    width is part of the requirement rather than a formatting detail.
    """
    label = "two epochs give two Versions, and the later one sorts higher"
    later = FIXED_EPOCH + 86400
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        product = build_product(root)
        write_version_xcconfig(product)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        versions: list[str] = []
        for name, epoch in (("earlier", FIXED_EPOCH), ("later", later)):
            output = root / name
            output.mkdir()
            package = output / "webkit.deb"
            result = run_auto_version(product, package, bin_dir, epoch)
            if result.returncode != 0 or not package.is_file():
                failures.append(f"{label}: the {name} build exited non-zero or wrote no package:\n"
                                f"{result.detail()}")
                return
            versions.append(control_field(package, "Version"))
        earlier_version, later_version = versions
        problems = []
        if earlier_version == later_version:
            problems.append(f"both epochs give the Version {earlier_version!r}")
        if earlier_version != f"620.2.4-{utc_stamp(FIXED_EPOCH)}":
            problems.append(f"the earlier Version is {earlier_version!r}, expected "
                            f"620.2.4-{utc_stamp(FIXED_EPOCH)}")
        if later_version != f"620.2.4-{utc_stamp(later)}":
            problems.append(f"the later Version is {later_version!r}, expected "
                            f"620.2.4-{utc_stamp(later)}")
        if not later_version > earlier_version:
            problems.append(f"{later_version!r} does not sort above {earlier_version!r}, so dpkg "
                            f"would read the rebuild as a downgrade")
        if not problems:
            print(f"PASS {label}")
            return
        failures.append(f"{label}: " + "; ".join(problems))


def case_explicit_version_is_untouched() -> None:
    """An explicit --version must reach the control file exactly, with no suffix added.

    The epoch block now runs above the version block so the suffix can read it, which puts the suffix
    assignment inside a branch that --version skips.  This case pins that boundary: the same build
    that appends a stamp when the version is detected must leave a stated one alone, because the
    caller passing --version is the one that needs a version it chose.
    """
    label = "an explicit --version reaches the control file with no suffix"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        product = build_product(root)
        write_version_xcconfig(product)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        output = root / "explicit"
        output.mkdir()
        package = output / "webkit.deb"
        result = BuildRun.run(["zsh", str(SCRIPT), "--product", str(product), "--output",
                               str(package), "--rootless", "--version", "620.2.4-rc1"],
                              env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}",
                                   "SOURCE_DATE_EPOCH": str(FIXED_EPOCH)}, timeout=180)
        if result.returncode != 0 or not package.is_file():
            failures.append(f"{label}: the build exited non-zero or wrote no package:\n"
                            f"{result.detail()}")
            return
        version = control_field(package, "Version")
        if version == "620.2.4-rc1":
            print(f"PASS {label}")
            return
        failures.append(f"{label}: the control file carries Version {version!r}, expected "
                        f"'620.2.4-rc1'")


def ar_members(deb: Path) -> dict[str, bytes]:
    """Split a deb's ar container into name -> member bytes, skipping the even-byte padding."""
    data = deb.read_bytes()
    if not data.startswith(b"!<arch>\n"):
        raise ValueError(f"{deb} does not start with the ar magic")
    members: dict[str, bytes] = {}
    offset = len(b"!<arch>\n")
    while offset + 60 <= len(data):
        header = data[offset:offset + 60]
        name = header[:16].decode("ascii").rstrip()
        size = int(header[48:58].decode("ascii").strip())
        members[name] = data[offset + 60:offset + 60 + size]
        offset += 60 + size + (size % 2)
    return members


def tar_entries(deb: Path, member: str) -> list[tuple[str, int, int, bytes]]:
    """Every (name, mode, mtime, type) in one of the package's two tar members."""
    with tarfile.open(fileobj=io.BytesIO(ar_members(deb)[member]), mode="r:gz") as archive:
        return [(entry.name, entry.mode, entry.mtime, entry.type)
                for entry in archive.getmembers()]


def run_reproducible(product: Path, output: Path, bin_dir: Path, epoch: int | None,
                     umask: int | None = None) -> BuildRun:
    """Build with SOURCE_DATE_EPOCH set to epoch, or dropped from the environment entirely.

    The version is pinned so that these builds answer one question only: whether the staged tree and
    the archive it lands in are byte-identical.  Leaving it to the auto-detection would make each
    case also a test of the Version, and a Version difference would be reported as an artifact
    difference.  `case_version_follows_the_epoch` covers the auto-detected Version with the pin
    removed.  The umask is applied by a shell around the build: it is a shell builtin with no
    environment form.

    This is a separate entry point from run_script because the other cases run through that one
    with whatever environment the suite was started in, and this one has to control the epoch and
    the umask of each build.
    """
    environment = dict(os.environ)
    environment.pop("SOURCE_DATE_EPOCH", None)
    if epoch is not None:
        environment["SOURCE_DATE_EPOCH"] = str(epoch)
    environment["PATH"] = f"{bin_dir}:{environment['PATH']}"
    command = ["zsh", str(SCRIPT), "--product", str(product), "--output", str(output),
               "--rootless", "--version", "0.0.0-test"]
    if umask is not None:
        command = ["bash", "-c", f'umask {umask:03o}; exec "$@"', "bash", *command]
    return BuildRun.run(command, env=environment, timeout=180)


def build_reproducible(product: Path, bin_dir: Path, root: Path, name: str, epoch: int | None,
                       umask: int | None = None) -> tuple[Path | None, str]:
    """Build one package from the caller's product tree into root/name.

    The product tree is the caller's so that two runs pack the same input, which is what the case
    is about: rebuilding it per call would make the comparison say nothing.
    """
    output = root / name
    output.mkdir()
    package_path = output / "webkit.deb"
    result = run_reproducible(product, package_path, bin_dir, epoch, umask)
    detail = result.detail()
    if result.returncode != 0 or not package_path.is_file():
        return None, detail
    return package_path, detail


def case_fixed_epoch() -> None:
    """Two builds of one tree at a fixed epoch must be one artifact."""
    label = "two builds at a fixed epoch are byte-identical"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        product = build_product(root)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        one, one_detail = build_reproducible(product, bin_dir, root, "first", FIXED_EPOCH)
        two, two_detail = build_reproducible(product, bin_dir, root, "second", FIXED_EPOCH)
        if one is None or two is None:
            failures.append(f"{label}: a build exited non-zero or wrote no package:\n"
                            f"first:\n{one_detail}\nsecond:\n{two_detail}")
            return
        problems = []
        if one.stat().st_size != two.stat().st_size:
            problems.append(f"sizes differ: {one.stat().st_size} and {two.stat().st_size}")
        if sha256(one) != sha256(two):
            problems.append(f"sha256 differs: {sha256(one)} and {sha256(two)}")
        # The mtime is the field that leaked, so name it directly rather than only through the
        # package digest: a run that pinned every other field would still show up here.
        unexpected = sorted({mtime for _, _, mtime, _ in tar_entries(two, "data.tar.gz")
                             if mtime != FIXED_EPOCH})
        if unexpected:
            problems.append(f"data.tar entries carry {unexpected} instead of {FIXED_EPOCH}")
        if not problems:
            print(f"PASS {label}")
            return
        failures.append(f"{label}: " + "; ".join(problems))


def case_unset_epoch() -> None:
    """With SOURCE_DATE_EPOCH unset two builds must still agree, on the commit time.

    This is the shape the defect was measured in: nothing in the caller's environment, two runs a
    couple of seconds apart.  The entry time is the checkout's HEAD commit time, so the headers are
    required to carry that value and not the clock.
    """
    label = "two builds with SOURCE_DATE_EPOCH unset are byte-identical"
    expected = commit_time()
    if expected is None:
        failures.append(f"{label}: {REPO} has no git commit time to default to")
        return
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        product = build_product(root)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        one, one_detail = build_reproducible(product, bin_dir, root, "first", None)
        two, two_detail = build_reproducible(product, bin_dir, root, "second", None)
        if one is None or two is None:
            failures.append(f"{label}: a build exited non-zero or wrote no package:\n"
                            f"first:\n{one_detail}\nsecond:\n{two_detail}")
            return
        problems = []
        if sha256(one) != sha256(two):
            problems.append(f"sha256 differs: {sha256(one)} and {sha256(two)}")
        unexpected = sorted({mtime for _, _, mtime, _ in tar_entries(two, "data.tar.gz")
                             if mtime != expected})
        if unexpected:
            problems.append(f"data.tar entries carry {unexpected} instead of the commit time "
                            f"{expected}")
        if not problems:
            print(f"PASS {label}")
            return
        failures.append(f"{label}: " + "; ".join(problems))


def case_umask() -> None:
    """One prepared tree under three umasks must pack one artifact.

    The staging tree is made by `mktemp -d` and filled by `ditto`, so it inherits the run's umask.
    A directory or a symbolic link whose mode is left to that umask lands in the tar header, and
    the package differs per umask.  Product mode resolves every link in STEP 2, so this case
    measures the directory entries; `case_payload_umask` is the one that carries a link.
    """
    label = "builds under umask 022, 077 and 002 give one sha256"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        product = build_product(root)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        built: dict[int, Path] = {}
        for umask in UMASKS:
            package, detail = build_reproducible(product, bin_dir, root, f"umask-{umask:03o}",
                                                 FIXED_EPOCH, umask)
            if package is None:
                failures.append(f"{label}: the umask {umask:03o} build exited non-zero or wrote no "
                                f"package:\n{detail}")
                return
            built[umask] = package
        reference = built[UMASKS[0]]
        problems = []
        for umask, package in built.items():
            if package.stat().st_size != reference.stat().st_size:
                problems.append(f"umask {umask:03o} gives {package.stat().st_size} bytes, "
                                f"umask {UMASKS[0]:03o} gives {reference.stat().st_size}")
            if sha256(package) != sha256(reference):
                problems.append(f"umask {umask:03o} gives {sha256(package)}, "
                                f"umask {UMASKS[0]:03o} gives {sha256(reference)}")
        if not problems:
            print(f"PASS {label}")
            return
        failures.append(f"{label}: " + "; ".join(problems))


def payload_tree(root: Path) -> Path:
    """A complete --payload tree: the seven images plus the six override links.

    The links are what the product pipeline never ships — STEP 2 resolves every link in that
    pipeline — and they are shaped like the ones the installed override holds: relative targets,
    five of them naming frameworks this payload carries, and one naming a framework the device has
    and this host does not.
    """
    source = root / "installed"
    for relative, identity, dependencies in PAYLOAD_IMAGES:
        path = source / "var/jb" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(build_signed_macho(identity, dependencies))
    framework_links = source / "var/jb/Library/WebKitOverride"
    framework_links.mkdir(parents=True)
    for name in ("JavaScriptCore", "WebCore", "WebGPU", "WebKit", "WebKitLegacy"):
        (framework_links / f"{name}.framework").symlink_to(
            f"../../Frameworks/{name}.framework")
    # A link whose target is not in this payload.  The chmod without -h exits non-zero on it, and
    # the stamp's follow_symlinks=False is what keeps os.utime from rewriting the target instead.
    (framework_links / "DeviceOnly.framework").symlink_to("../../Frameworks/DeviceOnly.framework")
    return source


def run_payload_reproducible(root: Path, source: Path, name: str, umask: int | None,
                             epoch: int | None = FIXED_EPOCH) -> tuple[Path | None, str]:
    """Build one --payload package into root/name, with the epoch and umask the caller names."""
    output = root / name
    output.mkdir()
    manifest = write_manifest(root, [f"/var/jb/{relative}" for relative, _, _ in PAYLOAD_IMAGES])
    package = output / "payload.deb"
    environment = dict(os.environ)
    environment.pop("SOURCE_DATE_EPOCH", None)
    if epoch is not None:
        environment["SOURCE_DATE_EPOCH"] = str(epoch)
    command = ["zsh", str(SCRIPT), "--payload", str(source), "--rootless",
               "--version", "0.0.0-test", "--expect-manifest", str(manifest),
               "--output", str(package)]
    if umask is not None:
        command = ["bash", "-c", f'umask {umask:03o}; exec "$@"', "bash", *command]
    result = BuildRun.run(command, env=environment, timeout=180)
    if result.returncode != 0 or not package.is_file():
        return None, result.detail()
    return package, result.detail()


def case_payload_umask() -> None:
    """A payload holding symbolic links must pack one artifact under any umask.

    `-type f` and `-type d` match neither a link's own mode nor its mtime, so a link's entry used to
    carry both straight out of the staging tree — the mode from the run's umask and the mtime from
    the input tree.  The `chmod -h` and the python3 stamp with follow_symlinks=False are what close
    that.  The leading `-h` on the chmod is load-bearing: five links name frameworks this payload
    carries, and DeviceOnly.framework names one it does not, which is the shape a device-only
    framework has on a build host, so a chmod without -h exits non-zero there and `find -exec` fails
    the step.  `case_reproducibility_structure` is what pins the stamp's own no-dereference flag.
    """
    label = "a payload with symbolic links packs one package under umask 022, 077 and 002"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        source = payload_tree(root)
        built: dict[int, Path] = {}
        for umask in UMASKS:
            package, detail = run_payload_reproducible(root, source, f"umask-{umask:03o}", umask)
            if package is None:
                failures.append(f"{label}: the umask {umask:03o} build exited non-zero or wrote no "
                                f"package:\n{detail}")
                return
            built[umask] = package
        reference = built[UMASKS[0]]
        problems = []
        for umask, package in built.items():
            if sha256(package) != sha256(reference):
                problems.append(f"umask {umask:03o} gives sha256 {sha256(package)}, "
                                f"umask {UMASKS[0]:03o} gives {sha256(reference)}")
        # Read the link entries back: the digest above could agree while the links carry a mode
        # the pipeline never set, which is what a run that stamped only regular files would show.
        entries = tar_entries(reference, "data.tar.gz")
        links = [entry for entry in entries if entry[3] == tarfile.SYMTYPE]
        if len(links) != 6:
            problems.append(f"the package carries {len(links)} symlink entries, expected 6")
        for name, mode, mtime, _ in links:
            if mode != 0o777:
                problems.append(f"{name} has mode {oct(mode)}, expected 0o777")
            if mtime != FIXED_EPOCH:
                problems.append(f"{name} has mtime {mtime}, expected {FIXED_EPOCH}")
        if not problems:
            print(f"PASS {label}")
            return
        failures.append(f"{label}: " + "; ".join(problems))


def case_epoch_is_validated() -> None:
    """A value that is not a whole number of seconds must stop the run by name.

    dpkg-deb would take such a string and the package would carry whatever the tool made of it, so
    the check is what turns a silent wrong artifact into a named error.  The case runs the default
    mode, so nothing but the environment carries the bad value.
    """
    label = "a SOURCE_DATE_EPOCH that is not digits stops the build and names the value"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        product = build_product(root)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        write_shims(bin_dir)
        package = root / "webkit.deb"
        environment = dict(os.environ)
        environment["SOURCE_DATE_EPOCH"] = "2020-09-13"
        environment["PATH"] = f"{bin_dir}:{environment['PATH']}"
        result = BuildRun.run(
            ["zsh", str(SCRIPT), "--product", str(product), "--output", str(package), "--rootless"],
            env=environment, timeout=60)
        combined = result.stdout + result.stderr
        problems = []
        if result.returncode == 0:
            problems.append("exit 0")
        if "2020-09-13" not in combined:
            problems.append(f"the failure does not name the value; it reads {combined!r}")
        if package.exists():
            problems.append("a package was written anyway")
        if not problems:
            print(f"PASS {label}")
            return
        failures.append(f"{label}: " + "; ".join(problems))


BSD_TOUCH_SHIM = r'''#!/bin/sh
# macOS /usr/bin/touch reads -d as ISO 8601 only and exits 1 on an @-epoch, with this message.
# Record the rejected argument and then reproduce that, and forward every other call to the host
# touch so the build keeps working: the suite reads the record to prove the run never asked for
# an @-spelling, and calls this file directly to prove it still refuses one.
for argument in "$@"; do
  case $argument in
    @*|-d@*|-t@*)
      printf 'touch %%s\n' "$argument" >> "%(marker)s"
      printf 'touch: %%s: out of range or illegal time specification\n' "$argument" >&2
      exit 1
      ;;
  esac
done
exec "%(real_touch)s" "$@"
'''


def case_bsd_touch_shim() -> None:
    """The packaging run must never hand touch an @-epoch, which macOS rejects.

    The regression this pins: staging used `find -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +`,
    which is the GNU spelling. macOS /usr/bin/touch exits 1 on it, and the only caller of the
    script is the macOS "Package rootless deb" step, so the run failed there while passing on
    Linux. The stamp is now a python3 heredoc, and this case puts a touch first on PATH that
    refuses an @-spelling the way macOS does, so reintroducing that call fails the build here
    instead of on the runner.

    The shim build has to agree byte for byte with a baseline taken in the same process at the same
    epoch, because a comparison against a constant would fail on macOS for the gzip header alone.
    Both halves of the shim are checked: the run leaves the rejection record empty, and a direct
    call with the old argument list still exits non-zero with the BSD message. Without the second
    half an empty record would only mean the shim never matched.
    """
    label = "a macos touch that refuses @-epochs leaves the package unchanged and is never asked"
    real_touch = shutil.which("touch")
    if real_touch is None:
        print(f"SKIP {label} (no touch on PATH to write a shim around)")
        return
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        product = build_product(root)
        plain = root / "plain-bin"
        plain.mkdir()
        write_shims(plain)
        shim = root / "shim-bin"
        shim.mkdir()
        write_shims(shim)
        marker = root / "touch-rejected"
        touch_shim = shim / "touch"
        touch_shim.write_text(BSD_TOUCH_SHIM % {"real_touch": real_touch, "marker": marker},
                              encoding="utf-8")
        touch_shim.chmod(0o755)

        observed, observed_detail = build_reproducible(product, plain, root, "observed", FIXED_EPOCH)
        shimmed, shimmed_detail = build_reproducible(product, shim, root, "shimmed", FIXED_EPOCH)
        if observed is None or shimmed is None:
            failures.append(f"{label}: a build exited non-zero or wrote no package:\n"
                            f"baseline:\n{observed_detail}\nshimmed:\n{shimmed_detail}")
            return
        problems = []
        if sha256(shimmed) != sha256(observed):
            problems.append(f"the shim build has sha256 {sha256(shimmed)}, the baseline "
                            f"{sha256(observed)}")
        if shimmed.stat().st_size != observed.stat().st_size:
            problems.append(f"the shim build is {shimmed.stat().st_size} bytes, the baseline "
                            f"{observed.stat().st_size}")
        rejected = marker.read_text(encoding="utf-8").split() if marker.exists() else []
        if rejected:
            problems.append(f"the run handed touch {rejected}, which macOS rejects")
        if not problems:
            print(f"PASS {label}")
        else:
            failures.append(f"{label}: " + "; ".join(problems))

        # The old argument list, verbatim: find -exec touch -h -d "@<epoch>" {} +.
        rejection_label = "the touch shim refuses the GNU @-epoch spelling as macOS does"
        used = BuildRun.run([str(touch_shim), "-h", "-d", f"@{FIXED_EPOCH}", str(root)])
        if used.returncode != 0 and "out of range or illegal time specification" in used.stderr:
            print(f"PASS {rejection_label}")
            return
        failures.append(f"{rejection_label}: exit {used.returncode}, stderr {used.stderr!r}")


def case_reproducibility_structure() -> None:
    """The script has to resolve the epoch and normalise the links and mtimes, in that order.

    A behavioural case can pass while one of the three steps is missing: the stamp alone would hide
    a dropped link chmod on this host, where lstat reports 0777 for every link whatever its mode.
    Reading the statements is what pins that they are all there, that the chmod carries `-h` and the
    stamp carries `follow_symlinks=False`, and that they run before dpkg-deb rather than after it.
    The portability check on `touch` sits here too, because whether the stamp is python3 is a
    property of the text rather than of any package this host can produce.
    """
    label = "the script fixes the epoch, the link modes and every mtime before dpkg-deb"
    text = SCRIPT.read_text(encoding="utf-8")
    lines = text.splitlines()
    problems = []

    build_at = [index for index, line in enumerate(lines)
                if re.match(r"^\s*COPYFILE_DISABLE=1 dpkg-deb\s+--build\b", line)]
    export_at = [index for index, line in enumerate(lines)
                 if re.match(r"^\s*export\s+SOURCE_DATE_EPOCH\s*$", line)]
    link_at = [index for index, line in enumerate(lines)
               if re.match(r'^\s*find\s+"\$\{DEB_ROOT\}"\s+-type\s+l\s+-exec\s+chmod\s+-h\s+0777\s',
                           line)]
    # The stamp is a python3 heredoc, so it is anchored on the interpreter call that opens it.
    stamp_at = [index for index, line in enumerate(lines)
                if re.match(r'^\s*python3\s+-\s+"\$\{DEB_ROOT\}"\s+"\$\{SOURCE_DATE_EPOCH\}"\s*<<',
                            line)]
    dir_at = [index for index, line in enumerate(lines)
              if re.match(r'^\s*find\s+"\$\{DEB_ROOT\}"\s+-type\s+d\s+-exec\s+chmod\s+0755\s', line)]

    for name, found in (("dpkg-deb --build", build_at),
                        ("`export SOURCE_DATE_EPOCH`", export_at),
                        ("`find \"${DEB_ROOT}\" -type l -exec chmod -h 0777`", link_at),
                        ("the python3 stamp of ${DEB_ROOT}", stamp_at),
                        ("`find \"${DEB_ROOT}\" -type d -exec chmod 0755`", dir_at)):
        if len(found) != 1:
            problems.append(f"expected one {name}, found {len(found)}")
    if problems:
        failures.append(f"{label}: " + "; ".join(problems))
        return

    build, export, link, stamp, directory = build_at[0], export_at[0], link_at[0], stamp_at[0], dir_at[0]
    if export > build:
        problems.append("the export sits after the dpkg-deb call")
    if link > build:
        problems.append("the link-mode find sits after the dpkg-deb call")
    if stamp > build:
        problems.append("the mtime stamp sits after the dpkg-deb call")
    if link < export:
        problems.append("the link-mode find runs before the epoch is resolved")
    if stamp < link:
        problems.append("the mtime stamp runs before the link modes are fixed")
    if directory > link:
        problems.append("the link-mode find sits above the directory-mode find")

    # The whole block, from the interpreter call to the heredoc's closing marker.
    block = lines[stamp:stamp + 20]
    joined = "\n".join(block)
    if "follow_symlinks=False" not in joined:
        problems.append("the stamp does not pass follow_symlinks=False, so it would rewrite each "
                        "dangling link's target instead of the link")
    if "os.utime(" not in joined:
        problems.append("the stamp does not call os.utime")
    # GNU-only spellings must not come back: macOS touch rejects `-d @<epoch>` and the only
    # caller of this script runs on macOS without coreutils.  Any `touch` reintroduces that.
    touch_calls = [line for line in lines
                   if re.search(r"(?<![\w-])touch\s", line) and not line.lstrip().startswith("#")]
    if touch_calls:
        problems.append(f"the script still invokes touch, which is not portable: {touch_calls[:3]}")
    if 'git -C "${ROOT_DIR}" log -1 --format=%ct' not in text:
        problems.append("the default epoch is not taken from the checkout's commit time")
    if "SOURCE_DATE_EPOCH_FALLBACK=" not in text:
        problems.append("there is no constant fallback for a tree that is not a git checkout")
    if not problems:
        print(f"PASS {label}")
        return
    failures.append(f"{label}: " + "; ".join(problems))


def case_version_suffix_is_derived_from_the_epoch() -> None:
    """The auto-detected version suffix has to come from the epoch, not from the clock.

    The reproducibility cases pin the artifact, and a behavioural case cannot pin this one: the
    production call site passes neither --version nor SOURCE_DATE_EPOCH, so the suffix it writes
    used to be the wall clock and the two builds it makes differ in control.tar.gz while every
    data.tar entry agrees.  That is invisible in a suite whose reproducibility cases pin --version,
    so the text is read here.  The assignment has to call the UTC stamp helper, the helper has to
    format with python3 rather than a `date` spelling that is GNU-only or BSD-only, and the helper
    has to be defined above the assignment: zsh resolves a function when it is called, so a helper
    that drifted below the version block stops the run at the assignment.  Every packaging case would
    then fail on that crash rather than on the property, which is why the position is required here.
    """
    label = "the auto-detected version suffix is derived from the resolved epoch"
    text = SCRIPT.read_text(encoding="utf-8")
    lines = text.splitlines()
    problems = []

    suffix_at = [index for index, line in enumerate(lines)
                 if re.match(r'^\s*PACKAGE_VERSION="\$\{PACKAGE_VERSION\}-', line)]
    stamp_at = [index for index, line in enumerate(lines)
                if re.match(r'^\s*epoch_stamp\(\)\s*\{', line)]
    export_at = [index for index, line in enumerate(lines)
                 if re.match(r"^\s*export\s+SOURCE_DATE_EPOCH\s*$", line)]
    version_block = [index for index, line in enumerate(lines)
                     if re.match(r"^# ── auto-detect version", line)]
    for name, found in (("the version suffix assignment", suffix_at),
                        ("the epoch_stamp helper", stamp_at),
                        ("`export SOURCE_DATE_EPOCH`", export_at),
                        ("the version block banner", version_block)):
        if len(found) != 1:
            problems.append(f"expected one {name}, found {len(found)}")
    if problems:
        failures.append(f"{label}: " + "; ".join(problems))
        return

    suffix_line = lines[suffix_at[0]]
    if "epoch_stamp" not in suffix_line or "${SOURCE_DATE_EPOCH}" not in suffix_line:
        problems.append(f"the version suffix does not read the resolved epoch: {suffix_line!r}")
    # A wall clock in this assignment is the defect itself, and `date +%Y%m%d%H%M%S` is the
    # spelling it used.  Any `date` invocation on the line is refused, not only that one.
    if re.search(r"(?<![\w-])date\s", suffix_line):
        problems.append(f"the version suffix still invokes date: {suffix_line!r}")
    if not export_at[0] < stamp_at[0] < version_block[0] < suffix_at[0]:
        problems.append("the epoch is not resolved, exported and rendered above the version "
                        f"suffix (export at line {export_at[0] + 1}, epoch_stamp helper at "
                        f"{stamp_at[0] + 1}, version block at {version_block[0] + 1}, suffix at "
                        f"{suffix_at[0] + 1})")
    # The helper's portability: the shape that works on both hosts is python3, and the two `date`
    # spellings are the ones that do not.  `date -u -r @<epoch>` is BSD-only and `date -u -d
    # @<epoch>` is GNU-only, so either one on the helper's own lines is the mix this refuses.
    helper_start = stamp_at[0]
    helper_end = next((index for index in range(helper_start + 1, len(lines))
                       if lines[index].rstrip() == "}" or lines[index].startswith("}")), None)
    if helper_end is None:
        problems.append("the epoch_stamp helper has no closing brace")
    else:
        helper = "\n".join(lines[helper_start:helper_end + 1])
        if "python3" not in helper:
            problems.append("the epoch_stamp helper does not format through python3")
        if "timezone.utc" not in helper:
            problems.append("the epoch_stamp helper does not format in UTC, so the macOS runner "
                            "and the Debian container would disagree")
    if not problems:
        print(f"PASS {label}")
        return
    failures.append(f"{label}: " + "; ".join(problems))


def commit_time() -> int | None:
    """The checkout's HEAD commit time, read the way the script reads it."""
    result = BuildRun.run(["git", "-C", str(REPO), "log", "-1", "--format=%ct"])
    if result.returncode != 0:
        return None
    stamp = result.stdout.strip()
    return int(stamp) if stamp.isdigit() else None


def report_failures() -> None:
    """Print the collected failures in the one shape every exit path uses."""
    print(f"\n{len(failures)} failure(s):", file=sys.stderr)
    for failure in failures:
        print(f"- {failure}", file=sys.stderr)


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--sign":
        # The signer stand-ins call back into this module so the fixtures carry seals the packaging
        # script's post-condition can actually read.  ldid's shape is `ldid -S[-e entitlements]
        # file`; rcodesign's is `rcodesign sign [--entitlements-xml-file e] in out`, so the last
        # argument that is not a flag is the file to sign in both.
        arguments = [argument for argument in sys.argv[2:] if not argument.startswith("-")]
        if not arguments:
            return 2
        sign_fixture(Path(arguments[-1]))
        return 0

    missing = [tool for tool in ("zsh", "dpkg-deb", "file") if shutil.which(tool) is None]
    if missing:
        print(f"missing required tool(s): {', '.join(missing)}", file=sys.stderr)
        return 1

    # The epoch_stamp helper is called before any other work, so a helper that drifted below the
    # assignment stops every later packaging case at `command not found`.  This case reads the text
    # and runs first, and its failure is printed at once: a later case dies on that crash with a
    # traceback, which would otherwise be the only thing a reader sees for a misplacement the text
    # has already named.  The run then continues, so the cases below still report their own answers;
    # the flag keeps this failure in the exit code after the list is emptied.
    case_version_suffix_is_derived_from_the_epoch()
    structural_failed = bool(failures)
    if structural_failed:
        report_failures()
        failures.clear()

    case_device_contract()
    case_override_lifecycle()
    case_maintainer_scripts_survive_a_device_path()
    case_shipped_layout("a rootless package ships the overlay inside WebKit.framework",
                        "--rootless", "var/jb")
    case_shipped_layout("a rootful package ships the overlay inside WebKit.framework",
                        "", "")
    case_broken_payload(
        "a payload that leaves the overlay as a symlink fails",
        f'''for argument in "$@"; do
  case "$argument" in
    */{OVERLAY_REL}) ln -sf ../../{OVERLAY} "$argument"; exit 0;;
  esac
done
exec {CP} "$@"''',
        f"Payload has {OVERLAY_REL} as a symlink",
    )
    case_broken_payload(
        "a payload that drops the overlay fails",
        f'''for argument in "$@"; do case "$argument" in */{OVERLAY_REL}) exit 0;; esac; done
exec {CP} "$@"''',
        f"Payload is missing {OVERLAY_REL}",
    )
    case_absent_overlay()
    case_stray_top_level_copy()
    case_no_system_dependencies()
    case_debug_marker_missing()
    case_filetype_check()
    case_unparseable_image()
    case_missing_table_destination()
    case_nonstandard_lc_str()
    case_corrupted_name_is_rejected()
    case_rewrite_already_rpath_linked()
    case_rewrite_rejects_malformed_name()
    case_rewrite_already_rpath_linked(LC_LOAD_UPWARD_DYLIB)
    case_rewrite_rejects_malformed_name(LC_LOAD_UPWARD_DYLIB)
    case_rpath_symlink_containment()
    case_rpath_intermediate_directory("missing-dir", traversable=False)
    case_rpath_intermediate_directory("WebKit.framework", traversable=True)
    case_header_pad_atomicity()
    case_truncated_image()
    case_payload_mode()
    case_payload_mode_wrong_root()
    case_payload_drops_a_listed_file()
    case_payload_needs_version()
    case_payload_needs_a_manifest()
    case_payload_rootful_prefix()
    case_manifest_of_directories_only()
    case_manifest_of_root_only()
    case_manifest_root_line_is_dropped()
    case_webgpu_private_frameworks_spelling()
    case_signer_that_does_nothing()
    case_resign_is_recorded()
    case_rcodesign_path()
    case_rcodesign_writes_no_output()
    case_byte_identical_note()
    case_stale_seal_is_rejected()
    case_non_utf8_name_is_reported()
    case_survey_follows_the_rewrite()
    case_step_banners_are_ordered()
    case_verify_deb_rejects_unrewritten()
    case_verify_deb_accepts_rewritten()
    case_verify_deb_prefix_guard()
    case_tar_replaces_old_output()
    case_reproducibility_structure()
    case_fixed_epoch()
    case_unset_epoch()
    case_version_follows_the_epoch()
    case_version_differs_per_epoch()
    case_explicit_version_is_untouched()
    case_umask()
    case_payload_umask()
    case_epoch_is_validated()
    case_bsd_touch_shim()
    for package_type in ("deb", "tar"):
        case_archive_failure(package_type, "copy")
        case_archive_failure(package_type, "archive")
        case_archive_failure(package_type, "archive", stale=False)

    if failures:
        report_failures()
        return 1
    if structural_failed:
        return 1
    print("\nall cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
