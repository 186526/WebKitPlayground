# 18.3 WebKit 覆盖层

这个包把 iOS 18.3 的 `WebKit.framework`、`WebCore.framework`、`JavaScriptCore.framework` 等五套框架放到 `/var/jb/Library/WebKitOverride`，再借助 `launchdhook` 的 `UISearchPathProcesses` 名单，让应用在启动时优先加载 18.3 的框架。默认全部应用启用，只有被显式停用的应用才回退到系统 16.1。界面的其余部分仍是系统的 16.1。

包装后被 `dpkg` 管理，可在设置里按应用开关，卸载会把第三方文件逐字节还原。

## 安装

前提：Dopamine 或同等 rootless 越狱，已有 18.3 框架包（`net.sunoaki.custom-webkit` 或 `com.82flex.custom-webkit`）。

```bash
scp artifacts/net.sunoaki.webkit-override_1.0.0_iphoneos-arm64.deb \
    mobile@<设备地址>:/tmp/
ssh mobile@<设备地址> 'sudo dpkg -i /tmp/net.sunoaki.webkit-override_1.0.0_iphoneos-arm64.deb'
```

装完立刻生效，不需要重启，也不需要重新越狱。`postinst` 会做八件事：建目录、备份 `basebin/config.plist`、建 `/usr/lib` 镜像链接、写 Polyfills 默认值、扫描应用、初始化偏好、应用一次名单、拉起守护进程。

设置页位置：**设置 → WebKit 覆盖**。

## 设置页里有什么

| 开关 | 作用 | 默认 |
| --- | --- | --- |
| 启用 18.3 WebKit | 总开关。停用后写入 `DisableJBFrameworkPath=true` 并清空名单，所有应用回到 16.1 | 启用 |
| Polyfills 接管网页请求 | 让 Polyfills 接管 `http`/`https`。18.3 下会让 Safari 崩溃 | 停用 |
| 每个应用一行 | 启用或停用该应用加载 18.3 框架 | 全部启用 |

默认全部应用启用，只有被显式停用的应用才回退到系统 16.1。`UISearchPathProcesses` 为空等于关闭：`apply_basebin` 写入 `DisableJBFrameworkPath=true`，所有应用一律回到 16.1。

改完开关需要重新打开对应应用。已经运行的应用不会中途换框架。

关闭总开关或把名单清空，行为是一样的：都按「关闭」处理，目录与文件一律不动。

## 为什么关掉就回到 16.1

名单写在 `/var/jb/basebin/config.plist` 的两个键里：

| 键 | 关闭时 | 开启时 |
| --- | --- | --- |
| `DisableJBFrameworkPath` | `true` | `false` |
| `UISearchPathProcesses` | 空数组 | 默认全量名单，约 400 条绝对路径 |
| `WebKitHelperProcesses` | 空数组 | 四个 WebKit helper 的真身路径 |

`WebKitHelperProcesses` 与 `UISearchPathProcesses` 各自独立：`systemhook` 只给这份名单里的 helper 注入框架搜索路径。UI 进程不在 UI 名单里时，它的 helper 也不在 helper 名单里，两端都跑系统自带的 WebKit，跨代 IPC 不会发生。写这份名单的是 `override_merge.apply_basebin()`，条目用 `realpath` 展开成 preboot 下 procursus 目录里的实际路径；`systemhook` 比较的是从 `/WebKit.framework/XPCServices/` 起的尾部，所以 launchd 从 `/System/Library`、cryptex 副本或 procursus 目录解析同一个 helper 都能命中。

名单现在是「默认全量」：`default_for()` 恒为真，`apps` 偏好域只存被显式停用的 bundle id，缺键即跟随默认（启用），所以 `UISearchPathProcesses` 收录全部约 209 个应用、每个应用带 `/var` 与 `/private/var` 两种前缀，合计约 400 条。`launchdhook` 在每个进程 spawn 时读这两个键，决定是否把 `/var/jb/Library/WebKitOverride` 插进 `DYLD_FRAMEWORK_PATH`。改动对下一次 spawn 生效，正在运行的进程不受影响。

名单为空等于全部回到系统 16.1：此时 `webkit-override-status` 的运行状态显示「已停用（全部回到系统 16.1）」，而不是「正常生效」。

## 名单里的路径是两种前缀

