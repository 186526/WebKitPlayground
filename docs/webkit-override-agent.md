# WebKit 覆盖层：agent 手册

每个步骤给出命令、判据、失败处置。**判据不成立时不要继续下一步**：后面每一步都以前一步的读数为前提。

设备地址写成 `mobile@<设备地址>`。root 口令从 `.env` 读进环境变量，命令里只引用变量名：

```bash
set -a; . ./.env; set +a   # 读出 IPAD_SUDO_PASSWORD
```

需要 root 的命令一律 `echo "$IPAD_SUDO_PASSWORD" | ssh mobile@<设备地址> 'sudo -S -p "" <命令>'`。多层引号容易错，复杂命令先本地写 `.sh`、`scp` 到 `/tmp/`、再 `sudo sh /tmp/x.sh`。

## 一、构建

```bash
cd WebKitPlayground
bash packaging/build-override-deb.sh
```

**判据**：退出码 0，末行打印 `包：.../artifacts/net.sunoaki.webkit-override_1.0.0_iphoneos-arm64.deb`。

**失败处置**：脚本十步都带断言，失败时会打印是哪一步。第 1 步失败说明 `packaging/shim/BrowserEngineCore` 与 `artifacts/jsc-jit-fix/bec/BrowserEngineCore` 不一致，不要改期望值，先查哪边被改动过。第 8 步失败说明包内路径集合与预期列表不符，读脚本里的预期列表并逐项对照 `dpkg-deb -c` 的输出；这份列表当前是 15 条（旧版为 13 条，新增了 `WebKitOverridePrefs.bundle` 与其 `Info.plist` 两项）。

## 二、隔离根回归

```bash
bash packaging/test-override-deb.sh
```

脚本会 `exec unshare -r -m` 把自己放进用户命名空间，把案例根 bind mount 到 `/mnt` 与 `/var`，每次 `dpkg` 调用都用 `--root=/mnt --force-script-chrootless`。

**判据**：退出码 0，末行 `失败 0 项`，断言总数以脚本输出为准。断言数随脚本改动变化，直接读输出里的 `pass` 行数。

```bash
bash packaging/test-override-deb.sh > /tmp/suite.log 2>&1; rc=$?   # rc 必须是 0
tail -1 /tmp/suite.log                                             # 必须是 失败 0 项
```

不要写成 `bash packaging/test-override-deb.sh | tail -1; echo "退出码 $?"`：管道之后的 `$?` 是 `tail` 的退出码，套件失败时它照样是 0。

`packaging/build-override-deb.sh` 与这个套件在 CI 上由 `.github/workflows/override-deb-test.yml` 在 `ubuntu-latest` 上按同一顺序执行：`--out` 到一个临时目录出包，再把该包交给 `--deb`。两个脚本只读 `dpkg`、`dpkg-deb`、`unshare`、`sha256sum`、`python3` 这些宿主命令，读的文件全部在仓库里，所以推送到 `main` 的每次提交都会跑一遍。

**失败处置**：`pipefail` 下 `cmd | grep -q` 会让左侧收到 SIGPIPE 返回 141，检查项会误报。脚本里的状态检查已经改成命令替换，新增检查时照 `dpkg_status` 的写法。只有全部检查项通过才算回归通过：末行 `失败 0 项` 只在脚本走完所有案例后打印，中途退出时看不到这一行。

案例 6 在 `dpkg -i` 之后必须先 `snapshot` 再 `dpkg -r`：`dpkg_call` 每次都从 `lower.tar` 重建案例根，漏掉 snapshot 时 `dpkg -r` 拿到的是安装前的数据库，dpkg 报「忽略删除……没有安装该软件包」并返回 0，`postrm` 不执行，卸载那半段的断言全部空转。案例 6 的末项断言比较安装前与卸载后 `com.apple.UIKit.plist` 的 sha256，`postrm` 改动这个文件的任何键都会让它失败。

## 三、装到设备

```bash
scp artifacts/net.sunoaki.webkit-override_1.0.0_iphoneos-arm64.deb mobile@<设备地址>:/tmp/
ssh mobile@<设备地址> 'echo "$IPAD_SUDO_PASSWORD" | sudo -S -p "" dpkg -i /tmp/net.sunoaki.webkit-override_1.0.0_iphoneos-arm64.deb'
```

**判据**：

```bash
ssh mobile@<设备地址> 'dpkg -s net.sunoaki.webkit-override | grep ^Status'
# Status: install ok installed
```

