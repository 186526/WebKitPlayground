# basebin：把 WebKit helper 的框架注入与 UI 名单解耦

本文记录一次补丁改动：`0002` 与 `0004` 不再按路径形态把所有 WebKit helper 都当成注入对象，改为读 `config.plist` 的 `WebKitHelperProcesses` 名单。缺陷的机制、补丁改动、构建与装机步骤、回滚方法都在下面。

## 一、缺陷机制

设 UI 进程 `Safari` 不在 `UISearchPathProcesses` 里，于是它按主二进制写死的路径绑定固件自带的 16.1 WebKit。它的 helper 是另外起的进程，走 `posix_spawn`，`0002` 只按路径形态判定，命中条件是路径里出现 `/WebKit.framework/XPCServices/com.apple.WebKit.`，与 UI 名单无关，于是 helper 拿到 `/var/jb/Library/WebKitOverride` 的 18.3 框架。两端跑的不是同一代 WebKit，`WebKit` 与 `WebContent` 之间交换的 XPC 消息名按各自版本的枚举编译，名字对不上就是 `didReceiveInvalidMessage`，进程被杀。

修复的方向是让两端用同一个判据：helper 拿不拿覆盖路径，取决于它的 UI 进程有没有被点名，不用路径形态替 UI 名单做决定。

选择「新增 `WebKitHelperProcesses` 键」而不是「让 `spawn_path_selects_named_ui()` 认识 helper 路径」，是因为注入发生在 `spawn_exec_hook_common` 里，那个函数只拿得到 `path`，拿不到「这是谁的 helper」。让 `spawn_path_selects_named_ui()` 按后缀把 helper 也判成 UI，等于把 helper 混进 UI 名单，语义上是把两个集合压成一个，UI 与 helper 的映射关系就无处记录。

## 二、helper 路径在设备上的三种根

同一个 helper 可执行文件在这台设备上以三种绝对路径到达 `spawn_exec_hook_common`，取决于 launchd 把 XPC 包解析到哪一棵树：

| 根 | 来源 |
| --- | --- |
| `/System/Library/Frameworks/WebKit.framework` | 符号链接到 `../../../System/Cryptexes/OS/...`，`realpath` 落在 `/private/preboot/Cryptexes/OS/System/Library/Frameworks/WebKit.framework` |
| `/System/Library/PrivateFrameworks/WebKit.framework` | 符号链接到上面的 Frameworks 目录 |
| `/var/jb/Library/Frameworks/WebKit.framework` | `realpath` 落在 `/private/preboot/1365C5F0…/dopamine-ML13U0/procursus/Library/Frameworks/WebKit.framework` |

2026-12-07 在 `192.168.2.135`（iPad14,4，iPadOS 16.1）上读到的运行中 helper（`launchctl procinfo 2883`，GPU）：`argument vector[0]` 与 `program path` 都是 `/private/preboot/1365C5F0…/dopamine-ML13U0/procursus/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.GPU.xpc/com.apple.WebKit.GPU`。三个根的尾部一致，所以名单里写从 `/WebKit.framework` 起的尾部，比较用 `strcmp(path + pathLength - entryLength, entry)`。

## 三、补丁改动

### 3.1 `0002-systemhook-limit-search-paths-to-webkit-helpers.patch`

```c
#define JB_WEBKIT_HELPER_PATH_ROOT "/WebKit.framework/XPCServices/"

static bool spawn_path_selects_webkit_helper(const char *path)
{
	if (!strstr(path, JB_WEBKIT_HELPER_PATH_ROOT)) return false;

	xpc_object_t list = jbuserconfig_get_value("WebKitHelperProcesses");
	if (!list || xpc_get_type(list) != XPC_TYPE_ARRAY) return false;
	size_t count = xpc_array_get_count(list);
	size_t pathLength = strlen(path);
	for (size_t i = 0; i < count; i++) {
		const char *entry = xpc_array_get_string(list, i);
		if (!entry || !*entry) continue;
		size_t entryLength = strlen(entry);
		if (pathLength >= entryLength && !strcmp(path + pathLength - entryLength, entry)) return true;
	}
	return false;
}
```

`strstr` 那一步在读取配置之前把不带 `/WebKit.framework/XPCServices/` 的路径全部排除，每次 spawn 只对 helper 路径查一次配置。名单不存在、不是数组、为空、条目为空字符串，四种情形都返回 `false`。

调用点不变：

```c
if (enableSearchPath && !spawn_path_selects_webkit_helper(path)) {
	enableSearchPath = false;
}
```

### 3.2 `0004-systemhook-allow-ui-override.patch`

`0004` 的判定与代码不变，只改注释：说明设备两个键都不写时的行为是「每个进程都用固件的 WebKit」，这是 0002 读名单之前留下过的状态。

```c
if (enableSearchPath && !spawn_path_selects_webkit_helper(path) && !spawn_path_selects_named_ui(path)) {
	enableSearchPath = false;
}
```

`spawn_path_selects_named_ui()` 仍是整串比较 `UISearchPathProcesses` 里的条目。

### 3.3 与 `0003` 的一处措辞不一致