容器里的应用，可执行文件既可以写成 `/var/containers/Bundle/Application/...`，也可以写成 `/private/var/containers/Bundle/Application/...`。`launchdhook` 用 `strcmp` 逐字节比较，不做符号链接归一化，所以名单里两种前缀都会出现。`/Applications` 下的系统应用只有一种写法。

判断某个应用到底有没有命中：

```bash
sudo /var/jb/usr/libexec/sunoaki/webkit-override-status
```

输出里每个应用下列出候选路径，标记「命中」的那一行就是 `launchdhook` 实际收到的字符串。全是「未列」说明该应用被停用了。

## 卸载

```bash
ssh mobile@<设备地址> 'sudo dpkg -r net.sunoaki.webkit-override'
```

`postrm` 先比对 `basebin-config.plist.sha256`，一致就把备份逐字节写回；校验失败则退化为只删除本包写过的两个键，不碰其它键。

`remove` 保留 `/var/jb/var/lib/sunoaki/webkit-override` 里的基线，方便重装续用；`--purge` 全删。

```bash
ssh mobile@<设备地址> 'sudo dpkg --purge net.sunoaki.webkit-override'
```

`--purge` 连跑两次都必须返回 0，第二次没有残留可删。

## 手工回滚

`dpkg` 不可用时，三步恢复：

```bash
JB=/var/jb
sudo cp -p $JB/var/lib/sunoaki/webkit-override/basebin-config.plist.baseline \
           $JB/basebin/config.plist
# 服务落在 user/501 域；system 域也试一次，与包内 prerm 的写法一致
sudo launchctl bootout system/net.sunoaki.webkit-override-sync 2>/dev/null || true
sudo launchctl bootout user/501/net.sunoaki.webkit-override-sync 2>/dev/null || true
sudo rm -rf $JB/Library/WebKitOverride
```

顺序不能反：先还原配置，再停守护进程，最后删目录。反过来的话守护进程会在下一次轮询里把关闭状态又写回去。停掉之后用 `launchctl print user/501/net.sunoaki.webkit-override-sync` 确认没有 `state = running`，再删目录。

## 同一个源码树打出同一个包

出包时间由 `SOURCE_DATE_EPOCH` 固定：脚本在 `dpkg-deb --build` 之前导出这个变量，值默认取 `git log -1 --format=%ct`，也就是检出 HEAD 的提交时间；调用方已经设了 `SOURCE_DATE_EPOCH` 时用调用方的值。两次构建的包大小依赖这个时间，所以下文每个字节数都注明它是在哪个时间测的。`git -C` 会向上级目录查找仓库，因此复制出来的 `packaging/` 目录若落在另一个仓库的目录树里，取到的是那个仓库的提交时间；只有放在任何 git 仓库之外的那份副本才退回 `0`，此时构建打印一行提示。`0` 同样是常量，两次构建仍然逐字节相同。

只导出这个变量不够。`dpkg-deb` 1.23.12 的手册说 `SOURCE_DATE_EPOCH` 用来「clamp the mtime in the tar file entries」，它对暂存条目的作用是单向的：比该时间更新的 mtime 被压到该时间，比它更旧的 mtime 原样写进 tar 头。所以脚本在 `chmod` 之后、`dpkg-deb` 之前多跑一行：

```bash
find "$STAGE" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
```

这条命令把暂存树里每个条目（文件、目录、符号链接）的 mtime 都改成该时间。`-h` 必须有：载荷里有五条指向 `../Frameworks/` 的符号链接，那些目标在构建机上不存在。不带 `-h` 的 `touch` 会去改链接的目标，五条各报一次 `No such file or directory`，`find -exec` 返回非零，`set -e` 在第 7 步中止，一个包也不会产出（实测退出码 1，输出目录为空）。

省掉这一行的后果可以直接量出来。在 `SOURCE_DATE_EPOCH=1600000000` 下，把这一行去掉、再把 `override_merge.py` 的 mtime 改成 `2020-01-01` 后构建，包从 40100 变成 40110 字节，`cmp -l` 差 5683 字节，`data.tar` 里这一条的 mtime 就是 `2020-01-01`；把同一个文件改成 2030 年则被压回该时间，包仍是 40100 字节。差异只有更旧这一侧会漏出来。