**失败处置**：`installed ... postinst ... exit status 127` 说明缺 `PATH`，检查 `packaging/override/DEBIAN/postinst` 第 5 行的 `export PATH` 是否含 `/var/jb/usr/bin`。`exit status 1` 且日志里有「缺少 /var/jb/usr/lib/libwebrtc.dylib」说明 18.3 框架包没装，先装它。`Status: ... reinstreq` 是半装状态，用 `dpkg --configure -a` 重跑或先 `dpkg -r` 再装。

## 四、守护进程

```bash
ssh mobile@<设备地址> 'echo "$IPAD_SUDO_PASSWORD" | sudo -S -p "" launchctl print user/501/net.sunoaki.webkit-override-sync'
```

服务落在 `user/501` 域。用 `system/` 前缀查会提示 `switch to user/foreground`，这不代表没装上。三个域都试一轮可以省掉一次误判：

```bash
for domain in system user/501 gui/501; do
  echo "== $domain"
  launchctl print "$domain/net.sunoaki.webkit-override-sync" 2>&1 | grep -E 'state =|pid ='
done
```

**判据**：任一域里出现 `state = running` 与非零 `pid` 即成立。`KeepAlive` 是 `SuccessfulExit=false`，进程正常退出会被重新拉起，所以状态应是 `running` 而不是 `waiting`。

**失败处置**：`state = spawn scheduled` 且反复重启，读 `/var/jb/var/log/sunoaki-webkit-override.log`。日志里 `ModuleNotFoundError: No module named 'override_merge'` 说明载荷没装在 `var/jb/` 前缀下，包内路径错了。日志为空且 `last exit status = 78` 说明 `ProgramArguments[0]` 不是解释器，daemon plist 的第一项必须是 `/var/jb/usr/bin/python3`。

## 五、名单是否写进 basebin

```bash
ssh mobile@<设备地址> 'echo "$IPAD_SUDO_PASSWORD" | sudo -S -p "" /var/jb/usr/libexec/sunoaki/webkit-override-status'
```

**判据**：`总开关：开`、`运行状态：正常生效`、`DisableJBFrameworkPath：False`、`名单条目数` 大于 0、目标应用下有标「命中」的行。这里列出的应用数约 209 是默认值，不是异常：默认全部应用启用，`apps.json` 里全部应用都会进名单，每个应用带两种前缀，名单条目数因此约 400。

**失败处置**：`DisableJBFrameworkPath：True` 而设置页里总开关是开的，说明守护进程没读到偏好，或者所有应用都被显式停用导致名单为空。先查 `launchctl print` 的 pid，再查偏好文件是否存在、属主是否 `mobile`，最后看 `webkit-override-status` 的「显式关闭」数是否等于收录应用数。名单条目数为 0 但应用已启用，读 `apps.json` 里该应用的 `paths` 数组，为空说明扫描没找到它。

改 `basebin/config.plist` 对下一次 spawn 生效，**不需要重启，也不需要重新越狱**。**绝不要覆盖 `/var/jb/basebin/` 下的任何二进制**：那些文件的 cdhash 在 `basebin.tc` 里，换掉内容会让每个新进程在 dyld 阶段被 `SIGKILL`，连 `sshd` 都起不来。

## 六、覆盖是否真的被 dyld 采用

页面可用与否，唯一的判据是页面里的脚本回传，不是进程数。先在主机上起一个只回一页 HTML 的服务（绑 `0.0.0.0`），页面脚本探测 `Promise.withResolvers`、`Object.groupBy`、`Array.fromAsync`、`RegExp.escape` 四项，把布尔结果 `POST` 回服务端。

```bash
# 主机侧
python3 -m http.server 8125 --bind 0.0.0.0 --directory /path/to/probe
```

```bash
# 设备侧：两个浏览器都要用各自的 scheme，URL 格式不同
ssh mobile@<设备地址> 'uiopen "googlechrome://<主机地址>:8125/p"'
ssh mobile@<设备地址> 'uiopen "com-apple-mobilesafari-tab:http://<主机地址>:8125/p"'
```

Chrome 的写法必须去掉 `http://` 前缀（官方规则是把 scheme 替换成 `googlechrome`／`googlechromes`）；`googlechrome://open?url=...` 不是它的格式，只会拉起进程不发导航。Safari 的写法必须保留完整 `http://`。

**判据**：服务端日志收到四项全 `true`。16.1 上四项全 `false`，18.3 上四项全 `true`；收到四个 `true` 才算覆盖生效。