`0003-launchdhook-mark-webkit-helpers-debugged.patch` 的注释里写着 `The component is spelled the same way in systemhook`，`0003` 判断 helper 用的是自己那一份 `JB_WEBKIT_HELPER_PATH_COMPONENT`（`/WebKit.framework/XPCServices/com.apple.WebKit.`），与 `0002` 现在的 `JB_WEBKIT_HELPER_PATH_ROOT` 不是同一个宏、也不是同一串字符。`0003` 的判定逻辑因此与 `0002` 解耦：它给所有 `com.apple.WebKit.*` helper 打开 invalid-page 许可，不论 helper 是否在名单里。这个方向是安全的（多给许可不会让进程崩），但注释里「同一个拼法」的说法已经不成立。本轮没有改 `0003`。

## 四、配置键与写入方

`config.plist` 现在有三个键参与判定：

| 键 | 写入方 | 内容 |
| --- | --- | --- |
| `DisableJBFrameworkPath` | `override_merge.apply_basebin()` | 关闭时为 `true` |
| `UISearchPathProcesses` | 同上 | UI 可执行文件的绝对路径，约 400 条 |
| `WebKitHelperProcesses` | 同上 | 四个 helper 可执行文件的真身路径 |

`override_merge.py` 新增：

```python
HELPER_NAMES = ("GPU", "Networking", "WebContent", "WebContent.CaptivePortal")
HELPER_TAIL = "/Library/Frameworks/WebKit.framework/XPCServices/com.apple.WebKit.%s.xpc/com.apple.WebKit.%s"

def helper_paths():
    return [os.path.realpath(JB_ROOT + HELPER_TAIL % (name, name)) for name in HELPER_NAMES]
```

`realpath` 把 `/var/jb` 展开成 preboot 下 procursus 目录的实际位置，不硬编码 UUID。`apply_basebin()` 启用时写这四条，关闭时写空数组；短路条件把 helper 名单也纳入比较，内容不变就不写文件。`webkit-override-status` 多印一行 helper 名单条目数，`webkit-override-sync` 的日志同时报两个名单的条数。`DEBIAN/postrm` 在基线校验失败时删除的键从两个变成三个。

## 五、验证

### 5.1 logic-harness

`dopamine-basebin/logic-harness/run.py` 的 xpc 桩改成按键返回，`WebKitHelperProcesses` 与 `UISearchPathProcesses` 各有一份独立状态，`jbuserconfig_get_value()` 按 key 分发。用例覆盖：

- helper 在三种根下各命中一条（`/System/Library/Frameworks`、`/private/preboot/Cryptexes/OS/...`、procursus 树），`PrivateFrameworks` 那条也命中；
- helper 不在名单 → 拒绝；名单为空数组 → 拒绝；条目为空字符串 → 拒绝；没有这个键 → 拒绝；
- `/Applications/MobileSafari.app/MobileSafari`、`.../WebKit.framework/WebKit`、`com.apple.WebKitLegacy.Foo`、仅根无尾部、空路径 → 全部拒绝；
- UI 名单与 helper 名单并列时的四种组合。

实测输出（末段）：

```
PASS: helper under /System/Library: listed tail matches
PASS: helper under the cryptex: listed tail matches
PASS: helper under the procursus tree: listed tail matches
PASS: helper in PrivateFrameworks: listed tail matches
PASS: helper not in the list: refused
PASS: helper in the list: admitted
...
PASS: decision: neither list matches, so nothing is admitted

ALL PASS
...（12 条 source pairing 断言全 PASS）
```

退出码 0。命令：

```sh
python3 WebKitPlayground/dopamine-basebin/logic-harness/run.py <Dopamine 3.0.13 源码树>
```

### 5.2 verify-systemhook-search-paths.py

`HELPER_PATH_COMPONENT` 换成 `HELPER_PATH_ROOT = "/WebKit.framework/XPCServices/"`，新增 `HELPER_LIST_KEY = "WebKitHelperProcesses"`，断言从两条变成三条（路径根、helper 键、UI 键）。`test-verify-systemhook-search-paths.py` 同步改了 fixture，新增一个「缺 helper 键必须失败并指名它」的负例。

```sh
python3 WebKitPlayground/dopamine-basebin/test-verify-systemhook-search-paths.py
```

末行 `all cases passed`，退出码 0。

### 5.3 override deb 的入口 × action 全集

```sh
bash WebKitPlayground/packaging/build-override-deb.sh
bash WebKitPlayground/packaging/test-override-deb.sh
```

`build-override-deb.sh` 出包 `artifacts/net.sunoaki.webkit-override_1.0.0_iphoneos-arm64.deb`（40226 字节），读回 15 条路径逐项一致。`test-override-deb.sh` 覆盖全新安装、同版本重装、覆盖升级、卸载、清除（连跑两次），新增两条断言：启用时 `WebKitHelperProcesses` 四条，关闭时零条。末行 `失败 0 项`，退出码 0。

### 5.4 CI 工作流

`.github/workflows/basebin-build.yml` 的 `Check systemhook search-path strings` 一步在检查两个变量名之后，再检查 `WebKitHelperProcesses` 与 `UISearchPathProcesses` 两个键都在产物里。

