# 626 树在 16.1 部署目标上有十四处 iOS 17 到 18.4 的名字，必须用部署目标条件关掉

本文说明 `patches/ios16-writing-tools-deployment-gate.patch` 与 `patches/ios16-text-cursor-and-conversation-context-gate.patch` 为什么存在、各自改了什么，以及 `scripts/check-writing-tools-gate.py` 如何验证。行号取自 `/home/real186/project/ipad-pro-m2/.tmp626`（下称 626 树，HEAD `2c78fb2b07`）与 `/home/real186/project/ipad-pro-m2/.tmp183/fresh`（下称 18.3.1 树）两棵未打补丁的检出。

## 1. 十四个错误全是声明里的类型名

CI 运行 49838223356 走到 `Build` 步骤后停止，clang 以 `-target arm64e-apple-ios16.1` 报出十四条 `-Wunguarded-availability-new` 错误：

| 位置 | 名字 | 引入版本 |
| --- | --- | --- |
| `WKWebViewConfiguration.h:244:23` | `UIWritingToolsBehavior` | iOS 18.0 |
| `CocoaWritingToolsTypes.h:36:35` | `UIWritingToolsBehavior` | iOS 18.0 |
| `CocoaWritingToolsTypes.h:38:48` | `UIWritingToolsBehaviorNone` | iOS 18.0 |
| `CocoaWritingToolsTypes.h:39:51` | `UIWritingToolsBehaviorDefault` | iOS 18.0 |
| `CocoaWritingToolsTypes.h:40:51` | `UIWritingToolsBehaviorLimited` | iOS 18.0 |
| `CocoaWritingToolsTypes.h:41:52` | `UIWritingToolsBehaviorComplete` | iOS 18.0 |
| `CocoaWritingToolsTypes.h:45:51` | `UIWritingToolsResultPlainText` | iOS 18.0 |
| `CocoaWritingToolsTypes.h:46:50` | `UIWritingToolsResultRichText` | iOS 18.0 |
| `CocoaWritingToolsTypes.h:47:46` | `UIWritingToolsResultList` | iOS 18.0 |
| `CocoaWritingToolsTypes.h:48:47` | `UIWritingToolsResultTable` | iOS 18.0 |
| `WKContentViewInteraction.h:662:22` | `UITextCursorView` | iOS 17.0 |
| `WKContentViewInteraction.h:663:15` | `UITextCursorDropPositionAnimator` | iOS 17.4 |
| `WKContentViewInteraction.h:1061:64` | `UIConversationContext` | iOS 18.4 |
| `WKWebViewInternal.h:442:15` | `UIConversationContext` | iOS 18.4 |

每一处都是类型名，不是消息发送。`-Wunguarded-availability-new` 检查的是引用点本身，运行期判定改不了 clang 读到的名字，所以 `respondsToSelector:` 一类写法对这里一处都不管用，修法只能是预处理条件。

## 2. 这组名字是不是错误，由 CommonBase.xcconfig 决定

这是本文最重要的一条事实，它决定了补丁在哪些修订上需要、在哪些修订上不适用。

`-Wunguarded-availability` 要成为 error，前提是 `Configurations/CommonBase.xcconfig` 的 `WK_COMMON_WARNING_CFLAGS` 里带 `-Werror=unguarded-availability`：

- 626 树有，在 `Configurations/CommonBase.xcconfig:119`。
- 18.3.1 树没有，它的 `:62` 是 `WK_COMMON_WARNING_CFLAGS = -Wall -Wc99-designator -Wconditional-uninitialized -Wextra -Wdeprecated-enum-enum-conversion -Wdeprecated-enum-float-conversion -Wenum-float-conversion -Wfinal-dtor-non-final-class -Wformat=2 -Wmisleading-indentation -Wreorder-init-list -Wundef -Wvla;`，整行不含 `-Werror=unguarded-availability`。全树 grep 这个串命中 0 处；带 `-unguarded-availability` 的只有五处，其中唯一被源码处理的是 `ScreenCaptureKitCaptureSource.mm:50` 的 `#pragma clang diagnostic ignored "-Wunguarded-availability-new"`，方向是压制警告，而 `Compiler.h:521` 的 `IGNORE_CLANG_WARNINGS_BEGIN("unguarded-availability-new")` 同样只是压制，另有三处 ANGLE 与 skia 的 `-Wno-unguarded-availability` 编译选项。

所以在 18.3.1 上同一批声明只是警告，构建不会停，这两个补丁的 hunk 在那个树上也一条都落不下去（实测 `git apply --check --unidiff-zero` 两个补丁全部失败）。检查脚本因此读这个 xcconfig 文件，而不是按 ref 名字下结论：18.3.1 返回 3，工作流据此跳过补丁。仓库既有的 `ios16-webcore-unguarded-availability-downgrade` 门禁读的也是同一行，`.github/workflows/build-webkit.yml` 的注释里写着同一个对比。

