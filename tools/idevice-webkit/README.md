# idevice-webkit

Builds and packages the dylib ellekit injects into the listed apps so a
self-built WebKit is loaded in their processes. The directory holds the dylib
sources (`src/`), the build and packaging scripts, the ellekit filter, the host
manifests, and the tests (`tests/`).

Two device measurements, both taken on iPad14,4 / iPadOS 16.1, decide what this
directory does. They are written here because they are not inferable from the
sources.

## The seven 18.3 images load as a chain, not as one dlopen

The tweak used to `dlopen` WebKit alone. The device answered:

```
dlopen(/var/jb/Library/Frameworks/WebKit.framework/WebKit, 0x0001):
  Symbol not found: _WTFSignpostIndirectLoggingEnabled
  Referenced from: <787DFAB1-...> .../WebKit.framework/WebKit
  Expected in:     <D309AA36-...> /System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore
```

The entry image was 18.3; the dependency it bound was 16.1. `src/load_chain.c`
loads all seven in the measured order (JavaScriptCore first, WebKit last), each
by explicit `/var/jb` path with `RTLD_NOW|RTLD_GLOBAL`, and stops at the first
failure so the report names the step rather than the last image that happened to
be tried.

The order is `build-state.md` 第八轮's measurement: with
JavaScriptCore → libwebrtc → libANGLE-shared → WebCore → WebKitLegacy → WebGPU →
WebKit the duplicate-image count fell from 31 to 0 and all seven loaded. What the
readings do and do not support matters here. `WebCore` ahead of `JavaScriptCore`
fails with `Symbol not found:
__ZN3WTF10StringImpl28createWithoutCopyingNonEmptyE...`, recorded when `WebCore`
is loaded alone (doc 2.2), because that symbol comes from `JavaScriptCore`.
`WebCore` ahead of the two dylibs but still after `JavaScriptCore` is a different
case: it loaded 7/7 and only raised duplicate-class warnings (doc 2.3), which the
5.2 table shows as the same 7/7 with a count of 31 instead of 0. So the constraint
these readings establish is that `WebCore` cannot precede `JavaScriptCore`; the
reorder against the two dylibs is what the count measures, and the one such
sequence that was run loaded all seven. JavaScriptCore is first because the four
framework images bind WTF symbols to it and nothing else in the chain exports them;
the two dylibs bind none at all. And WebKit is last because it reexports WebKitLegacy
and loads JavaScriptCore.

Doc 6.3 answers a different question. There the chain ran in this same order with
`JavaScriptCore` first, and `JavaScriptCore`, `libwebrtc` and `libANGLE-shared` all
loaded; the four remaining steps then failed, on three distinct `WTF` symbols: `WebCore` and
`WebKit` both on `_WTFSignpostIndirectLoggingEnabled`, `WebKitLegacy` on
`WTF::Thread::s_key`, and `WebGPU` on the `StringImpl` symbol quoted above. All three
are exported by the self-built `JavaScriptCore` alone (`llvm-nm -gU` counts all seven
images in the chain and finds them as `S`/`D`/`T` definitions there and in none of the
other six — the four framework images export 14138, 525, 236 and 2178 symbols, and
`libwebrtc` and `libANGLE-shared` export 409 and 955), and each of the
four failing images refers to its own one as an undefined import. The cause is
the identity rule in doc 4.3: a host that links `WebKit` already has the system copy
resident, and it keeps the identity, so the `dlopen` of the self-built
`JavaScriptCore` returned the resident handle instead of replacing it. That is a
statement about which copy owns the identity, not about where `WebCore` sits in the
chain.

