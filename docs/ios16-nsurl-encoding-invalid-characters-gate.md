# 626 树在 iOS 16.1 部署目标下会把 NSURL 的 iOS 17 初始化器编进粘贴板路径

`patches/ios16-nsurl-encoding-invalid-characters-gate.patch` 恢复 18.3.1 树给
`HAVE_NSURL_ENCODING_INVALID_CHARACTERS` 加的版本条件，`scripts/check-nsurl-encoding-invalid-characters-gate.py`
验证补丁生效并保住消费方文件的 `#else` 分支。行号取自 `/home/real186/project/ipad-pro-m2/.tmp626`
（下称 626 树，HEAD `2c78fb2b07`）与 `/home/real186/project/ipad-pro-m2/.tmp183/wk183`（下称 18.3.1
树，HEAD `1b670a0c03`）两棵未打补丁的检出。

## 1. 626 树对所有 COCOA 平台定义这个宏，18.3.1 按部署目标判断

626 树的定义在 `Source/WTF/wtf/PlatformHave.h:1472-1474`：

```c
#if PLATFORM(COCOA)
#define HAVE_NSURL_ENCODING_INVALID_CHARACTERS 1
#endif
```

18.3.1 树的同名块在 `PlatformHave.h:1669-1675`，五个平台各带版本条件，没有 `!defined` 守卫：

```c
#if (PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) \
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000) \
    || PLATFORM(VISION) \
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 100000) \
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 170000)
#define HAVE_NSURL_ENCODING_INVALID_CHARACTERS 1
#endif
```

`__IPHONE_OS_VERSION_MIN_REQUIRED` 在 16.1 目标上取 `160100`，iOS 与 macCatalyst 子句为假，宏不定义。

宏在 626 树的 `Source/` 里只命中一个文件的一处使用，两次检索合起来是两行。定义用不带括号的写法：

```
$ grep -rn HAVE_NSURL_ENCODING_INVALID_CHARACTERS Source/
Source/WTF/wtf/PlatformHave.h:1473:#define HAVE_NSURL_ENCODING_INVALID_CHARACTERS 1
```

使用处是带括号的 `HAVE(...)`，这个写法才不会命中 `PlatformHave.h` 的那一行：

```
$ grep -rn 'HAVE(NSURL_ENCODING_INVALID_CHARACTERS)' Source/
Source/WebCore/platform/ios/PlatformPasteboardIOS.mm:454:#if HAVE(NSURL_ENCODING_INVALID_CHARACTERS)
```

工作流全文没有 `-DHAVE_...=` 形式的命令行覆盖，编译器读的就是这一段。

## 2. 消费方只有一处发送，两棵树都已带 `#else` 分支

626 树 `PlatformPasteboardIOS.mm:449-464` 的 `addRepresentationsForPlainText` 是唯一使用这个宏的地方：

```objc
static void addRepresentationsForPlainText(WebItemProviderRegistrationInfoList *itemsToRegister, const String& plainText)
{
    if (plainText.isEmpty())
        return;

#if HAVE(NSURL_ENCODING_INVALID_CHARACTERS)
    RetainPtr platformURL = adoptNS([[NSURL alloc] initWithString:plainText.createNSString().get() encodingInvalidCharacters:NO]);
#else
    RetainPtr platformURL = adoptNS([[NSURL alloc] initWithString:plainText.createNSString().get()]);
#endif

    if (URL(platformURL.get()).isValid())
        [itemsToRegister addRepresentingObject:platformURL.get()];
    ...
}
```

`#if` 分支在第 455 行，用 `-initWithString:encodingInvalidCharacters:`；`#else` 分支在第 457 行，用
`-initWithString:`。两条分支的接收者、参数和返回值类型相同，宏只决定编译哪一条，其它代码不受影响。

18.3.1 树的同一函数在 `:435-452`，形态相同，`:441` 用 `+URLWithString:encodingInvalidCharacters:`，
`:443` 用 `+URLWithString:`。

两个事实一起构成补丁的安全前提。第一，`#else` 分支在两棵树里都已经存在，关掉宏选中的是树里已有的
代码，不是本补丁新写的代码。第二，两棵树的 `#else` 分支各自使用一个 16.1 已实现的初始化器，626 树用
`-initWithString:`，18.3.1 树用 `+URLWithString:`；两者写法不同，作用相同，都在 16.1 上把同一段文本转成
URL，所以 16.1 上的行为与 18.3.1 树一致。

