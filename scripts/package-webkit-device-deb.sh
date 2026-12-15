#!/bin/zsh
# ──────────────────────────────────────────────────────────────
# package-webkit-device-deb.sh
#
# Package WebKit device build artifacts into a .deb for
# jailbroken iOS devices.  Installation effect mirrors
# push-webkit-device-artifacts.sh:
#   Frameworks -> /Library/Frameworks  (rootful)
#              -> /var/jb/Library/Frameworks  (rootless)
#   Dylibs    -> /usr/lib              (rootful)
#              -> /var/jb/usr/lib       (rootless)
#
# libWebKitSwift.dylib is the one dylib that stays inside the
# framework bundle: WebKit opens it at runtime through the
# bundle-relative path "Frameworks/libWebKitSwift.dylib".
#
# STEP 5 rewrites the framework load paths and STEP 7 verifies
# them.  A built WebKit links against the system frameworks by
# absolute path, and production dyld answers an absolute path
# from the shared cache without ever looking for a file on disk,
# so a package that keeps those paths never loads its own copies.
# Each rewritten image instead names its dependency
# "@rpath/<Name>.framework/<Name>" and carries the two LC_RPATH
# entries that resolve it inside the install prefix.
# ──────────────────────────────────────────────────────────────
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
SCRIPT_NAME="$(basename "$0")"
REWRITER="${ROOT_DIR}/tools/idevice-webkit/rewrite-payload.py"
SOURCE_DIR="${ROOT_DIR}/WebKit"
PRODUCT_DIR="${SOURCE_DIR}/WebKitBuild/Debug-iphoneos"
PAYLOAD_SOURCE=""
EXPECT_MANIFEST=""
OUTPUT_DEB=""
ARCHIVE_WORK_DIR=""
ROOTLESS=0
ROOTHIDE=0
PACKAGE_ID="com.82flex.custom-webkit"
PACKAGE_NAME="Custom WebKit"
PACKAGE_VERSION=""
PACKAGE_AUTHOR="WebKitPlayground Builder"
VERIFY_DEB=""
PACKAGE_DESCRIPTION="Custom-built WebKit frameworks for iOS device injection."
STEP_INDEX=0
TOTAL_STEPS=0
SIGNER=""

# WebKit opens the Swift overlay through the bundle-relative path
# "Frameworks/libWebKitSwift.dylib", so the file has to sit next to the
# frameworks rather than in usr/lib like the other dylibs.
SWIFT_OVERLAY_NAME="libWebKitSwift.dylib"
SWIFT_OVERLAY_REL="WebKit.framework/Frameworks/${SWIFT_OVERLAY_NAME}"

# ── colours ──────────────────────────────────────────────────
if [[ -t 1 ]]; then
    C_RESET=$'\033[0m'; C_BOLD=$'\033[1m'
    C_CYAN=$'\033[36m'; C_GREEN=$'\033[32m'
    C_YELLOW=$'\033[33m'; C_RED=$'\033[31m'
else
    C_RESET=""; C_BOLD=""
    C_CYAN=""; C_GREEN=""
    C_YELLOW=""; C_RED=""
fi

# ── logging helpers ──────────────────────────────────────────
log_step()    { STEP_INDEX=$((STEP_INDEX + 1)); printf "%s%s[%d/%d]%s %s\n" "${C_BOLD}" "${C_CYAN}" "${STEP_INDEX}" "${TOTAL_STEPS}" "${C_RESET}" "$1"; }
log_info()    { printf "%sInfo:%s %s\n"    "${C_CYAN}"   "${C_RESET}" "$1"; }
log_note()    { printf "%sNote:%s %s\n"    "${C_CYAN}"   "${C_RESET}" "$1"; }
log_warn()    { printf "%sWarning:%s %s\n" "${C_YELLOW}" "${C_RESET}" "$1" >&2; }
log_error()   { printf "%sError:%s %s\n"   "${C_RED}"    "${C_RESET}" "$1" >&2; }
log_success() { printf "%s%s%s\n"          "${C_GREEN}"  "$1" "${C_RESET}"; }

# ── usage ────────────────────────────────────────────────────
usage() {
    cat <<EOF
Usage: ${SCRIPT_NAME} [OPTIONS]

Options:
  --product <dir>         Build product directory (default: WebKit/WebKitBuild/Debug-iphoneos)
  --payload <dir>         Package an already-installed payload tree instead of a build product.
                          <dir> stands for the device's /, so a deb unpacked with
                          "dpkg-deb -x pkg.deb root" passes <root>. The seven images are
                          rewritten in place on a copy of that tree, their CodeDirectory page
                          hashes are recomputed, and the .deb is built from the result. This
                          mode rewrites the tree the ellekit filter loads
                          (/var/jb/Library/Frameworks/WebKit.framework/WebKit), it does not
                          re-sign with ldid, and it does not install anything.
  --expect-manifest <f>   File listing one device absolute path per line, naming every file
                          the new package is required to still carry. --payload mode compares
                          the payload against it and stops if a listed file is absent, because
                          dpkg deletes files an upgraded package no longer lists. Without this
                          option --payload mode reads the list from 'dpkg -L <id>' on the device
                          this machine can query, and stops if it cannot get one.
  --output  <deb-path>    Output .deb file path (auto-generated if omitted)
  --rootless              Target rootless jailbreak (e.g. Dopamine/palera1n rootless)
                          Install prefix becomes /var/jb; Architecture: iphoneos-arm64
  --roothide              Target roothide jailbreak (arm64e devices, e.g. Dopamine roothide)
                          No prefix change; Architecture: iphoneos-arm64e
  --id      <bundle-id>   Debian package identifier  (default: ${PACKAGE_ID})
  --name    <name>        Debian package display name (default: ${PACKAGE_NAME})
  --version <ver>         Debian package version      (default: auto from WebKit Version.xcconfig)
                          Auto-detection appends the resolved SOURCE_DATE_EPOCH as a
                          YYYYMMDDHHMMSS UTC suffix, so one checkout packs one Version.
                          Two builds at one epoch share it, and dpkg then treats the
                          second as the same version rather than an upgrade.
                          Without SOURCE_DATE_EPOCH the epoch is the checkout's commit time,
                          so packing an older ref gives a Version dpkg reads as a downgrade;
                          export a later epoch to publish a rebuild the device reads as newer.
                          Required with --payload: that mode has no Version.xcconfig to read,
                          and a default here once produced a version lower than the installed
                          one, which makes the install a downgrade.
  --author  <author>      Maintainer field            (default: ${PACKAGE_AUTHOR})
  --verify-deb <deb>      Check an already built .deb and exit, building nothing
  -h, --help              Show this help

Notes:
  The minimum firmware version comes from WK_BUILD_DEPLOYMENT_TARGET, then
  IPHONEOS_DEPLOYMENT_TARGET. Without either, the legacy default is 14.0.
  Requires 'ldid' in PATH for ad-hoc signing, or 'rcodesign' when ldid is absent.
  Requires 'dpkg-deb' in PATH (install via: "brew install dpkg").
  Requires 'python3' in PATH: it rewrites the Mach-O load commands and reads
  the code signatures.
  Uses 'rabin2' as a second opinion when it is in PATH.

  Signing is checked against the payload, not assumed.  Every image's signature
  is read after STEP 5's rewrite and again after the signing pass, and the run
  fails when an image would ship with no signature, with a seal that does not
  cover its bytes, or with a seal this pass removed.  The survey has to sit
  after the rewrite: the rewrite moves load commands inside the pages the
  signature hashes, so a check placed before it would go green on an image the
  rewrite then breaks.

  This package is not loadable on its own.  Measured on the device 2026-11-25,
  under `jbctl proc_set_debugged <pid>`, two conditions decided it, and the
  signature shape was not one of them: the loading process has to be authorized,
  and the images have to be opened in dependency order starting at
  JavaScriptCore, because WebCore and WebKit need the WTF symbols it provides.
  Under those conditions an Apple-signed image and a re-signed one both load;
  with the signature stripped, neither does.  The step that authorizes the host
  process is not part of this script.

  Checking a package that is already built, without a device.  Unpack it
  first ("dpkg-deb -x pkg.deb root"), then scan every image for a load
  command that still names a system framework.  Replace <root> with the
  directory dpkg-deb wrote; a rootless package's images are under
  <root>/var/jb.  No line printed means no image names a system path:
    cd <root> && find . -type f | while read -r f; do
      case "\$(od -An -tx1 -N4 "\$f" | tr -d ' \\n')" in
        cffaedfe|cefaedfe) ;;
        *) continue;;
      esac
      rabin2 -l "\$f" 2>/dev/null | grep -E '^/System/Library/(Frameworks/\\
(WebKit|WebCore|JavaScriptCore|WebKitLegacy|WebGPU)\\.framework|\\
PrivateFrameworks/(WebCore|WebKitLegacy)\\.framework)' \\
        && echo "STILL SYSTEM: \$f"
    done
  One caveat: rabin2 -l does not list LC_REEXPORT_DYLIB, and the shipped
  WebKit re-exports WebKitLegacy through one.  This script's own STEP 7
  reads the load commands directly and does catch it; the one-liner above
  cannot.

  --verify-deb runs that same STEP 7 reader over the payload inside a built
  .deb instead of the staging tree, so the check covers the bytes dpkg-deb
  actually wrote:
    ${SCRIPT_NAME} --verify-deb packages/webkit-rootless.deb --rootless
  It exits non-zero on any image that still names a system framework path,
  which is what makes an unrewritten payload fail the build rather than
  only print a line.
EOF
}

# ── argument parsing ─────────────────────────────────────────
while [[ $# -gt 0 ]]; do
    case "$1" in
        --product)   PRODUCT_DIR="${2:?missing value for --product}"; SOURCE_DIR="$(dirname "$(dirname "${PRODUCT_DIR}")")"; shift 2 ;;
        --payload)   PAYLOAD_SOURCE="${2:?missing value for --payload}"; shift 2 ;;
        --expect-manifest) EXPECT_MANIFEST="${2:?missing value for --expect-manifest}"; shift 2 ;;
        --output)    OUTPUT_DEB="${2:?missing value for --output}"; shift 2 ;;
        --rootless)  ROOTLESS=1; shift ;;
        --roothide)  ROOTHIDE=1; shift ;;
        --id)        PACKAGE_ID="${2:?missing value for --id}"; shift 2 ;;
        --name)      PACKAGE_NAME="${2:?missing value for --name}"; shift 2 ;;
        --version)   PACKAGE_VERSION="${2:?missing value for --version}"; shift 2 ;;
        --author)    PACKAGE_AUTHOR="${2:?missing value for --author}"; shift 2 ;;
        --verify-deb) VERIFY_DEB="${2:?missing value for --verify-deb}"; shift 2 ;;
        -h|--help)   usage; exit 0 ;;
        *)           log_error "Unknown argument: $1"; usage >&2; exit 1 ;;
    esac
done

# ── validate prerequisites ───────────────────────────────────
if [[ -n "${PAYLOAD_SOURCE}" ]]; then
    # The rewrote-payload mode reads an installed tree instead of a build product,
    # so it needs neither the build product nor ldid: rewrite-payload.py repairs the
    # existing signature's page hashes in place, and that is the whole seal on these
    # images. ldid would replace the signature with an ad-hoc one, which is a
    # different object from the one whose pages the rewrite hashed.
    if [[ ! -d "${PAYLOAD_SOURCE}" ]]; then
        log_error "Payload directory does not exist: ${PAYLOAD_SOURCE}"
        exit 1
    fi
    if [[ ! -f "${REWRITER}" ]]; then
        log_error "Rewriter not found: ${REWRITER}"
        exit 1
    fi
    if [[ -n "${EXPECT_MANIFEST}" && ! -f "${EXPECT_MANIFEST}" ]]; then
        log_error "--expect-manifest file does not exist: ${EXPECT_MANIFEST}"
        exit 1
    fi
    # This mode has no Version.xcconfig to read. A default here once produced a
    # version below the installed one, which turns the install into a downgrade, so
    # the version has to be stated rather than guessed.
    if [[ -z "${PACKAGE_VERSION}" ]]; then
        log_error "--payload needs --version: this mode has no Version.xcconfig, and a"
        log_error "guessed version installs as a downgrade of the package it replaces."
        exit 1
    fi
    MODE="payload"
