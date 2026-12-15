#!/usr/bin/env bash
#
# check-swift-driver-accepts-tree-flags.sh — refuse a build whose Swift driver
# cannot parse a flag the fetched tree puts on every Swift compile.
#
# Configurations/CommonBase.xcconfig at the 626 commit
# 2c78fb2b073dfc40602c0080f4707063b543b8d0 assigns
#
#   WK_SWIFT_MEMORY_SAFETY_FLAGS = -strict-memory-safety \
#     -enable-experimental-feature Lifetimes \
#     -enable-experimental-feature LifetimeDependence \
#     -enable-experimental-feature ImportNonPublicCxxMembers;
#
# and pastes the value into OTHER_SWIFT_FLAGS, so every Swift target receives it.
# -strict-memory-safety first exists in Swift 6.2: swiftlang/swift release/6.2
# defines strict_memory_safety in include/swift/Option/Options.td, and release/6.1
# carries no occurrence of that name. The Swift 6.1 driver in Xcode 16.4 therefore
# rejects it while parsing its own arguments, exiting non-zero after printing the
# single line
#
#   error: Driver threw unknown argument: '-strict-memory-safety' without
#   emitting errors.
#
# with no frontend diagnostic beside it. CI run 49386402332 built that commit with
# the default xcode input Xcode_16.4 and spent 44m32s in Build before the first
# Swift target, JavaScriptCore, died on exactly that line. The line existed only in
# diagnostics/build.log, which is where the Build step sends all build output while
# tailing 60 lines of it into the job log.
#
# Comparing the selected Xcode version against a minimum would be a proxy for this
# question and would rot the moment either side changes which flags it knows, so
# this script asks the driver itself: it reads the flags out of the fetched tree and
# runs the selected Xcode's swiftc over a one-line Swift file once per flag. That
# costs a few seconds where the build cost three quarters of an hour.
#
# The flags are read, never listed here, so a tree that drops, renames or extends the
# assignment keeps working. Each group is passed to swiftc exactly as the tree spells
# it: a token starting with `-` opens a group and every token after it that does not
# start with `-` is that flag's argument, which is what keeps
# `-enable-experimental-feature Lifetimes` together.
#
# The value is read from the assignment's own line, joined across trailing backslashes
# first, so a tree that reflows the flags onto several physical lines still has every one
# of them tested. The 626 file spells them on one line; the suite's
# case_continuation_lines pins the joined read.
#
# WK_SWIFT_MEMORY_SAFETY_ERROR_FLAGS is not read. It is a different setting, the tree
# pastes both into OTHER_SWIFT_FLAGS, and only the tracked assignment decides what this
# script proves.
#
# A tree with no Configurations/CommonBase.xcconfig, or with no unconditional
# WK_SWIFT_MEMORY_SAFETY_FLAGS assignment, prints SKIP and exits 0: every tag that
# predates the setting sets no flag this script could test. A conditional assignment
# (`WK_SWIFT_MEMORY_SAFETY_FLAGS[sdk=iphoneos*] = ...`) is left alone for the reason
# the xcconfig states it conditionally: the condition decides whether a build receives
# the flag, so a refusal here would reject a build the condition never reaches.
#
# The probe is compiled against the iPhoneOS SDK and target triple the build itself compiles for.
# Both are needed and neither is a substitute for the other: in swiftlang/swift's
# lib/Frontend/CompilerInvocation.cpp the constructor sets the triple from
# llvm::sys::getDefaultTargetTriple() (:59), only `-target` overrides it (:1745, applied :1864), and
# `-sdk` sets nothing but the search path (:2779, Opts.setSDKPath into SearchPathOpts). A probe
# given `-sdk` alone therefore still compiles for the host triple, finds no standard library there,
# and answers a question nobody asked.
#
# CI run 49471934664 passed neither option, so swiftc took the host target
# arm64-apple-macosx27.0.0, printed
#
#   <unknown>:0: error: unable to load standard library for target 'arm64-apple-macosx27.0.0'
#
# once per flag and exited non-zero, and this script read all four flags as rejected. No line named
# a flag, because the probe never reached one. Passing only -sdk reproduces that run exactly, which
# is why the triple is computed here rather than left to the driver.
#
# The SDK comes from --sdk or from `xcrun --sdk iphoneos --show-sdk-path`. The triple is
# `arm64-apple-ios<version>`, and its version is read from the SDK directory name, which carries the
# version xcodebuild compiles against: `iPhoneOS26.2.sdk` yields `arm64-apple-ios26.2`. The
# version is read rather than written here, so a later SDK answers for itself, and taking it from
# the SDK rather than from a flag keeps the triple on the same toolchain as the standard library
# the driver will load. arm64 is the arch the workflow builds (`WK_BUILD_ARCH: arm64e` selects a
# variant of the same architecture family, and swift's own triple for 64-bit device builds is
# arm64).
#
# A baseline run with no tree flag therefore goes first:
# `swiftc -target <triple> -sdk <path> -typecheck <probe>`. When it fails, the probe itself does
# not compile with this driver, SDK and triple, which is a question about the environment rather
# than about the tree, so the script names and quotes that run, prints the exact invocation, and
# exits 1 without reporting any flag.
#
# Usage:
#   scripts/check-swift-driver-accepts-tree-flags.sh --worktree <WebKit checkout> \
#       [--swiftc <path>] [--sdk <path>]
#
# --swiftc defaults to the swiftc that `xcrun -f swiftc` resolves, which is the one the
# selected Xcode installs; the argument exists so a suite can substitute a recording
# stub, and so a caller can name a driver directly. --sdk exists for the same reason: a
# suite passes a directory in place of an installed SDK, and a caller can pin the SDK a
# probe should use. The triple is derived from that directory's name and takes no
# argument of its own, so there is one source to keep correct rather than two.
#
# Exit status is 0 when every flag is accepted or the tree sets none, 1 when a flag is
# rejected or the invocation cannot decide, and 2 on a usage error.
set -euo pipefail

