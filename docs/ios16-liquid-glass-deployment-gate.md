# 626 树把 Liquid Glass 的滚动口袋 API 编进 16.1 产物，以及只给 `HAVE_LIQUID_GLASS` 加 26.0 版本门的补丁

`patches/ios16-liquid-glass-deployment-gate.patch` 把 `Source/WTF/wtf/PlatformHave.h` 的 `HAVE_LIQUID_GLASS` 从「所有 iOS 构建都为 1」改成「部署目标到 26.0 才为 1」，并在四个文件里把九个发送点放进 `#if HAVE(LIQUID_GLASS)`。本文记录这九个发送点在 16.1 UIKit 上为什么会让进程终止、门槛为什么定在 26.0、`AllowedSPI.toml` 的条目为什么不报未使用、以及工作流按什么条件跳过这条补丁。

行号取自两棵未打补丁的检出：`/home/real186/project/ipad-pro-m2/.tmp626`（下称 626 树，HEAD `2c78fb2b07`）与 `/home/real186/project/ipad-pro-m2/.tmp183/wk183`（下称 18.3.1 树，HEAD `1b670a0c03`）。

## 1. 设备上的失败形态：三个 selector 在 16.1 上都不存在

设备是 iPad14,4，系统 iOS 16.1。实测三件事：

- `UIScrollEdgeEffect` 类在运行时不存于 UIKit：`NSClassFromString(@"UIScrollEdgeEffect")` 返回 `nil`。
- 向 `UIScrollView` 实例分别发送 `topEdgeEffect`、`_setPocketColor:forEdge:`、`_setPrefersSolidColorHardPocket:forEdge:`，每条都抛 `NSInvalidArgumentException`（`unrecognized selector sent to instance`）并终止进程。
- 对照组向同一实例发送 `setBounces:` 成功返回，说明接收者本身有效，问题在 selector。

`-[UIScrollView topEdgeEffect]` 是这三个里唯一公开文档化的一个；另外两个是 SPI。三者的可用版本在 SDKDB 里一致，见第 3 节。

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

九个发送点（未打补丁的 626 行号）：

| 文件 | 行号 | 发送 |
| --- | --- | --- |
| `Source/WebKit/UIProcess/API/Cocoa/WKWebView.mm` | 3494 | `_usesHardTopScrollEdgeEffect` |
| 同上 | 3503、3508 | `_setInternalTopPocketColor:` |
| 同上 | 3765、3766 | `_usesHardTopScrollEdgeEffect`、`_setPrefersSolidColorHardPocket:forEdge:` |
| 同上 | 3774-3777 | `_wk_topEdgeEffect`、`_wk_rightEdgeEffect`、`_wk_leftEdgeEffect`、`_wk_bottomEdgeEffect` |
| `Source/WebKit/UIProcess/API/ios/WKWebViewIOS.mm` | 2358、2381 | `_usesHardTopScrollEdgeEffect` |
| `Source/WebKit/UIProcess/ios/WKContentViewInteraction.mm` | 8722 | `_usesHardTopScrollEdgeEffect` |

## 3. 门槛定在 26.0 的依据

626 树的 SDKDB 直接给出可用版本。`WebKitLibraries/SDKDBs/iphoneos/UIKitCore.partial.sdkdb` 里：

- `:13577` 的 `topEdgeEffect` 属性带 `"introduced": "26"`。
- `:13492` 的 `UIScrollEdgeEffect` 接口带 `"introduced": "26"`。

上游自己给 macOS 分支写的就是 `>= 260000`（`PlatformHave.h:1770`）。把五个平台统一到 26.0，与 macOS 的现成写法一致。

17.0 这个阈值会漏掉 17.0 到 25.x 的部署目标：这些版本的 UIKit 同样没有这三个 selector，同样会在发送时终止进程。

## 4. 补丁的四个段落

顺序是 `PlatformHave.h`、`WKWebView.mm`、`WKWebViewIOS.mm`、`WKContentViewInteraction.mm`，共四个 `diff --git` 段。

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

`_updateHiddenScrollPocketEdges`（`:3769` 起）不行。它的 `#else` 分支是 `_impl->updateScrollPocket()`，而 `updateScrollPocket()` 只声明在 `Source/WebKit/UIProcess/mac/WebViewImpl.h:890`；iOS 编译单元不 import 那份头（`WKWebView.mm:134` 只在 `PLATFORM(MAC)` 下 import），所以宏一关就落到这个分支会直接编译失败。补丁因此保留平台分派，只把宏放进 iOS 分支内部：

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