elif [[ -n "${VERIFY_DEB}" ]]; then
    # --verify-deb reads a built package and nothing else, so it needs neither the
    # build product nor a Mach-O signer; requiring either would make the workflow's
    # post-build check depend on files it does not use.
    MODE="verify"
else
    if [[ ! -d "${PRODUCT_DIR}" ]]; then
        log_error "Product directory does not exist: ${PRODUCT_DIR}"
        exit 1
    fi

    # Both signers write an ad-hoc signature.  ldid is the one the macOS runner has;
    # rcodesign is what exists on a Linux host.  Neither is optional: a packaging
    # run that cannot sign has to stop, because STEP 5 is where a rewritten image
    # gets a seal that covers its new bytes.  The choice does not decide whether the
    # result loads, only whether the seal is correct; see the Notes in usage().
    if command -v ldid >/dev/null 2>&1; then
        SIGNER="ldid"
    elif command -v rcodesign >/dev/null 2>&1; then
        SIGNER="rcodesign"
    else
        log_error "No Mach-O signer in PATH. Install ldid (brew install ldid) or rcodesign."
        exit 1
    fi
    MODE="product"
fi

if ! command -v dpkg-deb >/dev/null 2>&1; then
    log_error "dpkg-deb not found in PATH. Install it first (brew install dpkg)."
    exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
    log_error "python3 not found in PATH. The load-path rewrite and its check are written in it."
    exit 1
fi

MINIMUM_FIRMWARE="${WK_BUILD_DEPLOYMENT_TARGET:-${IPHONEOS_DEPLOYMENT_TARGET:-14.0}}"
if [[ "${MODE}" != verify && ! "${MINIMUM_FIRMWARE}" =~ '^[0-9]+(\.[0-9]+){0,2}$' ]]; then
    log_error "Invalid WK_BUILD_DEPLOYMENT_TARGET or IPHONEOS_DEPLOYMENT_TARGET: expected a numeric iOS version."
    exit 1
fi

# ── reproducible epoch ───────────────────────────────────────
# Two runs over one unchanged staging tree used to make two packages.  Measured on
# this host with SOURCE_DATE_EPOCH unset: 6854 and 6848 bytes two seconds apart,
# with 26 differing data.tar entries that differed in their mtime field and in
# nothing else, and control.tar.gz differing the same way.
# dpkg-deb 1.23.12 documents this variable as "used to clamp the mtime in the tar
# file entries", and clamping is not enough on its own: an entry already older than
# the epoch keeps its own mtime and that value lands in the header verbatim.  That
# is why the staged tree is stamped with this epoch rather than left to the clamp.
# The default is the checkout's HEAD commit time, so repeated packaging of one
# checkout gives one artifact.  The auto-detected version carries the same epoch as
# a YYYYMMDDHHMMSS suffix, so the version is a function of this value and not a
# second input.  A caller that sets the variable still pins every staged entry to
# the time it names.  0 is the fallback for a tree that is not a git checkout; it is
# a constant, so two builds agree there too.
SOURCE_DATE_EPOCH_FALLBACK=0
if [[ -z "${SOURCE_DATE_EPOCH:-}" ]]; then
    if epoch_from_git="$(git -C "${ROOT_DIR}" log -1 --format=%ct 2>/dev/null)" && [[ -n "${epoch_from_git}" ]]; then
        SOURCE_DATE_EPOCH="${epoch_from_git}"
    else
        SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH_FALLBACK}"
        log_note "No commit time in ${ROOT_DIR}; SOURCE_DATE_EPOCH falls back to ${SOURCE_DATE_EPOCH}"
    fi
fi
# A non-numeric value would reach dpkg-deb and the stamping step as a literal, and the
# package would then carry whatever they make of it.  Rejecting it here names the value
# instead.
case "${SOURCE_DATE_EPOCH}" in
    ''|*[!0-9]*)
        log_error "SOURCE_DATE_EPOCH must be a whole number of seconds, got: ${SOURCE_DATE_EPOCH}"
        exit 1
        ;;
esac
export SOURCE_DATE_EPOCH

# The version suffix stamps a UTC calendar rendering of the resolved epoch.
# `date -u -r <epoch>` is BSD-only and `date -u -d @<epoch>` is GNU-only, so the
# formatting goes through python3, which this script already requires.  UTC rather
# than local time is what makes the same epoch give the same string on the macOS
# runner and in the Debian container.
epoch_stamp() {
    python3 -c 'import datetime, sys
stamp = datetime.datetime.fromtimestamp(int(sys.argv[1]), datetime.timezone.utc)
print(stamp.strftime("%Y%m%d%H%M%S"))' "$1"
}

# ── auto-detect version ─────────────────────────────────────
if [[ -z "${PACKAGE_VERSION}" ]]; then
    # Probe candidate paths in priority order:
    #   1. top-level Configurations/ (e.g. open-source main branch)
    #   2. Source/WebKit/Configurations/ (e.g. iOS 16.3.x drop)
    #   3. Source/JavaScriptCore/Configurations/
    VERSION_XCCONFIG=""
    for _candidate in \
        "${SOURCE_DIR}/Configurations/Version.xcconfig" \
        "${SOURCE_DIR}/Source/WebKit/Configurations/Version.xcconfig" \
        "${SOURCE_DIR}/Source/JavaScriptCore/Configurations/Version.xcconfig"
    do
        if [[ -f "${_candidate}" ]]; then
            VERSION_XCCONFIG="${_candidate}"
            break
        fi
    done

    if [[ -n "${VERSION_XCCONFIG}" ]]; then
        major="$(grep '^MAJOR_VERSION' "${VERSION_XCCONFIG}" | head -1 | sed 's/.*= *//;s/[;[:space:]]*$//')"
        minor="$(grep '^MINOR_VERSION' "${VERSION_XCCONFIG}" | head -1 | sed 's/.*= *//;s/[;[:space:]]*$//')"
        tiny="$(grep  '^TINY_VERSION'  "${VERSION_XCCONFIG}" | head -1 | sed 's/.*= *//;s/[;[:space:]]*$//')"
        PACKAGE_VERSION="${major:-0}.${minor:-0}.${tiny:-0}"
        log_info "Version detected from: ${VERSION_XCCONFIG} -> ${PACKAGE_VERSION}"
    else
        PACKAGE_VERSION="0.0.1"
        log_warn "Version.xcconfig not found; falling back to ${PACKAGE_VERSION}"
    fi
    # Append the epoch as a YYYYMMDDHHMMSS suffix.  dpkg reads everything after the
    # last hyphen as a revision, so the suffix has to start with a hyphen and carry
    # no hyphen of its own.  Two builds at one epoch therefore share a Version, which
    # is what makes them byte-identical; dpkg then reads the second as the same
    # version rather than an upgrade, and a package manager will not offer it.  Raise
    # SOURCE_DATE_EPOCH to publish a rebuild the device reads as newer.
    PACKAGE_VERSION="${PACKAGE_VERSION}-$(epoch_stamp "${SOURCE_DATE_EPOCH}")"
fi

# ── determine install prefixes ───────────────────────────────
if [[ "${ROOTHIDE}" == "1" && "${ROOTLESS}" == "1" ]]; then
    log_error "--rootless and --roothide are mutually exclusive."
    exit 1
fi

if [[ "${ROOTLESS}" == "1" ]]; then
    PREFIX="/var/jb"
    PACKAGE_ARCH="iphoneos-arm64"
    log_info "Rootless mode: install prefix = ${PREFIX}, arch = ${PACKAGE_ARCH}"
elif [[ "${ROOTHIDE}" == "1" ]]; then
    PREFIX=""
    PACKAGE_ARCH="iphoneos-arm64e"
    log_info "Roothide mode: install prefix = /, arch = ${PACKAGE_ARCH}"
else
    PREFIX=""
    PACKAGE_ARCH="iphoneos-arm"
    log_info "Rootful mode: install prefix = /, arch = ${PACKAGE_ARCH}"
fi

INSTALL_FRAMEWORKS_DIR="${PREFIX}/Library/Frameworks"
INSTALL_USRLIB_DIR="${PREFIX}/usr/lib"
INSTALL_OVERRIDE_DIR="${PREFIX}/Library/WebKitOverride"

if [[ "${ROOTLESS}" == 1 ]]; then
    python3 - "${ROOT_DIR}" "${PREFIX}" "${INSTALL_OVERRIDE_DIR}" "${INSTALL_FRAMEWORKS_DIR}" <<'PY'
from pathlib import Path
import re
import sys

root, prefix, override, frameworks = sys.argv[1:]
root = Path(root)


def literal(file, pattern):
    matches = re.findall(pattern, (root / file).read_text(), re.MULTILINE)
    return matches[0] if len(matches) == 1 else "<missing or ambiguous>"


installer = literal("scripts/install-webkit-override.sh", r"^OVERRIDE_ROOT=([^\s]+)$")
basebin = literal("dopamine-basebin/0001-systemhook-set-search-paths.patch",
                  r'^\+\s*const char \*jbFrameworkPath = JBROOT_PATH\("([^"]+)"\);$')
xpc = literal("patches/ios18-public-sdk-xpc-main.patch", r"^\+WK_ROOTLESS_FRAMEWORKS_ROOT\s*=\s*([^\s;]+);$")
if not (override == installer == prefix + basebin == xpc
        and frameworks == prefix + "/Library/Frameworks" and override != frameworks):
    sys.exit(f"Error: WebKit override path mismatch: installer {installer!r}, "
             f"basebin {basebin!r} (resolved {prefix + basebin!r}), XPC {xpc!r}, "
             f"deb override {override!r}, deb frameworks {frameworks!r}.")
PY
fi

# ── output path ──────────────────────────────────────────────
if [[ -z "${OUTPUT_DEB}" ]]; then
    OUTPUT_PKG_DIR="${ROOT_DIR}/packages"
    mkdir -p "${OUTPUT_PKG_DIR}"
    OUTPUT_DEB="${OUTPUT_PKG_DIR}/${PACKAGE_ID}_${PACKAGE_VERSION}_${PACKAGE_ARCH}.deb"
fi

TOTAL_STEPS=9

# ── working directory ────────────────────────────────────────
if [[ "${MODE}" == "payload" ]] || [[ -n "${VERIFY_DEB}" ]]; then
    # Neither --payload nor --verify-deb has a build product to sit beside,
    # so the scratch directory goes under TMPDIR rather than beside a product
    # directory that may not exist.
    WORK_BASE_DIR="${TMPDIR:-/tmp}"
else
    WORK_BASE_DIR="$(cd "$(dirname "${PRODUCT_DIR}")" && pwd)"
fi
WORK_DIR="$(mktemp -d "${WORK_BASE_DIR}/.webkit-deb-package.XXXXXX")"
DEB_ROOT="${WORK_DIR}/deb-root"
PAYLOAD_DIR="${DEB_ROOT}${INSTALL_FRAMEWORKS_DIR}"
USRLIB_DIR="${DEB_ROOT}${INSTALL_USRLIB_DIR}"
PAYLOAD_REALPATH="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "${PAYLOAD_DIR}" 2>/dev/null || echo "${PAYLOAD_DIR}")"

cleanup() {
    rm -rf "${WORK_DIR}"
    if [[ -n "${ARCHIVE_WORK_DIR:-}" ]]; then
        rm -rf "${ARCHIVE_WORK_DIR}"
    fi
}
trap cleanup EXIT

MACHO_LOAD_PATHS_TOOL="${WORK_DIR}/macho-load-paths.py"

