#!/usr/bin/env bash
#
# check-xcode-meets-tree-floor.sh — refuse a dispatch whose selected Xcode is older
# than the floor the fetched tree states.
#
# Tools/Scripts/webkitdirs.pm at the 626 commit
# 2c78fb2b073dfc40602c0080f4707063b543b8d0 says, inside checkRequiredSystemConfig():
#
#   determineXcodeVersion();
#   if (eval "v$xcodeVersion" lt v26.2) {
#       print "Xcode 26.2 or later is required to build WebKit.\n";
#
# and then returns. It never dies and never sets an exit code, and
# Tools/Scripts/build-webkit calls it at :53 and carries on, so a tree that states a
# floor builds under an Xcode it has already rejected. .github/workflows/build-webkit.yml
# makes inputs.xcode default to Xcode_16.4, so a dispatch that omits xcode selects a
# toolchain the fetched 626 tree refuses: runs 49386402332 (44m32s) and 49386428831
# (65m04s) both spent that long in Build and ended on
# "error: Driver threw unknown argument: -strict-memory-safety without emitting errors.
# (in target JavaScriptCore from project JavaScriptCore)".
#
# Nothing else reads that sentence before a build starts.
# scripts/check-swift-driver-accepts-tree-flags.sh prints it, but only in the message of
# a flag the driver has already rejected, which needs a selected tree whose flags it can
# read. This script asks the question directly and costs a second.
#
# The floor is read from the fetched tree at run time, never listed here, because the
# floor belongs to the tree and not to this repository: a later tag that raises it, or an
# older one that states a different number, is answered by the same reading. The sentence
# is matched by its own wording, so the OS X line above it
# ("OS X Yosemite v10.10.5 or later is required to build WebKit.") is not mistaken for
# the Xcode floor and a tree that states no Xcode floor stays green.
#
# A tree with no Tools/Scripts/webkitdirs.pm, or one whose file states no
# "<version> or later is required to build WebKit." sentence for Xcode, prints SKIP and
# exits 0: there is no floor to compare against, and inventing one would refuse builds
# the tree itself accepts.
#
# The selected version is read the way the tree reads it: xcodebuild -version, matched
# with the same /Xcode ([0-9]+(\.[0-9]+)*)/ pattern determineXcodeVersion() uses. That is
# the toolchain on PATH after Select Xcode, which is the one the build then runs under.
# --xcode-version substitutes a value so a suite can test this without an Xcode install.
#
# The comparison is the tree's own: Perl's `v$xcodeVersion lt v26.2` at
# Tools/Scripts/webkitdirs.pm:2430 compares dot-separated components as numbers, so 26.10
# sorts above 26.2, and when every shared component is equal the longer version is the
# greater, so 26.2 is below 26.2.0. A string sort answers the first pair backwards and
# zero-padding answers the second pair equal; both directions are pinned by the suite.
#
# Usage:
#   scripts/check-xcode-meets-tree-floor.sh --worktree <WebKit checkout>
#                                           [--xcode-version <version>]
#                                           [--xcode-app <bundle name>]
#
# Exit status is 0 when the selected Xcode meets the floor or the tree states none, 1 when
# it is older or the selected version cannot be read, and 2 on a usage error.
set -euo pipefail

script_name="$(basename "$0")"

