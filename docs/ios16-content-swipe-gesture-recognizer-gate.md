# 626 树把 contentSwipeGestureRecognizer 编进 16.1 构建，iOS 26.0 之前必须关掉这个宏

本文说明 `HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER` 为什么在 iOS 26.0 之前的部署目标上必须取 0，`patches/ios16-content-swipe-gesture-recognizer-deployment-gate.patch` 改了什么，以及 `scripts/check-content-swipe-gesture-recognizer-gate.py` 如何验证。行号取自 `/home/real186/project/ipad-pro-m2/.tmp626`（下称 626 树，HEAD `2c78fb2b07`）与 `/home/real186/project/ipad-pro-m2/.tmp183/wk183`（下称 18.3.1 树，HEAD `1b670a0c03`）两棵未打补丁的检出。

## 1. 宏只有平台判定，两个发送点因此进入 16.1 构建

626 树 `Source/WTF/wtf/PlatformHave.h:1699-1706`：

```c
#if !defined(HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER) \
    && (PLATFORM(IOS) || PLATFORM(MACCATALYST) \
    || PLATFORM(VISION) \
    || PLATFORM(WATCHOS) \
    || PLATFORM(APPLETV))
#define HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER 1
#endif
```

五个平台一律为 1，没有任何 `__*_OS_VERSION_MIN_REQUIRED` 判定。`PLATFORM(IOS)` 由编译目标决定，与部署目标无关，所以在 `IPHONEOS_DEPLOYMENT_TARGET=16.1` 的构建里这个宏同样为 1。

被它控制的有两处声明与两个发送。`Source/WebKit/Platform/spi/ios/UIKitSPI.h:821-823` 在 `#if HAVE(CONTENT_SWIPE_GESTURE_RECOGNIZER)` 内声明 getter：

```objc
#if HAVE(CONTENT_SWIPE_GESTURE_RECOGNIZER)
@property (nonatomic, readonly) UIPanGestureRecognizer *contentSwipeGestureRecognizer;
#endif
```

`Source/WebKit/UIProcess/ios/ViewGestureControllerIOS.mm:86-89` 在同一个宏内发送两次：

```objc
#if HAVE(CONTENT_SWIPE_GESTURE_RECOGNIZER)
        [[_backTransitionController contentSwipeGestureRecognizer] setEnabled:NO];
        [[_forwardTransitionController contentSwipeGestureRecognizer] setEnabled:NO];
#endif
```

两条都在 `-[WKSwipeTransitionController initWithViewGestureController:gestureRecognizerView:]` 内，`self = [super init]` 之后、`return self` 之前。

## 2. 从设置 allowsBackForwardNavigationGestures 到这两条发送没有异常处理

`Source/WebKit/UIProcess/API/Cocoa/WKWebView.mm:1699-1722` 的 `-[WKWebView setAllowsBackForwardNavigationGestures:]` 在 `PLATFORM(IOS_FAMILY)` 分支里，当参数为真且尚未有手势控制器时执行：

```objc
    if (allowsBackForwardNavigationGestures && !_gestureController) {
        Ref gestureController = WebKit::ViewGestureController::create(*_page);
        _gestureController = gestureController.ptr();
        gestureController->installSwipeHandler(self, [self scrollView]);
```

`ViewGestureController::installSwipeHandler` 在 `ViewGestureControllerIOS.mm:196-200` 分配 `WKSwipeTransitionController`：

```cpp
void ViewGestureController::installSwipeHandler(UIView *gestureRecognizerView, UIView *swipingView)
{
    ASSERT(!m_swipeInteractiveTransitionDelegate);
    m_swipeInteractiveTransitionDelegate = adoptNS([[WKSwipeTransitionController alloc] initWithViewGestureController:this gestureRecognizerView:gestureRecognizerView]);
```

这条链上没有任何 `BEGIN_BLOCK_OBJC_EXCEPTIONS`。`setAllowsBackForwardNavigationGestures:` 是应用自己调用的公开 setter，返回值为真时同步进入上述分配，所以只要应用打开前进后退滑动，构造函数就会执行，两条发送也就执行。异常直接抛到应用调用栈上。