目录权限也要固定。`mktemp -d` 与 `cp -a` 让暂存树继承构建时的 umask，而上面那几条 `chmod` 只处理 `-type f`，目录条目的权限因此跟着 umask 走。在 `SOURCE_DATE_EPOCH=1600000000` 下实测：去掉下面这一行，umask 022、077、002、027 各给一个包，分别是 40114、40112、40110、40116 字节；逐条比对 022 与 002 这两个包，有 3 个目录条目的权限位不同——`./var`、`./var/jb/Library/PreferenceBundles/` 及其下的 `WebKitOverridePrefs.bundle/`，022 下都是 `drwxr-xr-x`，002 下都是 `drwxrwxr-x`。加上之后四种 umask 都是 40100 字节、同一个 sha256（`bd13326df6d59a33…`），14 个目录条目全是 `drwxr-xr-x`。这一行与 `scripts/package-webkit-device-deb.sh` 对设备包做的处理相同：

```bash
find "$STAGE" -type d -exec chmod 0755 {} +
```

它同时把归档根条目 `./` 从 `mktemp -d` 的 `0700` 改成 `0755`。

符号链接自身的权限位要单独固定。上面两条 `find` 的 `-type f` 与 `-type d` 都不匹配符号链接，载荷里那五条 `Library/WebKitOverride/<name>.framework` 的权限位因此原样落进 tar 头。Linux 的 lstat 对符号链接恒报 `0777`，同一棵树在任何 umask 下都一样；APFS 保存链接自身的权限位，而 `cp -a` 在目标处新建链接时用的是这次构建的 umask、`-p` 不回填链接的权限位，于是同一棵树在 umask 022、077、002 下分别给出 `0755`、`0700`、`0775`。`macos-15` 运行 49369162718 就是这样失败的：三种 umask 给出一个 `Installed-Size`、一个字节数、三个 sha256，逐条比对的第一条差异是 `./var/jb/Library/WebKitOverride/JavaScriptCore.framework`，类型 `b'2'`（符号链接），022 下 `0755`、077 下 `0700`、002 下 `0775`。脚本因此多跑一行：

```bash
find "$STAGE" -type l -exec chmod -h 0777 {} +
```

`-h` 必须有：不带 `-h` 的 `chmod` 解引用链接，去改 `../Frameworks/<name>.framework`，那五个目标在构建机上不存在，五条各报一次 `No such file or directory`，`find -exec` 返回非零，`set -e` 在第 7 步中止，一个包也不会产出（实测退出码 1，输出目录为空）。`0777` 与 Linux 上 lstat 的读数相同，这一行在 Linux 上不改任何字节，两个平台的同一条目都是 `0777`。

固定时间、目录权限、符号链接权限位与 mtime 四项都到位后，同一个检出连续两次构建给出同一个 40100 字节的包（`SOURCE_DATE_EPOCH=1600000000` 时，sha256 `bd13326df6d59a33…`），改动一个载荷文件的 mtime（向旧或向新）或改变构建的 umask 都不改变它。按默认时间出包时 epoch 取提交时间，包大小随提交变化；在提交 `c95b920` 上、以它自己的提交时间为 epoch（`1797246600`）测得 40114 字节，在本机用同一个 epoch 重建仍是这个数。花括号使包变大，幅度随 epoch 不同：在合并提交 `475b197` 上给它的 18 处变量补上与不补的两次构建，固定 `1797246600` 是 40108 与 40114 字节（多 6），固定 `1600000000` 是 40090 与 40100 字节（多 10）；`c95b920` 那棵树只有 14 处同类位置，按同一个提交时间补上后从 40114 变成 40120 字节。包里的 mtime 是提交时间而不是构建时间，设备上 `ls -l` 看到的也是这个时间。用 `root` 与 `--root-owner-group` 打包，所以文件属主固定为 `root/root`。

### `Installed-Size` 是载荷字节数，不是块数

`Installed-Size` 由构建脚本自己算出来写进暂存的 control，不再手写。公式是「暂存载荷里每个普通文件的字节数相加，整体向上取整到 KiB 一次」，当前载荷 176640 字节，所以字段是 `173`。向上取整只做一次：逐文件取整再加会多算 5 KiB，得到 178。