加 `-Wno-error` 不是绕过这组错误的办法。工作流按 `AGENTS.md` 的真机构建配方本来就传了 `OTHER_CFLAGS='$(inherited) -Wno-error'`，49838223356 里 614 条编译命令行上 `-Wno-error` 与 `-Werror=unguarded-availability` 同时存在，构建仍停在这十四条上。`-Werror=` 是对单一诊断的定向提升，优先级高于 `-Wno-error`，两者先后顺序也不影响结果：

| 参数 | 退出码 |
| --- | --- |
| 只有 `-Wunguarded-availability-new` | 0 |
| 加 `-Wno-error` | 0 |
| `-Wno-error -Werror=unguarded-availability` | 1 |
| `-Werror=unguarded-availability -Wno-error` | 1 |

要让它们退回警告，传 `-Wno-error=unguarded-availability` 或 `-Wno-error=unguarded-availability-new` 都行：在上表第三、四行那两条命令后再加这两个参数中的任一个，退出码都回到 0。实测两者效果相同，提升与降级指向的是同一条诊断。这与配方里「忽略所有警告」的意图相同，但等于把该诊断整条关掉，也不改变这些名字在 16.1 上不可用的事实。

## 3. `__IPHONE_OS_VERSION_MAX_ALLOWED` 挡不住，必须用 `MIN_REQUIRED`

任务原本要求照 18.3.1 的写法用 `__IPHONE_OS_VERSION_MAX_ALLOWED >= 180000`。实测这个写法在 16.1 目标上无效。

本机一次最小复现：一个 `.m` 文件声明 `typedef long UIWritingToolsBehavior __attribute__((availability(ios,introduced=18.0)));`，把这个名字的引用包在 `#if COND` 里，编译命令是 `clang -target arm64e-apple-ios16.1 -Wunguarded-availability-new -Werror=unguarded-availability -DCOND='<条件>' -c`（与 626 树的 xcconfig 一致，那一行带 `-Werror=unguarded-availability`）：

| `COND` | 定义 | `-target` | 退出码 |
| --- | --- | --- | --- |
| `__IPHONE_OS_VERSION_MAX_ALLOWED >= 180000` | `-D__IPHONE_OS_VERSION_MAX_ALLOWED=270200 -D__IPHONE_OS_VERSION_MIN_REQUIRED=160100` | `arm64e-apple-ios16.1` | 1，仍报 `is only available on iOS 18.0 or newer` |
| `__IPHONE_OS_VERSION_MIN_REQUIRED >= 180000` | `-D__IPHONE_OS_VERSION_MIN_REQUIRED=160100` | `arm64e-apple-ios16.1` | 0 |
| `__IPHONE_OS_VERSION_MIN_REQUIRED >= 180000` | `-D__IPHONE_OS_VERSION_MIN_REQUIRED=180000` | `arm64e-apple-ios18.0` | 0 |

第三行把 `-target` 一并换成 `ios18.0`。只把部署宏写成 180000 而 `-target` 仍是 `ios16.1` 时，同一条件算出的仍是 1，clang 判定越界用的是 `-target` 给定的部署目标，不是命令行上的宏；那一形状不属于本表要比较的两条臂。

把表头那条命令去掉 `-Werror=unguarded-availability`，三行都退出 0；第一行那次编译仍打印一条 `[-Wunguarded-availability-new]` warning，构建是否停下来取决于 xcconfig 里有没有把这个诊断提升成 error，见第 2 节。

原因是两者的语义不同。`MAX_ALLOWED` 回答「这套 SDK 里有没有这个符号」，Xcode 27.2 的 SDK 有全部十个名字，所以它恒为真；clang 用来判定越界的量是部署目标 `MIN_REQUIRED`。18.3.1 自己那行 `MAX_ALLOWED` 在 18.3.1 的构建配置下能通过，是因为它的 xcconfig 根本不把这组警告当错误（见第 2 节），不是因为那个条件算出了正确结果。

tower 已在 mission Notes 里把这条字面要求改判为「用能真正消掉错误的那一个」，两个补丁都写 `MIN_REQUIRED`。

## 4. 补丁一：Writing Tools 走 `ENABLE_WRITING_TOOLS`，并保住两个公开属性

`patches/ios16-writing-tools-deployment-gate.patch` 改五个文件、七个 hunk。

### 4.1 为什么是宏，不是那九行声明各自加条件

十个 Writing Tools 名字里有九个在 WebCore 的 PrivateHeader `CocoaWritingToolsTypes.h`。这个文件每个 include 它的翻译单元都会重新报一遍，逐个调用点加条件到不了这些声明。而两者的边界正好重合：该文件开头就是 `#if ENABLE(WRITING_TOOLS)`，两个别名的消费者也全部在自己的 `ENABLE(WRITING_TOOLS)` 块里。