**失败处置**：`uiopen --url` 单独使用时 URL 交给 Chrome。收到 `CriOS/137` 说明请求来自 Chrome WebView；`Version/16.1 Safari/605.1.15` 才是 Safari。直接 `exec` 浏览器只得到没有页面的 UI 进程，helper 数为 0 不能当作覆盖失效。2026-12-06 21:01 两条命令各跑一次，Safari 与 Chrome 的页面都完成了渲染与 WASM 执行。

### 不需要页面的两条判据

第一条，helper 的镜像来源。只要 `WebContent` 的 `JavaScriptCore` 与 `WebCore` 来自覆盖目录，就说明名单命中且 dyld 采用了覆盖。

```bash
sudo /var/jb/usr/bin/lldb -b -o "process attach --pid <WebContent pid>" \
  -o "image list -f" -o detach -o quit | grep -E "JavaScriptCore.framework|WebCore.framework"
```

第二条，JIT 池与 shim。18.3 的 JSC 在加载了 `BrowserEngineCore` 之后会建一块 512 MB、保护位 `7/7` 的区域。

```bash
# shim 符号
sudo /var/jb/usr/bin/lldb -b -o "process attach --pid <pid>" \
  -o "image lookup -n be_memory_inline_jit_restrict_with_witness_supported" -o detach -o quit
# 代码签名标志，期望含 CS_DEBUGGED、不含 CS_KILL
sudo /var/jb/usr/bin/python3 /var/mobile/Documents/csop.sh <pid>
```

**判据**：符号 `Summary` 落在 `BrowserEngineCore`；`vm_region` 遍历里出现一块 `prot=7`、`max=7`、尺寸 `0x20000000` 的区域；`csflags` 含 `CS_DEBUGGED`。三条同时成立即 JIT 可用。

**对照**：直接跑覆盖目录里的 `JavaScriptCore.framework/Helpers/jsc` 会被 `Killed: 9`，崩溃报告 `termination.namespace` 是 `PAC_EXCEPTION`、`code: 1`、栈顶 `JSC::VM::computeCanUseJIT()`。裸进程没有 shim，这条读数不说明覆盖层失效。

### 先检查 launchd 域环境有没有残留变量

JIT 与 WASM 同时消失时，第一步不是查覆盖，而是查这个变量：

```bash
sudo launchctl print user/501 | sed -n '/environment = {/,/}/p'
sudo launchctl print system | sed -n '/environment = {/,/}/p'
```

**判据**：两段里都不应出现 `JavaScriptCoreUseJIT`。出现时用 `sudo launchctl unsetenv JavaScriptCoreUseJIT` 清除，重启浏览器后重新检查。带这个变量时 `jsc` 跑 2000 万次循环约 249 ms 且 `WebAssembly` 未定义；清除后同一工作量被 `Killed: 9`。`WebAssembly` 是否存在可以直接区分这两种状态。这个变量不写在任何 plist 里，只能来自一次 `launchctl setenv`。

## 七、关闭与重新打开

```bash
# 关闭
ssh mobile@<设备地址> 'echo "$IPAD_SUDO_PASSWORD" | sudo -S -p "" /var/jb/usr/bin/python3 -c "
import sys; sys.path.insert(0, \"/var/jb/usr/libexec/sunoaki\")
import override_merge as om
om.write_plist(om.MAIN_PREFS, dict(om.read_plist(om.MAIN_PREFS), enabled=False))
"'
ssh mobile@<设备地址> 'echo "$IPAD_SUDO_PASSWORD" | sudo -S -p "" /var/jb/usr/libexec/sunoaki/webkit-override-sync --apply'
```

**判据**：`webkit-override-status` 打印 `总开关：关`、`DisableJBFrameworkPath：True`、`名单条目数：0`；重新打开页面后四项 API 全 `false`。

**失败处置**：关闭后仍全 `true`，说明该应用这次 spawn 时 `launchdhook` 没读到新配置。杀掉应用再开一次；仍不生效则读 `launchctl procinfo <pid>` 的 `environment vector`，看 `DYLD_FRAMEWORK_PATH` 是否还指向覆盖目录。

重新打开用同样的命令把 `enabled` 写成 `True`。

## 八、卸载与清除

```bash
ssh mobile@<设备地址> 'echo "$IPAD_SUDO_PASSWORD" | sudo -S -p "" dpkg -r net.sunoaki.webkit-override'
ssh mobile@<设备地址> 'echo "$IPAD_SUDO_PASSWORD" | sudo -S -p "" dpkg --purge net.sunoaki.webkit-override'
ssh mobile@<设备地址> 'echo "$IPAD_SUDO_PASSWORD" | sudo -S -p "" dpkg --purge net.sunoaki.webkit-override'
```