## 3. 16.1 设备上没有这两个初始化器，对照组存在

tower 于 2026-12-13 在 iPad14,4（Darwin 22.1.0，iOS 16.1）上通过 ctypes 调用
`/usr/lib/libobjc.A.dylib` 的 `class_respondsToSelector`，对 `NSURL` 读数如下。读数由 tower 提供，不是
本人在本机复跑的结果：

| selector | 读数 |
| --- | --- |
| `-initWithString:encodingInvalidCharacters:` | false |
| `+URLWithString:encodingInvalidCharacters:` | false |
| `-initWithString:` | true |

第三行是正对照：同一批调用能在同一个类上找到确实存在的初始化器，所以前两行的 false 不是探测方式的
产物。16.1 的 Foundation 既没有实例方法也没有类方法形式的 iOS 17 初始化器，`#if` 分支里的那次发送在
16.1 上会以 `unrecognized selector sent to instance` 终止进程。

## 4. 补丁的改动

一个文件、一个 hunk，`@@ -1469,7 +1469,16 @@`。把 626 树的两行平台条件换成 18.3.1 的五平台版本
条件，并在前面加五行注释记录第 3 节的设备读数与 `#else` 分支的存在。改写后的条件与 18.3.1 树逐字相同：

```c
#if (PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 140000) \
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000) \
    || PLATFORM(VISION) \
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 100000) \
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 170000)
```

没有按 18.3.1 补 `!defined(HAVE_NSURL_ENCODING_INVALID_CHARACTERS)` 守卫：18.3.1 树本身没有这条守卫，
补丁照抄原样；626 树的 `Source/` 里也没有第二处定义这个宏，没有需要防的重复定义。

## 5. checker 的行为

`scripts/check-nsurl-encoding-invalid-characters-gate.py` 检查两件事。

第一件是宏块的取值。用 clang 的预处理器对 `#define` 所在的 `#if` 块求值，12 个用例覆盖 iOS 16.1、16.7、
17.0，macCatalyst 16.1、17.0，macOS 13、14，visionOS，tvOS 16、17，watchOS 9、10。每个用例只提供
`PlatformLegacy.h` 对该平台确实会定义的 `WTF_PLATFORM_*` 宏。切出宏块的方式是找 `#define` 所在行再向上
找最近的 `#if`、向下找最近的 `#endif`，所以补丁改了条件写法仍然能切出正确的块。

第二件是消费方文件的形态。脚本解析 `PlatformPasteboardIOS.mm`，定位
`#if HAVE(NSURL_ENCODING_INVALID_CHARACTERS)` 块，要求 `#else` 分支存在，并在这两个分支里各找一次初始化器：
`#if` 分支必须含 `encodingInvalidCharacters:`，`#else` 分支必须不含。两个分支都按内容检查，不比对固定
表达式，`#else` 分支只要求非空且不重复这个片段，所以两棵树各自的 16.1 初始化器都能满足这条检查。
只检查宏块不够，因为删掉 `#else` 分支的文件会让宏的关闭值一条初始化器都没有：头文件的门禁看起来完全
正确，16.1 构建却在编译这一处失败。删掉 `#else` 分支的变异体见第 6 节。

`--needs-gate` 三码：0 表示需要补丁，1 表示块无法求值，3 表示不需要（已经按版本判断，或者树里根本没有
这个宏）。宏块不存在时普通模式打印 `SKIP` 并退出 0，那是 17.0 之前的标签形态，补丁在那里无法套用；
此时仍会检查消费方的两个分支。

## 6. 实测退出码

命令在仓库根执行，`W` 指 `/home/real186/project/ipad-pro-m2/.tmp626`，`T` 指
`.tmp/fixurlencoding-worker/patched626`，后者是 626 树这两个文件的副本套上本补丁后的结果。检查器路径
为 `scripts/check-nsurl-encoding-invalid-characters-gate.py`，两个参数分别是 `--platform-have` 与
`--pasteboard`。

| 树 | 普通模式 | `--needs-gate` |
| --- | --- | --- |
| 626 未打补丁 | 1 | 0 |
| 626 打补丁 | 0 | 3 |
| 18.3.1 | 0（打印 PASS，宏块已按版本判断） | 3 |
| 头文件不存在 | 1 | — |
| 头文件里删掉整个宏块 | 0（打印 SKIP） | 3 |