write_macho_load_path_tool() {
    cat > "${MACHO_LOAD_PATHS_TOOL}" <<'MACHO_LOAD_PATHS_PYTHON'
"""Rewrite and verify the framework load paths inside a packaged payload.

Modes:
  rewrite <root> <prefix>   Replace every load command that names one of the
                            system frameworks this package ships with its
                            @rpath form. Add missing LC_RPATH entries to images
                            with @rpath dependencies, including preexisting ones.
                            A fully rewritten payload is left unchanged.
  verify  <root> <prefix>   Fail unless every Mach-O under <root> is free of
                            the system framework prefixes, and unless every
                            @rpath dependency resolves to a file inside <root>.
  filetype <path> <type>    Fail unless every slice of <path> is an MH_MAGIC
                            Mach-O of the named type (MH_EXECUTE, MH_DYLIB, ...).
                            A universal image must have that type in all slices.

<root> is an unpacked package tree, <prefix> the install prefix it targets:
"/var/jb" for rootless, "" for rootful and roothide.

An image this program cannot parse, a truncated image, a system path with no row
in the install table, a row whose destination is missing from the payload, and
an image whose header pad cannot take the LC_RPATH entries all exit non-zero.
Skipping an image is never a success.  Every check runs before the first write,
so a rejected payload is left byte-identical.
"""

import os
import shutil
import struct
import subprocess
import sys

HEADER_SIZE_64 = 32
SEGMENT64_SECTIONS_OFFSET = 72
SECTION64_SIZE = 80
SECTION64_FILE_OFFSET = 48

MH_MAGIC_64 = 0xFEEDFACF
THIN_MAGICS = (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xfe\xed\xfa\xce")
FAT_MAGICS = (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf", b"\xbe\xba\xfe\xca", b"\xbf\xba\xfe\xca")

# Header filetype values, named for the messages.  The loader decides how it may
# open a file from this field, and `file` does not look at it: an MH_DYLIB in an
# XPC bundle and an MH_EXECUTE in a framework both print as Mach-O.
FILETYPE_NAMES = {
    0x1: "MH_OBJECT", 0x2: "MH_EXECUTE", 0x3: "MH_FVMLIB", 0x4: "MH_CORE",
    0x5: "MH_PRELOAD", 0x6: "MH_DYLIB", 0x7: "MH_DYLINKER", 0x8: "MH_BUNDLE",
    0x9: "MH_DYLIB_STUB", 0xA: "MH_DSYM", 0xB: "MH_KEXT_BUNDLE", 0xC: "MH_FILESET",
}
FILETYPES = {name: value for value, name in FILETYPE_NAMES.items()}

LC_SEGMENT_64 = 0x19
LC_LOAD_DYLIB = 0xC
LC_LAZY_LOAD_DYLIB = 0x20
LC_REEXPORT_DYLIB = 0x8000001F
LC_LOAD_WEAK_DYLIB = 0x80000018
LC_RPATH = 0x8000001C
LC_LOAD_UPWARD_DYLIB = 0x80000023
DYLIB_COMMAND_KINDS = (LC_LOAD_DYLIB, LC_LOAD_WEAK_DYLIB, LC_REEXPORT_DYLIB,
                       LC_LAZY_LOAD_DYLIB, LC_LOAD_UPWARD_DYLIB)

# Where each command kind keeps its string offset, and the smallest offset the
# string can have.  LC_RPATH's fixed part is 12 bytes, a dylib command's is 24.
# These are floors for validation only; the actual offset is always read from
# the command's own lc_str field.
NAME_OFFSETS = {kind: 24 for kind in DYLIB_COMMAND_KINDS}
NAME_OFFSETS[LC_RPATH] = 12

# Every install name a linked image can carry.  The check in verify_image uses
# it as a format test, not a whitelist: a name outside these forms is the tail
# of a name that a wrong-offset write left behind.
INSTALL_NAME_PREFIXES = ("/", "@rpath/", "@executable_path/", "@loader_path/")

FORBIDDEN_PREFIXES = (
    "/System/Library/Frameworks/WebKit.framework/",
    "/System/Library/Frameworks/WebCore.framework/",
    "/System/Library/Frameworks/JavaScriptCore.framework/",
    "/System/Library/Frameworks/WebKitLegacy.framework/",
    "/System/Library/Frameworks/WebGPU.framework/",
    "/System/Library/PrivateFrameworks/WebGPU.framework/",
    "/System/Library/PrivateFrameworks/WebCore.framework/",
    "/System/Library/PrivateFrameworks/WebKitLegacy.framework/",
)

# (system install name, @rpath name, path relative to the install prefix).
# Exact match on purpose: the system copy of WebCore lives under
# PrivateFrameworks while this package installs it under Library/Frameworks, and
# libwebrtc/libANGLE sit under the system WebCore bundle while the package lays
# them flat in usr/lib.  No prefix rewrite expresses those two moves.  WebKitLegacy
# likewise appears under PrivateFrameworks, as the re-export target of
# WebKit.framework/WebKit, and under Frameworks, as a plain dependency of WebCore.
INSTALL_PATHS = (
    ("/System/Library/Frameworks/WebKit.framework/WebKit",
     "@rpath/WebKit.framework/WebKit",
     "Library/Frameworks/WebKit.framework/WebKit"),
    ("/System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore",
     "@rpath/JavaScriptCore.framework/JavaScriptCore",
     "Library/Frameworks/JavaScriptCore.framework/JavaScriptCore"),
    ("/System/Library/Frameworks/WebKitLegacy.framework/WebKitLegacy",
     "@rpath/WebKitLegacy.framework/WebKitLegacy",
     "Library/Frameworks/WebKitLegacy.framework/WebKitLegacy"),
    ("/System/Library/PrivateFrameworks/WebKitLegacy.framework/WebKitLegacy",
     "@rpath/WebKitLegacy.framework/WebKitLegacy",
     "Library/Frameworks/WebKitLegacy.framework/WebKitLegacy"),
    ("/System/Library/Frameworks/WebGPU.framework/WebGPU",
     "@rpath/WebGPU.framework/WebGPU",
     "Library/Frameworks/WebGPU.framework/WebGPU"),
    # WebCore reaches WebGPU through PrivateFrameworks with LC_LOAD_WEAK_DYLIB,
    # while WebGPU itself claims the Frameworks name. Both spellings are the same
    # image in this package, so both rows point at the one file the package ships.
    ("/System/Library/PrivateFrameworks/WebGPU.framework/WebGPU",
     "@rpath/WebGPU.framework/WebGPU",
     "Library/Frameworks/WebGPU.framework/WebGPU"),
    ("/System/Library/PrivateFrameworks/WebCore.framework/WebCore",
     "@rpath/WebCore.framework/WebCore",
     "Library/Frameworks/WebCore.framework/WebCore"),
    ("/System/Library/PrivateFrameworks/WebCore.framework/Frameworks/libwebrtc.dylib",
     "@rpath/libwebrtc.dylib",
     "usr/lib/libwebrtc.dylib"),
    ("/System/Library/PrivateFrameworks/WebCore.framework/Frameworks/libANGLE-shared.dylib",
     "@rpath/libANGLE-shared.dylib",
     "usr/lib/libANGLE-shared.dylib"),
)

# Both are needed: the frameworks resolve through the first, the two flat dylibs
# through the second.  Procursus uses the same shape in its own binaries, where
# /var/jb/usr/bin/true carries a single LC_RPATH of /var/jb/usr/lib.
RPATH_DIRECTORIES = ("Library/Frameworks", "usr/lib")


class PayloadError(Exception):
    """A payload this program refuses to ship."""


class Command:
    __slots__ = ("kind", "offset", "size")

    def __init__(self, kind, offset, size):
        self.kind = kind
        self.offset = offset
        self.size = size


class Image:
    """One thin 64-bit Mach-O, parsed far enough to move its load paths."""

    def __init__(self, path):
        self.path = path
        with open(path, "rb") as handle:
            self.data = bytearray(handle.read())
        if len(self.data) < HEADER_SIZE_64:
            raise PayloadError("%s is shorter than a Mach-O header" % path)
        magic = struct.unpack_from("<I", self.data, 0)[0]
        if magic in (0xCAFEBABE, 0xCAFEBABF, 0xBEBAFECA, 0xBFBAFECA):
            raise PayloadError("%s is a universal image; this packager ships thin images only" % path)
        if magic != MH_MAGIC_64:
            raise PayloadError("%s is not a 64-bit little-endian Mach-O (magic 0x%08x)" % (path, magic))
        self.command_count = struct.unpack_from("<I", self.data, 16)[0]
        self.command_bytes = struct.unpack_from("<I", self.data, 20)[0]
        if len(self.data) < HEADER_SIZE_64 + self.command_bytes:
            raise PayloadError("%s is truncated: sizeofcmds says %d command bytes but the file holds %d"
                               % (path, self.command_bytes, len(self.data) - HEADER_SIZE_64))
        self.commands = self._parse_commands()

    def _parse_commands(self):
        commands = []
        cursor = HEADER_SIZE_64
        limit = HEADER_SIZE_64 + self.command_bytes
        for index in range(self.command_count):
            if cursor + 8 > limit:
                raise PayloadError("%s: load command %d runs past the command area" % (self.path, index))
            kind, size = struct.unpack_from("<II", self.data, cursor)
            if size < 8 or cursor + size > limit:
                raise PayloadError("%s: load command %d has an impossible size %d" % (self.path, index, size))
            commands.append(Command(kind, cursor, size))
            cursor += size
        if cursor != limit:
            raise PayloadError("%s: load commands end at %d but sizeofcmds says %d" % (self.path, cursor, limit))
        return commands

    def _c_string(self, start, end):
        raw = bytes(self.data[start:end]).split(b"\0", 1)[0]
        if not raw:
            raise PayloadError("%s: a load command carries an empty string" % self.path)
        return raw.decode("utf-8", "surrogateescape")

    def _string_offset(self, command):
        # The offset is a field, not a constant: the shipped WebKit carries a
        # 28-byte LC_LOAD_DYLIB beside 24-byte ones, so it is read and bounded
        # rather than assumed.
        floor = NAME_OFFSETS[command.kind]
        if command.size <= floor:
            raise PayloadError("%s: load command 0x%08x at %d is too small to carry its string"
                               % (self.path, command.kind, command.offset))
        offset = struct.unpack_from("<I", self.data, command.offset + 8)[0]
        if offset < floor or offset >= command.size:
            raise PayloadError("%s: load command 0x%08x at %d puts its string at %d, outside %d..%d"
                               % (self.path, command.kind, command.offset, offset, floor, command.size - 1))
        return offset

    def install_name_commands(self):
        entries = []
        for command in self.commands:
            if command.kind not in DYLIB_COMMAND_KINDS:
                continue
            offset = self._string_offset(command)
            entries.append((command, self._c_string(command.offset + offset,
                                                    command.offset + command.size)))
        return entries

    def rpaths(self):
        values = []
        for command in self.commands:
            if command.kind != LC_RPATH:
                continue
            offset = self._string_offset(command)
            values.append(self._c_string(command.offset + offset, command.offset + command.size))
        return values

    def name_slot(self, command):
        """The byte range a dylib command's name occupies, read from its own field.

        Both the reader and the writer use this: `lc_str` is a field, not a
        constant.  The shipped WebKit carries one 28-byte LC_LOAD_DYLIB beside
        its 24-byte ones, so a writer that assumed 24 would move the name and
        leave the field pointing at the tail of it.
        """
        start = command.offset + self._string_offset(command)
        return start, command.offset + command.size

    def replace_name(self, command, name):
        encoded = name.encode("utf-8")
        start, end = self.name_slot(command)
        if len(encoded) >= end - start:
            raise PayloadError("%s: %r does not fit in the %d-byte slot that named a longer path"
                               % (self.path, name, end - start))
        self.data[start:end] = encoded + b"\0" * (end - start - len(encoded))
        # Read the name back the way the loader will, so a write at the wrong
        # offset fails here rather than shipping an image whose load command
        # names a file that does not exist.
        if self._c_string(start, end) != name:
            raise PayloadError("%s: wrote %r at %d but the command now resolves %r"
                               % (self.path, name, start, self._c_string(start, end)))

    def _header_pad_end(self):
        # The gap between the end of the load commands and the first byte of
        # section data is what can take another command without moving anything.
        limit = None
        for command in self.commands:
            if command.kind != LC_SEGMENT_64:
                continue
            sections = struct.unpack_from("<I", self.data, command.offset + 64)[0]
            cursor = command.offset + SEGMENT64_SECTIONS_OFFSET
            for _ in range(sections):
                offset = struct.unpack_from("<I", self.data, cursor + SECTION64_FILE_OFFSET)[0]
                if offset:
                    limit = offset if limit is None else min(limit, offset)
                cursor += SECTION64_SIZE
        if limit is None:
            raise PayloadError("%s: no section carries a file offset, so the header pad has no known end"
                               % self.path)
        return limit

    def rpath_blob(self, value):
        encoded = value.encode("utf-8") + b"\0"
        size = (NAME_OFFSETS[LC_RPATH] + len(encoded) + 7) // 8 * 8
        blob = struct.pack("<III", LC_RPATH, size, NAME_OFFSETS[LC_RPATH]) + encoded
        return blob + b"\0" * (size - len(blob))

    def missing_rpath_blobs(self, values):
        """The LC_RPATH blobs this image still needs, in the order they are appended."""
        present = self.rpaths()
        return [self.rpath_blob(value) for value in values if value not in present]

    def check_rpath_capacity(self, blobs):
        # Checked while planning, before any image is written, so a payload whose
        # header pad is too small leaves every image untouched.
        if not blobs:
            return
        start = HEADER_SIZE_64 + self.command_bytes
        end = self._header_pad_end()
        needed = sum(len(blob) for blob in blobs)
        if start + needed > end:
            raise PayloadError("%s: no room for %d LC_RPATH byte(s) at %d; the first section starts at %d"
                               % (self.path, needed, start, end))

    def append_rpaths(self, blobs):
        start = HEADER_SIZE_64 + self.command_bytes
        for blob in blobs:
            self.data[start:start + len(blob)] = blob
            start += len(blob)
            self.command_count += 1
            self.command_bytes += len(blob)
        if blobs:
            struct.pack_into("<II", self.data, 16, self.command_count, self.command_bytes)

    def save(self):
        mode = os.stat(self.path).st_mode
        os.chmod(self.path, mode | 0o200)
        with open(self.path, "wb") as handle:
            handle.write(self.data)
        os.chmod(self.path, mode)


def is_macho(path):
    try:
        with open(path, "rb") as handle:
            magic = handle.read(4)
    except OSError:
        return False
    return magic in THIN_MAGICS or magic in FAT_MAGICS


def display_path(value):
    """The path as one printable line, with every byte that is not UTF-8 escaped.

    os.walk hands back names decoded with surrogateescape, so a payload file whose
    name carries a byte that is not UTF-8 arrives as a str holding a lone
    surrogate.  Printing that to a UTF-8 stdout with strict errors raises
    UnicodeEncodeError and the whole report is lost, which is why the report
    escaping happens here and not at the print: a path that survives this can be
    printed anywhere.  Encoding back with surrogateescape recovers the original
    bytes, and decoding them with backslashreplace renders each such byte as
    \\xNN.  A literal backslash is doubled first, so the escaping stays one-to-one
    and a name holding the byte 0xef cannot read the same as one holding the four
    characters that spell it.
    """
    return value.replace("\\", "\\\\").encode(
        "utf-8", "surrogateescape").decode("utf-8", "backslashreplace")


def mach_slices(path, data):
    """The (offset, size) of every Mach-O slice in a thin or universal file.

    A universal image is a big-endian header whichever byte order its slices are
    in, and the 64-bit flavour widens the offset and size fields.  A thin image is
    one slice covering the whole file.
    """
    magic = data[:4]
    if magic not in FAT_MAGICS:
        return [(0, len(data))]
    endian = ">" if magic in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf") else "<"
    wide = magic in (b"\xca\xfe\xba\xbf", b"\xbf\xba\xfe\xca")
    if len(data) < 8:
        raise PayloadError("%s is shorter than a universal header" % path)
    count = struct.unpack_from(endian + "I", data, 4)[0]
    layout = endian + ("iiQQII" if wide else "iiIII")
    stride = 32 if wide else 20
    slices = []
    cursor = 8
    for index in range(count):
        if cursor + stride > len(data):
            raise PayloadError("%s: universal slice header %d runs past the file" % (path, index))
        offset, size = struct.unpack_from(layout, data, cursor)[2:4]
        if offset + size > len(data):
            raise PayloadError("%s: universal slice %d lies outside the file" % (path, index))
        slices.append((offset, size))
        cursor += stride
    if not slices:
        raise PayloadError("%s: universal header lists no slice" % path)
    return slices


# Both mach_header and mach_header_64 keep filetype at byte 12, so one reader
# serves both, as long as the magic's byte order is honoured.
THIN_MAGIC_ENDIAN = {0xFEEDFACE: "<", 0xFEEDFACF: "<", 0xCEFAEDFE: ">", 0xCFFAEDFE: ">"}


def check_filetype(path, wanted_name):
    """Fail unless every slice of the image at path has the named header filetype.

    The loader chooses how it may open a file from this field: launchd refuses a
    non-MH_EXECUTE as a service's main program, and dyld refuses an MH_EXECUTE in
    a dlopen'ed role.  `file` prints "Mach-O" for all of them, so it cannot decide
    this, and a package carrying the wrong one still builds and installs.
    """
    if wanted_name not in FILETYPES:
        raise PayloadError("unknown Mach-O filetype %r; known: %s"
                           % (wanted_name, ", ".join(sorted(FILETYPES))))
    wanted = FILETYPES[wanted_name]
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError as error:
        raise PayloadError("%s: %s" % (path, error.strerror))
    slices = mach_slices(path, data)
    for index, (offset, size) in enumerate(slices):
        where = path if len(slices) == 1 else "%s slice %d" % (path, index)
        if size < HEADER_SIZE_64:
            raise PayloadError("%s is shorter than a Mach-O header" % where)
        magic = struct.unpack_from("<I", data, offset)[0]
        endian = THIN_MAGIC_ENDIAN.get(magic)
        if endian is None:
            raise PayloadError("%s is not a Mach-O image (magic 0x%08x)" % (where, magic))
        got = struct.unpack_from(endian + "I", data, offset + 12)[0]
        if got != wanted:
            raise PayloadError("%s: requires %s, got %s (filetype %d)"
                               % (where, wanted_name, FILETYPE_NAMES.get(got, "unknown"), got))
    if len(slices) > 1:
        print("  %s: %d slice(s), all %s" % (display_path(path), len(slices), wanted_name))


def payload_images(root):
    for directory, _, files in os.walk(root):
        for name in sorted(files):
            path = os.path.join(directory, name)
            if is_macho(path):
                yield path


def install_mapping(system_path):
    for row in INSTALL_PATHS:
        if row[0] == system_path:
            return row[1], row[2]
    raise PayloadError("%s has no row in the install table; add one before shipping this payload"
                       % system_path)


def resolves_rpath(root, dependency, rpaths):
    tail = dependency[len("@rpath/"):]
    canonical_root = os.path.realpath(root)
    for value in rpaths:
        if not value.startswith("/"):
            continue
        candidate = os.path.join(canonical_root, value.lstrip("/"), tail)
        if not os.path.isfile(candidate):
            continue
        resolved = os.path.realpath(candidate)
        if os.path.commonpath((canonical_root, resolved)) == canonical_root:
            return True
    return False


def rewrite(root, prefix):
    # Planning parses every image, resolves every destination, and checks the
    # header pad of every image that needs new LC_RPATH bytes, before the first
    # write.  A payload this program rejects therefore stays byte-identical.
    plan = []
    has_rpath_dependencies = False
    for path in payload_images(root):
        image = Image(path)
        entries = image.install_name_commands()
        replacements = []
        for command, name in entries:
            if not name.startswith(FORBIDDEN_PREFIXES):
                continue
            rpath_name, relative = install_mapping(name)
            destination = prefix + "/" + relative
            if not os.path.exists(os.path.join(root, destination.lstrip("/"))):
                raise PayloadError("%s names %s, and its install row points at %s, which is not in the payload"
                                   % (path, name, destination))
            replacements.append((command, rpath_name))
        replacement_names = {command.offset: name for command, name in replacements}
        planned_entries = [(command, replacement_names.get(command.offset, name))
                           for command, name in entries]
        problems = install_name_problems(planned_entries, os.path.relpath(path, root))
        if problems:
            raise PayloadError(problems[0])
        dependencies = [name for _, name in planned_entries if name.startswith("@rpath/")]
        if not dependencies:
            continue
        has_rpath_dependencies = True
        wanted_rpaths = [prefix + "/" + directory for directory in RPATH_DIRECTORIES]
        for dependency in dependencies:
            if not resolves_rpath(root, dependency, image.rpaths() + wanted_rpaths):
                raise PayloadError("%s: %s resolves to no file inside the payload" % (path, dependency))
        blobs = image.missing_rpath_blobs(wanted_rpaths)
        image.check_rpath_capacity(blobs)
        if replacements or blobs:
            plan.append((path, image, replacements, blobs))
    if not has_rpath_dependencies:
        raise PayloadError("no Mach-O under %s names a system framework path; the install table matched nothing"
                           % root)
    total = 0
    for path, image, replacements, blobs in plan:
        for command, rpath_name in replacements:
            image.replace_name(command, rpath_name)
        image.append_rpaths(blobs)
        image.save()
        total += len(replacements)
        print("  %s: rewrote %d load command(s)" % (display_path(os.path.relpath(path, root)), len(replacements)))
    print("Rewrote %d load command(s) across %d image(s)." % (total, len(plan)))


def verify_image(image, root, relative, prefix):
    problems = []
    entries = image.install_name_commands()
    problems.extend(install_name_problems(entries, relative))
    dependencies = [name for _, name in entries if name.startswith("@rpath/")]
    reexports = {name for command, name in entries
                 if command.kind in (LC_REEXPORT_DYLIB, LC_LOAD_UPWARD_DYLIB)}
    if not dependencies:
        return problems, dependencies, reexports
    rpaths = image.rpaths()
    for directory in RPATH_DIRECTORIES:
        wanted = prefix + "/" + directory
        if wanted not in rpaths:
            problems.append("%s loads @rpath dependencies but has no LC_RPATH %s" % (relative, wanted))
    for dependency in dependencies:
        if not resolves_rpath(root, dependency, rpaths):
            problems.append("%s: %s resolves to no file inside the payload" % (relative, dependency))
    return problems, dependencies, reexports


def install_name_problems(entries, relative):
    problems = []
    for command, name in entries:
        if name.startswith(FORBIDDEN_PREFIXES):
            problems.append("%s still names the system path %s" % (relative, name))
            continue
        # An install name is an absolute path or an @-prefixed one.  Anything
        # else is the tail of a name some step overwrote from the wrong offset
        # (writing "@rpath/..." at 24 into a command whose lc_str is 28 yields
        # "th/WebKit.framework/WebKit"), and the prefix and resolution checks
        # below would all wave it through.
        if not name.startswith(INSTALL_NAME_PREFIXES):
            problems.append("%s: load command 0x%08x at %d resolves a name that is neither an "
                            "absolute path nor @-prefixed: %r"
                            % (relative, command.kind, command.offset, name))
    return problems


def verify_with_rabin2(tool, path, relative, dependencies, reexports):
    # rabin2 -l writes "ERROR: Missing bin header libs" to stderr and still
    # exits 0 on a file it cannot read, so neither empty output nor the exit
    # status is a pass signal; both are checked here.  It also never lists an
    # LC_REEXPORT_DYLIB or LC_LOAD_UPWARD_DYLIB, so those names are checked
    # by the built-in parser only.
    #
    # It is read as bytes and decoded with surrogateescape, not asked for text:
    # rabin2 prints the load-command names verbatim, so an image whose name holds
    # a byte that is not UTF-8 makes a strict decode raise UnicodeDecodeError
    # before any report line is written.  surrogateescape gives the same str the
    # built-in parser produced for that name, which is what lets the two readings
    # be compared, and display_path escapes it for the message.
    result = subprocess.run([tool, "-l", path], capture_output=True)
    stdout = result.stdout.decode("utf-8", "surrogateescape")
    stderr = result.stderr.decode("utf-8", "surrogateescape")
    reported = [line.strip() for line in stdout.splitlines() if line.strip()]
    if result.returncode != 0 or "ERROR" in stderr:
        detail = (stderr or stdout).strip().splitlines()
        reason = detail[0] if detail else "no output"
        return ["%s: rabin2 -l could not read the image: %s"
                % (display_path(relative), display_path(reason))]
    problems = ["%s: rabin2 -l still reports %s" % (display_path(relative), display_path(name))
                for name in reported if name.startswith(FORBIDDEN_PREFIXES)]
    problems += ["%s: rabin2 -l does not report the rewritten dependency %s"
                 % (display_path(relative), display_path(name))
                 for name in dependencies if name not in reexports and name not in reported]
    return problems


def verify(root, prefix):
    tool = shutil.which("rabin2")
    problems = []
    images = 0
    for path in payload_images(root):
        images += 1
        relative = os.path.relpath(path, root)
        image = Image(path)
        image_problems, dependencies, reexports = verify_image(image, root, relative, prefix)
        problems += image_problems
        if tool:
            problems += verify_with_rabin2(tool, path, relative, dependencies, reexports)
        if not image_problems:
            print("  %s: no system load paths, %d @rpath dependency(ies)"
                  % (display_path(relative), len(dependencies)))
    if images == 0:
        problems.append("no Mach-O image found under %s" % root)
    if not tool:
        print("Note: rabin2 is not in PATH, so this check used its own Mach-O reader only.")
    for problem in problems:
        print("Error: %s" % problem, file=sys.stderr)
    if problems:
        return 1
    print("Verified %d Mach-O image(s) carry no system framework load path." % images)
    return 0


def main(argv):
    if len(argv) == 4 and argv[1] == "filetype":
        try:
            check_filetype(argv[2], argv[3])
            return 0
        except PayloadError as error:
            print("Error: %s" % error, file=sys.stderr)
            return 1
        except OSError as error:
            print("Error: %s" % error, file=sys.stderr)
            return 1
    if len(argv) != 4 or argv[1] not in ("rewrite", "verify"):
        print("usage: macho-load-paths.py rewrite|verify <payload-root> <install-prefix>\n"
              "       macho-load-paths.py filetype <image> <MH_EXECUTE|MH_DYLIB|...>", file=sys.stderr)
        return 2
    try:
        if argv[1] == "rewrite":
            rewrite(argv[2], argv[3])
            return 0
        return verify(argv[2], argv[3])
    except PayloadError as error:
        print("Error: %s" % error, file=sys.stderr)
        return 1
    except OSError as error:
        print("Error: %s" % error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
MACHO_LOAD_PATHS_PYTHON
}
write_macho_load_path_tool

# ══════════════════════════════════════════════════════════════
# PAYLOAD MODE — rewrite an installed tree and pack it as it is
# ══════════════════════════════════════════════════════════════
# This mode exists because the payload that reaches an application is the one at
# /var/jb/Library/Frameworks, which is also the only /var/jb path inside
# WebSafeWebKitFilter.dylib. A tree built at a second root would be a tree nothing
# loads, so here the seven images are rewritten where they already sit and the .deb
# ships exactly those bytes.
#
# What it establishes, and nothing more: the seven name one another by /var/jb paths
# that exist, their LC_ID_DYLIB still carries the /System name, and every
# CodeDirectory describes the bytes in the file. Whether an application process
# actually runs these images is a separate question this script cannot answer — an
# application's main binary binds /System/Library/Frameworks/WebKit.framework/WebKit
# at launch, before any injected constructor.
#
# Step labels. This script runs one of two pipelines, and they do not have the same
# steps: payload mode has 7 and product mode has 9. The `# STEP n —` headings below
# are the product pipeline's numbering and are used wherever the code is shared, so
# a shared step keeps the number product mode gives it. That is why payload mode
# runs [1/7]..[4/7] before the shared block, then [5/7] for what product mode calls
# STEP 8, [6/7] for STEP 9 and [7/7] for the read-back. A payload heading is marked
# `PAYLOAD STEP n`; anything marked plain `STEP n` means product mode's nth step,
# and the number a run prints is always the runtime counter, not the heading.
if [[ "${MODE}" == "payload" ]]; then
    TOTAL_STEPS=7

    # ── PAYLOAD STEP 1 — Copy the installed tree into a package root ──
    log_step "Copying the installed payload into a package root..."
    PAYLOAD_SOURCE_REALPATH="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "${PAYLOAD_SOURCE}")"
    mkdir -p "${DEB_ROOT}"
    # The tree is copied, never edited in place: --payload may point at a tree the
    # caller still wants, and a rewritten image is not the input a second run wants.
    (cd "${PAYLOAD_SOURCE_REALPATH}" && tar -cf - .) | (cd "${DEB_ROOT}" && tar -xf -)
    log_info "Copied $(du -sh "${DEB_ROOT}" | awk '{print $1}') into ${DEB_ROOT}"

    # ── PAYLOAD STEP 2 — Rewrite the seven images in place ──
    log_step "Rewriting the seven images in place..."
    python3 "${REWRITER}" rewrite "${DEB_ROOT}" --prefix "${PREFIX-/var/jb}"

    # ── PAYLOAD STEP 3 — Read the rewritten tree back ──
    log_step "Verifying the rewritten tree..."
    # This is the reading the mission asks for, on the bytes that will be shipped:
    # eleven edges among the seven, seven identities unchanged, every page hash
    # describing its own file. It is offline verification of the package contents.
    python3 "${REWRITER}" verify "${DEB_ROOT}" --prefix "${PREFIX-/var/jb}"

    # ── PAYLOAD STEP 4 — Compare the payload with the installed file list ──
    log_step "Checking the payload against the installed package's file list..."
    # dpkg installs an upgrade by writing the new list and deleting every file the
    # old list has and the new one lacks. A payload built without the two WebKit
    # daemons therefore deletes them from the device: that happened once already,
    # with webpushd and adattributiond. This step reads the list the package must
    # still carry and stops before the package is built if any of those files is
    # absent.
    #
    # A file the payload carries that the old package does not is not an error:
    # dpkg has no owner to conflict with, and libWebKitSwift.dylib is exactly that
    # case, absent from the installed package and new in this one.
    MANIFEST_FILE=""
    if [[ -n "${EXPECT_MANIFEST}" ]]; then
        MANIFEST_FILE="${EXPECT_MANIFEST}"
        log_info "Expected file list read from ${MANIFEST_FILE}"
    elif command -v dpkg >/dev/null 2>&1 && dpkg -s "${PACKAGE_ID}" >/dev/null 2>&1; then
        MANIFEST_FILE="${WORK_DIR}/installed-manifest.txt"
        dpkg -L "${PACKAGE_ID}" > "${MANIFEST_FILE}"
        log_info "Expected file list read from dpkg -L ${PACKAGE_ID}"
    else
        log_error "No file list to check the payload against: pass --expect-manifest"
        log_error "<file>, or run where 'dpkg -s ${PACKAGE_ID}' answers."
        log_error "Shipping against an unknown list deletes whatever the old"
        log_error "package listed and the payload lacks."
        exit 1
    fi
    python3 - "${DEB_ROOT}" "${MANIFEST_FILE}" <<'MANIFEST_CHECK'
import os, sys

built, manifest = sys.argv[1], sys.argv[2]
paths = []
with open(manifest) as handle:
    for line in handle:
        path = line.strip()
        # dpkg -L prints the install root itself as "/." and "//." on some
        # versions. It is not a path anything can be missing from, so it is
        # dropped here rather than counted as a directory entry.
        if not path or path.startswith("#") or path.strip("/") in ("", "."):
            continue
        paths.append(path)

# Whether a listed path is a directory is read from the payload, which is the
# tree being checked: dpkg -L prints both kinds and does not mark which is which,
# and an empty directory such as WebKit.framework/Frameworks has no child to give
# it away. A path with no counterpart at all is treated as a file, so an empty
# payload is reported as missing every entry rather than as listing no file.
files = []
directories = 0
for path in paths:
    local = os.path.join(built, path.lstrip("/"))
    if os.path.isdir(local):
        directories += 1
        continue
    files.append(path)
missing = []
for path in files:
    if not os.path.lexists(os.path.join(built, path.lstrip("/"))):
        missing.append(path)
# The guard counts files, not listed paths. A list of nothing but directories
# compares no file at all, and a list of nothing but "/." is the same emptiness
# one level up: both must stop here rather than print that the payload carries
# all of a set it never read.
if not files:
    print("Error: %s lists %d path(s) and not one file, so nothing was checked."
          % (manifest, len(paths)), file=sys.stderr)
    print("A list of directories cannot say whether the payload still carries the "
          "files dpkg would delete.", file=sys.stderr)
    sys.exit(1)
if missing:
    print("Error: the payload is missing %d of the %d file(s) the installed package carries."
          % (len(missing), len(files)), file=sys.stderr)
    print("dpkg deletes each of these on install, because the new file list omits them:", file=sys.stderr)
    for path in missing:
        print("  %s" % path, file=sys.stderr)
    sys.exit(1)
print("  the payload carries all %d file(s) the installed package lists (%d directory entry(s) left to dpkg)"
      % (len(files), directories))
MANIFEST_CHECK

    PAYLOAD_MODE_DONE=1
fi

# ══════════════════════════════════════════════════════════════
# --verify-deb — Run STEP 7's reader over a built package
# ══════════════════════════════════════════════════════════════
# STEP 7 reads DEB_ROOT, the staging tree, before dpkg-deb writes the archive.
# That leaves the bytes inside the archive unchecked: a packaging step that
# dropped, replaced or re-signed an image after STEP 7 would still ship. This
# mode unpacks the finished .deb and runs the same reader over what the archive
# actually contains, so the check covers the artifact the workflow uploads.
#
# It is a separate invocation rather than a step inside the build path because
# the build path would have to unpack what it just packed, and because a
# standalone mode can be pointed at any .deb — including one pulled back from a
# CI run — without a build product on the machine.
if [[ -n "${VERIFY_DEB}" ]]; then
    if [[ ! -f "${VERIFY_DEB}" ]]; then
        log_error "Package to verify does not exist: ${VERIFY_DEB}"
        exit 1
    fi
    if ! command -v dpkg-deb >/dev/null 2>&1; then
        log_error "dpkg-deb not found in PATH; it is needed to unpack ${VERIFY_DEB}."
        exit 1
    fi

    VERIFY_ROOT="${WORK_DIR}/deb-root"
    mkdir -p "${VERIFY_ROOT}"
    dpkg-deb -x "${VERIFY_DEB}" "${VERIFY_ROOT}"

    # The prefix decides where the reader looks for images, so it must match the
    # package rather than the flag. A rootless archive puts its frameworks under
    # var/jb; anything else puts them at the root. Reading the tree and refusing
    # on a disagreement keeps a wrong --rootless from silently scanning nothing.
    DETECTED_PREFIX=""
    if [[ -d "${VERIFY_ROOT}/var/jb/Library/Frameworks" ]]; then
        DETECTED_PREFIX="/var/jb"
    fi
    if [[ "${DETECTED_PREFIX}" != "${PREFIX}" ]]; then
        log_error "Package prefix is '${DETECTED_PREFIX:-/}', but the flags asked for '${PREFIX:-/}'."
        log_error "Pass --rootless for a rootless package and no mode flag for a rootful one."
        exit 1
    fi

    write_macho_load_path_tool
    log_info "Verifying the load paths inside $(basename "${VERIFY_DEB}") (prefix '${PREFIX:-/}')..."
    if ! python3 "${MACHO_LOAD_PATHS_TOOL}" verify "${VERIFY_ROOT}" "${PREFIX}"; then
        log_error "The packaged load-path check failed for ${VERIFY_DEB}."
        exit 1
    fi
    log_success "Verified ${VERIFY_DEB}: every shipped image resolves inside the package."
    exit 0
fi

if [[ "${MODE}" != "payload" ]]; then
# STEP 1 — Collect artifacts
# ══════════════════════════════════════════════════════════════
log_step "Collecting required/recommended/on-demand artifacts..."
mkdir -p "${PAYLOAD_DIR}" "${USRLIB_DIR}"

typeset -a required_items=(
    "WebKit.framework"
    "WebCore.framework"
    "WebKitLegacy.framework"
    "JavaScriptCore.framework"
    "libwebrtc.dylib"
)

ENHANCED_SECURITY="com.apple.WebKit.WebContent.EnhancedSecurity"
XPC_SERVICES="WebKit.framework/XPCServices"

typeset -a recommended_items=(
    "libANGLE-shared.dylib"
    "WebGPU.framework"
    "com.apple.WebKit.WebContent.xpc"
    "com.apple.WebKit.Networking.xpc"
    "com.apple.WebKit.GPU.xpc"
    "com.apple.WebKit.WebContent.CaptivePortal.xpc"
    "${ENHANCED_SECURITY}.xpc"
    "com.apple.WebKit.WebContent.Crashy.xpc"
    "com.apple.WebKit.WebContent.Development.xpc"
)

typeset -a ondemand_items=(
    "webpushd"
    "adattributiond"
    "com.apple.WebKit.WebAuthn.xpc"
)

copy_item() {
    local item="$1"
    ditto "${PRODUCT_DIR}/${item}" "${PAYLOAD_DIR}/${item}" || {
        log_error "Failed to copy build artifact: ${item}"
        exit 1
    }
}

item_is_already_covered_in_framework() {
    local item="$1"
    [[ -e "${PAYLOAD_DIR}/${XPC_SERVICES}/${item}" ]] && return 0
    [[ -e "${PAYLOAD_DIR}/WebKit.framework/Daemons/${item}" ]]    && return 0
    return 1
}

for item in "${required_items[@]}"; do
    if [[ ! -e "${PRODUCT_DIR}/${item}" ]]; then
        log_error "Missing required artifact: ${item}"
        exit 1
    fi
    copy_item "${item}"
done

# The build product keeps the real overlay at top level and puts a symlink to it
# at WebKit.framework/Frameworks/libWebKitSwift.dylib.  Copying WebKit.framework
# alone therefore carries a link whose target never enters the payload, and the
# symlink pass below would delete it.  Copy the real file over that link instead.
install_swift_overlay() {
    local source="${PRODUCT_DIR}/${SWIFT_OVERLAY_NAME}"
    local destination="${PAYLOAD_DIR}/${SWIFT_OVERLAY_REL}"
    mkdir -p "$(dirname "${destination}")"
    rm -f "${destination}"
    cp -fL "${source}" "${destination}" || {
        log_error "Failed to copy build artifact: ${SWIFT_OVERLAY_NAME}"
        exit 1
    }
    log_info "Placed Swift overlay at ${SWIFT_OVERLAY_REL}"
}

if [[ -e "${PRODUCT_DIR}/${SWIFT_OVERLAY_NAME}" ]]; then
    install_swift_overlay
else
    log_note "Swift overlay not in the product: ${SWIFT_OVERLAY_NAME}"
fi

# A symlink satisfies -e but not the check below: dyld opens the path at runtime and a relative
# link in the payload has no sibling file to reach.  This runs before STEP 2 so the build stops
# on the real defect rather than on the deletion STEP 2 would make of it.
verify_swift_overlay() {
    local payload="${PAYLOAD_DIR}/${SWIFT_OVERLAY_REL}"
    [[ -e "${PRODUCT_DIR}/${SWIFT_OVERLAY_NAME}" ]] || return 0
    if [[ -L "${payload}" ]]; then
        log_error "Payload has ${SWIFT_OVERLAY_REL} as a symlink; WebKit needs a regular file there."
        return 1
    fi
    if [[ ! -f "${payload}" ]]; then
        log_error "Payload is missing ${SWIFT_OVERLAY_REL}: the product has ${SWIFT_OVERLAY_NAME} but the package does not ship it."
        return 1
    fi
    log_info "Verified ${SWIFT_OVERLAY_REL} is a regular file in the payload."
}

verify_swift_overlay || exit 1

for item in "${recommended_items[@]}"; do
    if [[ -e "${PRODUCT_DIR}/${item}" ]]; then
        copy_item "${item}"
    elif item_is_already_covered_in_framework "${item}"; then
        log_info "${item} already covered via WebKit.framework subdirectory."
    else
        log_warn "recommended artifact not found: ${item}"
    fi
done

for item in "${ondemand_items[@]}"; do
    if [[ -e "${PRODUCT_DIR}/${item}" ]]; then
        copy_item "${item}"
    elif item_is_already_covered_in_framework "${item}"; then
        log_info "${item} already covered via WebKit.framework subdirectory."
    else
        log_note "on-demand artifact not found: ${item}"
    fi
done

# ══════════════════════════════════════════════════════════════
# STEP 2 — Resolve external/broken symlinks
# ══════════════════════════════════════════════════════════════
log_step "Resolving external/broken symlinks inside payload..."
while IFS= read -r -d '' link_path; do
    target_path="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "${link_path}")"
    if [[ ! -e "${target_path}" ]]; then
        log_warn "removing broken symlink: ${link_path} -> ${target_path}"
        rm "${link_path}"
        continue
    fi
    case "${target_path}" in
        "${PAYLOAD_REALPATH}"/*) continue ;;
    esac
    rm "${link_path}"
    ditto "${target_path}" "${link_path}"
done < <(find "${PAYLOAD_DIR}" -type l -print0)

# ══════════════════════════════════════════════════════════════
# STEP 3 — Prune non-runtime files
# ══════════════════════════════════════════════════════════════
log_step "Pruning non-runtime files..."
rm -rf "${PAYLOAD_DIR}/DerivedSources"
find "${PAYLOAD_DIR}" -type d \( -name Headers -o -name PrivateHeaders \) -prune -exec rm -rf {} +
find "${PAYLOAD_DIR}" -type f -name '*.tbd' -delete

# Move top-level .xpc bundles into WebKit.framework/XPCServices.
XPC_FALLBACK_DIR="${PAYLOAD_DIR}/${XPC_SERVICES}"
mkdir -p "${XPC_FALLBACK_DIR}"
while IFS= read -r -d '' top_level_xpc; do
    xpc_name="$(basename "${top_level_xpc}")"
    dst="${XPC_FALLBACK_DIR}/${xpc_name}"
    if [[ -L "${dst}" ]]; then
        rm -f "${dst}"; mv "${top_level_xpc}" "${dst}"; continue
    fi
    if [[ -e "${dst}" ]]; then
        rm -rf "${top_level_xpc}"; continue
    fi
    mv "${top_level_xpc}" "${dst}"
done < <(find "${PAYLOAD_DIR}" -mindepth 1 -maxdepth 1 -type d -name '*.xpc' -print0)

# ══════════════════════════════════════════════════════════════
# STEP 4 — Move dylibs to usr/lib
# ══════════════════════════════════════════════════════════════
log_step "Moving dylibs to ${INSTALL_USRLIB_DIR}..."
while IFS= read -r -d '' dylib; do
    base="$(basename "${dylib}")"
    if [[ "${base}" == "${SWIFT_OVERLAY_NAME}" ]]; then
        # The bundle-relative copy is the one WebKit loads.  A top-level copy
        # would only add a second file the loader never reads.
        log_note "Keeping ${base} inside WebKit.framework only; dropping the top-level copy."
        rm -f "${dylib}"
        continue
    fi
    cp -f "${dylib}" "${USRLIB_DIR}/${base}"
    rm -f "${dylib}"
done < <(find "${PAYLOAD_DIR}" -mindepth 1 -maxdepth 1 -type f -name '*.dylib' -print0)

# ══════════════════════════════════════════════════════════════
# Check the final layout: STEP 2 can discard a dangling link, and STEP 3
# replaces Xcode's ../../<service>.xpc link with the actual service bundle.
#
# The filetype is part of the check, not decoration: `file` prints "Mach-O" for
# an MH_DYLIB and for an MH_EXECUTE alike, and the two are not interchangeable.
# launchd launches a service's main program and refuses anything but MH_EXECUTE;
# dyld loads a framework's binary as a library and refuses an MH_EXECUTE in that
# role.  Both wrong shapes build and install, then fail on the device, so they
# have to stop here.
require_payload_binary() {
    local relative="$1" filetype="$2" binary="${PAYLOAD_DIR}/$1"
    if [[ ! -f "${binary}" || "${binary:A}" != "${PAYLOAD_REALPATH}/${relative}" ]] ||
        ! /usr/bin/file -b "${binary}" | grep -q 'Mach-O'; then
        log_error "Missing or invalid required payload binary: ${relative}"
        exit 1
    fi
    if ! python3 "${MACHO_LOAD_PATHS_TOOL}" filetype "${binary}" "${filetype}"; then
        log_error "Refusing to package ${relative}: it is not the required ${filetype}."
        exit 1
    fi
}

if [[ "${ROOTLESS}" == 1 ]]; then
    require_payload_binary "WebGPU.framework/WebGPU" MH_DYLIB
fi
for service in "${PRODUCT_DIR}/${ENHANCED_SECURITY}.xpc" "${PRODUCT_DIR}/${XPC_SERVICES}/${ENHANCED_SECURITY}.xpc"; do
    if [[ -e "${service}" || -L "${service}" ]]; then
        require_payload_binary "${XPC_SERVICES}/${ENHANCED_SECURITY}.xpc/${ENHANCED_SECURITY}" MH_EXECUTE
        break
    fi
done

# ══════════════════════════════════════════════════════════════
# STEP 5 — Rewrite framework load paths to @rpath
# ══════════════════════════════════════════════════════════════
# Runs after STEP 4 so every destination in the install table already exists,
# and before STEP 6 so the existing ldid pass re-signs the rewritten images.
# Editing a load command invalidates the existing LC_CODE_SIGNATURE: the
# command area of the shipped WebKit spans 8.8 KB, inside the code pages the
# signature hashes, so a rewrite that is not followed by a re-sign ships a
# broken seal.  Re-signing is ldid's job here rather than a hand-recomputed
# LC_CODE_SIGNATURE because ldid is already required and already runs over
# every Mach-O in this payload, and because the XPC services need their
# entitlements on the new seal.
#
# llvm-install-name-tool is not used: it rejects every image in this payload
# with "unsupported load command", and it has no way to leave a command it does
# not know alone.  Measured on the shipped payload, the rejected command is
# 0x1e (LC_SEGMENT_SPLIT_INFO) in WebKit.framework/WebKit and 0x27
# (LC_DYLD_ENVIRONMENT) in the XPC helpers.  LC_LAZY_LOAD_DYLIB is 0x20 and
# appears zero times in this payload, so it is not what stops that tool.  The
# rewrite is a small Mach-O reader below instead, which needs no tool beyond the
# python3 this script already requires.
log_step "Rewriting framework load paths to @rpath..."


write_macho_load_path_tool
python3 "${MACHO_LOAD_PATHS_TOOL}" rewrite "${DEB_ROOT}" "${PREFIX}"

# ══════════════════════════════════════════════════════════════
# STEP 6 — Sign Mach-O binaries and check the seals that ship
# ══════════════════════════════════════════════════════════════
# STEP 5 rewrites load commands, and the command area sits inside the pages the
# signature hashes, so that rewrite invalidates the seal and this pass is what
# gives every image a seal that covers its new bytes.  A re-sign is safe: it is
# not what decides whether the image loads.
#
# The order matters and is why the survey below sits here rather than earlier:
# it has to read the payload after STEP 5 and before the signing call, and the
# comparison has to read it after.  A survey placed before the rewrite reports
# the pre-rewrite signatures, then the rewrite breaks the seal, and the check
# goes green on an image that is now broken.
#
# Measured on the device 2026-11-25, all under `jbctl proc_set_debugged <pid>`:
#   installed WebGPU, Apple linker signature, alone ......... FAILED symbol error
#   rcodesign-signed WebGPU, alone ......................... FAILED symbol error
#   installed WebGPU, opened after JavaScriptCore .......... LOADED
#   rcodesign-signed WebGPU, opened after JavaScriptCore ... LOADED
#   WebGPU with LC_CODE_SIGNATURE stripped, authorized ..... FAILED
#   WebGPU with LC_CODE_SIGNATURE stripped, unauthorized ... FAILED
# Two conditions decide it, and the signature shape is neither: the loading
# process must be authorized, and the images must be opened in dependency order
# starting at JavaScriptCore, because WebCore and WebKit need WTF symbols that
# JavaScriptCore provides.  With all seven as-installed images opened that way,
# 7 of 7 loaded.  So "rewrite + re-sign" is necessary here but not sufficient:
# this package is not loadable on its own, and the authorization step belongs to
# the tweak that launches the host process, not to this script.
#
# Outside an authorized process admission is keyed on the cdhash, and this pass
# changes it.  Measured then: libiosexec.1.dylib loaded from its own path and
# from a byte-identical copy elsewhere with the same cdhash, and failed with
# "code signature invalid" as soon as one copy was re-signed.  That is why the
# comparison below prints the cdhashes this run produced instead of assuming the
# old ones still describe the payload.
#
# What this step must not do is fail silently.  Before this change it ran `ldid
# -S` over every image with no post-condition at all, and the shipped payload
# carried Apple's original SHA-1 signatures, so a signing pass that did nothing
# was indistinguishable from one that worked.  The survey brackets the pass and
# the comparison fails on the three shapes that cannot ship: no signature, a
# seal that does not cover the file, and a seal this pass removed.
SIGNATURE_TOOL="${SCRIPT_DIR}/macho-code-signature.py"
SIGNATURE_BEFORE="${WORK_DIR}/signature-before.txt"
python3 "${SIGNATURE_TOOL}" survey "${DEB_ROOT}" > "${SIGNATURE_BEFORE}"
log_step "Signing Mach-O binaries with ${SIGNER}..."

WEBKIT_PROCESS_ENTITLEMENTS="${SOURCE_DIR}/Source/WebKit/Scripts/process-entitlements.sh"
JSC_PROCESS_ENTITLEMENTS="${SOURCE_DIR}/Source/JavaScriptCore/Scripts/process-entitlements.sh"
ENTITLEMENTS_WORK_DIR="${WORK_DIR}/entitlements"
mkdir -p "${ENTITLEMENTS_WORK_DIR}"

entitlements_script_for_binary() {
    local rel="$1"
    case "${rel}" in
        JavaScriptCore.framework/Helpers/jsc) echo "${JSC_PROCESS_ENTITLEMENTS}" ;;
        WebKit.framework/XPCServices/*.xpc/*|WebKit.framework/Daemons/webpushd|WebKit.framework/Daemons/adattributiond)
            echo "${WEBKIT_PROCESS_ENTITLEMENTS}" ;;
        *) echo "" ;;
    esac
}

product_name_for_binary() {
    local binary="$1" rel="$2"
    case "${rel}" in
        JavaScriptCore.framework/Helpers/jsc) echo "jsc" ;;
        WebKit.framework/XPCServices/*.xpc/*) basename "$(dirname "${binary}")" .xpc ;;
        WebKit.framework/Daemons/*)           basename "${binary}" ;;
        *) echo "" ;;
    esac
}

sign_macho() {
    local binary="$1"
    local rel="${binary#${PAYLOAD_DIR}/}"
    # Also handle binaries living under USRLIB_DIR.
    if [[ "${rel}" == "${binary}" ]]; then
        rel="${binary#${DEB_ROOT}/}"
    fi

    local entitlements_script product_name entitlements_path
    entitlements_script="$(entitlements_script_for_binary "${rel}")"
    product_name="$(product_name_for_binary "${binary}" "${rel}")"
    entitlements_path=""

    if [[ -n "${entitlements_script}" && -n "${product_name}" && -x "${entitlements_script}" ]]; then
        entitlements_path="${ENTITLEMENTS_WORK_DIR}/${rel//\//_}.entitlements"
        if ! WK_PLATFORM_NAME=iphoneos PRODUCT_NAME="${product_name}" WK_PROCESSED_XCENT_FILE="${entitlements_path}" "${entitlements_script}" >/dev/null 2>&1; then
            log_warn "failed to generate entitlements for ${rel}; signing without explicit entitlements."
            entitlements_path=""
        fi
    fi

    if [[ "${SIGNER}" == "ldid" ]]; then
        if [[ -n "${entitlements_path}" && -f "${entitlements_path}" ]]; then
            ldid "-S${entitlements_path}" "${binary}"
        else
            ldid -S "${binary}"
        fi
    else
        # rcodesign takes an output path rather than editing in place.  It keeps
        # the existing code identifier and entitlements when the input already
        # carries them, which is what the XPC services need.
        local resigned="${ENTITLEMENTS_WORK_DIR}/resigned"
        rm -f "${resigned}"
        if [[ -n "${entitlements_path}" && -f "${entitlements_path}" ]]; then
            rcodesign sign --entitlements-xml-file "${entitlements_path}" "${binary}" "${resigned}"
        else
            rcodesign sign "${binary}" "${resigned}"
        fi
        # A signer that exits 0 without writing its output has to fail here, or the
        # comparison below reads an untouched image and reports a clean pass.
        if [[ ! -f "${resigned}" ]]; then
            log_error "rcodesign reported success but wrote no output for ${rel}"
            exit 1
        fi
        mv -f "${resigned}" "${binary}"
    fi
}

while IFS= read -r -d '' candidate; do
    if /usr/bin/file -b "${candidate}" | grep -q 'Mach-O'; then
        sign_macho "${candidate}"
    fi
done < <(find "${DEB_ROOT}" -type f -print0)

# This is the post-condition the step never had.  It fails on an image the
# package would ship unsigned or with a seal that does not cover it, which is
# how a signing pass that did nothing, or that ran after STEP 5's rewrite without
# resealing, becomes visible.  A changed cdhash is printed rather than failed:
# STEP 5's rewrite necessarily changes it, and under `proc_set_debugged` a
# re-signed image loads.
if ! signature_report="$(python3 "${SIGNATURE_TOOL}" compare --before "${SIGNATURE_BEFORE}" "${DEB_ROOT}")"; then
    log_error "Signing did not leave every image with a seal that covers it."
    log_error "The package would ship images the device rejects, so the run stops here."
    exit 1
fi

# grep -c exits 1 when it counts nothing, and the whole script runs under
# `set -e`, so the count is normalised instead of letting an empty report abort
# the run: a pass that changed no cdhash is the case this check exists to report.
resigned_count="$(printf '%s\n' "${signature_report}" | grep -c '^resigned' || true)"
if [[ "${resigned_count}" -gt 0 ]]; then
    log_info "${resigned_count} image(s) carry a new signature after STEP 5's rewrite."
    # `path` is tied to PATH in zsh, so the loop variable must not be called that.
    printf '%s\n' "${signature_report}" | while IFS=$'\t' read -r kind image_rel old_cdhash new_cdhash; do
        [[ "${kind}" == "resigned" ]] || continue
        log_note "  ${image_rel}  ${old_cdhash} -> ${new_cdhash}"
    done
fi

# ══════════════════════════════════════════════════════════════
# STEP 7 — Verify the shipped load paths
# ══════════════════════════════════════════════════════════════
# This runs on the bytes that will be shipped, after the re-sign, so it also
# catches a signing step that put a system path back.  The positive signal is
# "the file was identified as a Mach-O and its hit count is 0", never "rabin2
# printed nothing": rabin2 -l exits 0 with an empty stdout and an error on
# stderr for a file it cannot parse.
log_step "Verifying no Mach-O loads a system framework path..."
python3 "${MACHO_LOAD_PATHS_TOOL}" verify "${DEB_ROOT}" "${PREFIX}"
fi

# ══════════════════════════════════════════════════════════════
# STEP 8 — Generate DEBIAN metadata
# ══════════════════════════════════════════════════════════════
# Shared by both pipelines, so payload mode runs it as its 5th step and prints
# [5/7]. The heading keeps product mode's number; see the step-label note above.
log_step "Generating DEBIAN control files..."
DEBIAN_DIR="${DEB_ROOT}/DEBIAN"
mkdir -p "${DEBIAN_DIR}"

# Calculate installed size (in KiB).
INSTALLED_SIZE="$(du -sk "${DEB_ROOT}" | awk '{print $1}')"

ROOTLESS_DEPENDS=""
if [[ "${ROOTLESS}" == 1 ]]; then
    ROOTLESS_DEPENDS=", coreutils"
fi
cat > "${DEBIAN_DIR}/control" <<CTRL
Package: ${PACKAGE_ID}
Name: ${PACKAGE_NAME}
Version: ${PACKAGE_VERSION}
Architecture: ${PACKAGE_ARCH}
Maintainer: ${PACKAGE_AUTHOR}
Depends: firmware (>= ${MINIMUM_FIRMWARE})${ROOTLESS_DEPENDS:-}
Section: System
Priority: optional
Installed-Size: ${INSTALLED_SIZE}
Description: ${PACKAGE_DESCRIPTION}
CTRL

write_hook_header() {
    if [[ "${ROOTLESS}" == 1 ]]; then
        printf '#!%s/usr/bin/sh\n' "${PREFIX}"
    else
        printf '#!/bin/sh\n'
    fi
    printf 'set -e\nROOTLESS=%s\n' "${ROOTLESS}"
    if [[ "${ROOTLESS}" == 1 ]]; then
        # dpkg runs maintainer scripts with PATH=/usr/bin:/bin:/usr/sbin:/sbin, which holds no
        # jailbreak root, so sh and python3 under ${PREFIX} are unreachable without this export.
        # The inherited PATH stays on the end, which keeps a dpkg that already names the jailbreak
        # intact. packaging/override/DEBIAN/postinst exports the same leading value.
        printf 'export PATH="%s/usr/bin:%s/usr/sbin:%s/bin:%s/sbin:${PATH:-}"\n' \
            "${PREFIX}" "${PREFIX}" "${PREFIX}" "${PREFIX}"
    fi
    printf 'FRAMEWORKS_DIR="${DPKG_ROOT:-}%s"\n' "${INSTALL_FRAMEWORKS_DIR}"
    printf 'USRLIB_DIR="${DPKG_ROOT:-}%s"\n' "${INSTALL_USRLIB_DIR}"
    printf 'override="${DPKG_ROOT:-}%s"\n' "${INSTALL_OVERRIDE_DIR}"
    cat <<'HOOK'
frameworks='WebKit WebCore JavaScriptCore WebKitLegacy WebGPU'
libraries='libwebrtc.dylib libANGLE-shared.dylib'
# os.path.realpath and os.stat().st_dev/.st_ino read the same on a GNU and a BSD host, and python3
# is already at /var/jb/usr/bin/python3, so one interpreter replaces `realpath -m` and `stat -c`.
init_owner() {
    canonical_parent=$(python3 -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "${override%/*}")
    override="$canonical_parent/${override##*/}"
    marker="$override.deb-owner"
}
owner_key() {
    printf '%s\n%s\n' "${DPKG_MAINTSCRIPT_PACKAGE:-com.82flex.custom-webkit}" "$override"
}
owner_record() {
    owner_key
    python3 -c 'import os, sys; i = os.stat(sys.argv[1]); print("%d:%d" % (i.st_dev, i.st_ino))' "${1:-$override}"
}
owned() {
    [ ! -L "$override" ] && [ -d "$override" ] &&
        [ ! -L "$marker" ] && [ -f "$marker" ] &&
        [ "$(cat "$marker")" = "$(owner_record)" ]
}
clear_owner_remnant() {
    if [ ! -e "$override" ] && [ ! -L "$override" ] &&
        [ ! -L "$marker" ] && [ -f "$marker" ] &&
        [ "$(head -n 2 "$marker")" = "$(owner_key)" ]; then
        rm "$marker"
    fi
}
HOOK
}

