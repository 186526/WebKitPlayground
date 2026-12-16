# 626 树把 WKMaterialHostingSupport.swift 编进 16.1 构建，iOS 26.0 之前必须关掉这个宏

本文说明 `HAVE_MATERIAL_HOSTING` 为什么在 iOS 26.0 之前的部署目标上必须取 0，`patches/ios16-material-hosting-deployment-gate.patch` 改了什么，以及 `scripts/check-material-hosting-gate.py` 如何验证。行号取自 `/home/real186/project/ipad-pro-m2/.tmp626`（下称 626 树，HEAD `2c78fb2b07`）与 `/home/real186/project/ipad-pro-m2/.tmp183/wk183`（下称 18.3.1 树，HEAD `1b670a0c03`）两棵未打补丁的检出。

## 1. 宏只有平台判定，八个 API 站点因此进入 16.1 构建

626 树 `Source/WTF/wtf/PlatformHave.h:1730-1734`：

```c
#if !defined(HAVE_MATERIAL_HOSTING) \
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 160000) \
    || PLATFORM(IOS) || PLATFORM(MACCATALYST))
#define HAVE_MATERIAL_HOSTING 1
#endif
```

macOS 一支带 16.0 判定，iOS 与 macCatalyst 两支只有平台名。`PLATFORM(IOS)` 由编译目标决定，与部署目标无关，所以在 `IPHONEOS_DEPLOYMENT_TARGET=16.1` 的构建里这个宏同样为 1。

被它控制的整个文件是 `Source/WebKit/Platform/cocoa/WKMaterialHostingSupport.swift`。该文件正文只有一层 `#if HAVE_MATERIAL_HOSTING`（`:24`），`#endif` 在文件末尾，内部没有任何 `@available` 标注或可用性判断。它点名的 API 分三类，共八个站点：

| 行 | 站点 | 最低版本 |
| --- | --- | --- |
| `:99` | `return ._glass(.regular)` | iOS 26.0 |
| `:101` | `return ._glass(.clear)` | iOS 26.0 |
| `:103` | `return ._glass(.regular.forceSubdued())` | iOS 26.0 |
| `:105` | `return ._glass(.regular.adaptive(false))` | iOS 26.0 |
| `:107` | `return ._glass(.avplayer.forceSubdued())` | iOS 26.0 |
| `:138` | `AnyView(view.materialEffect(effect, in: .rect(cornerRadius: cornerRadius)))` | iOS 26.0 |
| `:184` | `let hostingLayer = CAHostingLayer(rootView: ...)` | iOS 18.0 |
| `:197` | `guard let hostingLayer = layer as? CAHostingLayer<...> else` | iOS 18.0 |

前五个都在 `MaterialHostingView<P>.resolvedMaterialEffect(for:)` 的 `switch` 里（`:95-111`），把宿主材质类型映射到 SwiftUI 的 `Material`。`:138` 在 `var body: some View` 里（`:134`）。`:184` 与 `:197` 在 `class func hostingLayer()` 与 `class func updateHostingLayer(_:materialEffectType:colorScheme:cornerRadius:)` 里（`:181-200`）。

## 2. 阈值是 26.0，不是 18.0

最严格的 API 决定阈值。`CAHostingLayer` 只要 iOS 18.0，而 `_glass` 与 `materialEffect(_:in:)` 要 iOS 26.0。把宏写成 `__IPHONE_OS_VERSION_MIN_REQUIRED >= 180000` 会让 18.4 的构建仍然为 1，那六个 iOS 26.0 站点照旧报错。所以判定取 260000，一个门覆盖三类 API。

这条方向由检查脚本的用例表钉住：`iOS 18.4` 一行要求宏为 0。`scripts/test-check-material-hosting-gate.py` 里的 `WEAKER` 夹具就是这个块写成 180000 的形状，两条用例钉住它的答案：`a 180000 gate passes iOS 16.1`（`:287-289`）要求退出码 1、输出含 `FAIL iOS 18.4: HAVE_MATERIAL_HOSTING is 1, expected 0` 且不含 `FAIL iOS 16.1`；`a 180000 gate needs the patch`（`:290`）要求 `--needs-gate` 报 `needed: iOS 18.4`。两条合起来说明 18.0 能过 16.1、只在 18.4 被拦下，所以这一版的门取 26.0 而不是 18.0。

