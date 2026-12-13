# 626 树在 iOS 16.1 部署目标下需要检查三处 iOS 17 平台能力

本文说明 `patches/ios16-advanced-privacy-protections-deployment-gate.patch`、`patches/ios16-ui-window-scene-geometry-coordinate-space-gate.patch` 和 `patches/ios16-uiscrollview-scroll-indicator-color-guard.patch` 各自修的问题，以及对应的三个 checker 如何证明补丁生效。行号取自 `/home/real186/project/ipad-pro-m2/.tmp626`（下称 626 树，HEAD `2c78fb2b07`）与 `/home/real186/project/ipad-pro-m2/.tmp183/wk183`（下称 18.3.1 树，HEAD `1b670a0c03`）两棵未打补丁的检出，构建日志取自 run `49002233461` 的 `build-diagnostics` artifact。

三处问题的共同前提是部署目标：CI 用 `IPHONEOS_DEPLOYMENT_TARGET=16.1` 编译，而三处读到的 API 只在 iOS 17 才可用。三处的判据形态不同，所以分成三个补丁，第 6 节说明为什么不能合成一个。

## 1. 高级隐私保护宏在 626 树对所有 COCOA 平台恒为 1

626 树的定义在 `Source/WTF/wtf/PlatformHave.h:1355-1358`，只有一条平台条件：

```c
#if !defined(HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS) \
    && PLATFORM(COCOA)
#define HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS 1
#endif
```

18.3.1 树的同名块在 `PlatformHave.h:1492-1499`，五个平台各带一条 `__*_OS_VERSION_MIN_REQUIRED` 条件：

```c
#if !defined(HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS) \
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) \
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000) \
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 100000) \
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 170000) \
    || PLATFORM(VISION))
#define HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS 1
#endif
```

两棵树在 `Source/` 里各只有一处 `#define`，工作流全文没有 `-DHAVE_...=` 形式的命令行覆盖（`grep -c -- '-DHAVE_[A-Z_]*=' .github/workflows/build-webkit.yml` 在 626 与 main 上都得 0；宽匹配 `grep -c '\-DHAVE_'` 的唯一命中在本分支自己加的注释 `:1980` 里，不是编译定义），所以 626 树在 iOS 上的宏恒为定义。

宏在 626 树 `Source/` 里命中 14 行、六个文件。带 `HAVE_` 前缀的写法命中 3 行、两个文件：`Source/WTF/wtf/PlatformHave.h:1355`（`#if !defined(...)`）与 `:1357`（`#define ... 1`），以及 `Source/WebKit/Configurations/AllowedSPI.toml:211`（临时用法条目的 `requires = ["HAVE_..."]`）。真正发出消息的四行如下：

| 文件:行 | 语句 | 消息 |
| --- | --- | --- |
| `Source/WebCore/platform/network/cocoa/ResourceRequestCocoa.mm:55` | `setUseAdvancedPrivacyProtections(nsRequest._useEnhancedPrivacyMode);` | `-_useEnhancedPrivacyMode` |
| 同一文件 `:254` | `request._useEnhancedPrivacyMode = data.m_useAdvancedPrivacyProtections;` | `-_setUseEnhancedPrivacyMode:` |
| `Source/WebKit/NetworkProcess/cocoa/NetworkDataTaskCocoa.mm:92` | `request._useEnhancedPrivacyMode = YES;` | `-_setUseEnhancedPrivacyMode:` |
| 同一文件 `:95` | `request._blockTrackers = YES;` | `-_setBlockTrackers:` |

四条都在 `#if HAVE(SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS)` 段内（`ResourceRequestCocoa.mm:54`、`:253`，`NetworkDataTaskCocoa.mm:90`）。剩下 8 行都不发送这两族消息：`CFNetworkSPI.h:126`、`:137`、`:273`、`:401` 是声明块的条件与结束注释，`NetworkDataTaskCocoa.mm:68`、`:86` 包住只读 `NSURLRequest` 的 `shouldBlockTrackersForThirdPartyCloaking`，`WebPrivacyHelpers.mm:63`、`:565` 包住可选软链接与地址解析助手。`PlatformHave.h` 的两行与 `AllowedSPI.toml` 的一行已在上文交代。

