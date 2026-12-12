# CMTaggedBufferGroup 的部署目标开关与三张补丁

本文说明 626 基线树在 16.1 部署目标下编译 `pal/cf/CoreMediaSoftLink.h` 时失败的原因，以及 `patches/ios16-cm-tagged-buffer-group-gate.patch`、`-decode.patch`、`-session.patch` 三张补丁如何用同一个 `HAVE(CM_TAGGED_BUFFER_GROUP)` 开关避开这些符号。所有行号取自 `/home/real186/project/ipad-pro-m2/.tmp626`（下称 626 树）未打补丁的状态。

## 1. 编译错误来自三处，报告 19 条，其后的声明被 -ferror-limit 截断

CI run `47940702991` 在 626 树上构建约 71 分钟后停在 target PAL，`WebKitBuild/Release-iphoneos/usr/local/include/pal/cf/CoreMediaSoftLink.h` 报出 19 条 `-Werror,-Wunguarded-availability-new`。位置只有三处，合计 20 处声明：

| 位置 | 内容 |
| --- | --- |
| `CoreMediaSoftLink.h:208` | `SOFT_LINK_FUNCTION_FOR_HEADER(PAL, CoreMedia, CMTaggedBufferGroupFormatDescriptionCreateForTaggedBufferGroup, ...)` |
| `CoreMediaSoftLink.h:210` | `SOFT_LINK_FUNCTION_FOR_HEADER(PAL, CoreMedia, CMSampleBufferCreateForTaggedBufferGroup, ...)` |
| `CoreMediaSoftLink.h:499` 至 `:536` | 四个 `SOFT_LINK_CONSTANT_FOR_HEADER` 与十四个 `SOFT_LINK_FUNCTION_FOR_HEADER`，是 `kCMTag*` 与 `CMTag*` 的整块声明 |

报出的 19 条是截断之后的读数：编译器发出第 19 条后被 `-ferror-limit` 停住，后面还有同类诊断没有发出。第三处恰好有 18 处声明，可以在 626 树根目录用下面的命令复算，加上 `:208` 与 `:210` 两处正好是 20：

```bash
f=Source/WebCore/PAL/pal/cf/CoreMediaSoftLink.h
awk 'NR>=499&&NR<=536 && /^SOFT_LINK_(CONSTANT|FUNCTION)_FOR_HEADER/{c++} END{print c}' $f   # 18
awk 'NR>=513&&NR<=536 && /^SOFT_LINK_(CONSTANT|FUNCTION)_FOR_HEADER/{c++} END{print c}' $f   # 11
```

19 条按报错句点名的类型分：`CMTag` 11 条、`CMTaggedBufferGroupRef` 4 条、`CMTagCategory` 4 条。`CMTagCollectionRef` 没有被单独点名。

报出的 19 条摊在九个源码行上，按行计数如下：

| 源码行 | 条数 | 句点名的类型与列号 |
| --- | --- | --- |
| `:208` | 2 | `CMTaggedBufferGroupRef`，列 149 |
| `:210` | 2 | `CMTaggedBufferGroupRef`，列 126 |
| `:499` | 1 | `CMTag`，列 62 |
| `:501` | 1 | `CMTag`，列 69 |
| `:503` | 1 | `CMTag`，列 68 |
| `:505` | 1 | `CMTag`，列 69 |
| `:507` | 4 | `CMTag`，列 74 与列 86 各两条 |
| `:509` | 4 | `CMTagCategory` 列 81 两条，`CMTag` 列 73 两条 |
| `:511` | 3 | `CMTagCategory` 列 80 两条，`CMTag` 列 72 一条 |

九个源码行相加是 2 + 2 + 1 + 1 + 1 + 1 + 4 + 4 + 3 = 19。在日志文件所在目录执行下面两条命令即可重现，第二条的 `cut -d: -f2` 取的是报错行里的源码行号：

```bash
grep -E '^[^ ]+:[0-9]+:[0-9]+: error:' build.log | wc -l          # 19
grep -E '^[^ ]+:[0-9]+:[0-9]+: error:' build.log \
  | cut -d: -f2 | sort -n | uniq -c                                # 按行计数
```

