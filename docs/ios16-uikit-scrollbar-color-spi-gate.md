# The UIScrollView scrollbar colour SPI is iOS 26, and the 626 tree compiles it at 16.1

`Source/WTF/wtf/PlatformHave.h:1800-1805` in the 626 tree defines
`HAVE_UIKIT_SCROLLBAR_COLOR_SPI` for every iOS, macCatalyst, watchOS and tvOS build with no
deployment-target term. Fourteen lines across five files use the four `UIScrollView` selectors that
macro guards - eight sends and six reads - and on a stock iOS 16.1 device none of the four exists.

## The four selectors and the fourteen lines

| Selector | 16.1 device | Used at |
| --- | --- | --- |
| `-_setHorizontalScrollIndicatorColor:` | absent | `WKWebViewIOS.mm:1083`, `:1086`; `ScrollingTreeScrollingNodeDelegateIOS.mm:477`, `:480` with this patch, `:472`, `:475` without it |
| `-_setVerticalScrollIndicatorColor:` | absent | `WKWebViewIOS.mm:1084`, `:1087`; `ScrollingTreeScrollingNodeDelegateIOS.mm:478`, `:481` with this patch, `:473`, `:476` without it |
| `-_horizontalScrollIndicatorColor` | absent | `ScrollingTreeFrameScrollingNodeRemoteIOS.mm:178`; `ScrollingTreeOverflowScrollingNodeIOS.mm:107`; `WKWebViewTestingIOS.mm:380` |
| `-_verticalScrollIndicatorColor` | absent | `ScrollingTreeFrameScrollingNodeRemoteIOS.mm:180`; `ScrollingTreeOverflowScrollingNodeIOS.mm:109`; `WKWebViewTestingIOS.mm:378` |

The eight sends sit in two blocks:

- `WKWebViewIOS.mm:1079-1089` is inside `-[WKWebView _updateScrollViewForTransaction:]`, which
  `-[WKWebView _didCommitLayerTree:...]` calls at `:1279`. Every layer tree commit reaches it.
- `ScrollingTreeScrollingNodeDelegateIOS.mm:463-481` is the
  `ScrollingStateNode::Property::ScrollbarColor` branch.

Both files take their declarations from `Platform/spi/ios/UIKitSPI.h:485-488`, which declares the two
properties inside `#if HAVE(UIKIT_SCROLLBAR_COLOR_SPI)`, so all fourteen lines compile exactly when
the macro is set. The six reads are the two getters, each sent twice by a ternary; they sit in
`#if HAVE(UIKIT_SCROLLBAR_COLOR_SPI)` blocks of their own at `ScrollingTreeFrameScrollingNodeRemoteIOS.mm:176-181`,
`ScrollingTreeOverflowScrollingNodeIOS.mm:105-110` and `WKWebViewTestingIOS.mm:376-381`.

## The device readings

Measured 2026-12-13 on iPad14,4 at `mobile@<device-ip>` (Darwin 22.1.0, iOS 16.1) with
`/var/jb/usr/bin/python3` and ctypes against `/usr/lib/libobjc.A.dylib`:

```
-[UIScrollView _setHorizontalScrollIndicatorColor:]   respondsToSelector: false   class_getInstanceMethod NULL
-[UIScrollView _setVerticalScrollIndicatorColor:]     respondsToSelector: false   class_getInstanceMethod NULL
-[UIScrollView _horizontalScrollIndicatorColor]       respondsToSelector: false   class_getInstanceMethod NULL
-[UIScrollView _verticalScrollIndicatorColor]         respondsToSelector: false   class_getInstanceMethod NULL
-[UIScrollView setBounces:]                           respondsToSelector: true    positive control
```

The two getters come with the same two properties, so the missing-method result applies to them as
well; the reads are in the same block and are removed by the same edit. The positive control rules
out a harness that reports every selector absent.

## The 26.0 threshold is upstream's, three commits over

The WebKit main branch wrote, removed and re-shaped this block itself. The 626 tree carries the
third shape.

- `f0067bfaf1` (2025-08-17, bug 258461, canonical 298826@main), "[css-scrollbars-1] Implement
  scrollbar-color support for iOS", added the macro with `260000` on every arm: iOS and macCatalyst,
  visionOS, watchOS and tvOS. The same commit added all fourteen lines this document lists; its
  `Source/WTF/wtf/PlatformHave.h` hunk is the block printed under "The patch and the checker"
  without the visionOS arm.
- `b98f504bcb` (2025-08-19, bug 297539), "MobileSafari crashing on launch @ WebKit:
  -[WKWebView(WKViewInternalIOS) _updateScrollViewForTransaction:]", removed the visionOS arm alone,
  because UIKit crashed there. The iOS, watchOS and tvOS arms kept `260000`.