这个字段不能用 `du -sk` 填。块数是文件系统的属性，不是载荷的属性：同一棵暂存树在 tmpfs 上 `du -sk` 读 196 KiB，在 btrfs 上读 216 KiB，差的 20 KiB 正好是五条框架符号链接（每条在 tmpfs 上占 0 块，在 btrfs 上占 8 块，合 4 KiB）。用块数填这个字段，同一个检出在不同机器上就会打出 control 文件不同的包，与上一节的逐字节可复现直接冲突。载荷只读文件大小的算法与权限位无关，所以上面三种 umask 给出同一个字段，也仍然给出同一个 sha256。`scripts/package-webkit-device-deb.sh` 对设备包用的是 `du -sk`，那个包不要求跨主机逐字节相同，两者的取法不同。

构建第 9 步把三处对起来：暂存 control 里的字段、按上面的公式从暂存载荷重算的值、以及 `packaging/override/DEBIAN/control` 里声明的那一行。三处必须相等，否则构建以非零退出，失败信息同时写出包里的数字和算出来的数字（例如 `包里的 Installed-Size 是 260，暂存载荷算出来是 173 KiB`）与声明值。仓库里那一行因此不是第二份要手工同步的数据，它被这条读回钉住：改了载荷就要一并改它，否则构建不过。

核对方法：

```bash
dpkg-deb -f artifacts/net.sunoaki.webkit-override_1.0.0_iphoneos-arm64.deb Installed-Size   # 173
dpkg-deb -x artifacts/net.sunoaki.webkit-override_1.0.0_iphoneos-arm64.deb /tmp/is && \
  find /tmp/is -type f -exec stat -c %s {} + | awk '{s += $1} END {print int((s + 1023) / 1024)}'  # 173
```

macOS 的 BSD `find` 没有 `-printf`，所以求和走 `stat -c %s`；这两条在 macOS 上也能跑。

`scripts/test-build-override-deb-installed-size.py` 钉住十一种情况：真实 dpkg-deb 打出的包字段等于自身解包树的字节数取整、仓库声明改成 260 时构建失败且同时写出两个数、去掉 `sed` 写入后陈旧声明仍经载荷比较失败、同一载荷在 tmpfs 与 btrfs 上声明同一个值（同时打印 `du -sk` 的 196 与 216 作对照）、输出里有非法 UTF-8 字节时 `case_non_utf8_stderr` 把这些字节送进同一个运行函数，要求套件报出带 `ef 41` 原始字节的失败而不是抛异常——套件不能假定子进程的输出是 UTF-8，`macos-15` 运行 49315709459 上就有一个 0xef 字节让套件在一条 PASS 之后整体中断、三种 umask 同一个字段与同一个 sha256、把拒绝 `-printf` 的 `find` 与要求扩展名参数的 `sed` 放在 PATH 最前时构建仍成功，且与同一次运行里不带这两个 shim 的基线构建逐字节相同（`macos-15` 的 CI 步骤只装 `dpkg` 与 `coreutils`，不含 `findutils` 与 `gnu-sed`，`find` 与 `sed` 因此仍是 BSD 版本；每个 shim 把名字写进构建环境里指定的标记文件，构建若没走到 shim 就在这条断言上失败；这一条只做同机互比——Apple 的 zlib 在 gzip 成员头写 OS 字节 19、Linux 写 3，摘要与字节数因此不能跨平台固定）、五条框架符号链接的 chmod 调用（这一条只在本机能证到「调用」为止：`os.chmod` 在 Linux 上不接受 `follow_symlinks=False`，lstat 又恒报 `0777`，所以本机写出的 tar 头与构建做了什么无关，模式相等与三种 umask 一致这两件事只有 macOS 上才能观测到。用例把 `chmod` 放在 PATH 最前，记录参数并拒绝会解引用链接的写法：构建必须从这个 shim 下通过，标记文件里必须有一条目标含五条链接之一、且在这五条前面写着 `-h 0777` 的调用；删掉那一行就没有这样的调用，去掉 `-h` 则 shim 拒绝、构建中止。链接模式也读回来并要求是 `0777`，这一条在本机恒成立，拦的是来自别处的条目而不是漂移。漂移本身由 `case_umask` 兜底）、脚本里必须有唯一一条 `find "$STAGE" -type l -exec chmod -h 0777`，位于目录权限那一行之后、`dpkg-deb` 之前，把这一行的 `-h` 去掉后构建失败且不产出包；脚本里计算与读回的位置和形态也由这些用例钉住。

