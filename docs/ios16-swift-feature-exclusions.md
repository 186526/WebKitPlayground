# 16.1 构建为什么编不过六个 Swift 文件：两个特性宏加一条补丁

本文回答一个问题：`Tools/Scripts/build-webkit --ios-device` 把 `IPHONEOS_DEPLOYMENT_TARGET` 设成 16.1 之后，`Build` 步骤为什么在 `Source/WebKit` 的 Swift 编译上失败，以及每一批文件各自的修法。

这个问题有两次运行、六个文件、两种通道。run 49226264239 的七个错误落在三个各自带 `#if` 特性开关的文件上，修法是给构建命令加两个 `-D`；run 49403564801 的十一个错误落在另外三个文件上，它们不受任何特性宏支配，修法是一条补丁：两个文件加进 WebKit target 自己的排除表，第三个文件给两处声明各补一行 `@available`。

第一批的结论：三个文件各自带着 `#if` 特性开关，开关读的两个宏在 16.1 上是真，而它们包着的类型是 iOS 16.4 和 17.0 的 API，Swift 按部署目标判定可用性后逐个报错。构建命令现在传

```
GCC_PREPROCESSOR_DEFINITIONS='$(inherited) ENABLE_SWIFTUI=0 ENABLE_BACK_FORWARD_LIST_SWIFT=0'
```

两个宏清零后，这三个文件在 16.1 构建里整体不参与编译，C++ 侧同时改走各自已有的回退臂。

第二批的结论：另外三个文件没有这样的开关可清。`WKStageModeOrbitSimulator.swift` 整体包在 `#if canImport(SwiftUI)` 里，读的是「能不能导入 SwiftUI 模块」，`ENABLE_SWIFTUI=0` 影响不到它；另两个文件没有任何特性宏。所以这两个宏在这一批上一个文件也管不到，修法只能改那棵树：一条补丁把那两个文件加进 WebKit target 自己的排除表，给第三个文件的两处声明各补一行 `@available`，细节见第六节。

证据强度按本仓库既有三档标注：**已确证**指有 CI 日志原文；**有源码支撑**指能指出代码位置但没有该行为的直接读数；**假设**指只有间接推断。

---

## 一、现象：`Build` 步骤退出码 65，七个可用性错误

失败的是 2026-12-14 的 run 49226264239（`Build WebKit (iOS device)`，`Apply patch` 为真，Xcode 27.2，SDK 为 `iPhoneOS27.2.sdk`），`Build` 步骤退出码 65。该步骤把完整输出重定向到 `diagnostics/build.log`，随后随 `build-diagnostics` 工件上传，所以下面的行号都可用 `build.log:<N>` 复核。

`swift-frontend` 的命令行带 `-target arm64e-apple-ios16.1`（`build.log:165968`），七个错误去重后是：

| 文件:行:列 | 报错原文 |
| --- | --- |
| `Source/WebKit/Shared/API/APIArray.swift:28:15` | `'Array' is only available in iOS 16.4.0 or newer` |
| `Source/WebKit/Shared/API/APIArray.swift:31:35` | `'Object' is only available in iOS 16.4.0 or newer` |
| `Source/WebKit/Shared/API/APIArray.swift:37:20` | `'Array' is only available in iOS 16.4.0 or newer` |
| `Source/WebKit/Platform/IPC/MessageCheck.swift:71:24` | `'Connection' is only available in iOS 16.4.0 or newer` |
| `Source/WebKit/Platform/IPC/MessageCheck.swift:83:69` | `'Connection' is only available in iOS 16.4.0 or newer` |
| `Source/WebKit/Platform/IPC/MessageCheck.swift:93:9` | `'Connection' is only available in iOS 16.4.0 or newer` |
| `Source/WebKit/UIProcess/API/Swift/WebPage.swift:93:2` | `'Observable()' is only available in iOS 17.0 or newer` |

`build.log` 里 `error:` 行按「文件:行:列 + 消息」去重后只有这七条；同一步骤里没有别的编译错误，所以这七条就是该步骤失败的全部原因。

三处 `API.` 前缀的类型名在诊断里只显示最后一段：`API.Array` 是 `extension API.Array`（`Source/WebKit/Shared/API/APIArray.swift:28`），`API.Object` 是 `create(list: [API.Object])` 的参数类型（同文件第 31 行），`API.RefPtrAPIObject` 在同文件第 35 行使用；报在前两行的是 `Array` 和 `Object`，因为 Swift 把扩展目标的类型名单独报出来。

`WebPage.swift:93:2` 是 `@Observable` 那个属性宏。`Observable()` 来自 `Observation` 模块（`:27 public import Observation`），该模块与这个宏都是 iOS 17.0 起可用。

