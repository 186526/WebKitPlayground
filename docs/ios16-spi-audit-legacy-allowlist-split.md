# 626 树的 WebCore SPI 审计把六个 16.1 上都会编掉的名称报成未使用，以及只给它们加 17.0 版本门的补丁

`patches/ios16-spi-audit-legacy-allowlist-split.patch` 从 `Source/WebCore/Configurations/AllowedSPI-legacy.toml` 的 132 行那个 `[[legacy]]` 块里删掉六个名称，把它们移进四个各自带 `requires-os = ["iOS >= 17.00"]` 的新块。本文记录这六个名称在 16.1 部署目标下为什么全部编掉、审计为什么把它们报成未使用、这条门为什么必须是 `requires-os` 而不是 `requires`、以及工作流按什么条件跳过这条补丁。

前四个名称来自 run `49002233461` 的四条审计错误；后两个是 `-[NSMutableURLRequest _setUseEnhancedPrivacyMode:]` 与 `-[NSMutableURLRequest _useEnhancedPrivacyMode]`，由同一条策略指令纳入：`HAVE(SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS)` 打上 17.0 版本门之后，这两个 selector 在 16.1 构建里不再有任何引用，审计会对它们报出同一类错误。它们与高级隐私宏的关系见 `docs/ios16-advanced-privacy-protections-deployment-gate.md`。

行号取自两棵未打补丁的检出：`/home/real186/project/ipad-pro-m2/.tmp626`（下称 626 树，HEAD `2c78fb2b07`）与 `/home/real186/project/ipad-pro-m2/.tmp183/wk183`（下称 18.3.1 树，HEAD `1b670a0c03`）。构建读数取自 run `49002233461` 的 `build-diagnostics` 工件，`build.log` 共 142204 行。

## 1. 失败点是 target WebCore 的 Audit SPI use 阶段，四条错误都指向同一个 allowlist 文件

`build.log:142202` 处记录了最后一个失败的命令：

```
PhaseScriptExecution Audit\ SPI\ use .../WebCore.build/Release-iphoneos/WebCore.build/Script-DDFD2AD22C93BD2700ACE884.sh (in target 'WebCore' from project 'WebCore')
```

`:142198` 是 `** BUILD FAILED **`。四条错误在 `:142083` 到 `:142086`，原文逐条如下：

```
.../Source/WebCore/Configurations/AllowedSPI-legacy.toml: error: allowed class "PKDisbursementPaymentRequest" is not used
.../Source/WebCore/Configurations/AllowedSPI-legacy.toml: error: allowed selector "initWithMediaEnvironment:" is not used
.../Source/WebCore/Configurations/AllowedSPI-legacy.toml: error: allowed symbol "UIAccessibilityAcceptedInlineTextCompletion" is not used
.../Source/WebCore/Configurations/AllowedSPI-legacy.toml: error: allowed symbol "UIAccessibilityInlineTextCompletion" is not used
```

这些诊断文本的格式来自 `Tools/Scripts/libraries/webkitapipy/webkitapipy/reporter.py:69-71`：`{file}: {severity}: allowed {kind} "{name}" is not used`。`:142157` 另有 WebCore 的 `Sandboxing turned-off for 'Audit SPI use'` 说明，可以确认这个阶段确实跑了。

## 2. 六个名称都落在同一个 15 块文件的第 132 行那个块里

626 树的 `AllowedSPI-legacy.toml` 共 896 行、15 个 `[[legacy]]` 块，块头分别在第 4、20、26、37、44、52、58、65、71、88、106、113、119、125、132 行。块头在第 132 行，块体从第 133 行的 `classes = [` 起、到末行第 896 行止，整块 765 行。这一块没有 `requires`，也没有 `requires-sdk`。全文 15 块里有 12 块带这两类条件之一；不带条件的三块，块头分别在第 88、125、132 行。

六个名称在这一块里的位置：

