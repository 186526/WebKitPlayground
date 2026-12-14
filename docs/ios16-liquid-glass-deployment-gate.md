# 626 树把 Liquid Glass 的滚动口袋 API 编进 16.1 产物，以及给 `HAVE_LIQUID_GLASS` 加 26.0 版本门、补齐四个调用点保护的补丁

`patches/ios16-liquid-glass-deployment-gate.patch` 把 `Source/WTF/wtf/PlatformHave.h` 的 `HAVE_LIQUID_GLASS` 从「所有 iOS 构建都为 1」改成「部署目标到 26.0 才为 1」，在三个文件里把十二个发送点放进 `#if HAVE(LIQUID_GLASS)`，并给 `isLiquidGlassEnabled()` 的四个未保护调用点补上同一个宏。本文记录这十二个发送点在 16.1 UIKit 上为什么会让进程终止、四个调用点为什么在宏关闭后编译失败、门槛为什么定在 26.0、`AllowedSPI.toml` 的条目为什么不报未使用、以及工作流按什么条件跳过这条补丁。

行号取自两棵未打补丁的检出：`/home/real186/project/ipad-pro-m2/.tmp626`（下称 626 树，HEAD `2c78fb2b07`）与 `/home/real186/project/ipad-pro-m2/.tmp183/wk183`（下称 18.3.1 树，HEAD `1b670a0c03`）。

## 1. 设备上的失败形态：三个 selector 在 16.1 上都不存在

设备是 iPad14,4，系统 iOS 16.1。实测三件事：

- `UIScrollEdgeEffect` 类在运行时不存于 UIKit：`NSClassFromString(@"UIScrollEdgeEffect")` 返回 `nil`。
- 向 `UIScrollView` 实例分别发送 `topEdgeEffect`、`_setPocketColor:forEdge:`、`_setPrefersSolidColorHardPocket:forEdge:`，每条都抛 `NSInvalidArgumentException`（`unrecognized selector sent to instance`）并终止进程。
- 对照组向同一实例发送 `setBounces:` 成功返回，说明接收者本身有效，问题在 selector。

`-[UIScrollView topEdgeEffect]` 是这三个里唯一公开文档化的一个；另外两个是 SPI。26.0 这个门槛对两个 SPI 由设备实测支撑（第 1 节的三条 `NSInvalidArgumentException`），对 `topEdgeEffect` 与 `UIScrollEdgeEffect` 由 SDKDB 支撑（第 3 节）。`WebKitLibraries/` 下没有 `setPrefersSolidColorHardPocket` 与 `setPocketColor` 的任何记录，两个 SPI 的版本只能从设备行为读出。

## 2. 626 树为什么把三者的发送编进 16.1 产物

`Source/WTF/wtf/PlatformHave.h:1769-1776`：

```
#if !defined(HAVE_LIQUID_GLASS) \
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 260000) \
    || PLATFORM(IOS) || PLATFORM(MACCATALYST) \
    || PLATFORM(VISION) \
    || PLATFORM(WATCHOS) \
    || PLATFORM(APPLETV))
#define HAVE_LIQUID_GLASS 1
#endif
```

只有 macOS 分支带部署目标测试，其余五个平台无条件为 1。也就是说，一个 16.1 部署目标、用 26.x SDK 编译的 iOS 构建，`HAVE_LIQUID_GLASS` 照样是 1。

包住发送点的另一个开关也无条件打开。`Source/WTF/wtf/PlatformEnableCocoa.h:1156-1161`：

```
#if !defined(ENABLE_CONTENT_INSET_BACKGROUND_FILL) \
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 160000) \
    || PLATFORM(IOS) || PLATFORM(MACCATALYST) || PLATFORM(VISION) \
    || PLATFORM(WATCHOS) || PLATFORM(APPLETV))
#define ENABLE_CONTENT_INSET_BACKGROUND_FILL 1
#endif
```