这个运行函数只有一个实现：`scripts/process_runner.py` 里的 `BuildRun`，从它导入的有八个文件：`scripts/test-build-override-deb-installed-size.py`、`scripts/test-build-override-deb-reproducible.py`、`scripts/test-build-override-deb-temp.py`、`scripts/test-check-ios16-swift-feature-exclusions.py`、`scripts/test-check-translation-switch.py`、`scripts/test-check-xpc-service-bundle-identifiers.py`、`scripts/test-package-webkit-device-deb.py` 与 `scripts/test-sim-root-guard.py`。其中 `scripts/test-package-webkit-device-deb.py` 里还剩 8 处 `text=True`，这 8 处只读子进程打印的文本行；`scripts/test-sim-root-guard.py` 里还剩 6 处，其中 5 处把文件系统路径直接交给 `bash`、要按字节处理，另一处是对临时目录执行 `rm -rf` 并只读退出码与 stderr，这 6 处留待后续任务改写。另有 35 个套件直接调用 subprocess 而不导入这个模块，与前面那 8 处一样按现状保留。它捕获字节，再显式按 UTF-8 配 `errors='replace'` 解码，并保留原始 stderr 供 `detail()` 打印。模块名不带 `test-` 前缀，因为 CI 步骤把 `scripts/test-*.py` 的每个匹配都当套件执行：放在那个 glob 里会被当套件跑、什么都不打印、还仍然计入「跑了几个套件」的计数。

核对两次构建是否逐字节相同：

```bash
bash packaging/build-override-deb.sh --out /tmp/a
bash packaging/build-override-deb.sh --out /tmp/b
sha256sum /tmp/a/*.deb /tmp/b/*.deb   # 两行相同
```

要钉到别的时刻就显式给值：`SOURCE_DATE_EPOCH=1600000000 bash packaging/build-override-deb.sh --out /tmp/c`。这个值必须是秒数，其它内容会让构建在第 7 步报错退出。`scripts/test-build-override-deb-reproducible.py` 覆盖固定时间下的两次构建、更旧 mtime、更新 mtime、三种 umask、脚本结构（目录权限、导出与 `touch -h` 都在 `dpkg-deb` 之前）以及默认时间取提交时间这六种情况。`scripts/test-build-override-deb-installed-size.py` 覆盖 `Installed-Size` 的两侧：陈旧声明让构建失败、按载荷字节算出的值通过。

### 变量名后面紧跟非 ASCII 字符时必须加花括号

macOS 自带的 `/bin/bash` 是 3.2.57。在 UTF-8 的 `LC_CTYPE` 下，它用 `isalnum()` 逐字节判断变量名是否结束，而 Darwin 的 `isalnum()` 对 `0xC0` 到 `0xFF`（去掉 `0xD7` 与 `0xF7`）返回真。于是 `$installed_size（` 会把 `（` 的首字节 `0xEF` 算进变量名，读成 `installed_size\xef`；脚本在第 8 行有 `set -u`，这会让构建中止并报 `installed_size\xef: unbound variable`。写成 `${installed_size}（` 在 bash 4 及更新版本上与不加花括号完全等价，在 bash 3.2 上才是对的。

`scripts/test-build-override-deb-temp.py` 有一个用例把检出里每个被跟踪的 shell 脚本按字节读一遍（按 shebang 识别，不只按 `.sh` 后缀），发现「`$变量名` 后面直接跟着大于等于 `0x80` 的字节」就让套件失败。写 `$` 加变量名、判断下一个字节的值，都在字节上做，不经过任何文本解码，所以多字节字符不会被解码器拆开。

## 排障

判据索引在 `../AGENTS.md` 的「判据索引」表里，这里只列与本包直接相关的五条。

| 现象 | 先看什么 | 判据 |
| --- | --- | --- |
| 设置页不出现 | `dpkg -L net.sunoaki.webkit-override \| grep PreferenceLoader`；`uicache -a` | plist 在 `/var/jb/Library/PreferenceLoader/Preferences/` 下，且 `uicache` 返回 0 |
| 开关打开、应用仍走 16.1 | `webkit-override-status` 的候选路径 | 有一条标「命中」；全「未列」说明没勾上 |
| 守护进程没起来 | `launchctl print user/501/net.sunoaki.webkit-override-sync` | `state = running` 且有 `pid`。服务落在 `user/501` 域，`system` 域会提示切换到 `user/foreground` |
| 安装报 `launchctl: not found` | 维护脚本第一行的 `export PATH` | 必须含 `/var/jb/usr/bin` |
| 安装报 `realpath: illegal option -- m`、`stat: illegal option -- c` 或 `mktemp: illegal option --` | `dpkg-deb -e` 解出的 `postinst`、`prerm` 里有没有 `export PATH` | 有：`dpkg` 给的 `PATH` 不含越狱根，脚本里调用的 `sh`、`python3` 与 `mktemp` 落到 BSD 那一份，GNU 才认的参数被拒。没有：这份包不是 `scripts/package-webkit-device-deb.sh --rootless` 出的 |