| 名称 | 种类 | 列表 | 626 树行号 | 补丁删掉的行 |
| --- | --- | --- | --- | --- |
| `PKDisbursementPaymentRequest` | class | `classes` | 162 | hunk `@@ -159,7 +159,6 @@` |
| `initWithMediaEnvironment:` | selector | `selectors` | 309 | hunk `@@ -306,7 +303,6 @@` |
| `_setUseEnhancedPrivacyMode:` | selector | `selectors` | 251 | hunk `@@ -248,10 +247,8 @@` |
| `_useEnhancedPrivacyMode` | selector | `selectors` | 254 | 同一个 hunk |
| `UIAccessibilityAcceptedInlineTextCompletion` | symbol | `symbols` | 711 | hunk `@@ -708,8 +704,6 @@` |
| `UIAccessibilityInlineTextCompletion` | symbol | `symbols` | 712 | 同一个 hunk |

两个隐私 selector 在删除前彼此隔两行（`:252`、`:253` 是 `_standardMarkerAttributesForAttributes:` 与 `_storagePartition`），所以它们由同一个 hunk 删掉。

声明侧只有 setter 那一对在宏内：`Source/WebCore/PAL/pal/spi/cf/CFNetworkSPI.h:273-276` 的 `_useEnhancedPrivacyMode` 与 `_setUseEnhancedPrivacyMode:` 都包在 `#if HAVE(SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS)` 里，而同一文件的 `:304` 另有一条只读声明 `@property (readonly) BOOL _useEnhancedPrivacyMode;`（`NSURLRequest` 分类），它不在宏内、也不受影响。四处发送全在宏内：`Source/WebCore/platform/network/cocoa/ResourceRequestCocoa.mm:55`、`:254` 与 `Source/WebKit/NetworkProcess/cocoa/NetworkDataTaskCocoa.mm:92`、`:95`。

这些名称的核对命令：

```bash
cd /home/real186/project/ipad-pro-m2/.tmp626
grep -n '^\[\[legacy\]\]' Source/WebCore/Configurations/AllowedSPI-legacy.toml
sed -n '132p' Source/WebCore/Configurations/AllowedSPI-legacy.toml
sed -n '162p;251p;254p;309p;711p;712p' Source/WebCore/Configurations/AllowedSPI-legacy.toml
```

## 3. 六个名称的每一处引用在 16.1 部署目标下都被预处理掉

### 3.1 `PKDisbursementPaymentRequest`

声明在 `Source/WebCore/PAL/pal/cocoa/PassKitSoftLink.h:88`，实现宏在 `Source/WebCore/PAL/pal/cocoa/PassKitSoftLink.mm:71`，两者都在 `#if HAVE(PASSKIT_DISBURSEMENTS)` 之内（`PassKitSoftLink.h:87-92` 与 `PassKitSoftLink.mm:70-75`）。WebKit 侧的引用在 `Source/WebKit/Shared/ApplePay/cocoa/DisbursementRequestCocoa.mm:76`，整个文件包在 `#if HAVE(PASSKIT_DISBURSEMENTS)` 里（`:29` 开到 `:84` 关）。

626 树的 `Source/WTF/wtf/PlatformHave.h:1603-1607` 原文：

```
#if !defined(HAVE_PASSKIT_DISBURSEMENTS) \
    && (PLATFORM(MAC) \
    || PLATFORM(IOS) \
    || PLATFORM(VISION))
#define HAVE_PASSKIT_DISBURSEMENTS 1
#endif
```

`patches/ios16-platform-have-deployment-gates.patch` 的 hunk `@@ -1603,6 +1603,6 @@` 把它改成 `|| (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000)`。一条构建在 `IPHONEOS_DEPLOYMENT_TARGET=16.1` 下该开关为 0，所以 PassKitSoftLink 的两处声明与 WebKit 的那处调用都不进入编译。18.3.1 树在 `PlatformHave.h:1817-1821` 已经自带同一个 `>= 170000` 条件。