write_hook_header > "${DEBIAN_DIR}/postinst"
cat >> "${DEBIAN_DIR}/postinst" <<'POSTINST'
[ "${1:-}" = configure ] || exit 0

ensure_link() {
    target=$1 path=$2
    if [ -L "$path" ]; then
        [ "$(readlink "$path")" != "$target" ] || return 0
        rm "$path"
    fi
    if [ -e "$path" ] || [ -L "$path" ]; then
        printf 'Leaving unmanaged WebKit override entry untouched: %s\n' "$path" >&2
        return 1
    fi
    ln -s "$target" "$path"
}

if [ "$ROOTLESS" = 1 ]; then
    missing=0
    for name in $frameworks; do
        binary="$FRAMEWORKS_DIR/$name.framework/$name"
        if [ ! -f "$binary" ]; then
            printf 'Missing required WebKit framework binary: %s\n' "$binary" >&2
            missing=1
        fi
    done
    [ "$missing" = 0 ] || exit 1
    init_owner
    clear_owner_remnant
    if ! owned; then
        if [ -e "$marker" ] || [ -L "$marker" ]; then
            printf 'Conflicting WebKit override ownership record: %s\n' "$marker" >&2
            exit 1
        fi
        if [ -e "$override" ] || [ -L "$override" ]; then
            printf 'WebKit override path is unmanaged: %s\nAfter reviewing its contents, move it aside and retry: mv "%s" "%s.manual-backup.$(date +%%s)"\n' \
                "$override" "$override" "$override" >&2
            exit 1
        fi
        (
            # mktemp, ln and mv are the BSD ones on a device unless the jailbreak PATH is
            # exported, so this uses only options both implementations take.  The two existence
            # checks above are what keep the publish from landing on an existing override: the
            # no-clobber flags cover a file or symlink destination, while `mv -n` onto an existing
            # directory would move the staging tree inside it, and `ln` into a directory would
            # create a link there.  `owned` is the backstop: were either to happen, the record
            # names the staging directory's own device and inode, so the check fails and configure
            # exits non-zero instead of reporting a publish it did not get.
            transaction=$(mktemp -d "$override.deb-stage.XXXXXXXX")
            trap 'rm -rf -- "$transaction"' EXIT
            mkdir -m 0755 "$transaction/override"
            (umask 077; owner_record "$transaction/override" > "$transaction/owner")
            ln "$transaction/owner" "$marker"
            mv -n "$transaction/override" "$override"
            owned || { printf 'Could not publish WebKit override: %s\n' "$override" >&2; exit 1; }
        )
    fi
    for name in "$override/usr" "$override/usr/lib"; do
        [ ! -L "$name" ] || { printf 'Unexpected symlink: %s\n' "$name" >&2; exit 1; }
        [ -d "$name" ] || mkdir -m 0755 "$name"
    done
    for name in $frameworks; do
        [ -d "$FRAMEWORKS_DIR/$name.framework" ] || continue
        ensure_link "../Frameworks/$name.framework" "$override/$name.framework"
    done
    for name in $libraries; do
        [ -f "$USRLIB_DIR/$name" ] || continue
        ensure_link "../../../../usr/lib/$name" "$override/usr/lib/$name"
    done