---

## 二、两个宏各管哪个文件

三个文件都在文件开头 `#if` 里整体包住，`#endif` 在文件末尾，所以开关为假时整个文件是空的：

| 文件 | 守卫 | 位置 |
| --- | --- | --- |
| `Source/WebKit/Shared/API/APIArray.swift` | `#if ENABLE_BACK_FORWARD_LIST_SWIFT` | 第 24 行开，第 41 行 `#endif // ENABLE_BACK_FORWARD_LIST_SWIFT` 结 |
| `Source/WebKit/Platform/IPC/MessageCheck.swift` | `#if ENABLE_BACK_FORWARD_LIST_SWIFT \|\| (ENABLE_IPC_TESTING_API && ENABLE_IPC_TESTING_SWIFT)` | 第 26 行开，第 101 行结，外面还套一层 `#if compiler(>=6.2.3)` |
| `Source/WebKit/UIProcess/API/Swift/WebPage.swift` | `#if ENABLE_SWIFTUI` | 第 24 行开，第 810 行 `#endif` 结 |

`MessageCheck.swift` 的守卫由三个宏组成，在本次构建里只有第一个可能为真，另两个都是 0：

- `ENABLE_IPC_TESTING_API` 要求 `ASAN_ENABLED || !defined(NDEBUG)` 且 `PLATFORM(COCOA)`（`Source/WTF/wtf/PlatformEnable.h:295-300`），Release 构建下 `NDEBUG` 已定义，所以是 0；
- `ENABLE_IPC_TESTING_SWIFT` 只在 `PLATFORM(MAC)` 且 `__MAC_OS_X_VERSION_MAX_ALLOWED >= 260500` 时为 1（`Source/WTF/wtf/PlatformEnable.h:1103-1106`），iOS 构建下是 0。

所以这个守卫在 iOS 上等价于 `ENABLE_BACK_FORWARD_LIST_SWIFT`，与 `APIArray.swift` 由同一个宏决定。清零该宏后，`MessageCheck.swift` 整个文件连同外层 `compiler(>=6.2.3)` 块一起不编译。

另有一个同名的 C++ 侧开关 `ENABLE(BACK_FORWARD_LIST_SWIFT)`，`Source/WebKit/UIProcess/WebBackForwardList.h:53` 用它选择完整的 WebBackForwardList 类还是 Swift 支撑的版本，两个宏名一致不是巧合：它们读的是同一个 `ENABLE_BACK_FORWARD_LIST_SWIFT`。

---

## 三、为什么这三个文件不能靠 `@available` 修

给这三个文件加 `@available(iOS 16.4, *)` 并不能让 16.1 构建通过，原因有三条，前两条都在日志里有直接读数。第六节给 `WebPageProxy.swift` 补的那两行注解是另一回事：它们加在仓库自己的扩展上，收窄的是仓库代码的可用性，而这里说的是拿注解去抵消 SDK 里类型自身的下限。

第一条，16.4 这个下限不在这三个文件里，而在它们引用的 Swift 互操作类型上。`API.Object`、`API.RefPtrAPIObject` 与 `IPC.Connection` 都来自 `swift-cxx-interop` 生成的 `WebKit_Internal` 模块，报错文本本身就是「只有 iOS 16.4.0 起可用」。给使用处加注解只是把错误挪到调用点，并不能让这些类型在 16.1 上存在。

第二条，`WebPage.swift` 自己已经有一层 `@available`，而且被 `-define-availability` 映射到了 16.1。文件里两组注解是

```
@available(anyAppleOSAndDownlevels 26.0, *)
@_spi_available(watchOSAndOpenSourceTBA, *)
@_spi_available(tvOSAndOpenSourceTBA, *)
```

分别在第 94-96 行（`final public class WebPage` 之前，第 100 行）与第 804-806 行（`extension WebPage: nonisolated Observation.Observable` 之前，第 807 行）。`build.log` 里的 `swift-frontend` 命令行带着

```
-Xfrontend -define-availability -Xfrontend "anyAppleOSAndDownlevels 26.0: macOS 26.0, iOS 16.1, visionOS 26.0"
```

也就是说这个注解在本次构建里解析成 iOS 16.1，对它包住的声明不施加任何限制。再加一层 `@available` 只会和它并列，编译器仍按更宽松的那层放行。

第三条，这三个类型在 16.1 上本就不该存在。`WebPage` 是整个 Swift 版 `WebPage` 类型，`API.Array` 的扩展与 `IPC.Connection` 的消息检查同样属于 17.0 那套 Swift 宿主 API。让它们「带注解地存在」意味着在 16.1 的二进制里保留一批引用 17.0 类型的符号，链接与运行时的风险都从编译期推迟到运行期。这个仓库对同类问题的既有做法是让新 API 在低版本部署目标下整体不编译，例如 `docs/ios16-avsamplebuffer-video-renderer-gate.md` 记录的视频渲染器门禁。