这两族消息的声明也在同一宏内。`Source/WebCore/PAL/pal/spi/cf/CFNetworkSPI.h:273-276`：

```objc
#if HAVE(SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS)
@property (setter=_setUseEnhancedPrivacyMode:) BOOL _useEnhancedPrivacyMode;
@property (setter=_setBlockTrackers:) BOOL _blockTrackers;
#endif
```

同一文件 `:304` 还有一条只在读方向上重复的声明，`@property (readonly) BOOL _useEnhancedPrivacyMode;`，它不在任何宏内，所以声明本身不会因为关宏而消失。声明可见不等于运行时实现存在，这正是本补丁要处理的事实。

## 2. 16.1 设备上四个 selector 都不存在，六个正对照都存在

tower 于 2026-12-13 在 iPad14,4（Darwin 22.1.0，iOS 16.1）上通过 ctypes 调用 `/usr/lib/libobjc.A.dylib` 的 `class_respondsToSelector`，对一个真实的 `NSMutableURLRequest` 实例逐条读数。以下读数由 tower 提供，不是本人在本机复跑的结果：

| selector | 读数 |
| --- | --- |
| `_useEnhancedPrivacyMode` | false |
| `_setUseEnhancedPrivacyMode:` | false |
| `_blockTrackers` | false |
| `_setBlockTrackers:` | false |
| `_privacyProxyFailClosedForUnreachableNonMainHosts` | true |
| `_setPrivacyProxyFailClosedForUnreachableNonMainHosts:` | true |
| `_setProhibitPrivacyProxy:` | true |
| `attribution` | true |
| `URL` | true |
| `HTTPMethod` | true |

前四条为 false 说明 16.1 的 CFNetwork 既没有 getter 也没有 setter，打补丁前的 16.1 构建一旦执行到第 1 节那四行，就会在 Network 进程里抛出 `unrecognized selector sent to instance`。后六条为 true 说明这次探测本身是有效的：同一批调用在同一个实例上能找到确实存在的 selector，所以前四条的 false 不是探测方式的产物。

顺带说明这四行的可达性。`ResourceRequest` 的 `NSURLRequest` 构造函数对每一个由平台请求构造的请求都执行，`NetworkDataTaskCocoa::enableAdvancedPrivacyProtections` 对每一个任务都执行，两者都是常走路径，不依赖某个只在特殊页面才出现的功能。

## 3. 窗口场景几何的两处读法在 16.1 上都没有实现

同一批 tower 读数覆盖 `UIWindowSceneGeometry`：

| 读法 | 在 16.1 上 |
| --- | --- |
| `-[UIWindowSceneGeometry coordinateSpace]` | false（`class_copyMethodList` 列出七个实例方法：`interfaceOrientation`、`copyWithZone:`、`_init`、`isEqual:`、`systemFrame`、`_setInterfaceOrientation:`、`_setSystemFrame:`，其中没有它） |
| `-[UIScene coordinateSpace]` | false |
| `-[UIWindowSceneGeometry isInteractivelyResizing]` | false |
| `-[UIWindowSceneGeometry interfaceOrientation]` | true |
| `-[UIWindowSceneGeometry systemFrame]` | true |
| `-[UIScene effectiveGeometry]` | true |
| `-[UIView layer]` | true |

第三行那条与第一行同属一次探测：同一张七方法表里没有 `coordinateSpace`，也没有 `isInteractivelyResizing`。第二行是本次修正的关键：626 树 `WKWebViewIOS.mm` 的 `#else` 分支读的是 `[scene coordinateSpace]`，而 `UIScene` 在 16.1 上同样不实现它，所以「宏关掉就走 `#else`」并不能消除崩溃，只是把发送对象从 `UIWindowSceneGeometry` 换成 `UIScene`。

626 树 `Source/WebKit/UIProcess/API/ios/WKWebViewIOS.mm:1927-1937` 的两处读取：

```objc
- (void)_updateLastKnownWindowSizeAndOrientation
{
    RetainPtr scene = [self.window windowScene];
    RetainPtr geometry = [scene effectiveGeometry];
    _lastKnownWindowSizeAndOrientation = {
#if HAVE(UI_WINDOW_SCENE_GEOMETRY_COORDINATE_SPACE)
        [geometry coordinateSpace].bounds.size,
#else
        [scene coordinateSpace].bounds.size,
#endif
        [geometry interfaceOrientation]
    };
}
```

