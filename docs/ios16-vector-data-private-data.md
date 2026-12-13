# Vector::data 在 626 树里转成私有，以及唯一一条 16.1 下编不过的调用点

本文说明 CI run `48931727125` 在 16.1 部署目标下编译 626 基线树时，`WebMAudioUtilitiesCocoa.mm:397` 报 `'data' is a private member of 'WTF::Vector<unsigned char>'` 的原因，以及 `patches/ios16-vector-data-private-callers.patch` 这一行的改写。行号取自 `/home/real186/project/ipad-pro-m2/.tmp626`（下称 626 树，HEAD `2c78fb2bd`）与 `/home/real186/project/ipad-pro-m2/.tmp183/wk183`（下称 18.3.1 树，HEAD `1b670a0c0`）两棵未打补丁的检出。

## 1. 构建在 target WebCore 停在一个编译错误，PAL 已经通过

该 run 第 27 步 `Build` 从 `04:52:49` 跑到 `05:45:36`，合计 52 分 47 秒，退出为失败。全日志只有一条 ` error:`，位置与原文如下：

```
WebMAudioUtilitiesCocoa.mm:397:57: error: 'data' is a private member of 'WTF::Vector<unsigned char>'
```

诊断的列号按该行实测：`magicCookie` 起于第 45 列，`.` 在第 56 列，`data` 起于第 57 列，报出的 57 落在成员名 `data` 的起始位置。`grep -c ' error:' build.log` 得 1，说明这次构建没有第二个编译错误。

PAL 侧已经编过。日志第 125885 行是 `Libtool .../WebKitBuild/Release-iphoneos/libPAL.a normal (in target 'PAL' from project 'PAL')`，第 133495 行起的失败清单也只有两项：

```
CompileC .../WebCore.build/Release-iphoneos/WebCore.build/Objects-normal/arm64e/WebMAudioUtilitiesCocoa.o ...
Building workspace WebKit with scheme Everything up to WebKit + Tools and configuration Release
(2 failures)
```

第一项是那个编译单元，第二项是工作区级汇总。target WebCore 之后的目标（WebKit 本体、三个 helper）都没有进入。

## 2. 部署目标补丁把 `:397` 从死代码变成活代码

`:397` 位于四层预处理之内。最外层是 `#if PLATFORM(COCOA)`（`:29` 至 `:568`），整个文件只对 Cocoa 平台编译。次外层是 `#if ENABLE(OPUS)`（`:369` 至 `:402`），`OPUS` 在 iOS 上置 1（`Source/WTF/wtf/PlatformEnableCocoa.h:701-702`）。再往里是 `#if HAVE(AUDIOFORMATPROPERTY_VARIABLEPACKET_SUPPORTED)`（`:372`）的 `#else` 分支（`:374` 起，到 `:400` 的 `#endif`）。`:397` 就在这个 `#else` 里，外面还套着函数体 `cookieFromOpusCookieContents`。

关键在于 `HAVE(AUDIOFORMATPROPERTY_VARIABLEPACKET_SUPPORTED)` 在两个版本里的定义方式不同。626 树未打补丁时，`Source/WTF/wtf/PlatformHave.h:1431-1434` 的写法不带任何版本判断：

```c
#if PLATFORM(MAC) \
    || PLATFORM(MACCATALYST) || PLATFORM(IOS) || PLATFORM(VISION)
#define HAVE_AUDIOFORMATPROPERTY_VARIABLEPACKET_SUPPORTED 1
#endif
```

所以 626 树上这个宏在 iOS 上恒为定义，`:372` 的真分支被编进去、`:374` 的 `#else` 整段被去掉，`:397` 是死代码，编译期根本看不到它。

`patches/ios16-platform-have-deployment-gates.patch` 第 201 行起的那一段把这个条件改成按部署目标判断：

```c
#if PLATFORM(MAC) \
    || PLATFORM(MACCATALYST) || (PLATFORM(IOS) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 170000) || PLATFORM(VISION)
#define HAVE_AUDIOFORMATPROPERTY_VARIABLEPACKET_SUPPORTED 1
#endif
```