消费者清单是对 626 树做 frame 审计得到的，逐处确认在宏块内：

- `WKWebViewInternal.h:644`，`- (CocoaWritingToolsResultOptions)allowedWritingToolsResultOptions` 的声明（宏块自 `:639` 起）。
- `WKContentViewInteraction.mm:14352` 与 `:14357`，`allowedWritingToolsResultOptions` 与 `writingToolsBehavior` 的实现（宏块自 `:14247` 起）。这个文件里 `CocoaWritingToolsBehavior` 出现 0 次。
- `WKWebView.mm:2693-2695`，`-writingToolsBehavior` 的实现及其对 `convertToCocoaWritingToolsBehavior` 的调用（宏块自 `:2662` 起）。
- `WKWebViewConfiguration.mm:630` 与 `:635`，`-setWritingToolsBehavior:` 与 `-writingToolsBehavior`（宏块自 `:618` 起）。
- `WKWebViewConfiguration.h:244` 的那一个声明是唯一在宏块外的消费者，它单独改（见 4.3）。

所以恢复 18.3.1 的条件形状，把 `PlatformEnableCocoa.h` 的宏改成带版本项：

```c
#if !defined(ENABLE_WRITING_TOOLS) \
    && ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 150000) || PLATFORM(VISION) \
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 180000))
```

macOS 臂多加的 `__MAC_OS_X_VERSION_MIN_REQUIRED >= 150000` 不是装饰。`WKWebViewConfiguration.h:245` 的 AppKit 臂本身就要求 macOS 15，宏不带版本项时 macOS 14 上宏为 1 而声明消失，`WKWebViewConfiguration.mm` 里的实现会引用一个没有声明的类型。

### 4.2 关宏会删掉两个公开属性，所以先把它们提出来

宏一关，`WKWebViewConfiguration.mm:620-628` 的 `setSupportsAdaptiveImageGlyph:` 与 `supportsAdaptiveImageGlyph` 跟着消失，而这两个方法的属性声明在 `WKWebViewConfiguration.h:238` 上完全没有守卫，`WK_API_AVAILABLE(macos(15.0), ios(18.0), visionos(2.0))` 只是标注不是条件。它们不是 Writing Tools API，排在那个块里只是顺序上的偶然。

丢失不会报错：clang 会为声明了但没实现的属性自动合成一个 ivar 和返回 0 的 getter。这是静默的行为变化，所以补丁把这两个方法整体移到 `#if ENABLE(WRITING_TOOLS)` 之前，行为不变——它们转发到 `_setMultiRepresentationHEICInsertionEnabled:`，后者由 `ENABLE(MULTI_REPRESENTATION_HEIC)` 决定（`:1559-1573`），宏为 0 时返回 NO。

同一形状的另一处是 `WKWebView.mm:2666` 的 `isWritingToolsActive`。`WKWebView.h:705` 的 `writingToolsActive` 属性无守卫，而这个方法的实现却坐在 `ENABLE(WRITING_TOOLS)` 块里，方法体内部又测了一遍同一个宏并写了返回 NO 的 `#else`。内层 `#else` 只有在外层守卫去掉后才可达，所以方法本身就该在外面。补丁把它提到块前，块头改成 `#if ENABLE(WRITING_TOOLS)` 后接 `#pragma mark - Writing Tools API`。

### 4.3 头文件的 iOS 臂

`WKWebViewConfiguration.h:240` 在 626 树上是 `#if TARGET_OS_IOS || (defined(TARGET_OS_VISION) && ...)`，16.1 目标下为真，是十四个错误里唯一不被宏覆盖的一处。补丁改成：

```c
#if (TARGET_OS_IOS && __IPHONE_OS_VERSION_MIN_REQUIRED >= 180000) \
    || (defined(TARGET_OS_VISION) && TARGET_OS_VISION && __VISION_OS_VERSION_MIN_REQUIRED >= 20400)
```

没有加 `!TARGET_OS_MACCATALYST`。Catalyst 上 `TARGET_OS_IOS` 也是 1，并且降低的是同一个 `__IPHONE_OS_VERSION_MIN_REQUIRED`，加排除会在 Catalyst 18.0 上删掉这个 API，方向相反。macOS 的 `#elif` 臂逐字保留。

### 4.4 同一张补丁的第五个文件：SPI 审计的 allowlist 条目

关掉宏还有一个下游后果，比编译错误晚一个阶段。WebCore 的 SPI 审计读 `Source/WebCore/Configurations/AllowedSPI.toml`，而这两个类在同一条 `[[temporary-usage]]` 里被允许：