## 3. 设备读数：类存在，选择子不存在

2026-12-13 在 iPad14,4（Darwin 22.1.0，即 iOS 16.1）上用 `/var/jb/usr/bin/python3` 和 ctypes 对 `/usr/lib/libobjc.A.dylib` 测量，结果如下：

| 查询 | 参数 | 读数 |
| --- | --- | --- |
| `class_getInstanceMethod` | `_UINavigationInteractiveTransitionBase`，`contentSwipeGestureRecognizer` | 空 |
| `class_getInstanceMethod` | `_UINavigationInteractiveTransition`，`contentSwipeGestureRecognizer` | 空 |
| `respondsToSelector:` | `UIScrollView` 实例，`setBounces:`（正对照） | 真 |

第二行覆盖 `_UINavigationInteractiveTransitionBase` 唯一的子类，因为 626 树实际分配的就是基类，而运行期方法查找沿继承链进行。正对照在同一个 harness 里返回真，排除了测量脚本本身失效。

这里的读数形状决定了后果：类本身存在，缺的只是选择子。`[[_backTransitionController contentSwipeGestureRecognizer] setEnabled:NO]` 不是对 nil 发消息——外层方括号要先求值内层发送，内层接收者 `_backTransitionController` 非 nil，它不实现该选择子，于是在内层抛出 `doesNotRecognizeSelector:`，`setEnabled:` 永远不会被发送。十六进制的崩溃地址与栈在设备崩溃日志里，本文不转载。

## 4. SDK 数据库无法给这个选择子定版本

`WebKitLibraries/SDKDBs/iphoneos/` 下没有任何 sdkdb 记录 `contentSwipeGestureRecognizer`，`grep` 返回空。同一目录的 `UIKitCore.partial.sdkdb:8054` 与 `:28678` 用 `"introduced": "26"` 记录同一代 UIKit 的 `glassButtonConfiguration`，而 626 树 `PlatformHave.h:1769-1775` 的 `HAVE_LIQUID_GLASS` 已经用 `__MAC_OS_X_VERSION_MIN_REQUIRED >= 260000` 表达 macOS 侧的同一代版本号。版本号取 260000 的依据是这两处，不是对本选择子的直接记录。这一点在复核时应当被当成已知的信息缺口，不要当成读数。

## 5. AllowedSPI 不会因为关掉这个宏报未使用错误

`Source/WebKit/Configurations/AllowedSPI.toml:156-161` 登记了这个选择子：

```toml
[[equivalent-api]]
request = "rdar://157885997"
selectors = [
    { name = "contentSwipeGestureRecognizer", class = "_UINavigationInteractiveTransitionBase" },
]
requires = ["HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER"]
```

审计脚本对 `requires` 的处理链如下，全部在 `Tools/Scripts/libraries/webkitapipy/webkitapipy/sdkdb.py`：

1. `_add_allowlist`（`:381-439`）把 `requires` 的每一项按逆序写进 `condition_chain` 表，`!=` 与 `==` 分别对应带感叹号与否的写法，这里写入的是 `('HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER', '==', 1, ...)`。
2. `_materialize_active_conditions`（`:478-493`）用递归查询沿链求值，只有条件全部成立的条目才写进 `active_cond`。
3. `_query_allowed_imports`（`:520-539`）把 `allow.cond_id` 与 `active_cond.nextid` 连接，并保留 `HAVING allow_found > 0` 的行。

构建命令行没有传 `-DHAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER`，条件不成立，`active_cond` 没有这条记录，条目查不出来，也就不会进入 `audit()` 的未使用名单。同一机制的另一面是：如果发送点仍然被编译，`selref` 就会留在二进制里，`_query_missing_imports`（`:495-506`）会把它报成无法识别的选择子。所以这个修复必须让发送点不再编译，不能只是让审计条目失效。补丁关掉的是宏，`UIKitSPI.h` 的声明与 `ViewGestureControllerIOS.mm` 的两条发送在同一编辑里一起消失。

