# 626 树在 iOS 16.1 部署目标下需要检查视频 API 和显示层就绪通知的可用性

本文说明 CI run `48939417381` 在编译 `WebAVSampleBufferListener.o` 时报告的三条 `-Wunguarded-availability-new` 错误，以及运行时查找显示层就绪通知名的条件。`patches/ios16-avsamplebuffer-video-renderer-gate.patch` 同时处理这两类问题，第 6 节说明改动，第 8 节说明工作流的跳过条件与验证结果。行号取自 `/home/real186/project/ipad-pro-m2/.tmp626`（下称 626 树，HEAD `2c78fb2b07`）与 `/home/real186/project/ipad-pro-m2/.tmp183/wk183`（下称 18.3.1 树，HEAD `1b670a0c03`）两棵未打补丁的检出，以及 run `48939417381` 的 `build-diagnostics` artifact 与 run `47167532813` 的构建日志。

文中 `build.log` 的读数都可用下面三条命令复算，`B` 指 run `48939417381` 的 `build-diagnostics` artifact 解包后的日志：

```bash
B=<run 48939417381 的 build-diagnostics>/build.log
wc -l < "$B"                            # 134895
grep -c ' error: ' "$B"                 # 3
grep -n ' error: ' "$B" | cut -d: -f1   # 134717 134731 134745
```

## 1. 三条错误同属一个编译单元，全部落在 target WebCore

该 run 的 `Build` 步骤从 `06:17:07` 开始，`07:04:26` 打出 `** BUILD FAILED **`；两个时间戳取自作业日志里该步骤的行首时间，与 `build.log` 的末段一致。完整 `build.log` 共 134895 行，`** BUILD FAILED **` 在第 134889 行。三条错误的原文、行号与列号如下：

| `build.log` 行 | 位置 | 诊断 |
| --- | --- | --- |
| 134717 | `WebSampleBufferVideoRendering.h:33:13` | `'AVVideoPerformanceMetrics' is only available on iOS 17.4 or newer [-Werror,-Wunguarded-availability-new]` |
| 134731 | `WebAVSampleBufferListener.mm:56:17` | `'AVSampleBufferVideoRenderer' is only available on iOS 17.0 or newer [-Werror,-Wunguarded-availability-new]` |
| 134745 | `WebAVSampleBufferListener.mm:249:37` | `'isReadyForDisplay' is only available on iOS 17.4 or newer [-Werror,-Wunguarded-availability-new]` |

三条都在同一个 `CompileC` 里，即 `build.log:134713`：`.../WebCore.build/Release-iphoneos/WebCore.build/Objects-normal/arm64e/WebAVSampleBufferListener.o`，源文件 `WebAVSampleBufferListener.mm`，`(in target 'WebCore' from project 'WebCore')`。命令行带 `-target arm64e-apple-ios16.1`，工具链是 `Xcode_27.2.app` 配 `iPhoneOS27.2.sdk`。

三条错误的 note 行给出同一个部署目标读数 `but the deployment target is iOS 16.1.0`。`build.log` 里 `CompileC` 共 3742 条，`WebAVSampleBufferListener.o` 落在第 3740 条，而 `LocalSampleBufferDisplayLayer.o`、`VideoMediaSampleRenderer.o`、`AudioVideoRendererAVFObjC.o` 各出现 0 次。构建在编到这三个单元之前就已经失败，这一点决定了本补丁的后半部分在 CI 上没有观测读数（见第 7 节）。

## 2. 三条诊断的共同前提是部署目标，宏只决定第二条能否被编到

三条诊断都来自同一件事：在 16.1 部署目标下书写 iOS 17 才可用的类型或方法。三处的预处理位置并不相同，这一点决定补丁为什么必须同时改宏与改调用点。

第三条错误的属性声明不在 WebKit 源码里，而在 SDK 头文件 `AVSampleBufferDisplayLayer.h:60`（`build.log` 里该头文件只出现这一个行号）：

```objc
@property (nonatomic, readonly, getter=isReadyForDisplay) BOOL readyForDisplay API_AVAILABLE(macos(14.4), ios(17.4), tvos(17.4), visionos(1.1)) API_UNAVAILABLE(watchos);
```

`:33` 的 protocol 声明与 `:249` 的调用点都在无条件代码里。626 树 `WebSampleBufferVideoRendering.h` 的 `:30` 是 `@protocol WebSampleBufferVideoRendering`，`:33` 是 `- (nullable AVVideoPerformanceMetrics *)videoPerformanceMetrics;`，两者之前最近的 `#if` 在文件更外层（`#pragma once` 与 import 之后直接进入 `NS_ASSUME_NONNULL_BEGIN`）；`WebAVSampleBufferListener.mm` 里 `:59` 到 `:249` 之间没有任何预处理指令，`:249` 之前最近的指令是 `:58` 的 `#endif`（对应 `:55` 的 `#if HAVE(AVSAMPLEBUFFERVIDEORENDERER)`）。所以这两条诊断与 `HAVE_AVSAMPLEBUFFERVIDEORENDERER` 的取值无关，宏关掉也照报。

只有第二条位于 `#if` 内。626 树 `WebAVSampleBufferListener.mm:50-60`：

```objc
static bool isSampleBufferVideoRenderer(id object)
{
    if (is_objc<AVSampleBufferDisplayLayer>(object))
        return true;

#if HAVE(AVSAMPLEBUFFERVIDEORENDERER)
    if (is_objc<AVSampleBufferVideoRenderer>(object))
        return true;
#endif

    return false;
}
```

