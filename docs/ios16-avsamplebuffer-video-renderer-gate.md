# 626 树在 16.1 部署目标下编译 AVSampleBufferVideoRenderer 相关代码的三条错误

本文说明 CI run `48939417381` 在 16.1 部署目标下编译 626 基线树时，`WebAVSampleBufferListener.o` 报出的三条 `-Wunguarded-availability-new` 错误的来源，`patches/ios16-avsamplebuffer-video-renderer-gate.patch` 六个文件八个 hunk 各自改掉哪一处，以及工作流按什么条件决定跳过这条补丁。行号取自 `/home/real186/project/ipad-pro-m2/.tmp626`（下称 626 树，HEAD `2c78fb2b07`）与 `/home/real186/project/ipad-pro-m2/.tmp183/wk183`（下称 18.3.1 树，HEAD `1b670a0c03`）两棵未打补丁的检出，以及该 run 的 `build-diagnostics` artifact 里的 `build.log`。

## 1. 三条错误同属一个编译单元，全部落在 target WebCore

该 run 的 `Build` 步骤从 `06:17:07` 开始，`07:04:26` 打出 `** BUILD FAILED **`。完整 `build.log` 共 134895 行，`grep -c ' error: '` 得 3，`** BUILD FAILED **` 在第 134889 行。三条错误的原文、行号与列号如下：

| `build.log` 行 | 位置 | 诊断 |
| --- | --- | --- |
| 134717 | `WebSampleBufferVideoRendering.h:33:13` | `'AVVideoPerformanceMetrics' is only available on iOS 17.4 or newer [-Werror,-Wunguarded-availability-new]` |
| 134731 | `WebAVSampleBufferListener.mm:56:17` | `'AVSampleBufferVideoRenderer' is only available on iOS 17.0 or newer [-Werror,-Wunguarded-availability-new]` |
| 134745 | `WebAVSampleBufferListener.mm:249:37` | `'isReadyForDisplay' is only available on iOS 17.4 or newer [-Werror,-Wunguarded-availability-new]` |

三条都在同一个 `CompileC` 里：`.../WebCore.build/Release-iphoneos/WebCore.build/Objects-normal/arm64e/WebAVSampleBufferListener.o`，源文件 `WebAVSampleBufferListener.mm`，`(in target 'WebCore' from project 'WebCore')`。命令行带 `-target arm64e-apple-ios16.1`，工具链是 `Xcode_27.2.app` 配 `iPhoneOS27.2.sdk`。

三条错误的 note 行给出同一个部署目标读数 `but the deployment target is iOS 16.1.0`。复算：

```bash
B=/home/real186/project/ipad-pro-m2/.tmp/m72-ci/diag/build.log
grep -c ' error: ' "$B"                              # 3
grep -n ' error: ' "$B" | cut -d: -f1                # 134717 134731 134745
grep -c 'but the deployment target is iOS 16.1.0' "$B"
```

`build.log` 里 `CompileC` 共 3742 条，`WebAVSampleBufferListener.o` 出现 3 次（一个 `CompileC` 行加两处诊断路径），而 `LocalSampleBufferDisplayLayer.o`、`VideoMediaSampleRenderer.o`、`AudioVideoRendererAVFObjC.o` 各出现 0 次。构建在编到这三个单元之前就已经失败，这一点决定了本补丁的后半部分在 CI 上没有观测读数（见第 7 节）。

## 2. 三条诊断的共同前提是部署目标，宏只决定第二条能否被编到

三条诊断都来自同一件事：在 16.1 部署目标下书写 iOS 17 才可用的类型或方法。三处的预处理位置并不相同，这一点决定补丁为什么必须同时改宏与改调用点。

第三条错误的属性声明不在 WebKit 源码里，而在 SDK 头文件 `AVSampleBufferDisplayLayer.h:60`：

```objc
@property (nonatomic, readonly, getter=isReadyForDisplay) BOOL readyForDisplay API_AVAILABLE(macos(14.4), ios(17.4), tvos(17.4), visionos(1.1)) API_UNAVAILABLE(watchos);
```