两个宏都成立，发送点就进编译单元。

声明侧同样在宏里，所以「宏开着就编译、运行时才炸」是唯一结果。`Source/WebKit/UIProcess/ios/WKScrollView.h:58-66` 把七个方法整体放在 `#if HAVE(LIQUID_GLASS)` 内：`_usesHardTopScrollEdgeEffect`、`_didChangeTopScrollEdgeEffectStyle`、`_setInternalTopPocketColor:`、`_wk_topEdgeEffect`、`_wk_leftEdgeEffect`、`_wk_rightEdgeEffect`、`_wk_bottomEdgeEffect`。定义在 `WKScrollView.mm:624-751`，同样在 `#if HAVE(LIQUID_GLASS)` 内（`:624` 开、`:751` 关）。`UIScrollView` 那一侧的 SPI 声明在 `Source/WebKit/Platform/spi/ios/UIKitSPI.h:1407-1414`，也在宏里。

十二个发送点（未打补丁的 626 行号）：

| 文件 | 行号 | 发送 |
| --- | --- | --- |
| `Source/WebKit/UIProcess/API/Cocoa/WKWebView.mm` | 3494 | `_usesHardTopScrollEdgeEffect` |
| 同上 | 3503、3508 | `_setInternalTopPocketColor:` |
| 同上 | 3765、3766 | `_usesHardTopScrollEdgeEffect`、`_setPrefersSolidColorHardPocket:forEdge:` |
| 同上 | 3774-3777 | `_wk_topEdgeEffect`、`_wk_rightEdgeEffect`、`_wk_leftEdgeEffect`、`_wk_bottomEdgeEffect` |
| `Source/WebKit/UIProcess/API/ios/WKWebViewIOS.mm` | 2358、2381 | `_usesHardTopScrollEdgeEffect` |
| `Source/WebKit/UIProcess/ios/WKContentViewInteraction.mm` | 8722 | `_usesHardTopScrollEdgeEffect` |

## 3. 门槛定在 26.0 的依据

626 树的 SDKDB 直接给出两个公开名字的可用版本。`WebKitLibraries/SDKDBs/iphoneos/UIKitCore.partial.sdkdb` 里：

- `:13577` 的 `topEdgeEffect` 属性带 `"introduced": "26"`。
- `:13492` 的 `UIScrollEdgeEffect` 接口带 `"introduced": "26"`。

两个 SPI 不在 `WebKitLibraries/` 的任何文件里（`grep -rn 'setPrefersSolidColorHardPocket\|setPocketColor' WebKitLibraries/` 无命中），它们的 26.0 门槛来自第 1 节的设备实测，不来自 SDKDB。

上游自己给 macOS 分支写的就是 `>= 260000`（`PlatformHave.h:1770`）。把五个平台统一到 26.0，与 macOS 的现成写法一致。

17.0 这个阈值会漏掉 17.0 到 25.x 的部署目标：这些版本的 UIKit 同样没有这三个 selector，同样会在发送时终止进程。

## 4. 补丁的六个段落

顺序是 `PlatformHave.h`、`WebPreferencesDefaultValuesCocoa.mm`、`WKWebView.mm`、`WKWebViewIOS.mm`、`WKContentViewInteraction.mm`、`WKFormAccessoryView.mm`，共六个 `diff --git` 段。

### 4.1 `PlatformHave.h`：五个平台各加部署目标测试

```
#if !defined(HAVE_LIQUID_GLASS) \
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 260000) \
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 260000) \
    || (PLATFORM(VISION) && __VISION_OS_VERSION_MIN_REQUIRED >= 260000) \
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 260000) \
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 260000))
#define HAVE_LIQUID_GLASS 1
#endif
```

iOS 与 macCatalyst 共用 `__IPHONE_OS_VERSION_MIN_REQUIRED`。

### 4.2 `WKWebView.mm`：两处 `#else` 改成 `#elif`，一处保留平台分派