宏的定义在 `PlatformHave.h:1778-1784`，同样只有平台条件。18.3.1 树没有这个宏（`grep -c HAVE_UI_WINDOW_SCENE_GEOMETRY_COORDINATE_SPACE` 在该树的 `PlatformHave.h` 得 0），它的 `WKWebViewIOS.mm:1941` 直接写 `scene.coordinateSpace.bounds.size`，那是针对 iOS 18 系统的代码，在 16.1 上不能照抄。

`-_updateLastKnownWindowSizeAndOrientation` 的调用者是 `-didMoveToWindow`（626 树方法签名在 `:1941`，调用在 `:1957`），没有条件，所以每一个加入窗口的 `WKWebView` 都会走到这两处读取。

第二处读取与宏无关。626 树 `WKWebViewIOS.mm:1247`：

```objc
if (WTF::IOSApplication::isSafariViewService() && !self.window.windowScene.effectiveGeometry.isInteractivelyResizing)
```

它不在任何 `#if` 内，宏取什么值都照发送。同一个文件 `:4840` 已经对同一个 getter 写过 `respondsToSelector:` 判断，说明树的作者知道这个 getter 需要运行时判断，只是 `:1247` 这一处漏了。

## 4. 滚动条颜色用的两个 setter 在 16.1 上不存在

`HAVE(UIKIT_SCROLLBAR_COLOR_SPI)` 在 626 树 `PlatformHave.h:1800-1805` 只按平台定义（`PLATFORM(IOS)`、`PLATFORM(MACCATALYST)`、`PLATFORM(WATCHOS)`、`PLATFORM(APPLETV)`），没有版本项。用到它的 `WKWebViewIOS.mm:1079-1089`，即 `#if HAVE(UIKIT_SCROLLBAR_COLOR_SPI)` 在第 1079 行、配对的 `#endif` 在第 1089 行，四次发送在第 1083、1084、1086、1087 行：

```objc
#if HAVE(UIKIT_SCROLLBAR_COLOR_SPI)
    auto scrollbarColor = scrollingCoordinator->mainFrameScrollbarColor();
    if (scrollbarColor) {
        RetainPtr thumbColor = cocoaColor(scrollbarColor->thumbColor);
        [_scrollView _setHorizontalScrollIndicatorColor:thumbColor.get()];
        [_scrollView _setVerticalScrollIndicatorColor:thumbColor.get()];
    } else {
        [_scrollView _setHorizontalScrollIndicatorColor:nil];
        [_scrollView _setVerticalScrollIndicatorColor:nil];
    }
#endif
```

tower 在同一台 16.1 设备上列出 49 个与指示器相关的 `UIScrollView` 实例方法，`_setHorizontalScrollIndicatorColor:` 与 `_setVerticalScrollIndicatorColor:` 都不在其中；同一批读数里 `showsHorizontalScrollIndicator`、`showsVerticalScrollIndicator`、`setShowsHorizontalScrollIndicator:`、`_horizontalScrollIndicatorColor` 都存在，作为正对照。

这段代码不在 `BEGIN_BLOCK_OBJC_EXCEPTIONS` 内，`-setUpScrollView`（该块所在的方法）也没有别的异常捕获，所以第一次颜色更新就会终止 UI 进程。

宏在 626 树 `Source/` 里另有七处引用，它们不发送这两个 setter，关宏会连同它们一起改变：`AllowedSPI.toml:259`、`Platform/spi/ios/UIKitSPI.h:485`（属性声明）、`Shared/WebPreferencesDefaultValues.cpp:502`（与 AppKit、WPE、GTK 共用一个条件）、`WKWebViewTestingIOS.mm:376`（只读 getter）、`ScrollingTreeFrameScrollingNodeRemoteIOS.mm:176` 与 `ScrollingTreeOverflowScrollingNodeIOS.mm:105`（只读 getter）、`ScrollingTreeScrollingNodeDelegateIOS.mm:463`（四个 setter，但包在 `BEGIN_BLOCK_OBJC_EXCEPTIONS` 内）。这就是本处不关宏、改用运行时判断的原因。