```toml
[[temporary-usage]]
request = "rdar://165789536"
cleanup = "rdar://173046822"
classes = [
    "_WTTextEffectManager",
    "_WTTextPreview",
]
```

这两行是 `WritingToolsUISoftLink.mm:35-36` 的 `SOFT_LINK_CLASS_FOR_SOURCE_WITH_EXPORT`，整个文件体在 `:28` 的 `#if ENABLE(WRITING_TOOLS)` 里。名字只以 `#className` 的形式出现在 `SoftLinking.h:485-511` 的 `objc_getClass(auditedClassName)` 上，宏为 0 时那个文件体不参与编译，于是审计找不到任何导入，按 `sdkdb.py:577-583` 产出 `UnusedAllowedName`，`reporter.py:71` 格式化成 `allowed class "..." is not used`，`PhaseScriptExecution "Audit SPI use"` 停下。这正是 mission 里记下的两条报错。

补丁在同一个块里 `classes` 之前插一段注释和一行：

```toml
requires = [ "ENABLE_WRITING_TOOLS" ]
```

用 `requires` 而不是 `requires-os`，理由是审计与编译器看的是同一个量。`generate-platform-args` 把所有为真的 `ENABLE_*`、`HAVE_*` 写进 `platform-enabled-swift-args.<arch>.resp`，`audit-spi-if-needed.sh:46` 把这份文件以 `@` 响应文件传给 `audit-spi`，`program.py:308-309` 再把它灌进 `db.add_conditions`，`sdkdb.py:385-399` 为每个 `requires` 项编一条 `condition_chain`。`requires-os` 比对的是被审计二进制的 minos，也就是部署目标，跟着 `IPHONEOS_DEPLOYMENT_TARGET` 走而不是跟着宏走；一个 18.0 目标、手传 `-DENABLE_WRITING_TOOLS=0` 的构建会因此在条目仍活跃时把两个名字报成未使用。

这段不新建补丁文件，因为仓库已有两处同样做法：`ios16-imageio-hdr-surface-gate.patch` 与自己降低 `HAVE_SUPPORT_HDR_DISPLAY_APIS` 的 hunk 同处一张补丁，`ios16-ctfontmanager-memory-safe-gate.patch` 对自己降低的 `HAVE_CTFONTMANAGER_CREATEMEMORYSAFEFONTDESCRIPTORFROMDATA` 也一样。`requires` 跟着改变开关的那张补丁走，三者形状一致。

glob 顺序上这张补丁排在另外三张改 `AllowedSPI.toml` 的补丁之后（`ios16-ctfontmanager-memory-safe-gate`、`ios16-imageio-hdr-surface-gate`、`ios16-iosurface-alpha-channel-mode-gate` 依次在前面各有一次插入），所以本 hunk 的上下文锚在块头三行，行号仍写 626 的 `186`，由 `git apply` 按上下文找到移位后的位置。四张补丁按 `LC_ALL=C sort` 依次应用时退出码全为 0，结果是该块带 `requires` 行。

## 5. 补丁二：两个 `HAVE_*` 宏各加一个部署目标条件

`patches/ios16-text-cursor-and-conversation-context-gate.patch` 只改 `Source/WTF/wtf/PlatformHave.h` 两处。

### 5.1 `HAVE_UI_TEXT_CURSOR_DROP_POSITION_ANIMATOR`

626 的原始条件是 `!PLATFORM(APPLETV) && !PLATFORM(WATCHOS) && __has_include(<UIKit/UITextCursorDropPositionAnimator.h>)`。两个名字在 `WKContentViewInteraction.h:661-664` 里是 ivar 类型，`__has_include` 问的是 SDK 有没有这个头文件，27.2 SDK 有，所以它在每个目标上都为真——这正是两个名字被编进 16.1 构建的原因。补丁加：

```c
#if (!(PLATFORM(IOS) || PLATFORM(MACCATALYST)) || __IPHONE_OS_VERSION_MIN_REQUIRED >= 170400) \
    && !PLATFORM(APPLETV) && !PLATFORM(WATCHOS) && __has_include(<UIKit/UITextCursorDropPositionAnimator.h>)
```

取 170400 是因为 `UITextCursorView` 是 17.0 而 `UITextCursorDropPositionAnimator` 是 17.4，两个名字共用这一个宏，条件必须取两者中较晚的那一个；写 170000 会让 animator 继续报错。非 iOS 平台（visionOS、macOS）保留上游本来给它们的答案。

### 5.2 `HAVE_UI_CONVERSATION_CONTEXT`