WebCore is why the two dylibs sit where they do. Its load commands carry
`LC_LOAD_WEAK_DYLIB` on three of the seven — `libwebrtc`, `libANGLE-shared` and
`WebGPU`. The other nine weak commands in that image name system libraries
(`BrowserEngineCore`, `libxslt.1`, `libAccessibility` and six `libswift*`), so the
three are the whole of the set this chain relates to. A weak import does not block
the load. In the payload as shipped the three strings are `/System` paths, so a
WebCore loaded first bound the resident 16.1 copies rather than the `/var/jb`
ones, and the later `/var/jb` load of a dylib that had already been bound this way
mapped a second copy. Two of the three were then reordered and the third was not:
`libwebrtc` and `libANGLE-shared` are steps 2 and 3 against WebCore's step 4, and
moving them ahead is what took the duplicate count to 0, while `WebGPU` is step 6,
after WebCore, so no run has varied it. Both of the reordered two belong in the
experiment because both are weak imports WebCore would otherwise bind to the
system copies; the count is what only one of them can report. The 31 belongs to
`libwebrtc` alone — it is `Class WK_RTC... is implemented in both` warnings, and
`libwebrtc` carries 466 `WK_RTC` strings, so two copies of it in one process must
produce them. `WebGPU` carries no `WK_RTC` name, so it cannot contribute to that
count. `libANGLE-shared` defines no classes at all (it has `__objc_classname` and
`__objc_classrefs` but no `__objc_classlist`), so two copies of it would raise no
warning and this count cannot decide whether it ever had a second one. Doc 4.3's
rule bears on that question — identity is decided by install name and the resident
copy wins, and the `/var/jb` copy shares its install name with the shared-cache
one — but its row for that case is marked not directly measured. So the 31 proves
a second copy for `libwebrtc`, and for neither of the other two either way. In the
rewritten tree all three strings are `/var/jb/.../siblings`, so the System string
is gone and no weak import of the three can name the system image — which is why
the rewrite, not the ordering alone, is what makes the weak set safe.

`RTLD_NOW` turns a missing symbol into a failed step instead of a fault at first
call, and every step asks for it.

About `RTLD_GLOBAL`: the order measurement above is not evidence for it. The
probe that produced those counts calls `dlopen(kImages[i], RTLD_NOW)` — see
`docs/ios16-dyld-identity-and-load-conditions.md` 8.1 — with no `RTLD_GLOBAL`, so
the 31 → 0 reading was taken with every image in its own scope, and no device run
has compared the two modes. The flag is kept because it is the permissive
placement: it cannot hide a sibling behind a private scope, and this dylib's own
class and function lookups go through the global table
(`symbol_find_global`). Whatever `RTLD_GLOBAL` is worth is unmeasured, and the
chain's own edges do not need it: each of the seven names its siblings by
absolute `/var/jb` path.

The paths are where the package installs the seven: the five frameworks under
`/var/jb/Library/Frameworks` and the two bare dylibs under `/var/jb/usr/lib`.
WebKit's is the only `/var/jb` path inside `WebSafeWebKitFilter.dylib`, so the
file the filter admits the process for and the file this chain opens are one
file. `rewrite-payload.py` rewrites those same files in place: it points the
eleven edges among the seven at their `/var/jb` siblings and leaves every
`LC_ID_DYLIB` claiming its `/System` name, which is what lets dyld's install-name
dedup answer a later `/System` request with these images. Without that rewrite the
seven bind the resident 16.1 siblings. See `docs/rewrite-payload.md`.

That makes the seven a self-consistent set that binds to itself. It does not make
an application run 18.3: an app's main binary binds
`/System/Library/Frameworks/WebKit.framework/WebKit` at launch, before any
injected constructor, and that path exists only in the shared cache.

The report states two readings separately, because they are different questions:
the seven UUIDs are what the chain loaded, and the three system UUIDs are what the
application's own `/System/.../WebKit` request had already resolved. Equal sets
mean the substitution happened; disjoint sets mean the payload works and the
browser is still on 16.1. Do not read "seven loaded" as "the browser runs 18.3".

## The filter's lists sit in the top-level Filter dictionary

`WebSafeWebKitFilter.plist` has one top-level key, `Filter`, and `Classes` and
`Bundles` are keys of that subdictionary:

```
{"Filter": {"Classes": ["UIApplication"], "Bundles": [...]}}
```

Reading the file dictionary for `Classes` answers nil; reading the `Filter`
subdictionary answers the array. A probe in the same Safari process showed the
pair directly: `objectForKey:"Classes"` on the top-level dictionary returned
nil, while `objectForKey:"Filter"` followed by `objectForKey:"Classes"` returned
`{UIApplication}` with count 1.

