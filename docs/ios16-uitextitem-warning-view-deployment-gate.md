# 626 树在 16.1 部署目标上编译两个 iOS 17.0 的 UITextItem 代理方法，必须用预处理判定把它们关掉

本文说明 `Source/WebKit/UIProcess/Cocoa/_WKWarningView.mm` 里那两个 `UITextItem` 代理方法为什么在 iOS 17.0 之前的部署目标上必须移出编译，`patches/ios16-uitextitem-warning-view-deployment-gate.patch` 改了什么，以及 `scripts/check-uitextitem-warning-view-gate.py` 如何验证。行号取自 `/home/real186/project/ipad-pro-m2/.tmp626`（下称 626 树，HEAD `2c78fb2b07`）与 `/home/real186/project/ipad-pro-m2/.tmp183/wk183`（下称 18.3.1 树，HEAD `1b670a0c03`）两棵未打补丁的检出。

## 1. 四个错误落在声明上，不在消息发送上

CI 运行 49726369746（head `2972bce`）走到 `Build` 步骤后停止，诊断日志里四条错误全部来自 `_WKWarningView.mm`：

| 位置 | 报错 |
| --- | --- |
| `:526:73` | `error: 'UITextItem' is only available on iOS 17.0 or newer` |
| `:528:33` | `error: 'UITextItemContentTypeLink' is only available on iOS 17.0 or newer` |
| `:534:4` | `error: 'UITextItemMenuConfiguration' is only available on iOS 17.0 or newer` |
| `:534:96` | `error: 'UITextItem' is only available on iOS 17.0 or newer` |

对应源码是移动端那一支的两个代理方法：

```objc
// _WKWarningView.mm:526
- (UIAction *)textView:(UITextView *)textView primaryActionForTextItem:(UITextItem *)textItem defaultAction:(UIAction *)defaultAction
{
    if (textItem.contentType == UITextItemContentTypeLink)   // :528
        [self clickedOnLink:textItem.link];
    return nil;
}

#if !PLATFORM(WATCHOS)                                       // :533
// _WKWarningView.mm:534
- (UITextItemMenuConfiguration *)textView:(UITextView *)textView menuConfigurationForTextItem:(UITextItem *)textItem defaultMenu:(UIMenu *)defaultMenu
{
    return nil;
}
#endif                                                       // :540
```

三个名字都带 iOS 17.0 的引入标记：`UITextItem` 与 `UITextItemMenuConfiguration` 在 `WebKitLibraries/SDKDBs/iphoneos/UIKitCore.partial.sdkdb` 里都是 `"introduced": "17"`，`UITextItemContentTypeLink` 是同一文件里 17.0 引入的顶层枚举 `UITextItemContentType` 的一个常量，`:528` 用的就是这个名字。两个方法的参数与返回类型都写着这些名字，声明本身没有 `API_AVAILABLE` 标注，上游也没有。

这一点决定了修法。`ios16-uikit-scrollbar-color-spi-deployment-gate.patch` 那类问题报在消息发送上，加一个 `respondsToSelector:` 就够了；这里的错误在类型引用上，运行期判定无法让 clang 停止报错，只能是预处理判定。

## 2. 只加判定会留下一条走不通的链接

`UITextViewDelegate` 的两个方法都是可选的，把方法移出编译后协议一致性仍然成立。问题在于它们不是这条分支上唯一的链接路径之外的东西，而是唯一一条：626 树里 `grep shouldInteractWith` 没有任何命中，移动端这一支的代理方法只有这两个加 `didMoveToWindow`。两个方法都不在了，就没有任何代码调用 `-clickedOnLink:`（`:569`）。

`-clickedOnLink:` 是安全浏览警告里那两个哨兵链接的唯一处理入口：

- `:574` 把 `WebKit::BrowsingWarning::visitUnsafeWebsiteSentinel()` 解析为 `ContinueUnsafeLoad::Yes`。
- `:577` 对 `WebKit::BrowsingWarning::confirmMalwareSentinel()` 做同样的解析。

这两个哨兵只在 `Source/WebKit/UIProcess/Cocoa/BrowsingWarningCocoa.mm` 的两处被挂到链接上：`:176` 挂 `visitUnsafeWebsiteSentinel()`，`:188` 挂 `confirmMalwareSentinel()` 或 `visitUnsafeWebsiteSentinel()`。而 `HAVE_SAFE_BROWSING` 在 `Source/WTF/wtf/PlatformHave.h:480-482` 只有平台名，没有部署目标条件：

