# The iOS 17 `isInteractivelyResizing` read at `WKWebViewIOS.mm:1247`, and why the merged geometry gate already covers it

`Source/WebKit/UIProcess/API/ios/WKWebViewIOS.mm:1247` in the 626 tree reads
`-isInteractivelyResizing` off `-[UIWindowScene effectiveGeometry]` with no capability test and no
exception block. iOS 16.1 does not implement the selector. This record establishes the full
enclosing method, the 16.1 readings from three independent sources, the decision that
`patches/ios16-ui-window-scene-geometry-coordinate-space-gate.patch` already carries the guard, and
the one thing that patch does **not** pin: the polarity of the test.

The tree under examination is `/home/real186/project/ipad-pro-m2/.tmp626` (the 626 tree, HEAD
`2c78fb2b07`) and the comparison tree is `/home/real186/project/ipad-pro-m2/.tmp183/wk183` (the
18.3.1 tree, HEAD `1b670a0c03`). Both are read-only baselines; neither was written to.

## 1. The site and its enclosing method

`-_didCommitLayerTree:mainFrameData:pageData:transactionID:` starts at `:1195` and the send is at
`:1247`:

```objc
- (void)_didCommitLayerTree:(const WebKit::RemoteLayerTreeTransaction&)layerTreeTransaction
    mainFrameData:(const std::optional<WebKit::MainFrameData>&)mainFrameData
    pageData:(const WebKit::PageData&)pageData
    transactionID:(const WebKit::TransactionID&)transactionID
{
    if (mainFrameData) {
        ...
        if (isFirstTransactionAfterObscuredInsetChange) {
            _perProcessState.firstTransactionIDAfterObscuredInsetChange = std::nullopt;
            bool needsOverrideLayoutSizeUpdate = [&] {
                if (!_overriddenLayoutParameters)
                    return false;

                if (!self._shouldDeferGeometryUpdates)
                    return true;

                // rdar://157669095: SFSafariViewController may misplace content if geometry updates are deferred.
                // Dispatch updates as long as the scene isn't being interactively resized.
                if (WTF::IOSApplication::isSafariViewService() && !self.window.windowScene.effectiveGeometry.isInteractivelyResizing)
                    return true;

                return false;
            }();
```

The object that receives `isInteractivelyResizing` is the `UIWindowSceneGeometry` returned by
`-[UIWindowScene effectiveGeometry]`, reached through `self.window.windowScene.effectiveGeometry`.
`-effectiveGeometry` itself exists on 16.1, and both SDK records available here say it has since 16.0:
the local device SDK, `.tmp/sdk/iPhoneOS.sdk` (iOS 16.2, per its `SDKSettings.json`), declares it
`API_AVAILABLE(ios(16.0))` at
`System/Library/Frameworks/UIKit.framework/Headers/UIWindowScene.h:31`; and the 626 tree's own
`WebKitLibraries/SDKDBs/iphoneos/UIKitCore.partial.sdkdb`, the availability record of the iOS 27.2 SDK
that tree builds against (README.md:56, the row whose commit is
`2c78fb2b073dfc40602c0080f4707063b543b8d0`), lists `UIWindowScene.effectiveGeometry` with
`"introduced": "16"`. The device answers `effectiveGeometry -> True` (section 2). Only the getter is
missing.

The method carries no `BEGIN_BLOCK_OBJC_EXCEPTIONS`. Grepping `^}` inside `:1195-1460` finds no
exception-block boundary marker before the method's own close, and the macro names do not occur in
that range, so an unrecognized selector raises `NSInvalidArgumentException` uncaught and terminates
the UI process. That is why the fix is a capability test rather than an exception block.

## 2. The selector is absent on 16.1, from three sources

**SDK tree.** `.tmp/sdk/iPhoneOS.sdk` is iOS 16.2 (`SDKSettings.json: "Version":"16.2"`). Its
`UIWindowSceneGeometry.h` declares only `systemFrame` (macCatalyst-only) and `interfaceOrientation`;
there is no `isInteractivelyResizing` property. The 626 tree supplies its own declaration anyway, so
the send compiles regardless: `Source/WebKit/Platform/spi/ios/UIKitSPI.h:1403` declares

```objc
@interface UIWindowSceneGeometry (Staging_143004359)
@property (nonatomic, readonly, getter=isInteractivelyResizing) BOOL interactivelyResizing;
@end
```

