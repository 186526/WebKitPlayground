# registered-port spawn 三张补丁的 pin 门禁：校验什么、为什么哈希必须随补丁改动

`scripts/check-registered-port-spawn.py` 用两种手段固定三张补丁：整文件的 SHA-256，以及承载契约的黄金文本区间。
`tower` 的 M110 任务把这三张补丁固定下来，`.github/workflows/build-webkit.yml` 的
`Refuse a registered-port patch that no longer matches its pins` 在构建开始前运行它。本文说明每一处 pin 证明什么、
为什么哈希必须与补丁改动同步移动，以及区间检查覆盖不到的那一段。

文中引用的行为证据分别取自 `patches/` 下的三张补丁：
`ios18-xpc-registered-port-ui.patch`、`ios18-xpc-registered-port-helper.patch`、
`ios18-public-sdk-xpc-main.patch`。驱动路径的事实来自 `docs/ios16-launchd-xpc-resolution-gap.md` 第六节。

## 1. pin 的三张补丁与当前哈希

三张补丁共同构成 registered-port 启动链：UI 进程用 Mach registered port 拉起 helper，helper 从指定槽位取回连接，
`public-sdk-xpc-main` 把 helper 的名字监听入口从 `xpc_main` 换成本树自带的主循环。三者任一缺失，helper 都会在
写入第一页 JIT 代码时失败。

| 补丁 | 当前 SHA-256 | 固定的常量 |
| --- | --- | --- |
| `ios18-xpc-registered-port-ui.patch` | `8f91eb3992612a62b620eaf91d86f214cb88c4809cb63242b0c4dd2f1f4e4b5e` | `UI_PATCH_SHA256` |
| `ios18-xpc-registered-port-helper.patch` | `32dcc933f4c0b84b54429f0092474072266c90599a07b11ebea44f249685d5c3` | `HELPER_PATCH_SHA256` |
| `ios18-public-sdk-xpc-main.patch` | `d1775e843819b492a8a2f6cde9cb84dd73e3e84db92e6513a8e0a04bbb79d103` | `XPC_MAIN_PATCH_SHA256` |

`sha256sum patches/ios18-xpc-registered-port-ui.patch patches/ios18-xpc-registered-port-helper.patch patches/ios18-public-sdk-xpc-main.patch`
的三个读数必须与上表逐字相同。

## 2. 每处区间证明什么

区间检查读的是补丁原文，不是编译产物，所以它证明的是文本事实：某段语句存在、顺序如此、周围没有第二份。它不能证明运行时控制流，
也不能证明补丁在目标树上打过之后仍然编译。下面逐处说明。

### 2.1 UI 启动块：registered-port 是默认，named XPC 是回退

`LAUNCH_BLOCK` 比较 `launchProcess` 里新增的整个 hunk，内容是：

```c
#if PLATFORM(IOS) && !PLATFORM(IOS_SIMULATOR)
    // Registered-port spawn is the default; set WK_HELPER_SPAWN=launchd to use named XPC.
    if (auto mode = getenv("WK_HELPER_SPAWN"); !mode || strcmp(mode, "launchd")) {
        if (registeredPortsFunction() && launchWithRegisteredPort(name))
            return;
        RELEASE_LOG_ERROR(IPC, "Registered-port spawn unavailable or failed; falling back to named XPC launch for %s", name.characters());
    }
#endif
    m_xpcConnection = adoptOSObject(xpc_connection_create(name, nullptr));
    finishLaunchingProcess(name);
```

这段证明四件事。第一，环境变量 `WK_HELPER_SPAWN` 未设置或不等于 `launchd` 时走 registered-port 分支，也就是默认走它。
第二，`launchWithRegisteredPort` 返回真时函数立刻 `return`，named XPC 不会在 registered-port 已成功时再被请求一次。
第三，返回假时打印回退日志，然后落到 `m_xpcConnection = ...`，即回退到按名查找。
第四，`#endif` 之后紧跟这三行 named XPC，所以回退目标就在同一位置。

`check_launch_block` 另外要求全补丁里 `getenv("WK_HELPER_SPAWN")` 恰好出现一次。两个选择器会让同一次启动读到两个不同的值，
其中一个分支就不可推理。

### 2.2 UI 启动函数：失败路径先取消监听再返回假