fi

# Fix ownership (root:wheel).
chown -R 0:0 "${FRAMEWORKS_DIR}/WebKit.framework" 2>/dev/null || true
chown -R 0:0 "${FRAMEWORKS_DIR}/WebCore.framework" 2>/dev/null || true
chown -R 0:0 "${FRAMEWORKS_DIR}/WebKitLegacy.framework" 2>/dev/null || true
chown -R 0:0 "${FRAMEWORKS_DIR}/JavaScriptCore.framework" 2>/dev/null || true

# Trigger uicache refresh if available.
if command -v uicache >/dev/null 2>&1; then
    uicache --all 2>/dev/null || true
fi

exit 0
POSTINST
chmod 0755 "${DEBIAN_DIR}/postinst"

write_hook_header > "${DEBIAN_DIR}/prerm"
cat >> "${DEBIAN_DIR}/prerm" <<'PRERM'
[ "$ROOTLESS" = 1 ] && [ "${1:-}" = remove ] || exit 0
init_owner
clear_owner_remnant
if ! owned; then
    if [ -e "$override" ] || [ -L "$override" ]; then
        printf 'Leaving unmanaged WebKit override untouched: %s\n' "$override" >&2
    fi
    exit 0
fi

remove_link() {
    if [ -L "$1" ]; then
        rm "$1"
    fi
}
for name in $frameworks; do
    remove_link "$override/$name.framework"