差额的来源是 clang 默认的 `-ferror-limit=20`，它把诊断条数截在 20 条。日志第 126237 行是 `fatal error: too many errors emitted, stopping now [-ferror-limit=]`，紧接着第 126238 行是 `20 errors generated.`，这 20 由 19 条普通 `error:` 行加 1 条 `fatal error` 行组成。这里要留意两个 20 含义不同：`20 errors generated.` 数的是 19 条诊断加截断标记，与上面 20 处声明数值相同只是巧合，二者没有对应关系。

每条 `SOFT_LINK_FUNCTION_FOR_HEADER` 展开后有三处声明点：`Source/WTF/wtf/cocoa/SoftLinking.h:643` 的 `resultType functionName parameterDeclarations;`、`:646` 的 `extern resultType (*softLink...)(...)` 与 `:647` 的 `inline resultType softLink_...(...)`。`:643` 重复声明 SDK 头文件里已有的原型，那一处沿用原型自带的可用性注记，因此不产生诊断；CI 日志里的 note 也只引用 `:646` 与 `:647`，从未引用 `:643`。报出诊断的是 `:646` 与 `:647` 两处，参数表里每出现一次带可用性标注的类型，在这两处各产生一条诊断。`SOFT_LINK_CONSTANT_FOR_HEADER` 只展开一个 `get_...Singleton()` 声明（同文件 `:543`），每个常量产生一条。按这条规则回推九个源码行的应发条数，`:208`、`:210` 各为 2，四个常量各为 1，`:507` 的形参含两个 `CMTag` 为 4，`:509` 的返回类型 `CMTag` 与形参 `CMTagCategory` 各一次为 4，`:511` 同形为 4，合计 20。`:511` 实际只报出 3 条，缺的是 `CMTag` 在 `:647` 那一处的诊断，截断正好落在这一处。

因此第 19 条之后编译器就停了，`:513`、`:515`、`:518`、`:520`、`:522`、`:524`、`:526`、`:528`、`:531`、`:533`、`:535` 这 11 处声明一条也没有报出。它们同样引用 iOS 17 才有的类型：`:513` 与 `:515` 用 `CMTag`，`:518` 返回 `CMTaggedBufferGroupRef`，`:520` 用 `CMTag` 与 `CMTagCollectionRef`，`:522` 用 `CMTagCollectionRef`、`CMTagCategory` 与 `CMTag`，`:524` 用 `CMTaggedBufferGroupRef`，`:526` 返回 `CMTagCollectionRef` 并接收 `CMTaggedBufferGroupRef`，`:528` 用 `CMTagCollectionRef` 与 `CMTag`，`:531`、`:533`、`:535` 接收 `CMTaggedBufferGroupRef`。报出的 9 处加未报出的 11 处合起来是 20 处声明。

`CMTaggedBufferGroupFormatDescriptionRef` 在 `WebKitLibraries/SDKDBs/iphoneos/CoreMedia.partial.sdkdb` 的 `typedefs` 记录里有 `name` 而没有 `introduced` 字段，同一文件里 `CMTag` 与 `CMTaggedBufferGroupRef` 的 `introduced` 是 17，`CMTagCategory` 在 `enums` 一节里的 `introduced` 是 17。这个事实解释的是 `:208` 与 `:210` 为什么各只报 `CMTaggedBufferGroupRef` 一条名字：`:208` 的形参同时有 `CMTaggedBufferGroupRef` 与 `CMTaggedBufferGroupFormatDescriptionRef`，后者不带可用性标注，不产生诊断，计入的只有前者；`:210` 的 `CMTaggedBufferGroupFormatDescriptionRef` 形参同样不产生诊断。在 626 树根目录可以这样读取：

```bash
python3 -c "import json; d = json.load(open('WebKitLibraries/SDKDBs/iphoneos/CoreMedia.partial.sdkdb')); print([r for e in d['PublicSDKContentRoot'] for r in e.get('typedefs', []) if r.get('name') == 'CMTaggedBufferGroupFormatDescriptionRef'])"
```

两个 `'access': 'public'` 的记录都只有 `access` 与 `name` 两个键，没有 `introduced`。

gate 补丁围住的范围覆盖全部 20 处声明。编译器只报到第 9 个声明所在的 `:511` 就停下，剩下 11 处从未出现在日志里，所以补丁把整块声明围进开关是必需的，不能按日志里出现过的 9 行裁剪。