这里要区分两件事。WebKit 的 `DisbursementRequestCocoa.mm` 确实被 target WebKit 编译，但它的引用也在同一个开关之内，所以对 WebCore 的审计没有影响；审计读的是 WebCore 的 `AllowedSPI-legacy.toml`，它报告的是 target WebCore 的二进制里没有出现这个类。

### 3.2 `initWithMediaEnvironment:`

唯一的发送点在 `Source/WebCore/platform/mediastream/cocoa/AVVideoCaptureSource.mm:1238-1239`，包在 `#if ENABLE(EXTENSION_CAPABILITIES)` 之内（`:1234` 开始、`:1240` 结束）。`Source/WTF/wtf/PlatformEnable.h:1069-1072` 原文：

```
#if !defined(ENABLE_EXTENSION_CAPABILITIES) \
    && USE(EXTENSIONKIT)
#define ENABLE_EXTENSION_CAPABILITIES 1
#endif
```

`USE_EXTENSIONKIT` 的默认值来自 `Source/WTF/wtf/PlatformUse.h:374-375`：`#if !defined(USE_EXTENSIONKIT) && PLATFORM(IOS)` 时定义为 1。本项目的构建命令行给 `OTHER_CFLAGS`、`OTHER_CPLUSPLUSFLAGS` 与 `OTHER_TAPI_FLAGS` 三处都传 `-DUSE_EXTENSIONKIT=0`。这个 `-D` 让 `USE_EXTENSIONKIT` 处于已定义状态、值为 0，`PlatformUse.h:374` 的 `!defined(USE_EXTENSIONKIT)` 不成立，默认值 1 不会被写入；随后 `PlatformEnable.h:1070` 的 `USE(EXTENSIONKIT)` 展开为 0，`ENABLE_EXTENSION_CAPABILITIES` 不定义，`AVVideoCaptureSource.mm:1234-1240` 整段编掉。

### 3.3 两个 `UIAccessibility` 常量

声明在 `Source/WebCore/accessibility/ios/AccessibilityObjectIOS.mm:63` 与 `:65`，写的是 `SOFT_LINK_CONSTANT(...)`，没有守卫。两处使用在 `:286` 与 `:298`，都在 `#if HAVE(INLINE_PREDICTIONS)` 之内（`:269` 到 `:303`）。

626 树的 `PlatformHave.h:1330-1334` 原文：

```
#if !defined(HAVE_INLINE_PREDICTIONS) \
    && (PLATFORM(MAC) \
    || PLATFORM(IOS) || PLATFORM(MACCATALYST) \
    || PLATFORM(VISION))
#define HAVE_INLINE_PREDICTIONS 1
#endif
```

`patches/ios16-platform-have-deployment-gates.patch` 的 hunk `@@ -1330,6 +1330,6 @@` 同样把它改成 `>= 170000`。18.3.1 在 `:1467-1471` 已带这个条件。

这两个常量用 `SOFT_LINK_CONSTANT` 声明，声明本身不受 guard 约束，但 `dlsym` 只在 `:286` 与 `:298` 的 `addAttribute:` 处发生，而那两行在 16.1 下编掉。审计看的是二进制里有没有引用这个名称，所以它与前两个名称一样被判成未使用。

### 3.4 两个隐私 selector

这两条不是 run `49002233461` 报出的错误，而是同一条策略指令要求一并处理的名称。它们的引用全部在 `HAVE(SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS)` 之内：`Source/WebCore/PAL/pal/spi/cf/CFNetworkSPI.h:274` 一条属性声明同时给出 `_useEnhancedPrivacyMode` 读取方法与 `_setUseEnhancedPrivacyMode:` 写入方法，以及第 1 节列出的四行发送。626 树的该宏对所有 COCOA 平台恒为 1，`patches/ios16-advanced-privacy-protections-deployment-gate.patch` 给它加上 `__IPHONE_OS_VERSION_MIN_REQUIRED >= 170000`，16.1 目标下宏不定义，声明与发送一起编掉。