## 5. run 49002233461 的失败读数

该 run 的 `build.log` 共 142204 行。行号可直接用下面几条命令复算，`B` 指 `build-diagnostics` artifact 解包后的日志：

```bash
B=<run 49002233461 的 build-diagnostics>/build.log
wc -l < "$B"                                        # 142204
grep -n ' error: ' "$B" | cut -d: -f1               # 134031 135533 142083 142084 142085 142086
grep -n 'AllowedSPI-legacy.toml: error: ' "$B" | cut -d: -f1  # 142083 142084 142085 142086
grep -n '\*\* BUILD FAILED \*\*' "$B" | cut -d: -f1 # 142198
grep -n 'PhaseScriptExecution' "$B" | tail -1       # 142202
```

`grep` 的第一次结果有六行，其中 `:134031` 与 `:135533` 是源码文本（`RELEASE_ASSERT_WITH_MESSAGE` 与 `RELEASE_LOG_ERROR` 的参数里各含一次 ` error: `），不是编译诊断。真正的审计错误是第二次结果那四行，在 `:142083-142086`：

```
Source/WebCore/Configurations/AllowedSPI-legacy.toml: error: allowed class "PKDisbursementPaymentRequest" is not used
Source/WebCore/Configurations/AllowedSPI-legacy.toml: error: allowed selector "initWithMediaEnvironment:" is not used
Source/WebCore/Configurations/AllowedSPI-legacy.toml: error: allowed symbol "UIAccessibilityAcceptedInlineTextCompletion" is not used
Source/WebCore/Configurations/AllowedSPI-legacy.toml: error: allowed symbol "UIAccessibilityInlineTextCompletion" is not used
```

`** BUILD FAILED **` 在 `:142198`，失败命令在 `:142202`：

```
PhaseScriptExecution Audit\ SPI\ use ... Script-DDFD2AD22C93BD2700ACE884.sh
```

同一脚本在 `:141009` 已成功执行过一次，失败的是 WebCore 目标里的第二次调用。

这四条属于 M84 处理的 legacy 白名单；M84 的补丁已在主线，本 mission 把它扩展到六个名字、四个块，见 `docs/ios16-spi-audit-legacy-allowlist-split.md`。

`AllowedSPI-legacy.toml` 只是本章纳入的旁证，前后三节讲的隐私宏、几何读法与滚动条 setter 各走各的门禁，不读这个 TOML。

同一份日志里有一对读数很容易被读成矛盾，需要写明：

- `:124048` 打印的是 `platform-enabled-swift-args.arm64e.resp`，其中出现一个裸的 `-DUSE_EXTENSIONKIT`。
- `:137803` 才是真实编译命令行，其中出现两次 `-DUSE_EXTENSIONKIT=0`。

两处不冲突：前者是响应文件的内容被打印出来，后者是 xcodebuild 实际传给编译器的参数。真实编译看到的是 `=0`。

**本 gate 与 M84 的区别在于解释者不同。** M84 的白名单由 WebCore 的 SPI 审计脚本解释，审计脚本读的是 `GCC_PREPROCESSOR_DEFINITIONS` 一类的编译定义，所以 `OTHER_CFLAGS` 里的 `-DUSE_EXTENSIONKIT=0` 它看不见，那个 gate 存在「审计侧读法」的问题。本节的隐私宏是 `PlatformHave.h` 里的预处理宏，由编译器直接读，工作流不传任何 `-DHAVE_...`，宏块本身就是唯一开关，因此不存在 M84 那种审计侧解释问题。三条补丁里只有 legacy 白名单一条属于审计侧。

## 6. 三个补丁的改动

### 6.1 `ios16-advanced-privacy-protections-deployment-gate.patch`

一个文件、一个 hunk，`@@ -1352,8 +1352,18 @@`。把 626 树的两行平台条件换成 18.3.1 的五平台版本，并在前面加六行注释说明设备读数与可达性。改写后的条件：

```c
#if !defined(HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS) \
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) \
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000) \
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 100000) \
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 170000) \
    || PLATFORM(VISION))
```