`webkit-override-status` 只读，不写任何文件，可以反复跑。

## JIT 与 WebAssembly

两者都随「启用 18.3 WebKit」一起开关，没有独立开关。真正让它们能用的是 `BrowserEngineCore.framework` 里的三个 `be_memory_inline_jit_*` 空实现：18.3 的 JSC 看见这些符号就判定进程有内联 JIT 能力，`useFastJITPermissions` 为 1，改走 comm page 的每线程 rwx 切换，跳过 `initializeSeparatedWXHeaps`。

在设备上核对这三项：

```bash
# 1. 覆盖目录里有没有 shim
ls -l /var/jb/Library/WebKitOverride/BrowserEngineCore.framework/BrowserEngineCore
# 2. helper 里符号能不能解析
sudo /var/jb/usr/bin/lldb -b -o "process attach --pid <WebContent pid>" \
  -o "image lookup -n be_memory_inline_jit_restrict_with_witness_supported" \
  -o detach -o quit
# 3. JIT 池在不在（保护位 7/7、512 MB 的那块）
```

2026-12-06 在一台 iPad14,4 上的实测读数：`WebContent` 加载的 `JavaScriptCore` 与 `WebCore` 都来自 procursus 的覆盖目录，两个 shim 符号都解析到 `BrowserEngineCore`，进程里存在一块 `0x984a10000` 起、536870912 字节、`7/7` 的区域。`csops(CS_OPS_STATUS)` 返回 `0x36003001`，含 `CS_DEBUGGED`，不含 `CS_KILL`。

对照：同一个覆盖目录里的 `JavaScriptCore.framework/Helpers/jsc` 直接跑，去掉 `JavaScriptCoreUseJIT` 之后跑 2000 万次整数累加会被 `Killed: 9`，崩溃报告的 `termination.namespace` 是 `PAC_EXCEPTION`、`code: 1`，栈顶是 `JSC::VM::computeCanUseJIT()` ← `JSC::initialize()`。这条读数说明一件事：**JIT 权限只在加载了 shim 的进程里成立**，裸进程没有 shim 就走不了这条路。所以不要把「命令行跑 jsc 崩溃」当成覆盖层失效。

### 一个会让 JIT 与 WASM 全部消失的残留变量

launchd 的域环境里若残留 `JavaScriptCoreUseJIT=0`，所有经 launchd 拉起的进程都会继承它，`WebAssembly` 直接不存在、JSC 退回解释器。判定与清除：

```bash
sudo launchctl print user/501 | sed -n '/environment = {/,/}/p'
sudo launchctl unsetenv JavaScriptCoreUseJIT
sudo launchctl print system | sed -n '/environment = {/,/}/p'
```

用同一个 `jsc` 对照即可确认这个变量的作用：带它时 2000 万次循环约 249 ms 且 `WebAssembly` 未定义，去掉后同样工作量被 `Killed: 9`。这个变量不写在任何 plist 里，只能来自一次 `launchctl setenv`，重启会清除。

## 已知问题

**Chrome 的 UI 进程混代，但不再崩溃。** 18.3 框架在 Chrome 的 UI 进程里与 16.1 宿主并存：`/System` 与覆盖目录各有一份 `WebKit.framework`、`WebCore.framework`、`JavaScriptCore.framework`。2026-12-07 00:59 的读数就是这种形态，`image list` 里 `[20] /System/Library/Frameworks/WebKit.framework/WebKit` 与 `[891] .../procursus/Library/Frameworks/WebKit.framework/WebKit` 同时存在，同一进程已经连续运行 58 分钟。同一时刻它的 WebContent helper 全部来自覆盖目录，所以「helper 用上了 18.3」与「UI 进程混代」是两件事，不要用前者证明后者不成立。混代本身不是崩溃的充分条件。