## 6. 补丁内容

`patches/ios16-content-swipe-gesture-recognizer-deployment-gate.patch` 只改 `Source/WTF/wtf/PlatformHave.h` 这一个块：保留 `!defined` 前置判定与五个平台分支，把 iOS 与 macCatalyst 两支合并后加 `__IPHONE_OS_VERSION_MIN_REQUIRED >= 260000`，其余三支保持 626 树的原文。合并写法与 `patches/ios16-platform-have-deployment-gates.patch`、`patches/ios16-avsamplebuffer-video-renderer-gate.patch` 里的同形块一致。

改动后的块：

```c
#if !defined(HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER) \
    && (((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 260000) \
    || PLATFORM(VISION) \
    || PLATFORM(WATCHOS) \
    || PLATFORM(APPLETV))
#define HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER 1
#endif
```

只给 iOS 家族这一支加版本判定，因为设备读数只覆盖 iOS，visionOS、watchOS 与 tvOS 的读数本文没有，按上游答案保留。这意味着本补丁不改变那三个平台上该宏的取值：它们在 626 树里本来就是 1，打补丁后仍是 1。

复核命令，`patch` 只做试运行，不写基线树：

```bash
cd /home/real186/project/ipad-pro-m2/.tmp626
patch -p1 --dry-run < /home/real186/project/ipad-pro-m2/WebKitPlayground/patches/ios16-content-swipe-gesture-recognizer-deployment-gate.patch
# checking file Source/WTF/wtf/PlatformHave.h
# 退出码 0
```

同一命令在 18.3.1 树上是 `Hunk #1 FAILED at 1696` 与退出码 1，因为该树没有这个块。这正是工作流允许跳过补丁的情形，`--needs-gate` 在该树上也返回 3。

## 7. 检查脚本的六种状态

`scripts/check-content-swipe-gesture-recognizer-gate.py` 用真实 clang 预处理宏块，`-D` 只提供 `PlatformLegacy.h` 在该平台上本来就会定义的那些宏。它有两种模式：普通模式打印宏值并与预期逐条比对；`--needs-gate` 模式回答未打补丁的树是否需要补丁，退出码 0 表示需要，1 表示读不出来（包括表头定义了宏而列出的调用文件不存在），3 表示不需要。

| 状态 | 命令参数 | 退出码 |
| --- | --- | --- |
| 未打补丁的 626 树，普通模式 | `--platform-have .tmp626/Source/WTF/wtf/PlatformHave.h --source-root .tmp626/Source` | 1，六条 `FAIL` |
| 未打补丁的 626 树，判定模式 | 同上加 `--needs-gate` | 0，六条 `needed` |
| 打过补丁的 626 树，普通模式 | 同上，头文件换成打过补丁的副本 | 0，十三条 `ok` |
| 18.3.1 树，普通模式 | `--platform-have .tmp183/wk183/Source/WTF/wtf/PlatformHave.h --source-root .tmp183/wk183/Source` | 0，`SKIP` |
| 18.3.1 树，判定模式 | 同上加 `--needs-gate` | 3，`not needed` |
| 头文件缺失 | `--platform-have /nonexistent/PlatformHave.h` | 1，`not found` |

第三行里 `--source-root` 指向未打补丁的 626 树：该树的两个发送点本来就写在 `#if HAVE(CONTENT_SWIPE_GESTURE_RECOGNIZER)` 内，扫描因此通过，所以这一行真正验证的只有头文件的取值。补丁也只改头文件，发送点由宏关掉后自然不再编译。工作流的 `PATCH APPLIED BUT HAS NO EFFECT` 分支读的是补丁之后的整棵树，两项事实都在那里重新核对。

预期值与版本判定的对应关系如下，十三条覆盖五种平台与六个版本：