---

## 四、两个宏怎么到达 Swift 和 C++

`GCC_PREPROCESSOR_DEFINITIONS` 是唯一同时被两种语言读到的通道，这也是它被选中的原因：WebGPU 那边有 `ENABLE_WEBGPU_SWIFT`，但它能生效是因为 `Source/WebGPU/Configurations/WebGPU.xcconfig` 把它映射进了 `GCC_PREPROCESSOR_DEFINITIONS` 与 `EXCLUDED_SOURCE_FILE_NAMES`；`ENABLE_SWIFTUI` 和 `ENABLE_BACK_FORWARD_LIST_SWIFT` 没有任何 xcconfig 为它们做这种映射。

C++ 侧读法：`Source/WTF/wtf/PlatformEnable.h:36` 把 `ENABLE(F)` 定义成 `(defined ENABLE_##F && ENABLE_##F)`，所以 `-DENABLE_SWIFTUI=0` 使 `ENABLE(SWIFTUI)` 为假，`#if !ENABLE(BACK_FORWARD_LIST_SWIFT)` 之类的分支随之切换。

Swift 侧读法：`Source/WebKit/WebKit.xcodeproj/project.pbxproj` 里的 shell 阶段 `Generate Swift platform args` 运行 `Source/WTF/Scripts/generate-platform-args`，后者用 clang 以 `-E -dM` 预处理 `wtf/Platform.h`，`-D` 参数直接取自 `GCC_PREPROCESSOR_DEFINITIONS`（脚本的 `preprocessor_definitions` 段），再把结果里每一个真值的 `HAVE_`、`USE_`、`ENABLE_`、`WTF_PLATFORM`、`ASSERT_` 名字写成 `-Dname`，落到 `DerivedSources/WebKit/platform-enabled-swift-args.<arch>.resp`。同一个阶段声明的输出文件里就有 `platform-enabled-swift-args.arm64e.resp`。

值为 0 的宏不会出现在这份 `.resp` 里，Swift 的 `#if ENABLE_SWIFTUI` 因此读到未定义，按假处理。本次失败的构建正好给出了反证：`build.log:165968` 那条 `swift-frontend` 命令行里，`ENABLE_SWIFTUI` 与 `ENABLE_BACK_FORWARD_LIST_SWIFT` 都以 `-D ENABLE_SWIFTUI`、`-D ENABLE_BACK_FORWARD_LIST_SWIFT` 的形式出现，说明它们在 27.2 SDK 下算出来是 1，于是 `.resp` 把它们写了进去，三个文件被真的编译，七个错误随之出现。

`Source/WebKit/Configurations/Base.xcconfig:123` 把这份 `.resp` 放进 `OTHER_SWIFT_FLAGS`，所以 Swift 编译器读的就是它。

`-D` 能压过头文件的默认值，是因为两个宏都只在 `#if !defined(...)` 里赋值：

- `ENABLE_SWIFTUI`：`Source/WTF/wtf/PlatformEnableCocoa.h:876-880`，条件是 macOS 26.0 起或 `PLATFORM(IOS_FAMILY)`，所以任何 iOS SDK 上都默认是 1；
- `ENABLE_BACK_FORWARD_LIST_SWIFT`：`Source/WTF/wtf/PlatformEnable.h:1112-1118`，iOS 分支要求 `__IPHONE_OS_VERSION_MAX_ALLOWED >= 270000`。

后者解释了为什么两种工具链都要显式清零：27.2 SDK 下它的最大可用版本是 270200，默认值算出来是 1，三个文件全编；`Xcode_16.4` 配 18.5 SDK 时是 180500，默认值算出来是 0，那两个文件本来就不会编，但 `WebPage.swift` 仍旧会——`ENABLE_SWIFTUI` 只看平台，不看版本。构建命令对两个宏一视同仁地清零，两条工具链下都不需要再判断。

`$(inherited)` 不能省：`Source/WebKit/Configurations/WebKit.xcconfig:27` 把 `GCC_PREPROCESSOR_DEFINITIONS` 定义成一串由平台开关拼出来的值，`Source/WebKit/Configurations/BaseTarget.xcconfig:42` 也有自己的默认值。命令行只写两个宏会把那些默认值整体替换掉，`$(inherited)` 让命令行的值叠加在它们之上。

---

## 五、关掉之后 16.1 构建编什么

两个特性在 C++ 侧都有完整的回退臂，所以清掉宏之后并不缺实现：