done
if [ ! -L "$override/usr" ] && [ ! -L "$override/usr/lib" ]; then
    for name in $libraries; do
        remove_link "$override/usr/lib/$name"
    done
    rmdir "$override/usr/lib" "$override/usr" 2>/dev/null || true
fi
if rmdir "$override" 2>/dev/null; then
    rm "$marker"
else
    printf 'Leaving remaining contents in %s; ownership record retained for retry\n' "$override" >&2
fi
exit 0
PRERM
chmod 0755 "${DEBIAN_DIR}/prerm"

# ── Ensure directory permissions are correct for dpkg-deb ────
find "${DEB_ROOT}" -type d -exec chmod 0755 {} +
# Binaries need 0755; other files 0644.
find "${DEB_ROOT}" -type f -print0 | while IFS= read -r -d '' f; do
    if /usr/bin/file -b "${f}" | grep -q 'Mach-O'; then
        chmod 0755 "${f}"
    else
        chmod 0644 "${f}"
    fi
done
# Maintainer scripts must be executable.
chmod 0755 "${DEBIAN_DIR}/postinst" "${DEBIAN_DIR}/prerm"
# A symbolic link is matched by neither pass above, so its own mode reaches the tar
# header.  On this host lstat reports 0777 for every link whatever its mode, but a
# filesystem that stores link modes hands the run's umask through: the same tree
# under umask 022, 077 and 002 then packs three different modes.  -h is mandatory:
# a chmod without it follows the link and edits its target, and the payload holds
# links whose targets are absent on the packaging host, where chmod exits non-zero
# for each of them and `find -exec` turns that into a failed step.  0777 matches
# what lstat reports for a link on this host, so pinning it changes no byte here.
find "${DEB_ROOT}" -type l -exec chmod -h 0777 {} +
# Every staged entry carries the mtime it had in the product tree, and that value
# goes into the tar header: this is what made two builds two seconds apart differ
# in 26 data.tar entries.  Stamping the whole tree with the epoch replaces both the
# clamp dpkg-deb applies and the entries it leaves alone.
# This runs in python3 rather than `touch -h -d "@$SOURCE_DATE_EPOCH"` because that
# spelling is GNU-only.  macOS /usr/bin/touch takes only the ISO 8601 form and exits 1
# with "out of range or illegal time specification" on an @-epoch, and the only caller
# of this script is the macOS "Package rootless deb" step, which gets no coreutils on
# PATH.  os.utime with follow_symlinks=False is the same call on GNU and BSD and keeps
# the no-dereference behaviour: without it the link's own mtime is left alone and each
# of the six staged links fails on a target that is absent on the packaging host.
python3 - "${DEB_ROOT}" "${SOURCE_DATE_EPOCH}" <<'STAMP'
import os
import sys

