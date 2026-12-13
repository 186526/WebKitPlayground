# 626 树的两个 WK 安全编码宏在 iOS 16.1 部署目标下需要恢复版本条件

本文说明 `patches/ios16-secure-coding-nsurlrequest-gate.patch` 与 `patches/ios16-secure-coding-protectionspace-gate.patch` 各自修的问题，以及 `scripts/check-secure-coding-deployment-gates.py` 如何证明补丁生效。行号取自 `/home/real186/project/ipad-pro-m2/.tmp626`（下称 626 树，HEAD `2c78fb2b07`）与 `/home/real186/project/ipad-pro-m2/.tmp183/wk183`（下称 18.3.1 树，HEAD `1b670a0c03`）两棵未打补丁的检出。

两个宏都控制 `Shared/Cocoa` 下 `CoreIPC*` 包装类是否编译进来。宏为 1 时，请求与保护空间的 IPC 走类自己的 `_webKitPropertyListData` / `_initWithWebKitPropertyListData:`；宏为 0 时走 WebKit 早期的 `webkit_secure_coding` 字典形态。626 树把第一个宏写成对所有 `PLATFORM(COCOA)` 恒为 1，把第二个宏写了两遍，第二遍在文件尾部用 `PLATFORM(COCOA)` 把版本条件整个抵消。两处补丁分别恢复 18.3.1 的写法。

## 1. `HAVE_WK_SECURE_CODING_NSURLREQUEST` 在 626 树对所有 COCOA 平台恒为 1

626 树的定义在 `Source/WTF/wtf/PlatformHave.h:1228-1230`，只有一条平台条件：

```c
#if PLATFORM(COCOA)
#define HAVE_WK_SECURE_CODING_NSURLREQUEST 1
#endif
```

18.3.1 树的同名块在 `PlatformHave.h:1413-1419`，五个平台各带一条 `__*_OS_VERSION_MIN_REQUIRED` 条件，块外没有 `!defined` 守卫：

```c
#if ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 150000) \
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 180000) \
    || (PLATFORM(VISION) && __VISION_OS_VERSION_MIN_REQUIRED >= 20000)) \
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 110000) \
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 180000)
#define HAVE_WK_SECURE_CODING_NSURLREQUEST 1
#endif
```

两棵树的 `Source/` 里各只有一处 `#define`，工作流全文没有 `-DHAVE_...=` 形式的命令行覆盖，所以 626 树在 iOS 上的宏恒为定义。

## 2. 16.1 设备上两个 `NSURLRequest` 私有方法都不存在

tower 于 2026-12-13 在 iPad14,4（Darwin 22.1.0，iOS 16.1）上通过 ctypes 调用 `/usr/lib/libobjc.A.dylib` 的 `class_respondsToSelector`，对一个真实的 `NSURLRequest` 实例逐条读数。以下读数由 tower 提供，不是本人复跑的结果：

| selector | 读数 |
| --- | --- |
| `_webKitPropertyListData` | false |
| `_initWithWebKitPropertyListData:` | false |
| `allHTTPHeaderFields` | true |
| `-[NSURL initWithString:]` | true |

前两条为 false 说明 16.1 的 CFNetwork 没有这套 plist 往返接口；后两条为 true 说明探测本身有效，同一批调用在同一个对象上能找到确实存在的 selector。

## 3. 宏为 1 时这一对方法进入 IPC 编解码路径

626 树 `Source/WebKit/Shared/Cocoa/CoreIPCNSURLRequest.mm` 整个文件在 `#if PLATFORM(COCOA) && HAVE(WK_SECURE_CODING_NSURLREQUEST)` 内（`:35` 打开、`:512` 关闭），两条发送在 `:189` 与 `:497`：