`:33` 的 protocol 声明与 `:249` 的调用点都在无条件代码里。626 树 `WebSampleBufferVideoRendering.h` 的 `:30` 是 `@protocol WebSampleBufferVideoRendering`，`:33` 是 `- (nullable AVVideoPerformanceMetrics *)videoPerformanceMetrics;`，两者之前最近的 `#if` 在文件更外层（`#pragma once` 与 import 之后直接进入 `NS_ASSUME_NONNULL_BEGIN`）；`WebAVSampleBufferListener.mm` 里 `:249` 之前最近的预处理指令是 `:58` 的 `#endif`（对应 `:55` 的 `#if HAVE(AVSAMPLEBUFFERVIDEORENDERER)`），也就是 `:249` 在任何 `#if` 之外。所以这两条诊断与 `HAVE_AVSAMPLEBUFFERVIDEORENDERER` 的取值无关，宏关掉也照报。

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

`AVSampleBufferVideoRenderer` 在 iOS 17.0 才可用（SDK 头 `AVSampleBufferVideoRenderer.h:57`）。宏关掉时整个 `#if` 段被预处理去掉，这一条随之消失。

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

两棵树在整个 `Source/` 里各只有这一处 `#define`，工作流也没有用 `-DHAVE_` 之类的命令行覆盖，所以 626 树的宏在 iOS 上恒为定义，`#if HAVE(AVSAMPLEBUFFERVIDEORENDERER)` 恒真。

该宏在 626 树共命中 11 行、三个文件：`WebAVSampleBufferListener.mm:55`；`VideoMediaSampleRenderer.h:94`、`:137`、`:202`；`VideoMediaSampleRenderer.mm:87`、`:123`、`:148`、`:1006`、`:1018`、`:1028`；`WebSampleBufferVideoRendering.h:44`。三条错误里只有第二条落在这批 `#if` 段内。

## 4. 18.3.1 树的同等错误靠两个额外开关避开，其中一个在树上没有定义

18.3.1 树的 protocol 在 `:30` 起，`:35` 是同一行 `videoPerformanceMetrics`，`:46-49` 是同样的 `#if HAVE(AVSAMPLEBUFFERVIDEORENDERER)` 分类块。三处中只有第二条与 626 树同形。

另两处 18.3.1 树把整段收进 `#if HAVE(AVSAMPLEBUFFERDISPLAYLAYER_READYFORDISPLAY)`：注册侧在 `WebAVSampleBufferListener.mm:132-136`，先判 `PAL::canLoad_AVFoundation_AVSampleBufferDisplayLayerReadyForDisplayDidChangeNotification()` 再注册；方法侧在 `:254-270`，整段包住，`:261` 就是 `BOOL isReadyForDisplay = [layer isReadyForDisplay];`。

这个宏在 18.3.1 树的 `Source/` 与 `WebKitLibraries/` 里都没有 `#define`（`grep -rn 'define HAVE_AVSAMPLEBUFFERDISPLAYLAYER_READYFORDISPLAY'` 得 0），`grep -rn 'HAVE(AVSAMPLEBUFFERDISPLAYLAYER_READYFORDISPLAY)'` 得 8 处引用、0 处定义。626 树整个文件里没有这个宏名。因此 18.3.1 树的 `:249` 对应段同样不参与编译，第三条错误在这棵树上不存在，靠的是一个在本树没有定义的宏，而不是一个可移植的判据。补丁不能抄这个开关。

## 5. 把 SDK 版本判据换成部署目标判据的依据

626 树在 CI 上用 27.2 SDK，`__IPHONE_OS_VERSION_MAX_ALLOWED` 恒为 `270200`，任何 `>= 170000` 的比较都成立。照抄 18.3.1 的守卫后宏仍为 1，第二条错误不会消失。

本地用 `clang -E -P` 对两棵树 `PlatformHave.h` 的切片做过验证：把 `PLATFORM(IOS)` 置 1、`__IPHONE_OS_VERSION_MAX_ALLOWED` 置 `270200`、`__IPHONE_OS_VERSION_MIN_REQUIRED` 置 `160100`，两棵树各自的切片都让 `#ifdef` 探针命中，也就是宏在两个形状下都为 1。这条读数说明照抄 18.3.1 不能解决问题，改用 `MIN_REQUIRED` 才能在 16.1 目标上关掉它。