`AVSampleBufferVideoRenderer` 在 iOS 17.0 才可用（SDK 头 `AVSampleBufferVideoRenderer.h:57`，同样取自 `build.log`）。宏关掉时整个 `#if` 段被预处理去掉，这一条随之消失。

这就是补丁要做两件事的原因：关宏只消掉三条中的一条，另外两条必须在原地处理。

## 3. 626 树把宏定义成对所有 COCOA 平台恒为 1

`HAVE(...)` 的定义在 626 树 `Source/WTF/wtf/PlatformHave.h:36`：

```c
#define HAVE(WTF_FEATURE) (defined HAVE_##WTF_FEATURE && HAVE_##WTF_FEATURE)
```

宏本身的定义在 `PlatformHave.h:1540-1542`，不带任何版本条件：

```c
#if !defined(HAVE_AVSAMPLEBUFFERVIDEORENDERER) && PLATFORM(COCOA)
#define HAVE_AVSAMPLEBUFFERVIDEORENDERER 1
#endif
```

18.3.1 树的同名块在 `PlatformHave.h:1739-1746`，五个平台各带一条 `__*_OS_VERSION_MAX_ALLOWED` 条件：

```c
#if !defined(HAVE_AVSAMPLEBUFFERVIDEORENDERER) \
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MAX_ALLOWED >= 140000) \
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MAX_ALLOWED >= 170000) \
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MAX_ALLOWED >= 170000) \
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MAX_ALLOWED >= 100000) \
    || PLATFORM(VISION))
#define HAVE_AVSAMPLEBUFFERVIDEORENDERER 1
#endif
```

两棵树在整个 `Source/` 里各只有一处 `#define`：626 树在 `PlatformHave.h:1541`，18.3.1 树在 `:1745`（`grep -rn 'define HAVE_AVSAMPLEBUFFERVIDEORENDERER'` 各得 1）。工作流全文没有 `-DHAVE_` 形式的命令行覆盖（`grep -c '\-DHAVE_' .github/workflows/build-webkit.yml` 得 0），所以 626 树的宏在 iOS 上恒为定义，`#if HAVE(AVSAMPLEBUFFERVIDEORENDERER)` 恒真。

该宏在 626 树 `Source/` 里共命中 11 行、四个文件：`WebAVSampleBufferListener.mm:55`；`VideoMediaSampleRenderer.h:94`、`:137`、`:202`；`VideoMediaSampleRenderer.mm:87`、`:123`、`:148`、`:1006`、`:1018`、`:1028`；`WebSampleBufferVideoRendering.h:44`。三条错误里只有第二条落在这批 `#if` 段内。18.3.1 树同一宏命中 3 行、三个文件：`WebAVSampleBufferListener.mm:62`、`VideoMediaSampleRenderer.mm:404`、`WebSampleBufferVideoRendering.h:46`；18.3.1 树的 `VideoMediaSampleRenderer.h` 里没有这个宏的引用（那里只有 `HAVE(AVSAMPLEBUFFERDISPLAYLAYER_COPYDISPLAYEDPIXELBUFFER)`）。

## 4. 18.3.1 树同样收到这些诊断，区别在 WebCore 的警告设置

18.3.1 树在 run `47167532813` 上构建成功（`Xcode_16.4.app` 配 `iPhoneOS18.5.sdk`，`IPHONEOS_DEPLOYMENT_TARGET=16.1`，`ARCHS=arm64e`，`BUILD SUCCEEDED` 出现 2 次，末段打出 `WebKit is now built (4h:12m:35s)`）。该 run 的 `build.log` 共 302837 行，同类诊断照样出现，只是以 `warning:` 结尾：

| 位置 | 次数 | 形态 |
| --- | --- | --- |
| `WebSampleBufferVideoRendering.h:35:13`（18.3.1 树的 `videoPerformanceMetrics` 声明行） | 5 条 warning，另 5 条 note | `'AVVideoPerformanceMetrics' is only available on iOS 17.4 or newer [-Wunguarded-availability-new]` |
| `WebAVSampleBufferListener.mm:63:27`（`dynamic_objc_cast<AVSampleBufferVideoRenderer>` 处） | 1 条 warning，另 1 条 note | `'AVSampleBufferVideoRenderer' is only available on iOS 17.0 or newer [-Wunguarded-availability-new]` |
| `VideoMediaSampleRenderer.mm:59:49` | 1 条 warning，另 1 条 note | 同 17.0 那一条 |

该日志里 `WebSampleBufferVideoRendering.h:35` 出现 10 次，其中 5 次 `warning:`、0 次 `error:`；`grep -c ' error: '` 得 1，那一条是第 162511 行的 `RELEASE_LOG_ERROR` 源码文本，不是编译错误。

18.3.1 树 `WebSampleBufferVideoRendering.h:35` 与 626 树 `:33` 是同一行声明（18.3.1 树在该 protocol 里多了 `resetUpcomingSampleBufferPresentationTimeExpectations` 与 `prerollDecodeWithCompletionHandler:`），`WebAVSampleBufferListener.mm:63` 与 626 树 `:56` 是同一个位置，即 `#if HAVE(AVSAMPLEBUFFERVIDEORENDERER)` 段内的第二条诊断。两棵树的表达式形态不同：18.3.1 树写 `dynamic_objc_cast<AVSampleBufferVideoRenderer>(object, PAL::getAVSampleBufferVideoRendererClass())`，626 树写 `is_objc<AVSampleBufferVideoRenderer>(object)`。