## 六、构建 basebin.tar

本机无法构建。`arm64e` 切片必须用 Apple 的 `ld64` 加 `-fixup_chains`，本机的 `ld64.lld` 对 `arm64e` 目标直接拒绝该 flag；`systemhook.dylib` 与 `launchdhook.dylib` 都有 arm64e 切片。可用的构建路径只有两条：GitHub Actions 的 `macos-15` 作业，或设备上的 `/var/jb/usr/bin/clang`。

CI 的路径：

1. 把 `0002`、`0004` 推上 `main`，`basebin-build.yml` 的 `push.paths` 覆盖 `dopamine-basebin/**`，推送即触发；也可以 `workflow_dispatch` 手动触发，输入 `patches` 留空即应用该目录下全部补丁。
2. 作业跑完后下载两个产物：`basebin-tar`（含 `basebin.tar`、`.sha256`、`.version`、`dopamine-commit.txt`）与 `basebin-build-logs`。前者用 `gh api /repos/186526/WebKitPlayground/actions/artifacts/<id>/zip` 取，`gh run download` 会因路径检查拒绝。
3. 用 `dopamine-basebin/verify-basebin-tar.sh` 复核下载的 tar：六个 dyldhook 名字、`basebin.tc` 与成员的 cdhash 逐条对应、`systemhook.dylib` 与 `launchdhook.dylib` 都带四条变量名与两个配置键、不含 `gen/dyld`。

本轮没有执行以上任何一步，所以没有 tar 产物，也没有 sha256 或 hook token 读数。

## 七、装机与生效

`systemhook.dylib` 是 basebin 的成员，受 `basebin.tc` 的 cdhash 约束，不能在运行中的系统上直接覆盖。生效路径只有一条：替换 Dopamine App bundle 里的 `basebin.tar`，然后重新越狱。

1. 把新 tar 放进 App 包里。这一步是把新 `basebin.tar` 拼进 App 内的出厂 tar，并按新成员重算 trustcache。拼接与重算在 2026-12-07 那次会话里直接执行，脚本没有随仓库提交，因此这里不给可复制执行的命令。仓库里与 trustcache 重算相关的工具只有 `dopamine-basebin/make-basebin-trustcache.py`，它的用法是 `make-basebin-trustcache.py <dir containing basebin/> [output path]`，只按成员重算 `basebin.tc`，不负责把 tar 拼进 App bundle；tar 与 App bundle 之间的交换步骤见 `tools/basebin-persist/README.md` 首段对 `Dopamine.app/basebin.tar` 的说明。

2. 重新越狱。`DOBootstrapper.m:340` 会先删掉整个 `<JB>/basebin`，再从 App 内的 `basebin.tar` 解包，所以 `/var/jb/basebin` 一定来自新 tar。

3. 重新越狱之后读两个哈希，确认解包确实发生了：

   ```sh
   ssh mobile@<设备> 'export PATH=/var/jb/usr/bin:$PATH; sha256sum /var/jb/basebin/systemhook.dylib /var/jb/basebin/launchdhook.dylib'
   ```

   两个都必须等于 CI 产物里对应成员的 sha256。

4. 设备上的 `override_merge.apply_basebin()` 会写 `WebKitHelperProcesses`。要让新写的名单生效需要重启用户空间，因为 `config.plist` 在 spawn 时读取，已经运行的进程不受影响。

5. 读 `gen/dyld` 的 hook token 只能证明 dyld 层带框架覆盖钩子，证明不了 `systemhook` 的 helper 名单生效。helper 名单的判据读 `config.plist` 的 `WebKitHelperProcesses` 与 `UISearchPathProcesses`，再看 UI 进程与它的 helper 的镜像表是否来自同一棵树。

不重新越狱时，设备上跑的仍是旧的 `systemhook.dylib`，它按路径形态给所有 helper 注入，跨代崩溃依旧会发生。

## 八、回滚

不需要重新越狱的部分：删掉 `config.plist` 里的 `WebKitHelperProcesses`，两份名单同时失效，所有进程回到固件 WebKit。这一步改的是设备上的配置文件，与二进制无关。

要退回旧的 `systemhook.dylib`，把重新越狱前备份的 `Dopamine.app/basebin.tar` 拷回 App bundle，再越狱一次。回滚备份在 `/var/mobile/Documents/` 下，文件名带时间戳。

## 九、未完成项

- **未构建 basebin.tar。** 本机 `ld64.lld` 不支持 arm64e 的 `-fixup_chains`，因此没有新产物、没有 sha256、没有 hook token 计数。构建只能等 CI 的 `macos-15` 作业。
- **未在设备上验证。** 补丁的二进制从未在 16.1 上跑过。生效判据与装机步骤在第七节，需要一次重新越狱。
- **`0003` 的注释说法过时**，见 3.3。
- **helper 名单的四种根只核了三种。** 名单写的是 `realpath` 之后 procursus 树的那一份；`0002` 的比较按尾部匹配，所以三种根都能命中，但只有 procursus 那份是从运行中的进程读到的，另外两种是从文件系统结构推断的。