```objc
#if PLATFORM(COCOA) && HAVE(WK_SECURE_CODING_NSURLREQUEST)

@interface NSURLRequest (WKSecureCoding)
- (NSDictionary *)_webKitPropertyListData;
- (instancetype)_initWithWebKitPropertyListData:(NSDictionary *)plist;
@end

    RetainPtr dict = [request _webKitPropertyListData];
    ...
    return adoptNS([[NSURLRequest alloc] _initWithWebKitPropertyListData:dict.get()]);

#endif // PLATFORM(COCOA) && HAVE(WK_SECURE_CODING_NSURLREQUEST)
```

同文件 `CoreIPCNSURLRequest.serialization.in:23` 也在同一个宏内，`WebCoreArgumentCodersCocoa.serialization.in:429-431` 只在宏为 1 时才把 `NSURLRequest` 映射到 `CoreIPCNSURLRequest`：

```
#if HAVE(WK_SECURE_CODING_NSURLREQUEST)
NSURLRequest wrapped by CoreIPCNSURLRequest
#endif
```

宏为 1 时，`ResourceRequest` 的每一个 `NSURLRequest` 成员在 IPC 上都要经过这两个方法。同一个 `WebCoreArgumentCodersCocoa.serialization.in` 的 `:59-64` 两臂齐备：

```
#if HAVE(WK_SECURE_CODING_NSURLREQUEST)
    RetainPtr<NSURLRequest> m_urlRequest;
#endif
#if !HAVE(WK_SECURE_CODING_NSURLREQUEST)
    [SecureCodingAllowed=[NSMutableURLRequest.class, NSURLRequest.class]] RetainPtr<NSURLRequest> m_urlRequest;
#endif
```

宏为 0 时走 `:62-64` 的允许类集合形态，也就是 626 之前的树在 16.1 上一直使用的形态，不需要任何私有方法。

宏为 0 时各调用点都成对写了另一臂，逐个确认过：

| 文件 | 行 | 宏为 0 时 |
| --- | --- | --- |
| `Platform/IPC/Decoder.h` | `:160`、`:171` | 两处 `decodeWithAllowedClasses` 把 `allowedClasses` 记进成员，不再 `UNUSED_PARAM` |
| 同一文件 | `:179-181` | `allowedClasses()` 取值函数只在这个分支里编译 |
| 同一文件 | `:205-207` | 成员 `m_allowedClasses` 只在这个分支里存在 |
| `Shared/Cocoa/ArgumentCodersCocoa.h` | `:104` | `NSType::SecureCoding` 枚举值 |
| 同一文件 | `:194`、`:200` | 断言里的两个局部量 |
| 同一文件 | `:226-246` | `ArgumentCoder<CoreIPCRetainPtr<T>>` 的整段允许类解码 |
| `Shared/Cocoa/ArgumentCodersCocoa.mm` | `:81-264` | 归档器包装整段 |
| 同一文件 | `:423`、`:443` | `typeFromObject` 分支与 `encodeObjectDirectly<NSObject<NSSecureCoding>>` |
| 同一文件 | `:680-693` | `ENCODE_AS_SECURE_CODING(NSURLRequest)` |
| `Shared/Cocoa/CoreIPCNSCFObject.h` | `:95`、`:130-132` | 成员与取值函数 |
| `Shared/Cocoa/CoreIPCNSCFObject.mm` | `:92`、`:137` | `valueIsAllowed` 在宏为 0 时检查允许类集合 |
| `Shared/Cocoa/CoreIPCNSCFObject.serialization.in` | `:60` | 允许类集合形态的声明 |
| `Shared/Cocoa/CoreIPCNSURLRequest.serialization.in` | `:23-176` | 整段不编译 |
| `Shared/Cocoa/CoreIPCRetainPtr.h` | `:30-44` | `CoreIPCRetainPtr` 的允许类路径 |
| `Shared/Cocoa/CoreIPCSecureCoding.h` | `:54-73` | `CoreIPCSecureCoding` 类 |
| `Shared/Cocoa/CoreIPCSecureCoding.mm` | `:84`、`:94` | 编码与解码 |
| `Shared/Cocoa/CoreIPCSecureCoding.serialization.in` | `:25` | 该类型的声明 |
| `Shared/Cocoa/WebCoreArgumentCodersCocoa.serialization.in` | `:62-64` | 允许类集合形态 |