差别的来源在仓库根的 `Configurations/CommonBase.xcconfig`。626 树 `:119` 的 `WK_COMMON_WARNING_CFLAGS` 带 `-Werror=unguarded-availability`，`:120` 把它汇总进 `WARNING_CFLAGS`；18.3.1 树 `:62`、`:63` 是同样的两个变量。把两行按词拆成集合求差，626 树多出四个选项：

```
-Werror=unguarded-availability  -Wpointer-to-int-cast  -Wunused-but-set-variable  -Wthread-safety
```

其余词相同，`-Wvla` 的差别只在 18.3.1 树写成 `-Wvla;` 结尾。这四个选项里只有 `-Werror=unguarded-availability` 影响本节这批诊断。18.3.1 树收到的是同一批诊断，只是从未被升级成错误；626 树上这三条诊断一旦出现就终止编译。

同一次 run `48939417381` 的日志提供了最直接的对照。三个 target 各取一条 `CompileC`，其命令行的实际内容如下（`CompileC` 行之后第二行，即日志里以 `    /Users/runner` 开头的那一行；数字是命令行里第几个词）：

| target | `CompileC` 行 / 命令行行 | `-Werror=unguarded-availability` | `-Wno-error=unguarded-availability` | 不带组名的 `-Wno-error` | 结果 |
| --- | --- | --- | --- | --- | --- |
| WebCore | 134713 / 134715 | 第 135 个词 | 无 | 第 166、173 个词 | 3 条 error |
| WebGPU | 109932 / 109934 | 第 120 个词 | 第 150 个词 | 第 151、156 个词 | 120 条 warning |
| ANGLE | 48928 / 48930 | 第 97 个词 | 第 108 个词 | 第 114 个词 | 32 条 warning |

WebCore 那一行只有组级 `-Werror` 与两个不带组名的 `-Wno-error`，没有 `-Wno-error=unguarded-availability`；另外两个 target 都有。

WebGPU 与 ANGLE 的降级来自 `ios27-webgpu-unguarded-availability.patch` 与 `ios27-angle-unguarded-availability.patch`，作业日志第 2121、2126 行记录了 `APPLIED`；WebCore 那次没有对应的降级补丁。日志里 152 条 `-Wunguarded-availability-new` 警告全部来自这两个 target，`Source/WebCore/` 路径 0 条。

这个对照同时说明降级必须写组名。本机用 `clang 23.1.7` 验证过标志顺序的作用：

```bash
printf '#if FOO\nint a;\n#endif\nint b;\n' > t.c
clang -Werror=undef -c t.c -o o1.o                          # rc=1，error
clang -Werror=undef -Wno-error -c t.c -o o2.o               # rc=1，仍是 error
clang -Werror=undef -Wno-error=undef -c t.c -o o3.o         # rc=0，降为 warning
```

不带组名的 `-Wno-error` 只清除全局的 `-Werror`，撤销不了 `-Werror=<group>`；要撤销某一组必须写 `-Wno-error=<group>`。WebCore 的编译行正好是「组级 `-Werror` 加两个不带组名的 `-Wno-error`」，所以三条诊断照报。

与这条补丁配套的还有 `patches/ios16-webcore-unguarded-availability-downgrade.patch`（由 M73 在另一条分支上创建，本分支不包含它），它往 `Source/WebCore/Configurations/Base.xcconfig:90` 追加 `-Wno-error=unguarded-availability`，把 WebCore 工程里其余这批诊断降回警告，写法与上面两条 `ios27-*` 补丁相同。

18.3.1 树另有一处结构差异，与诊断无关但影响补丁能否套用：它把 `readyForDisplay` 的声明、观察者注册与回调整段收进 `#if HAVE(AVSAMPLEBUFFERDISPLAYLAYER_READYFORDISPLAY)`。声明在 `WebAVSampleBufferListener.mm:43-48`（自带 `getter=isReadyForDisplay` 的分类声明），注册在 `:132-136`，回调在 `:254-270`，`:261` 是 `BOOL isReadyForDisplay = [layer isReadyForDisplay];`。这个宏在 18.3.1 树 `Source/` 与 `WebKitLibraries/` 里都没有 `#define`（`grep -rn 'define HAVE_AVSAMPLEBUFFERDISPLAYLAYER_READYFORDISPLAY'` 得 0），`grep -rn 'HAVE(AVSAMPLEBUFFERDISPLAYLAYER_READYFORDISPLAY)'` 得 8 处引用、0 处定义，626 树全树 0 次出现。这一段在 18.3.1 树上不参与编译，靠的是一个在本树没有定义的宏，不构成可移植的判据，补丁不能照抄。

## 5. 把 SDK 版本判据换成部署目标判据的依据

626 树在 CI 上用 27.2 SDK，`__IPHONE_OS_VERSION_MAX_ALLOWED` 恒为 `270200`，任何 `>= 170000` 的比较都成立。照抄 18.3.1 的守卫后宏仍为 1，第二条错误不会消失。

本地用 `clang -E -P` 对两段切片的宏取值做过验证，工具链是 `clang 23.1.7`，`PLATFORM(IOS)` 置 1、其余平台置 0、`__IPHONE_OS_VERSION_MIN_REQUIRED` 置 `160100`，用 `#ifdef` 探针读结果：

| 切片 | 用到的常量 | 取值 | 探针 |
| --- | --- | --- | --- |
| 18.3.1 树的 `MAX_ALLOWED` 形状 | `__IPHONE_OS_VERSION_MAX_ALLOWED` | `180500` | 1 |
| 同一形状，SDK 换成 27.2 | `__IPHONE_OS_VERSION_MAX_ALLOWED` | `270200` | 1 |
| 本补丁的 `MIN_REQUIRED` 形状 | `__IPHONE_OS_VERSION_MIN_REQUIRED` | `160100` | 0 |