## 3. 关掉宏之后没有任何悬空引用

宏关闭时 Swift 文件整体不编译，因此不能有任何别处再引用它提供的符号。检查脚本逐个文件核对这一点，`GUARDED_SITES` 里列的七个文件都必须位于同一个宏内：

| 文件 | 被宏包住的部分 |
| --- | --- |
| `Source/WebKit/Platform/cocoa/WKMaterialHostingSupport.swift` | 整个文件，`:24` 起 |
| `Source/WebKit/Platform/cocoa/WKMaterialHostingSupport.h` | 整个 `@interface`，`:31-73` |
| `Source/WebKit/Shared/RemoteLayerTree/RemoteLayerTreePropertyApplier.mm` | `:67` 的 import，`:346-368` 的托管材质分支，`:651`、`:675`、`:727` 的三处使用 |
| `Source/WebKit/UIProcess/RemoteLayerTree/RemoteLayerTreeHost.mm` | `:52` 的 import 与 `:482-489` 的建层 |
| `Source/WebKit/UIProcess/RemoteLayerTree/ios/RemoteLayerTreeHostIOS.mm` | `:54` 的 import 与 `:89-96` 的建层 |
| `Source/WebKit/UIProcess/RemoteLayerTree/ios/RemoteLayerTreeViews.h` | `:30` 的 import 与 `:74-83` 的声明 |
| `Source/WebKit/UIProcess/RemoteLayerTree/ios/RemoteLayerTreeViews.mm` | `:397-435` 的建托管视图与更新 |

七个文件全部在宏内，宏取 0 时它们一起消失，链接期没有只声明未定义的符号。

枚举一侧同样是宏控的。`Source/WebCore/platform/cocoa/AppleVisualEffect.h:46-52` 把五个 `Glass*Material` 枚举值包在 `#if HAVE(MATERIAL_HOSTING)` 里，`AppleVisualEffect.cpp:44-50`、`:67-75`、`:120-133`、`StyleKeyword+Mappings.h:1747-1757`、`:1795-1805` 与 `RemoteLayerTreePropertyApplier.mm:173-179` 的对应 `case` 也都在这层宏内。所以宏取 0 时枚举成员与 `case` 一起消失，不存在枚举值还在、`case` 缺失的 `-Wswitch` 告警。这一点与「枚举值无条件定义、`case` 在宏内」的形态不同，后者才会告警。

## 4. 运行 49618991221 的读数与本文的边界

CI 运行 49618991221（head `38c8d61`）走到 `Build` 步骤，2 小时 05 分钟后以退出码 65 结束。完整诊断日志 `build.log` 里十六行错误全部来自 `Source/WebKit/Platform/cocoa/WKMaterialHostingSupport.swift`，八个站点各打印两遍：

| 行 | 报错 |
| --- | --- |
| `:99`、`:101`、`:103`、`:105`、`:107` | `error: '_glass' is only available in iOS 26.0 or newer` |
| `:138` | `error: 'materialEffect(_:in:)' is only available in iOS 26.0 or newer` |
| `:184`、`:197` | `error: 'CAHostingLayer' is only available in iOS 18.0 or newer` |

这些是编译期错误，不是运行期崩溃，所以本条修复只要让八个站点不再进入 16.1 编译即可，不需要设备上的 `respondsToSelector:` 读数。本文没有新的设备测量，也没有把任何厂商版本号写成读数。

没被测到的部分必须写明：

- 打上补丁后没有跑过任何构建。本机没有 Xcode 与 swiftc，八个错误是否消失要等 CI 用打过补丁的树构建才能确认。
- 宏取 0 时七个文件一起消失这件事由预处理器与源码阅读确认，没有用编译器验证过链接结果。
- 26.0 这个版本号来自 `_glass` 与 `materialEffect(_:in:)` 的报错原文，那两行报错本身就是证据；`CAHostingLayer` 的 18.0 同理。本文没有用 SDK 数据库或设备测量另行核对这两个数字。

## 5. 补丁内容