**判据**：三条命令各自返回 0；`dpkg -s` 在 `-r` 之后是 `deinstall ok config-files`，两次 `--purge` 之后整个条目从数据库消失；`basebin/config.plist` 的 sha256 回到安装前的值。

```bash
ssh mobile@<设备地址> 'echo "$IPAD_SUDO_PASSWORD" | sudo -S -p "" sha256sum /var/jb/basebin/config.plist'
```

**失败处置**：`postrm` 报 `ModuleNotFoundError` 说明基线目录里的 `override_merge.py` 丢了；安装时 `postinst` 会把它复制进 `/var/jb/var/lib/sunoaki/webkit-override/`，`remove` 保留该目录、`purge` 在还原之后才删。sha256 对不上说明基线与原文不一致，`postrm` 已退化为只删两个键，属于预期行为；此时要人工核对 `config.plist` 里少了哪些键。

## 九、共享按钮失效怎么取证

症状是 Safari 的分享面板打不开或立刻关闭。这条路径与渲染无关，不能靠四项 API 判断。

取证顺序固定为「先确认现象，再单变量隔离」：

1. 确认现象。Safari 里点分享按钮，同时抓崩溃报告。
   ```bash
   ssh mobile@<设备地址> 'ls -t /var/mobile/Library/Logs/CrashReporter/*.ips | head -5'
   ```
   **判据**：出现新的 `.ips`，且 `procPath` 指向 `MobileSafari` 或分享面板的扩展进程。

2. 单变量隔离。把总开关关掉，重新打开 Safari，再点一次分享按钮。

   **判据**：关掉覆盖后分享按钮恢复正常。这一条成立才能把原因归到 18.3 框架上。

3. 读崩溃报告。先读 `faultingThread` 与该线程的栈，主线程栈只说明采样瞬间它在做什么。
   ```bash
   ssh mobile@<设备地址> '/var/jb/usr/bin/python3 -c "
   import json,sys
   path=sys.argv[1]
   lines=open(path).read().split(chr(10))
   body=json.loads(chr(10).join(lines[1:]))
   print(body[\"faultingThread\"])
   print(body[\"termination\"])
   " <报告路径>'
   ```

**判据**：`termination.namespace` 与 `code` 组合。`OBJC` 加 `doesNotRecognizeSelector` 表示选择器不存在，属于两代并存时类定义只在一边的问题；`PAC_EXCEPTION` 是指针认证失败，不是页权限错误，要先读 `vmRegionInfo` 的 `PRT/MAX`。

**失败处置**：关掉覆盖后仍然失效，说明与覆盖无关，不要继续在本包里找原因。崩溃报告里 `usedImages` 只有 dyld 一项说明进程在 dyld 阶段就中止，回到第六节查框架加载链。

### 2026-12-06 的实测状态

三项检查里前两项都未取得读数，如实记录：

- 崩溃报告：`/var/mobile/Library/Logs/CrashReporter/` 下 2026-12-06 的 `.ips` 只有 `jsc-*` 与两条 05:11、09:40 的 `WebKit.Networking`/`WebKit.WebContent`，没有 `MobileSafari` 或分享扩展的条目。**未执行**的是「在点分享按钮的那一刻同时抓报告」这一步。
- 单变量隔离：总开关关闭后 Safari 仍在运行（`pid 76708`，本次会话中未重启），分享按钮未由人点过一次，因此没有对照读数。
- 代码路径推断：`SafariViewService` 在默认名单里，它承载分享面板。它在 18.3 覆盖下会加载 18.3 的 `WebKit`，而宿主 `MobileSafari` 的 UI 进程同时持有 `/System` 那份。这条推断未用崩溃报告证实，只能作为下一步的取证方向。

## 十、隔离预演（不碰设备）

改维护脚本之前，先在隔离根里跑一遍：

```bash
unshare -r -m bash -c '
  cd WebKitPlayground
  bash packaging/test-override-deb.sh --deb /path/to/new.deb
'
```

**判据**：`失败 0 项`。

**失败处置**：隔离根跑在 Linux 宿主上，`proc_pidpath` 不存在，`app_scanner.py` 会打印「当前环境没有 proc_pidpath，只做静态扫描」并跳过运行中进程那一路。这是预期行为，不是缺陷。扫描仍会覆盖 `/Applications` 与容器根两处静态目录。