`_updateTopScrollPocketCaptureColor`（`:3490` 起）与 `_updatePrefersSolidColorHardPocket`（`:3761` 起）原本是：

```
#if PLATFORM(MAC)
    _impl->...
#else
    ...iOS 分支...
#endif
```

这两处的 `#else` 主体不碰 `_impl`，改成 `#elif HAVE(LIQUID_GLASS)` 后，宏关闭时整个函数体为空，`#endif` 之后也没有剩余代码，语义完整。

`_updateHiddenScrollPocketEdges`（`:3770` 起）不行。它的 `#else` 分支是 `_impl->updateScrollPocket()`，而 `updateScrollPocket()` 只声明在 `Source/WebKit/UIProcess/mac/WebViewImpl.h:890`，该头文件的整个主体在 `:32` 的 `#if PLATFORM(MAC)` 到 `:1300` 的 `#endif // PLATFORM(MAC)` 之间；`Source/WebKit/UIProcess/API/Cocoa/WKWebViewInternal.h:407` 也只在 `PLATFORM(MAC)` 下声明 `_impl` 成员。所以 iOS 编译单元即使 import 了那份头，也看不到这两个名字，宏一关就落到这个分支会直接编译失败。补丁因此保留平台分派，只把宏放进 iOS 分支内部：

```
#if PLATFORM(IOS_FAMILY)
#if HAVE(LIQUID_GLASS)
    RetainPtr scrollView = _scrollView;
    [scrollView _wk_topEdgeEffect].internallyHidden = [self _shouldHideTopScrollPocket];
    [scrollView _wk_rightEdgeEffect].internallyHidden = [self _hasVisibleColorExtensionView:WebCore::BoxSide::Right];
    [scrollView _wk_leftEdgeEffect].internallyHidden = [self _hasVisibleColorExtensionView:WebCore::BoxSide::Left];
    [scrollView _wk_bottomEdgeEffect].internallyHidden = [self _hasVisibleColorExtensionView:WebCore::BoxSide::Bottom];
#endif
#else
    _impl->updateScrollPocket();
#endif
```

### 4.3 `WKWebViewIOS.mm`：两处 `_shouldHideTopScrollPocket` 的判断

`:2355` 与 `:2380` 各有一处 `if ([_scrollView _usesHardTopScrollEdgeEffect])`，都在计算 `_shouldHideTopScrollPocket` 的函数体里。补丁给这两行各套一层 `#if HAVE(LIQUID_GLASS)`/`#endif`。

这里不能只靠运行时 `respondsToSelector:`：`WKScrollView` 的方法声明本身在宏里，宏关闭后向 `WKScrollView` 发送这个 selector 是编译期硬错误。用本机 clang 实测（`-fobjc-arc -fobjc-runtime=ios-16.1 -target arm64-apple-ios16.1`，`WKScrollView` 接口不声明该方法）：

```
error: no visible @interface for 'WKScrollView' declares the selector '_usesHardTopScrollEdgeEffect'
```

这是错误而不是警告，所以调用点必须进预处理门。

### 4.4 `WKContentViewInteraction.mm`：宏关时走 remove 分支

`:8722` 的原始形态：

```
#if ENABLE(CONTENT_INSET_BACKGROUND_FILL)
    if (_focusedElementInformation.shouldHideSoftTopScrollEdgeEffect && ![[_webView.get() _wkScrollView] _usesHardTopScrollEdgeEffect])
        [_webView.get() _addReasonToHideTopScrollPocket:WebKit::HideScrollPocketReason::SiteSpecificQuirk];
    else
        [_webView.get() _removeReasonToHideTopScrollPocket:WebKit::HideScrollPocketReason::SiteSpecificQuirk];
#endif
```