`__IPHONE_OS_VERSION_MIN_REQUIRED` 在 16.1 目标上取 `160100`，子句为假，宏不定义，第 1 节那四行随之从编译集合中退出，`CFNetworkSPI.h:273-276` 的两条声明也一并退出。

### 6.2 `ios16-ui-window-scene-geometry-coordinate-space-gate.patch`

两个文件、三个 hunk。

`PlatformHave.h` 的 `@@ -1775,8 +1775,16 @@` 把宏改成：

```c
#if !defined(HAVE_UI_WINDOW_SCENE_GEOMETRY_COORDINATE_SPACE) \
    && (((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000) \
    || PLATFORM(VISION) \
    || PLATFORM(WATCHOS) \
    || PLATFORM(APPLETV))
```

`WKWebViewIOS.mm` 的 `@@ -1931,6 +1936,12 @@` 在 `#if` 与 `#else` 之间加一段 `#elif`：

```objc
#if HAVE(UI_WINDOW_SCENE_GEOMETRY_COORDINATE_SPACE)
        [geometry coordinateSpace].bounds.size,
#elif PLATFORM(IOS) || PLATFORM(MACCATALYST)
        CGSizeZero,
#else
        [scene coordinateSpace].bounds.size,
#endif
        [geometry interfaceOrientation]
```

三段式而不是两段式的原因写在第 3 节：`#else` 分支读的 `[scene coordinateSpace]` 在 16.1 上同样不存在，把 16.1 导进 `#else` 只是换了个发送对象。`CGSizeZero` 是 `-_frameOrBoundsWillChange` 已经当作「未变化」处理的取值，而 `-interfaceOrientation` 在 16.1 上存在，所以尺寸记零、朝向照记。

同一文件 `@@ -1244,7 +1244,12 @@` 把 `:1247` 改成：

```objc
auto sceneGeometry = self.window.windowScene.effectiveGeometry;
if (WTF::IOSApplication::isSafariViewService() && (![sceneGeometry respondsToSelector:@selector(isInteractivelyResizing)] || !sceneGeometry.isInteractivelyResizing))
    return true;
```

写法照 `:4840` 的同名 getter 判断：selector 不存在时把条件当作「不在交互缩放中」，保守地把几何更新立即派发出去，这与该函数原本在 `isSafariViewService()` 成立时的意图一致。

### 6.3 `ios16-uiscrollview-scroll-indicator-color-guard.patch`

一个文件、一个 hunk，`@@ -1077,14 +1077,26 @@`。在宏内层加一个同时判断两个 setter 的 `if`，两个分支的四次发送都放在里面：

```objc
if ([_scrollView respondsToSelector:@selector(_setHorizontalScrollIndicatorColor:)] && [_scrollView respondsToSelector:@selector(_setVerticalScrollIndicatorColor:)]) {
```

两个 setter 必须同时判断：只判断水平那一个，垂直发送仍然可达，而那一次发送单独就足以终止进程。`respondsToSelector:` 检查的是接收者的类，正是崩溃所依据的事实；`_scrollView` 在两个分支里是同一个对象，所以一次判断覆盖两个分支。

## 7. 三个 checker 的行为

### 7.1 `scripts/check-advanced-privacy-protections-gate.py`

用 clang 的预处理器对宏块求值，12 个用例覆盖 iOS 16.1、16.7、17.0，macCatalyst 16.1、17.0，macOS 13、14，visionOS，tvOS 16、17，watchOS 9、10。每个用例只提供 `PlatformLegacy.h` 对该平台确实会定义的 `WTF_PLATFORM_*` 宏，不求值宏所依赖的其它条件。切出宏块的方式是找 `#define` 所在行再向上找最近的 `#if`、向下找最近的 `#endif`，所以补丁改了条件写法仍然能切出正确的块。块可以改写，但 `#if` 的条件（折合续行后）必须仍含 `!defined(HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS)`，否则脚本报错退出 1：没有这条守卫时，先在其他位置定义过该宏的树会绕过整段版本判断，而那 12 个用例只提供平台与版本宏，看不出这个差别。

`--needs-gate` 三码：0 表示需要补丁，1 表示块无法求值，3 表示不需要（已经按版本判断，或者树里根本没有这个宏）。

### 7.2 `scripts/check-ui-window-scene-geometry-coordinate-space.py`

