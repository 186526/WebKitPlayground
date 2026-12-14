# 16.1 构建为什么编不过三个 Swift 文件：关掉两个特性宏

本文回答一个问题：`Tools/Scripts/build-webkit --ios-device` 把 `IPHONEOS_DEPLOYMENT_TARGET` 设成 16.1 之后，`Build` 步骤为什么在 `Source/WebKit` 的 Swift 编译上失败，以及为什么修法是给构建命令加两个 `-D`，而不是改源码或加 `@available`。

结论：三个文件各自带着 `#if` 特性开关，开关读的两个宏在 16.1 上是真，而它们包着的类型是 iOS 16.4 和 17.0 的 API，Swift 按部署目标判定可用性后逐个报错。构建命令现在传

```
GCC_PREPROCESSOR_DEFINITIONS='$(inherited) ENABLE_SWIFTUI=0 ENABLE_BACK_FORWARD_LIST_SWIFT=0'
```

两个宏清零后，这三个文件在 16.1 构建里整体不参与编译，C++ 侧同时改走各自已有的回退臂。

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

## 三、为什么 `@available` 不是修法

给这三个文件加 `@available(iOS 16.4, *)` 并不能让 16.1 构建通过，原因有三条，前两条都在日志里有直接读数。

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

## 六、检查脚本怎么判定

`scripts/check-ios16-swift-feature-exclusions.py` 同时看两侧，任一侧不成立都返回 1：

**构建命令侧。** 只在 `Tools/Scripts/build-webkit` 且带 `--ios-device` 的那条调用上找 `GCC_PREPROCESSOR_DEFINITIONS=`，沿反斜杠续行拼成一条后取值。要求值里同时有 `$(inherited)`、`ENABLE_SWIFTUI=0` 与 `ENABLE_BACK_FORWARD_LIST_SWIFT=0`。少任一项、`$(inherited)` 被丢掉、或把 `ENABLE_SWIFTUI=0` 写成 `ENABLE_SWIFTUI`，都各自报一条，报错文案点名缺的是哪一项。工作流里没有这条调用时也报错，不会当成「无需检查」。

**文件侧。** 对三个文件逐个读守卫：找第一条点名该宏的条件指令，要求它是一条正向的 `#if`——`#if 宏`、`#if defined(宏)`、`#if (宏)` 以及用 `||`/`&&` 拼起来的这几种写法都算；`#ifdef`、`#ifndef`、`#if !宏`、`#if !(宏)`、`#if !defined(宏)` 与所有 `#else`/`#elif` 臂一律判失败，因为它们正是宏清零之后仍然参与编译的那一支。极性正确之后，还要求所有非指令行都落在这条 `#if` 的臂里：守卫之上或 `#else` 臂里的代码同样判失败。删掉守卫、把守卫换成别的宏、把守卫取反、把代码移出正向臂，各有各的报错。

**头文件侧。** 传 `--platform-enable` 时，要求每个宏仍然只在 `#if !defined(宏)` 里赋值。头文件改成无条件赋值时，命令行的 `-D` 会被头文件覆盖，报错指出来。脚本接受多个头文件，只判定真正定义该宏的那一个。

**跳过。** 树里一个文件都没有时（16.x 标签的形态）打印 `SKIP` 并返回 0，因为那种树既不需要这两个宏，也不该被要求传它们。有文件但缺部分时，判定它有的那些。

脚本是纯文本判定，不调用 clang，也不解析 Swift；它回答的是「构建命令和这三个文件的守卫是否还彼此一致」，编译是否真的通过由后面的构建步骤回答。

---

## 七、工作流里的两处注册

预构建一处，在 `Check the isInteractivelyResizing read keeps its capability test and polarity` 之后，步骤名 `Refuse a build that does not switch off the Swift sources needing iOS 16.4 and 17`，条件 `if: success()`。没有补丁拥有这三个文件，所以它不按 `apply_patch` 分支，跳过一次补丁的运行同样需要这个答案。

构建后一处，在 `Verify the packaged deb and its source` 里，与其它几个 checker 的复核并列：再跑一次同一个 checker，并跑 `scripts/test-check-ios16-swift-feature-exclusions.py`。前者钉住产出 deb 的那棵树，后者钉住 checker 本身。

测试套件由 `Run every checker test suite before the build starts` 的 `scripts/test-*.py` 通配自动发现，不需要单独登记。用例 17 个，本地约 0.7 秒，覆盖两侧：两个宏逐个缺失、丢 `$(inherited)`、`=0` 写成裸宏、守卫删除、守卫改名、代码移出守卫、守卫取反（`#if !宏`）、`#ifndef` 形式的守卫、代码放进 `#else` 臂、头文件无条件赋值、树里没有文件时跳过、缺参数、工作流里没有 `--ios-device` 调用。三个 Swift 夹具是 626 树（提交 `2c78fb2b073dfc40602c0080f4707063b543b8d0`）中这三个文件的原文，套件启动时按 sha256 校验，防止夹具漂移后失去证明力。

---

## 八、验证边界

本机是 Linux，跑不了 `--ios-device` 构建，所以「七个错误消失、`Build` 步骤转绿」的最终证据只能是 `build-webkit.yml` 的下一轮 CI 运行。本文给出的证据到编译命令与宏求值为止：`build.log` 原文里的七条错误、`swift-frontend` 命令行里 `-target arm64e-apple-ios16.1` 与两个 `-D`、两个头文件的 `#if !defined` 守卫，以及 `generate-platform-args` 写 `.resp` 的那段代码。

两点未直接测量，按现有源码推断：

- `libWebKitSwift` 与 `WebKit` 同属 `WebKit.xcodeproj`，本次只确认了 `Generate Swift platform args` 阶段为该工程声明了 `arm64e` 的 `.resp`，没有逐个 target 核对它们是否都消费同一份；
- Swift 对「`.resp` 里没有的宏」按未定义处理这一点，来自 `generate-platform-args` 的写法和本次日志的反证（算出来是 1 的宏都被写进命令行），没有在本机用 `swiftc` 单独试过。

运行开销：这两个值不进 ccache 的键（键覆盖的是树与工具链），所以首轮运行 Swift 侧会重编一次，之后的运行回到原状。