前两行说明照抄 18.3.1 在任何一版 SDK 下都不能关掉宏，第三行说明改用 `MIN_REQUIRED` 才能在 16.1 目标上关掉它。

仓库内已有两处文档写过同样的区分：`docs/ios17-api-audit.md:39` 与 `docs/ios16-runtime-dependency-audit.md:275` 都把 `__IPHONE_OS_VERSION_MAX_ALLOWED` 记为 SDK 版本；工作流里 `180500 under the 18.5 SDK` 这处注释（`.github/workflows/build-webkit.yml` 里搜该短语，全文只此一处）是同一读法。

把 `MIN_REQUIRED` 置 `160100` 代入补丁的新条件，五支逐一为假：`PLATFORM(MAC)` 为假；`PLATFORM(IOS)` 为真但 `160100 >= 170000` 为假；`PLATFORM(APPLETV)`、`PLATFORM(WATCHOS)`、`PLATFORM(VISION)` 都为假。宏不定义，`HAVE(AVSAMPLEBUFFERVIDEORENDERER)` 取假，第二条诊断消失，第 3 节列出的另外 10 处引用一并从编译集合中退出。

## 6. 补丁在九个文件中修改了三十个代码块

`patches/ios16-avsamplebuffer-video-renderer-gate.patch` 中 `grep -c '^diff --git'` 得 9，`grep -c '^@@'` 得 30。

| 文件 | hunk | 改动 | 针对的错误 |
| --- | --- | --- | --- |
| `Source/WTF/wtf/PlatformHave.h` | `@@ -1540,1 +1540,11 @@` | 把无条件的 `#if !defined(...) && PLATFORM(COCOA)` 换成五平台的 `__*_OS_VERSION_MIN_REQUIRED` 条件 | 第二条 |
| `Source/WebCore/platform/graphics/cocoa/WebSampleBufferVideoRendering.h` | `@@ -32,0 +33,5 @@`、`@@ -33,0 +39,1 @@` | 在 `:33` 的声明前插四行中文注释与 `ALLOW_NEW_API_WITHOUT_GUARDS_BEGIN`，在声明之后插 `_END` | 第一条 |
| `Source/WebCore/PAL/pal/cocoa/AVFoundationSoftLink.h` | `@@ -451,1 +451,1 @@` | 用 `SOFT_LINK_CONSTANT_MAY_FAIL_FOR_HEADER` 声明可选通知名 | 运行时查找 |
| `Source/WebCore/PAL/pal/cocoa/AVFoundationSoftLink.mm` | `@@ -311,1 +311,1 @@` | 用 `SOFT_LINK_CONSTANT_MAY_FAIL_FOR_SOURCE_WITH_EXPORT` 定义并导出查找函数 | 运行时查找 |
| `Source/WebCore/platform/graphics/avfoundation/WebAVSampleBufferListener.mm` | `@@ -124,1 +124,2 @@`、`@@ -140,1 +141,2 @@`、`@@ -249,1 +251,4 @@` | 注册与移除就绪通知前检查符号，回调中以 `NO` 为默认值，仅在 `@available(iOS 17.4, *)` 成立时读取属性 | 运行时查找与第三条 |
| `Source/WebCore/platform/graphics/avfoundation/objc/LocalSampleBufferDisplayLayer.mm` | `@@ -446,0 +447,3 @@`、`@@ -457,0 +461,1 @@` | 用 `ALLOW_NEW_API_WITHOUT_GUARDS` 包住 `RetainPtr<AVVideoPerformanceMetrics>` 那个 lambda 的声明行与结尾 | 预防，未在 CI 出现 |
| `Source/WebCore/platform/graphics/cocoa/VideoMediaSampleRenderer.h` | `@@ -94,3 +94,1 @@` | 删掉 `changeRenderer` 声明前后的 `#if HAVE(AVSAMPLEBUFFERVIDEORENDERER)` 与 `#endif`，声明变成无条件 | 见下文「把 changeRenderer 移出宏门」 |
| `Source/WebCore/platform/graphics/cocoa/VideoMediaSampleRenderer.mm` | 见下方分项 | 见下方分项 | 第一条、预防与运行时正确性 |
| `Source/WebCore/platform/graphics/avfoundation/AudioVideoRendererAVFObjC.h` | `@@ -340,0 +341,3 @@`、`@@ -341,0 +345,1 @@`、`@@ -342,0 +347,1 @@`、`@@ -343,0 +349,1 @@` | 用同样的宏包住 `RetainPtr<AVSampleBufferVideoRenderer>` 与 `Vector<RetainPtr<AVSampleBufferVideoRenderer>>` 两个成员声明，两行中文注释加上两对起止标记 | 预防，未在 CI 出现 |

`VideoMediaSampleRenderer.mm` 的十五个 hunk 分成四组：

| hunk | 改动 |
| --- | --- |
| `@@ -82,0 +83,3 @@`、`@@ -85,2 +87,0 @@`、`@@ -87,0 +89,1 @@`、`@@ -89,0 +92,1 @@` | 改写 `isRendererThreadSafe`：删掉 `if (!renderering) return true;` 两行早退，两个宏分支各补一行 `UNUSED_PARAM(renderering);`，函数只按宏返回常量 |
| `@@ -157,0 +161,1 @@`、`@@ -158,0 +163,2 @@`、`@@ -166,0 +173,1 @@`、`@@ -169,0 +177,6 @@`、`@@ -182,0 +196,1 @@`、`@@ -199,1 +213,5 @@`、`@@ -200,0 +219,1 @@` | 把 `#endif` 上移到 `videoRendererFor` 的闭括号之后，`changeRenderer` 因此无条件编译；函数体分成公共段与两段宏分叉 |
| `@@ -454,0 +474,2 @@`、`@@ -455,0 +477,1 @@` | 用同样的宏包住 `[renderer videoPerformanceMetrics]` 那行点语法访问 | 预防，未在 CI 出现 |
| `@@ -1138,0 +1161,2 @@`、`@@ -1139,0 +1164,1 @@` | 同上，包住 `RetainPtr metrics = [renderer videoPerformanceMetrics];` |