结果就是这两个 selector 在 16.1 的 WebCore 二进制里没有任何引用，审计会把它们报成 `allowed selector "..." is not used`，与另外四个名称的错误同形。它们出现在同一个 132 行块的 `selectors` 列表里，第 2 节的表已列出位置。

这里要区分两种「不存在」。16.1 的设备确实不实现这两个 selector（第 2 节之外，见 `docs/ios16-advanced-privacy-protections-deployment-gate.md` 第 2 节的 tower 读数），所以即使在允许表里留着它们，也没有运行时对象会接受这两条消息；把条目关在 17.0 门里，与它们会被编掉的真实原因一致。

## 4. 审计判定「未使用」的链路：门不成立的行根本进不了报告

`Tools/Scripts/libraries/webkitapipy/webkitapipy/allow.py` 的 `:46` 定义 `VERSION_REQ`，`:164` 把 `requires-os` 解析成 `AllowedSPI.RequiredVersion`；`sdkdb.py:401-406` 把每条 `requires_os` 写成 `condition_chain` 的一行，`:86-96` 的 `semver_to_int("17.00")` 得 170000。`:452` 把本次报告的平台最低版本写成 `__OS_VERSION_iOS`，来源是 `report.min_os`，也就是被审计二进制的 dyld platform minos，等于 `IPHONEOS_DEPLOYMENT_TARGET`。

`:478-495` 的 `_materialize_active_conditions` 用递归 CTE 沿 `condition_chain` 走一遍，只把链上每个条件都成立的 allowlist 条目放进 `active_cond`。`:537` 的未使用查询带 `HAVING allow_found > 0`，也就是说只有「导入表里出现了该名称」且「allowlist 里有可用条目」的配对才会进入结果。一个带 `requires-os` 但条件不成立的条目，两个条件都不满足，既不产生「未使用」，也不产生「未识别」。

这就是本补丁的机制：把六个名称放进一个在 16.1 下不成立的块里，审计完全看不到它们，四条错误消失、另两条不会出现。这不是把错误藏起来——那六个名称在 16.1 的 WebCore 二进制里确实一次都没有出现，允许表里也不该有它们。

## 5. 四块都写 `requires-os` 而不是 `requires`：审计看到的开关与真实编译的开关不是一套

`requires` 读的是 `ENABLE_*`、`HAVE_*` 一类的开关，这些开关由 `audit-spi` 从参数文件里读入。`program.py:114` 把 `-D` 收集到 `args.defines`，`program.py:308-309` 把它们一律登记成值 1：

```python
    if args.defines:
        db.add_conditions({d: 1 for d in args.defines})
```

`audit-spi-if-needed.sh:46` 把 `platform-enabled-swift-args.${arch}.resp` 作为 `@` 前缀的参数文件传给 `audit-spi`。这个 `.resp` 由 `Source/WTF/Scripts/generate-platform-args:82-84` 生成，命令行只有 `GCC_PREPROCESSOR_DEFINITIONS`，不含 `OTHER_CFLAGS`。

两者在本次构建里确实分叉了，有直接读数。run `49002233461` 的 `build.log:124048` 是 `DerivedSources/WebCore/platform-enabled-swift-args.arm64e.resp` 的内容，其中含 `-DENABLE_EXTENSION_CAPABILITIES` 与 `-DUSE_EXTENSIONKIT`。同一次构建里 `AVVideoCaptureSource.mm` 的真实编译命令行在 `:137803`，里面是 `-DUSE_EXTENSIONKIT\=0`（`xcodebuild` 把等号打印成 `\=`），`ENABLE_EXTENSION_CAPABILITIES` 出现 0 次。