以 16.1 为部署目标时 `__IPHONE_OS_VERSION_MIN_REQUIRED` 是 `160100`，条件不成立，宏不定义，`HAVE(...)`（定义在 `PlatformHave.h:36`）取假，于是 `:374` 的 `#else` 段参与编译，`:397` 变成活代码。这一环是整条因果链的起点：只读 `:397` 的上下文会以为它一直都在编译，实际它在 626 树上原本被上一层宏挡住。

这也解释了为什么 18.3.1 树不受影响：该树的 `PlatformHave.h:1625-1630` 上游本来就带 `__IPHONE_OS_VERSION_MIN_REQUIRED >= 170000`，所以它的 `:356`（对应 626 树的 `:397`）在 16.1 下同样参与编译，只是那一行在 18.3.1 树上编得过，原因见下一节。

## 3. 626 树把 `Vector::data()` 放进了私有段

626 树 `Source/WTF/wtf/Vector.h` 的访问段按行号排列是 `:636 private:`、`:642 public:`、`:959 private:`，其后直到文件末尾没有新的 `public:`。`data()` 的两个重载在 `:1000` 与 `:1001`：

```c
    [[nodiscard]] T* data() LIFETIME_BOUND { return Base::buffer(); }
    [[nodiscard]] const T* data() const LIFETIME_BOUND { return Base::buffer(); }
```

`:1000` 大于 `:959`，两者都在最后一个 `private:` 之后，因此从 `WebMAudioUtilitiesCocoa.mm` 的静态自由函数 `cookieFromOpusCookieContents`（`:370`，namespace `WebMAudioUtilities` 内、无任何类或结构体）调用 `magicCookie.data()` 会被 clang 判成访问私有成员。这条就是日志里那唯一一条错误的来源。

public 段（`:642` 至 `:958`）里留了两个按 span 取缓冲区的入口：

```c
    [[nodiscard]] std::span<const T> span() const LIFETIME_BOUND { return std::span<const T>(data(), size()); }   // :785
    [[nodiscard]] std::span<T> mutableSpan() LIFETIME_BOUND { return std::span<T>(data(), size()); }              // :786
```

两者都在类内部调用 `data()`，不受访问段限制；对外则给出 `std::span`，由调用方通过 `span::data()` 取指针。补丁把 `magicCookie.data()` 改成 `magicCookie.mutableSpan().data()`：`mutableSpan()` 是 `Vector` 的 public 成员，`.data()` 是 `std::span` 的 public 成员，两步都不越过访问段。这里必须取 `mutableSpan()`：`:397` 往缓冲区里写一个 `CoreAudioOpusHeader`，而 `span()` 返回的 `std::span<const T>` 不能写。

## 4. 18.3.1 树的同一行编得过，因为 `data()` 还在 public 段

18.3.1 树 `Source/WTF/wtf/Vector.h` 的访问段是 `:676 private:`、`:681 public:`、`:959 private:`。同名重载在 `:829` 与 `:830`：

```c
    T* data() LIFETIME_BOUND { return Base::buffer(); }
    const T* data() const LIFETIME_BOUND { return Base::buffer(); }
```

`:829` 落在 `:681` 起的 public 段内，下一个 `private:` 要到 `:959` 才出现，所以 `magicCookie.data()` 在 18.3.1 树上合法。`WebMAudioUtilitiesCocoa.mm` 的对应行在 18.3.1 树是 `:356`，与 626 树的 `:397` 逐字相同：

```c
    *reinterpret_cast<CoreAudioOpusHeader*>(magicCookie.data()) = header;
```

两棵树对这个文件里另一处取缓冲区的写法已经分道。18.3.1 树 `:85` 是 `PAL::AudioFormatGetProperty(kAudioFormatProperty_FormatInfo, magicCookie.size(), magicCookie.data(), &size, &asbd)`，626 树的对应行 `:106` 早已改成 `formatInfo.mMagicCookie = magicCookie.span().data();`。因此 `grep -cF 'magicCookie.data()'` 在 626 树得 1（只剩 `:397`）、在 18.3.1 树得 2（`:85` 与 `:356`）。18.3.1 树那两处都编得过：`:85` 的接收者是函数形参 `Vector<uint8_t>&&`，命中 `:829` 的非 const 重载，结果再隐式转成 `const void*` 传进 C API；`:356` 同样命中 `:829`。两个重载都落在 `:681` 起的 public 段内，所以 18.3.1 树不需要任何改动。小补丁只改 626 树的 `:397` 一处。