18.3.1 树那一行打印 `PASS` 而不是 `SKIP`：18.3.1 树定义了这个宏（带版本条件），checker 要验的就是这个块。
`SKIP` 只出现在树里根本没有这个宏的时候，也就是 17.0 之前的标签，最后一行的构造就是把 626 树
`:1472-1474` 的三行整块删掉。

未打补丁的 626 树在普通模式下有 6 项失败，都是同一个读数：iOS 16.1、iOS 16.7、macCatalyst 16.1、
macOS 13、tvOS 16、watchOS 9 六个低于 17.0 的用例都得到 1。iOS 17.0、macCatalyst 17.0、macOS 14、
visionOS、tvOS 17、watchOS 10 六个用例本来就期望 1，因此通过。`--needs-gate` 在未打补丁的树上打印的
第一行是 `needed: iOS 16.1 evaluates HAVE_NSURL_ENCODING_INVALID_CHARACTERS to 1, expected 0`。

删除 `#else` 分支的变异体：从打补丁的副本里删掉 `:456-457` 两行（`#else` 与其后的初始化器），普通模式
打印

```
FAIL .../PlatformPasteboardIOS.mm: the #else arm is gone, so a 16.1 build has no initializer for the macro's off value
```

并以 1 退出。此时宏块本身的 12 个用例全部通过，失败只来自消费方检查，说明这条断言确实独立生效。

补丁的套用验证在 626 树的副本上做：`git apply --unidiff-zero --check` 与 `patch -p1 --dry-run` 都返回 0。
hunk 头的计数按正文逐行核对过：旧侧 7 行（6 行上下文加 1 行删除），新侧 16 行（6 行上下文加 10 行新增），
与 `@@ -1469,7 +1469,16 @@` 一致。

## 7. 工作流的注册位置

checker 在 `.github/workflows/build-webkit.yml` 里被调用三次（预检、应用成功后的复检、独立 gate 步骤），注册点与已合并的三个部署门禁补丁同形：

| 位置 | 构造 | 作用 |
| --- | --- | --- |
| 每 ref 的默认值 | `ref_needs_nsurl_encoding_gate=0` | 初始化标志 |
| 预检 | `python3 scripts/check-nsurl-encoding-invalid-characters-gate.py --needs-gate` | 调用 `--needs-gate`，0 记 1（`ref_needs_nsurl_encoding_gate=1`），3 视为跳过，其余退出码打 `::error::` 并终止 |
| 回显 | `echo "the NSURL encoding initializer gate patch is required in ${WEBKIT_REF}: ${ref_needs_nsurl_encoding_gate}"` | 打印该 ref 是否需要本补丁 |
| 应用循环的跳过分支 | `ios16-nsurl-encoding-invalid-characters-gate.patch)` 臂里的 `if [ "$ref_needs_nsurl_encoding_gate" = 1 ]` | 补丁不套用且 flag 为 1 时打 `REQUIRED PATCH DOES NOT APPLY` 并退出 1 |
| 应用成功后的复检 | 应用循环 `for p in patches/*.patch` 的循环体里 `if [ "$(basename "$p")" = ios16-nsurl-encoding-invalid-characters-gate.patch ]` 之后的那次调用 | 补丁套上但没有实际效果时打 `PATCH APPLIED BUT HAS NO EFFECT: $p` 并退出 1 |
| 独立 gate 步骤 | 步骤标题 `Check the NSURL encoding initializer is unreachable from the 16.1 build` | 条件为 `if: inputs.apply_patch == 'true'` |

预检与复检都要求 `PlatformHave.h` 与 `PlatformPasteboardIOS.mm` 同时存在，因为 checker 两个文件都读。

跳过条件按树形态决定，不看 ref 名：18.3.1 树已经按部署目标判断，`--needs-gate` 返回 3，补丁走跳过分支。

## 8. 验证范围与未验证项

本文的读数来自源码、预处理器求值与 checker 退出码，没有做真实构建，也没有在设备上复跑那批 selector
探测（那批读数是 tower 提供的）。

工作流改动的验证是静态的：YAML 能被 `yaml.safe_load` 解析，本 tip 的 `.github/workflows/build-webkit.yml` 共 60 个步骤，其中 54 个带 `run:` 块，
54 个全部通过 `bash -n`。没有触发真实的 GitHub Actions 运行。
