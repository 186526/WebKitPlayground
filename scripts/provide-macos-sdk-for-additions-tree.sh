#!/usr/bin/env bash
#
# provide-macos-sdk-for-additions-tree.sh — make the macOS SDK an iphoneos
# additions tree names exist under the selected Xcode.
#
# WebKitLibraries/SDKs/<platform><version>.0-additions.sdk/SDKSettings.plist
# pins a macOS SDK directory in its DefaultProperties, and the same tree's
# SymlinkedHeaders.xcfilelist reads that setting back when it lists its
# sources. The key differs per tree:
#
#   iphoneos27.0-additions.sdk  WK_SDK_DIR_macosx = $(DEVELOPER_DIR)/.../MacOSX27.0.sdk
#   iphoneos26.0-additions.sdk  SDK_DIR_macosx    = $(DEVELOPER_DIR)/.../MacOSX.sdk
#   iphoneos18.0-additions.sdk  SDK_DIR_macosx    = $(DEVELOPER_DIR)/.../MacOSX.sdk
#
# So the key is read from the file list rather than hardcoded, and the plist is
# then asked for that key.
#
# One consumer reads the setting: the ten $(<key>)/usr/include/... lines of the
# file list, expanded by the input file list of the "Symlink public SDK headers"
# phase (Source/WTF/WTF.xcodeproj/project.pbxproj) and consumed by
# Source/WTF/Scripts/symlink-public-sdk-headers-for-embedded-platforms. No
# .xcconfig turns it into an -isystem path, so it only has to name an existing
# macOS SDK directory.
#
# A pinned name that Xcode no longer ships is the failure this script exists
# for. The 27.0 tree pins MacOSX27.0.sdk, and Xcode 27.2 ships MacOSX27.2.sdk
# and no 27.0; the phase then raises FileNotFoundError. The 18.0 and 26.0 trees
# are unaffected because their plist names the unversioned MacOSX.sdk.
#
# DefaultProperties is the lowest build-setting layer and the xcodebuild command
# line is the highest, so the value can be replaced by passing <key>=<path>
# through build-webkit, which routes KEY=value arguments into the xcodebuild
# invocation. The override is only used once -showBuildSettings reports it
# back; otherwise the pinned name gets a symlink to the real SDK, which needs no
# build-setting precedence at all. Either way the caller passes the value this
# script reports, so the build reads exactly the path that was checked here.
#
# Usage:
#   scripts/provide-macos-sdk-for-additions-tree.sh \
#       --additions <additions sdk dir> \
#       --workspace <WebKit.xcworkspace> --scheme <scheme>
#
# The additions directory is used, and printed, exactly as given: a caller that
# runs from inside WebKit passes WebKitLibraries/SDKs/<tree> and sees the same
# relative paths in the log.
#
# When GITHUB_ENV is set the resolved setting is written there for later steps:
#   WK_SDK_DIR_MACOSX_SETTING  the build setting name (<key>)
#   WK_SDK_DIR_MACOSX_RESOLVED the directory the build must receive
set -euo pipefail

script_name="$(basename "$0")"

usage() {
    cat <<EOF
Usage: ${script_name} --additions <dir> --workspace <path> --scheme <name>

  --additions  the *_additions.sdk directory whose SDKSettings.plist names the
               macOS SDK (the path is used and printed as given)
  --workspace  the workspace passed to xcodebuild -showBuildSettings
  --scheme     the scheme passed to xcodebuild -showBuildSettings

Exports WK_SDK_DIR_MACOSX_SETTING and WK_SDK_DIR_MACOSX_RESOLVED through
GITHUB_ENV when that variable is set.
EOF
}

fail() {
    echo "::error::$*"
    exit 1
}

additions=""
workspace=""
scheme=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --additions)
            additions="${2:?missing value for --additions}"
            shift 2
            ;;
        --workspace)
            workspace="${2:?missing value for --workspace}"
            shift 2
            ;;
        --scheme)
            scheme="${2:?missing value for --scheme}"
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

[ -n "$additions" ] || { echo "${script_name}: --additions is required" >&2; usage >&2; exit 2; }
[ -n "$workspace" ] || { echo "${script_name}: --workspace is required" >&2; usage >&2; exit 2; }
[ -n "$scheme" ] || { echo "${script_name}: --scheme is required" >&2; usage >&2; exit 2; }

plist="$additions/SDKSettings.plist"
filelist="$additions/SymlinkedHeaders.xcfilelist"
[ -f "$plist" ] || fail "${plist} is missing, so the macOS SDK the additions tree names cannot be read"
[ -f "$filelist" ] || fail "${filelist} is missing, so the build setting the additions tree reads cannot be identified"