```c
#if PLATFORM(MAC) || PLATFORM(IOS) || PLATFORM(WATCHOS) || PLATFORM(MACCATALYST) || PLATFORM(VISION)
#define HAVE_SAFE_BROWSING 1
#endif
```

同一段下面 `:484-486` 起的版本判定管的是另一个宏 `HAVE_SAFARI_SAFE_BROWSING_NAMESPACED_LISTS`，与警告界面无关。所以在 16.1 构建里警告照常显示、链接照常可点，只是点下去之后没有代理接手：`UITextView` 会按自己的默认行为去打开那个哨兵 URL，而它不是一个可访问的地址，用户就被卡在警告页上，既不能继续也不能通过这条链接离开。

18.3.1 树用另一种写法解决了同一个问题。那个文件没有 `primaryActionForTextItem:` 与 `menuConfigurationForTextItem:`（`grep` 命中数为 0），链接走的是已经废弃的代理：

```objc
// 18.3.1 树 _WKWarningView.mm:529-535
- (BOOL)textView:(UITextView *)textView shouldInteractWithURL:(NSURL *)URL inRange:(NSRange)characterRange interaction:(UITextItemInteraction)interaction
{
    [self clickedOnLink:URL];
    return NO;
}
```

626 树把这套方法换成 iOS 17 的两个新代理时，丢掉了 16.1 可用的那条。所以补丁不能只是关闭，还要在关闭的那一支里把它装回去。`UITextItemInteraction` 是 iOS 10 就有的类型（SDK 数据库记录 `"introduced": "10"`，同一个方法也是 `"10"`），在 16.1 上合法，不需要新的 import：`_WKWarningView.h:36` 已经有 `#import <UIKit/UIKit.h>`。

## 3. 判定按平台分写，不用裸版本比较

补丁把两个方法一起包进下面这层判定，`#else` 一支放回 18.3.1 的方法体：

```objc
#if PLATFORM(WATCHOS) || PLATFORM(APPLETV) || PLATFORM(VISION) \
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000)
```

写成这样而不是 `#if __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000`，是因为后一种写法会让 watchOS、tvOS、visionOS 一起走 `#else`。这三个平台的 SDK 不是本次构建降低到的那个 16.1，它们今天能编译这两个方法，也就应当继续编译。把三个平台名写进条件的前三支，它们保持上游行为；版本判定只落在 iOS 与 macCatalyst 上。

判定包住了内层的 `#if !PLATFORM(WATCHOS)`，所以 watchOS 仍然通过自己那一层丢掉菜单方法，与 626 树原本的写法一致。

判定用预处理测量过，`clang -E -P -x c` 直接展开条件：`__IPHONE_OS_VERSION_MIN_REQUIRED=160100` 得 0，`170000` 得 1，macCatalyst 在 160100 下得 0。

这里没有新增 `PlatformHave.h` 宏。三个名字的全部引用都在这两个方法体内，错误也都在声明处，一个局部的预处理判定比新增一个跨文件的 `HAVE_*` 宏更窄，也不用处理「宏在别处被引用」的情况。

## 4. 补丁内容与两棵树上的读数

`patches/ios16-uitextitem-warning-view-deployment-gate.patch` 是两个 hunk：第一个在 `primaryActionForTextItem:` 的签名前加上面那段判定与一段说明注释，第二个在关闭 `#if !PLATFORM(WATCHOS)` 的那个 `#endif` 之后补上 `#else`、四行 `ALLOW_DEPRECATED_*` 包裹、18.3.1 的方法体与收尾的 `#endif`。

`ALLOW_DEPRECATED_IMPLEMENTATIONS_BEGIN` 定义在 `Source/WTF/wtf/Compiler.h:537`，展开为 `IGNORE_WARNINGS_BEGIN("deprecated-implementations")`；它和 `ALLOW_DEPRECATED_DECLARATIONS_*` 一起把那对已废弃的方法包住，否则 17.0 以上的构建会拿废弃警告当错误。

`#else` 一段的方法体与 18.3.1 树 `:529-535` 逐字相同，只有位置不同。

复核命令，`git apply` 只做试运行：

```bash
cd /home/real186/project/ipad-pro-m2/.tmp626
git apply --check --unidiff-zero /home/real186/project/ipad-pro-m2/WebKitPlayground/patches/ios16-uitextitem-warning-view-deployment-gate.patch
# 退出码 0，再 `git apply` 可落盘
```

同一命令在 18.3.1 树上是 `error: patch failed: Source/WebKit/UIProcess/Cocoa/_WKWarningView.mm:523` 与退出码 1，因为那个文件里没有这两个方法，`#else` 的落点也不存在。这正是工作流允许跳过补丁的情形。