`src/filter_match.c` therefore reads the `Filter` key first and looks the two
lists up in that subdictionary. A file without a `Filter` key keeps the older
flat shape, where the lists are the file dictionary's own keys, so such a filter
still reads. Before 1.0.14 the reader asked the file dictionary alone, so
`matchVia` was `none` in every process on the device and the report could not
tell a Classes match from a Bundles match.

`tests/fixtures/fake_objc.c` models the device shape: its file dictionary holds
`Filter` and nothing else, and `fake_filters_flat()` opts a case into the older
shape. Two cases in `tests/test_main.c` pin the product behaviour — a class and
a bundle listed only in the subdictionary still match — and both are red against
the 1.0.13 reader.

## Safari loads only a dylib that holds an arm64e slice

Safari is an arm64e process, and ellekit injects a dylib only when it carries an
arm64e slice. A thin arm64 dylib is skipped. The control on the device: the same
filter given to a thin arm64e dylib made Safari load it, and given to a thin
arm64 dylib it did not.

The arm64e slice must be compiled and linked as arm64e. Rewriting the arm64
slice's `cpusubtype` to `0x80000002` with `dd`, which 1.0.11 did, is not a
substitute: dyld then treats arm64 code as arm64e, signs every fixed-up pointer
including the function addresses `dlsym` answers, and the first `br` to one of
them faults.

`build.sh` builds one slice at a time:

```
ARCH=arm64  ./build.sh     # build/arm64/WebSafeWebKit.dylib, on any host with clang and ld64.lld
ARCH=arm64e ./build.sh     # build/arm64e/WebSafeWebKit.dylib, on the device or a macOS host
```

The arm64e slice cannot be linked on a Linux host. `ld64.lld` refuses
`-fixup_chains` for an arm64e target (`error: -fixup_chains is only supported on
x86_64 and arm64 targets`) and writes `LC_DYLD_INFO_ONLY` without it; the device
loads such an image and runs no constructor. The arm64e slice is therefore
linked with Apple's linker, which produces `cpusubtype 0x80000002`,
`LC_DYLD_CHAINED_FIXUPS` and a non-empty `__init_offsets`. `build.sh` fails
rather than writing an arm64e-named slice with any other properties.

There are two hosts with that linker. On the device it is
`/var/jb/usr/bin/ld64` with the SDK in `/var/jb/usr/share/SDKs/iPhoneOS.sdk`. On
a macOS host it is `ld-classic`, or `ld` when the Xcode ships only ld-prime —
`ld64` is the project name and not a file in the toolchain:

```
ARCH=arm64e \
CLANG="xcrun -sdk iphoneos clang" \
LD64="$(xcrun --find ld-classic 2>/dev/null || xcrun --find ld)" \
SDKROOT="$(xcrun --show-sdk-path --sdk iphoneos)" \
  ./build.sh
```

Pass `SDKROOT` on that line only. A bare `clang` on macOS with `SDKROOT`
exported uses it as its sysroot, and the host test binaries here would then
fail on `-Wincompatible-sysroot`.

`.github/workflows/idevice-webkit.yml` runs exactly that on a `macos-15` runner,
because the device's own build is a manual session and the slice has to be
rebuilt whenever `src/` changes: the `build/arm64e/WebSafeWebKit.dylib` in this
tree stopped at 2026-11-22 and so carries none of the later fixes.

`package-deb.sh` signs each slice on its own under the install name
`WebSafeWebKitFilter.dylib`, joins the two with `lipo`, and checks the fat file
holds `arm64` and `arm64e`. ldid takes the file's base name as the
CodeDirectory identifier, so a slice signed under a build name such as
`t2.dylib` is rejected by the kernel with SIGKILL CODESIGNING / "Invalid Page";
`check-signature.py` reads each slice back and fails the package unless the
identifier is the install name and the flags word is `0x0`.