root, epoch = sys.argv[1], int(sys.argv[2])
stamp = epoch * 10**9
# os.walk does not descend into a linked directory without followlinks, and it lists
# one in dirnames, so collecting both names covers every entry including the root.
paths = [root]
for directory, directories, files in os.walk(root):
    for name in directories + files:
        paths.append(os.path.join(directory, name))
for path in paths:
    os.utime(path, ns=(stamp, stamp), follow_symlinks=False)
STAMP

# ══════════════════════════════════════════════════════════════
# STEP 9 — Build .deb
# ══════════════════════════════════════════════════════════════
# Shared by both pipelines, so payload mode runs it as its 6th step and prints
# [6/7]. The heading keeps product mode's number; see the step-label note above.
log_step "Building .deb package..."
# com.82flex.custom-webkit 620.2.4-20261126231806 shipped with none of these
# markers. Scan the staged binary in both build modes so an old product or
# repackaged payload cannot silently ship without the helper-spawn code again.
WEBKIT_BINARY="${PAYLOAD_DIR}/WebKit.framework/WebKit"
# WK_HELPER_LAUNCH_MODE is shared by both patches and cannot prove either side.
UI_SPAWN_MARKER='posix_spawnattr_set_registered_ports_np'
HELPER_CLIENT_MARKER='Exiting: no XPC client connection from registered ports'
# The helper survives JSC initialization only because the UI marks it debugged
# after posix_spawn.  This format string is emitted by the RELEASE_LOG_ERROR in
# markHelperDebuggable(), so finding it proves that call is compiled in.
DEBUG_MARK_MARKER='Could not mark helper %d debugged'
MISSING_SPAWN_MARKERS=()
if ! LC_ALL=C grep -aFq -- "${UI_SPAWN_MARKER}" "${WEBKIT_BINARY}"; then
    MISSING_SPAWN_MARKERS+=("UI: ${UI_SPAWN_MARKER}")