- `BACK_FORWARD_LIST_SWIFT`：`Source/WebKit/UIProcess/WebBackForwardList.h:53` 在 `!ENABLE(BACK_FORWARD_LIST_SWIFT)` 下声明完整的 `WebBackForwardList` 类，`:151` 用 `using WebBackForwardListWrapper = WebBackForwardList;` 把两种形态统一；`:153` 之后是 Swift 支撑版本的声明，清零后整段不参与编译。`WebPageProxy.h`、`WebPageProxy.cpp`、`ViewGestureController*` 与 `WebBackForwardListSwiftUtilities.h` 里 `#if ENABLE(BACK_FORWARD_LIST_SWIFT)` 的臂同样只是消失。
- `SWIFTUI`：`Source/WebKit/UIProcess/API/Cocoa/WKWebView.mm:3352-3373` 的 `-_updateScrollGeometryWithContentOffset:contentSize:` 方法体整段包在 `#if ENABLE(SWIFTUI)` 里，清零后方法体为空，方法声明仍在，不需要 `#else` 臂。仓库里 `ENABLE(SWIFTUI)` 的非测试用法只有这一处。

`Source/WebKit/_WebKit_SwiftUI/` 下 14 个非空 Swift 文件同样以 `#if ENABLE_SWIFTUI` 开头（第 24 行），清零后该 target 只剩 `Empty.swift`，这正是它存在的原因。有一处残留需要知道：`Source/WebKit/Modules/SwiftUI.swiftoverlay` 仍会被 WebKit target 收进去，因为它由 `WK_ENABLE_SWIFTUI` 控制（`Source/WebKit/Configurations/WebKit.xcconfig:339-340`），而本次只清零了 `ENABLE_SWIFTUI`，`Base.xcconfig:125` 的 `WK_ENABLE_SWIFTUI = YES` 没有改动。这是一个交叉导入 overlay 的声明文件，不产生代码。

---

## 六、第二批：十一个错误落在两个宏管不到的三个文件上

2026-12-14 之后的下一次运行是 run 49403564801（headSha `ab664488`，同样是 27.2 工具链、`Apply patch` 为真）。这一轮里第一节那三个文件没有再出现——两个宏仍然清零，它们的守卫仍然生效——但 `Build` 步骤在另外三个文件上失败，`build.log` 去重后是九个位置、十一行 `error:`。

| 文件:行:列 | 报错原文 |
| --- | --- |
| `Source/WebKit/Shared/Model/WKStageModeOrbitSimulator.swift:36:32` | `'UnitCurve' is only available in iOS 17.0 or newer` |
| `Source/WebKit/UIProcess/API/Cocoa/WKWebsiteDataStore+SwiftOverlay.swift:34:38` | `'ProxyConfiguration' is only available in iOS 17.0 or newer` |
| `Source/WebKit/UIProcess/API/Cocoa/WKWebsiteDataStore+SwiftOverlay.swift:35:15` | `'__proxyConfigurations' is only available in iOS 17.0 or newer` |
| `Source/WebKit/UIProcess/API/Cocoa/WKWebsiteDataStore+SwiftOverlay.swift:35:42` | `'ProxyConfiguration' is only available in iOS 17.0 or newer` |
| `Source/WebKit/UIProcess/API/Cocoa/WKWebsiteDataStore+SwiftOverlay.swift:35:61` | `'init(_nw:)' is only available in iOS 17.0 or newer` |
| `Source/WebKit/UIProcess/API/Cocoa/WKWebsiteDataStore+SwiftOverlay.swift:36:15` | `'__proxyConfigurations' is only available in iOS 17.0 or newer` |
| `Source/WebKit/UIProcess/API/Cocoa/WKWebsiteDataStore+SwiftOverlay.swift:36:54` | `'_nw' is only available in iOS 17.0 or newer` |
| `Source/WebKit/UIProcess/WebPageProxy.swift:32:18` | `'WebPageProxy' is only available in iOS 16.4.0 or newer` |
| `Source/WebKit/UIProcess/WebPageProxy.swift:44:18` | `'WebPageProxy' is only available in iOS 16.4.0 or newer` |

九行是位置，十一行是 `error:` 行数：`WebPageProxy.swift` 的那两条在两处各报一次，一次在 `build.log:165968` 那条带文件名单的 `SwiftCompile` 批量里，一次在 `build.log:166110` 那条不带文件名的 pass 里。`BUILD FAILED` 之后的失败清单也正好是四条，其中一条是 `WKStageModeOrbitSimulator.swift` 单独一条，一条是 `WKWebsiteDataStore+SwiftOverlay.swift` 单独一条。