outside any `HAVE(...)` guard, so the read compiles against the 16.1 deployment target with no
`-Wunguarded-availability` diagnostic. The missing selector is therefore a runtime fault, not a
compile fault, and no `-Werror` setting catches it.

**18.3.1 tree.** `WKWebViewIOS.mm` in `.tmp183/wk183` has zero occurrences of `isInteractivelyResizing`,
zero of `isSafariViewService` and zero of `rdar://157669095`. The block is 626-only, so there is no
upstream guard to copy; the comment at `:1245` marks it a fresh 626 change.

**Device.** Measured 2026-12-13 on iPad14,4 at `mobile@<device-ip>` (Darwin 22.1.0, iOS 16.1) with
`/var/jb/usr/bin/python3` and ctypes against `/usr/lib/libobjc.A.dylib`, after loading
`/System/Library/PrivateFrameworks/UIKitCore.framework/UIKitCore`:

```
UIWindowSceneGeometry instance methods (7):
  _init, _setInterfaceOrientation:, _setSystemFrame:, copyWithZone:,
  interfaceOrientation, isEqual:, systemFrame
PROBE isInteractivelyResizing      -> False
PROBE coordinateSpace              -> False
PROBE interfaceOrientation         -> True    positive control
PROBE systemFrame                  -> True    positive control

UIWindowScene  PROBE effectiveGeometry -> True   positive control for the receiver chain
UIView         class_copyMethodList lists 1182 methods; PROBE layer -> True   independent control
```

`isInteractivelyResizing` is not one of the seven instance methods, and the two getters the file
relies on beside it — `interfaceOrientation` and `systemFrame` — both report present in the same run,
so the probe distinguishes a missing selector from a mis-typed one.

## 3. The guard already exists in the merged geometry gate

`patches/ios16-ui-window-scene-geometry-coordinate-space-gate.patch`, merged on `main` in commit
`d182bf8`, rewrites `:1247` to:

```objc
auto sceneGeometry = self.window.windowScene.effectiveGeometry;
if (WTF::IOSApplication::isSafariViewService() && (![sceneGeometry respondsToSelector:@selector(isInteractivelyResizing)] || !sceneGeometry.isInteractivelyResizing))
    return true;
```

This is not a stale patch that happens to mention the line. Its pre-image blob hashes match the 626
tree byte for byte — `git hash-object` reports `d229698` for `WKWebViewIOS.mm` and `9e37a33` for
`PlatformHave.h`, which are the patch's own `index` lines — and `patch -p1 --dry-run` on a scratch
copy of `.tmp626` reports `checking file .../WKWebViewIOS.mm` with no rejects. So a second patch
anchored on the pristine `:1247` text cannot apply: the apply loop runs `patches/*.patch` in glob
order, `ios16-ui-...` sorts before `ios16-wkwebview-...`, the first patch rewrites the line, and the
second then fails `git apply --check`. A patch anchored on the already-patched text fails the
`patch -p1 --dry-run`-against-pristine-626 requirement instead. There is no text that satisfies both.

The decision this mission was spawned to make is therefore: **the sibling patch covers `:1247`; no
separate patch is warranted.** The reachability chain is in the source, in the order the code takes it,
in `Source/WebKit/UIProcess/API/ios/WKWebViewIOS.mm` of the 626 tree:

- the `isFirstTransactionAfterObscuredInsetChange` block opens at `:1236` and clears the stored
  transaction ID at `:1237`;
- `_overriddenLayoutParameters` must be non-null, or the lambda returns false at `:1239-1240` before
  looking at the scene;
- `self._shouldDeferGeometryUpdates` must be **YES**, or the lambda returns true at `:1242-1243` and
  never reaches the send. The getter at `:3226-3229` answers YES when
  `liveResizeParameters` is set, `dynamicViewportUpdateMode != NotResizing`, or
  `isAnimatingFullScreenExit` is set;
- with the flag YES, `WTF::IOSApplication::isSafariViewService()` must hold and the scene's
  `effectiveGeometry.isInteractivelyResizing` is read at `:1247`.