fi
if ! LC_ALL=C grep -aFq -- "${HELPER_CLIENT_MARKER}" "${WEBKIT_BINARY}"; then
    MISSING_SPAWN_MARKERS+=("helper: ${HELPER_CLIENT_MARKER}")
fi
if ! LC_ALL=C grep -aFq -- "${DEBUG_MARK_MARKER}" "${WEBKIT_BINARY}"; then
    MISSING_SPAWN_MARKERS+=("debug-mark: ${DEBUG_MARK_MARKER}")
fi
if (( ${#MISSING_SPAWN_MARKERS[@]} )); then
    log_error "Could not confirm every helper-spawn marker in ${WEBKIT_BINARY}. Missing: ${(j:; :)MISSING_SPAWN_MARKERS}. Searched for: ${UI_SPAWN_MARKER}; ${HELPER_CLIENT_MARKER}; ${DEBUG_MARK_MARKER}"
    exit 1
fi
mkdir -p "$(dirname "${OUTPUT_DEB}")"
ARCHIVE_WORK_DIR="$(mktemp -d "$(dirname "${OUTPUT_DEB}")/.webkit-deb-output.XXXXXX")"
STAGED_DEB="${ARCHIVE_WORK_DIR}/$(basename "${OUTPUT_DEB}")"
COPYFILE_DISABLE=1 dpkg-deb --build --root-owner-group -Zgzip "${DEB_ROOT}" "${STAGED_DEB}"

if [[ ! -f "${STAGED_DEB}" || ! -s "${STAGED_DEB}" ]]; then
    log_error "dpkg-deb did not produce an archive for: ${OUTPUT_DEB}"
    exit 1
fi

DEB_SIZE="$(du -sh "${STAGED_DEB}" | awk '{print $1}')"

if [[ "${MODE}" == "payload" ]]; then
    # ── PAYLOAD STEP 7 — Read the package back and check the shipped bytes ──
    # The rewrite ran on ${DEB_ROOT}, and dpkg-deb wrote that tree into the archive.
    # Reading the archive back is what proves the .deb carries the rewritten images
    # rather than the ones that went in: a packaging step that took a different
    # source, or a copy that missed a file, fails here instead of on the device.
    log_step "Unpacking the package and checking the rewritten bytes..."
    VERIFY_DIR="${WORK_DIR}/verify"
    mkdir -p "${VERIFY_DIR}"
    dpkg-deb -x "${STAGED_DEB}" "${VERIFY_DIR}"
    python3 "${REWRITER}" verify "${VERIFY_DIR}" --prefix "${PREFIX-/var/jb}"
    # The images in the package must be byte-identical to the ones that were
    # rewritten. A digest per image is the reading that says so.
    python3 - "${DEB_ROOT}" "${VERIFY_DIR}" "${PREFIX-/var/jb}" <<'SELFCHECK'
import hashlib, os, sys

built, unpacked, prefix = sys.argv[1], sys.argv[2], sys.argv[3]
IMAGES = (
    "Library/Frameworks/JavaScriptCore.framework/JavaScriptCore",
    "Library/Frameworks/WebCore.framework/WebCore",
    "Library/Frameworks/WebKitLegacy.framework/WebKitLegacy",
    "Library/Frameworks/WebGPU.framework/WebGPU",
    "usr/lib/libwebrtc.dylib",
    "usr/lib/libANGLE-shared.dylib",
    "Library/Frameworks/WebKit.framework/WebKit",
)
def digest(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()
different = []
for relative in IMAGES:
    path = (prefix + "/" + relative).lstrip("/")
    left, right = os.path.join(built, path), os.path.join(unpacked, path)
    if not os.path.exists(left) or not os.path.exists(right):
        different.append("%s: missing on one side" % relative)
        continue
    if digest(left) != digest(right):
        different.append("%s: %s != %s" % (relative, digest(left)[:16], digest(right)[:16]))
    else:
        print("  %s: sha256 %s, identical in the package" % (relative, digest(left)[:16]))
if different:
    for line in different:
        print("Error: %s" % line, file=sys.stderr)
    sys.exit(1)
print("  all seven images in the .deb are the bytes the rewrite produced")
SELFCHECK
fi

python3 -c 'import os,sys; os.replace(sys.argv[1], sys.argv[2])' "${STAGED_DEB}" "${OUTPUT_DEB}"
log_success "Done.  Package created (${DEB_SIZE}): ${OUTPUT_DEB}"
log_info "Install on device:  dpkg -i $(basename "${OUTPUT_DEB}")"
log_info "Remove from device: dpkg -r ${PACKAGE_ID}"