仓库内已有两处文档写过同样的区分：`docs/ios17-api-audit.md:39` 与 `docs/ios16-runtime-dependency-audit.md:275` 都把 `__IPHONE_OS_VERSION_MAX_ALLOWED` 记为 SDK 版本；工作流 `:1596`、`:1684`、`:1713` 的 `180500 under the 18.5 SDK` 也是同一读法。

把 `MIN_REQUIRED` 置 `160100` 代入补丁的新条件，五支逐一为假：`PLATFORM(MAC)` 为假；`PLATFORM(IOS)` 为真但 `160100 >= 170000` 为假；`PLATFORM(APPLETV)`、`PLATFORM(WATCHOS)`、`PLATFORM(VISION)` 都为假。宏不定义，`HAVE(AVSAMPLEBUFFERVIDEORENDERER)` 取假，第二条诊断消失，该宏保护的另外 9 处引用一并从编译集合中退出。

## 6. 补丁的六个文件八个 hunk

`patches/ios16-avsamplebuffer-video-renderer-gate.patch` 改六个文件。逐条：

| 文件 | hunk | 改动 | 针对的错误 |
| --- | --- | --- | --- |
| `Source/WTF/wtf/PlatformHave.h` | `@@ -1540,3 +1540,13 @@` | 把无条件的 `#if !defined(...) && PLATFORM(COCOA)` 换成五平台的 `__*_OS_VERSION_MIN_REQUIRED` 条件 | 第二条 |
| `Source/WebCore/platform/graphics/cocoa/WebSampleBufferVideoRendering.h` | `@@ -33,1 +33,7 @@` | 在 `:33` 的声明两侧加 `ALLOW_NEW_API_WITHOUT_GUARDS_BEGIN` / `_END` | 第一条 |
| `Source/WebCore/platform/graphics/avfoundation/WebAVSampleBufferListener.mm` | `@@ -249,1 +249,5 @@` | 把 `[layer isReadyForDisplay]` 改成 `NO` 默认值加 `if (@available(iOS 17.4, *))` | 第三条 |
| `Source/WebCore/platform/graphics/avfoundation/objc/LocalSampleBufferDisplayLayer.mm` | `@@ -447,1 +447,4 @@`、`@@ -457,1 +457,2 @@` | 用 `ALLOW_NEW_API_WITHOUT_GUARDS` 包住 `RetainPtr<AVVideoPerformanceMetrics>` 那个 lambda 的声明行与结尾 | 预防，未在 CI 出现 |
| `Source/WebCore/platform/graphics/cocoa/VideoMediaSampleRenderer.mm` | `@@ -455,1 +455,4 @@`、`@@ -1139,1 +1139,4 @@` | 用同样的宏包住两处 `[renderer videoPerformanceMetrics]` | 预防，未在 CI 出现 |
| `Source/WebCore/platform/graphics/avfoundation/AudioVideoRendererAVFObjC.h` | `@@ -341,3 +341,9 @@` | 用同样的宏包住 `RetainPtr<AVSampleBufferVideoRenderer>` 与 `Vector<RetainPtr<AVSampleBufferVideoRenderer>>` 两个成员声明 | 预防，未在 CI 出现 |

`ALLOW_NEW_API_WITHOUT_GUARDS_BEGIN` 的定义在 `Source/WTF/wtf/Compiler.h:543`：

```c
#define ALLOW_NEW_API_WITHOUT_GUARDS_BEGIN IGNORE_CLANG_WARNINGS_BEGIN("unguarded-availability-new")
#define ALLOW_NEW_API_WITHOUT_GUARDS_END IGNORE_CLANG_WARNINGS_END
```