18.3.1 树的 `mutableSpan()` 在 `:801`，写法是 `return { data(), size() };`，比 626 树的 `return std::span<T>(data(), size());` 少一层显式构造。两种写法等价，不需要为 18.3.1 树做任何改动。

## 5. 仓库里已有 `mutableSpan().data()` 的用法

626 树 `Source/WebCore/crypto/cocoa/SerializedCryptoKeyWrapCocoa.mm` 有 6 处通过 `mutableSpan().data()` 把 `Vector` 的缓冲区交给 C API：

| 行 | 语句片段 |
| --- | --- |
| `:90` | `CCRandomGenerateBytes(masterKeyData.mutableSpan().data(), masterKeyData.size())` |
| `:225` | `CCRandomGenerateBytes(kek.mutableSpan().data(), kek.size())` |
| `:231` | `CCSymmetricKeyWrap(..., wrappedKEK.mutableSpan().data(), &wrappedKEKSize)` |
| `:246` | `encryptedKey.mutableSpan().data()` |
| `:323` | `CCSymmetricKeyUnwrap(..., kek.mutableSpan().data(), &kekSize)` |
| `:337` | `key.mutableSpan().data()` |

同一文件另有 6 处 `span().data()` 的只读用法，摊在 5 行上（`:231` 一行两处：`masterKey.span().data()` 与 `kek.span().data()`；`:242`、`:245`、`:323`、`:333` 各一处），说明这套写法在该树上已经是通行做法。`WebMAudioUtilitiesCocoa.mm` 的 `:397` 没有被一并改掉，因为它在 626 树原本的宏条件下是死代码（第 2 节），直到部署目标补丁把 `#else` 段放进编译集合才暴露出来。

18.3.1 树把这个文件叫 `SerializedCryptoKeyWrapMac.mm`，其中 `mutableSpan()` 出现 0 次，全部直接写裸 `.data()`。两棵树的差别与 `Vector` 的访问段一致：`data()` 公开时不需要绕路，转成私有之后才需要。

## 6. 补丁的 hunk 上下文跨过了两棵树的分歧点

`ios16-vector-data-private-callers.patch` 的 hunk 头是 `@@ -394,15 +394,15 @@`，从 626 树的 `:394`（`};`，`CoreAudioOpusHeader` 初始化列表的结尾）起算 15 行，上下文一直延到 `:408`（`return true;`）。这个长度由两棵树的差异点决定。

626 树 `:394` 至 `:408` 与 18.3.1 树 `:353` 至 `:367` 的内容对照：

| 626 树 | 18.3.1 树 | 内容 |
| --- | --- | --- |
| `:394` | `:353` | `};` |
| `:395` | `:354` | 空行 |
| `:396` | `:355` | `auto magicCookie = Vector<uint8_t>(sizeof(CoreAudioOpusHeader));` |
| `:397` | `:356` | `*reinterpret_cast<CoreAudioOpusHeader*>(magicCookie.data()) = header;` |
| `:398` | `:357` | 空行 |
| `:399` | `:358` | `return magicCookie;` |
| `:400` | `:359` | `#endif` |
| `:401` | `:360` | `}` |
| `:402` | `:361` | `#endif` |
| `:403` | `:362` | 空行 |
| `:404` | `:363` | `bool isOpusDecoderAvailable()` |
| `:405` | `:364` | `{` |
| `:406` | `:365` | `#if ENABLE(OPUS)` |
| `:407` | `:366` | `if (registerOpusDecoderIfNeeded())` / `if (!PlatformMediaSessionManager::opusDecoderEnabled())` |
| `:408` | `:367` | `return true;` / `return false;` |

`:406` 之前逐字节相同，`:407` 是两棵树第一次分歧：626 树直接调 `registerOpusDecoderIfNeeded()`，18.3.1 树先用 `PlatformMediaSessionManager::opusDecoderEnabled()` 拦一道。hunk 把上下文延到 `:408`，就是让这个分歧点落进上下文，从而只有 626 树能满足。

用 3 行上下文的补丁（`@@ -394,7 +394,7 @@`，只覆盖 `:394` 至 `:400`）在两棵树上都能通过检查，无法区分；现补丁在 626 树通过、在 18.3.1 树失败。复算命令：