| 平台 | 16.1 | 17.0 | 18.4 | 25.0 | 26.0 | 26.4 |
| --- | --- | --- | --- | --- | --- | --- |
| iOS | 0 | 0 | 0 | 0 | 1 | 1 |
| macCatalyst | 0 | — | — | 0 | 1 | — |
| visionOS | — | — | — | 1 | — | — |
| watchOS | — | — | — | 1 | — | — |
| tvOS | — | — | — | 1 | — | — |
| macOS | — | — | — | — | 0 | — |

macOS 一行恒为 0，因为该宏的分支里没有 `PLATFORM(MAC)`，这与 626 树原文一致，加进来是为了钉住补丁没有把它误加进去。26.4 一行钉住补丁没有把判定写成"恰好等于 26.0"。

`--source-root` 的扫描按行跟踪预处理分支栈，只统计 `contentSwipeGestureRecognizer` 落在 `HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER` 分支之外的行。分支是否构成保护要看极性：`#if HAVE(...)`、`#ifdef HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER` 与同形 `#elif` 算保护；`#if !HAVE(...)`、`#if !defined(...)`、`#ifndef ...` 与同形 `#elif` 只在宏关闭时成立，不算保护；`#else` 单独不算保护，只有它外层还压着一个正极性分支时才算。用一个刻意去掉 `#if` 的合成文件验证过：它报出 `ViewGestureControllerIOS.mm:6` 与 `:7` 两条，普通模式退出 1，判定模式退出 0。把同样的两行放进 `#if !HAVE(CONTENT_SWIPE_GESTURE_RECOGNIZER)`，修复前的脚本打印 `ok   every send sits behind HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER` 并退出 0，修复后报 `ViewGestureControllerIOS.mm:2` 并退出 1。

扫描按路径读取 `ViewGestureControllerIOS.mm`，文件读不到时里面的发送点就离开了覆盖范围。表头定义 `HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER` 而文件缺失时，普通模式打印 `FAIL WebKit/UIProcess/ios/ViewGestureControllerIOS.mm: not found under <root>, so its content-swipe send is not checked` 并退出 1；`--needs-gate` 打印 `cannot tell` 并退出 1。表头不定义这个宏时（18.3.1 形态），文件缺失只打印一条点名 note，退出码保持 `SKIP` 与 `Result: PASS (skipped)`。一个调用文件都没读到时，脚本不打印 `ok   every send sits behind HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER`，改说 `FAIL no listed caller file exists under <root>`。`--needs-gate` 在部分文件缺失时打印 `not needed: only N of the M listed caller files were read under <root>`。两棵实测树都带着这个文件，所以读数不变：`.tmp626` 普通模式 6 条 FAIL、退出 1，判定模式 6 条 `needed`、退出 0；`.tmp183/wk183` 普通模式 `SKIP`、退出 0，判定模式退出 3。这些答案在 `scripts/test-check-content-swipe-gesture-recognizer-gate.py` 里各有一棵临时树。

## 8. 工作流接入点

`.github/workflows/build-webkit.yml` 在四个位置接入，与已合并的 `ios16-spi-audit-legacy-allowlist-split` 相同：

1. `Apply worktree patch` 上方的决策步骤里，用 `--needs-gate` 算出 `ref_needs_content_swipe_gesture_recognizer_gate`，并打印一行到运行日志。
2. `Apply worktree patch` 的 `case` 里新增该补丁 `ios16-content-swipe-gesture-recognizer-deployment-gate.patch)` 的分支：需要补丁却打不上时报 `REQUIRED PATCH DOES NOT APPLY`，不需要时报跳过原因。
3. 同一个循环里，补丁成功应用后立刻跑一次普通模式，失败报 `PATCH APPLIED BUT HAS NO EFFECT`。
4. 独立的 `Check HAVE_CONTENT_SWIPE_GESTURE_RECOGNIZER is off below iOS 26.0` 步骤，条件为 `success()`，不随 `apply_patch` 跳过，所以在 `apply_patch=false` 的运行里仍然回答这个问题。

在真实基线上核对过判定模式的两个分支：626 树退出 0，18.3.1 树退出 3。