**为什么两个宏这次失效了。** 第一节那三个文件能被两个宏关掉，前提是它们都有一条读宏的 `#if`；第二批三个文件没有这条通道：

- `WKStageModeOrbitSimulator.swift` 全文 123 行，第 27 行 `#if canImport(SwiftUI)` 开到第 123 行。`canImport` 问的是「这个模块在 SDK 里能不能导入」，只要 SDK 带 SwiftUI 就为真，`ENABLE_SWIFTUI` 的值它根本不读。这就是 `ENABLE_SWIFTUI=0` 在这份文件上不起作用的原因，也和第四节讲的 `.resp` 通道无关：那个通道只影响读 `ENABLE_*` 的 `#if`。
- `WKWebsiteDataStore+SwiftOverlay.swift` 38 行，只有一个成员 `proxyConfigurations`，全文没有特性宏。它引用的 `Network.ProxyConfiguration` 等符号是系统 SDK 里的，标着 iOS 17.0，而 `@available(anyAppleOSAndDownlevels 17.0, *)` 被 `generate-swift-availability-macros` 按 16.1 目标改写成 16.1 只对仓库自己的注解有效，改写不到 SDK 的注解，这一点第三节第一条对三个文件同样成立。
- `WebPageProxy.swift` 也没有特性宏；它外层是 `#if compiler(>=6.4) && !SWIFT_WEBKIT_TOOLCHAIN`，那是编译器版本判断，与部署目标无关。

**每个文件走哪条通道。** 一条补丁 `patches/ios16-swift-availability-at-16.1.patch` 同时做三件事：

- 前两个文件进一个只在 `sdk=iphone*` 上取值的变量。补丁在第 335 行的 `WK_EXCLUDED_SWIFT_IN_FILE_NAMES_` 之后加两行：`WK_EXCLUDED_SWIFT_IN_FILE_NAMES_IPHONE_ONLY = ;` 是其他平台的取值，空；`WK_EXCLUDED_SWIFT_IN_FILE_NAMES_IPHONE_ONLY[sdk=iphone*] = Shared/Model/WKStageModeOrbitSimulator.swift UIProcess/API/Cocoa/WKWebsiteDataStore+SwiftOverlay.swift;` 是 iPhone SDK 上的取值（路径相对 `Source/WebKit`）。第 334 行的聚合行末尾追加 `$(WK_EXCLUDED_SWIFT_IN_FILE_NAMES_IPHONE_ONLY)`，两个名字因此只在 `iphoneos` 与 `iphonesimulator` 上进入 `WK_EXCLUDED_SWIFT_IN_FILE_NAMES`，其余平台该变量为空，聚合行的值与补丁之前相同。这一项再经第 345 行（补丁落地前的行号，补丁在那之后又插入两行）进 `EXCLUDED_SOURCE_FILE_NAMES`。这条通道是现成的：同一列表里原有的 `GPUProcess/graphics/Model/*.swift` 在 run 49403564801 的构建设置展开里可见（`build.log:153364`），而那六个 Swift 文件一条编译命令都没有出现，说明写在列表里的路径确实能让 target 不收该文件。

  加平台限定不是可选的。`EXCLUDED_SOURCE_FILE_NAMES` 对 `Source/WebKit/Configurations/Base.xcconfig:117` 的 `SUPPORTED_PLATFORMS` 里每个平台都生效，而其中两个平台要用这两个文件。`WKWebsiteDataStore+SwiftOverlay.swift` 的 `proxyConfigurations` 是 macOS 14.0 属性在 Swift 里的公开写法，在 `macosx` 上是有消费者的已发布 API。`WKStageModeOrbitSimulator.swift` 的第 27 行是 `#if canImport(SwiftUI)`，`xros` 发布了 SwiftUI，所以能导入，编译的是 `#if` 臂里第 39 行那个 `@implementation`，不是第 109 行 `#else` 臂里第 112 行那七个成员的空实现；第 39 行的臂第 36 行引用 `UnitCurve`，run C 的 `build.log:165764` 报的正是 `'UnitCurve' is only available in iOS 17.0 or newer`，排除这个文件等于删掉这份实现。若把两个名字加进第 335 行那条不带限定的赋值，`macosx` 会丢掉公开 API、`xros` 会丢掉这份实现。带平台限定的赋值在 xcconfig 里是整体替换而不是叠加，`Source/WebKit/Configurations/BaseExtension.xcconfig:47-49` 就靠这一点，所以两个名字写在新变量里、不写进原列表，原列表的值一字未改。`xros` 与 visionOS 都没有在本机实测过，这两个平台上这两个文件照旧参与编译只有 xcconfig 语义与上面这条编译臂的推断支撑，把它留给下一轮分别构建，见第九节。