三处都在同一个头文件里，`CoreMediaSoftLink.cpp` 的同名 `SOFT_LINK_*_FOR_SOURCE_WITH_EXPORT` 定义也要一起围起来，否则头文件的声明被编掉、源文件的定义还在，链接期会缺符号。

## 2. 每个被开关覆盖的符号都是 iOS 17.0

数据取自 626 树自带的 `WebKitLibraries/SDKDBs/iphoneos/CoreMedia.partial.sdkdb`。该文件的顶层键 `PublicSDKContentRoot` 是数组，元素的 `typedefs`、`enums`、`globals` 三节里每条记录带 `name` 与 `introduced`；函数与全局量在 `globals` 里的名字带前导下划线。

| 符号 | `introduced` |
| --- | --- |
| `CMTag`（typedef） | 17 |
| `CMTagCategory`（enum 与 typedef） | 17 |
| `CMTagCollectionRef` | 17 |
| `CMTaggedBufferGroupRef` | 17 |
| `kCMTagInvalid`、`kCMTagMediaTypeVideo`、`kCMTagStereoLeftEye`、`kCMTagStereoRightEye` | 17 |
| `CMTagEqualToTag`、`CMTagMakeWithSInt64Value`、`CMTagMakeWithFlagsValue`、`CMTagGetFlagsValue`、`CMTagGetSInt64Value` | 17 |
| `CMTagCollectionCreate`、`CMTagCollectionGetTagsWithCategory`、`CMTagCollectionContainsTag` | 17 |
| `CMSampleBufferGetTaggedBufferGroup`、`CMSampleBufferCreateForTaggedBufferGroup` | 17 |
| `CMTaggedBufferGroupCreate`、`CMTaggedBufferGroupGetCount`、`CMTaggedBufferGroupGetTagCollectionAtIndex`、`CMTaggedBufferGroupGetCVPixelBufferAtIndex` | 17 |
| `CMTaggedBufferGroupFormatDescriptionCreateForTaggedBufferGroup` | 17 |
| `CMTaggedBufferGroupFormatDescriptionCreateForTaggedBufferGroupWithExtensions` | 26 |

最后一项是单独的陷阱：它比同组符号晚九个版本，而它的唯一调用点在 `WebCoreDecompressionSession.mm:324` 的 `copyDescriptionExtensionValuesIfNeeded` 里，外层已由 `#if PLATFORM(VISION)` 圈住。开关按 17.0 取值即可，这一段不需要额外处理。

VideoToolbox 侧 `WebKitLibraries/SDKDBs/iphoneos/VideoToolbox.partial.sdkdb` 的取值：

| 符号 | `introduced` |
| --- | --- |
| `VTDecompressionOutputHandler` | 9 |
| `VTDecompressionMultiImageCapableOutputHandler` | 17 |
| `VTDecompressionSessionDecodeFrameWithMultiImageCapableOutputHandler` | 17 |
| `VTIsStereoMVHEVCDecodeSupported` | 17 |

`VTDecompressionSessionDecodeFrameWithOutputHandler`（`introduced` 为 9）是 16.1 上可用的单图路径，也是开关关掉之后的回退入口。

## 3. 软链接是非可选的，缺符号直接终止进程

`open` 档的 `SOFT_LINK_FUNCTION_FOR_SOURCE_WITH_EXPORT`（`Source/WTF/wtf/cocoa/SoftLinking.h:659`）在 `dispatch_once` 里执行 `dlsym`，紧接着一行：

```c
RELEASE_ASSERT_WITH_MESSAGE(softLink##framework##functionName, "%s", dlerror());
```

`SOFT_LINK_CONSTANT_FOR_SOURCE`（同文件 `:563`）写法相同，取不到常量地址同样走 `RELEASE_ASSERT_WITH_MESSAGE`。Release 构建下 `RELEASE_ASSERT` 仍然生效，所以 16.1 上这些 `dlsym` 返回空指针时进程会被终止，不会退化成「功能不可用」。只有 `SOFT_LINK_*_MAY_FAIL_*` 那一组宏才允许缺符号，而 `CoreMediaSoftLink` 与 `VideoToolboxSoftLink` 这几行用的都不是那一组。