它在 626 树已被 9 个 `.mm` 文件使用（`grep -rl` 命中 `LanguageCocoa.mm`、`CDMInstanceFairPlayStreamingAVFObjC.mm`、`MediaPlayerPrivateAVFoundationObjC.mm`、`MediaPlayerPrivateMediaSourceAVFObjC.mm`、`VideoPresentationInterfaceAVKitLegacy.mm`、`ScreenCaptureKitCaptureSource.mm`、`CookieCocoa.mm`、`PaymentSetupConfigurationCocoa.mm`、`WebPaymentCoordinatorProxyCocoa.mm`），但 `Source/WebCore` 的 `.h` 文件里一处都没有（`grep -rln --include=*.h` 得 0）。本补丁是仓库里第一次在头文件使用这组宏。

`:249` 改法保留语义：低版本上 `AVSampleBufferDisplayLayerReadyForDisplayDidChangeNotification` 不会到来，`NO` 不会让回调提前触发；17.4 及以上仍读真实值。这里用 `@available` 而不是宏，是因为该方法在无条件代码里，宏能压掉诊断但会让 16.1 真的发送该消息，`@available` 保住了运行时安全。

`AudioVideoRendererAVFObjC.h` 的两行不在 `HAVE(...)` 里：`:48` 的 `OBJC_CLASS AVSampleBufferVideoRenderer;` 是前置声明，两个成员在 `:341` 与 `:343`。补丁作者判断模板实参点名该类型会触发诊断，本分支没有编译验证。

## 7. 未在 CI 出现的三处抑制没有编译读数

这是本补丁最需要说清的部分。该 run 的 `build.log` 里 `LocalSampleBufferDisplayLayer.o`、`VideoMediaSampleRenderer.o`、`AudioVideoRendererAVFObjC.o` 各出现 0 次，构建停在 `WebAVSampleBufferListener.o` 之前那批单元。所以：

- `LocalSampleBufferDisplayLayer.mm:447` 的 lambda 返回类型是否真的报诊断，没有 CI 读数。
- `VideoMediaSampleRenderer.mm:455`、`:1139` 是否真的报诊断，没有 CI 读数。
- `AudioVideoRendererAVFObjC.h:341`、`:343` 是头文件，会被所有 include 它的单元带进来；`WebAVSampleBufferListener.mm` 的 include 链里是否包含它，本分支没有单独核对。

这三处抑制的直接依据是补丁作者在别的分支上的判断。本分支能确认的是它们不会破坏编译：宏在 `Compiler.h` 已存在，`IGNORE_CLANG_WARNINGS_BEGIN` 的展开在 `Compiler.h` 里有既有用例。它们是否必要，要等补丁落到 626 树上跑一次完整构建才能有读数。

## 8. 本分支的实测：判据与应用结果

登记先于补丁落地：本分支的 `patches/` 里没有这条补丁（`ls patches/ | grep avsample` 为空），补丁由 M71 在另一条分支上创建。因此本分支能验证判据与 `case` 臂，不能验证编译效果。

判据读的是未打补丁的树的守卫块，不是 ref 名。`.github/workflows/build-webkit.yml:631` 初始化 `ref_needs_avsamplebuffer_video_renderer_gate=0`，`:903-921` 计算它，`:967` 回显，`:1150-1165` 是失败分支的 `case` 臂。awk 先找到 `#define HAVE_AVSAMPLEBUFFERVIDEORENDERER 1` 所在行，再向上找最近的 `#if`，把区间原样打印；块非空且不含 `__IPHONE_OS_VERSION_MAX_ALLOWED` 时置 1。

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

`case` 臂的语义：`git apply --check` 失败时进入该臂；flag 为 1 打印 `REQUIRED PATCH DOES NOT APPLY` 并 `exit 1`，flag 为 0 打印 `<ref> already conditions HAVE_AVSAMPLEBUFFERVIDEORENDERER on a version` 并跳过。`--check` 成功时补丁直接应用，不经过这个臂。

补丁层面的实测：把两棵树的相关文件复制成迷你 git 树，用工作流的同一条命令 `git apply --unidiff-zero` 应用。