- `2726e5dbb0` (2026-04-20, bug 312750), "Remove runtime support for older Apple OS versions",
  deleted the three remaining version terms because it also raised the embedded deployment target
  floor to 26.2: "Remove code for macOS older than 15.7 and embedded OSes older than 26.2,
  deployment target edition." Its `PlatformHave.h` hunk is the exact inverse of the block the 626
  tree carries.

So the unversioned block in the 626 tree is not an oversight introduced there. It is the post-26.2
shape, correct only where the deployment target cannot be below 26.2. This build sets 16.1, which
reintroduces the range that floor removed. Restoring the version terms is faithful restoration of
the block upstream shipped between 2025-08-19 and 2026-04-20, not a new threshold. The commits are
the citation because they are mutually corroborating: the first writes 26.0, the second removes only
the visionOS arm and leaves 26.0 on the other three, and the third deletes 26.0 only in the same
change that raises the deployment floor to 26.2. That mutual corroboration is why the block this
patch restores is the pre-`2726e5dbb0` shape and not an invented threshold.

The SDK database cannot help with a date. `WebKitLibraries/SDKDBs/iphoneos/UIKitCore.partial.sdkdb`
records no `introduced:` field for any of the four names, and no other file under
`WebKitLibraries/SDKDBs` mentions them. The commit history is the citation.

## The two send sites now carry the same treatment

Without this patch the two sites differ. `WKWebViewIOS.mm` sends the setters with no exception block
around them, so the first throw is an uncaught `NSInvalidArgumentException` and the UI process
terminates. `ScrollingTreeScrollingNodeDelegateIOS.mm:463-481` wraps its sends in
`BEGIN_BLOCK_OBJC_EXCEPTIONS`/`END_BLOCK_OBJC_EXCEPTIONS` at `:467` and `:479`, so a throw is logged
instead.

The exception block is not a guard: it makes the failure survivable, not correct, and the delegate
site is reachable by default, because
`Source/WTF/Scripts/Preferences/UnifiedWebPreferences.yaml:1108-1115` gives
`CSSScrollbarColorEnabled` the WebKit-side default `defaultScrollbarColorEnabled()`, and
`Shared/WebPreferencesDefaultValues.cpp:500-507` returns true precisely when this macro is set. Any
page that writes `scrollbar-color` therefore reaches the block with no user opt-in.

The patch gives both sites the same `respondsToSelector:` test:

```objc
if ([scrollView respondsToSelector:@selector(_setHorizontalScrollIndicatorColor:)]
    && [scrollView respondsToSelector:@selector(_setVerticalScrollIndicatorColor:)])
```

`WKWebViewIOS.mm` already carries that test from
`patches/ios16-uiscrollview-scroll-indicator-color-guard.patch`; the patch adds the same test to
`ScrollingTreeScrollingNodeDelegateIOS.mm`, inside its existing exception block, and keeps the
exception block. That is the choice: the delegate keeps both the runtime test and the catch, and the
`WKWebViewIOS.mm` site keeps the runtime test alone, because adding an exception block there would
swallow every other failure in `-_updateScrollViewForTransaction:`. The comment added at the delegate
site records that the exception block survives and why the test is still needed.

The two mechanisms cover different failures. The macro gate removes all fourteen lines at a 16.1
deployment target, including the six reads, which no capability test covers. The `respondsToSelector:`
tests are what a tree that forces the macro on, or a UIKit release that renames one setter, still
answers correctly.

## Why the SPI audit does not object

`Source/WebKit/Configurations/AllowedSPI.toml:251-259` registers `_horizontalScrollIndicatorColor`,
`_setHorizontalScrollIndicatorColor:`, `_setVerticalScrollIndicatorColor:` and
`_verticalScrollIndicatorColor` with `requires = ["HAVE_UIKIT_SCROLLBAR_COLOR_SPI"]`. That is the
whole bookkeeping. `Tools/Scripts/libraries/webkitapipy/webkitapipy/sdkdb.py` stores each `requires`
name as a `condition_chain` row when the allowlist loads (`:390-400`),
`_materialize_active_conditions` (`:478-493`) walks the chain and puts an entry in `active_cond` only
when every condition holds, and `_query_allowed_imports` (`:520-539`) joins `allow.cond_id` to
`active_cond` and keeps a row only under `HAVING allow_found > 0`. An entry whose macro is absent
from the defines never reaches the unused-name report, so turning the macro off at 16.1 cannot
produce "allowed selector ... is not used". The four names have no other registration in any
`Configurations` directory.