补丁在 `ENABLE` 内再套 `#if HAVE(LIQUID_GLASS)`/`#else`，宏关时只执行 remove。`shouldHideSoftTopScrollEdgeEffect` 字段本身在 `Source/WebKit/Shared/FocusedElementInformation.h:167` 无条件声明，不需要额外门；`Source/WebKit/WebProcess/WebPage/ios/WebPageIOS.mm:2831` 会按 quirk 把它置真，所以 16.1 上必须把这个 reason 清掉，否则后续 `_shouldHideTopScrollPocket` 会一直读到它。

### 4.5 `isLiquidGlassEnabled()` 的四个调用点

`WebKit::isLiquidGlassEnabled()` 本身只声明在 `Source/WebKit/Shared/WebPreferencesDefaultValues.h:81-84` 的 `#if HAVE(LIQUID_GLASS)` 内，定义在 `WebPreferencesDefaultValuesCocoa.mm:100-119` 的同一个宏内。宏一关，这个 C++ 自由函数就不存在，未加保护的调用是编译期硬错误，不是能用 `-Wno-error` 吸收的警告。626 树里有四个调用点落在别的条件里：

| 文件 | 行号 | 外层条件 | 该条件在 iOS 上 |
| --- | --- | --- | --- |
| `WebPreferencesDefaultValuesCocoa.mm` | 191 | `#if ENABLE(CONTENT_INSET_BACKGROUND_FILL)` | 无条件为 1（`PlatformEnableCocoa.h:1156-1161`） |
| `WebPreferencesDefaultValuesCocoa.mm` | 200 | `#if HAVE(MATERIAL_HOSTING)` | 无条件为 1（`PlatformHave.h:1730-1734`，iOS 与 macCatalyst 分支不带版本测试） |
| `WKFormAccessoryView.mm` | 102 | `#if PLATFORM(IOS_FAMILY)` | 1 |
| `WKFormAccessoryView.mm` | 184 | `#if PLATFORM(IOS_FAMILY)` | 1 |

四个位置都改成宏开时调用、宏关时回落到原 `else` 分支或 `false`/`0`：

```
- (CGFloat)_toolbarMargin
{
#if HAVE(LIQUID_GLASS)
    return WebKit::isLiquidGlassEnabled() ? 10 : 0;
#else
    return 0;
#endif
}
```

```
bool NODELETE defaultContentInsetBackgroundFillEnabled()
{
#if ENABLE(CONTENT_INSET_BACKGROUND_FILL) && HAVE(LIQUID_GLASS)
    return isLiquidGlassEnabled();
#else
    return false;
#endif
}

#if HAVE(MATERIAL_HOSTING)
bool NODELETE defaultHostedBlurMaterialInMediaControlsEnabled()
{
#if HAVE(LIQUID_GLASS)
    return isLiquidGlassEnabled();
#else
    return false;
#endif
}
#endif
```

`_initForUniversalControlBar:` 里 `:184` 的 `if (WebKit::isLiquidGlassEnabled())` 整段（连同它内部的 `!PLATFORM(WATCHOS) && !PLATFORM(APPLETV)` 子块）放进 `#if HAVE(LIQUID_GLASS)`，`#else` 保留原来的 `UIBarButtonItemStylePlain` 分支，宏关闭时按钮外观与改动前一致。

宏关闭时的编译错误用 626 原件的声明块与调用行拼成一个翻译单元实测（本机 clang 23.1.7，`-x objective-c++`）：

```
faithful.mm:13:12: error: use of undeclared identifier 'isLiquidGlassEnabled'
   13 |     return isLiquidGlassEnabled();
      |            ^~~~~~~~~~~~~~~~~~~~
faithful.mm:22:12: error: use of undeclared identifier 'isLiquidGlassEnabled'
   22 |     return isLiquidGlassEnabled();
      |            ^~~~~~~~~~~~~~~~~~~~
2 errors generated.
```

同一份文件把 `HAVE_LIQUID_GLASS` 置 1 后编译通过；补丁改写后的函数体在 0 和 1 两种取值下都通过。