626 的原始条件是 `!defined(HAVE_UI_CONVERSATION_CONTEXT) && PLATFORM(IOS)`。`UIConversationContext` 是 iOS 18.4，而它的每一处声明与实现都已经坐在这个宏里：`WKWebViewInternal.h:441`、`WKContentViewInteraction.h:1060` 与 `.mm:14655`、`WKExtendedTextInputTraits.h:62` 与 `.mm:105`、`WKWebViewIOS.mm:4431`。补丁加：

```c
#if !defined(HAVE_UI_CONVERSATION_CONTEXT) && (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 180400)
```

这个边界与同一个类型背后的公开属性一致：`WKWebView.h:686` 的 `conversationContext` 就是 `__IPHONE_OS_VERSION_MIN_REQUIRED >= 180400`。

## 6. 检查脚本：三个宏、两条半边、四种树形态

`scripts/check-writing-tools-gate.py` 读六个文件，全部必填，另有一个可选的 `--allowed-spi`：

```bash
python3 scripts/check-writing-tools-gate.py \
  --platform-have <tree>/Source/WTF/wtf/PlatformHave.h \
  --platform-enable <tree>/Source/WTF/wtf/PlatformEnableCocoa.h \
  --configuration-header <tree>/Source/WebKit/UIProcess/API/Cocoa/WKWebViewConfiguration.h \
  --configuration-source <tree>/Source/WebKit/UIProcess/API/Cocoa/WKWebViewConfiguration.mm \
  --web-view-source <tree>/Source/WebKit/UIProcess/API/Cocoa/WKWebView.mm \
  --common-base-xcconfig <tree>/Configurations/CommonBase.xcconfig \
  --allowed-spi <tree>/Source/WebCore/Configurations/AllowedSPI.toml
```

`--allowed-spi` 省略时不检查 allowlist：没有这个文件的树本就不跑这条 SPI 审计。给出时该文件必须可读，否则退出 1，读不出与缺失都算失败——下一阶段的审计读的是同一个文件。它断言 4.4 节那一块：两个类各出现一次、都在 `classes`、都在同一块；该块的 `requires` 恰为 `[ "ENABLE_WRITING_TOOLS" ]`；该块不带 `requires-os` 与 `requires-sdk`。三个表数组名按 `temporary-usage`、`staging`、`not-web-essential` 白名单解析，出现别的表名或别的写法一律退出 1，不当作跳过。解析器是手写的，理由与相邻几个检查器相同：CI runner 的 python3 是 3.9，`tomllib` 要到 3.11。

`--scope` 把测量按两个补丁的边界切开，`platform-have` 只管那两个 `HAVE_*` 块，`writing-tools` 只管 `ENABLE_WRITING_TOOLS` 加头文件臂加两个被提出来的实现。两个补丁各有一个工作流标志，就是因为这个切分：一个只落了一半的树，另一半必须仍然被要求。allowlist 断言只挂在 `writing-tools` 那一半：那张补丁才带着它。

脚本按 `#define` 锚定取出宏所在的 `#if` 块，用 clang `-E` 在 19 个不同配置下求值（`HAVE_UI_TEXT_CURSOR_DROP_POSITION_ANIMATOR` 10 个、`HAVE_UI_CONVERSATION_CONTEXT` 9 个、`ENABLE_WRITING_TOOLS` 12 个，合计 31 个断言值），并在探针里加标记判断宏落在条件哪一侧。`__has_include` 在探针里被固定为 1，因为 Linux 宿主没有 UIKit 头文件，不固定会把三个宏块全部读成 0。头文件的 UIKit 臂与 AppKit 臂另走 `HEADER_CASES` 的 8 个配置，两臂各求值一次，共 16 次求值，不计入上面那 31 个宏断言。

头文件的两个臂分开测：UIKit 臂要跟着宏走，AppKit 臂必须在 macOS 15 上仍为 1。两个被提出来的实现另用 frame 扫描断言，只有正的 `ENABLE(WRITING_TOOLS)` 条件才算「在块内」，`#if !ENABLE(WRITING_TOOLS)` 那一支不报——那正是提出来的目的。

读数：

| 树 | 普通模式 | `--needs-gate` |
| --- | --- | --- |
| 626（未打补丁） | 16 条 `FAIL`，退出 1 | 两个 `--scope` 都是 0 |
| 626 打上两个补丁（全量叠加 63 个补丁之后） | `Result: PASS`，退出 0 | 两个 `--scope` 都是 3 |
| 18.3.1 | `SKIP` 与 `Result: PASS (skipped)`，退出 0 | 3，理由是 xcconfig |

18.3.1 的普通模式也跳过，而不是报十六个失败。那棵树没有任何东西能让构建停下（第 2 节），报失败等于要求它修一个它不可能有的问题。这一条与 `--needs-gate` 共用同一个判定函数，两处不会给出互相矛盾的答案。