分叉的原因：`.resp` 生成时读不到 `OTHER_CFLAGS` 里的 `-DUSE_EXTENSIONKIT=0`，`PlatformUse.h:374-375` 于是把 `USE_EXTENSIONKIT` 定为 1，`PlatformEnable.h:1069-1072` 随之把 `ENABLE_EXTENSION_CAPABILITIES` 定为 1；真实编译带着 `=0`，这一串推导不成立，宏不定义。`program.py:308-309` 把所有 `-D` 记成 1，也表达不出「值为 0」。

这条读数落到六个名称上：

| 名称 | 审计侧对相关开关的读数 | 若写 `requires` 的表现 |
| --- | --- | --- |
| `initWithMediaEnvironment:` | `ENABLE_EXTENSION_CAPABILITIES` 被读成 1，真实编译里未定义 | `requires = ["!ENABLE_EXTENSION_CAPABILITIES"]` 会碰巧关掉该条目，依据的是审计自己的错误读数 |
| `PKDisbursementPaymentRequest` | 参数文件里没有 `HAVE_PASSKIT_DISBURSEMENTS`（部署门改成 `>= 170000` 后它为假，`generate-platform-args:59-62` 只收值为 1 的 `HAVE_` 名） | 写 `requires = ["HAVE_PASSKIT_DISBURSEMENTS"]` 会成立，但它复述的是审计的推导，与补丁要解决的行为无关 |
| 两个 `UIAccessibility` 常量 | 参数文件里没有 `HAVE_INLINE_PREDICTIONS`，同上 | 同上 |
| 两个隐私 selector | 参数文件里没有 `HAVE_SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS`，同上 | 同上 |

`requires-os` 不经过这条推导。`sdkdb.py:452` 把 `__OS_VERSION_iOS` 写成 `report.min_os`，也就是被审计二进制自己的 dyld platform minos，等于 `IPHONEOS_DEPLOYMENT_TARGET`；`semver_to_int("17.00")` 得 170000（`sdkdb.py:86-96`），与 `PlatformHave.h` 里那两个 `>= 170000` 是同一个阈值。四块统一写 `requires-os = ["iOS >= 17.00"]`：它与六个名称被编掉的真实原因一一对应，对六个名称是同一种写法，也不依赖审计对 `ENABLE_*` 的推导，而那一推导在本次构建里已有上面的反例。

## 6. 补丁的五个 hunk 与四段注释

补丁 103 行、5 个 hunk。前四个是删除：`@@ -159,7 +159,6 @@`、`@@ -248,10 +247,8 @@`、`@@ -306,7 +303,6 @@`、`@@ -708,8 +704,6 @@`。第五个是 `@@ -894,3 +888,62 @@`，在文件末尾追加四个块：

- 第一个块只有 `classes = ["PKDisbursementPaymentRequest"]`，带一段注释说明 `HAVE(PASSKIT_DISBURSEMENTS)` 的守卫位置，以及为什么 WebKit 侧的 `DisbursementRequestCocoa.mm` 引用不影响 WebCore 的审计结论；
- 第二个块只有 `selectors = [{ name = "initWithMediaEnvironment:", class = "?" }]`，注释指向 `AVVideoCaptureSource.mm` 与 `PlatformEnable.h` 的那条链，以及 `-DUSE_EXTENSIONKIT=0` 为什么不进审计侧；
- 第三个块把两个 `UIAccessibility` 常量放在同一个 `symbols` 列表里，注释说明声明无守卫但两处使用都在 `HAVE(INLINE_PREDICTIONS)` 之内。两个常量共用一块，因为它们共用同一个 guard；拆成两块也能通过逐名称检查，所以检查脚本另外断言它们必须在同一块；
- 第四个块把两个隐私 selector 放在同一个 `selectors` 列表里，注释说明 `HAVE(SYSTEM_SUPPORT_FOR_ADVANCED_PRIVACY_PROTECTIONS)` 的 17.0 版本门让声明与发送一起编掉。两个 selector 共用一块，同样因为它们共用同一个 guard，检查脚本也断言它们必须在同一块。

