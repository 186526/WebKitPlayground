# WebKit Playground

Build an open-source WebKit and put it in place of the system one on a jailbroken iPad, for the UI
processes you choose.

- [x] Mobile Safari
- [x] 3rd-party browsers (e.g. Chrome, Firefox, Edge)
- [x] `WKWebView`
- [x] `UIWebView` (i.e. `WebKitLegacy`)

The engine is whichever WebKit source you build. On the device this repository is developed against
(iPad Pro 11-inch M2, iPadOS 16.1, Dopamine 3.0.13 rootless, jailbreak root `/var/jb`) the system UI
process stays 16.1 and only the WebKit frameworks and their helper processes come from the new tree.
Two ways to get there: replace WebKit with the release of its own generation, or build a newer
generation and bridge the differences.

Repository layout:

| Path | Contents |
| --- | --- |
| `patches/` | Source patches applied to a WebKit checkout before building |
| `dopamine-basebin/` | Patches to Dopamine's `BaseBin` hooks that let a framework tree outside the shared cache win |
| `packaging/` | The `net.sunoaki.webkit-override` deb: shim, settings pane, status tool, install-time baseline |
| `scripts/` | Build-time checkers, packaging, and device verification commands |
| `tools/` | basebin persistence and re-signing, the ellekit injection dylib |
| `pages/` | Static site that fingerprints a running engine and names its Safari/iOS range |
| `docs/` | Investigation records; the index is at the end of this file |

## What runs on what

### Same-generation replacement

The WebKit tag and the iOS version that ships it come from one release.