`scripts/test-check-writing-tools-gate.py` 用自造夹具钉住 50 条用例，不读任何 WebKit 检出。除上表六种读数外，逐条覆盖：每个名字仍无条件、`HAVE_UI_TEXT_CURSOR_DROP_POSITION_ANIMATOR` 被写成 `MAX_ALLOWED`、text cursor 的版本项被删或被降到 17.0、conversation context 的版本项被删或被降到 18.0、`ENABLE_WRITING_TOOLS` 无条件或被写成 `MAX_ALLOWED` 或掉了 macOS 版本项、头文件 iOS 臂无版本项或被写成 `MAX_ALLOWED`、AppKit 臂被删、UIKit 声明整个消失、`supportsAdaptiveImageGlyph` 的实现挪回块内、`isWritingToolsActive` 挪回块内、`supportsAdaptiveImageGlyph` 的声明被任何条件包住、`#if !ENABLE(WRITING_TOOLS)` 臂不误报、`--scope` 两个半边的不同答案、allowlist 条目缺 `requires`／挂别的宏／写成取反／多带 `requires-os` 或 `requires-sdk`／两个类被拆到两块／一个类多列一次／丢一个类／文件解析不了或表名不认识、省略 `--allowed-spi` 时通过、给出时文件不存在则普通模式退出 1，以及六个必填文件中任一缺失时普通模式与判定模式都退出 1。

## 7. 工作流里的注册

`.github/workflows/build-webkit.yml` 按已合并的 `ios16-uitextitem-warning-view-deployment-gate` 形状接入。两个补丁各有一套标志，下表按构造列出：

| 位置 | 构造 |
| --- | --- |
| 每 ref 的标志默认值 | `ref_needs_text_cursor_and_conversation_context_gate=0` |
| 每 ref 的标志默认值 | `ref_needs_writing_tools_gate=0` |
| 决策步骤的预检 | `python3 scripts/check-writing-tools-gate.py --needs-gate --scope platform-have` |
| 决策步骤的预检 | `python3 scripts/check-writing-tools-gate.py --needs-gate --scope writing-tools` |
| 预检的读不出分支 | `::error::check-writing-tools-gate.py cannot read PlatformHave.h` |
| 预检的读不出分支 | `::error::check-writing-tools-gate.py cannot read PlatformEnableCocoa.h` |
| 回显 | `the text cursor and conversation context gate patch is required in ${WEBKIT_REF}:` |
| 回显 | `the Writing Tools gate patch is required in ${WEBKIT_REF}:` |
| `case` 的补丁分支 | `ios16-text-cursor-and-conversation-context-gate.patch)` |
| `case` 的补丁分支 | `ios16-writing-tools-deployment-gate.patch)` |
| 该分支的跳过原因 | `already keys the text cursor and conversation context macros on a deployment target` |
| 该分支的跳过原因 | `already keys ENABLE_WRITING_TOOLS on a deployment target` |
| 应用成功后的复检 | `basename "$p")" = ios16-text-cursor-and-conversation-context-gate.patch` |
| 应用成功后的复检 | `basename "$p")" = ios16-writing-tools-deployment-gate.patch` |
| 复检的调用 | `check-writing-tools-gate.py --scope platform-have` |
| 复检的调用 | `check-writing-tools-gate.py --scope writing-tools` |
| 复检的 allowlist 实参 | `writing_tools_allowed_spi=()` |
| 独立 gate 步骤的 allowlist 实参 | `allowed_spi_args=(--allowed-spi WebKit/Source/WebCore/Configurations/AllowedSPI.toml)` |
| 独立 gate 步骤 | 步骤标题 `Check the Writing Tools, text cursor and conversation context names are out of a 16.1 build` |

两个预检都包在 `if [ -f WebKit/Source/WTF/wtf/PlatformHave.h ]` 里，与相邻几个门禁一致：脚本自己会因为文件缺失退出 1，外层判定只是把明显不存在的树提前放过。退出码按第 6 节的三分法解释：0 记标志为 1，3 视为不需要，其余打 `::error::` 并终止。

`--allowed-spi` 不进预检，只进复检与独立步骤，而且两处都先判 `AllowedSPI.toml` 是否存在，存在才把这个实参加进数组。理由有两条：18.3.1 这类树没有该文件，本就不跑这条 SPI 审计；而把它放进预检会让「宏块已带版本项、条目却还没加 `requires`」的树读成需要补丁，可那张补丁的 hunk 在那棵树上不一定落得下。

复检与预检是两道不同的保险。`--needs-gate` 决定是否应用；普通模式在补丁真的落盘后验证树确实变了样。一个块的锚点行被改写时，预检可能读成「已经不需要」而把标志留在 0，补丁被跳过；补丁真打上的那次，复检才会报 `PATCH APPLIED BUT HAS NO EFFECT`。复检按 `--scope` 各查自己那半边，因为 glob 顺序里另一边的补丁可能还没应用。