四块都写 `requires-os = ["iOS >= 17.00"]`，没有一块写 `requires`。第四块的注释与 `ios27-*` 系列的写法一致：版本门只写 `requires-os`。

## 7. 判据与检查脚本

`scripts/check-allowedspi-legacy-split.py` 只用标准库，不 import `webkitapipy`（18.3.1 树根本没有 `Tools/Scripts/libraries/webkitapipy`，脚本要在两棵树上跑）。它按行解析 `[[legacy]]` 块，只认本文件用到的三种列表形状与五种键；遇到读不懂的键或没闭合的列表就返回 1，不会半读半过。

它断言的六项：

1. 六个名称各出现恰好一次，所以 `allow.py:232-234` 的重复检查不会触发，且没有任何一处落在无版本条件的块里；
2. 所属块带 `requires-os`，值恰好等于 `["iOS >= 17.00"]`；
3. 所属块不带 `requires`，否则就是审计读不到的开关；
4. 名称落在补丁写的那类列表里（`PKDisbursementPaymentRequest` 在 `classes`、三个 selector 在 `selectors`、两个 symbol 在 `symbols`）；
5. 两个 `UIAccessibility` 常量在同一个块里，且该块只有这两个 symbol；
6. 两个隐私 selector 在同一个块里，且该块只有这两个 selector。

退出码：

| 退出码 | 含义 |
| --- | --- |
| 0 | 所有要求成立，打印 `OK`；或者该 ref 没有 `AllowedSPI-legacy.toml`（18.3.1 树），打印 `SKIP` |
| 1 | 有要求不成立，或者文件不能按本脚本理解的形状读取，或者文件存在但打不开（此时打印一行 `cannot read <路径>: <原因>`） |
| 3 | 加了 `--needs-patch` 且不需要补丁：文件已经满足全部要求，或者该 ref 根本没有这个文件 |

`--needs-patch` 给工作流的应用前判定用，语义与 `check-asc-selector-guards.py --needs-guard` 一致：0 表示该 ref 需要补丁，3 表示不需要。补丁落地之后还会再跑一次普通模式，那一次才是「补丁确实生效」的证据。

## 8. 两棵树上的读数

未打补丁的 626 树：

```
$ python3 scripts/check-allowedspi-legacy-split.py --toml /home/real186/project/ipad-pro-m2/.tmp626/Source/WebCore/Configurations/AllowedSPI-legacy.toml
FAIL: .../AllowedSPI-legacy.toml: PKDisbursementPaymentRequest sits in the block at line 132, which has no requires-os clause; an ungated entry is compiled in at 16.1 and reported as not used
FAIL: .../AllowedSPI-legacy.toml: initWithMediaEnvironment: sits in the block at line 132, which has no requires-os clause; an ungated entry is compiled in at 16.1 and reported as not used
FAIL: .../AllowedSPI-legacy.toml: UIAccessibilityAcceptedInlineTextCompletion sits in the block at line 132, which has no requires-os clause; an ungated entry is compiled in at 16.1 and reported as not used
FAIL: .../AllowedSPI-legacy.toml: UIAccessibilityInlineTextCompletion sits in the block at line 132, which has no requires-os clause; an ungated entry is compiled in at 16.1 and reported as not used
FAIL: .../AllowedSPI-legacy.toml: _useEnhancedPrivacyMode sits in the block at line 132, which has no requires-os clause; an ungated entry is compiled in at 16.1 and reported as not used
FAIL: .../AllowedSPI-legacy.toml: _setUseEnhancedPrivacyMode: sits in the block at line 132, which has no requires-os clause; an ungated entry is compiled in at 16.1 and reported as not used
.../AllowedSPI-legacy.toml: 15 [[legacy]] block(s), 0 with requires-os = ['iOS >= 17.00']
rc=1
```