两件事一起验：宏块的八个用例求值（iOS 16.1、16.7、17.0，macCatalyst 16.1、17.0，visionOS，watchOS 10，tvOS 17），以及 `WKWebViewIOS.mm` 的形态。

宏块不存在时打印 SKIP 并退出 0，那是 18.3.1 树的形态，补丁在那里无法套用。

形态检查先定位 `_updateLastKnownWindowSizeAndOrientation` 的方法体（按方法名找，不按行号），要求体里依次出现 `#if HAVE(UI_WINDOW_SCENE_GEOMETRY_COORDINATE_SPACE)` 带 `[geometry coordinateSpace].bounds.size,`、`#elif PLATFORM(IOS) || PLATFORM(MACCATALYST)` 带 `CGSizeZero,`、`#else` 带 `[scene coordinateSpace].bounds.size,`，并要求 `[geometry interfaceOrientation]` 仍在；然后按 selector 找每一处 `isInteractivelyResizing` 读取，要求每一处都落在某个 `respondsToSelector:@selector(isInteractivelyResizing)` 所保护的范围内。`&&` 形态与代码块形态都接受，因为树里两种都存在（`:1247` 是前者，`:4840` 是后者）。

`--needs-gate` 三码与 7.1 相同。

### 7.3 `scripts/check-uikit-scrollbar-color-guard.py`

定位 `#if HAVE(UIKIT_SCROLLBAR_COLOR_SPI)` 块，在块内找每一处 `_setHorizontalScrollIndicatorColor:` 与 `_setVerticalScrollIndicatorColor:` 消息发送，要求每一处都落在「名称对应该 setter 的 `respondsToSelector:` 测试」所保护的范围里。判断按 selector 分开做：只判断水平 setter 的守卫不算保护垂直发送。

扫描前先把注释替换成空格（保留换行与偏移），因为补丁自带的注释里写了 `-[UIScrollView _setHorizontalScrollIndicatorColor:]` 这个字面量，不先清掉注释会把它当成一次发送。块不存在时打印 SKIP 并退出 0。

`--needs-guard` 三码与 7.1 相同。

### 7.4 实测退出码

三棵树各跑两种模式。打补丁的那一列在仓库根的 `.tmp/privgate85-apply` 重建：四个补丁只改三个文件，所以从 626 树取这三个文件、提交成基线、按顺序 `git apply --unidiff-zero` 即可复现。命令在仓库根执行，末尾打印 `git status --porcelain`，三行 ` M` 表示四个补丁都落在预期文件上：

```sh
W=/home/real186/project/ipad-pro-m2/.tmp626
T=.tmp/privgate85-apply
rm -rf "$T"
mkdir -p "$T"/Source/WTF/wtf "$T"/Source/WebCore/Configurations "$T"/Source/WebKit/UIProcess/API/ios
cp "$W"/Source/WTF/wtf/PlatformHave.h "$T"/Source/WTF/wtf/
cp "$W"/Source/WebCore/Configurations/AllowedSPI-legacy.toml "$T"/Source/WebCore/Configurations/
cp "$W"/Source/WebKit/UIProcess/API/ios/WKWebViewIOS.mm "$T"/Source/WebKit/UIProcess/API/ios/
git -C "$T" init -q .
git -C "$T" add -A
git -C "$T" -c user.email=gate@example.invalid -c user.name=gate commit -qm baseline
for p in ios16-advanced-privacy-protections-deployment-gate \
         ios16-spi-audit-legacy-allowlist-split \
         ios16-ui-window-scene-geometry-coordinate-space-gate \
         ios16-uiscrollview-scroll-indicator-color-guard; do
  git -C "$T" apply --unidiff-zero "$PWD/patches/$p.patch"
  echo "applied $p"
done
git -C "$T" status --porcelain
```

这条命令本轮原样执行过，末尾命令的退出码为 0，输出为上面四次 `applied` 与三行 ` M`。未打补丁的那一列是 `/home/real186/project/ipad-pro-m2/.tmp626`，18.3.1 那一列是 `/home/real186/project/ipad-pro-m2/.tmp183/wk183`。