可达性：`ResourceRequest` 的 `NSURLRequest` 构造函数对每一个由平台请求构造的请求都执行，`ResourceRequest` 是 `WebResourceLoader`、`NetworkResourceLoader` 的主请求类型，所以这项切换覆盖每一个导航请求，不依赖某个特殊页面。16.1 上宏为 1 时，第一次真正编码一个请求就会发送 16.1 不实现的 `_webKitPropertyListData`。

## 4. `HAVE_WK_SECURE_CODING_NSURLPROTECTIONSPACE` 在 626 树被尾部重定义抵消

626 树里这个宏定义两次。第一次在 `PlatformHave.h:1240-1246`，带完整的五平台版本条件：

```c
#if ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 150400) \
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 180400) \
    || (PLATFORM(VISION) && __VISION_OS_VERSION_MIN_REQUIRED >= 20400)) \
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 110400) \
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 180400)
#define HAVE_WK_SECURE_CODING_NSURLPROTECTIONSPACE 1
#endif
```

第二次在 `PlatformHave.h:1841-1843`，只有一条 `PLATFORM(COCOA)`：

```c
#if !defined(HAVE_WK_SECURE_CODING_NSURLPROTECTIONSPACE) && PLATFORM(COCOA)
#define HAVE_WK_SECURE_CODING_NSURLPROTECTIONSPACE 1
#endif
```

两次合起来的结果是宏在每一个 COCOA 平台、每一个部署目标上都为 1。`!defined(...)` 恰好在版本条件为假时成立：16.1 目标下第一块不定义宏，第二块随即补上。用 clang 预处理 626 树的这三段可以复现，命令在仓库根执行：

```sh
cat > .tmp/probe.cpp <<'EOF'
#define HAVE(x) (defined HAVE_##x && HAVE_##x)
#define PLATFORM(x) (defined WTF_PLATFORM_##x && WTF_PLATFORM_##x)
#if ((PLATFORM(MAC) && __MAC_OS_X_VERSION_MIN_REQUIRED >= 150400) \
    || ((PLATFORM(IOS) || PLATFORM(MACCATALYST)) && __IPHONE_OS_VERSION_MIN_REQUIRED >= 180400) \
    || (PLATFORM(VISION) && __VISION_OS_VERSION_MIN_REQUIRED >= 20400)) \
    || (PLATFORM(WATCHOS) && __WATCH_OS_VERSION_MIN_REQUIRED >= 110400) \
    || (PLATFORM(APPLETV) && __TV_OS_VERSION_MIN_REQUIRED >= 180400)
#define HAVE_WK_SECURE_CODING_NSURLPROTECTIONSPACE 1
#endif
#if !defined(HAVE_WK_SECURE_CODING_NSURLPROTECTIONSPACE) && PLATFORM(COCOA)
#define HAVE_WK_SECURE_CODING_NSURLPROTECTIONSPACE 1
#endif
#ifdef HAVE_WK_SECURE_CODING_NSURLPROTECTIONSPACE
FINAL_VALUE 1
#else
FINAL_VALUE 0
#endif
EOF
clang -E -P -x c++ .tmp/probe.cpp \
  -DWTF_PLATFORM_IOS=1 -DWTF_PLATFORM_IOS_FAMILY=1 -DWTF_PLATFORM_COCOA=1 \
  -D__IPHONE_OS_VERSION_MIN_REQUIRED=160100 | grep FINAL_VALUE
```

三段分开求值，同一组 `-D` 参数下：

- 只保留 `:1240-1246` 的版本条件：`FINAL_VALUE 0`。
- 只保留 `:1841-1843` 的尾部块：`FINAL_VALUE 1`。
- 两段都在（626 树原样）：`FINAL_VALUE 1`。