## 5. `AllowedSPI.toml` 的条目不需要改

`Source/WebKit/Configurations/AllowedSPI.toml:178-184` 是唯一相关条目：

```
[[temporary-usage]]
request = "rdar://157887811"
cleanup = "rdar://157887998"
selectors = [
    { name = "_setPrefersSolidColorHardPocket:forEdge:", class = "UIScrollView" },
]
requires = ["HAVE_LIQUID_GLASS"]
```

`topEdgeEffect` 与 `_setPocketColor:forEdge:` 在 `Source/WebKit/Configurations/` 与 `Source/WebCore/Configurations/` 的四个 AllowedSPI 文件里都不存在（`grep -rn` 只命中上面这一行）。

宏关闭后这条条目会真正转入 inactive，而不是让审计报未使用，链路有三步：

1. `Tools/Scripts/libraries/webkitapipy/webkitapipy/sdkdb.py:395-400` 的 `_add_allowlist` 把 `requires` 写进 `condition_chain`。
2. 同文件 `:478-493` 的 `_materialize_active_conditions` 递归走完条件链，全部成立才写入 `active_cond`。
3. 同文件 `:520-539` 的 `_query_allowed_imports` 用 `LEFT JOIN active_cond AS c ON a.cond_id = c.nextid` 并带 `HAVING allow_found > 0`，inactive 条目进不了报告。

`HAVE_` 宏的定义来自 `Source/WTF/Scripts/generate-platform-args:112` 生成的 `platform-enabled-swift-args.<arch>.resp`：那里用 `clang -E -dM` 只导出值为 1 的 `HAVE_` 宏。`.github/workflows/build-webkit.yml` 的 `audit-spi-if-needed.sh:46` 把该响应文件传给 audit-spi，`sdkdb.py` 所在包的 `program.py:308-309` 用 `db.add_conditions({d: 1 for d in args.defines})` 注册。所以宏为 0 时条目 inactive，与是否出现在文件里无关。

反向风险是门只能删发送、不能只让 allowlist 失效：如果宏关闭后某个发送仍编进二进制，`sdkdb.py:495-506` 的 `_query_missing_imports` 会把它报成未识别 selector。这也是检查脚本要扫调用点、而不只检查宏的原因。

## 6. 检查脚本的判据

`scripts/check-liquid-glass-gate.py` 做两件事，对应两个独立的失效方向。

**第一件：宏的版本语义。** 锚定 `#define HAVE_LIQUID_GLASS`，把它上面那一整段 `#if` 连同定义一起取出来（`extract_block()`），用 clang `-E -P` 加固定前导逐平台求值（`evaluate_block()`）。前导是：

```
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
```

14 条用例覆盖 iOS 16.1/17.0/18.4/25.0（期望 0）、iOS 26.0（期望 1）、macCatalyst 16.1（0）与 26.0（1）、macOS 15（0）与 26（1）、visionOS 26.0（1）、tvOS 25（0）与 26（1）、watchOS 25（0）与 26（1）。

**第二件：调用点的门。** `unguarded_sends()` 逐行扫描 `SEND_SOURCES` 列出的文件，维护 `#if/#elif/#else/#endif` 的分支栈；分支栈里没有任何一个分支既提到 `HAVE(LIQUID_GLASS)`/`HAVE_LIQUID_GLASS`、又不是以否定形式打开时，出现该文件的 token 就报一条失败。token 列表按文件写死：`WKWebView.mm` 七个滚动口袋 selector、`WKWebViewIOS.mm` 与 `WKContentViewInteraction.mm` 各一个 `_usesHardTopScrollEdgeEffect`，另外七个文件是 `isLiquidGlassEnabled()` 或 `setLiquidGlassEnabled(` 的消费者。