- 两个文件被排除不会留下悬空引用：`WKStageModeOrbitSimulator` 的唯一构造点是 `Source/WebKit/WebProcess/Model/WebModelPlayer.mm:386`，整个文件包在 `#if ENABLE(GPU_PROCESS_MODEL)` 里（第 30 行开到第 1107 行），该宏在 `Source/WTF/wtf/PlatformEnableCocoa.h:217` 的默认值是 0，run 49403564801 的 `-D` 列表里也没有它，`grep -c 'WebModelPlayer\.mm' build.log` 为 0；另一处引用 `Source/WebKit/WebKitSwift/StageMode/WKStageMode.swift:58` 包在 `#if ENABLE_MODEL_PROCESS && canImport(CoreRE)` 里，`ENABLE_MODEL_PROCESS` 在 `Source/WTF/wtf/PlatformEnableCocoa.h:580-585` 只对 `PLATFORM(VISION)` 为 1，`build.log` 里 `WKStageMode.swift` 一次都没出现。`proxyConfigurations` 没有任何 Swift 调用方。
- 第三个文件不排除，只加注解：第 32 行与第 44 行各补一行 `@available(iOS 16.4, *)`，下限取的是两处诊断自己报的 `iOS 16.4.0`。两处声明的类型路径都以 `WebKit.WebPageProxy` 开头：第 32 行是 `extension WebKit.WebPageProxy.SelectWithGestureCompletionHandler: @unsafe CxxCompletionHandler`，诊断指的第 18 列正是这条路径里的 `WebPageProxy` 段；第 44 行是 `extension WebKit.WebPageProxy {`。理由不是排除了会断链接，而是这份文件带一个同 target 的消费者要读的成员：第 44 行那个扩展里 `runJavaScriptInMainFrame` 包在 `#if HAVE_NEW_CODABLE`（第 45 行到第 74 行，该宏这次没定义），而 `editorStateCopy`（第 77 行，显式 `private`）与 `var editorState`（第 81 行，没有访问修饰符，即 `internal`）在那层 `#if` 之外。这份文件里 `public` 出现 0 次，`editorState` 是模块内部的 Swift API；读它的 `Source/WebKit/UIProcess/mac/WKTextSelectionController.swift` 与它同属 `WebKit` target，两个文件都在 Sources 阶段 `8DC2EF540486A6940098B216` 里，所以模块内部可见性就够，同时排除整个文件会把这个成员一起删掉。补注解只收窄可用性，不动那个成员。`HAVE_APPKIT_GESTURES_SUPPORT` 在 626 树里没有任何 `#define`，`runC/build.log` 里出现 0 次，哪个构建配置真的打开该宏未测量，见第九节。

注解用 `@available(iOS 16.4, *)` 的普通写法，不用 `anyAppleOSAndDownlevels 16.4`：`Source/WebKit/Scripts/generate-swift-availability-macros` 只对固定的发布版本表（`14.0`、`15.0`、`17.0`、`18.4`、`26.0`、`26.4`、`27.0`）加 `TBA`/`WK_IOS_TBA` 展开 `anyAppleOSAndDownlevels`，16.4 不在表里，那种写法不会被改写。

---

## 七、检查脚本怎么判定

`scripts/check-ios16-swift-feature-exclusions.py` 同时看两侧，任一侧不成立都返回 1：

**构建命令侧。** 只在 `Tools/Scripts/build-webkit` 且带 `--ios-device` 的那条调用上找 `GCC_PREPROCESSOR_DEFINITIONS=`，沿反斜杠续行拼成一条后取值。要求值里同时有 `$(inherited)`、`ENABLE_SWIFTUI=0` 与 `ENABLE_BACK_FORWARD_LIST_SWIFT=0`。少任一项、`$(inherited)` 被丢掉、或把 `ENABLE_SWIFTUI=0` 写成 `ENABLE_SWIFTUI`，都各自报一条，报错文案点名缺的是哪一项。工作流里没有这条调用时也报错，不会当成「无需检查」。

**文件侧。** 对三个文件逐个读守卫：找第一条点名该宏的条件指令，要求它是一条正向的 `#if`——`#if 宏`、`#if defined(宏)`、`#if (宏)` 以及用 `||`/`&&` 拼起来的这几种写法都算；`#ifdef`、`#ifndef`、`#if !宏`、`#if !(宏)`、`#if !defined(宏)` 与所有 `#else`/`#elif` 臂一律判失败，因为它们正是宏清零之后仍然参与编译的那一支。极性正确之后，还要求所有非指令行都落在这条 `#if` 的臂里：守卫之上或 `#else` 臂里的代码同样判失败。删掉守卫、把守卫换成别的宏、把守卫取反、把代码移出正向臂，各有各的报错。