`AudioVideoRendererAVFObjC.mm` 不在本补丁的修改范围内。该文件里 `return videoRenderer->changeRenderer(renderer)->whenSettled(...)` 这一处调用保持 626 树原样，`changeRenderer` 被移出宏门之后它在宏为 0 时也能编译。

### 把 changeRenderer 移出宏门

626 树 `VideoMediaSampleRenderer.mm:148` 的 `#if HAVE(AVSAMPLEBUFFERVIDEORENDERER)` 一直开到 `:200`，把 `videoRendererFor` 与 `changeRenderer` 两个函数一起罩住。宏为 0 时这段整体消失，而 `changeRenderer` 是把新渲染器交给监听器、并写入 `m_displayLayer` 的唯一位置，宏为 0 时它必须仍然存在。

补丁的三步做法：

1. `VideoMediaSampleRenderer.h:94` 前后那对 `#if` / `#endif` 删掉，声明无条件。
2. `VideoMediaSampleRenderer.mm` 在 `videoRendererFor` 的闭括号之后（626 原 `:157`）补一个 `#endif`，宏只罩住 `videoRendererFor`。
3. `changeRenderer` 的函数体保留公共段，把只属于一种宏形态的两段分叉出去：
   - 判定段：宏 1 保留 `RetainPtr videoRenderer = videoRendererFor(renderer);` 与 `std::exchange(m_mainRenderer, videoRenderer) == videoRenderer`；宏 0 没有 `m_mainRenderer` 与 `m_renderer`，改为 `if (previousRenderer == renderer)`，因为 `renderer()` 那时读的就是 `m_displayLayer`。
   - 尾部段：宏 1 保留原有的 `invokeAsync(dispatcher(), ...)` 整块；宏 0 直接返回 `GenericPromise::createAndResolve()`，因为 `m_rendererIsThreadSafe` 恒为 false，`dispatcher()` 是主线程派发器，接管在公共段已经同步完成。
   - 公共段包含 `ALWAYS_LOG`、`assertIsMainThread()`、`previousRenderer` 的取值、监听器的 `stopObservingVideoRenderer` / `beginObservingVideoRenderer`、`m_displayLayer` 赋值，以及 `!isUsingDecompressionSession() && previousRenderer` 那对 `flush` / `stopRequestingMediaData`。

`isRendererThreadSafe` 的改写与这条移出同时进行。626 原函数在宏分支之前先判 `if (!renderering) return true;`，于是以 nil 构造的对象在宏 0 下仍被记成线程安全，`dispatcher()` 返回 `queueSingleton()`；这时 `changeRenderer` 在主线程写 `m_displayLayer`，`decodedFrameAvailable` 又经 `rendererOrDisplayLayer()` 在工作队列上读它，两边跨线程读写同一个 `RetainPtr`，断言开启的构建还会撞上 `rendererOrDisplayLayer()` 里的 `assertIsMainThread()`。改写后结论只由宏决定，宏 0 下无论构造时传什么，`dispatcher()` 都是主线程派发器。

`ALLOW_NEW_API_WITHOUT_GUARDS_BEGIN` 的定义在 `Source/WTF/wtf/Compiler.h:543`：

```c
#define ALLOW_NEW_API_WITHOUT_GUARDS_BEGIN IGNORE_CLANG_WARNINGS_BEGIN("unguarded-availability-new")
#define ALLOW_NEW_API_WITHOUT_GUARDS_END IGNORE_CLANG_WARNINGS_END
```

它在 626 树 `Source/` 里已被 12 个 `.mm` 文件使用：`LanguageCocoa.mm`、`CDMInstanceFairPlayStreamingAVFObjC.mm`、`MediaPlayerPrivateAVFoundationObjC.mm`、`MediaPlayerPrivateMediaSourceAVFObjC.mm`、`VideoPresentationInterfaceAVKitLegacy.mm`、`ScreenCaptureKitCaptureSource.mm`、`CookieCocoa.mm`、`PaymentSetupConfigurationCocoa.mm`、`WebPaymentCoordinatorProxyCocoa.mm`、`WKWebViewMac.mm`、`ViewGestureControllerIOS.mm`、`WKAppKitGestureController.mm`。`Source/` 全树的 `.h` 文件里只有 `Compiler.h:543-544` 这一处出现该名字，那是它自己的定义；`Source/WebCore` 的 `.h` 文件里一处都没有。本补丁是仓库里第一次在头文件使用这组宏。

`AudioVideoRendererAVFObjC.h` 的四个 hunk 落在 626 原 `:340`、`:341`、`:342`、`:343` 四行之后：`:341` 前面插两行中文注释与 `ALLOW_NEW_API_WITHOUT_GUARDS_BEGIN`，`:341` 之后插 `_END`，`:343` 前面再插 `_BEGIN`，`:343` 之后插 `_END`。两行成员声明 `m_sampleBufferVideoRenderer` 与 `m_expiringSampleBufferVideoRenderers` 本身不动，`:48` 的 `OBJC_CLASS AVSampleBufferVideoRenderer;` 前置声明不在这四个 hunk 的范围内。补丁作者判断模板实参点名该类型会触发诊断，本分支没有编译验证。