软链接的调用是惰性的：`dlsym` 在第一次走到该函数时才执行。所以只要 16.1 上有代码路径走到这些符号，进程就在那一刻终止，而不是启动时立即失败。这也是单靠运行时判断不成立的原因之一：判断语句本身要先编译过，而编译错误发生在头文件里，早于任何运行时代码。

## 4. `HAVE_CM_TAGGED_BUFFER_GROUP` 的条件

开关定义在 `Source/WTF/wtf/PlatformHave.h`，判断的是部署目标而不是 SDK 版本：

```c
#if (PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) \
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST) || PLATFORM(APPLETV)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000) \
    || PLATFORM(VISION)
#define HAVE_CM_TAGGED_BUFFER_GROUP 1
#endif
```

iOS 侧的条件是 `__IPHONE_OS_VERSION_MIN_REQUIRED >= 170000`，也就是部署目标至少 17.0。以 16.1 为目标时宏不定义，整个 tag 区块被预处理去掉，上面那 19 条报错随之消失。开关不受 `HAVE_*` 一族里常见的 SDK 条件影响，因为 CoreMedia 的这些符号在 16.1 的 SDK 头文件里也不存在，用 SDK 版本判断会让 16.1 目标配新 SDK 的组合漏掉。

## 5. `CMTaggedBufferGroupRef` 的不完整类型兜底

开关关闭后，`CoreMediaSoftLink.h` 不再声明 `CMTaggedBufferGroupRef`。源码树里 grep 该名字命中 6 个文件：`CoreMediaSoftLink.h` 与 `.cpp`、`WebCoreDecompressionSession.h` 与 `.mm`、`VideoDecoderVTB.h`、`WebRTCVideoDecoderVTB.mm`。不限扩展名时还会命中 `WebKitLibraries/SDKDBs/iphoneos/CoreMedia.partial.sdkdb`，那是符号数据库里的一处字符串，不是使用点。

其中每个使用它的编译单元都已经从别处拿到声明：

- `WebCoreDecompressionSession.mm:27` 的 `#import "WebCoreDecompressionSession.h"` 带来 `:46` 的 `typedef struct OpaqueCMTaggedBufferGroup *CMTaggedBufferGroupRef;`
- `WebRTCVideoDecoderVTB.mm` 经 `WebRTCVideoDecoderVTB.h:30` 的 `#include "VideoDecoderVTB.h"` 带来 `:38` 的同一行 typedef
- `VideoDecoderVTB.h:61` 用该名字写 `CallbackMultiImage` 的块签名，声明就在同文件 `:38`

因此兜底不是这几个文件的依赖：没有它这些文件照样编译。补它的意图是让 `CoreMediaSoftLink.h` 在开关关闭时仍然对外提供这个类型名，与开关打开时一致；源码树里当前没有依赖这一来源的编译单元，三处实际使用点各有自己的 typedef 或经头文件链取得声明。三处 typedef 指向同一个 `struct OpaqueCMTaggedBufferGroup`，重复声明同一种类型是合法的。

gate 补丁在 `#else` 分支补这一行：

```c
typedef struct OpaqueCMTaggedBufferGroup* CMTaggedBufferGroupRef;
```

该名字是指向不完整结构体的指针别名。开关关闭时每一处使用都只是传参、判空、存进 `RetainPtr` 或写进块签名，没有任何一处解引用结构体本身，所以只有声明就够，不需要结构体定义。

## 6. 两处无条件调用点使运行时判断不够

开关关闭前，16.1 上有两条路径每次都会走到 iOS 17 符号：

| 位置 | 语句 | 后果 |
| --- | --- | --- |
| `WebCoreDecompressionSession.mm:85` | 构造函数里的 `, m_stereoSupported(VTIsStereoMVHEVCDecodeSupported())` | 每个解码会话一创建就执行 `dlsym`，`introduced` 为 17，16.1 上取不到，`RELEASE_ASSERT` 终止进程 |
| `WebCoreDecompressionSession.mm:579` | `decodeSampleAsync` 里的 `videoDecoderVTB->decodeMultiImageFrame(sample, decodeInfoFlags, handler.get())`，在 `VideoDecoderVTB.mm:88` 落到 `VTDecompressionSessionDecodeFrameWithMultiImageCapableOutputHandler` | 异步解码的每一帧都执行一次 `dlsym`，同样终止 |