`patches/ios16-material-hosting-deployment-gate.patch` 只改 `Source/WTF/wtf/PlatformHave.h` 这一个块：把 iOS 与 macCatalyst 合并成一支并加 `__IPHONE_OS_VERSION_MIN_REQUIRED >= 260000`，macOS 一支保持 626 树原文，`!defined` 前置判定保留。合并写法与 `patches/ios16-content-swipe-gesture-recognizer-deployment-gate.patch` 一致。

改动后的块：

```c
#if !defined(HAVE_MATERIAL_HOSTING) \
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 160000) \
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 260000))
#define HAVE_MATERIAL_HOSTING 1
#endif
```

补丁头部那段注释记录四项事实：三类 API 各自的版本号与行号、为什么取 26.0 而不是 18.0、文件本身没有 `@available`、以及 Objective-C 面与两个调用方本来就在同一个宏内。注释里没有厂商问题单编号，也没有任何设备测量的说法。

复核命令，`git apply` 只做试运行，不写基线树：

```bash
cd /home/real186/project/ipad-pro-m2/.tmp626
git apply --check --unidiff-zero /home/real186/project/ipad-pro-m2/WebKitPlayground/patches/ios16-material-hosting-deployment-gate.patch
# 退出码 0
```

同一命令在 18.3.1 树上是 `error: patch failed: Source/WTF/wtf/PlatformHave.h:1727` 与退出码 1，因为该树的 `PlatformHave.h` 里没有 `HAVE_MATERIAL_HOSTING` 这段（`grep -c` 为 0），也没有 `WKMaterialHostingSupport.swift`。这正是工作流允许跳过补丁的情形。

## 6. 检查脚本的三种答案与十四行用例表

`scripts/check-material-hosting-gate.py` 用真实 clang 预处理宏块，`-D` 只提供 `PlatformLegacy.h` 在该平台上本来就会定义的那些宏。它有两种模式：普通模式打印宏值并与预期逐条比对，同时按行跟踪预处理分支栈，要求七个站点文件里的目标符号都落在正极性的 `HAVE_MATERIAL_HOSTING` 分支内；`--needs-gate` 模式回答未打补丁的树是否需要补丁，退出码 0 表示需要，1 表示读不出来，3 表示不需要。

在两棵真实树上的读数：

| 树与参数 | 退出码 | 输出 |
| --- | --- | --- |
| 626 树，普通模式 | 1 | 六条 `FAIL`，都是 iOS 家族 `PLATFORM_ONLY` 形态下的 1；站点扫描 `ok` |
| 626 树，判定模式 | 0 | 六条 `needed` |
| 打过补丁的头文件，普通模式 | 0 | 十四条 `ok` 加 `ok every site sits behind HAVE_MATERIAL_HOSTING` |
| 打过补丁的头文件，判定模式 | 3 | `not needed` |
| 18.3.1 树，普通模式 | 0 | `SKIP` |
| 18.3.1 树，判定模式 | 3 | `not needed`，并说明七个站点文件只读到五个 |

未打补丁的 626 树在普通模式下退出 1 而站点扫描通过，这个组合本身是读数：宏开着，站点也都在宏内，所以补丁只需改头文件。

用例表十四条，覆盖四种平台与六个版本：

| 平台 | 16.1 | 17.0 | 18.4 | 25.0 | 26.0 | 26.4 |
| --- | --- | --- | --- | --- | --- | --- |
| iOS | 0 | 0 | 0 | 0 | 1 | 1 |
| macCatalyst | 0 | — | — | 0 | 1 | — |
| macOS | 15：0 | 16：1 | — | — | — | — |
| visionOS、watchOS、tvOS | — | — | — | 0 | — | — |

macOS 一行 15 取 0、16 取 1，钉住补丁没有动上游给 macOS 的 16.0 判定。visionOS、watchOS、tvOS 在 626 树的这一块里本来就没有分支，补丁也没有加，所以三行恒为 0；这与 `ios16-content-swipe-gesture-recognizer-deployment-gate.patch` 改的那一块不同，那一块原本就有这三支。`26.4` 一行钉住判定没有写成「恰好等于 26.0」。