### 监听器只在系统提供显示层就绪通知名时注册和移除观察者

本机 iOS 16.2 SDK 的 `System/Library/Frameworks/AVFoundation.framework/AVFoundation.tbd` 未列出 `AVSampleBufferDisplayLayerReadyForDisplayDidChangeNotification`。这份文件列出 SDK 的导出符号，不能据此判定每台设备的实际导出。626 树 `WebAVSampleBufferListener.mm:124,140` 在注册和移除时都要先求出通知名。`Source/WTF/wtf/cocoa/SoftLinking.h:546-561` 的必需常量读取函数在 `dlsym` 查找失败时触发 `RELEASE_ASSERT_WITH_MESSAGE`，回调里的版本检查无法保护这两处读取。

18.3.1 树的 `AVFoundationSoftLink.h:413`、`AVFoundationSoftLink.mm:299` 使用可选常量，`WebAVSampleBufferListener.mm:132-136,152-156` 在两处读取前都调用 `PAL::canLoad_AVFoundation_AVSampleBufferDisplayLayerReadyForDisplayDidChangeNotification()`。626 补丁沿用这两项做法，保留 626 的 `Singleton()` 取值函数后缀。626 树 `SoftLinking.h:580-612` 生成的 `canLoad` 函数在首次调用时查找符号并缓存结果，成功时还会保存通知名供取值函数读取。

查找失败时，监听器跳过这一对操作，不向通知中心传入空名称。查找成功时，监听器仍用原来的 `renderer` 和 `layerReadyForDisplayChanged:` 注册，并按同一名称和对象移除。其余四条视频通知不受影响。回调仍单独检查 `@available(iOS 17.4, *)`，在属性可用时读取 `[layer isReadyForDisplay]`，低版本保留 `NO`。通知名的可用性检查没有引入警告抑制。

## 7. 未在 CI 出现的抑制没有编译读数

这是本补丁最需要说清的部分。该 run 的 `build.log` 里 `LocalSampleBufferDisplayLayer.o`、`VideoMediaSampleRenderer.o`、`AudioVideoRendererAVFObjC.o` 各出现 0 次，构建停在 `WebAVSampleBufferListener.o` 之前那批单元。所以：

- `LocalSampleBufferDisplayLayer.mm` 的 lambda 返回类型（补丁在 626 原 `:446` 之后插三行、`:457` 之后插一行）是否真的报诊断，没有 CI 读数。
- `VideoMediaSampleRenderer.mm` 的两处 `videoPerformanceMetrics` 点语法访问（补丁在 626 原 `:454` 之后插两行、`:455` 之后插一行，在 `:1138` 之后插两行、`:1139` 之后插一行）是否真的报诊断，没有 CI 读数。
- `AudioVideoRendererAVFObjC.h` 的两处成员声明是头文件内容，会被所有 include 它的单元带进来；`WebAVSampleBufferListener.mm` 的 include 链里是否包含它，本分支没有单独核对。
- `isRendererThreadSafe` 与 `changeRenderer` 那十一个 hunk 改的是运行时代码，不产生诊断抑制；宏为 0 时那两条 `return` 与两段分叉能否编译，本分支没有编译读数。

这些改动都没有 CI 编译读数。本分支能确认的是它们不引入明显的编译错误：宏在 `Compiler.h` 已存在，`IGNORE_CLANG_WARNINGS_BEGIN` 的展开在 `Compiler.h` 里有既有用例，`isRendererThreadSafe` 的两种宏取值用预处理展开核对过（见第 8 节）。`changeRenderer` 的宏 0 形态只做过文本比对，它能否编译要等补丁落到 626 树上跑一次完整构建才能有读数。

## 8. 本分支的实测：判据、应用与叠加

工作流根据未打补丁的树中的宏定义判定是否需要补丁。`.github/workflows/build-webkit.yml` 里 `ref_needs_avsamplebuffer_video_renderer_gate=0` 初始化该标志，随后 `PlatformHave.h` 存在时由 `awk` 块读出 `#define HAVE_AVSAMPLEBUFFERVIDEORENDERER 1` 上方的最近 `#if` 区间，区间非空且不含 `__IPHONE_OS_VERSION_MAX_ALLOWED` 时把该标志置 1；回显行是 `echo "the AVSampleBufferVideoRenderer gate patch is required in ${WEBKIT_REF}: ${ref_needs_avsamplebuffer_video_renderer_gate}"`；补丁无法应用时由 `case` 臂 `ios16-avsamplebuffer-video-renderer-gate.patch)` 里的 `if [ "$ref_needs_avsamplebuffer_video_renderer_gate" != 1 ]` 检查该值。

| 树 | `#define` 行 | 最近的 `#if` 行 | 块内容 | flag |
| --- | --- | --- | --- | --- |
| 626 树 | `:1541` | `:1540` | `#if !defined(HAVE_AVSAMPLEBUFFERVIDEORENDERER) && PLATFORM(COCOA)` | 1 |
| 18.3.1 树 | `:1745` | `:1739` | 五行，含 `__IPHONE_OS_VERSION_MAX_ALLOWED` 等 | 0 |

复算（判据里写的是 `WebKit/Source/WTF/wtf/PlatformHave.h`，所以要把树按工作流的布局挂到 `WebKit/` 下）：