没被测到的部分必须写明：

- 打上补丁后没有跑过任何构建。本机没有 Xcode，四个错误是否消失要等 CI 用打过补丁的树构建才能确认。
- `#else` 一支在 16.1 上确实编译、并确实把链接交回 `-clickedOnLink:`，由预处理与源码阅读确认，没有用编译器验证。
- 18.3.1 的方法体在 16.1 设备上的实际行为没有新的测量；本文只主张它与 18.3.1 树逐字相同。

## 5. 检查脚本的三种树形态与七种配置

`scripts/check-uitextitem-warning-view-gate.py` 只接受一个 `--source` 参数，指向 `_WKWarningView.mm`。它先按注释剔除后的代码判断树的形态：出现两个 `UITextItem` 方法之一且有 `shouldInteractWithURL:` 是 `patched`；有方法没有回退是 `unpatched`；两者都没有是 `absent`（18.3.1 树）。判定不只看选择器名：clang 报的是声明里的参数与返回类型，所以三个 iOS 17.0 名字只要出现而两个选择器都不在，也算 `unpatched`——那种树被改写了方法名，四个错误一个不少，不能读成 `absent` 而跳过。

`patched` 形态下，脚本把整个文件的预处理结构重放给 clang：每行代码换成一个编号标记，每行指令原样保留，所以只有条件由 `-D` 决定，嵌套关系仍是文件的真实嵌套。七种配置各跑一次，然后断言五件事：

| 配置 | `__IPHONE_OS_VERSION_MIN_REQUIRED` | 期望编译出的代理 |
| --- | --- | --- |
| iOS 16.1 | 160100 | `shouldInteractWithURL:` |
| iOS 17.0 | 170000 | 两个 `UITextItem` 方法 |
| macCatalyst 16.1 | 160100 | `shouldInteractWithURL:` |
| macCatalyst 17.0 | 170000 | 两个 `UITextItem` 方法 |
| watchOS 9.0 | 90000 | `primaryActionForTextItem:`（菜单方法走内层判定丢掉） |
| tvOS 16.1 | 90000 | 两个 `UITextItem` 方法 |
| visionOS | 未定义 | 两个 `UITextItem` 方法 |

五条断言：

- 16.1 与 macCatalyst 16.1 的预处理结果里不能出现任何 `UITextItem`、`UITextItemContentTypeLink`、`UITextItemMenuConfiguration`。三个名字按标识符边界匹配，因为 `UITextItemInteraction` 以 `UITextItem` 开头却是 iOS 10 的类型，裸子串匹配会把它算成越界使用，而它正是回退方法的参数类型。
- 17.0 与 macCatalyst 17.0 必须编译出两个方法，否则说明判定不是在选择分支，而是删掉了上游仍在用的代码。
- `shouldInteractWithURL:` 在 16.1 必须可达、在 17.0 必须不可达，两支互斥。
- watchOS、tvOS、visionOS 必须编译出 `primaryActionForTextItem:`，其中 tvOS 与 visionOS 还要编译出菜单方法。这一条是专门防裸版本判定的：那种写法在 iOS 与 macCatalyst 上全部正确，只在三个非 iOS 平台上把方法编译掉，若不单独断言就测不出来。watchOS 的菜单方法不在此列，原因见下一段。
- `-clickedOnLink:` 不能位于任何条件内，因为两支都调用它。

`watchOS` 的菜单方法单独豁免：626 树自己的 `#if !PLATFORM(WATCHOS)` 就会把它丢掉，所以它在那里缺失不是回归。

三种形态与两种模式的读数：

| 树与参数 | 退出码 | 结论 |
| --- | --- | --- |
| 626 树打过补丁，普通模式 | 0 | 七行配置注记，`Result: PASS` |
| 626 树未打补丁，普通模式 | 1 | 七条 `FAIL`，指名 `:526`、`:528`、`:534` 与缺失的回退方法 |
| 626 树未打补丁，判定模式 | 0 | `needed:`，说明有方法无回退 |
| 626 树打过补丁，判定模式 | 3 | `not needed:` |
| 18.3.1 树，普通模式 | 0 | `SKIP` 与 `Result: PASS (skipped)` |
| 18.3.1 树，判定模式 | 3 | `not needed:`，说明没有这个方法 |

`--needs-gate` 的三种退出码分开是有意的：0 是需要补丁，3 是不需要，其余是读不出来。把 3 与 1 合并会让一个解析失败被预检读成合法跳过，白跑几小时构建再在编译处停下。