**头文件侧。** 传 `--platform-enable` 时，要求每个宏仍然只在 `#if !defined(宏)` 里赋值。头文件改成无条件赋值时，命令行的 `-D` 会被头文件覆盖，报错指出来。脚本接受多个头文件，只判定真正定义该宏的那一个。

**补丁侧。** 第三类失败不由构建命令承担，所以脚本还读 `patches/ios16-swift-availability-at-16.1.patch` 的文本（`--repository` 指向本仓库，默认 `.`；被它编辑的那棵树在运行时才取，本仓库不存）。要求以下几件事同时成立：补丁存在；有一条注释说明 `WKStageModeOrbitSimulator.swift` 读的是 `canImport(SwiftUI)` 而不是 `ENABLE(SWIFTUI)`；存在一条 `+WK_EXCLUDED_SWIFT_IN_FILE_NAMES_IPHONE_ONLY[sdk=iphone*] = ` 赋值，且它的值（取到第一个分号为止）里两个文件名都在——少了平台限定、或名字被挪到分号之后，各报一条；聚合行 `+WK_EXCLUDED_SWIFT_IN_FILE_NAMES = ` 的值里引用了 `$(WK_EXCLUDED_SWIFT_IN_FILE_NAMES_IPHONE_ONLY)`，否则新变量没人读；两个名字都不在 `+WK_EXCLUDED_SWIFT_IN_FILE_NAMES_ = ` 那条不带限定的赋值里，否则限定被旁边那一行撤销；两处类型路径以 `WebKit.WebPageProxy` 开头的声明前各有一行新增的 `@available(iOS 16.4, *)`。最后一条按配对判定：新增行与紧随其后的那一行成对看，所以少补一处、或把注解加在别的声明上，都报「在 1 处声明前」而不是放行。

**跳过。** 树里一个文件都没有时（16.x 标签的形态）打印 `SKIP` 并返回 0，因为那种树既不需要这两个宏，也不该被要求传它们。有文件但缺部分时，判定它有的那些。跳过只管两个宏：补丁那一路照样判定，因为该运行随后才取树，`SKIP` 不代表这一轮用不到补丁。

脚本是纯文本判定，不调用 clang，也不解析 Swift；它回答的是「构建命令、这三个文件的守卫与那条补丁是否还彼此一致」，编译是否真的通过由后面的构建步骤回答。

---

## 八、工作流怎么应用这两个开关

预构建一处，在 `Check the isInteractivelyResizing read keeps its capability test and polarity` 之后，步骤名 `Refuse a build that does not switch off the Swift sources needing iOS 16.4 and 17`，条件 `if: success()`。没有补丁拥有这三个文件，所以它不按 `apply_patch` 分支，跳过一次补丁的运行同样需要这个答案。

构建后一处，在 `Verify the packaged deb and its source` 里，与其它几个 checker 的复核并列：再跑一次同一个 checker，并跑 `scripts/test-check-ios16-swift-feature-exclusions.py`。前者钉住产出 deb 的那棵树，后者钉住 checker 本身。

补丁那一侧的注册在应用循环里：`ios16-swift-availability-at-16.1.patch)` 是一条 `case` 臂，前置条件是树里存在这三个文件之一（`ref_needs_swift_availability_at_16_1`），因此 18.3.1 那种三个文件都不存在的树走 `SKIP`。树里已经带着这条补丁的结果时，这条臂也跳过。真正要应用时先确认 `WebKit.xcconfig` 里仍同时有 `WK_EXCLUDED_SWIFT_IN_FILE_NAMES = $(WK_EXCLUDED_SWIFT_IN_FILE_NAMES_$(USE_INTERNAL_SDK));` 与 `GPUProcess/graphics/Model/*.swift;` 两个锚点，缺任一个就报 `REQUIRED PATCH DOES NOT APPLY` 并说明只会有注解那一半落地；锚点在时再 `git apply --check --unidiff-zero`，不通过同样报 `REQUIRED PATCH DOES NOT APPLY` 并退出 1。锚点先查，是因为排除那一半的上下文就是这两行，锚点没了 apply 一样会失败，只是报不出原因。「已经打过」的判据也随写法改了：树里同时有 `@available(iOS 16.4, *)` 与 `WK_EXCLUDED_SWIFT_IN_FILE_NAMES_IPHONE_ONLY[sdk=iphone*]` 才算落过，只看文件名会把一笔无平台限定的追加也当成落过。