**Safari 共享按钮失效与混代同源。** 分享面板运行在 Safari 的 UI 进程里，不在 helper 里。该进程在覆盖生效时同时注册两代实现：2026-12-06 实测，一个 dlopen 了两代框架的进程里 dyld 报出 346 个类重复注册，按框架分布是 `WebKitLegacy` 216 个、`WebCore` 89 个、`libwebrtc` 31 个、`JavaScriptCore` 10 个，原话是 `One of the two will be used. Which one is undefined.`。

分享路径本身没有 ABI 差异：16.1 与 18.3 的 `WKShareSheet` 各 8 个与 9 个方法，`presentWithParameters:inRect:completionHandler:` 的类型编码逐字符相同，18.3 多出的 `presentWithParameters:resultListener:` 在 16.1 路径上用不到。Safari 的分享入口是 `_SFActivityViewController`，真实签名是四参数的 `initWithActivityItems:applicationActivities:sharingURL:sourceURL:`，两参数版本不存在。因此结论是类注册冲突导致的绑定不确定，不是协议不兼容。

判据：在目标进程里 `grep -c "implemented in both"` 应为 0，非 0 即混代。

**命令行导航要用对 scheme。** `uiopen "googlechrome://open?url=..."` 只拉起 Chrome 而不导航，那不是 Chrome 的 scheme 格式；正确写法是 `googlechrome://<host>:<port>/<path>`（去掉 `http://`）。Safari 用 `com-apple-mobilesafari-tab:http://<host>:<port>/<path>`（保留 `http://`）。两条 2026-12-06 21:01 实测都能触发真实导航。

## 相关文件

| 文件 | 作用 |
| --- | --- |
| `packaging/build-override-deb.sh` | 十步构建，含符号链接、语法、断言、路径集合、`Depends` 与 `Installed-Size` 读回、脱敏检查（覆盖 `packaging/`、`pages/`、`scripts/`、`docs/` 四个树，见 [`scan-secrets-gate.md`](scan-secrets-gate.md)）；第 7 步用固定的 `SOURCE_DATE_EPOCH` 出包并按载荷字节数写入 `Installed-Size`，见上文「同一个源码树打出同一个包」 |
| `packaging/test-override-deb.sh` | 隔离根里的入口 × action 回归，八个案例（0、1、2、3、3b、4、5、6），删掉 `SIM_ROOT` 之前先用 `packaging/sim-root-guard.sh` 拒绝 `/`、`//`、`$HOME`、仓库根这类取值；`HERE` 取 `pwd -P`，所以检出目录经符号链接拼写时默认 `SIM_ROOT` 仍能跑；`.github/workflows/override-deb-test.yml` 在 `ubuntu-latest` 上随每次推送到 `main` 先出包再跑它，非零退出码让任务失败，它不需要 macOS 与设备 |
| `packaging/sim-root-guard.sh` | 被套件 source 的 `SIM_ROOT` 判据，只用 bash 内建：拒绝空值、相对路径、本身是符号链接的取值（含 `/lib/` 这种带尾斜杠的写法，`rm -rf` 会顺着它清空链接目标）、`..` 落在符号链接之后的取值（`/lib/../lib` 经 `lib -> usr/lib` 清空 `/usr/lib`，字面折叠却读成 `/lib`）、规范化后是根目录的路径、单层目录、仓库根与 `$HOME`，`scripts/test-sim-root-guard.py` 逐项钉住接受与拒绝两侧 |
| `scripts/process_runner.py` | 套件读子进程输出时唯一的运行函数：`BuildRun` 捕获字节、按 UTF-8 配 `errors='replace'` 解码、保留原始 stderr，`detail()` 同时打印解码后的两路输出与原始 stderr 的 repr 和十六进制；名字不在 `scripts/test-*.py` 的 glob 里，CI 因此不会把它当套件执行 |
| `packaging/override/payload/usr/libexec/sunoaki/override_merge.py` | 规则唯一实现：默认值、生效名单、写 `basebin`、写 Polyfills 键 |
| `packaging/override/payload/usr/libexec/sunoaki/app_scanner.py` | 应用扫描，运行中进程与静态枚举两路 |
| `packaging/shim/` | `BrowserEngineCore` 空实现，源码与设备侧构建脚本 |
| `pages/` | WebKit 版本区间探测站 |