所以补丁只改 `:1240` 不解决问题，必须删掉尾部那一块，让版本条件单独生效。18.3.1 树里没有这个宏，也没有对应的包装类，它的 `WebCoreArgumentCodersCocoa.serialization.in:389` 仍然把 `NSURLProtectionSpace` 映射到 `CoreIPCNSURLProtectionSpace`，由 `webkit_secure_coding` 字典声明提供。

## 5. 宏为 1 时保护空间走私有 SPI，16.1 没有对应读数

宏为 1 时 `CoreIPCNSURLProtectionSpace.h:28-67` 与 `.mm:32-136` 整段编译，`.mm:52` 发送 `-[NSURLProtectionSpace _webKitPropertyListData]`，`.mm:129` 发送 `+[NSURLProtectionSpace _initWithWebKitPropertyListData:]`。

宏为 0 时 `CoreIPCNSURLProtectionSpace.serialization.in:23-36` 声明字典形态，带 `[WebKitSecureCodingClass=NSURLProtectionSpace.class, SupportWKKeyedCoder]`，`:38-57` 的包装类形态不编译。宏为 1 时反过来。

`CoreIPCNSURLProtectionSpace.serialization.in:25` 与 `:53` 两个声明分别属于两臂，看上去会产出两个同名类型，实际不会：`Source/WebKit/Scripts/generate-serializers.py:335-338` 对 `webkit_secure_coding` 类型的 C++ 名称做 `CoreIPC{name}` 映射：

```python
    def cpp_struct_or_class_name(self):
        if self.is_webkit_secure_coding_type():
            return f'CoreIPC{self.name}'
        return self.name

    def is_webkit_secure_coding_type(self):
        return self.struct_or_class == 'webkit_secure_coding'
```

`is_webkit_secure_coding_type()` 在 `:340`，包装类在 `:343-348`。字典形态生成的 C++ 类名与包装类同名，所以 `WebCoreArgumentCodersCocoa.serialization.in:451` 可以无条件写 `NSURLProtectionSpace wrapped by CoreIPCNSURLProtectionSpace`，两臂都由这一个名字承接。这是本节唯一不明显的一步。

关于危害：16.1 上 `NSURLProtectionSpace` 的这两个私有方法没有设备读数，所以本文不主张 16.1 一定会崩溃。可以确认的是结构事实：宏为 1 时编解码路径调用的是只有 `HAVE` 分支才声明的私有 SPI，宏为 0 时走的是 16.1 已经在用的字典形态；626 树的尾部重定义让 16.1 构建必然取前者。tower 对 `NSURLRequest` 的读数说明这套 plist 接口在 16.1 的 Foundation 里不是普遍存在的，但同一结论是否适用于 `NSURLProtectionSpace` 未经测量。这一半的补丁让树回到 18.3.1 的形态，也就是回到不依赖这两个方法的形态；它预防的是一种未被证实的风险，不是一次已记录的崩溃。

`Scripts/webkit/opaque_ipc_types.tracking.in:317` 还列着 `WebKit::CoreIPCNSURLProtectionSpaceData.distnames`。这项检查只有一个方向：`Scripts/generate-serializers.py:350-355` 只在一个不透明类型的成员缺少登记时报错，没有代码反向遍历登记文件核对声明，所以宏为 0 后这条登记不会触发报错。

## 6. 两个补丁的改动

### 6.1 `ios16-secure-coding-nsurlrequest-gate.patch`

一个文件、一个 hunk，`@@ -1225,7 +1225,11 @@`。把 `PlatformHave.h:1228` 的 `#if PLATFORM(COCOA)` 换成 18.3.1 `:1413-1419` 的五平台版本条件，`#define` 与 `#endif` 保持不变。18.3.1 的块没有 `!defined` 守卫，补丁照抄，不自行添加。

改写后宏在 iOS 16.1 目标上不定义，第 3 节表格里每一处都切到 `!HAVE` 分支，`CoreIPCNSURLRequest.mm` 整个文件退出编译，请求 IPC 回到允许类集合形态。