两处都不在条件分支里。第一处在构造函数初始化列表里，没有可供插入判断的位置；第二处是异步解码的主干路径，正常播放就会走到。16.1 上视频播放会直接终止进程，不是缺少空间视频功能。

运行时判断也解决不了这个问题：`VTIsStereoMVHEVCDecodeSupported` 是 C 函数，没有 `respondsToSelector:` 这类查询方式，`dlsym` 失败时宏本身已经调用了 `RELEASE_ASSERT`；而且 `m_stereoSupported` 的初值就在初始化列表里，判断语句必须先编译通过，编译错误发生在头文件阶段。

## 7. 开关关闭时的单图回退

三张补丁让三条路径在开关关闭时分别退回到 16.1 可用的实现：

| 位置 | 开关打开 | 开关关闭 |
| --- | --- | --- |
| `WebCoreDecompressionSession.mm:85` | `m_stereoSupported(VTIsStereoMVHEVCDecodeSupported())` | `m_stereoSupported(false)` |
| `VideoDecoderVTB.mm:88` | `VTDecompressionSessionDecodeFrameWithMultiImageCapableOutputHandler` | `VTDecompressionSessionDecodeFrameWithOutputHandler`，并在包装块里把组参数填 `nullptr` |
| `VideoMediaSampleRenderer.mm:1038` 与 `:1184` 的 `kCMMediaType_TaggedBufferGroup` 分支 | 按 tag 取组里的第 N 个像素缓冲 | 整段去掉，直接 `PAL::CMSampleBufferGetImageBuffer` |

另外 `WebCoreDecompressionSession.mm` 里三处仅服务于多图路径的静态函数也被圈进开关：`createMVHEVCVideoLayersArray`（`:119`）、`createTagCollectionRequiredFromVideoToolboxOutput`（`:181`）、`createTaggedBufferGroupWithRequiredVideoTagsFromVideoToolboxOutput`（`:223`），以及 `decodeSampleAsync` 里设置 `kVTDecompressionPropertyKey_RequestedMVHEVCVideoLayerIDs` 的那一段（`:572` 至 `:577`）与 `handleDecompressionOutput` 里细化 tag 集合的那一段（`:530` 至 `:546`）。

回退后的分工与 18.3.1 树一致：该树的 `CoreMediaSoftLink.h` 里 `CMTag` 出现 0 次，`WebCoreDecompressionSession.mm` 没有 `m_stereoSupported` 成员，异步与同步两条解码路径分别在 `:470` 与 `:497` 直接调用 `VTDecompressionSessionDecodeFrameWithOutputHandler`。开关关闭后，16.1 上的解码只经过 `introduced` 为 9 的这一个 VideoToolbox 入口，不再触碰任何 `introduced` 为 17 的符号。

## 8. 工作流的注册方式

`.github/workflows/build-webkit.yml` 的 `ref_needs_cmtag_decode_gates` 只读未打补丁的树，判定是两个条件同时成立：`grep -qF 'CMTaggedBufferGroupFormatDescriptionCreateForTaggedBufferGroup'` 命中 `WebKit/Source/WebCore/PAL/pal/cf/CoreMediaSoftLink.h`，**并且**同一文件里 `grep -qF 'CM_TAGGED_BUFFER_GROUP'` 不命中。626 树该文件有 38 行含 `CMTag` 且没有任何开关字符串，两条同时成立，flag 为 1；`.tmp183/wk183` 的同名文件一处也没有，flag 为 0。已打 gate 补丁的树，符号仍在 `#if` 里但开关字符串已经出现，第二个条件不成立，所以回答 0、整族跳过。

三个文件名共用一个 flag，case 臂以 `ios16-cm-tagged-buffer-group-*` 前缀匹配。flag 为 1 而 `git apply --check` 失败时打印 `REQUIRED PATCH DOES NOT APPLY` 并 `exit 1`；flag 为 0 时打印跳过原因。16.x 各 tag 与 18.3.1 基线都回答 0，三个补丁在那些 ref 上整族跳过。