script_name="$(basename "$0")"

usage() {
    cat <<EOF
Usage: ${script_name} --worktree <WebKit checkout> [--swiftc <path>] [--sdk <path>]

  --worktree  the fetched WebKit tree whose Configurations/CommonBase.xcconfig
              names the flags (a tree without that file, or without the assignment,
              prints SKIP and exits 0)
  --swiftc    the Swift driver to ask; defaults to \`xcrun -f swiftc\`
  --sdk       the SDK to compile the probe against; defaults to
              \`xcrun --sdk iphoneos --show-sdk-path\`, which is the SDK the build uses.
              Its version half (iPhoneOS26.2.sdk) also names the -target triple, which is
              why this one argument has to be the SDK the build really compiles against

The probe is compiled with -target arm64-apple-ios<version> and -sdk <path>: -sdk only sets
search paths, and the driver's triple comes from -target.
Always runs the probe once with no flag first, and stops with an error naming that run
when it does not compile, because a probe that cannot compile says nothing about a flag.
Prints OK or FAIL per flag, naming the driver and the flag on failure.
EOF
}

fail() {
    echo "::error::$*"
    exit 1
}

worktree=""
swiftc=""
sdk=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --worktree)
            worktree="${2:?missing value for --worktree}"
            shift 2
            ;;
        --swiftc)
            swiftc="${2:?missing value for --swiftc}"
            shift 2
            ;;
        --sdk)
            sdk="${2:?missing value for --sdk}"
            shift 2
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "${script_name}: unknown argument: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

[ -n "$worktree" ] || { echo "${script_name}: --worktree is required" >&2; usage >&2; exit 2; }

# A worktree that is not on disk is a caller mistake, not a tree property, so it fails
# rather than skipping: a mistyped path must not read as "this tree sets no flags".
[ -d "$worktree" ] || fail "${worktree} is not a directory, so the flags the fetched tree sets cannot be read"

xcconfig="$worktree/Configurations/CommonBase.xcconfig"
if [ ! -f "$xcconfig" ]; then
    echo "SKIP: ${xcconfig} does not exist, so this tree sets no Swift flag this script could test"
    exit 0
fi

# The unconditional assignment only; a `WK_SWIFT_MEMORY_SAFETY_FLAGS[...]` line opens a
# bracket after the name and is not matched here. A value continued with a trailing
# backslash is joined first, because reading one physical line would test the flags above
# the break and silently skip the rest.
assignment="$(awk '
    /^WK_SWIFT_MEMORY_SAFETY_FLAGS[[:space:]]*=/ {
        line = $0
        while (line ~ /\\[[:space:]]*$/) {
            sub(/\\[[:space:]]*$/, "", line)
            if ((getline continued) <= 0) break
            line = line " " continued
        }
        print line
        exit
    }
' "$xcconfig")"
if [ -z "$assignment" ]; then
    echo "SKIP: ${xcconfig} assigns no WK_SWIFT_MEMORY_SAFETY_FLAGS, so this tree sets no flag to test"
    exit 0
fi

value="${assignment#*=}"
# The value ends at the terminating semicolon; anything after it is a comment.
value="${value%%;*}"
read -r -a tokens <<< "$value"

groups=()
current=""
untested=()
for token in ${tokens[@]+"${tokens[@]}"}; do
    case "$token" in
        '$('*)
            # A flag spelled through an xcconfig variable cannot be resolved from this
            # file alone, and passing the literal to swiftc would report a rejection the
            # build never sees.
            untested+=("$token")
            ;;
        -*)
            [ -z "$current" ] || groups+=("$current")
            current="$token"
            ;;
        *)
            if [ -z "$current" ]; then
                fail "${xcconfig} assigns WK_SWIFT_MEMORY_SAFETY_FLAGS a value that starts with '${token}', which is not a flag"
            fi
            current="${current} ${token}"
            ;;
    esac
done
[ -z "$current" ] || groups+=("$current")

if [ "${#untested[@]}" -gt 0 ]; then
    for token in "${untested[@]}"; do
        echo "note: ${token} in WK_SWIFT_MEMORY_SAFETY_FLAGS expands to a value this file does not spell, so it is not tested"
    done
fi

if [ "${#groups[@]}" -eq 0 ]; then
    echo "SKIP: ${xcconfig} assigns WK_SWIFT_MEMORY_SAFETY_FLAGS no flag, so there is nothing to test"
    exit 0
fi

if [ -z "$swiftc" ]; then
    swiftc="$(xcrun -f swiftc 2>/dev/null)" \
        || fail "xcrun -f swiftc named no driver, so the Swift driver the selected Xcode installs cannot be asked; pass --swiftc"
fi
[ -x "$swiftc" ] || fail "${swiftc} is not executable, so the Swift driver cannot be asked"

# Resolved here rather than beside --swiftc, so a tree that sets no flag needs neither xcrun nor an
# SDK: the SKIP paths above return before this line.
sdk_command="xcrun --sdk iphoneos --show-sdk-path"
if [ -z "$sdk" ]; then
    # Empty output counts as failure: an xcrun that exits 0 and prints nothing names no SDK, and
    # reading that as a path would blame a flag for a missing SDK.
    sdk="$(xcrun --sdk iphoneos --show-sdk-path 2>/dev/null)" \
        || fail "\`${sdk_command}\` named no SDK, so the SDK the build compiles against cannot be resolved and the probe cannot decide whether ${xcconfig}'s flags are accepted; pass --sdk"
    [ -n "$sdk" ] || fail "\`${sdk_command}\` named no SDK, so the SDK the build compiles against cannot be resolved and the probe cannot decide whether ${xcconfig}'s flags are accepted; pass --sdk"
fi
[ -d "$sdk" ] || fail "${sdk} is not a directory, so it cannot be the SDK the probe compiles against; pass --sdk with the path \`${sdk_command}\` prints"
sdk_name="$(basename "$sdk")"

# The triple, read off the SDK directory name: iPhoneOS26.2.sdk holds the version xcodebuild
# compiles against. -sdk alone would leave the probe on the host triple, so this is the half that
# decides which standard library the driver loads; see the header for the source lines.
ios_version="$(printf '%s\n' "$sdk_name" | sed -n 's/^iPhoneOS\([0-9][0-9.]*\)\.sdk$/\1/p')"
[ -n "$ios_version" ] \
    || fail "${sdk_name} does not name an iPhoneOS SDK version, so the target triple the probe must compile for cannot be read from \`${sdk_command}\`; pass --sdk with a directory named iPhoneOS<version>.sdk"
target_triple="arm64-apple-ios${ios_version}"

# The path names the bundle that was selected, and --version names the driver inside it;
# both go into the failure so a reader sees which toolchain rejected which flag.
bundle="$(printf '%s\n' "$swiftc" | sed -n 's|.*/\([^/]*\.app\)/.*|\1|p' | head -1)"
driver_version="$("$swiftc" --version 2>&1 | head -1 || true)"
identity="${swiftc}"
if [ -n "$bundle" ]; then
    identity="${bundle} (${driver_version})"
elif [ -n "$driver_version" ]; then
    identity="${swiftc} (${driver_version})"
fi

probe_dir="$(mktemp -d "${TMPDIR:-/tmp}/swift-flag-probe.XXXXXX")"
trap 'rm -rf "$probe_dir"' EXIT
probe="$probe_dir/flag-probe.swift"
printf 'let flagProbe = 1\n' > "$probe"

echo "tree: ${xcconfig}"
echo "driver: ${swiftc}"
[ -z "$driver_version" ] || echo "driver version: ${driver_version}"
echo "sdk: ${sdk}"
echo "target: ${target_triple}"

# The probe carries no tree flag here, so a failure is the environment's answer rather than the
# tree's: run 49471934664 read four rejected flags out of a probe that never compiled, because
# every one of its driver lines was this same standard-library line and none named a flag.
baseline_command="${swiftc} -target ${target_triple} -sdk ${sdk} -typecheck ${probe}"
if ! baseline_output="$("$swiftc" -target "$target_triple" -sdk "$sdk" -typecheck "$probe" 2>&1)"; then
    echo "::error::the probe ${probe} does not typecheck with ${swiftc} for ${target_triple} against the SDK ${sdk_name}, so this script cannot decide whether ${xcconfig}'s WK_SWIFT_MEMORY_SAFETY_FLAGS are accepted; no flag was tested"
    echo "baseline command: ${baseline_command}"
    if [ -n "$baseline_output" ]; then
        printf '%s\n' "$baseline_output" | sed 's/^/  | /'
    else
        echo "  | (the driver printed nothing and exited non-zero)"
    fi
    exit 1
fi

rejected=()
for group in "${groups[@]}"; do
    read -r -a arguments <<< "$group"
    if output="$("$swiftc" -target "$target_triple" -sdk "$sdk" ${arguments[@]+"${arguments[@]}"} -typecheck "$probe" 2>&1)"; then
        echo "OK: ${group}"
    else
        rejected+=("$group")
        echo "FAIL: ${group}"
        if [ -n "$output" ]; then
            printf '%s\n' "$output" | sed 's/^/  | /'
        else
            echo "  | (the driver printed nothing and exited non-zero)"
        fi
    fi
done

if [ "${#rejected[@]}" -eq 0 ]; then
    echo "OK: ${identity} accepts every flag ${xcconfig} sets in WK_SWIFT_MEMORY_SAFETY_FLAGS"
    exit 0
fi

for group in "${rejected[@]}"; do
    echo "::error::${identity} rejects ${group}, which ${xcconfig} sets in WK_SWIFT_MEMORY_SAFETY_FLAGS"
done
# The tree states its own minimum; reading it here keeps this message correct when the
# 626 tree's floor moves or another tree carries a different one.
webkitdirs="$worktree/Tools/Scripts/webkitdirs.pm"
requirement=""
if [ -f "$webkitdirs" ]; then
    requirement="$(grep -oE 'Xcode [0-9][0-9.]* or later is required to build WebKit\.' "$webkitdirs" | head -1 || true)"
fi
if [ -n "$requirement" ]; then
    echo "::error::${webkitdirs} asks for this: ${requirement}"
fi
echo "::error::the build would reach its first Swift target and die there, as run 49386402332 did in JavaScriptCore after 44m32s; the xcode input names a toolchain this tree's flags do not run on"
exit 1