### 6.2 `ios16-secure-coding-protectionspace-gate.patch`

一个文件、一个 hunk，`@@ -1838,10 +1838,6 @@`。删掉 `PlatformHave.h:1841-1843` 的三个尾部行及紧随其后的一行空行，`#if !defined(HAVE_UITOUCH_ROLLANGLE)` 与 `#if !defined(HAVE_WK_SECURE_CODING_NSURLCREDENTIAL)` 之间保留原有的两行空行。`:1240-1246` 不动，删除尾部块之后它成为该宏唯一的定义点，在第 4 节的三段求值里回答 0。

第二个 hunk 与前一个补丁在同一文件，行号相差 600 余行，所以两个补丁可以按任意顺序套用：本轮在 626 树的副本上按文件名顺序依次 `git apply`，第二个补丁落在偏移 4 行的位置，最终文件里 `HAVE_WK_SECURE_CODING_NSURLPROTECTIONSPACE` 只剩一处 `#define`。

## 7. checker 的行为

`scripts/check-secure-coding-deployment-gates.py` 用 clang 的预处理器对宏块求值，两个宏各一张用例表。

`NSURLREQUEST` 的 13 个用例：iOS 16.1、17.5、18.0，macCatalyst 16.1、18.0，macOS 14、15，visionOS 1.0、2.0，watchOS 10、11，tvOS 17、18。`NSURLPROTECTIONSPACE` 的 13 个用例按 `:1240-1246` 的边界取：iOS 16.1、18.3、18.4，macCatalyst 16.1、18.4，macOS 15.3、15.4，visionOS 2.3、2.4，watchOS 11.3、11.4，tvOS 18.3、18.4。每个用例只提供 `PlatformLegacy.h` 对该平台确实会定义的 `WTF_PLATFORM_*` 宏。

切块方式是按 `#define` 所在行向上找最近的 `#if`、向下找最近的 `#endif`，宏定义几次就切出几块。求值时逐块求值再取或，与预处理器的行为一致：任一可达的 `#define` 生效，宏就是 1。正因为逐块求值，第 4 节那个尾部块即使被单独看也能复现它对 16.1 的真实影响。

结构断言与求值并行：任一宏的任一 `#define` 所在块，如果条件里出现 `PLATFORM(COCOA)` 而没有任何 `_VERSION_MIN_REQUIRED` 项，checker 直接报 FAIL 并打印该条件。626 树的两处都会命中：`NSURLREQUEST` 的 `#if PLATFORM(COCOA)`，`NSURLPROTECTIONSPACE` 的 `#if !defined(...) && PLATFORM(COCOA)`。这条断言让失败信息直接指出是哪一个块，而不是只报某个部署目标的值不对。

树里没有某个宏时打印 SKIP 并退出 0。`--macro {NSURLREQUEST,NSURLPROTECTIONSPACE}` 只检查一个宏，供应用循环里每个补丁单独复检；`--needs-gate` 三码：0 表示需要补丁，1 表示块无法求值，3 表示不需要。

### 7.1 实测退出码

打补丁那一列在仓库根的 `.tmp/fixsecurecoding16/seq` 重建：从 626 树取 `PlatformHave.h`、提交成基线、按顺序 `git apply` 两个补丁。命令在仓库根执行，`W=.tmp/fixsecurecoding16`：

```sh
cp .tmp626/Source/WTF/wtf/PlatformHave.h "$W"/unpatched.h
cp "$W"/seq/Source/WTF/wtf/PlatformHave.h "$W"/patched.h
cp .tmp183/wk183/Source/WTF/wtf/PlatformHave.h "$W"/183.h
```