```bash
for tree in /home/real186/project/ipad-pro-m2/.tmp626 /home/real186/project/ipad-pro-m2/.tmp183/wk183; do
  d=$(mktemp -d); ln -s "$tree" "$d/WebKit"; cd "$d"
  block=$(awk '{ line[++n] = $0 } END {
      for (i = 1; i <= n; i++)
        if (line[i] ~ /^[[:space:]]*#define[[:space:]]+HAVE_AVSAMPLEBUFFERVIDEORENDERER[[:space:]]+1/) { d = i; break }
      if (!d) exit 0
      j = d - 1
      while (j >= 1 && line[j] !~ /^[[:space:]]*#if/) j--
      if (j < 1) exit 0
      for (i = j; i < d; i++) print line[i]
    }' WebKit/Source/WTF/wtf/PlatformHave.h)
  printf '%s\n' "$block" | grep -q '__IPHONE_OS_VERSION_MAX_ALLOWED' && echo "$tree flag=0" || echo "$tree flag=1"
done
```

读数是 626 树 `flag=1`、18.3.1 树 `flag=0`。判据只看文件内容，所以一个 tag 与一个 sha 对同一棵树给出同一答案。

`case` 臂的语义：`git apply --check` 失败时进入该臂；flag 为 1 打印 `REQUIRED PATCH DOES NOT APPLY` 并 `exit 1`，flag 为 0 打印 `<ref> already conditions HAVE_AVSAMPLEBUFFERVIDEORENDERER on a version` 并跳过。`--check` 成功时补丁直接应用，不经过这个臂。工作流在 `for p in patches/*.patch` 循环里按顺序应用补丁，并用 `git -C WebKit apply --check --unidiff-zero -v "$PWD/$p"` 判断能否应用。

补丁层面的实测：用工作流的同一条命令 `git apply --check --unidiff-zero` 在两棵未打补丁的树上试。

```bash
P=<仓库根>/patches/ios16-avsamplebuffer-video-renderer-gate.patch
cd /home/real186/project/ipad-pro-m2/.tmp626 && git apply --check --unidiff-zero "$P"; echo "626 rc=$?"
cd /home/real186/project/ipad-pro-m2/.tmp183/wk183 && git apply --check --unidiff-zero "$P"; echo "183 rc=$?"
```

`<仓库根>` 指本分支的检出，补丁就是它的 `patches/ios16-avsamplebuffer-video-renderer-gate.patch`。

626 树返回 0。18.3.1 树返回 1，两个 `AVFoundationSoftLink` 文件已经使用可选常量，`WebAVSampleBufferListener.mm` 已经检查通知名；`PlatformHave.h`、`AudioVideoRendererAVFObjC.h` 和两个 `VideoMediaSampleRenderer` 文件也不适用。执行工作流中的判定和 `case` 片段时，18.3.1 树输出 `already conditions HAVE_AVSAMPLEBUFFERVIDEORENDERER on a version`，跳过整张补丁。

626 树另有 7 张补丁修改同一批文件。`ios16-avfoundation-softlink-availability` 先在两个 `AVFoundationSoftLink` 文件中标注类的可用性，本补丁随后修改通知常量。其余补丁为 `ios16-cm-tagged-buffer-group-decode`（`VideoMediaSampleRenderer.mm`）、`ios16-cm-tagged-buffer-group-gate`、`ios16-corecrypto-curve25519-inline`、`ios16-platform-have-deployment-gates`（三者都改 `PlatformHave.h`）、`ios18-public-sdk-avplayerlayer-metrics`（`LocalSampleBufferDisplayLayer.mm`）、`ios18-public-sdk-videoperformancemetrics`（`VideoMediaSampleRenderer.mm`）。在独立的 626 目标文件副本中按字母序逐张检查并应用，8 张均成功。叠加后 `WebAVSampleBufferListener.mm:124,141` 分别检查注册和移除条件。`VideoMediaSampleRenderer.mm` 的 `#if !PLATFORM(WATCHOS)` 位于 `:473`，`#if PLATFORM(WATCHOS) || PLATFORM(IOS_FAMILY)` 位于 `:1159`。

在 Linux 上用 `clang++ -std=c++20 -Wall -Werror -fblocks -rdynamic` 编译临时 Objective-C++ 样例，取叠加后五条视频通知的 PAL 声明、定义、注册和移除语句，使用 626 的 `SoftLinking.h:541-612`，用本地通知中心替身计数。两个独立进程均通过 `dlsym` 查找符号，分别不导出和导出就绪通知名：

| 进程导出就绪通知名 | 就绪通知注册 / 移除 | 其余四条注册 / 移除 | 退出码 |
| --- | --- | --- | --- |
| 否 | 0 / 0 | 4 / 4 | 0 |
| 是 | 1 / 1 | 4 / 4 | 0 |

另用 iOS 16.2 SDK 的 Foundation 与 AVFoundation 头文件对五条通知的声明、定义和监听语句执行 `clang++ -target arm64e-apple-ios16.1 -std=c++20 -fblocks -Wall -Werror -Werror=unguarded-availability -fsyntax-only`，语法检查通过。检查范围不含回调中的 iOS 17.4 属性，未运行 iOS 上的 AVFoundation，也未构建完整 WebCore。