# The file list is the consumer, so its variable is the key the plist must
# provide. Both spellings in use are checked; a tree that lists neither would
# give the symlink phase nothing to expand, and that is an error here rather
# than a FileNotFoundError later.
setting_name=""
for candidate in WK_SDK_DIR_macosx SDK_DIR_macosx; do
    if grep -qF "\$(${candidate})" "$filelist"; then
        setting_name="$candidate"
        break
    fi
done
[ -n "$setting_name" ] || fail "${filelist} names neither \$(WK_SDK_DIR_macosx) nor \$(SDK_DIR_macosx), so the macOS SDK cannot be resolved"

if ! pinned_raw="$(plutil -extract "DefaultProperties.${setting_name}" raw -o - "$plist")"; then
    fail "${plist} has no DefaultProperties.${setting_name}, which ${filelist} reads"
fi
developer_dir="$(xcode-select -p)"
pinned="${pinned_raw//\$(DEVELOPER_DIR)/$developer_dir}"
sdk_dir="$(dirname "$pinned")"
echo "DEVELOPER_DIR: ${developer_dir}"
echo "${additions}/SDKSettings.plist pins ${setting_name} to: ${pinned}"

if [ -d "$pinned" ]; then
    real_sdk="$pinned"
    echo "the pinned macOS SDK exists: ${real_sdk}"
else
    if [ -L "$pinned" ]; then
        echo "::error::${pinned} is a symlink that does not resolve"
        ls -l "$pinned"
        exit 1
    fi
    # Version numbers are compared field by field in awk rather than with sort -V, which
    # the runner's BSD sort does not portably provide.
    candidates=()
    for candidate in "$sdk_dir"/MacOSX*.sdk; do
        [ -d "$candidate" ] || continue
        version="$(basename "$candidate" .sdk)"
        candidates+=("${version#MacOSX} $candidate")
    done
    if [ "${#candidates[@]}" -eq 0 ]; then
        echo "::error::${pinned} does not exist and ${sdk_dir} holds no MacOSX*.sdk"
        echo "contents of ${sdk_dir}:"
        ls -1 "$sdk_dir" 2>/dev/null || echo '(the directory does not exist)'
        exit 1
    fi
    real_sdk="$(printf '%s\n' "${candidates[@]}" | awk '
      {
        split($1, v, ".")
        better = (best == "")
        for (i = 1; i <= 3; i++) {
          if ((v[i] + 0) > (bv[i] + 0)) { better = 1; break }
          if ((v[i] + 0) < (bv[i] + 0)) { better = 0; break }
        }
        if (better) { best = $2; split($1, bv, ".") }
      }
      END { print best }')"
    echo "the pinned macOS SDK does not exist; highest versioned SDK under ${sdk_dir}:"
    printf '  candidate: %s\n' "${candidates[@]}"
    printf '  selected: %s\n' "$real_sdk"
fi

# The symlink phase copies whatever the file list names and raises FileNotFoundError
# on a missing source, so a source that the chosen SDK lacks is reported here by name
# instead of as a traceback from inside the build.
missing=()
while IFS= read -r entry; do
    [ -n "$entry" ] || continue
    src="${entry//\$(${setting_name})/$real_sdk}"
    [ -e "$src" ] || missing+=("$src")
done < "$filelist"
if [ "${#missing[@]}" -gt 0 ]; then
    echo "::error::${real_sdk} does not hold the sources ${filelist} lists"
    printf '  %s\n' "${missing[@]}"
    exit 1
fi

resolved=""
if [ "$real_sdk" != "$pinned" ]; then
    settings="$(xcodebuild -workspace "$workspace" -scheme "$scheme" \
      -configuration Release -sdk iphoneos -showBuildSettings \
      "${setting_name}=$real_sdk" 2>&1)" || settings=""
    resolved="$(printf '%s\n' "$settings" \
      | sed -n "s/^ *${setting_name} = //p" | head -1)"
    echo "${setting_name} with the command-line override, as -showBuildSettings reports it: ${resolved:-<not reported>}"
fi

if [ "$resolved" = "$real_sdk" ]; then
    echo "the command-line override reaches the build; no symlink is created"
    selected="$real_sdk"
elif [ "$real_sdk" = "$pinned" ]; then
    echo "the pinned macOS SDK already exists; no override and no symlink are needed"
    selected="$pinned"
else
    sudo ln -s "$real_sdk" "$pinned"
    echo "linked ${pinned} -> ${real_sdk}"
    selected="$pinned"
fi
echo "${setting_name} the build receives: ${selected}"

if [ -n "${GITHUB_ENV:-}" ]; then
    {
        echo "WK_SDK_DIR_MACOSX_SETTING=${setting_name}"
        echo "WK_SDK_DIR_MACOSX_RESOLVED=${selected}"
    } >> "$GITHUB_ENV"
fi