Only the six UI files above and `WebPreferencesDefaultValues.cpp` read the macro, through `HAVE()`, and only `PlatformHave.h` defines it;
the AppKit scrollbar colour path reads `HAVE_APPKIT_SCROLLBAR_COLOR_SPI`, a different macro, and the
WPE and GTK scrollbar colour paths do not read either one. Gating the UIKit macro therefore changes
no non-iOS-family code, and at 16.1 it turns the `CSSScrollbarColorEnabled` default off, which is
correct: the SPI that preference exists for cannot run there.

## The patch and the checker

`patches/ios16-uikit-scrollbar-color-spi-deployment-gate.patch` has two hunks. The first rewrites the
block as

```c
#if !defined(HAVE_UIKIT_SCROLLBAR_COLOR_SPI) \
    && (((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 260000) \
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 260000) \
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 260000))
#define HAVE_UIKIT_SCROLLBAR_COLOR_SPI 1
#endif
```

which is the `b98f504bcb`..`2726e5dbb0` shape exactly. It keeps the existing `!defined` guard and the
three platform arms that survived the visionOS removal, and adds the version term each arm needs.
The macOS arm stays out of the block, as it was: AppKit has its own `HAVE_APPKIT_SCROLLBAR_COLOR_SPI`,
already keyed on 26.0. visionOS stays out because `b98f504bcb` removed it and upstream never put it
back.

The second hunk wraps the four sends in `ScrollingTreeScrollingNodeDelegateIOS.mm` in the
`respondsToSelector:` test shown above, inside the exception block that was already there.

The first hunk is generated against the tree that carries M85's four patches, so it anchors on line
1816 with no offset there. On the pristine 626 tree, where M85's `PlatformHave.h` hunk is absent, it
applies at line 1798 with offset -18; the second hunk applies at its natural position in both trees.
`patch -p1 --dry-run` and `git apply --check` accept the file in both places, and one simulated
glob-order run applies every patch whose tree it matches, this one included, and leaves the block
above.

`scripts/check-uikit-scrollbar-color-spi-gate.py` preprocesses that block with the real clang once per
platform and deployment target, using exactly the `WTF_PLATFORM_*` macros that platform supplies, and
compares each answer with the table it carries:

| case | expected |
| --- | --- |
| iOS 16.1, 17.0, 18.4, 25.0 | 0 |
| iOS 26.0 | 1 |
| macCatalyst 16.1 / 26.0 | 0 / 1 |
| watchOS 25 / 26 | 0 / 1 |
| tvOS 25 / 26 | 0 / 1 |
| macOS 26 | 0 |
| visionOS 26.0 | 0 |

With `--source-root WebKit/Source` it also walks the five files above and prints one row per line
that uses one of the four selectors, naming the file, the line number and the selector. A line passes
when the branch it sits in names the macro and the block answers 0 at iOS 16.1, because the
preprocessor then removes it. A line outside the block, or a line inside a block that answers 1 at
16.1, is a finding. A send that is also behind `respondsToSelector:` says so in its row. On the
pristine 626 tree the plain run names all eight send lines and all six read lines and exits 1; on a
tree carrying this patch every row is `ok` and the run exits 0.

The checker reads the five files by path, so a file it cannot open would otherwise leave its lines
out of the scan without a word. When the header defines the macro, a listed file that is absent is a
finding: the checker prints `FAIL <path>: not found under <root>, so its use of the four selectors is
not checked` and exits 1. When the header defines no macro, the same absence is a note, and the skip
stands. The sentence `ok   no line uses any of the four selectors` is printed only after every listed
file was read; when none of them exists the checker says `FAIL no listed source file exists under
<root>` instead. `--needs-gate` says `not needed: only N of the M listed source files were read under
<root>` when some listed files were absent. All five files exist in `.tmp626`, so that tree's plain
run still reports its 21 findings and exits 1. `.tmp183/wk183` defines no macro and holds all five
files, so the plain run still prints `SKIP` and exits 0 and `--needs-gate` still exits 3.

`scripts/test-check-uikit-scrollbar-color-spi-gate.py` pins each of those answers on its own
temporary tree, including the absent-file pairs.

`--needs-gate` answers 0 when the tree still needs the patch, 3 when it needs nothing (already gated,
or the macro is absent, which is the 18.3.1 tree), and 1 when the block cannot be read or when a
listed file is absent while the header defines the macro. The plain mode prints `SKIP` and exits 0 on
a tree that never defines the macro, and exits 1 on a missing or unreadable `PlatformHave.h`.

`.github/workflows/build-webkit.yml` registers the patch at four points, the same four the other gate
patches use: the plan step sets `ref_needs_uikit_scrollbar_color_gate` from `--needs-gate`, the plan
step prints it, the apply loop's skip arm refuses a stale patch when the flag is 1, the post-apply
block re-runs the plain checker on the patched tree with `--source-root`, and a standalone step runs
it the same way whatever `apply_patch` says.