`#if !PLATFORM(WATCHOS)` 从 626 原 `:454` 推到 `:473` 是本补丁自身的净增行数决定的。本补丁在 `VideoMediaSampleRenderer.mm` 上有 15 个 hunk，落在 `:454` 之前的 11 个分两组：`isRendererThreadSafe` 一带四个 hunk（`@@ -82,0 +83,3 @@` 净 +3、`@@ -85,2 +87,0 @@` 净 -2、`@@ -87,0 +89,1 @@` 与 `@@ -89,0 +92,1 @@` 各 +1）合计 +3；`changeRenderer` 一带七个 hunk（`@@ -157`、`@@ -158`、`@@ -166`、`@@ -169`、`@@ -182`、`@@ -199`、`@@ -200`）分别 +1、+2、+1、+6、+1、+4、+1，合计 +16。两组相加 19，`:454` 那一行本身因此被推到 `:473`；随后 `@@ -454,0 +474,2 @@` 与 `@@ -455,0 +477,1 @@` 在它之后插三行，不影响它自己。`:1135` 推到 `:1157` 同理，`:1135` 之前的 13 个 hunk 累计净增 22 行（上面 19 行再加 `:454` 与 `:455` 那两块的 3 行），`:1138` 与 `:1139` 两处在它之后，不改变它的位置。`ios16-cm-tagged-buffer-group-decode` 的 `@@ -1038,6 +1038,7 @@` 与 `@@ -1062,6 +1063,7 @@` 各插一行且都在 `:1135` 之前，于是再 +2 到 `:1159`，它自己的 `@@ -1182` 与 `@@ -1190` 两处在 `:1135` 之后。`ios18-public-sdk-videoperformancemetrics` 那一行零上下文替换不改变任何行位置。

其中 `ios18-public-sdk-videoperformancemetrics.patch` 值得单独说明，因为它的 hunk 头是 `@@ -463,1 +463,1 @@`，而 `463` 是 18.3.1 树的行号：18.3.1 树 `VideoMediaSampleRenderer.mm` 有四处 `#if PLATFORM(WATCHOS)`，分别在 `:463`、`:474`、`:485`、`:496`；626 树同样的行只有一处，在 `:1135`，两棵树相差 672 行。626 树未打补丁时 `:463` 是 `if (!protectedThis)`、`:460` 是 `++m_pendingSamplesCount;`，与 `#if PLATFORM(WATCHOS)` 无关；这正是零上下文 hunk 的风险所在：hunk 头指到的位置在这棵树上是一段不相干的代码，`git apply` 只能靠内容搜索往前找。本补丁在它之前的 13 个 hunk 合计净增 22 行，把 `:463` 推到 `:485`、`:460` 推到 `:482`，`:1135` 推到 `:1157`，三个落点与 hunk 头里的 463 都不重合。

用 626 树该文件的副本做过三组对照（`git apply --check --unidiff-zero` 加实际应用），三组的 `--check` 都返回 0：

| 变体 | 树里 `#if PLATFORM(WATCHOS)` 的处数与位置 | 实际落点 |
| --- | --- | --- |
| 未施加本补丁 | 1 处，`:1135` | `:1135` |
| 施加本补丁，不增同名行 | 1 处，`:1157` | `:1157` |
| 施加本补丁，并在 `:701` 再放一处同名行 | 2 处，`:701` 与 `:1158` | `:701`（改错了，`:1158` 原处未动） |

第二行的 `:1157` 是本补丁单独应用后的落点，`:1159` 是再叠加 `ios16-cm-tagged-buffer-group-decode` 后的落点，两个数都对，区别在有没有叠那张补丁。第三组首先是实测：在副本的 `:701` 插入一行逐字相同的 `#if PLATFORM(WATCHOS)` 后再应用，`git apply` 报「块 #1 成功应用于 701（偏移 238 行）」，把 `:701` 那行改成了 `#if PLATFORM(WATCHOS) || PLATFORM(IOS_FAMILY)`，`:1158` 那一处原样未动。

第三组是真实风险：`git apply` 先按 hunk 头行号找，找不到再逐行偏移搜索；搜索半径内一旦有多处同内容，它会命中离原行号最近的那一处。当前两棵树上 `#if PLATFORM(WATCHOS)` 的形态并不唯一（18.3.1 树四处，626 树一处 `:1135` 加 `:454` 的 `#if !PLATFORM(WATCHOS)`），实际应用落在正确位置是因为搜索半径内没有第二处逐字相同的 `#if PLATFORM(WATCHOS)`。只要以后 626 树里出现第二处，或这条零上下文 hunk 的行号被别的补丁改到更靠近错误位置，它就会静默改错行而不报错。修法是给 `ios18-public-sdk-videoperformancemetrics.patch` 加有效上下文，或在应用循环里让这两条补丁互斥；这两处都不在本分支的修改范围内。

预处理层面另有一项读数。把补丁应用后的 `isRendererThreadSafe` 单独抽出，用 `clang -E -P`（`Debian clang version 23.1.7`）在两种宏取值下展开，`HAVE(x)` 直接给定 1 与 0，`UNUSED_PARAM(x)` 展开为 `((void)(x))`：

```bash
{ echo '#define HAVE(x) 1'; echo '#define UNUSED_PARAM(x) ((void)(x))'; cat a.mm; } > t1.mm
clang -E -P t1.mm    # ((void)(renderering)); return true;
```

宏为 0 时同一段展开成 `((void)(renderering)); return false;`。补丁删掉的两行早退（`if (!renderering)` 与 `return true;`）在应用后的文件里已不存在，所以结论与构造时传入的对象无关。这项读数覆盖 `isRendererThreadSafe` 的一个函数；`changeRenderer` 的宏 0 分支只做过文本比对，没有编译。

## 9. README 与索引

`README.md:448` 是补丁表里 `ios16-avsamplebuffer-video-renderer-gate` 那一行，`README.md:645-647` 是索引里 `ios16-avsamplebuffer-video-renderer-gate.md` 那一条。