| 树 | privacy `check` / `--needs-gate` | geometry `check` / `--needs-gate` | scrollbar `check` / `--needs-guard` |
| --- | --- | --- | --- |
| 626 未打补丁 | 1 / 0 | 1 / 0 | 1 / 0 |
| 626 打四个补丁 | 0 / 3 | 0 / 3 | 0 / 3 |
| 18.3.1（隐私列有宏，几何与滚动条无宏无块） | 0 / 3 | 0（SKIP）/ 3 | 0（SKIP）/ 3 |

legacy 白名单的 checker 在前两棵树上的读数是 `1 / 0` 与 `0 / 3`，在 18.3.1 树上普通模式打印 `SKIP` 返回 0、`--needs-patch` 打印 `not needed` 返回 3；细节见 `docs/ios16-spi-audit-legacy-allowlist-split.md`。

## 8. 工作流的注册位置与跳过条件

四个 checker 各自在 `.github/workflows/build-webkit.yml` 里出现三次：一次在 `Apply worktree patch` 步骤的 `--needs-*` 预检里（`check-advanced-privacy-protections-gate.py --needs-gate`、`check-ui-window-scene-geometry-coordinate-space.py --needs-gate`、`check-uikit-scrollbar-color-guard.py --needs-guard`、`check-allowedspi-legacy-split.py --needs-patch`），一次在同一步骤的应用循环里、补丁应用成功后复检（`basename "$p")" = ios16-advanced-privacy-protections-deployment-gate.patch`、`basename "$p")" = ios16-ui-window-scene-geometry-coordinate-space-gate.patch`、`basename "$p")" = ios16-uiscrollview-scroll-indicator-color-guard.patch`、`basename "$p")" = ios16-spi-audit-legacy-allowlist-split.patch` 四段 `if`），一次在独立的 gate 步骤里（标题 `Check the advanced privacy protections macro is off at an iOS 16 deployment target`、`Check the window scene geometry reads are unreachable from the 16.1 build`、`Check the scroll indicator color sends are behind a capability test`、`Check the WebCore SPI allowlist gates the six legacy names behind iOS 17.0`）。

预检把 `--needs-*` 的 0 记成对应 flag，3 视为跳过，其余退出码打出 `::error::` 并终止作业，避免把「读不出文件」当成「不需要补丁」。

补丁应用循环里有三处 `case` 分支，在补丁不套用时给出明确消息：flag 为 1 时打 `REQUIRED PATCH DOES NOT APPLY` 并终止，否则打印跳过消息。三处都紧跟在应用成功后重跑对应 checker，补丁套上但没有实际效果时报 `PATCH APPLIED BUT HAS NO EFFECT`。

三个独立 gate 步骤都用 `if: inputs.apply_patch == 'true'`，与 `docs/ios16-avsamplebuffer-video-renderer-gate.md` 第 8 节的同类步骤一致：不套补丁的运行里文件可能仍是 626 树原样，跑 checker 会失败，所以这类运行不跑门禁。

跳过条件按树形态决定，不看 ref 名：

- 高级隐私宏：18.3.1 已有版本条件，checker 返回 3，跳过补丁。
- 窗口场景几何：18.3.1 没有这个宏，checker 返回 3。
- 滚动条颜色：18.3.1 没有 `HAVE(UIKIT_SCROLLBAR_COLOR_SPI)` 块，checker 返回 3。

三条都不会因为名字对不上而静默跳过：`case` 里的 `ios16-*` 分支只覆盖已注册的名字，未注册的名字落到 `*)` 分支报 `UNREGISTERED PATCH DOES NOT APPLY` 并终止。

## 9. 验证范围与未验证项

本文的所有读数来自源码、预处理器求值与 checker 退出码，没有做真实构建，也没有在设备上复跑那批 selector 探测（那批读数是 tower 提供的）。

三个补丁的套用只在 626 树上验证过：`patch -p1 --dry-run` 与 `git apply --check --unidiff-zero` 都返回 0。18.3.1 树上三个补丁都套不上，按设计走跳过分支。

工作流改动的验证是静态的：YAML 能被 `yaml.safe_load` 解析，每个 `run:` 块都通过 `bash -n`；三个 flag 的默认值、预检、echo、`case` 分支与 gate 步骤各就位。没有触发真实的 GitHub Actions 运行。