`LAUNCH_FUNCTION` 按花括号配平取出 `ProcessLauncher::launchWithRegisteredPort` 的完整函数体，覆盖展开的语句而不是单行匹配。它证明：

- 取不到 registered send right、`spawnHelperWithRegisteredPort` 失败、创建子进程退出源失败，这三条路径都在 `return false` 之前调用
  `cancelRegisteredPortListener()`，所以名字查找失败的三条路都不会把监听连接留给后面的 named XPC 分支。
- `xpc_connection_resume` 在设置事件处理器之后、取端点之前，顺序固定。
- `markHelperDebuggable(helperPID)` 位于 `spawnHelperWithRegisteredPort` 之后，紧邻退出源创建之前。补丁自己的注释说明原因：
  helper 阻塞在 `CFRunLoopRun` 直到收到 bootstrap 消息，`JSC::initialize()` 只在那之后运行，因此主线程仍在这个函数里时打标记，
  一定早于 helper 触到第一页 JIT 代码。
- 取不到 send right 时打印的 `WK_HELPER_SPAWN_FALLBACK` 日志所在的路径返回假，调用方因此能落到 named XPC。

`CANCEL_REFERENCES_OUTSIDE_LAUNCH = 3` 与 `markHelperDebuggable` 出现一次这两条断言，防止在启动函数之外多出第四处取消调用，
或在别处重复打标记。

### 2.3 helper 侧：从指定槽位取连接并释放全部 right

`HELPER_FUNCTION` 取出 `createRegisteredPortConnection()` 的函数体，证明：

- `WK_HELPER_REGISTERED_SLOT` 必须是十进制索引，非法值以 `RELEASE_LOG_FAULT` 加空返回值离场。
- `mach_ports_lookup` 失败时离场，成功时用 `slot` 选中的那一个 right 建连接。
- 借用的 right 被临时换入 endpoint 的 `0x18` 偏移，连接建好后换回 `placeholderPort`，注释说明「查表拥有 `port`」。
- 循环对每一个有效 right 调 `mach_port_deallocate`，末尾 `vm_deallocate` 释放数组，所以除选定槽位外不泄漏 right。

`HELPER_LISTENER_BLOCK` 取名字监听入口里 registered-port 分支的尾部，证明超时看门狗在 bootstrap 未到时以 `exitProcess(EXIT_FAILURE)`
结束，同一分支调用 `runXPCServiceMainRunLoop()` 而不是 `dispatch_main()`，并且落到 launchd 监听日志的是另一条路。

### 2.4 named 监听入口与共享主循环

`XPC_MAIN_RUN_LOOP` 取出 `runXPCServiceMainRunLoop()` 的定义，证明循环是 `CFRunLoopRun()`，返回时以 `RELEASE_LOG_FAULT` 加
`exitProcess` 结束，不静默返回。注释记录了 `dispatch_main` 在 16.1 上调用 `pthread_exit` 并解绑主队列的探针读数（probe19、probe20），
那是换掉 `dispatch_main` 的原因。

`NAMED_LISTENER_RUN_LOOP` 证明 named 监听分支同样以 `xpc_connection_resume(listener)` 加 `runXPCServiceMainRunLoop()` 收尾，
所以两条入口共用同一个主循环驱动。

## 3. `#if USE(EXTENSIONKIT)` 的包络：区间检查覆盖不到的部分

18.3 的 `launchProcess` 有两条互斥路径，`launchWithExtensionKit(...)` 在 `#else` 之前，named XPC 在 `#else` 之后
（`docs/ios16-launchd-xpc-resolution-gap.md` 第六节记录了这两行）。registered-port 块应当落在 `#else` 这一侧，
否则 ExtensionKit 可用时它会被编进错误的路径。

当前补丁的这段 hunk 只从 `#if PLATFORM(IOS) && !PLATFORM(IOS_SIMULATOR)` 开始，前面没有 `#else`，末尾的 `#endif` 是哪一层的收尾
在文本上也无法区分。原因是 `f21c874` 为 626 树重锚了这段 hunk：改动前它从 `@@ -305,6 +535,14 @@` 开始，上下文行是
`launchWithExtensionKit(*this, ...)`、`#else` 与 `auto name = serviceName(...)`；改动后从 `@@ -308,4 +538,12 @@` 开始，
这三行被删掉，这段 hunk 里再没有 `#else`，`launchWithExtensionKit` 也不再出现在补丁里。