```bash
P=/home/real186/project/ipad-pro-m2/WebKitPlayground/.tower/worktrees/wt-70/patches/ios16-vector-data-private-callers.patch
cd /home/real186/project/ipad-pro-m2/.tmp626 && git apply --check --unidiff-zero "$P"; echo "626 rc=$?"
cd /home/real186/project/ipad-pro-m2/.tmp183/wk183 && git apply --check --unidiff-zero "$P"; echo "183 rc=$?"
```

读数是 `626 rc=0` 与 `183 rc=1`。`183` 侧的输出是 `错误：打补丁失败：Source/WebCore/platform/graphics/cocoa/WebMAudioUtilitiesCocoa.mm:394`。两条命令的 `git status --porcelain | wc -l` 随后都是 0，`--check` 不落盘。

这里 `--unidiff-zero` 与工作流的应用命令（`.github/workflows/build-webkit.yml:1875` 的 `git -C WebKit apply --unidiff-zero -v`）保持一致。这条补丁不依赖该参数：去掉之后 626 树仍得 0、18.3.1 树仍得 1。区分两棵树的来源是 hunk 的长度。

## 7. 工作流的两个判定条件与各树的答案

`.github/workflows/build-webkit.yml:1029-1035` 的 `ref_needs_vector_data_gates` 要求两个条件同时成立：

```bash
if grep -qF 'magicCookie.data()' \
      "WebKit/Source/WebCore/platform/graphics/cocoa/WebMAudioUtilitiesCocoa.mm" 2>/dev/null && \
    awk '/^private:/ { private = 1 } /^public:/ { private = 0 } \
      private && /\[\[nodiscard\]\] T\* data\(\)/ { found = 1 } END { exit !found }' \
      WebKit/Source/WTF/wtf/Vector.h 2>/dev/null; then
  ref_needs_vector_data_gates=1
fi
```

条件一是调用行仍在写 `magicCookie.data()`。`grep -cF` 在 626 树得 1（`:397`）、在 18.3.1 树得 2（`:85` 与 `:356`），两棵树都成立，所以这一条单独不能判定跳过。条件二是 `Vector.h` 里 `[[nodiscard]] T* data()` 是否落在最后一个 `private:` 之后：awk 按行扫描，遇到 `private:` 置标志、遇到 `public:` 清零，命中时 `found=1`。626 树得 `rc=0`（条件成立）、18.3.1 树得 `rc=1`（条件不成立）。两条命令：

```bash
cd /home/real186/project/ipad-pro-m2/.tmp626 && \
  grep -qF 'magicCookie.data()' Source/WebCore/platform/graphics/cocoa/WebMAudioUtilitiesCocoa.mm && \
  awk '/^private:/ { private = 1 } /^public:/ { private = 0 } private && /\[\[nodiscard\]\] T\* data\(\)/ { found = 1 } END { exit !found }' Source/WTF/wtf/Vector.h; echo "626 rc=$?"
cd /home/real186/project/ipad-pro-m2/.tmp183/wk183 && \
  grep -qF 'magicCookie.data()' Source/WebCore/platform/graphics/cocoa/WebMAudioUtilitiesCocoa.mm && \
  awk '/^private:/ { private = 1 } /^public:/ { private = 0 } private && /\[\[nodiscard\]\] T\* data\(\)/ { found = 1 } END { exit !found }' Source/WTF/wtf/Vector.h; echo "183 rc=$?"
```

读数为 `626 rc=0`、`183 rc=1`：626 树需要补丁，18.3.1 树跳过。两个条件都不看 ref 名，所以一个 tag 和一个 sha 对同一个问题给出同一个答案。

flag 为 1 而 `git apply --check` 失败时，`ios16-vector-data-private-callers.patch` 的 case 臂（同一文件 `:1615-1630`）打印 `REQUIRED PATCH DOES NOT APPLY` 并 `exit 1`；flag 为 0 时打印 `<ref> does not write a Vector through the private data()` 并跳过。run `48931727125` 里这条补丁没有出现在应用日志中，因为那次运行用的提交 `2c78fb2bd` 早于本补丁进入 `patches/`，这正是该 run 报出这个错误的原因。`ios16-platform-have-deployment-gates.patch` 在同一 run 里正常应用：`== patches/ios16-platform-have-deployment-gates.patch`、`APPLIED:` 与 flag `1` 这三行分别在该 run 的 GitHub Actions job log 第 1700、1710、1546 行，那份日志覆盖 `Fetch, patch, build` 各步；第 1 节引用的 `build.log` 只含 `Build` 这一步，两处行号不能混用。