判据的极性由 `fences()` 决定。分支以 `#if !HAVE(LIQUID_GLASS)`、`#if !HAVE_LIQUID_GLASS`、`#if !defined(HAVE_LIQUID_GLASS)`、`#ifndef HAVE_LIQUID_GLASS`、`#elif !HAVE(LIQUID_GLASS)`、`#if !(HAVE(LIQUID_GLASS))`、`#if HAVE(LIQUID_GLASS) == 0`、`#if 0 == HAVE(LIQUID_GLASS)` 这类否定形态打开时不算门，因为那正是宏为 0 的分支，发送照样进编译。只是因为宏名出现就算门的裸匹配会把这种分支误判成已保护。裸拼写 `HAVE_LIQUID_GLASS` 必须和其它一种一起列进否定形态：`GUARD` 接受这种拼写，漏掉它时 `#if !HAVE_LIQUID_GLASS` 会同时被当成门。取反号与括号之间、`defined` 与操作数之间允许有空白。比较式只认与 0 比较的两种顺序，`#if HAVE(LIQUID_GLASS) == 1` 与 `#if 1 == HAVE(LIQUID_GLASS)` 仍算门。`#if HAVE(LIQUID_GLASS) && ENABLE(...)` 仍算门：只读第一个项，后面 `||` 连接的条件只能扩大正分支。正分支里的 `#else` 也仍算门：分支栈里保留着同一层的 `#if HAVE(LIQUID_GLASS)`，`#else` 自身不含宏名，不会单独匹配。

`SEND_SOURCES` 里 `WKWebView.mm` 的 SPI setter 词元是 `_setPrefersSolidColorHardPocket:useSolidColor`，与 `:3766` 的真实行一致。`_setPrefersSolidColorHardPocket:forEdge:` 这种写法在该行里从不出现，用它作词元会让「getter 在宏内、setter 在宏外」的树通过检查。

否定形态的合成用例实测过：修复前 `#if !HAVE(LIQUID_GLASS)` 里的调用返回 `Result: PASS`（rc=0），修复后返回 rc=1 并逐行点名；九种否定形态各一条，全部命中。正向形态（`#if HAVE(...)`、`#if HAVE(...) == 1`、`#if 1 == HAVE(...)`、`#if HAVE(...) && ...`、正分支 `#elif`、正分支 `#else`、`#ifdef`）仍返回 rc=0。setter 同理：旧词元下 getter 内 / setter 外的树返回 rc=0，新词元下返回 rc=1 并点名 setter 所在行。这些用例落在 `scripts/test-check-liquid-glass-gate.py`，共 22 例，含本轮新增的缺文件用例。

退出码：`0` 需要门、`1` 无法判断、`3` 不需要。`--needs-gate` 时 0 与 3 的含义互换。`SEND_SOURCES` 里列出的文件按路径读取，表头定义 `HAVE_LIQUID_GLASS` 而某个文件缺失时，它的调用点就离开了覆盖范围，因此这种缺失计入 `1`：普通模式打印 `FAIL <path>: not found under <root>, so its HAVE_LIQUID_GLASS consumers are not checked`，`--needs-gate` 打印 `cannot tell`。表头不定义这个宏时（18.3.1 形态），缺失只打印一条点名 note，退出码保持 `SKIP` 与 `Result: PASS (skipped)`。一个消费文件都没读到时，脚本不打印 `ok   every guarded send already sits behind HAVE(LIQUID_GLASS)`，改说 `FAIL no listed consumer file exists under <root>`。`--needs-gate` 在部分文件缺失时打印 `not needed: only N of the M listed consumer files were read under <root>`。两棵实测树都带齐这十个文件，所以读数不变：`.tmp626` 普通模式 23 条 FAIL、退出 1，判定模式退出 0；`.tmp183/wk183` 普通模式 `SKIP`、退出 0，判定模式退出 3。

## 7. 两棵树上的读数