## 十一、发布静态站

```bash
cd WebKitPlayground
bash packaging/publish-pages.sh            # dry-run，只打印 sha
PAGES_REMOTE=sshpush bash packaging/publish-pages.sh --push     # 推 gh-pages
```

`PAGES_REMOTE` 默认是 `origin`；本仓库的 `origin` 是 HTTPS 且缺 workflow scope，推送会失败，所以这里显式指定 `sshpush`。

站点是静态文件，发布前不再跑生成脚本。`packaging/publish-pages.sh` 先逐项检查 `pages/index.html`、`catalog.json`、`macos-availability.json`、`detectors.js`、`matcher.js` 五个文件存在，缺任一个就退出 1，再调用 `packaging/validate-pages.py` 校验两份数据文件，通过之后才造树、建提交。
原先的生成器 `pages/build-versions.py` 与其输出 `versions.json` 已在提交 `5795d8b` 删除，那一版按 WebKit tag 逐个 probe 版本；现在的 `catalog.json` 直接取 MDN 的 browser-compat-data（`8.1.12`）里的 `browsers.safari` 与 `browsers.safari_ios`。 <!-- doc-reference: historical -->

```bash
python3 packaging/validate-pages.py        # 只跑校验，打印两项读数
```

**判据**：`catalog.json` 能解析成 JSON 对象，`probes` 有 63 条且 id 都是字符串，`safari` 与 `safariIos` 各 51 行且 version 都是字符串，每行的 `features` 恰好覆盖全部 63 个 probe id。`macos-availability.json` 的判据见下面「macOS 这一列的数据从哪来」一节里标着**判据**的那一段。任何一条不成立时 `validate-pages.py` 以 1 退出，打印文件路径与第一条不成立的判定，`publish-pages.sh` 随即停止，gh-pages 上不会出现半个站点。

### macOS 这一列的数据从哪来

`pages/macos-availability.json` 是人从 `developer.apple.com` 的 Safari 发布说明逐条抄的，脚本只负责读它、不负责生成。`pages/index.html` 把它和 `catalog.json` 一起 `fetch` 之后，用 `macosNames()` 把命中的版本区间映射成 macOS 名字。格式与校验规则：

- 顶层是 `releases` 对象，每个键是发布说明标题里的 Safari 版本（`18.2`），`macos` 数组的每一项必须在自己的 `quote` 里逐字出现。
- 校验命令：把每个 `macos` 名字拿去 `quote` 里 `in` 一遍，任何一条不成立就是抄错了。
- `macosNames()` 先去掉键末尾的 `.0`（`17.0` → `17`）再比对区间里的版本，两种写法都要保留：省略末尾 `.0` 与带安全更新号（`15.6.3` 落到 `15.6` 那个键）。命中回退时页面上显示的 macOS 名单来自相邻版本，与 `safari` 不同就说明这一行沿用了邻近版本的名单。
- Safari 15.1 与 15.3 在官方索引里没有发布说明条目，这两版在 JSON 里不存在，对应区间的 `macos` 为空数组。**不要为了填满而补写。**

**判据**：`releases` 有 23 个键，每个键去掉末尾 `.0` 后都在 `catalog.json` 的 `safari` 版本号里；每条 `macos` 是数组，名字都能在自己的 `quote` 里逐字找到。这两条与 `catalog.json` 的判据一起由 `packaging/validate-pages.py` 检查。

`--push` 会 `git push --force` 到 `$PAGES_REMOTE`（默认 `origin`）的 `gh-pages`；本仓库的 `origin` 是 HTTPS 且缺 workflow scope，必须用 `sshpush`。没有用户明确指示不要跑这一条。

## 十二、偏好 bundle 由设备编译

设置面板从「daemon 生成的平铺 plist」改成了「固定入口 plist + 偏好 bundle `WebKitOverridePrefs.bundle`」。入口 plist 顶层只有 `entry` 一个键（`cell=PSLinkCell`、`bundle=WebKitOverridePrefs`、`detail=WKORootListController`、`isController=True`），四页由 bundle 里的 ObjC 控制器渲染：

- L1 `WKORootListController`：运行状态、生效数量、总开关、管理应用列表入口、Polyfills 开关、诊断入口、重置设置。
- L2-A `WKOAppListController`：搜索、显示范围（全部应用／仅停用／仅浏览器）、浏览器优先加 A–Z 分组，点行进 L3。
- L3 `WKOAppDetailController`：单应用开关、「恢复默认」删键、包名、默认策略、名单命中、实际状态。
- L2-B `WKODiagnosticsController`：覆盖目录、JIT 与 WASM 自动生效、收录应用数、名单路径条数、框架屏蔽、请求头注入。