`--source-root` 的扫描只认正极性分支：`#if HAVE(MATERIAL_HOSTING)`、`#if HAVE_MATERIAL_HOSTING` 与同形 `#elif` 算保护；`#if !HAVE(...)`、`#if !defined(...)`、`#ifndef ...` 只在宏关闭时成立，不算保护；`#else` 单独不算保护。此外 `SWIFT_ANCHOR` 要求 Swift 文件里有一行独立的 `#if HAVE_MATERIAL_HOSTING`，因为整个文件只有这一层包住正文：把这一行删掉而正文不动时，普通模式报 `no #if HAVE_MATERIAL_HOSTING opening the file`，而不是逐个列出正文里的站点。

## 7. 工作流里的注册

`.github/workflows/build-webkit.yml` 按已合并的 `ios16-content-swipe-gesture-recognizer-deployment-gate` 的形状接入，下表按位置列出每个注册的构造：

| 位置 | 构造 |
| --- | --- |
| 每 ref 的标志默认值 | `ref_needs_material_hosting_gate=0` |
| 决策步骤的预检 | `python3 scripts/check-material-hosting-gate.py --needs-gate` |
| 预检的读不出分支 | `::error::check-material-hosting-gate.py cannot read` |
| 回显 | `the material hosting gate patch is required in ${WEBKIT_REF}:` |
| `case` 的补丁分支 | `ios16-material-hosting-deployment-gate.patch)` |
| 该分支的跳过原因 | `has no unguarded HAVE_MATERIAL_HOSTING block to gate` |
| 应用成功后的复检 | `basename "$p")" = ios16-material-hosting-deployment-gate.patch` |
| 复检的调用 | `if ! python3 scripts/check-material-hosting-gate.py` |
| 独立 gate 步骤 | 步骤标题 `Check HAVE_MATERIAL_HOSTING is off below iOS 26.0` |

预检的退出码只有三种解释：0 记 `ref_needs_material_hosting_gate=1`，3 视为该 ref 不需要补丁，其余退出码打 `::error::` 并终止本次运行。读不出头文件或站点源码时终止，而不是当成跳过，因为那个状态下问题没有答案。

复检与预检是两道不同的保险。`--needs-gate` 在前，决定是否应用；普通模式在后，验证已应用的树确实变了样。一个块被改写而 Swift 文件没动时，前者读成「已经符合 iOS 26 的要求」并把标志留在 0，后者才会在补丁真的打上时把问题暴露出来，报 `PATCH APPLIED BUT HAS NO EFFECT`。

独立步骤的条件是 `success()`，不随 `apply_patch` 跳过，所以 `apply_patch=false` 的运行里它仍然回答同一个问题。18.3.1 树没有这个宏也没有这个 Swift 文件，checker 在那里打印 `SKIP` 并以 0 退出。

## 8. 补丁表行与索引条目的位置

`README.md` 的补丁表按名字字母序排列，本文这一行却放在 `ios16-*` 表的最后，排在 `ios16-xpc-service-bundle-identifier` 之后，而不是字母序应在的 `ios16-local-current-trait-collection-guard` 之后。原因是那张表里有两行被其他文档按行号引用，`ios16-avsamplebuffer-video-renderer-gate` 与 `ios16-webcore-unguarded-availability-downgrade` 各被一篇文档引到固定行号。表格每行是一条记录，不能折行，所以在这两行之间找不到可以少写一行的位置来抵消插入；把新行放到表尾，只有它之后的引用会动。表尾插入多出的一行由 `ios18-public-sdk-*` 的引言行折成一行抵消。

`docs/` 索引里的条目插在 `Building` 组内，四条索引条目因此被重排为各少一行，`README.md` 的总行数保持 815，`ios16-avsamplebuffer-video-renderer-gate.md`、`ios16-webcore-unguarded-availability-downgrade.md` 与 `ios16-626-xcode27-build-gates.md` 三篇文档里的 README 引用都不用改。

## 9. 没有一并修改的宏

`HAVE_LIQUID_GLASS`（`PlatformHave.h:1769`）与 `HAVE_UI_GLASS_EFFECT`（`:1740`）在这个头文件里同样只有平台判定，但它们不属于本次修复。原因在 `Source/WebKit/UIProcess/PDF/WKDefaultPDFHUDView.swift`：那里的 `HAVE_LIQUID_GLASS` 只包住 macOS 的 `NSGlassEffectView` 代码，iOS 分支落到 `#else`，所以 16.1 构建不报错，运行 49618991221 的十六行错误里也没有它们。这两处是否需要单独的判定要另行判断，本文与补丁都不动它们。