`check-slice.py` reads a thin slice and holds it to `cpusubtype`,
`LC_DYLD_CHAINED_FIXUPS`, no `LC_DYLD_INFO_ONLY`, a non-empty `__init_offsets`,
and no `_dyld_`/`___dyld_` undefined name. It parses the Mach-O itself, because
the device carries no `llvm-objdump` to run the checks `tests/run.sh` makes on
the arm64 slice.

## Getting the slices onto the build host

The macOS job produces two thin slices and no package. `package-deb.sh` needs
`lipo`, `dpkg-deb` and `ldid`, and `dpkg-deb` does not exist on a macOS runner,
so the .deb is built on the Linux host from the downloaded slices.

The steps below run from `tools/idevice-webkit/`, like every other command
block in this file, so the four of them can be pasted in order.

1. Dispatch the workflow and download the `idevice-webkit-slices` artifact. It
   holds `arm64/WebSafeWebKit.dylib` and `arm64e/WebSafeWebKit.dylib` at its top
   level. `actions/upload-artifact@v4` trims the longest common directory of the
   uploaded paths, which here is `tools/idevice-webkit/build`, so the zip does
   not repeat that prefix.
2. Put them back where `package-deb.sh` reads them, keeping the names:

   ```
   unzip -o idevice-webkit-slices.zip -d /tmp/idevice-webkit-slices
   mkdir -p build/arm64 build/arm64e
   cp /tmp/idevice-webkit-slices/arm64/WebSafeWebKit.dylib  \
      build/arm64/
   cp /tmp/idevice-webkit-slices/arm64e/WebSafeWebKit.dylib \
      build/arm64e/
   ```

   The `mkdir` is not redundant. `build/` is git-ignored, so a fresh checkout has
   none of it, and on Linux nothing creates it: `ARCH=arm64e ./build.sh` exits at
   its ld64 check before it makes an output directory.

3. `LIPO=llvm-lipo ./package-deb.sh`. On Linux `lipo` is `llvm-lipo`, and ldid
   is taken from `LDID`, then `PATH`, then `/tmp/ldid-src/ldid`.

`build/` is ignored by git, so the slices are transferred as files and never
committed. The `idevice-webkit-diagnostics` artifact holds the audit record
(`slices.txt`: sha256, `LC_BUILD_VERSION` minos, `LC_DYLD_CHAINED_FIXUPS`,
`LC_RPATH` and `LC_ID_DYLIB` counts, `__init_offsets`, and the
`sharedJscStatus` string count) plus the C suite log, and is what to attach to a
review of a delivered package.

The `sharedJscStatus` count is the check that decides whether a slice carries
the shared-JSC status field, which `src/dylib_report.c` writes into the report
document. It is a string in the slice's string table, so a slice built from the
current sources has one and a slice built before that field existed has none.
The workflow fails when the arm64e slice's count is zero.

## The seven images are claimed in a fixed order

The dylib marks its own process debugged and then loads the seven `/var/jb`
images itself, in the order `src/claim_images.c` holds:

```
/var/jb/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore
/var/jb/usr/lib/libwebrtc.dylib
/var/jb/usr/lib/libANGLE-shared.dylib
/var/jb/Library/Frameworks/WebCore.framework/WebCore
/var/jb/Library/Frameworks/WebKitLegacy.framework/WebKitLegacy
/var/jb/Library/Frameworks/WebGPU.framework/WebGPU
/var/jb/Library/Frameworks/WebKit.framework/WebKit
```

The marking is `/var/jb/basebin/jbctl proc_set_debugged <pid>`, run with
`posix_spawn` because `system()` is not usable here and `/bin/sh` does not
exist on the device. It needs no root and lasts only for the process's life.
The wait for that child is polled for at most half a second, because the
constructor runs inside the host's launch and an unbounded wait there would
hold the application at startup.

### What the sequence cannot do

The sequence loads all seven only in a host that does not link WebKit at load
time. An application that does — MobileSafari links WebKit as a load-time
dependency — has the system 16.1 WebKit mapped while dyld prepares the main
executable, and `__mod_init_func` entries run after that. Measured on the
device with a host linked against a stub WebKit that no runtime search path
reached:

```
[ctor] entered; WebKit images already present = 1
[ctor]   already: SYSTEM
Successfully marked proc of pid 32399 as debugged
[ctor] JavaScriptCore LOADED
[ctor] libwebrtc.dylib LOADED
[ctor] libANGLE-shared.dylib LOADED
[ctor] WebCore        FAILED  Symbol not found: _WTFSignpostIndirectLoggingEnabled
[ctor] WebKitLegacy   FAILED  Symbol not found: __ZN3WTF6Thread5s_keyE
[ctor] WebGPU         FAILED  Symbol not found: __ZN3WTF10StringImpl28createWithoutCopyingNonEmptyE...
[ctor] WebKit         FAILED  Symbol not found: _WTFSignpostIndirectLoggingEnabled
[ctor] after claim, WebKit images = 1
```

Three load and four fail, because the system `JavaScriptCore` is what dyld has
already bound for them. The sequence does not replace that image and no order,
flag or timing change in a constructor can: a constructor runs after the main
executable's dependencies exist. A loaded count of 3 with `failed_index` 4 is
this shape rather than a broken order.

That reading is what the sequence now refuses to enter. The three that load
include JavaScriptCore, so running the sequence in a hard-linked host maps an
18.3 `JavaScriptCore` with `RTLD_GLOBAL` beside the 16.1 one the host is already
running on, and the four that follow fail to bind against it. The probe read
load outcomes and a WebKit image count of 1; it did not count duplicate
JavaScriptCore classes and it did not test whether the host survives with both
mapped. Because it is a core library rather than a peripheral dylib, the
sequence does not enter that state to find out.

So `claim_images_run` asks `claim_system_webkit_present` first, which is
`library_find("/System/Library/Frameworks/WebKit.framework/WebKit")` —
`dlopen` with `RTLD_NOLOAD`, a lookup that maps nothing and answers a handle
only when the image is resident. The `/var/jb` WebKit carries the system install
name, so that one question answers for both: a non-NULL handle means the system
image is already mapped and the run is skipped, recorded as `claimSkipped` with
`loaded` 0 and `failedIndex` 0.

In a host that lazily `dlopen`s WebKit the question answers NULL, the sequence
runs, and it wins the dedupe and loads all seven — the 7/7 reading. The path
that covers the hard-linked case is the dyld layer, not this dylib: the override
hooks `isOverridablePath` and
`isAlwaysOverridablePath` make dyld consult an override directory during
dependency resolution, before any constructor runs and before the system image
is mapped. On the device those two hooks are absent — `/var/jb/basebin/gen/dyld`
and `/var/jb/basebin/dyldhook_merge.arm64e.iOS16-17.dylib` both score `1 0 0 1`
on the token criterion for `dlopen_from`, `isOverridablePath`,
`isAlwaysOverridablePath` and `__fcntl`, while the hook dylib inside
`basebin.tar` scores `1 1 1 1`. Installing that hook is what a hard-linked host
needs, and it is a basebin change rather than a change to this directory.

### Why each position is fixed

Three conditions fix the order and none is visible from the file names:

- `libwebrtc` and `libANGLE-shared` must come before `WebCore`. The `/var/jb`
  `WebCore` records both as weak dependencies whose install names point at the
  system paths, so loading it first pulls the system copies in, and the later
  `/var/jb` loads map a second image of each. On the device that produced 31
  `Class WK_RTC... is implemented in both` lines; this order produces 0.
- The order cannot be reversed once a system WebKit has loaded. Asking for
  `/System/Library/Frameworks/WebKit.framework/WebKit` first then loading the
  `/var/jb` copy fails with `Symbol not found:
  _WTFSignpostIndirectLoggingEnabled`, because the 16.1 system
  `JavaScriptCore` does not define the symbol the 18.x `WebKit` needs.
- The dedupe works because the two identities are equal. The `/var/jb` images
  already carry the system install names; `/var/jb`'s `WebKit` names itself
  `/System/Library/Frameworks/WebKit.framework/WebKit`. That equality is what
  lets a later request for the system path answer with the image already
  loaded. A rewrite of `LC_ID_DYLIB` that gave the `/var/jb` copy its own
  identity would map a second image and produce the failure above, which is why
  the payload keeps the system names.