| 场景 | 命令参数 | 退出码 | 输出 |
| --- | --- | --- | --- |
| 未打补丁 626 | `--needs-gate` | 0 | 7 条宏 FAIL，16 条 consumer FAIL |
| 未打补丁 626 | 无 | 1 | 同上，作为失败汇总 |
| 已打补丁 626 | 无 | 0 | `Result: PASS` |
| 已打补丁 626 | `--needs-gate` | 3 | `not needed` 两条 |
| 18.3.1 | 无 | 0 | `SKIP ... Result: PASS (skipped)` |
| 18.3.1 | `--needs-gate` | 3 | 从未定义宏，跳过 |
| `PlatformHave.h` 缺失 | 无 | 1 | `Error: ... not found` |
| 只改宏、不改 send | 无 | 1 | 16 条 consumer FAIL |

18.3.1 树整棵 `grep -rn HAVE_LIQUID_GLASS Source` 命中 0 行，所以该树必然跳过。

补丁本身的可应用性用工作流同一条命令核过：

```bash
cd /home/real186/project/ipad-pro-m2/.tmp626
git apply --check --unidiff-zero /path/to/patches/ios16-liquid-glass-deployment-gate.patch
# rc=0，六个文件全部 checking 通过
```

同一份补丁在 18.3.1 树上 `git apply --check` 失败（`PlatformHave.h:1768` 起就没有这段宏），走跳过分支。

## 8. 工作流里的注册

`.github/workflows/build-webkit.yml` 有五处：

1. **计划检测**（`ref_needs_liquid_glass_gate=0` 的初始化，以及 `check-liquid-glass-gate.py --needs-gate` 的检测块）。`ref_needs_liquid_glass_gate` 先置 0；`WebKit/Source/WTF/wtf/PlatformHave.h` 存在时以 `--needs-gate` 跑检查脚本，退出码 0 置 1、3 保持 0、其它值打印 `::error::` 并 `exit 1`。flag 由 `the Liquid Glass deployment-target gate is required in ${WEBKIT_REF}` 这一行随其它 `ref_*` 标志一起回显。
2. **跳过分支**（`ios16-liquid-glass-deployment-gate.patch)` 的 `case` 臂）。`git apply --check` 失败时进入该臂：flag 不为 1 打印 `<ref> has no HAVE_LIQUID_GLASS deployment-target test to add` 并跳过；flag 为 1 打印 `REQUIRED PATCH DOES NOT APPLY` 并 `exit 1`。
3. **应用后检查**（补丁名命中时 `if [ "$(basename "$p")" = ios16-liquid-glass-deployment-gate.patch ]` 的那段复检）。补丁应用成功后，以 plain 模式重跑检查脚本；失败打印 `PATCH APPLIED BUT HAS NO EFFECT` 并 `exit 1`。这一步防的是「hunk 落了但没加门」：`--needs-gate` 的 0 无法排除这种形态。
4. **独立门禁步骤**（标题 `Check the Liquid Glass scroll-pocket API is behind a 26.0 deployment target`）。条件为 `if: success()`，不依赖 `apply_patch`，因为跳过补丁的那次运行最需要这个答案。
5. 检测块的四种形态都做过真实演练：未打补丁 626 → flag 1；已打补丁 626 → flag 0；18.3.1 → flag 0；无 `PlatformHave.h` → flag 0。

## 9. 没有执行的部分

- 补丁没有在真机 iOS 16.1 上跑过构建与启动，本文的设备证据只覆盖三个 selector 的运行时行为，不覆盖编译产物。
- 四个 `isLiquidGlassEnabled()` 调用点在宏关闭后的编译验证是用 626 原件的声明块与调用行拼成一个翻译单元做的 `clang++ -fsyntax-only`，不是整棵树的构建；`WKFormAccessoryView.mm` 的 Objective-C 上下文只核到预处理与函数调用层级，没有编译整个文件。
- 26.0 部署目标下的构建没有验证。该分支只影响宏是否为 1，`HAVE_LIQUID_GLASS` 为 1 时的代码路径与 626 树当前形态相同。