| 状态 | 命令 | 两个宏一起 | `--macro NSURLREQUEST` | `--macro NSURLPROTECTIONSPACE` |
| --- | --- | --- | --- | --- |
| 626 未打补丁 | `--platform-have "$W"/unpatched.h` | 1 | 1 | 1 |
| 626 打两个补丁 | `--platform-have "$W"/patched.h` | 0 | 0 | 0 |
| 626 未打补丁 | 上一列命令加 `--needs-gate` | 0 | 0 | 0 |
| 626 打两个补丁 | 上一列命令加 `--needs-gate` | 3 | 3 | 3 |
| 18.3.1 | `--platform-have "$W"/183.h` | 0 | 0 | 0（打印 SKIP） |
| 头文件不存在 | `--platform-have "$W"/absent.h` | 1 | 1 | 1 |

626 未打补丁时的失败条数：两个宏一起 16 条，`NSURLREQUEST` 单独 8 条（1 条结构断言加 7 个部署目标），`NSURLPROTECTIONSPACE` 单独 8 条（1 条结构断言加 7 个部署目标）。626 打补丁后 26 个用例全部通过。

18.3.1 的 `NSURLREQUEST` 列有宏，13 个用例全部通过；`NSURLPROTECTIONSPACE` 列打印 SKIP，整体仍为 0。若只打第一个补丁，`--macro NSURLREQUEST` 返回 0，`--macro NSURLPROTECTIONSPACE` 仍报 8 条（尾部块的结构断言加 7 个部署目标），说明两个宏的检查互相独立。

## 8. 工作流的注册位置与跳过条件

两个补丁共用一个 flag 与一个 checker，在 `.github/workflows/build-webkit.yml` 里出现五次：

- 默认值是 `ref_needs_secure_coding_gates=0`。
- 预检以 `check-secure-coding-deployment-gates.py --needs-gate` 求值，0 置 flag，3 视为跳过，其余退出码打出 `::error::` 并终止作业。
- 回显行是 `the secure coding deployment gate patches are required in ${WEBKIT_REF}`。
- 应用循环里两个 `case` 分支是 `ios16-secure-coding-nsurlrequest-gate.patch)` 与 `ios16-secure-coding-protectionspace-gate.patch)`：flag 为 1 时打 `REQUIRED PATCH DOES NOT APPLY` 并终止，否则打印跳过消息。
- 应用成功后的复检由 `basename "$p")" = ios16-secure-coding-nsurlrequest-gate.patch` 与 `basename "$p")" = ios16-secure-coding-protectionspace-gate.patch` 两段 `if` 触发，两个补丁各一次，用 `--macro` 只查自己那一半，因为循环按文件名顺序取补丁，第一次复检时第二个补丁还没套上。复检失败打 `PATCH APPLIED BUT HAS NO EFFECT`。
- 独立步骤 `Check both secure coding macros follow their deployment-target clauses`，条件为 `if: inputs.apply_patch == 'true'`，一次检查两个宏。

跳过条件按树形态决定，不看 ref 名：

- 18.3.1 的 `NSURLREQUEST` 已有版本条件，checker 返回 3，跳过第一个补丁。
- 18.3.1 没有 `NSURLPROTECTIONSPACE` 宏，checker 返回 3，跳过第二个补丁。
- 626 树两个宏都要打补丁，flag 为 1，`case` 分支在补丁套不上时终止。

## 9. 验证范围与未验证项

本文的读数来自源码、预处理器求值与 checker 退出码，没有做真实构建。

两个补丁的套用只在 626 树副本上验证过：`git apply --check`、`git apply --unidiff-zero --check` 与 `patch -p1 --dry-run` 都返回 0，按顺序套用后文件里只剩一处 `HAVE_WK_SECURE_CODING_NSURLPROTECTIONSPACE` 定义。18.3.1 树上两个补丁都套不上，按设计走跳过分支。

工作流改动的验证是静态的：YAML 能被 `yaml.safe_load` 解析，每个 `run:` 块都通过 `bash -n`。没有触发真实的 GitHub Actions 运行。

未验证项：`NSURLProtectionSpace` 两个私有方法在 16.1 上的实际存在性。