`scripts/test-check-uitextitem-warning-view-gate.py` 用自己写的夹具钉住上述答案，共 23 条用例，不读任何 WebKit 检出。除上面六种读数外还钉住五种错误写法：只加判定不留回退、回退方法写在判定外导致 17.0 两支同时编译、裸版本判定、`-clickedOnLink:` 被条件包住、两个选择器被改名而三个 iOS 17.0 名字仍在；以及源文件缺失时普通模式与判定模式都退出 1。最后那一形态在一条用例里同时要求普通模式退出 1 且判定模式退出 0，因为任一种读成「无事可做」都会把树送去构建并撞上同样四个错误。用例自己会核对夹具的第 13、15、20 行各自只出现一个 iOS 17.0 类型，所以逐行核对同时就是逐名字核对；菜单方法的参数被改写成 `id` 正是为了让第 20 行只剩返回类型这一个名字，少了这次改写用例会直接报出第 20 行带两个名字。普通模式那份输出里，iOS 16.1 与 macCatalyst 16.1 两种配置各自都要把这三行报出一次；判定模式的输出只核对 `needed:`。夹具是自造的，这三行只在夹具里有意义，钉住的是逐处枚举而不是真实文件的行号。

## 6. 判定没有改动的部分

`HAVE_SAFE_BROWSING` 不进本次修改。它在 16.1 上为 1 是正确的：警告界面本身要显示，缺的是代理，不是警告。收紧这个宏会让整个警告消失，方向相反。

`Source/WebKit/UIProcess/Cocoa/BrowsingWarningCocoa.mm:176` 与 `:188` 也不动。两处只是把哨兵挂到链接上，不引用 iOS 17 的名字。

macOS 那一支（`:507` 的 `#if PLATFORM(MAC)`）不在这两个方法的范围内。它用的 `clickedOnLink:atIndex:` 是 `NSTextView` 的代理，与 `UITextItem` 无关。

## 7. 工作流里的注册

`.github/workflows/build-webkit.yml` 按已合并的 `ios16-material-hosting-deployment-gate` 的形状接入，下表按位置列出每个注册的构造：

| 位置 | 构造 |
| --- | --- |
| 每 ref 的标志默认值 | `ref_needs_uitextitem_warning_view_gate=0` |
| 决策步骤的预检 | `python3 scripts/check-uitextitem-warning-view-gate.py --needs-gate` |
| 预检的读不出分支 | `::error::check-uitextitem-warning-view-gate.py cannot read or preprocess` |
| 回显 | `the UITextItem warning view gate patch is required in ${WEBKIT_REF}:` |
| `case` 的补丁分支 | `ios16-uitextitem-warning-view-deployment-gate.patch)` |
| 该分支的跳过原因 | `has no unguarded UITextItem delegate method to gate` |
| 应用成功后的复检 | `basename "$p")" = ios16-uitextitem-warning-view-deployment-gate.patch` |
| 复检的调用 | `if ! python3 scripts/check-uitextitem-warning-view-gate.py` |
| 独立 gate 步骤 | 步骤标题 `Check the two UITextItem delegate methods are compiled out below iOS 17.0` |

预检的退出码按上一节的三分法解释：0 记 `ref_needs_uitextitem_warning_view_gate=1`，3 视为该 ref 不需要补丁，其余退出码打 `::error::` 并终止本次运行。

这个预检没有像相邻几个那样包在 `if [ -f ... ]` 里。原因是本检查器只需要那一个 `.mm` 文件，文件不存在时它自己打印 `FAIL` 并退出 1；外层再套一层文件判断，会把「文件不存在」变成静默的跳过，而那个状态下的答案应当终止运行。

复检与预检是两道不同的保险。`--needs-gate` 在前，决定是否应用；普通模式在后，验证已应用的树确实变了样。一个文件被改写而方法没动时，前者可能读成「已经没有未加判定的方法」并把标志留在 0，后者才会在补丁真的打上时报 `PATCH APPLIED BUT HAS NO EFFECT`。

独立步骤的条件是 `success()`，不随 `apply_patch` 跳过，所以 `apply_patch=false` 的运行里它仍然回答同一个问题。18.3.1 树没有这两个方法，checker 在那里打印 `SKIP` 并以 0 退出。

`PATCH APPLIED BUT HAS NO EFFECT` 这个字符串没有被清单登记。它每个 gate 各出现一次，模式无法定位到本篇这一处，所以 `scripts/check-workflow-anchors.py` 登记的是上表那九项，跳过原因与 `case` 分支各占一行、各登记一条。