独立步骤的条件是 `if: inputs.apply_patch == 'true'`，与相邻的 rollAngle 门禁相同。它跑在应用循环之后，因此也覆盖「循环跳过了补丁」的那次运行——那种运行不会经过循环内的复检。

## 8. 没有验证的部分

- 打上补丁后没有跑过任何构建。本机没有 Xcode 与 iOS SDK，十四个错误是否消失只有 CI 用打过补丁的树构建才能证明。
- 预处理矩阵证明的是三个宏在 19 个配置下的取值，不是编译结果。它替代不了第 4.3 节与第 5 节那些条件在真实 `-Wunguarded-availability-new` 下的表现，只证明条件算得对。
- 全量叠加测试在 `.tmp/m180/verify` 重建：从 626 树按 `patches/*.patch` 里出现的 `--- a/` 路径复制文件、提交成基线，再按 glob 顺序逐个 `git apply --unidiff-zero` 两份 worktree dump 之外的补丁。`patches/` 的 68 个补丁文件里，两份 worktree dump（`webkit_iOS_16.3.1-worktree-20260412-004539.patch`、`webkit_iOS_16.4.1-worktree-20260411-143740.patch`）不参与循环，其余 66 张增量补丁 63 个应用、3 个跳过。跳过的是 `ios16-ipc-message-number-translation.patch`、`ios16-xpc-bootstrap-compat.patch`、`ios18-public-sdk-text-extraction-availability.patch`。前两份是因为上下文对不上被 `git apply` 拒绝：`ios16-ipc-message-number-translation.patch` 在 `Connection.cpp:30` 与 `Connection.h:452` 匹配不到，它另有一份 `-626.patch` 按树形状二选一；`ios16-xpc-bootstrap-compat.patch` 在 `AuxiliaryProcess.h:213` 与 `XPCServiceEntryPoint.h:93` 匹配不到。第三份要的 `Source/WebKit/WebKitSwift/TextExtraction/WKTextExtractionItem.swift` 在 626 树里不存在。

下面这段脚本重建同一棵全量树，落在 `.tmp/m180/attrib/full`，与 `.tmp/m180/verify` 用 `diff -rq --exclude=.git` 比对为空；同时从同一个基线建一棵只打本文两张补丁的树 `.tmp/m180/attrib/solo`，用于归因。

```sh
# 在任意目录执行；三处路径都写成绝对变量。
# R 指向同时含有本文两张补丁的树：合并前用分支工作树，合并后改回仓库根。
R=/home/real186/project/ipad-pro-m2/WebKitPlayground/.tower/worktrees/wt-180
T=/home/real186/project/ipad-pro-m2/.tmp/m180/attrib
B=/home/real186/project/ipad-pro-m2/.tmp626
rm -rf "$T"; mkdir -p "$T/base" "$T/full" "$T/solo"
# 1) 基线：patches/*.patch 里每个 --- a/<path> 对应的 626 树文件
python3 - "$T" "$B" "$R" <<'PY'
import glob,re,os,sys,shutil
T,B,R=sys.argv[1:4]
paths=set()
for f in sorted(glob.glob(os.path.join(R,'patches/*.patch'))):
    for m in re.finditer(r'^--- a/(\S+)', open(f,encoding='utf-8',errors='replace').read(), re.M):
        paths.add(m.group(1))
for p in sorted(paths):
    src=os.path.join(B,p)
    if os.path.exists(src):
        dst=os.path.join(T,'base',p)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
PY
cp -a "$T/base/." "$T/full/"; cp -a "$T/base/." "$T/solo/"
for d in full solo; do
  git -C "$T/$d" init -q .
  git -C "$T/$d" add -A -f
  git -C "$T/$d" -c user.name=b -c user.email=b@b commit -q -m baseline
done
# 2) full 按 glob 顺序逐个打，两份 worktree dump 不参与
for p in "$R"/patches/*.patch; do
  case "$(basename "$p")" in webkit_iOS_*-worktree-*) continue;; esac
  git -C "$T/full" apply --unidiff-zero "$p" || echo "skip $(basename "$p")"
done
# 3) solo 只打本文两个补丁，任一张失败即中止
for b in ios16-writing-tools-deployment-gate.patch \
         ios16-text-cursor-and-conversation-context-gate.patch; do
  git -C "$T/solo" apply --unidiff-zero "$R/patches/$b" || { echo "apply failed: $b"; exit 1; }
done
test -n "$(git -C "$T/solo" diff --name-only)" || { echo "solo 未被修改"; exit 1; }
git -C "$T/solo" diff --stat
# 4) 归因：只出现在 full、不出现在 solo 的行，按 glob 顺序归属到第一张新增它的补丁
python3 - "$T" "$R" <<'PY'
import glob,re,os,sys
T,R=sys.argv[1:3]
def lines(p): return set(l for l in open(p,encoding='utf-8',errors='replace').read().split('\n') if l.strip())
target='Source/WTF/wtf/PlatformHave.h'
need=lines(f'{T}/full/{target}') - lines(f'{T}/solo/{target}')
print('lines only in full:', len(need))
covered=set(); n=0
for f in sorted(glob.glob(os.path.join(R,'patches/*.patch'))):
    if re.match(r'webkit_iOS_.*-worktree-', os.path.basename(f)): continue
    txt=open(f,encoding='utf-8',errors='replace').read()
    cur=None; added=set()
    for line in txt.split('\n'):
        if line.startswith('diff --git '): cur=line.split(' b/')[-1] if ' b/' in line else None
        elif line.startswith('+++ b/'): cur=line[6:]
        elif cur==target and line.startswith('+') and not line.startswith('+++'): added.add(line[1:])
    new = added & need - covered
    if new: n+=1; covered |= new
print('patches:', n, 'unaccounted:', len(need-covered))
PY
```