The guard is required in both readings of the flag, and the flag is not what decides it. When
`_shouldDeferGeometryUpdates` is YES and the host is SafariViewService, `:1247` runs and sends
`isInteractivelyResizing` to a `UIWindowSceneGeometry` that 16.1 does not implement, which is an
uncaught `doesNotRecognizeSelector:`. When the flag is NO the send is skipped, but that is a
per-transaction property, not a build- or device-level one: the same process takes the YES path on a
transaction that carries `liveResizeParameters` or a resizing `dynamicViewportUpdateMode`. A build that
compiles the send is therefore unsafe on 16.1 regardless of which path a given transaction takes, which
is why the line has to be gated at `:1247` rather than assumed unreachable. The sibling patch is the
right fix because it is the patch that already owns that line; a second one cannot apply after it.

The nearest unguarded `coordinateSpace` consumer is not a second candidate either:
`WKFullScreenWindowControllerIOS.mm:2239` (`scene.effectiveGeometry.coordinateSpace.bounds`) sits
inside `#if PLATFORM(VISION)` and the `useSpatialFullScreenTransition()` branch, which returns
`UIUserInterfaceIdiomVision`; on iOS it is compiled out and unreachable.

## 4. What no existing check pins: the polarity

`scripts/check-ui-window-scene-geometry-coordinate-space.py` requires a `respondsToSelector:` test in
front of every `.isInteractivelyResizing` read, and it accepts a `&&`-joined test the same way it
accepts an inverted one. That leaves a real hole: the guarded expression decides whether the deferred
geometry update is dispatched. A missing selector has to read as *not resizing*, so the read is
false and the `if` returns true. Written the other way round,

```objc
if (WTF::IOSApplication::isSafariViewService() && ([sceneGeometry respondsToSelector:@selector(isInteractivelyResizing)] && !sceneGeometry.isInteractivelyResizing))
```

the `if` dispatches only when the system *does* implement the getter, which drops the dispatch on
exactly the generation the line was added for and reintroduces the `rdar://157669095`
SFSafariViewController misplacement. Both spellings pass a presence-only check.

`scripts/check-interactive-resize-guard.py` closes that hole. It requires, on the statement that also
names `isSafariViewService`:

- a `respondsToSelector:@selector(isInteractivelyResizing)` test in that statement;
- the test to name the same receiver as the read;
- the guard to be parenthesised and, after whitespace is stripped, to equal
  `(![receiver respondsToSelector:@selector(isInteractivelyResizing)] || !receiver.isInteractivelyResizing)`;
- the read to sit inside those parentheses, not merely in the same statement;

and on every other `.isInteractivelyResizing` read, a test, in the `&&` shape or in the `if (...) { }`
block shape `:4840` uses. Verified answers:

| Input | Plain | `--needs-gate` |
| --- | --- | --- |
| pristine `.tmp626` `WKWebViewIOS.mm` | `1` (line 1247, unguarded) | `0` (needs the guard) |
| scratch copy with the sibling patch applied | `0` (line 1252 neutral) | `3` (not needed) |
| `.tmp183/wk183` `WKWebViewIOS.mm` | `0` (SKIP, no read) | `3` (not needed) |
| guard-stripped mutation of the patched file | `1` (line 1252, unguarded) | `0` |
| inverted-polarity mutation of the patched file | `1` (not the neutral shape) | `0` |
| parentheses dropped (`A && !test \|\| !read`) | `1` (read outside the guard) | `0` |
| second, unguarded read of the same receiver in the same statement | `1` (not the neutral shape) | `0` |
| missing `WKWebViewIOS.mm` | `1` (fail closed) | `1` (fail closed) |

The inverted-polarity row and the parentheses row are the ones that separate the two checkers: run
`check-ui-window-scene-geometry-coordinate-space.py` against either mutated file and it prints
`ok line 1252: isInteractivelyResizing read is behind respondsToSelector:` and exits `0`.

## 5. How the checker is wired into the build

The apply loop in `.github/workflows/build-webkit.yml` keys its skip arm and its post-apply
"PATCH APPLIED BUT HAS NO EFFECT" arm on a patch filename, so with no patch file neither arm applies.
The checker therefore has one wiring point: a standalone step, `Check the isInteractivelyResizing read
keeps its capability test and polarity`, guarded only by `if: success()`, sitting beside the sibling
geometry step and before `Configure embedded development`. It runs whether the loop applied the sibling
patch or found it already in place, and on an `apply_patch=false` run it reads the unpatched tree and
fails there.

`--needs-gate` has no workflow consumer. The pre-apply flag computation that would call it is keyed on a
patch name, and no patch name exists, so a flag set from it would have nothing to switch on. The mode is
still implemented and its answers are the `--needs-gate` column of the table above, measured by hand;
the workflow relies on the plain mode alone.