### 为什么主机与 CI 编不出来

缺的是 iOS SDK 与 ObjC 头文件，不是链接器问题。本机 `find / -maxdepth 4 -name "iPhoneOS*.sdk"` 没有任何结果，`clang -target arm64-apple-ios16.0 -isysroot /var/jb/usr/share/SDKs/iPhoneOS.sdk` 因此找不到 `Foundation` 与 `UIKit` 的头文件。`packaging/override/prefs/` 的源码只依赖 `UIKit` 与 `Foundation`，不用 `Preferences.framework`（设备的 SDK 里也没有这个框架），所以控制器基类必须在源码里裸声明。

### 唯一编译命令

```bash
clang -target arm64-apple-ios16.0 -dynamiclib \
  -isysroot /var/jb/usr/share/SDKs/iPhoneOS.sdk \
  -O1 -fobjc-arc \
  -framework Foundation -framework UIKit \
  -Wl,-undefined,dynamic_lookup \
  -o WebKitOverridePrefs \
  WKOPrefsModel.m WKORootListController.m WKOAppListController.m \
  WKOAppDetailController.m WKODiagnosticsController.m
```

源码位于 `packaging/override/prefs/`，产物 `packaging/override/prefs/WebKitOverridePrefs` 提交进仓库。这个目录与 `build-on-device.sh` 是打包资产的组成部分，由同一条交付链提供：若检出里还没有这个目录，`build-override-deb.sh` 第 1b 步会以「缺少 `packaging/override/prefs/<文件>`」失败，这是打包脚本尚未落地的表现，不是设备问题。

### 产物形态的实测判据

设备上 8 个能在设置里加载的偏好 bundle 全部是 **arm64e**，且都是 **fat**（两条切片，`cpusubtype` 分别为 `0x0` 与 `0x80000002`），**都带 `LC_CODE_SIGNATURE`**。拿 `PolyfillsPreferences` 逐字节读过头：magic 是 `0xcafebabe`，两条切片 `cputype` 都是 `0x0100000c`。

`-bundle` 也成立：主 agent 的实验产物 `wkoexp.bundle` 是 arm64 thin、`filetype = 8`（`MH_BUNDLE`），同样出现在设置里并能跳子页。所以「没有 `MH_BUNDLE` 先例」这条旧说法是错的。

据此，`build-override-deb.sh` 第 5 步只断言两条实证成立的属性：`cputype` 属于 arm64 家族（`0x0100000c` 或 `0x0200000c`），`filetype` 是 6 或 8。**不检查 `LC_CODE_SIGNATURE`**：真实可加载的产物带签名，检查它会把正确产物判失败。

签名与能否被 `Preferences` 的 `dlopen` 接受，只能在设备上打开设置页验证，任何主机侧断言都不能替代。

### `expected-sha256` 的更新方式

跑一次 `bash packaging/override/prefs/build-on-device.sh`：脚本负责 scp 源码到设备、在设备上按上面的命令编译、把产物回传、再重算 `expected-sha256`。不要手工填这个哈希。

### CI 只能校验哈希

`packaging/build-override-deb.sh` 第 1b 步比对 `expected-sha256`，不一致就 `die`。CI 没有 iOS SDK，编不出 bundle，只能确认提交进仓库的产物与记录的哈希一致。

## 判据速查

| 要判断的事 | 读什么 | 成立条件 |
| --- | --- | --- |
| 包能不能装 | `dpkg -s` 的 `Status` | `install ok installed` |
| 卸载是否干净 | `--purge` 两次的退出码与数据库 | 两次都 0，条目消失 |
| 第三方文件是否还原 | `sha256sum /var/jb/basebin/config.plist` | 等于安装前的值 |
| 守护进程是否活着 | `launchctl print` | `state = running` 且 `pid` 非零 |
| 名单是否生效 | `webkit-override-status` | 目标应用有标「命中」的行 |
| 覆盖是否被 dyld 采用 | 页面脚本回传四项 API | 四项全 `true` |
| 关闭是否彻底 | 同上 | 四项全 `false` |
| 回归是否跑完 | 脚本退出码与末行 | 0 且「失败 0 项」 |

任何一步拿不到读数就记为「未执行」，不要用历史读数顶替。