## 5. `AllowedSPI.toml` 的条目不需要改

`Source/WebKit/Configurations/AllowedSPI.toml:178-182` 是唯一相关条目：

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

**第二件：调用点的门。** `unguarded_sends()` 逐行扫描三个文件，维护 `#if/#elif/#else/#endif` 的分支栈；分支栈里没有匹配 `HAVE(LIQUID_GLASS)` 或 `HAVE_LIQUID_GLASS` 的 `#if/#elif` 时，出现 `SEND_SOURCES` 里的 token 就报一条失败。token 列表按文件写死：`WKWebView.mm` 七个、`WKWebViewIOS.mm` 一个、`WKContentViewInteraction.mm` 一个。

退出码：`0` 需要门、`1` 无法判断、`3` 不需要。`--needs-gate` 时 0 与 3 的含义互换。

## 7. 两棵树上的读数

| 场景 | 命令参数 | 退出码 | 输出 |
| --- | --- | --- | --- |
| 未打补丁 626 | `--needs-gate` | 0 | 7 条宏 FAIL，11 条 send FAIL |
| 未打补丁 626 | 无 | 1 | 同上，作为失败汇总 |
| 已打补丁 626 | 无 | 0 | `Result: PASS` |
| 已打补丁 626 | `--needs-gate` | 3 | `not needed` 两条 |
| 18.3.1 | 无 | 0 | `SKIP ... Result: PASS (skipped)` |
| 18.3.1 | `--needs-gate` | 3 | 从未定义宏，跳过 |
| `PlatformHave.h` 缺失 | 无 | 1 | `Error: ... not found` |
| 只改宏、不改 send | 无 | 1 | 11 条 send FAIL |

18.3.1 树整棵 `grep -rn HAVE_LIQUID_GLASS Source` 命中 0 行，所以该树必然跳过。

补丁本身的可应用性用工作流同一条命令核过：

```bash
cd /home/real186/project/ipad-pro-m2/.tmp626
git apply --check --unidiff-zero /path/to/patches/ios16-liquid-glass-deployment-gate.patch
# rc=0，四个文件全部 checking 通过
```

同一份补丁在 18.3.1 树上 `git apply --check` 失败（`PlatformHave.h:1768` 起就没有这段宏），走跳过分支。

## 8. 工作流里的注册

`.github/workflows/build-webkit.yml` 有五处：

1. **计划检测**（`:635` 的 flag 初始化，`:1032` 起的检测块）。`ref_needs_liquid_glass_gate` 先置 0；`WebKit/Source/WTF/wtf/PlatformHave.h` 存在时以 `--needs-gate` 跑检查脚本，退出码 0 置 1、3 保持 0、其它值打印 `::error::` 并 `exit 1`。flag 在 `:1109` 随其它 flag 一起回显。
2. **跳过分支**（`:1399`）。`git apply --check` 失败时进入 `case` 臂：flag 不为 1 打印 `<ref> has no HAVE_LIQUID_GLASS deployment-target test to add` 并跳过；flag 为 1 打印 `REQUIRED PATCH DOES NOT APPLY` 并 `exit 1`。
3. **应用后检查**（`:1554`）。补丁应用成功后，以 plain 模式重跑检查脚本；失败打印 `PATCH APPLIED BUT HAS NO EFFECT` 并 `exit 1`。这一步防的是「hunk 落了但没加门」：`--needs-gate` 的 0 无法排除这种形态。
4. **独立门禁步骤**（`:1873` 起的 `Check the Liquid Glass scroll-pocket API is behind a 26.0 deployment target`）。`if: success()`，不依赖 `apply_patch`，因为跳过补丁的那次运行最需要这个答案。
5. 检测块的四种形态都做过真实演练：未打补丁 626 → flag 1；已打补丁 626 → flag 0；18.3.1 → flag 0；无 `PlatformHave.h` → flag 0。

## 9. 没有执行的部分

- 补丁没有在真机 iOS 16.1 上跑过构建与启动，本文的设备证据只覆盖三个 selector 的运行时行为，不覆盖编译产物。
- 26.0 部署目标下的构建没有验证。该分支只影响宏是否为 1，`HAVE_LIQUID_GLASS` 为 1 时的代码路径与 626 树当前形态相同。