加 `--needs-patch` 时同一份文件的读数是 `NEEDS PATCH: 6 requirement(s) fail`、`rc=0`。

把 626 树的文件按补丁应用到一份副本后：

```
$ python3 scripts/check-allowedspi-legacy-split.py --toml Source/WebCore/Configurations/AllowedSPI-legacy.toml
Source/WebCore/Configurations/AllowedSPI-legacy.toml: 19 [[legacy]] block(s), 4 with requires-os = ['iOS >= 17.00']
OK: the six names sit in their groups in blocks gated at iOS >= 17.00
rc=0
$ python3 scripts/check-allowedspi-legacy-split.py --needs-patch --toml Source/WebCore/Configurations/AllowedSPI-legacy.toml
Source/WebCore/Configurations/AllowedSPI-legacy.toml: 19 [[legacy]] block(s), 4 with requires-os = ['iOS >= 17.00']
no patch needed: the six names already sit in their own gated blocks
rc=3
```

18.3.1 树：

```
$ python3 scripts/check-allowedspi-legacy-split.py --toml /home/real186/project/ipad-pro-m2/.tmp183/wk183/Source/WebCore/Configurations/AllowedSPI-legacy.toml
SKIP: .../AllowedSPI-legacy.toml does not exist at this ref, so this tag runs no WebCore SPI audit
rc=0
$ python3 scripts/check-allowedspi-legacy-split.py --needs-patch --toml /home/real186/project/ipad-pro-m2/.tmp183/wk183/Source/WebCore/Configurations/AllowedSPI-legacy.toml
not needed: .../AllowedSPI-legacy.toml does not exist at this ref, so this tag runs no WebCore SPI audit
rc=3
```

两种模式在这里必须都答「不需要补丁」：文件不存在就没有可打补丁的对象，`git apply --check` 在 18.3.1 树上也确实返回 1。如果 `--needs-patch` 在文件缺失时返回 0，应用循环会把一个必然失败的补丁判成必需，与同一棵树上 `--check` 的结论相反。

18.3.1 树确实没有这个文件：`find Source -name 'AllowedSPI*'` 返回空，`WebCore.xcconfig` 里 `WK_AUDIT_SPI` 出现 0 次。同样的读数在 `patches/` 里那条补丁的 `git apply --check` 上复现：626 树 `rc=0`，18.3.1 树 `rc=1`，报错是 `Source/WebCore/Configurations/AllowedSPI-legacy.toml: 没有那个文件或目录`。两棵树执行后 `git status --porcelain` 都是空，`--check` 不落盘。

## 9. 工作流里的注册

工作流在 `.github/workflows/build-webkit.yml` 的决策步骤里初始化 `ref_needs_spi_audit_legacy_split=0`，并由 `check-allowedspi-legacy-split.py --needs-patch` 计算它：

```bash
if [ -f WebKit/Source/WebCore/Configurations/AllowedSPI-legacy.toml ]; then
  allowedspi_split_status=0
  python3 scripts/check-allowedspi-legacy-split.py --needs-patch \
    --toml WebKit/Source/WebCore/Configurations/AllowedSPI-legacy.toml || allowedspi_split_status=$?
  if [ "$allowedspi_split_status" = 0 ]; then
    ref_needs_spi_audit_legacy_split=1
  elif [ "$allowedspi_split_status" != 3 ]; then
    echo "::error::check-allowedspi-legacy-split.py cannot read WebKit/Source/WebCore/Configurations/AllowedSPI-legacy.toml, so whether ${WEBKIT_REF} needs patches/ios16-spi-audit-legacy-allowlist-split.patch cannot be decided."
    exit 1
  fi
fi
```