```bash
P=/home/real186/project/ipad-pro-m2/WebKitPlayground/.tower/worktrees/wt-71/patches/ios16-avsamplebuffer-video-renderer-gate.patch
cd /home/real186/project/ipad-pro-m2/.tmp626 && git apply --check --unidiff-zero "$P"; echo "626 rc=$?"
cd /home/real186/project/ipad-pro-m2/.tmp183/wk183 && git apply --check --unidiff-zero "$P"; echo "183 rc=$?"
```

读数：`626 rc=0`、`183 rc=1`。18.3.1 树四处失败，`PlatformHave.h:1540`、`LocalSampleBufferDisplayLayer.mm:447`、`VideoMediaSampleRenderer.mm:455`，以及 `AudioVideoRendererAVFObjC.h: 没有那个文件或目录`（`find Source -name 'AudioVideoRenderer*'` 无命中）。两棵树执行后 `git status --porcelain | wc -l` 都是 0，`--check` 不落盘。

同一棵 626 树上还有 6 张补丁改到重叠文件。按字母序全部应用（`ios16-avsamplebuffer-video-renderer-gate`、`ios16-cm-tagged-buffer-group-decode`、`ios16-cm-tagged-buffer-group-gate`、`ios16-corecrypto-curve25519-inline`、`ios16-platform-have-deployment-gates`、`ios18-public-sdk-avplayerlayer-metrics`、`ios18-public-sdk-videoperformancemetrics`）实测七条全部 `APPLIED`，`VideoMediaSampleRenderer.mm` 的最终差异里 `#if PLATFORM(WATCHOS) || PLATFORM(IOS_FAMILY)` 落在原 `:1135` 那一处，`:454` 的 `#if !PLATFORM(WATCHOS)` 未被误改。

其中 `ios18-public-sdk-videoperformancemetrics.patch` 值得单独说明，因为它的 hunk 头是 `@@ -463,1 +463,1 @@`，而 `463` 是 18.3.1 树的行号：18.3.1 树 `VideoMediaSampleRenderer.mm:463` 正是 `#if PLATFORM(WATCHOS)`，626 树上同一行在 `:1135`，两棵树相差 672 行，626 树 `:463` 是 `++m_pendingSamplesCount;`。本补丁又在 `:455` 插入三行，把 626 树的目标推到 `:1138`。也就是说这条零上下文 hunk 在 626 树上既偏移 672 行、又被本补丁再推 3 行。

用 626 树该文件的副本做过三组对照（`git apply --check --unidiff-zero` 加实际应用）：

| 变体 | 目标行位置 | 树里 `#if PLATFORM(WATCHOS)` 的处数 | `--check` | 实际落点 |
| --- | --- | --- | --- | --- |
| 未施加本补丁 | `:1135` | 1 | 0 | `:1135` |
| 在 `:453` 插入三行，不增同名行 | `:1138` | 1 | 0 | `:1138` |
| 插入三行，并在 `:700` 再放一处同名行 | `:1139` 与 `:701` | 2 | 0 | `:701`（改错了） |

第三组是真实风险：`git apply` 先按 hunk 头行号找，找不到再逐行偏移搜索；搜索半径内一旦有多处同内容，它会命中离原行号最近的那一处。当前两棵树上 `#if PLATFORM(WATCHOS)` 都只有一处（626 树 `:1135`、18.3.1 树 `:463`），所以实际应用落在正确位置；只要以后 626 树里出现第二处同样的 `#if PLATFORM(WATCHOS)`，或这条零上下文 hunk 的行号被别的补丁改到更靠近错误位置，它就会静默改错行而不报错。修法是给 `ios18-public-sdk-videoperformancemetrics.patch` 加有效上下文，或在应用循环里让这两条补丁互斥；本分支不改 `patches/`。

## 9. README 与索引

`README.md` 的 `patches/` 一节把文件数从 39 改成 40、`ios16-*` 从 16 改成 17，并在 `ios16-avfoundation-softlink-availability` 行之后按字母序插入本补丁的一行。`docs/` 索引那行的计数（`holds 30 records`）与磁盘上的实际文件数已经不一致，`ios16-cm-tagged-buffer-group-gates.md` 与 `ios16-vector-data-private-data.md` 也都没有列进索引；本分支不处理这两处既有问题。