| WebKit tag | iOS it runs on | Xcode | iOS SDK | Patches |
| --- | --- | --- | --- | --- |
| [`releases/Apple/Safari-16.1-iOS-16.1`](https://github.com/WebKit/WebKit/releases/tag/releases/Apple/Safari-16.1-iOS-16.1), four cherry-picks first | 16.1, 16.1.1, 16.1.2 | 14.1 | 16.1 | `webkit_iOS_16.3.1-worktree-20260412-004539.patch` |
| [`releases/Apple/Safari-16.2-iOS-16.2`](https://github.com/WebKit/WebKit/releases/tag/releases/Apple/Safari-16.2-iOS-16.2) | 16.2 | 14.2 | 16.2 | `webkit_iOS_16.3.1-worktree-20260412-004539.patch` |
| [`releases/Apple/Safari-16.3-iOS-16.3.1`](https://github.com/WebKit/WebKit/releases/tag/releases/Apple/Safari-16.3-iOS-16.3.1) | 16.3.1 | 14.2 | 16.2 | `webkit_iOS_16.3.1-worktree-20260412-004539.patch` |
| [`releases/Apple/Safari-16.4-iOS-16.4.1`](https://github.com/WebKit/WebKit/releases/tag/releases/Apple/Safari-16.4-iOS-16.4.1) | 16.4.1 | 14.3.1 | 16.4 | `webkit_iOS_16.4.1-worktree-20260411-143740.patch` |
| [`releases/Apple/Safari-16.5-iOS-16.5`](https://github.com/WebKit/WebKit/releases/tag/releases/Apple/Safari-16.5-iOS-16.5) | 16.5, 16.5.1 | 14.3.1 | 16.4 | `webkit_iOS_16.4.1-worktree-20260411-143740.patch` |

The `Patch File` column names a whole-worktree dump: 21 files for the 16.3.1 one, 17 for the 16.4.1
one, each recorded against a single tag and matching no other. The two dumps also carry the
`WKDebugUA/1.0` User-Agent suffix that `Verify the replacement` below looks for; the incremental patch
set does not.

### Cross-generation replacement

WebKit comes from a newer tree and runs under the 16.1 UI process. A bridge patch makes the two
generations talk.

| WebKit source | Commit | WebKit version | Xcode | iOS SDK | Runs on |
| --- | --- | --- | --- | --- | --- |
| `releases/Apple/Safari-18.3.1-iOS-18.3.2` | `1b670a0c038dd7c909cca0c46346670f43c6334d` | `620.2.4.10.8` | 16.4 | 18.5 | 16.1 |
| WebKit `main` at the 626 generation | `2c78fb2b073dfc40602c0080f4707063b543b8d0` | `626.1.6` | 27.2 | 27.2 | 16.1 |

Both rows build from `patches/ios16-*` plus `patches/ios18-public-sdk-*`; the 18.3 row also needs
`patches/ios18-xpc-*`. The 626 commit stands in for Safari 27.3, whose sources are not in the WebKit
repository: `MAJOR_VERSION` 626 stops at 626.1.6 there, which is why the table names a commit rather
than a tag.

CoreIPC message numbers come from enumeration order, so two generations assign the same message
different numbers. An 18.3 helper launched by a 16.1 UI process sends the connection handshake under
a number the UI process does not know as `InitializeConnection`. The receiving branch compares
numbers, does not match, and leaves `m_isConnected` false, so the UI process never sends anything to
that helper. The same message is then dispatched under whichever name that number carries in 16.1's
enumeration, which usually terminates the helper. Both outcomes look alike from outside: the helper
starts and produces nothing, and the page stays blank instead of raising an error.

The translation is two patch files, one per tree shape, because the trees write the hunks around the
connection differently and no single file locates on both:
`patches/ios16-ipc-message-number-translation.patch` is the 18.3.1 tree's and
`patches/ios16-ipc-message-number-translation-626.patch` the 626 tree's. Each file is a complete patch
for its own tree — both carry the same nine shared paths, and the 626 file adds a tenth for its own
`XPCServiceEntryPoint.mm` — and the apply loop picks one by reading the tree, so exactly one is ever
applied. Whichever file applies, the translation renumbers
messages on the single connection a helper opens to the UI process, where the two ends come from
different generations, and leaves same-generation connections byte for byte unchanged. Each file's
tables are generated against its own tree's enumeration: the 18.3.1 file's two tables each have 2911
entries, the 626 file's each have 2616, and the two share 2616 names mapped to the same shipped 16.1
numbers. Generating the 626 file from the 18.3.1 enumeration is the defect that made it reference 419
`MessageName` enumerators the 626 tree never declares, 714 references in all. The 16.x,
17.x, 18.0 and 18.1 tags reject both files and build without the translation. `Safari-18.2-iOS-18.2`
accepts the 18.3.1 text but does not compile it, because the numbering tables name enumerators 18.2
lacks; 18.2 is not a target these tables were generated for.

The numbering difference and the translation layer are designed in
[`docs/ios16-ipc-message-number-translation.md`](docs/ios16-ipc-message-number-translation.md).

## Build it

For `releases/Apple/Safari-16.1-iOS-16.1`, apply four cherry-picks first:

```bash
git cherry-pick --no-gpg-sign \
21349d858b6b \
60cfd7b1e096 \
b594a5e7e91a \
d09b8b302cad
```

For every other ref, apply the patches the CI section describes, or the worktree dump for the 16.x
tags. Then build, as root or with administrator rights:

```bash
Tools/Scripts/build-webkit --ios-device --release --use-ccache \
WK_USE_CCACHE=YES \
ARCHS='arm64 arm64e' \
ONLY_ACTIVE_ARCH=NO \
GCC_TREAT_WARNINGS_AS_ERRORS=NO \
OTHER_CFLAGS='$(inherited) -Wno-error' \
OTHER_CPLUSPLUSFLAGS='$(inherited) -Wno-error' \
COMPILATION_CACHE_ENABLE_CACHING=NO \
CLANG_ENABLE_COMPILE_CACHE=NO
```

On a tree that ships `Source/WTF/Scripts/check-ccache-compilation-caching.sh` (the 626 tree does),
that script refuses to build when ccache and Xcode's LLVM compilation caching are both on, so both
settings above are required there. Trees without the script accept the same settings and simply
build with LLVM compilation caching off.

`$(inherited)` is not optional in the two flag variables. Products land in
`WebKitBuild/Release-iphoneos`. Do not pass `--only-webkit`: it breaks the dependency order and
leaves generated sources unfinished.

### Additions SDK

`WebKitLibraries/SDKs` belongs to the WebKit checkout, not to this repository.
`Configurations/WebKitProjectPaths.xcconfig:98` names the additions-SDK directory after the
deployment target's major version, so `IPHONEOS_DEPLOYMENT_TARGET=16.1` asks for
`WebKitLibraries/SDKs/iphoneos16.0-additions.sdk`. No tag ships that directory, and the miss is not
an error: `xcodebuild` prints `warning: can't find additional SDK`, no `-isystem` reaches the
compiler, and the build dies in `Source/JavaScriptCore/API/JSWrapperMap.h:28` on
`<objc/objc-runtime.h>`.

Which trees exist depends on the ref. `Safari-18.3.1-iOS-18.3.2` carries `iphoneos17.0-additions.sdk`
and `iphoneos18.0-additions.sdk`; the 626 tree carries `iphoneos26.0-additions.sdk` and
`iphoneos27.0-additions.sdk` and nothing older. The 18.x trees include `usr/local/include` and the
objc headers, so they can stand in under another name; the 26.0 and 27.0 trees hold
`SDKSettings.plist`, two xcfilelists and `System/Library/PrivateFrameworks/*.tbd` only, and are used
under their own name.

A local build therefore links the additions tree the checkout ships under the name the deployment
target derives — for an 18.3.1 checkout:

```bash
ln -s iphoneos18.0-additions.sdk WebKitLibraries/SDKs/iphoneos16.0-additions.sdk
```

The workflow does this itself in the runner's clone, after picking the highest numbered tree the
checkout carries unless `additions_sdk_tree` names one. A 27.0 tree additionally declares
`MacOSX27.0.sdk`, which Xcode 27.2 does not ship; `scripts/provide-macos-sdk-for-additions-tree.sh`
reads that name from `SymlinkedHeaders.xcfilelist` and adds a same-named symlink, without which the
`Symlink public SDK headers` phase fails with `FileNotFoundError`.

## Install on a device

1. The 18.3 frameworks as a deb. `scripts/package-webkit-device-deb.sh --rootless` packs a build into
   `com.82flex.custom-webkit`: the frameworks under `Library/Frameworks` inside the jailbreak root, the
   dylibs under `usr/lib`, with load paths rewritten to `@rpath/<Name>.framework/<Name>` plus the two
   `LC_RPATH` entries that resolve them inside the install prefix. Absolute paths would keep dyld on
   the shared cache, so the rewrite is what makes the package load its own copies. The same script
   refuses to package when the three source literals for the override directory disagree: the one in
   `scripts/install-webkit-override.sh`, the one in `dopamine-basebin/0001-systemhook-set-search-paths.patch`
   and the one in `patches/ios18-public-sdk-xpc-main.patch`.
2. The override package. `packaging/build-override-deb.sh` builds
   `net.sunoaki.webkit-override_1.0.0_iphoneos-arm64.deb` into `artifacts/`: the `BrowserEngineCore`
   shim whose `be_memory_inline_jit_*` symbols make JavaScriptCore use the comm page switch and
   therefore allow JIT and WebAssembly, five framework symlinks into the framework package's
   directories, the settings pane, a `LaunchDaemon`, and the status tool at
   `/var/jb/usr/libexec/sunoaki/webkit-override-status`. It depends on `firmware (>= 16.0)` and on an
   installed 18.3 framework package.

```bash
bash packaging/build-override-deb.sh
bash packaging/test-override-deb.sh    # cases 0, 1, 2, 3, 3b, 4, 5, 6 in an isolated root, after refusing a SIM_ROOT that would delete the host; must end "失败 0 项"
scp artifacts/net.sunoaki.webkit-override_1.0.0_iphoneos-arm64.deb mobile@<device>:/tmp/
ssh mobile@<device> 'sudo dpkg -i /tmp/net.sunoaki.webkit-override_1.0.0_iphoneos-arm64.deb'
```

`postinst` creates `/var/jb/Library/WebKitOverride/usr/lib` and links the two dylibs into it; the five
framework entries the deb installs are relative symlinks to `../Frameworks/<name>.framework`, so the
override directory stays one set of bytes with the framework package. `scripts/install-webkit-override.sh`
does the other thing, a full copy of each framework directory, for a device where the package is not
installed; it reads only from the two installed directories and writes only inside the override
directory.

The package takes effect at once, with no reboot and no re-jailbreak. It writes two keys in
`/var/jb/basebin/config.plist`, which `launchdhook` reads at every process spawn:

| Key | Override off | Override on |
| --- | --- | --- |
| `DisableJBFrameworkPath` | `true` | `false` |
| `UISearchPathProcesses` | empty array | about 400 absolute paths, `/var` and `/private/var` spellings of every installed app |

`systemhook` injects the search path only into the helpers listed in `WebKitHelperProcesses`, which
the same package writes with the four WebKit helper paths. Every app is enabled by default; an empty
list means every app falls back to 16.1, and so does the master switch, and neither moves or deletes a
file. A change applies to the next spawn: an app that is already running keeps the framework it
loaded.

The settings pane is at **Settings → WebKit 覆盖**, with a master switch, a Polyfills row, and one row
per application. `postinst` records a baseline of `config.plist` and of the Polyfills key in
`com.apple.UIKit.plist`; `dpkg -r` restores both, and `dpkg --purge` in addition deletes the baseline
directory and the two preference files. Both also delete `/var/jb/Library/WebKitOverride`, so
reinstalling the package is what puts the override back.

## Verify the replacement

On the device:

```bash
sudo /var/jb/usr/libexec/sunoaki/webkit-override-status   # master switch, run state, both keys, list size, per-app hits
sh /var/mobile/check-webkit-override.sh                   # read-only; size, mtime and arm64e for each of the seven files
```

`check-webkit-override.sh` needs no root and exits 0 only when all seven files are present and carry
an arm64e slice, so it can gate a scripted install.

That a process actually received the search path is a separate question, and the only honest reading
is its environment. `scripts/inspect-process-env.py <pid>` prints the real `envp` entries beginning
with `DYLD` or `__XPC_`, and `--check` counts the bare and `__XPC_`-prefixed spellings separately: an
app launched by `runningboardd` carries only the prefixed one, and `launchctl print` shows its domain
environment rather than its process environment. `scripts/probe-webkit-override-endpoints.sh` runs the
seven-step endpoint experiment over `ssh`, bracketing every step with a CrashReporter listing so a
report is attributed to the step that produced it; a new report in namespace `DYLD` or `PAC_EXCEPTION`
marks that step INVALID, because the process died before it could ask launchd for anything.

For the two 16.x worktree dumps, the User-Agent alone is enough: open
`https://httpbin.org/user-agent` in any `WKWebView` host and look for `WKDebugUA/1.0`. A build from
the incremental patch set has no such marker; use the commands above.

A device measurement on 2026-12-07: Chrome and WeChat load the 18.3 tree in both their UI process and
their WebContent helpers and stay up; a Chrome UI process held two framework generations at once and
had been running for 58 minutes.

### Version range probe site

`pages/` holds a static site that fingerprints a running engine and maps the result to a Safari / iOS
/ iPadOS range. It ships 51 Safari versions and 51 iOS versions from 9 to 27.3, and 63 runtime probes
across JS, WebAssembly and DOM APIs; feature data comes from `@mdn/browser-compat-data` 8.1.12.

```bash
bash packaging/publish-pages.sh                                # dry run: prints the orphan commit sha
PAGES_REMOTE=sshpush bash packaging/publish-pages.sh --push    # force-pushes that commit to gh-pages
```

Both commands run `packaging/publish-pages.sh`, which reads the remote name from `PAGES_REMOTE` (default `origin`) and runs
`packaging/validate-pages.py` before building the tree; a data file that violates the criteria in `docs/webkit-override-agent.md`
§11 stops it and is named. This repository's `origin` is an HTTPS URL without workflow scope, so pushing there fails; publish
through the `sshpush` SSH remote. `pages/catalog.json` carries the reference table: `probes` describes the 63 probes, `safari`
and `safariIos` each hold 51 rows with `version`, `webkit`, `releaseDate`, `status` and a `features` map, and adjacent versions
with identical feature vectors are compressed into one segment before matching, which is why an exact hit usually names a range.

Every probe reports `true`, `false` or `null`. `null` means the probe could not run — it needs
`document`, or an engine constructor to build the object under test — so no reading is possible, and a
`null` is skipped on both sides of the comparison rather than folded to `false`. An object the engine
simply lacks is a reading and reports `false`. Only `intlSupportedValuesOf` and `durationFormat` record
`null` when an engine global is absent: both go through `guarded`, which records `null` when `Intl`
does not exist. The WASM probes and `cssPositionTry` also record `null` without `WebAssembly` or the
DOM.

The probe set was checked against a real device: an iPad Pro on iPadOS 16.1 ran all 63 probes inside
`JavaScriptCore`, and the 35 that need no DOM API matched the iOS 16.0 through 16.3 rows with zero
differences. iOS 15.6 differs by one probe (`toSorted`), iOS 16.4 by four. The macOS column comes from
`pages/macos-availability.json`, transcribed by hand from the Safari release notes on
`developer.apple.com`; one Safari version ships on up to three macOS majors at once, so that column
lists platforms rather than a range.

## CI

[`build-webkit.yml`](.github/workflows/build-webkit.yml) is dispatch-only and takes five inputs.

| Input | Default | Meaning |
| --- | --- | --- |
| `webkit_ref` | empty | Tag or branch to build; name only one of the two identity inputs |
| `webkit_commit` | empty | 40-character lowercase sha to build instead of a ref; name only one of the two identity inputs |
| `additions_sdk_tree` | empty | Directory name under `WebKitLibraries/SDKs`; empty picks the highest numbered tree the checkout carries |
| `apply_patch` | `true` | Apply `patches/*.patch`; a 16.x tag needs its worktree dump instead and this must be `false` |
| `xcode` | `Xcode_16.4` | App bundle name |

`webkit_ref` and `webkit_commit` are both empty by default, and exactly one of them has to be set in
the dispatch payload. `Fetch WebKit source` refuses a payload that sets both and a payload that sets
neither, so a run never picks a source on its own. An input the payload omits or sends as an empty
string arrives at its declared default, which for both identity inputs is empty, so leaving one out is
the same as leaving it unset.

```sh
gh workflow run build-webkit.yml --ref main \
  -f webkit_ref=releases/Apple/Safari-18.3.1-iOS-18.3.2 -f xcode=Xcode_16.4
```

`runs-on` follows the `xcode` input: a value starting with `Xcode_27` selects the `xcode-27` runner,
anything else `macos-15`. No image carries every bundle: `macos-15` has Xcode 16.0–16.4 and 26.0.1–26.3,
`xcode-27` has 27.0–27.2 and nothing older. A bundle the image lacks fails at `Select Xcode`. The job
ceiling is 360 minutes; `WK_BUILD_DEPLOYMENT_TARGET` is `16.1` and `WK_BUILD_ARCH` is `arm64e`.

`xcode` also has to meet the tree. Two properties of the 626 tree are decided by the selected
toolchain. `Configurations/CommonBase.xcconfig` there puts `-strict-memory-safety` into every Swift
compile, the Swift 6.1 driver in Xcode 16.4 cannot parse that flag, and run 49386402332 spent 44m32s
in `Build` before JavaScriptCore failed on it; `Refuse a build whose Swift driver rejects a flag the
tree sets` reads the flags out of the fetched tree and asks the selected driver about each one, so
that mismatch now fails in about a minute. `Tools/Scripts/webkitdirs.pm` there prints `Xcode 26.2 or
later is required to build WebKit.` and then returns, so the tree never stops the build itself and the
default `Xcode_16.4` reaches `Build`; `Refuse a dispatch whose Xcode is older than the fetched tree
requires` reads that sentence out of the fetched tree, reads the selected version from `xcodebuild
-version`, and stops the run when the selected one is older. 626 builds on `Xcode_27.2`. Neither gate
carries a version of its own: the driver gate reads the flags out of the tree, and the floor gate reads
the sentence, so a later tag that raises either is answered by the same reading. The 18.3.1 tag sets
no such Swift flag, so the driver gate prints `SKIP` there, and it states `7.0`, so the floor gate
passes on `Xcode_16.4`.

For the 626 tree the source is the commit and `webkit_ref` stays out of the payload:

```sh
gh workflow run build-webkit.yml --ref main \
  -f webkit_commit=2c78fb2b073dfc40602c0080f4707063b543b8d0 \
  -f xcode=Xcode_27.2 \
  -f additions_sdk_tree=iphoneos27.0-additions.sdk \
  -f apply_patch=true
```

Through the REST API the same payload carries the four fields and leaves `webkit_ref` out:

```sh
gh api -X POST repos/186526/WebKitPlayground/actions/workflows/build-webkit.yml/dispatches \
  --input - <<'EOF'
{"ref":"main","inputs":{"webkit_commit":"2c78fb2b073dfc40602c0080f4707063b543b8d0","additions_sdk_tree":"iphoneos27.0-additions.sdk","apply_patch":"true","xcode":"Xcode_27.2"}}
EOF
```

The probe workflow
[`build-jsc-27-probe.yml`](.github/workflows/build-jsc-27-probe.yml) builds only the
JavaScriptCore scheme at the same commit and deployment target, which exercises the compiler and SDK
side of a 27.x port without the full WebKit target set.

A run produces the `webkit-rootless-deb` artifact with `webkit-rootless.deb` and
`webkit-rootless.build-info`; the build info records the archive SHA-256, the WebKit and workflow
revisions and the build inputs, and the upload uses the exact archive that passed the package checks.
Those checks require every slice of each required framework and `libwebrtc.dylib` to be a Mach-O
dynamic library, and reject symlinks among the required files and their parent directories.

Gates worth knowing before changing a patch, in the order a run meets them:

- `Run every checker test suite before the build starts` — runs every `scripts/test-*.py` suite
  discovered from the tree, so a new suite needs no edit here, then the three it names outright:
  `scripts/test-check-ios-deployment-gates.sh`, `tools/basebin-restore/test-rebuild-gen-dyld.py` and
  `tools/basebin-persist/test_restore_basebin.py`. All run before anything is cloned or built, so a
  checker that stopped noticing its defect fails in the first minute, not the last. The shell suite
  has its own list, counter and guard because the python glob cannot match `.sh` and its loop pipes
  each match into `python3`. The basebin two sit under `tools/`, which that glob never reads, and a
  glob widened to `tools/*/test*.py` would sweep in helpers that are not suites. Every named suite
  must be on disk, so a rotted name fails rather than dropping coverage silently. The step also stops
  when no python suite ran, when a skip-list name is gone, and when a named suite's counter reaches
  zero. `scripts/test-check-translation-switch.py` is that list's one entry, kept in its own step
  because it takes ten minutes. The shell suite pins `scripts/check-ios-deployment-gates.sh`, which
  `Assert iOS 16.1 deployment gates` and `Verify the packaged deb and its source` both call:
  synthetic Mach-O fixtures, no WebKit checkout, read with the `lipo` and `llvm-objdump` the selected
  Xcode provides through `xcrun`, plus the `dpkg-deb` installed here. The basebin suites need only
  `python3`, so they run here rather than in `basebin-build.yml`, whose job clones Dopamine to build
  `basebin.tar`. The packaging suites still read byte counts and digests with the GNU `stat -c %s`
  and `sha256sum` that `packaging/build-override-deb.sh` and its two suites call, so the step installs
  `dpkg` and Homebrew `coreutils` ahead of the BSD tools on `PATH`, plus the Xcode `llvm-nm`.
- `Refuse a dispatch whose Xcode is older than the fetched tree requires` — runs
  `scripts/check-xcode-meets-tree-floor.sh`, which reads the toolchain floor out of the fetched tree's
  `Tools/Scripts/webkitdirs.pm` and compares it with the version `xcodebuild -version` reports for the
  Xcode `Select Xcode` has just selected. The floor is the `<version>` in that file's `Xcode <version>
  or later is required to build WebKit.` sentence, read at run time rather than written in the script:
  the 626 tree states `26.2`, and a tag that states a different number or none is answered by the same
  reading. The comparison is the tree's own: `26.10` is above `26.2`, and the longer version is greater
  when shared parts tie, so `26.2` is below `26.2.0`; a tree with no such sentence prints `SKIP`. A
  refusal names both versions and exits 1. It sits immediately after `Fetch WebKit source`, beside the
  Swift driver gate, because that is the first point where the fetched tree and the selected toolchain
  both exist; `Select Xcode` has already run, so a mismatch fails in about a second instead of costing
  the 44m32s that run 49386402332 spent in `Build` before JavaScriptCore reported the symptom.
- `Refuse a build whose Swift driver rejects a flag the tree sets` — runs
  `scripts/check-swift-driver-accepts-tree-flags.sh`, which reads `WK_SWIFT_MEMORY_SAFETY_FLAGS` out of the fetched
  tree's `Configurations/CommonBase.xcconfig` and asks the selected Xcode's `swiftc` to type-check a one-line
  Swift file once per flag. It passes both `-sdk <path>` and `-target arm64-apple-ios<version>`, the SDK and
  triple the build compiles for, because `-sdk` moves only the search path while `-target` sets the triple;
  the version is read from the SDK directory name and `--sdk` overrides both. The same file is type-checked
  once with no flag first, and a failure there says the probe does not compile for that triple and SDK and
  names no flag, which is what run 49471934664 hit with neither option passed. Xcode 16.4's Swift 6.1 driver
  lacks `-strict-memory-safety`, which run 49386402332 hit after 44m32s of Build; a tree that sets no flag,
  or sets it only behind a condition, prints `SKIP` without resolving an SDK or a triple, and the build goes on.
- `Refuse a package that names a private address or a credential` — runs `packaging/scan-secrets.py`
  over `packaging`, `pages`, `scripts` and `docs` on the checkout. The same run is the last step of
  `packaging/build-override-deb.sh`. It sits after `Fetch WebKit source`, so it costs seconds rather
  than a build, but a fetch that fails first means it never runs. Device LAN addresses and hotspot
  addresses are written as the placeholders `<device-ip>` and `<hotspot-ip>`, never as literals; see
  [`scan-secrets-gate.md`](docs/scan-secrets-gate.md).
- `Refuse a build that would ship XPC services iOS never selects` — the service bundle identifiers of
  a ref whose `PRODUCT_BUNDLE_IDENTIFIER[sdk=iphone*]` carries a `.Service` suffix.
- `Link the additions SDK the deployment target derives` and `Provide the macOS SDK the additions tree
  names` — the two symlinks described under `Additions SDK`.
- `Decide whether the ref needs the message number translation` — answers 1 for any 40-character sha
  and for an 18.3 tag, 0 otherwise.
- `Apply worktree patch` — applies each patch, or skips it where a checkout-derived flag says the ref
  needs nothing. A patch that stops applying on a ref that needs it stops the run with
  `REQUIRED PATCH DOES NOT APPLY`; a name no `case` registers stops it with
  `UNREGISTERED PATCH DOES NOT APPLY`; `webkit_iOS_16.*` dumps skip by design. After the loop it
  checks that every declared `new file mode` exists on disk, that `translateOutgoingMessageName` is in
  `Encoder.cpp`, that both ASC guard checkers, the SPI allowlist split checker and the content swipe
  gesture recognizer gate exit 0 on the patched files, and that every include the patches add resolves
  under `WebKit/Source` or `DerivedSources-output.xcfilelist`.
- One checker per runtime gate: `Check that the translation switch sits on one guarded connection and
  nowhere else`, `Refuse a build that ships a WebCore which cannot dlopen`, `Refuse a build that ships
  18.3 without the message number translation`, `Check the PAL Swift include paths expand at the
  shipped deployment target`, `Check the ExtensionKit exclusion follows
  the deployment-target switch`, `Check every corecrypto curve25519 symbol resolves at 16.1`, `Check
  every WebKitSwift text-extraction type is gated for the types it references`, `Check the iOS 17
  trait API is unreachable from the 16.1 build`, `Check the iOS 17 proxy configuration write is behind
  a runtime guard`, `Check the WebCore SPI allowlist gates the six legacy names behind iOS 17.0`,
  `Check the advanced privacy protections macro is off at an iOS 16 deployment target`, `Check the
  window scene geometry reads are unreachable from the 16.1 build`, `Check the scroll indicator color
  sends are behind a capability test`, `Check the Liquid Glass scroll-pocket API is behind a 26.0
  deployment target`, `Check HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER is off below iOS 26.0`, `Check the
  ImageIO HDR surface is compiled out below its deployment target`, `Check the
  UIScrollView scrollbar colour SPI is behind a 26.0 deployment target`, `Check the NSURL encoding
  initializer is unreachable from the 16.1 build`, `Check the UI glass effect macro is off below an
  iOS 26 deployment target`, `Check the AVAudioApplication API is behind a 17.0 iOS deployment target`,
  `Check HAVE(UITOUCH_ROLLANGLE) is off below iOS 17.5`, `Check the CoreGraphics macros are off at an
  iOS 16 deployment target`, `Check the CoreGraphics SPI names are gated in the legacy allowlists`,
  `Check both secure coding macros follow their deployment-target clauses`, `Check the CoreGraphics,
  CoreText and IOSurface switches are behind their deployment targets`,
  `Refuse a registered-port patch that no longer matches its pins`,
  `Check the isInteractivelyResizing read keeps its capability test and polarity`.
  `Refuse a build that ships 18.3 without the message number translation` carries no `apply_patch`
  condition, so on such a ref `apply_patch=false` fails instead of quietly shipping a deb that leaves
  every page blank under 16.1. The SPI audit one carries no `apply_patch` condition either, because
  the run that skips the patch is the run that most needs to know the allowlist is still ungated. The
  registered-port one carries none either, because it pins `patches/` as committed and the drift
  lives in the repository rather than in a checkout.
- `Refuse a document that cites a file this repository does not hold` — resolves every `docs/`,
  `scripts/` and `tools/` path cited by `docs/*.md` and this file, from the repository root first
  and from the citing document's own directory second, and stops the run on one that does not
  exist. It reads no WebKit tree, so it costs seconds there instead of after the build. A path that
  is deliberately historical carries `<!-- doc-reference: historical -->` on its citation line.
- `Check that pages/detectors.js still answers every probe the published page reports` — the last
  test step before `Build`, running three suites: `scripts/test-detectors-platform.mjs` and
  `scripts/test-detectors-wasm.mjs` execute the `pages/detectors.js` the published site ships, and
  the third, `test-matcher.mjs`, executes `pages/matcher.js`. The checker suites that guard this
  repository's own scripts run earlier, in `Run every checker test suite before the build starts`,
  before the WebKit clone; this one needs nothing from that clone either, but it sits here because
  `actions/setup-node` is what provides the interpreter. It pins `node-version` 24.22.3 in the step
  before: the image default 22.23.5 carries no `WebAssembly.promising`, so the wasm suite's
  positive JSPI case fails there. Both steps carry no `apply_patch` condition.
- `Assert iOS 16.1 deployment gates` is the first step after `Build`, reading the images it just
  produced with `scripts/check-ios-deployment-gates.sh --build-dir`; the same checker runs again in
  `Verify the packaged deb and its source`, this time in `--deb` mode over the packaged archive.

`scripts/check-workflow-anchors.py` reads `.github/workflows/build-webkit.yml` and `README.md` rather than
a WebKit tree. It holds what the seventeen registration sections of `docs/` cite — flag assignments, checker
invocations, messages, `case` arms, patch-name rechecks and step titles — and fails when one is gone or
ambiguous, when a section stops citing a construct the manifest lists, or when a section quotes a line, a
step position or an absolute step or `run:` block total. Comments never count, whole-line or trailing, and
numbers are never stored: a section names the construct and the checker resolves it. Outside those
sections a number is allowed, but a citation in `docs/*.md` of any `.github/workflows/<name>.yml` or its
bare file name, of `README.md` or of another document under `docs/` must be in bounds, be non-blank, and
quote a backticked span unless it is a docs cross-reference: on the range's first line, in a cited step of
another workflow, or on a patch-table row's first cell. A patch under `patches/` or `dopamine-basebin/`, a
file under `scripts/`, `tools/` or `packaging/`, must exist, be in bounds and be non-blank. A workflow or
`README.md` citation written inside a patch under `patches/` is read the same way, after the leading `+` or
`-` of its diff line is stripped, but only on a comment line: one that follows code, or sits on a `#` line,
is not read. A bare `:NNN` stays out of scope. Run this after an edit above a cited line, in either file.

## Patches

`patches/` holds 69 files: 67 incremental patches against a WebKit checkout and 2 worktree dumps. Each
incremental patch either applies or is skipped by name, and a skip is allowed only where a flag read
from the checkout says the ref needs nothing from it.

`ios16-*` — 46 patches for the runtime differences a 16.1 UI process causes. The two message-number
translation files share one row because one file serves each tree shape:

| Patch | Fault it prevents |
| --- | --- |
| `ios16-advanced-privacy-protections-deployment-gate` | 626 leaves `HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS` on for every `PLATFORM(COCOA)` with no deployment-target test, so four sends compile in that reach `-[NSMutableURLRequest _useEnhancedPrivacyMode]` and `-_blockTrackers`; the 16.1 CFNetwork implements neither selector, and `ResourceRequestCocoa.mm:55` runs for every request built from a platform request. The patch restores the 18.3.1 five-platform version clause, keeping the `!defined` guard |
| `ios16-asc-presenter-login-choice-guards` | 16.x `AuthenticationServicesCore` implements the `identifier:` login-choice initializers only; the unguarded `userHandle:` send raises `doesNotRecognizeSelector:` in the UI process |
| `ios16-asc-publickeycredential-selector-guards` | same for `setClientDataJSON:`, the six-argument `clientDataJSON:` assertion initializer and `setWindowSceneIdentifier:`, where 16.x has the `clientDataHash:` forms |
| `ios16-avaudioapplication-deployment-gate` | puts an `__IPHONE_OS_VERSION_MIN_REQUIRED >= 170000` clause on `HAVE_AVAUDIOAPPLICATION`, which 626 opens for every `PLATFORM(MAC) || PLATFORM(IOS)` build with no version test; `AVAudioApplication` and both mute constants (`_AVAudioApplicationInputMuteStateChangeNotification`, `_AVAudioApplicationMuteStateKey`) are iOS 17.0 per `WebKitLibraries/SDKDBs/iphoneos/AVFAudio.partial.sdkdb`, so at 16.1 the class reference at `CoreAudioCaptureUnit.mm:85` survives as a warning alone (61a836f appends `-Wno-error=unguarded-availability` at `Source/WebCore/Configurations/Base.xcconfig:90`) while the two constants, soft-linked without the optional flag, abort at their `RELEASE_ASSERT_WITH_MESSAGE` on first read, which is the hazard the gate removes; the macOS arm gains the same 14.0 floor and no macOS build here targets below 15.0 |
| `ios16-avfoundation-softlink-availability` | annotates `allocAVSampleBufferVideoRendererInstance` (iOS 17.0) and `allocAVVideoPerformanceMetricsInstance` (iOS 17.4) in both `AVFoundationSoftLink` files; bare, clang rejects their iOS 17 return types with `-Wunguarded-availability-new` while compiling PAL at 16.1 |
| `ios16-avsamplebuffer-layer-arm-conversion` | fences the `AcceleratedVideoMode::Layer` arm of `AudioVideoRendererAVFObjC.mm` behind `HAVE(AVSAMPLEBUFFERVIDEORENDERER)`: once `ios16-avsamplebuffer-video-renderer-gate` sets the macro to 0 at 16.1, the category that makes the `RetainPtr<AVSampleBufferVideoRenderer>` to `RetainPtr<WebSampleBufferVideoRendering>` assignment viable is not declared, so the conversion at `:1648` has no candidate constructor and the compile stops there as run 48982199805 recorded |
| `ios16-avsamplebuffer-video-renderer-gate` | turns the 626 tree's unconditional `HAVE_AVSAMPLEBUFFERVIDEORENDERER` into a deployment-target condition, so a 16.1 build stops naming `AVSampleBufferVideoRenderer` (iOS 17.0), `AVVideoPerformanceMetrics` (iOS 17.4) and `-isReadyForDisplay` (iOS 17.4) under `-Werror,-Wunguarded-availability-new`; the remaining references sit inside `ALLOW_NEW_API_WITHOUT_GUARDS` or an `@available(iOS 17.4, *)` check |
| `ios16-cg-path-continuous-rounded-rect-gate` | conditions `HAVE_CG_PATH_CONTINUOUS_ROUNDED_RECT` on an 18.0 deployment target so the `CGPathAddContinuousRoundedRect` call at `PathCG.cpp:245` preprocesses out and the `#else` arm paints a plain rounded rect; 626 opens the macro for every iOS build and the 16.1 `CoreGraphics` framework does not export the symbol, which upstream bug 288127 fixed in `52716b6f551e`; the `AllowedSPI-legacy.toml` name moves into a block of its own with `requires` |
| `ios16-cgstyle-colormatrix-blur-gate` | 626 defines `HAVE_CGSTYLE_COLORMATRIX_BLUR` for every `PLATFORM(COCOA)`, so `GraphicsContextCG.cpp:1175` sends `CGStyleCreateColorMatrix` for every page using `filter: saturate()` or `filter: hue-rotate()`; the 16.1 device implements neither that nor `CGStyleCreateGaussianBlur`. The patch restores the 18.3.1 five-platform version clause |
| `ios16-cm-tagged-buffer-group-decode` | puts the VideoToolbox multi-image decode path behind `HAVE(CM_TAGGED_BUFFER_GROUP)`, whose two functions are iOS 17.0; below 17.0 it decodes through `VTDecompressionSessionDecodeFrameWithOutputHandler` and hands the handler a null group |
| `ios16-cm-tagged-buffer-group-gate` | wraps the iOS 17.0 `CMTag` and `CMTaggedBufferGroupRef` declarations in `CoreMediaSoftLink` behind `HAVE(CM_TAGGED_BUFFER_GROUP)`; bare, clang rejects 19 lines in `pal/cf/CoreMediaSoftLink.h` with `-Wunguarded-availability-new`, and the non-optional soft links abort at `dlsym` on 16.1 |
| `ios16-cm-tagged-buffer-group-session` | gates the MV-HEVC helpers in `WebCoreDecompressionSession.mm` and sets `m_stereoSupported` to false when the switch is off, so no iOS 17 CoreMedia or VideoToolbox symbol is called from the decode session at 16.1 |
| `ios16-content-swipe-gesture-recognizer-deployment-gate` | puts a `__IPHONE_OS_VERSION_MIN_REQUIRED >= 260000` test on the iOS arm of `HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER`; 626 keys it on the platform alone, so a 16.1 build compiles the two `contentSwipeGestureRecognizer` sends in `ViewGestureControllerIOS.mm:86-89`, which `setAllowsBackForwardNavigationGestures:` reaches through `installSwipeHandler`, and the getter raises `doesNotRecognizeSelector:` because the 16.1 UIKit has no such selector on `_UINavigationInteractiveTransitionBase` |
| `ios16-corecrypto-curve25519-inline` | keeps WebCore from referencing `cccurve25519_make_*` externally, which 16.1 does not export and which makes the WebCore image fail to `dlopen` with `Symbol not found` |
| `ios16-coregraphics-pdf-area-of-interest-gate` | 626 defines `HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT` for every `PLATFORM(COCOA)`, so `UnifiedPDFPlugin.mm:2086` calls `CGPDFPageLayoutGetAreaOfInterestAtPoint` for every tagged PDF; 16.1 lacks that function while it has `CGPDFPageGetBoxRect`. The patch restores the 18.3.1 clause and keeps the `!defined` guard |
| `ios16-ctfontmanager-memory-safe-gate` | conditions `HAVE_CTFONTMANAGER_CREATEMEMORYSAFEFONTDESCRIPTORFROMDATA` on a 26.0 deployment target so the two calls at `FontCustomPlatformDataCoreText.cpp:112` and `:141` preprocess out; the 16.1 `CoreText` framework exports neither the public descriptor initializer nor the private `FPFontCreateMemorySafeFontsFromData` it calls, the `AllowedSPI-legacy.toml` name and the `AllowedSPI.toml` private-pair name each gain a `requires` clause |
| `ios16-extensionkit-termination-compile-fix` | widens the `terminateWithReason` declaration to `#if !USE(EXTENSIONKIT)` so the watchdog compiles when the flag is 0; 626 only, skipped on 18.3.1 |
| `ios16-imageio-hdr-surface-gate` | conditions `HAVE_SUPPORT_HDR_DISPLAY_APIS` on a 26.0 deployment target and `HAVE_SUPPORT_HDR_DISPLAY` on an 18.0 one, gives the two `CGImageSource` entry points a 17.0 macro and `CGImageGetContentHeadroom` an 18.0 one, and puts both SPI allowlist entries under `requires`; 626 opens the two display macros for every iOS build, so a 16.1 target compiles 23 names the 16.1 system does not export -- sixteen `IMAGEIO_EXTERN` names from `ImageIOSPI.h` plus seven CoreGraphics and ImageIO names absent from the 16.2 tbd and from every local header -- and each of the 23 is a strong dyld import, so a missing one stops the load |
| `ios16-iosurface-alpha-channel-mode-gate` | conditions `HAVE_IOSURFACE_ALPHA_CHANNEL_MODE` on a 26.0 deployment target on every platform but watchOS, where the macro already stays off; the 16.1 `IOSurface` framework exports none of the three `kIOSurfaceAlphaChannelMode` constants, and the block that lists them in `AllowedSPI.toml` gains `requires` in place |
| `ios16-ipc-message-number-translation` | the cross-generation message renumbering described above; the bare name serves the 18.3.1 tree and `-626` the 626 tree, since the hunks are anchored on each tree's own lines |
| `ios16-liquid-glass-deployment-gate` | conditions `HAVE_LIQUID_GLASS` on a 26.0 deployment target on all five platforms, fences the twelve scroll-pocket sends behind it, and wraps the four unguarded `isLiquidGlassEnabled()` callers in `WKFormAccessoryView.mm` and `WebPreferencesDefaultValuesCocoa.mm` so the macro-off build compiles; 626 opens the macro for every iOS build, so a 16.1 target compiles `topEdgeEffect`, `_setPocketColor:forEdge:` and `_setPrefersSolidColorHardPocket:forEdge:`, each of which raises `doesNotRecognizeSelector:` on a 16.1 device |
| `ios16-local-current-trait-collection-guard` | `traitCollectionByModifyingTraits:` is iOS 17; unguarded, 16.1 aborts in `RenderThemeIOS::cssValueToSystemColorMap` |
| `ios16-network-session-proxy-configurations-guard` | `setProxyConfigurations:` is iOS 17 and the `HAVE(NW_PROXY_CONFIG)` gate follows the SDK, so the call compiles and then crashes the Networking process |
| `ios16-nsurl-encoding-invalid-characters-gate` | 626 leaves `HAVE_NSURL_ENCODING_INVALID_CHARACTERS` on for every `PLATFORM(COCOA)` with no deployment-target test, so `PlatformPasteboardIOS.mm:455` sends `-[NSURL initWithString:encodingInvalidCharacters:]`; the 16.1 Foundation implements neither that initializer nor `+URLWithString:encodingInvalidCharacters:`, while `-initWithString:` answers true in the same probe. The patch restores the 18.3.1 five-platform version clause, and the `#else` arm at `:457` is the plain initializer that already exists in both trees |
| `ios16-passkit-deferred-payment-gate` | moves `HAVE_PASSKIT_DEFERRED_PAYMENTS` out of `#if HAVE(PASSKIT_FRAMEWORK)` and onto `PLATFORM(MAC) \|\| (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 160400) \|\| PLATFORM(VISION)`, so a 16.1 build stops compiling the `PKDeferredPaymentRequest` declaration at `Source/WebCore/PAL/pal/cocoa/PassKitSoftLink.h:84`; the class is iOS 16.4 per `PassKit.partial.sdkdb` (`"introduced": "16.4"`) and per the SDK header's `API_AVAILABLE(ios(16.4))`, and `PassKitSPI.h:64` imports that header under the same macro, so clang raises `-Werror,-Wunguarded-availability-new` through `Configurations/CommonBase.xcconfig:119`. Run 49144090972 stopped on it in `WebKitPlatform`; `WebCore`, `WebKit` and `TestIPC` compile the same declaration, and the WebCore-only downgrade below cannot reach the other three, while both measured trees carry the bare define, so both need the patch |
| `ios16-pdf-page-number-indicator-flush-updates-gate` | puts a `(PLATFORM(IOS) \|\| PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED < 260000` guard around `WKPDFPageNumberIndicator.mm:167`, where 626 sends the iOS 26.0 enum `UIViewAnimationOptionFlushUpdates` with no deployment-target test, so a 16.1 build stops on `-Werror,-Wunguarded-availability-new`; the guarded arm is the same five-argument call with `options:0`, so the duration, the delay, the `animations` block and the `completion` block that sets the alpha to 0 are unchanged, and the 626 line is kept byte for byte in the `#else` arm |
| `ios16-platform-have-deployment-gates` | restores the `__IPHONE_OS_VERSION_*` conditions 18.3.1 puts on 32 `PlatformHave.h` macros and 626 dropped; without them a 16.1 target compiles iOS 17 API and dies at `UIUserInterfaceIdiomVision` in `UserInterfaceIdiom.mm` |
| `ios16-secure-coding-nsurlrequest-gate` | restores the 18.3.1 five-platform version clause on `HAVE_WK_SECURE_CODING_NSURLREQUEST`, which 626 defines for every `PLATFORM(COCOA)`; with the macro on, `CoreIPCNSURLRequest.mm` compiles its private-SPI arm and sends `_webKitPropertyListData` at `:189` and `_initWithWebKitPropertyListData:` at `:497`, and the 16.1 libobjc answers `class_respondsToSelector:` false for both |
| `ios16-secure-coding-protectionspace-gate` | deletes the `PlatformHave.h:1841-1843` tail block whose `!defined(...) && PLATFORM(COCOA)` condition redefines `HAVE_WK_SECURE_CODING_NSURLPROTECTIONSPACE` for every Cocoa platform after the version clause at `:1240-1246` declines to; the clause then stands alone, and `CoreIPCNSURLProtectionSpace` stops compiling its private-SPI arm at 16.1 |
| `ios16-spi-audit-legacy-allowlist-split` | moves six names out of the one ungated `[[legacy]]` block in `AllowedSPI-legacy.toml` into four blocks carrying `requires-os = ["iOS >= 17.00"]`; at a 16.1 deployment target the audit sees no import for any of them and stops `PhaseScriptExecution "Audit SPI use"`, which is run 49002233461's failure. The four names it recorded are `PKDisbursementPaymentRequest`, `initWithMediaEnvironment:`, and the two `UIAccessibility` inline-completion symbols; the two privacy selectors join them because the privacy gate turns off their only send sites |
| `ios16-spi-audit-legacy-coregraphics-symbols` | moves `CGStyleCreateColorMatrix`, `CGStyleCreateGaussianBlur` and `CGPDFPageLayoutGetAreaOfInterestAtPoint` out of the two ungated `[[legacy]]` blocks into blocks carrying `requires-os = ["iOS >= 17.00"]`. Without it the two gates above stop every import and the audit reports `allowed symbol "..." is not used` at `PhaseScriptExecution "Audit SPI use"`. Its hunks are computed against the file the split patch leaves, so it sorts after it |
| `ios16-swift-availability-at-16.1` | the three Swift files run 49403564801 stopped on that no feature macro governs: `WKStageModeOrbitSimulator.swift` is `#if canImport(SwiftUI)` so `ENABLE_SWIFTUI=0` never reaches it, and `WKWebsiteDataStore+SwiftOverlay.swift` carries no macro at all. Both go into `WK_EXCLUDED_SWIFT_IN_FILE_NAMES_IPHONE_ONLY[sdk=iphone*]`, the two lines the patch inserts after the list at `Source/WebKit/Configurations/WebKit.xcconfig:335`, which the aggregate line above it appends to the list, so the exclusion stops at the iPhone SDKs and neither has a live caller there — `WebModelPlayer.mm:386` sits under `ENABLE(GPU_PROCESS_MODEL)` and `WKStageMode.swift:58` under `ENABLE_MODEL_PROCESS`, both 0. The scope keeps `macosx`, where `proxyConfigurations` is the Swift spelling of a shipped macOS 14.0 property, and `xros`, where `canImport(SwiftUI)` is true so the arm at `:39` compiles — its `UnitCurve` reference at `:36` is what `build.log:165764` reports as iOS 17.0-only — building both files as before; no xros build was measured, so that platform was left alone as a precaution. `WebPageProxy.swift` is annotated instead of excluded, `@available(iOS 16.4, *)` on both of its `extension WebKit.WebPageProxy` blocks, because that file carries `editorState`, an internal member the same-target `WKTextSelectionController.swift` reads; excluding the file would drop it |
| `ios16-text-cursor-and-conversation-context-gate` | adds the deployment-target term the 626 tree dropped from two `PlatformHave.h` blocks: `HAVE_UI_TEXT_CURSOR_DROP_POSITION_ANIMATOR` becomes `(!(PLATFORM(IOS) \|\| PLATFORM(MACCATALYST)) \|\| __IPHONE_OS_VERSION_MIN_REQUIRED >= 170400) && ...` and `HAVE_UI_CONVERSATION_CONTEXT` becomes `PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 180400`. Both blocks name types as ivar or parameter types, so the errors are on the declarations: `UITextCursorView` is iOS 17.0 at `WKContentViewInteraction.h:662:22`, `UITextCursorDropPositionAnimator` is 17.4 at `:663:15` (the later of the two, which is why the term is 170400 and not 170000), and `UIConversationContext` is 18.4 at `:1061:64` and `WKWebViewInternal.h:442:15`. Those are four of the fourteen `-Wunguarded-availability-new` errors run 49838223356 stopped `Build` on; `__has_include` could not have closed either block because the 27.2 SDK carries both headers, so that test is true at every target |
| `ios16-ui-glass-effect-deployment-gate` | turns the 626 tree's unconditional `HAVE_UI_GLASS_EFFECT` into a deployment-target condition, so a 16.1 build stops compiling `WKPDFPageNumberIndicator.mm:80`'s `+[UIButtonConfiguration glassButtonConfiguration]`; the 16.1 UIKit implements `+plainButtonConfiguration` but not this one, which the SDK database dates to `"introduced": "26"` |
| `ios16-ui-window-scene-geometry-coordinate-space-gate` | puts an `__IPHONE_OS_VERSION_MIN_REQUIRED >= 170000` clause on `HAVE_UI_WINDOW_SCENE_GEOMETRY_COORDINATE_SPACE`, so a 16.1 build takes the `#elif PLATFORM(IOS) || PLATFORM(MACCATALYST)` arm and records `CGSizeZero` instead of sending `coordinateSpace`, which neither `UIWindowSceneGeometry` nor `UIScene` implements on 16.1; it also adds a `respondsToSelector:` test in front of the `isInteractivelyResizing` read at `WKWebViewIOS.mm:1247`, which 16.1 does not implement either |
| `ios16-uikit-scrollbar-color-spi-deployment-gate` | restores the deployment-target term upstream wrote for `HAVE_UIKIT_SCROLLBAR_COLOR_SPI` and the 626 tree dropped: the block is `b98f504bcb`'s three arms with the `260000` terms `2726e5dbb0` deleted alongside its 26.2 deployment floor, so at 16.1 all fourteen lines across the five UIKit sites compile out, including the six reads of the two indicator-colour getters that no runtime test covers; the same patch also gives the `ScrollingTreeScrollingNodeDelegateIOS.mm` sends the `respondsToSelector:` test `WKWebViewIOS.mm` already carries, inside the exception block that site already had, while `WKWebViewIOS.mm` keeps the test alone because an exception block in `-_updateScrollViewForTransaction:` would swallow unrelated failures |
| `ios16-uiscrollview-scroll-indicator-color-guard` | wraps the four `-_setHorizontal/VerticalScrollIndicatorColor:` sends in `WKWebViewIOS.mm` behind one `respondsToSelector:` test on both setters; the 16.1 `UIScrollView` implements neither, and the block is not inside `BEGIN_BLOCK_OBJC_EXCEPTIONS`, so an ungated send throws uncaught |
| `ios16-uitouch-rollangle-deployment-gate` | adds an iOS 17.5 clause to `HAVE_UITOUCH_ROLLANGLE`, which 626 keys on the platform alone; `-[UITouch rollAngle]` is 17.5 (`UIKitCore.partial.sdkdb` records the `UITouch` property as introduced `17.5`, and the 16.1 device lists 89 instance methods without `rollAngle` or `setRollAngle:`), so at a 16.1 target the unguarded block compiles `return touch.rollAngle;` at `WKTouchEventsGestureRecognizer.mm:241` into the UI process; the same macro also guards the `ExposeRollAngleAsTwistEnabled` preference at `UnifiedWebPreferences.yaml:2154`, so one macro edit removes the read and the setting together |
| `ios16-vector-data-private-callers` | rewrites `magicCookie.data()` at `WebMAudioUtilitiesCocoa.mm:397` to `mutableSpan().data()`; 626 keeps `Vector::data()` in its private section while the deployment-target patch makes that line compile at 16.1 |
| `ios16-webcore-unguarded-availability-downgrade` | appends `-Wno-error=unguarded-availability` to `Source/WebCore/Configurations/Base.xcconfig:90`, the same downgrade the two `ios27-*` patches make for ANGLE and WebGPU; 626 hands the group to every target as an error through `Configurations/CommonBase.xcconfig:119`, while 18.3.1 sets no such group at `:62` and logs 2839 diagnostics across 114 file:line sites with no error; the eight sites this patch is written for (`CoreMLSoftLink.h:32`/`:33`, `PassKitSoftLink.h:81`, `AVFoundationSPI.h:257`, `CDMInstanceFairPlayStreamingAVFObjC.mm:1637`, `GradientRendererCG.cpp:693`, `IOSurface.mm:620`, `VideoMediaSampleRenderer.mm:59`) all fire inside WebCore-target compilations at 18.3.1 and those WebCore instances are covered by the WebCore flag list; `PassKitSoftLink.h:81` also fires under `WebKit`, `WebKitPlatform` and `TestIPC`, and `AVFoundationSPI.h:257` under `PAL` and `WebKit`, and those non-WebCore instances are not covered because each target sets its own `WARNING_CFLAGS`; on 626 target `PAL` reports none of these diagnostics; the four soft-link headers wrap their declarations in `#if !__has_feature(modules)` and every PAL unit carries `-fmodules`, but a local clang drops `-fmodules` when `-fno-cxx-modules` appears on the same command line (626 PAL carries both), so the counts are recorded here without a confirmed cause |
| `ios16-writing-tools-deployment-gate` | restores the deployment-target terms 18.3.1 puts on `ENABLE_WRITING_TOOLS` and on the `WKWebViewConfiguration.h` arm it feeds. 626 keys the macro on `PLATFORM(MAC) \|\| PLATFORM(IOS) \|\| PLATFORM(MACCATALYST) \|\| PLATFORM(VISION)` with no version, so a 16.1 build compiles WebCore's PrivateHeader `CocoaWritingToolsTypes.h` — nine iOS 18.0 names, reported once per including translation unit — and `WKWebViewConfiguration.h:244:23` names `UIWritingToolsBehavior`. That is ten of the fourteen errors run 49838223356 stopped on. The macro is the seam because that file opens with `#if ENABLE(WRITING_TOOLS)` and so does every consumer of the two aliases, but closing it alone would delete `-setSupportsAdaptiveImageGlyph:`/`-supportsAdaptiveImageGlyph` and `-isWritingToolsActive`, whose properties `WKWebViewConfiguration.h:238` and `WKWebView.h:705` declare with no guard; the patch moves both implementations out of the block first, because a 16.1 build that lost them would auto-synthesise each property and return 0 with no diagnostic. The macOS arm also carries `__MAC_OS_X_VERSION_MIN_REQUIRED >= 150000`, since the AppKit arm at `:245` requires macOS 15 and an unversioned macro would be 1 on macOS 14 where the declaration is gone. `__IPHONE_OS_VERSION_MAX_ALLOWED` cannot close this: it answers what the SDK carries, and the 27.2 SDK carries all ten names. The same patch puts `requires = [ "ENABLE_WRITING_TOOLS" ]` on the `[[temporary-usage]]` block of `Source/WebCore/Configurations/AllowedSPI.toml` that allows `_WTTextEffectManager` and `_WTTextPreview`, because both references sit inside that macro and the SPI audit would otherwise report them as allowed classes that are not used |
| `ios16-xpc-bootstrap-compat` | `XPCServiceMain` reads `ContainerEnvironmentVariables` from the bootstrap dictionary without a null check; on a 16.1 dictionary `xpc_dictionary_apply(NULL, ...)` gets the helper SIGKILLed |
| `ios16-xpc-service-bundle-identifier` | drops the `.Service` suffix from the three service bundle identifiers, without which launchd never selects the service the UI process asks for |
| `ios16-uitextitem-warning-view-deployment-gate` | gates the two `UITextViewDelegate` methods `_WKWarningView.mm:526` and `:534` declare, whose parameter and return types `UITextItem`, `UITextItemContentTypeLink` and `UITextItemMenuConfiguration` are iOS 17.0 with no `API_AVAILABLE` on the declaration, so a 16.1 build is the four `-Wunguarded-availability-new` errors run 49726369746 stopped `Build` on at `:526:73`, `:528:33`, `:534:4` and `:534:96`; the `#else` arm restores the 18.3.1 `-textView:shouldInteractWithURL:inRange:interaction:` delegate, because `-clickedOnLink:` at `:569` is the only resolver for the two safe-browsing sentinels `BrowsingWarningCocoa.mm:176` and `:188` attach and `HAVE_SAFE_BROWSING` carries no deployment-target term |
| `ios16-material-hosting-deployment-gate` | puts a `__IPHONE_OS_VERSION_MIN_REQUIRED >= 260000` test on the iOS and macCatalyst arm of `HAVE_MATERIAL_HOSTING`; 626 keys it on the platform alone, so a 16.1 build compiles `WKMaterialHostingSupport.swift`, whose whole body sits under `#if HAVE_MATERIAL_HOSTING` with no `@available` annotation, and its five `Material._glass` sites and its `materialEffect(_:in:)` call are iOS 26.0 while its two `CAHostingLayer` sites are iOS 18.0; run 49618991221 stopped `Build` at exit 65 on those eight sites, and 26.0 rather than 18.0 is the floor because the strictest family sets it |

`ios18-public-sdk-*` — 17 patches for building an 18.3 or 626 tree against the public SDK at 16.1:

| Patch | Fault it prevents |
| --- | --- |
| `ios18-public-sdk-avplayerlayer-metrics` | `LocalSampleBufferDisplayLayer` and the AVFoundation metrics API do not exist at 16.1 |
| `ios18-public-sdk-daemon-xpc-activity` | `DaemonUtilities.mm` uses `xpc_activity`, which is macOS-only; the iOS side becomes a no-op |
| `ios18-public-sdk-extensionkit-extension-exclusion` | excludes the ExtensionKit extension sources under the public SDK |
| `ios18-public-sdk-iosurface-memory-ledger-tags` | SDK 17.4 and later already declare the same enum, so the local typedef redefines it |
| `ios18-public-sdk-libpas-ulock-flags` | `os_unfair_lock_lock_with_flags` is not public at 16.1, so libpas pins `PAS_USE_ULOCK_FLAGS_API 0` |
| `ios18-public-sdk-mediaplayermetrics` | the MediaSource metrics path has no 16.1 answer and returns `nullopt` |
| `ios18-public-sdk-networkcontext-property` | `CFNetworkSPI.h` gates the `_networkContext` declaration on the maximum SDK and the consumer on the minimum; the patch declares it |
| `ios18-public-sdk-pal-swift-include-paths` | restores the `pal/` and `PAL/pal` include paths that the `_IOS_BEFORE_17` branch drops |
| `ios18-public-sdk-processlauncher-xpc-pid` | the public SDK does not declare `xpc_connection_get_pid`; the pid comes back through the helper's reply and reads 0 when absent, which the `ProcessAssertion` path already handles |
| `ios18-public-sdk-remoteinspector` | `xpc_connection_create_mach_service` is unavailable, so the call logs instead |
| `ios18-public-sdk-restricted-opener-domains` | `RestrictedOpenerDomainsController` exists only from iOS 18.0; the code moves behind `ENABLE(ADVANCED_PRIVACY_PROTECTIONS)` |
| `ios18-public-sdk-text-extraction-availability` | `WKTextExtractionItem.swift` needs `@available(iOS 17.0)` |
| `ios18-public-sdk-videoperformancemetrics` | `VideoMediaSampleRenderer` metrics are empty on iOS |
| `ios18-public-sdk-webpushd-and-daemon-entry` | the `PCMDaemonEntryPoint` and `PushClientConnection` mach services are macOS-only |
| `ios18-public-sdk-webpushtool-mach-service` | the same for `WebPushToolConnection` |
| `ios18-public-sdk-xpc-main` | adds `WK_ROOTLESS_FRAMEWORKS_ROOT = /var/jb/Library/WebKitOverride` and the rpath to `BaseXPCService.xcconfig`, so the helpers read the override directory too |
| `ios18-public-sdk-xpc-pid-and-mach-service` | `ConnectionCocoa` and `DaemonConnectionCocoa` return 0 for the pid and mach service on iOS |

`ios18-xpc-*` — 2 patches for the registered-port helper launch, without which JavaScriptCore dies as
soon as it writes its first JIT page: `ios18-xpc-registered-port-helper` is the helper-side client,
bootstrap reply and timeout logging; `ios18-xpc-registered-port-ui` is `launchWithRegisteredPort` on
the UI side, using `posix_spawnattr_set_registered_ports_np` and marking the helper debugged. Both are
generated against the 626 tree, and the apply loop has no `case` for this family. The third patch
these two rely on, `ios18-public-sdk-xpc-main`, is listed under `ios18-public-sdk-*` above.
`scripts/check-registered-port-spawn.py` pins all three by whole-file SHA-256 and by golden text, and
`Refuse a registered-port patch that no longer matches its pins` runs it before the build; see
[`ios16-registered-port-spawn-gate.md`](docs/ios16-registered-port-spawn-gate.md) for what each pin
proves and why a digest has to move with any edit.

`ios27-*` — 2 patches for a warning group the 626 tree made fatal in the targets that inherit it:

| Patch | Fault it prevents |
| --- | --- |
| `ios27-angle-unguarded-availability` | the 626 tree's `Configurations/CommonBase.xcconfig:119` adds `-Werror=unguarded-availability` to `WK_COMMON_WARNING_CFLAGS`, which every target inherits through `WARNING_CFLAGS`, ANGLE included. ANGLE's Metal format table names 14 `MTLPixelFormatBC*` constants that exist only from iOS 16.4, so at the 16.1 deployment target the compile stops after 19 errors. The patch appends `-Wno-error=unguarded-availability` to ANGLE's own `WARNING_CFLAGS` in `Source/ThirdParty/ANGLE/Configurations/Base.xcconfig`, downgrading the group for that target alone; WebKit's own sources keep the error. The hunk is zero-context and matches both the 626 tree and 18.3.1, where the flag is never set and the patch changes nothing observable |
| `ios27-webgpu-unguarded-availability` | the WebGPU target inherits the same `-Werror=unguarded-availability` through `Source/WebGPU/Configurations/Base.xcconfig:24`, which includes `Configurations/CommonBase.xcconfig`, and the WGSL compile line in the 47862358528 log carries the group before the target's own flags. `Source/WebGPU/WebGPU/Texture.mm` names the same 14 `MTLPixelFormatBC*` constants in both `#if !PLATFORM(WATCHOS)` blocks, so all 28 references are unguarded on iOS; the log never reached them because ANGLE failed first. The patch inserts `OTHER_CFLAGS = $(inherited) -Wno-error=unguarded-availability;` between `SUPPORTED_PLATFORMS = ...;` and `SUPPORTS_MACCATALYST = YES;`, which lands after `WARNING_CFLAGS` on the compile line, so the group is downgraded for the WebGPU project's targets alone; WebKit's own sources keep the error. The workflow's existing `-Wno-error` in `OTHER_CFLAGS` does not cover the group: a group-specific `-Werror=` outranks a later blanket `-Wno-error`, which is why the 19 ANGLE errors occurred at all. The flag goes in `OTHER_CFLAGS` because a second `WARNING_CFLAGS` assignment in the same file would leave this file with two assignments, a shape neither tree contains and whose `$(inherited)` resolution is unverified, so line 96's flag list could silently drop. The hunk is zero-context and matches both the 626 tree and 18.3.1, where the group is never fatal and the patch changes nothing observable |

The two worktree dumps, `webkit_iOS_16.3.1-worktree-20260412-004539.patch` and
`webkit_iOS_16.4.1-worktree-20260411-143740.patch`, are whole-tree snapshots that match only their own
tag. The apply loop skips both by name, which is why a build from one sets `apply_patch=false`.

`dopamine-basebin/` holds five patches to Dopamine's `BaseBin`, built by
[`basebin-build.yml`](.github/workflows/basebin-build.yml) from a `dopamine_ref` and a space-separated
patch list:

- `0001-dyldhook-allow-framework-override` makes dyld accept a framework tree outside the shared cache.
- `0001-systemhook-set-search-paths` writes `DYLD_FRAMEWORK_PATH`, `__XPC_DYLD_FRAMEWORK_PATH`,
  `DYLD_LIBRARY_PATH` and `__XPC_DYLD_LIBRARY_PATH` for every spawned process, unless the
  `DisableJBFrameworkPath` boolean in `config.plist` turns it off.
- `0002-systemhook-limit-search-paths-to-webkit-helpers` narrows that injection to the helpers named
  in `WebKitHelperProcesses`.
- `0004-systemhook-allow-ui-override` extends it to the UI processes named in
  `UISearchPathProcesses`.
- `0003-launchdhook-mark-webkit-helpers-debugged` marks the helpers debugged.

## Documentation

`docs/` holds 59 records, grouped by what they answer.

Using and installing the override (6):

- [`webkit-override.md`](docs/webkit-override.md) — what the package does, the settings pane, and the
  keys it writes.
- [`webkit-override-agent.md`](docs/webkit-override-agent.md) — step-by-step runbook with a pass/fail
  criterion per step.
- [`webkit-override-install.md`](docs/webkit-override-install.md) — install manual for a fresh device.
- [`rootless-deb-override-invariant.md`](docs/rootless-deb-override-invariant.md) — the three source
  literals that must all resolve to `/var/jb/Library/WebKitOverride`.
- [`device-deb-helper-spawn-check.md`](docs/device-deb-helper-spawn-check.md) — scanning a packaged
  binary for the helper-spawn markers before installing it.
- [`scan-secrets-gate.md`](docs/scan-secrets-gate.md) — which four trees the pre-package scan covers,
  the `<device-ip>` / `<hotspot-ip>` placeholders, and why the root list has its own test.

The whole-18.3 route (5):

- [`ios16-whole-18.3-deployment-path.md`](docs/ios16-whole-18.3-deployment-path.md) — replacing all
  seven images with 18.3, each claim marked proven, disproved or untested.
- [`ios16-branch-a-deployment-path.md`](docs/ios16-branch-a-deployment-path.md) — what to do after the
  endpoint probe answers (A), and where (A) and (B) merge.
- [`ios16-override-path-alignment.md`](docs/ios16-override-path-alignment.md) — which `WebKit` a helper
  loads when the `.xpc` and basebin name different directories.
- [`ios16-next-build-go-no-go.md`](docs/ios16-next-build-go-no-go.md) — the decision book for the next
  build.
- [`ios16-translation-payload-gaps.md`](docs/ios16-translation-payload-gaps.md) — what remains after
  the translation layer, checked section by section.

IPC and XPC (8):

- [`ios16-ipc-layer-audit.md`](docs/ios16-ipc-layer-audit.md) — why a 16.1 UI process and an 18.3
  helper terminate on the first message.
- [`ios16-ipc-message-number-translation.md`](docs/ios16-ipc-message-number-translation.md) — the design
  of the renumbering layer and where its one hook may live.
- [`ios16-bootstrap-contract.md`](docs/ios16-bootstrap-contract.md) — key-by-key comparison of the
  bootstrap message both generations read.
- [`ios16-all-18.3-xpc-endpoint-audit.md`](docs/ios16-all-18.3-xpc-endpoint-audit.md) — why the four
  WebKit endpoints leave the per-pid domain, and the minimal fix list.
- [`ios16-xpc-listener-artifact-verification.md`](docs/ios16-xpc-listener-artifact-verification.md) —
  whether the listener patch reached a shipped deb, read from the binary.
- [`ios16-launchd-xpc-resolution-gap.md`](docs/ios16-launchd-xpc-resolution-gap.md) — why an app's own
  `XPCServices` resolves and one under `/var/jb` does not.
- [`ios16-override-endpoint-probe.md`](docs/ios16-override-endpoint-probe.md) — the probe script's two
  verdicts and the meaning of each step.
- [`ios16-webprocess-creation-parameters-diff.md`](docs/ios16-webprocess-creation-parameters-diff.md) —
  16.1 versus 18.3 `WebProcessCreationParameters`, against a `PAC_EXCEPTION` crash.

dyld, basebin and the load chain (7):

- [`ios16-dyld-identity-and-load-conditions.md`](docs/ios16-dyld-identity-and-load-conditions.md) —
  dyld's identity test and the two conditions that decide whether a `/var/jb` image loads.
- [`ios16-framework-load-chain.md`](docs/ios16-framework-load-chain.md) — the dependency edges between
  the seven 18.3 images, measured one by one.
- [`ios16-webkit-chain-uuid-read-through-the-preboot-symlink.md`](docs/ios16-webkit-chain-uuid-read-through-the-preboot-symlink.md)
  — why a seven-step chain reported `loaded=true` with empty uuids.
- [`ios16-patched-dyld-install-and-verify.md`](docs/ios16-patched-dyld-install-and-verify.md) —
  installing a dyld carrying the two hooks, reversibly.
- [`ios16-basebin-dyld-signature-25600.md`](docs/ios16-basebin-dyld-signature-25600.md) — where the
  25600-byte signature body of `gen/dyld` comes from.
- [`ios16-basebin-helper-decouple-20261207.md`](docs/ios16-basebin-helper-decouple-20261207.md) — why
  the helper list stopped being derived from path shape.
- [`dopamine-basebin-webkit-override.md`](docs/dopamine-basebin-webkit-override.md) — what the two
  `BaseBin` hooks change, with build, install, rollback and the reason the route is closed.

Runtime dependencies and API surface (4):

- [`ios16-runtime-dependency-audit.md`](docs/ios16-runtime-dependency-audit.md) — every dylib the five
  shipped binaries load, and which of them 16.1 has.
- [`ios16-host-api-availability.md`](docs/ios16-host-api-availability.md) — the `WKWebView` selectors
  host apps send that 18.3 no longer implements.
- [`ios17-api-audit.md`](docs/ios17-api-audit.md) — ObjC messages above iOS 16.1 in a shipped deb,
  from compiler diagnostics and disassembly.
- [`ios16-host-generation-pin-20261203.md`](docs/ios16-host-generation-pin-20261203.md) — the three
  dependency paths and where each one fails today.

Building (27):

- [`ios16-coregraphics-deployment-gates.md`](docs/ios16-coregraphics-deployment-gates.md) — 626
  defines `HAVE_CGSTYLE_COLORMATRIX_BLUR` and `HAVE_COREGRAPHICS_WITH_PDF_AREA_OF_INTEREST_SUPPORT`
  for every `PLATFORM(COCOA)`, so three CoreGraphics functions the 16.1 device lacks compile in; the
  two patches that restore the 18.3.1 version clauses, the third that gates the three SPI names those
  clauses stop importing, and why that third patch sorts after the allowlist split.
- [`ios16-advanced-privacy-protections-deployment-gate.md`](docs/ios16-advanced-privacy-protections-deployment-gate.md)
  — why `/usr/lib/libobjc.A.dylib` on 16.1 implements neither privacy selector, what the four send
  sites do with them, and why the `PlatformHave.h` macro is the one seam instead of four call-site
  guards. The same record covers the two iOS 17.0 geometry reads (`UIWindowSceneGeometry.coordinateSpace`
  and `UIScene.coordinateSpace`) and the two missing `UIScrollView` indicator-colour setters.
- [`ios16-spi-audit-legacy-allowlist-split.md`](docs/ios16-spi-audit-legacy-allowlist-split.md) — the
  six ungated `AllowedSPI-legacy.toml` names the 16.1 audit reports as unused, and why the gate is
  `requires-os` rather than `requires`.
- [`ios16-nsurl-encoding-invalid-characters-gate.md`](docs/ios16-nsurl-encoding-invalid-characters-gate.md)
  — the 16.1 `NSURL` probe readings, the one pasteboard send site, and why turning the macro off is
  safe where the `#else` arm already exists.
- [`ios16-passkit-deferred-payment-gate.md`](docs/ios16-passkit-deferred-payment-gate.md) — the
  `PassKitSoftLink.h:84` error run 49144090972 stopped on, the 16.4 annotation three sources agree on,
  the three target projects the WebCore-only downgrade cannot reach, and why gating the macro beats a
  second per-target flag downgrade.
- [`ios16-ccache-cross-run-reuse.md`](docs/ios16-ccache-cross-run-reuse.md) — why ccache looks like it
  never hits across runs, and how the cache layers.
- [`ios16-cm-tagged-buffer-group-gates.md`](docs/ios16-cm-tagged-buffer-group-gates.md) — why 626 fails
  on `pal/cf/CoreMediaSoftLink.h` at a 16.1 deployment target, and the one switch the three
  `cm-tagged-buffer-group-*` patches share.
- [`ios16-vector-data-private-data.md`](docs/ios16-vector-data-private-data.md) — 626 moves
  `Vector::data` into the private section, and the single 16.1 call site that then fails.
- [`ios16-avsamplebuffer-video-renderer-gate.md`](docs/ios16-avsamplebuffer-video-renderer-gate.md) —
  the three `-Wunguarded-availability-new` errors run 48939417381 stopped on, and why the patch
  conditions `HAVE_AVSAMPLEBUFFERVIDEORENDERER` on the deployment target.
- [`ios16-uitouch-rollangle-gate.md`](docs/ios16-uitouch-rollangle-gate.md) — why
  `HAVE_UITOUCH_ROLLANGLE` needs an iOS 17.5 clause, the three independent readings that date
  `-[UITouch rollAngle]` to 17.5, and why the threshold is `170500` rather than `175000`.
- [`ios16-writing-tools-deployment-gate.md`](docs/ios16-writing-tools-deployment-gate.md) — the
  fourteen iOS 17.0 to 18.4 type names run 49838223356 stopped `Build` on, why
  `__IPHONE_OS_VERSION_MAX_ALLOWED` cannot close any of them, the `CommonBase.xcconfig:119` versus
  `:62` reading that decides whether the group is an error at all, and the two public properties a
  closed `ENABLE_WRITING_TOOLS` would have deleted silently.
- [`ios16-webcore-unguarded-availability-downgrade.md`](docs/ios16-webcore-unguarded-availability-downgrade.md)
  — 626 promotes the group to an error for every target, and the patch downgrades it for the WebCore
  project alone.
- [`ios16-liquid-glass-deployment-gate.md`](docs/ios16-liquid-glass-deployment-gate.md) — the three
  scroll-pocket selectors that terminate a 16.1 UI process, the four `isLiquidGlassEnabled()` call
  sites the macro has to wrap, and why `HAVE_LIQUID_GLASS` belongs at a 26.0 deployment target.
- [`ios16-uikit-scrollbar-color-spi-gate.md`](docs/ios16-uikit-scrollbar-color-spi-gate.md) — the four `UIScrollView`
  indicator-colour selectors 16.1 does not implement, the fourteen lines across five files that use them, and why the
  fix has both the restored 26.0 macro gate and the capability tests at the two send sites.
- [`ios16-avaudioapplication-deployment-gate.md`](docs/ios16-avaudioapplication-deployment-gate.md) —
  the three iOS 17.0 AVFAudio references `HAVE_AVAUDIOAPPLICATION` pulls into a 16.1 build, the
  `RELEASE_ASSERT` that the two non-optional constant links hit once a constant is read, and why
  the warnings the class references now compile into leave that runtime abort as the real hazard.
- [`ios16-content-swipe-gesture-recognizer-gate.md`](docs/ios16-content-swipe-gesture-recognizer-gate.md)
  — the two `contentSwipeGestureRecognizer` sends a 16.1 build compiles, and why
  `HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER` belongs at a 26.0 deployment target.
- [`ios16-material-hosting-deployment-gate.md`](docs/ios16-material-hosting-deployment-gate.md) — the
  eight `WKMaterialHostingSupport.swift` sites run 49618991221 stopped `Build` on, why the floor
  is 26.0 rather than the 18.0 the two `CAHostingLayer` sites alone would justify, and the three
  surfaces the one macro turns off together.
- [`ios16-uitextitem-warning-view-deployment-gate.md`](docs/ios16-uitextitem-warning-view-deployment-gate.md) —
  the four iOS 17.0 `UITextItem` declarations run 49726369746 stopped `Build` on, and the 18.3.1
  link delegate the `#else` arm restores.
- [`ios16-imageio-hdr-surface-gate.md`](docs/ios16-imageio-hdr-surface-gate.md) — the 23 ImageIO and
  CoreGraphics names a 16.1 build imports, the two `PlatformHave.h` macros that let them in, and the
  three narrower macros the patch adds for the names that arrive before 26.0.
- [`ios16-ui-glass-effect-gate.md`](docs/ios16-ui-glass-effect-gate.md) — `+[UIButtonConfiguration
  glassButtonConfiguration]` is iOS 26, the PDF page number indicator sends it on every iOS device,
  and the patch gates `HAVE_UI_GLASS_EFFECT` on the deployment target.
- [`ios16-pdf-page-number-indicator-flush-updates-gate.md`](docs/ios16-pdf-page-number-indicator-flush-updates-gate.md) —
  the iOS 26.0 `UIViewAnimationOptionFlushUpdates` enum 626 sends at `WKPDFPageNumberIndicator.mm:167`
  with no deployment-target test, the `options:0` arm a 16.1 build takes instead, and why the guard is
  local rather than a new `HAVE_` macro.
- [`ios16-wkwebview-interactive-resize-guard.md`](docs/ios16-wkwebview-interactive-resize-guard.md) — the
  `isInteractivelyResizing` read at `WKWebViewIOS.mm:1247`, the full enclosing method and why it has no exception
  block, the proof that the merged window-scene geometry gate already carries the `respondsToSelector:` guard, why no
  second patch can exist beside it, and the polarity hole `check-interactive-resize-guard.py` closes.
- [`ios16-registered-port-spawn-gate.md`](docs/ios16-registered-port-spawn-gate.md) — the three registered-port
  patches `scripts/check-registered-port-spawn.py` pins by digest and golden text, what each pinned region proves, the
  `#if USE(EXTENSIONKIT)` enclosure the pin cannot cover, and why a digest has to move with any edit to those patches.

- [`ios16-secure-coding-deployment-gates.md`](docs/ios16-secure-coding-deployment-gates.md) — the two
  `WK_SECURE_CODING_*` macros 626 leaves on for every Cocoa platform, the tail block at
  `PlatformHave.h:1841` that defeats the protection-space version clause, and the checker's six states.
- [`ios16-cgalphagate-deployment-gates.md`](docs/ios16-cgalphagate-deployment-gates.md) — the four CoreGraphics,
  CoreText and IOSurface symbols a 16.1 device does not export and the three `PlatformHave.h` switches that have
  to stay off until 18.0 or 26.0, with the allowlist `requires` clauses the same patches add.
- [`ios16-swift-feature-exclusions.md`](docs/ios16-swift-feature-exclusions.md) — the seven and then
  the eleven availability errors runs 49226264239 and 49403564801 stopped the `Build` step on, the
  two feature macros that own the first three Swift files, the one patch the other three need, and
  how `GCC_PREPROCESSOR_DEFINITIONS` reaches the Swift frontend through the platform-args `.resp`.
- [`ios16-626-xcode27-build-gates.md`](docs/ios16-626-xcode27-build-gates.md) — which gates can stop a 626 build on
  `Xcode_27.2`, and the three classes whose answer the toolchain changes: the pinned `MacOSX27.0.sdk`, the
  `-Werror=unguarded-availability` diagnostics, and every target after `WebKit`, which has never compiled on 27.2.

What CI executes (2):

- [`pages-detector-suites-ci-gate.md`](docs/pages-detector-suites-ci-gate.md) — the three suites the
  step runs, two over `pages/detectors.js` and one over `pages/matcher.js`, what each pins, why
  `node-version` is pinned to 24.22.3, and why a run that skips every case exits non-zero.
- [`ios16-workflow-context-availability.md`](docs/ios16-workflow-context-availability.md) — the Context
  availability table the checker enforces row by row, the job-level `runner.temp` that made GitHub
  reject a workflow at load time, and why the table is parsed in Python instead of by actionlint.

## Known limitations and troubleshooting

- The 626 tree does not build its WebGPU target at a 16.1 deployment target. Run 47873004789 stopped
  there with 24 errors of the form `error: '<Type>' is only available in iOS 16.4.0 or newer`:
  `Buffer.swift` 4 (lines 28, 39, 44, 58), `CommandEncoder.swift` 18 (lines 37, 38, 47, 48, 51, 65,
  75, 85, 95, 96, 98, 113, 121, 129, 154, 160, 291, 300), `Queue.swift` 2 (lines 31, 36). The
  iPhoneOS 27.2 SDK marks the Metal types those classes wrap `@available(iOS 16.4, *)` — `Buffer.h:68`
  and `Buffer.h:98` take `id<MTLBuffer>`, and `Queue.h:81`, `:114`, `:117` and `:164` do the same — and
  Swift's C++ interop propagates that annotation onto the exported `WebGPU.Buffer`,
  `WebGPU.CommandEncoder` and `WebGPU.Queue` classes, so no Swift code can name them at 16.1. The
  remedy is not a source patch: pass `ENABLE_WEBGPU_SWIFT=` on the `Tools/Scripts/build-webkit`
  command line in `.github/workflows/build-webkit.yml`, in the block that already passes
  `IPHONEOS_DEPLOYMENT_TARGET`, `ONLY_ACTIVE_ARCH` and `GCC_TREAT_WARNINGS_AS_ERRORS`. The xcconfig
  cannot scope it, because neither tree conditions any value on the deployment target and
  `[sdk=iphone*]` covers every iPhone SDK. The workflow now passes that override. One part
  is unverified: `Source/WebGPU/Configurations/WebGPU.xcconfig:141` drops every `.swift` file through
  `EXCLUDED_SOURCE_FILE_NAMES_ = *.swift;`, but whether that also excludes the generated
  `rdar150228472.swift`, which `Source/WTF/Scripts/generate-platform-args:107` writes and
  `Source/WebGPU/WebGPU.xcodeproj/project.pbxproj:1370` and `:1439` list, has not been measured.
- The two ASC guard patches are anchored on the 626 tree, which spells the soft-link class getters
  differently. A dispatch on the `Safari-18.3.1-iOS-18.3.2` ref stops in
  `Apply worktree patch` with `REQUIRED PATCH DOES NOT APPLY` on the first of them. Behind it,
  `ios18-xpc-registered-port-helper` also stops applying there, and no `case` in the loop registers
  the `ios18-xpc-*` family, so that one reports `UNREGISTERED PATCH DOES NOT APPLY`. Re-anchoring the
  ASC pair, or retiring that ref, is an open decision.
- With the override active, Safari's share sheet stops working. The failure is recorded in
  [`docs/webkit-override.md`](docs/webkit-override.md).
- Turning on the Polyfills row for `http`/`https` crashes Safari on 18.3, which is why it ships off.
- Dopamine deletes the whole `/var/jb/basebin` tree on every jailbreak and rebuilds it, so a patched
  basebin does not survive one. `tools/basebin-persist/` restores three files from a copy the
  jailbreak never touches, once per boot; `tools/basebin-restore/` rebuilds `gen/dyld` the way
  `basebin_generate_internal()` does; `tools/basebin-resign/` reproduces the 25600-byte signature
  body, which `ldid -S` does not (it produces about 7744).
- `'objc/objc-runtime.h' file not found` without an additions-SDK warning usually means Xcode lacks
  the embedded-development headers: run `sudo Tools/Scripts/configure-xcode-for-embedded-development`.
- Build parallelism is a global Xcode setting and reaches only Xcode-driven builds:

```bash
defaults write com.apple.dt.Xcode IDEBuildOperationMaxNumberOfConcurrentCompileTasks 48
defaults write com.apple.Xcode PBXNumberOfParallelBuildSubtasks 48
```

  Restart Xcode afterwards, and restore with `defaults delete` on the same two keys.
- `Inspect build output` reads the link command lines in `diagnostics/build.log`, not the build tree:
  a line carrying `-Xlinker -dyld_env` is printed as
  `DYLD_ENV LINK: <product from -o> <- <value after the flag>`, with xcodebuild's `\ ` unescaped, so
  a product or value containing a space prints in full. A log whose lines carry none prints
  `no Ld command line carries -Xlinker -dyld_env`; a zero-byte log prints
  `diagnostics/build.log is present but empty; the build wrote nothing to it`; a missing one prints
  `no diagnostics/build.log to read`. A self-check runs before any of that: it feeds the same awk a
  line with a spaced product and a spaced value and fails with `::error::` if the truncation returns,
  which is the only automated test of a `run:` block, since no suite under `scripts/` executes one.
  The value is printed because the tree sets one of these flags itself on `jsc` and `mya`
  (`DYLD_FRAMEWORK_PATH=@executable_path/../../../..`), so a row showing only a product cannot tell
  that flag from one a patch put into `OTHER_LDFLAGS`, which is `/var/jb/Library/WebKitOverride/...`
  in `patches/ios18-public-sdk-xpc-main.patch`. What the check proves is therefore narrow: which
  products had the flag on their link command line, and with which value. It does not prove the flag
  reached any `.xpc`, because a log from a run that stopped before the `.xpc` link carries no such
  command line, and it does not prove the runtime effect, which only the `otool -l` pass over the
  produced `.xpc` binaries reads back. A `.LinkFileList` cannot answer either question, because it
  lists object file paths and never the linker arguments. A negative line is visible in the log while
  the step stays green, and only the self-check's `::error::` marks the step failed; the job continues
  either way because the step is `continue-on-error`.