因此这一节不是由 pin 证明的。它成立靠三条源码事实：`Source/WTF/wtf/PlatformUse.h:411-413`（18.3）要求
`USE_EXTENSIONKIT` 的 SDK 版本 `__IPHONE_OS_VERSION_MAX_ALLOWED >= 170400`；16.1 的同一份文件里没有这个宏名；
`:419-421` 里 `USE_LEGACY_EXTENSIONKIT_SPI` 的条件含 `PLATFORM(IOS_SIMULATOR)`，真机永不成立。这三条连同设备侧证据
记录在 `docs/ios16-launchd-xpc-resolution-gap.md:262-264`。三条合起来说明 16.1 目标下 `#if USE(EXTENSIONKIT)` 为假，
无论块落在哪一侧都走 XPC 路径。若将来要在文本上钉住这个包络，需要给补丁加回 `#else` 上下文行，
那时 `LAUNCH_BLOCK` 才能把它纳入比较。`LAUNCH_BLOCK` 上方的注释和模块 docstring 都写了这条边界，不把它写成已证明。

## 4. 为什么哈希必须随补丁改动一起移动

区间检查只覆盖少数几段。补丁其余部分的变化——新增的 include、调试输出、头文件里的字段声明、另一段 hunk 的条件编译——区间检查都看不见。
整文件哈希补上这个缺口：任何一字节变化都会先让哈希失配，失败信息打印补丁路径、常量名、期望值、实际值和要改的脚本路径，
所以下一个人立刻知道这两件事要一起改。

两条规则同时成立才有效：

1. 改补丁时必须同时改 `scripts/check-registered-port-spawn.py` 里的对应哈希与区间常量。脚本第一条注释就写着这句。
2. 只改哈希不改区间等于没检查新增的文本。`scripts/test-check-registered-port-spawn.py` 有一条用例把哈希刷成改动后的实际值，
   并要求区间检查仍然失败，所以「刷哈希蒙混」这条路走不通。

只改哈希不改补丁的情况不会发生，因为哈希描述的是补丁的字节，补丁不动哈希读到的值与常量一致。

## 5. 失败时的读法

哈希失败会打印四样东西：补丁路径、常量名（`UI_PATCH_SHA256` / `HELPER_PATCH_SHA256` / `XPC_MAIN_PATCH_SHA256`）、
pinned 与 actual 两个值、以及脚本绝对路径。按提示改常量并重新对照区间，不要只改常量。

区间失败打印 `expected exactly one <签名>, got N` 或逐行 `expected ..., got ...`。前一种说明补丁里匹配到的签名不是唯一，
常见原因是新增了同名重载或第二份拷贝；后一种给出第一处不同的行号和两侧原文，是重锚 hunk 之后最常见的形态。

## 6. 工作流位置与本地命令

`Refuse a registered-port patch that no longer matches its pins` 排在 `Check the CoreGraphics, CoreText and IOSurface switches are behind their deployment targets`
之后、`Configure embedded development` 之前。它不读 WebKit 工作树，只读仓库里的 `patches/`，
所以不带 `apply_patch` 条件：补丁漂移是仓库自身的事实，跳过补丁的构建也要能发现它。

本地复现：

```bash
python3 scripts/check-registered-port-spawn.py
python3 scripts/test-check-registered-port-spawn.py
```

前一条在通过时以 `Result: PASS` 结束并返回 0，后一条以 `all cases pass` 结束并返回 0。

## 7. 验证范围与未验证项

已验证：三张补丁的当前哈希与常量一致；`python3 scripts/check-registered-port-spawn.py` 返回 0，23 条回归用例全部被拒绝；
`python3 scripts/test-check-registered-port-spawn.py` 返回 0，15 条用例全部通过；工作流 YAML 可被 `yaml.safe_load` 解析，
该步骤排在 `Check the CoreGraphics, CoreText and IOSurface switches are behind their deployment targets` 之后、
`Configure embedded development` 与 `Build` 之前。

未验证：区间检查不证明补丁在 626 树或 18.3.1 树上打过之后能编译；不证明 registered-port 启动在 16.1 设备上成功；
不证明第 3 节所述的 `#if USE(EXTENSIONKIT)` 包络（只有源码事实，没有 pin）。这些属于构建与设备验证的范围，
门禁只保证补丁文本没有在无人察觉时改变。