## 8. 全树扫描：16.1 下只有 `:397` 一处是活的

在 626 树的 `Source/WTF`、`Source/WebCore`、`Source/JavaScriptCore`、`Source/WebKit`、`Source/WebCore/PAL` 五个目录里按 `.data()` 扫描，再逐个核对接收者的类型，结论如下。

`Source/JavaScriptCore/runtime/RegExp.cpp:485` 的 `interpreterOvector.data()` 是 `WTF::Vector<int>`，被 `:480` 的 `#if ENABLE(YARR_JIT_DEBUG)` 包住。这个宏在 626 树里没有任何有效定义：全树只有 `Source/WTF/wtf/PlatformEnable.h:892` 一处 `#define ENABLE_YARR_JIT_DEBUG 0`，而它的守卫是 `:891` 的 `#if !defined(ENABLE_YARR_JIT) && ENABLE(JIT)`；`:886-888` 已经在前一段把 `ENABLE_YARR_JIT` 定义为 1，所以 `:891` 恒假，`:892` 永远不会执行。`ENABLE_YARR_JIT_DEBUG` 因此处于未定义状态，`ENABLE(YARR_JIT_DEBUG)`（定义在 `PlatformEnable.h:36`）取假，`:480` 整段不参与编译。18.3.1 树的对应位置是 `PlatformEnable.h:819-821`，形态相同。

其余候选逐个排除：

| 位置 | 排除理由 |
| --- | --- |
| `Source/WTF/wtf/text/StringImpl.h:793` 的 `a.data()` | 模板函数 `equalIgnoringNullity(const Vector<char16_t, inlineCapacity>&, StringImpl*)` 的形参类型是 `Vector<char16_t>`；唯一可能调用它的 `NetworkStorageSessionCocoa.mm:333` 传的是 `Vector<String>` 的元素（`String`），不实例化这个重载 |
| `Source/WTF/wtf/Vector.h:1507`、`:1657` | `data.data()` 的接收者是 `std::span`（模板参数 `std::span<const U, Extent>` 与 `std::span<U, Extent>`） |
| `Source/WebCore/Modules/indexeddb/IDBKey.h:159-160` | `a.data()` 与 `b.data()` 的接收者是 `ThreadSafeDataBuffer`，其 `data()` 返回 `const Vector<uint8_t>*` |
| `Source/WebCore/Modules/indexeddb/server/IDBSerialization.cpp:113` | 在 `USE(GLIB)` 分支内（`:111` 的 `#elif USE(GLIB)`），iOS 不走这条 |
| `Source/WebCore/platform/graphics/win/ComplexTextControllerUniscribe.cpp`、`FontCacheWin.cpp`、`FontPlatformDataWin.cpp` | 只在 `Source/WebCore/PlatformWin.cmake` 的 `:207`、`:208`、`:211` 登记 |
| `Source/WebCore/PAL/pal/crypto/win/CryptoDigestWin.cpp` | 任何 cmake 与工程文件里都没有登记，Windows 走 `PlatformWin.cmake:2` 的 `CryptoDigestOpenSSL.cpp` |
| `WebGLRenderingContextBase.cpp`、`ImageUtilitiesCG.cpp`、`OpenTypeMathData.cpp`、`HTMLParserIdioms.cpp`、`PushCryptoCocoa.cpp`、`IntlCache.cpp`、`IntlDateTimeFormat.cpp`、`StringPrototype.cpp`、`RemoteInspectorMessageParser.cpp`、`Assertions.cpp`、`URLHelpers.cpp`、`FontCoreText.cpp` | `.data()` 的接收者类型是 `std::span`、`std::array`、`std::optional`、`StringView`、`LCG` 等，没有一处是 `WTF::Vector` |

所以 16.1 部署目标下需要改写的 `WTF::Vector::data()` 调用只有 `WebMAudioUtilitiesCocoa.mm:397` 一处，一张补丁只改一行就够。补丁族里 `ios16-vector-data-private-callers.patch` 不属于任何多文件族，workflow 的 case 臂也是按完整文件名匹配单条。