文件不存在时不进这个判定，标志保持 0。三种退出码在这里各自落到不同分支：0 置标志为 1，3 保持 0，其余（也就是 `check-allowedspi-legacy-split.py` 用 1 表示的「文件读不出来」）打印一条 `::error::` 并终止运行。最后这一步是必须的：文件存在但读不出来时，该 ref 是否需要补丁这个问题没有答案，把它当成跳过就会让一棵未打补丁的树进入构建，而那道门禁从未被判定过。回显行是 `the WebCore SPI audit allowlist split is required in ${WEBKIT_REF}`，与其余 `ref_*` 标志放在一起。

应用循环的 `case` 臂从 `ios16-spi-audit-legacy-allowlist-split.patch)` 这一行开始，位置紧接 `ios16-asc-presenter-login-choice-guards.patch` 的臂之后、`ios16-uikit-scrollbar-color-spi-deployment-gate.patch` 的臂之前。语义是：`git apply --check` 失败才进入该臂；标志为 1 时打印 `REQUIRED PATCH DOES NOT APPLY: $p` 并 `exit 1`；标志为 0 时打印 `<ref> has no ungated legacy WebCore SPI name to split: $p` 并跳过。`--check` 成功时补丁直接应用，不经过这个臂。

应用成功之后还有一道效果检查，由 `basename "$p")" = ios16-spi-audit-legacy-allowlist-split.patch` 这段 `if` 触发：

```bash
if [ "$(basename "$p")" = ios16-spi-audit-legacy-allowlist-split.patch ]; then
  if ! python3 scripts/check-allowedspi-legacy-split.py \
      --toml WebKit/Source/WebCore/Configurations/AllowedSPI-legacy.toml; then
    echo "PATCH APPLIED BUT HAS NO EFFECT: $p"
    exit 1
  fi
fi
```

这道检查不能省。`--needs-patch` 的答案里「文件仍需要补丁」既可能是「名称还在无门块里」，也可能是「名称被直接删掉了」；后一种情况下补丁仍然能应用到文件其余部分，构建也会通过，但版本门没有落地。普通模式要求六个名称各自在带门的块里出现，能把这两种情况分开。

独立步骤的标题是 `Check the WebCore SPI allowlist gates the six legacy names behind iOS 17.0`，条件为 `if: success()`，位于 `Check the iOS 17 proxy configuration write is behind a runtime guard` 之后、`Check the advanced privacy protections macro is off at an iOS 16 deployment target` 之前。它不带 `apply_patch` 条件，所以跳过补丁的运行也会执行；那种运行最需要这个答案。

同一区域还有三个门步骤，标题依次是 `Check the advanced privacy protections macro is off at an iOS 16 deployment target`、`Check the window scene geometry reads are unreachable from the 16.1 build` 和 `Check the scroll indicator color sends are behind a capability test`。这三个都带 `if: inputs.apply_patch == 'true'`，因为对应补丁只在应用补丁的运行里落地。

## 10. 没有执行的部分

六个名称里，前四个的补丁效果没有在任何构建里验证过：`build.log:142083-142086` 是打补丁前的失败读数，补丁生效后 PhaseScriptExecution Audit SPI use 是否通过、以及它后面还有没有别的站点被报成未使用，要等一条真正跑完的构建才能回答。

后两个名称（两个隐私 selector）来自策略指令，与它们在 16.1 上是否真的会被审计报出无关，也尚未在构建里观察过。这两条动手前的前提是：隐私宏打上 17.0 门之后，`ResourceRequestCocoa.mm` 与 `NetworkDataTaskCocoa.mm` 里没有任何一处发送留在这个宏外，所以审计在 16.1 构建里看不到引用。`ResourceRequestCocoa.mm:55`、`:254` 与 `NetworkDataTaskCocoa.mm:92`、`:95` 四处都在宏内，`CFNetworkSPI.h:304` 那条只读声明在宏外但只是声明、不产生发送。

检查脚本与补丁的机械结论只覆盖「六个名称在补丁后的文件里各自落在带 17.0 门的块里」这一点。