The claim runs only for a process that passed the filter match, the copy check
and the host check; a process that failed any of them returns before it loads
anything. Inside such a process the sequence asks the gate first, so a
hard-linked host is recorded as `claimSkipped` and loads nothing.

The report also carries a dyld reading: `dyld_framework_path`,
`xpc_dyld_framework_path`, `dyld_library_path` and `xpc_dyld_library_path` are
the four search-path variables as this process inherited them — an empty string
is a variable it does not carry — and `loaded_web_kit_path` is dyld's own name
for the WebKit image the process holds, taken from the last image-table entry
whose path ends in `/WebKit.framework/WebKit`. The tweak writes none of these
variables: `docs/ios16-registered-port-dyld-guard.md` measured that each
`/var/jb` `.xpc` stub closes its own dependency closure with two `LC_RPATH` and
four `LC_DYLD_ENVIRONMENT` entries. The reading exists so the device side can
tell whether a UI process is on the `/System` WebKit or the `/var/jb` one.

The report carries the claim as six decision fields and three texts:
`stage`, `claimSkipped`, `claimMarked`, `claimMarkStatus`, `claimLoaded` and
`claimFailedIndex` are written immediately after the plist header, and
`claimMarkError`, `claimFailedPath` and `claimError` follow the bundle and
framework fields. `claimMarkStatus` is one of the `mark_*` states in
`src/claim_images.h` — `1` done, `2` spawn failed, `3` wait failed, `4` child
left running, `5` non-zero exit, `6` initialiser failed — rather than an errno
or a wait status, because those are not comparable numbers and a negative one
would render as the value `0`, which is what the success state used to print.
The errno and the wait status are kept in `claimMarkError` as text, where they
can be read without being mistaken for a state.

The document buffer is smaller than the record's fields can add up to, so a
record with every text at capacity is truncated at `document_capacity`. The
decision fields are written first for that reason: the prefix they occupy is
fixed and small, so no free-form text can push them out of the document.

## Commands

```
ARCH=arm64  ./build.sh                       # the arm64 slice
ARCH=arm64e ./build.sh                       # the arm64e slice, on the device
LIPO=llvm-lipo ./package-deb.sh              # both slices into one .deb
bash tests/run.sh                            # the C suite, the slice checks, the signer
python3 tests/test-slice-checks.py           # each check's failure when its tool is missing
./simulate-install.sh                        # postinst/prerm through dpkg, 11 cases; SIM_ROOT guarded
```

`tests/run.sh` stops when `llvm-objdump` or `llvm-nm` is absent, because its
slice checks read the linked image with both; `.github/workflows/idevice-webkit.yml`
links them into a shim directory for that reason. `tests/test-slice-checks.py`
holds each failure to its own message: an absent tool, a failing tool, a slice
without `_write_file`, a Python reader given a file it cannot open, a
`verify-padding.py` root that held no signature, and a `matrix.sh` or
`reproduce.sh` run whose rows failed.

`package-deb.sh` reads `build/arm64/WebSafeWebKit.dylib` and
`build/arm64e/WebSafeWebKit.dylib` unless `--arm64-slice` and `--arm64e-slice`
name them. A missing slice stops the packaging: one slice loads only in a
process of its own architecture. On Linux, `lipo` is usually `llvm-lipo`, so
pass `LIPO=llvm-lipo`.

`simulate-install.sh` clears its own root with `rm -rf "$SIM_ROOT"`, so it
passes the value through `packaging/sim-root-guard.sh` before that line and
exits 1 with the guard's message when the value is refused: a symlink
(`SIM_ROOT=<root>/lib/` empties the link target under GNU coreutils), a `..`
that crosses a link (`<root>/lib/../lib` empties what the link points at while
the link survives), the root directory, a single-component directory, the
repository root or `$HOME`. The default `<tmpdir>/idevice-webkit-sim` is
accepted. `scripts/test-idevice-simulate-install-guard.py` pins both sides.