usage() {
    cat <<EOF
Usage: ${script_name} --worktree <WebKit checkout> [--xcode-version <version>] [--xcode-app <bundle name>]

  --worktree       the fetched WebKit tree whose Tools/Scripts/webkitdirs.pm states the
                   floor (a tree without that file, or without the sentence, prints SKIP
                   and exits 0)
  --xcode-version  the selected Xcode version; defaults to the one \`xcodebuild -version\`
                   reports
  --xcode-app      the xcode input the dispatch named, used to name the toolchain in a
                   failure

Prints OK or SKIP, and on a refusal prints ::error:: naming both versions.
EOF
}

fail() {
    echo "::error::$*"
    exit 1
}

worktree=""
xcode_version=""
xcode_app=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --worktree)
            worktree="${2:?missing value for --worktree}"
            shift 2
            ;;
        --xcode-version)
            xcode_version="${2:?missing value for --xcode-version}"
            shift 2
            ;;
        --xcode-app)
            xcode_app="${2:?missing value for --xcode-app}"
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
# rather than skipping: a mistyped path must not read as "this tree states no floor".
[ -d "$worktree" ] || fail "${worktree} is not a directory, so the floor the fetched tree states cannot be read"

webkitdirs="$worktree/Tools/Scripts/webkitdirs.pm"
if [ ! -f "$webkitdirs" ]; then
    echo "SKIP: ${webkitdirs} does not exist, so this tree states no Xcode floor"
    exit 0
fi

# The sentence is matched whole. Anchoring on "Xcode " keeps the OS X line above it, which
# ends in the same words, out of the reading. One awk reads the first match and stops, so
# no pipeline sits in the substitution: a tree that stated the sentence twice would let
# grep die of SIGPIPE under `set -o pipefail`, and the refusal would read as a tree with no
# floor.
floor="$(awk '
    match($0, /Xcode [0-9]+(\.[0-9]+)* or later is required to build WebKit\./) {
        version = substr($0, RSTART, RLENGTH)
        sub(/^Xcode /, "", version)
        sub(/ or later is required.*$/, "", version)
        print version
        exit
    }
' "$webkitdirs")"
if [ -z "$floor" ]; then
    echo "SKIP: ${webkitdirs} states no 'Xcode <version> or later is required to build WebKit.' sentence, so this tree sets no floor"
    exit 0
fi

selected_source="--xcode-version"
if [ -z "$xcode_version" ]; then
    selected_source="xcodebuild -version"
    # determineXcodeVersion() reads the version out of xcodebuild -version with this same
    # pattern, so a value this cannot parse is one the tree cannot parse either; the tree
    # then falls back to 3.0 and refuses, and this script says why instead.
    output="$(xcodebuild -version 2>&1)" \
        || fail "xcodebuild -version exited non-zero, so the selected Xcode cannot be read: ${output}"
    # One awk again, for the reason the floor read uses one.
    xcode_version="$(printf '%s\n' "$output" | awk '
        match($0, /Xcode [0-9]+(\.[0-9]+)*/) {
            print substr($0, RSTART + 6, RLENGTH - 6)
            exit
        }
    ')"
    [ -n "$xcode_version" ] \
        || fail "xcodebuild -version printed no 'Xcode <version>' line, so the selected Xcode cannot be read: ${output}"
fi

# One outcome per call: -1 when $1 is older, 0 when the two are equal, 1 when newer.
# This is Perl's `v$selected lt v$floor` rule, which is what the tree itself evaluates at
# Tools/Scripts/webkitdirs.pm:2430. Perl compares v-strings component by component, as
# numbers, and when every shared component is equal the longer one is the greater:
#
#   v26.10 lt v26.2   is false    v26.9 lt v26.10   is true
#   v26.2  lt v26.2.0 is true     v26.2.0 lt v26.2  is false
#
# So 26.10 is above 26.2, and 26.2 is BELOW 26.2.0. Padding the shorter side with zeros
# would answer that last pair equal and let through a toolchain the tree refuses, which
# is the wrong direction for a gate that guards the tree, so the length is the tie-break
# rather than padding.
compare_versions() {
    awk -v a="$1" -v b="$2" 'BEGIN {
        na = split(a, av, ".")
        nb = split(b, bv, ".")
        n = (na < nb) ? na : nb
        for (i = 1; i <= n; i++) {
            x = av[i] + 0
            y = bv[i] + 0
            if (x > y) { print 1; exit }
            if (x < y) { print -1; exit }
        }
        if (na == nb) { print 0; exit }
        print (na < nb) ? -1 : 1
    }'
}

selected_label="${xcode_version}"
if [ -n "$xcode_app" ]; then
    selected_label="${xcode_app} (${xcode_version})"
fi

echo "tree: ${webkitdirs}"
echo "tree floor: ${floor}"
echo "selected: ${selected_label}, read from ${selected_source}"

if [ "$(compare_versions "$xcode_version" "$floor")" -lt 0 ]; then
    # Both versions are in the message, and the versions are what the two sides are: one is
    # the bundle the dispatch named, the other the number the fetched tree prints when a
    # build is below it.
    fail "the selected Xcode is ${selected_label}, but ${webkitdirs} states that Xcode ${floor} or later is required to build WebKit; the tree prints that sentence and carries on, so this dispatch would build with a toolchain the tree has already rejected"
fi

echo "OK: ${selected_label} meets the Xcode ${floor} floor ${webkitdirs} states"
exit 0