测试套件由 `Run every checker test suite before the build starts` 的 `scripts/test-*.py` 通配自动发现，不需要单独登记。用例 27 个，本地一两秒，覆盖三类：两个宏逐个缺失、丢 `$(inherited)`、`=0` 写成裸宏、守卫删除、守卫改名、代码移出守卫、守卫取反（`#if !宏`）、`#ifndef` 形式的守卫、代码放进 `#else` 臂、头文件无条件赋值、树里没有文件时跳过、缺参数、工作流里没有 `--ios-device` 调用；补丁缺失、两个排除名各去掉一个、名字挪到分号之后、丢掉 `[sdk=iphone*]` 限定、名字同时留在不带限定的赋值上、聚合行不再引用新变量、`canImport(SwiftUI)` 理由被删、只补一处注解、跳过时补丁仍缺失。三个 Swift 夹具是 626 树（提交 `2c78fb2b073dfc40602c0080f4707063b543b8d0`）中这三个文件的原文，套件启动时按 sha256 校验；补丁夹具直接读 `patches/` 里那份文件，用例在它的副本上做改动，所以测的是随仓库发出的文本。

---

## 九、验证边界

本机是 Linux，跑不了 `--ios-device` 构建，所以「错误消失、`Build` 步骤转绿」的最终证据只能是 `build-webkit.yml` 的下一轮 CI 运行。第一批给出的证据到编译命令与宏求值为止：`build.log` 原文里的七条错误、`swift-frontend` 命令行里 `-target arm64e-apple-ios16.1` 与两个 `-D`、两个头文件的 `#if !defined` 守卫，以及 `generate-platform-args` 写 `.resp` 的那段代码。

第二批到补丁的落盘状态为止，没有编译读数：那十一行错误、补丁在 626 树（`2c78fb2b07`）上的 `git apply --check --unidiff-zero` 通过、两个名字落在 `[sdk=iphone*]` 这条赋值之内、两处注解落在两个声明之前，以及检查脚本对这几点的判定。以下五点未测量：

- 排除之后 `WebKit` target 真的不再编译那两个文件，这一条只有间接证据——同一列表里原有的 `GPUProcess/graphics/Model/*.swift` 在 run 49403564801 的构建设置展开里可见，而那六个文件一条编译命令都没有；
- 补上 `@available(iOS 16.4, *)` 之后 `WebPageProxy.swift` 的两处错误消失，且第 44 行扩展的成员在 16.1 上不被注解本身挡在编译之外——两者都要下一轮构建回答；
- 哪个构建配置真的定义了 `HAVE_APPKIT_GESTURES_SUPPORT`。626 树里没有任何 `#define`，`.xcconfig` 也没有给它赋值，`runC/build.log` 里出现 0 次，所以「打开该宏的配置」在本机没有实例可查；macOS 编译的是同一棵树，在那里这个宏同样未定义。读 `editorState` 的那个消费者所在的臂因此没有本机读数，补注解之后那个臂在 16.1 上是否照旧编过，只能由下一轮构建回答；
- `macosx` 与 `xros` 上这两个文件照旧参与编译，这一点来自 xcconfig 的条件赋值语义（`Source/WebKit/Configurations/BaseExtension.xcconfig:47-49` 里 `EXCLUDED_SOURCE_FILE_NAMES = *;` 与 `EXCLUDED_SOURCE_FILE_NAMES[sdk=iphone*] = ;` 两行的结果在 iPhone 上为空）。`xros` 上第 39 行那个 `@implementation` 会编译，是从第 27 行 `#if canImport(SwiftUI)` 推断的：`xros` 发布了 SwiftUI，因此 `canImport` 为真。本机没有跑过这两个平台，新变量的空默认值会不会在 `EXCLUDED_SOURCE_FILE_NAMES` 里留下一个空项，同样只有下一轮分别在 `macosx` 与 `xros` 上构建才能回答。`xros` 整体留下是按保守处理做的决定，`xros` 与 visionOS 的部署下限都没有从树或日志里读到，`build.log:165764` 只说 `UnitCurve` 需要 iOS 17.0；这两个平台上打上注解会不会反而可行，同样未测量；
- `libWebKitSwift` 与 `WebKit` 同属 `WebKit.xcodeproj`，本次只确认了 `Generate Swift platform args` 阶段为该工程声明了 `arm64e` 的 `.resp`，没有逐个 target 核对它们是否都消费同一份；Swift 对「`.resp` 里没有的宏」按未定义处理这一点，来自 `generate-platform-args` 的写法和本次日志的反证，没有在本机用 `swiftc` 单独试过。

运行开销：两个宏的值不进 ccache 的键（键覆盖的是树与工具链），所以第一批落地的首轮运行 Swift 侧会重编一次，之后的运行回到原状。补丁会改动 `WebKit.xcconfig` 与一个 Swift 文件，凡是被补丁改过的树，那一次编译本来就要重做。