`R` 必须指向同时含有这两张补丁的树。合并之前主检出的 `patches/` 只有 66 张，缺 `ios16-writing-tools-deployment-gate.patch` 与 `ios16-text-cursor-and-conversation-context-gate.patch`：在那里跑，两处 `git apply` 都会失败，`full` 照常跑完而 `solo` 停在裸基线，归因结果失去前提。脚本对两处 `apply` 都写了 `|| exit 1`，并在打完后要求 `git -C "$T/solo" diff --name-only` 非空，缺少补丁时以退出码 1 中止。合并之后把 `R` 改回 `/home/real186/project/ipad-pro-m2/WebKitPlayground` 即可，断言无需改动。

单独应用的结果与这一份全量叠加逐文件比对：两棵树共 104 份文件，其中 103 份两边都有，25 份逐字节相同、78 份不同；另一份 `Source/WebKit/Platform/IPC/MessageNumberTranslation.h` 只出现在全量树，由 `ios16-ipc-message-number-translation-626.patch` 新建。本文改的五份里，`PlatformEnableCocoa.h`、`WKWebViewConfiguration.h`、`WKWebViewConfiguration.mm` 三份逐字节相同；`WKWebView.mm` 有 `ios16-liquid-glass-deployment-gate.patch` 带来的改动，`diff -u` 数到 4 行新增、2 行删除、3 个 hunk（两处 `#else` 改成 `#elif HAVE(LIQUID_GLASS)`，一处加 `#if HAVE(LIQUID_GLASS)` 与 `#endif`，两处 `#else` 是被替换的旧行）；`PlatformHave.h` 里本文那两个宏块与单独应用的结果完全相同。

`PlatformHave.h` 其余部分与单独应用不同，差异来自 20 张增量补丁。上面第 4 步按「只出现在全量叠加树、不出现在单独应用树的行」统计，输出 `lines only in full: 200` 与 `patches: 20 unaccounted: 0`，也就是这个文件有 200 行这样的内容，逐个归属到补丁时 20 张各认领一部分、剩余 0 行无归属：`ios16-advanced-privacy-protections-deployment-gate` 10 行、`ios16-avaudioapplication-deployment-gate` 11 行、`ios16-avsamplebuffer-video-renderer-gate` 6 行、`ios16-cg-path-continuous-rounded-rect-gate` 11 行、`ios16-cgstyle-colormatrix-blur-gate` 6 行、`ios16-cm-tagged-buffer-group-gate` 2 行、`ios16-content-swipe-gesture-recognizer-deployment-gate` 11 行、`ios16-corecrypto-curve25519-inline` 11 行、`ios16-coregraphics-pdf-area-of-interest-gate` 5 行、`ios16-ctfontmanager-memory-safe-gate` 12 行、`ios16-imageio-hdr-surface-gate` 26 行、`ios16-iosurface-alpha-channel-mode-gate` 8 行、`ios16-material-hosting-deployment-gate` 17 行、`ios16-nsurl-encoding-invalid-characters-gate` 5 行、`ios16-passkit-deferred-payment-gate` 8 行、`ios16-platform-have-deployment-gates` 23 行、`ios16-secure-coding-nsurlrequest-gate` 3 行、`ios16-ui-glass-effect-deployment-gate` 7 行、`ios16-ui-window-scene-geometry-coordinate-space-gate` 9 行、`ios16-uitouch-rollangle-deployment-gate` 9 行。统计按行去重后计一次，同一行被多张补丁新增时只归给 glob 顺序里第一张；同一张补丁内重复出现的同一行也只计一次。

没有在 626 树上直接打补丁（那棵树只读）。
