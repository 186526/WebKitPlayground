# WebKit 覆盖层：安装手册

本手册写给另一个 agent，按顺序执行即可完成 `net.sunoaki.webkit-override` 的构建、安装与验收。每一步都给出命令与判据，判据不成立时停下，不要进入下一步。设备地址写成 `mobile@<设备地址>`，文中不改写具体地址。

## 一、前置条件

1. 设备已越狱，越狱类型为 Dopamine rootless，越狱根是 `/var/jb`。核对：

   ```bash
   ssh mobile@<设备地址> 'ls -l /var/jb'
   ```

   判据：`/var/jb` 存在并且是一个指向 preboot 下 procursus 目录的符号链接或目录。

2. 已安装 18.3 框架包，包名为 `net.sunoaki.custom-webkit` 或 `com.82flex.custom-webkit`（本包的 `Depends` 就是这两者取其一）。核对：

   ```bash
   ssh mobile@<设备地址> 'dpkg -s net.sunoaki.custom-webkit 2>/dev/null | grep ^Status || dpkg -s com.82flex.custom-webkit 2>/dev/null | grep ^Status'
   ```

   判据：其中一条输出 `Status: install ok installed`。

3. 已安装 `preferenceloader`。核对：

   ```bash
   ssh mobile@<设备地址> 'dpkg -s preferenceloader | grep ^Status'
   ```

   判据：输出 `Status: install ok installed`。没有 `preferenceloader` 时设置面板不会出现。

## 二、取包

在仓库根执行构建脚本，`--out` 指向一个目录：

```bash
cd WebKitPlayground
bash packaging/build-override-deb.sh --out <目录>
```

判据：退出码 0，脚本末行打印 `包：<目录>/net.sunoaki.webkit-override_<version>_iphoneos-arm64.deb`。构建脚本十步都带断言，任何一步失败都会打印是哪一步，不要跳过。

## 三、装到设备

口令只能从 `/home/real186/project/ipad-pro-m2/.env` 的 `$IPAD_SUDO_PASSWORD` 取，不得写进任何文件、命令历史以外的位置或本手册。先在当前 shell 读出它：

```bash
set -a; . /home/real186/project/ipad-pro-m2/.env; set +a
```

再把包拷到设备并安装：

```bash
scp <目录>/net.sunoaki.webkit-override_<version>_iphoneos-arm64.deb mobile@<设备地址>:/tmp/
ssh mobile@<设备地址> 'echo "$IPAD_SUDO_PASSWORD" | sudo -S -p "" dpkg -i /tmp/net.sunoaki.webkit-override_<version>_iphoneos-arm64.deb'
```

装完立即生效，不需要重启，也不需要重新越狱。`postinst` 会建目录、备份 `basebin/config.plist`、建 `/usr/lib` 镜像链接、写 Polyfills 默认值、扫描应用、初始化偏好、应用一次名单、拉起守护进程。

## 四、装完必做的三项读数

### 1. 包状态

```bash
ssh mobile@<设备地址> 'dpkg -s net.sunoaki.webkit-override | grep ^Status'
```

判据：`Status: install ok installed`。出现 `reinstreq` 是半装状态，先 `dpkg -r` 再重装，或执行 `dpkg --configure -a`。

### 2. 运行状态

```bash
ssh mobile@<设备地址> 'echo "$IPAD_SUDO_PASSWORD" | sudo -S -p "" /var/jb/usr/libexec/sunoaki/webkit-override-status'
```

前五行五个字段的含义：

- `总开关：开` 表示总开关处于启用状态。
- `运行状态：正常生效` 表示覆盖目录存在且 `DisableJBFrameworkPath` 为 false；`运行状态：已停用（全部回到系统 16.1）` 表示 `DisableJBFrameworkPath` 为 true，所有应用回到系统 16.1。
- `DisableJBFrameworkPath：False` 表示框架路径覆盖打开；`True` 表示关闭。
- `名单条目数` 是写进 `UISearchPathProcesses` 的路径条数，默认全量时约 400。
- `应用数：<n>，生效：<m>，显式关闭：<k>` 分别给出收录应用数、当前生效数、被显式停用数。

判据：总开关为开、运行状态为正常生效、`DisableJBFrameworkPath：False`、名单条目数大于 0。

### 3. 偏好 bundle 在位

```bash
ssh mobile@<设备地址> 'ls -la /var/jb/Library/PreferenceBundles/WebKitOverridePrefs.bundle/'
```

判据：目录里有两个文件，即编译产物 `WebKitOverridePrefs` 与 `Info.plist`。

## 五、设置面板验收

打开「设置」→「WebKit 覆盖」，逐项确认：

1. 四页都能进入：L1 根页、L2-A 应用列表、L3 单应用详情、L2-B 诊断页。
2. L1 的「运行状态」与「生效数量」是实时值，与第四节 `webkit-override-status` 的读数一致。
3. L2-A 能搜索应用名，能切换显示范围（全部应用／仅停用／仅浏览器），浏览器排在前面并按 A–Z 分组。
4. L3 能写 `apps` 偏好域，停用某个应用后该行的实际状态变为停用，「恢复默认」能删除该应用的键、让它回到默认启用。
5. L2-B 六项都读到真值：覆盖目录、JIT 与 WASM 自动生效、收录应用数、名单路径条数、框架屏蔽、请求头注入。

改完开关后要重新打开对应应用才生效，已经运行的进程不会中途换框架。

## 六、回滚

卸载保留基线，方便重装续用：

```bash
ssh mobile@<设备地址> 'echo "$IPAD_SUDO_PASSWORD" | sudo -S -p "" dpkg -r net.sunoaki.webkit-override'
```

全删：

```bash
ssh mobile@<设备地址> 'echo "$IPAD_SUDO_PASSWORD" | sudo -S -p "" dpkg --purge net.sunoaki.webkit-override'
```

`postrm` 会先比对 `basebin-config.plist.sha256`，一致就把备份逐字节写回 `basebin/config.plist`，即把 `DisableJBFrameworkPath` 与 `UISearchPathProcesses` 两个键还原到安装前的状态；校验失败则退化为只删除本包写过的两个键，不碰其它键。`--purge` 连跑两次都必须返回 0。

## 七、验收标准：页面真的渲染了才算成功

唯一的判据是页面里的脚本回传，不是「进程活着」，也不是 helper 数量。

1. 在主机上起一个只回一页 HTML 的服务，绑定 `0.0.0.0`：

   ```bash
   python3 -m http.server 8125 --bind 0.0.0.0 --directory <页面目录>
   ```

2. 页面脚本探测四个 API，并把布尔结果 `POST` 回服务端：

   ```javascript
   const checks = {
     promiseWithResolvers: typeof Promise.withResolvers === 'function',
     objectGroupBy: typeof Object.groupBy === 'function',
     arrayFromAsync: typeof Array.fromAsync === 'function',
     regexpEscape: typeof RegExp.escape === 'function',
   };
   fetch('/result', { method: 'POST', body: JSON.stringify(checks) });
   ```

3. 判据：服务端日志收到四项全 `true`。四个 API 在 16.1 上全 `false`，在 18.3 上全 `true`；收到四个 `true` 才算覆盖生效。

## 八、已知限制

- Safari 无法从命令行导航：`uiopen --url` 单独使用时 URL 一律交给 Chrome。验证 Safari 的渲染只能由人在地址栏输入地址。
- `uiopen --path /Applications/MobileSafari.app` 只把 Safari 拉到前台，不触发导航。
- 覆盖开启时，Chrome 的 UI 进程会出现 18.3 与 16.1 两代框架并存，这是已知的混代形态，与 WebContent helper 使用 18.3 是两件事。

## 九、故障排查

| 现象 | 先查什么 | 处置 |
| --- | --- | --- |
| 设置里看不到入口 | `ls /var/jb/Library/PreferenceLoader/Preferences/net.sunoaki.webkit-override.plist`；该 plist 的 `entry.bundle` 是否为 `WebKitOverridePrefs` | 执行 `uicache -a`，再确认入口 plist 与 `WebKitOverridePrefs.bundle` 都在位 |
| 页面打不开或白屏 | 先跑 `webkit-override-status`，看运行状态与名单条数 | 名单条数为 0 说明所有应用被显式停用，去 L3 恢复默认或打开总开关 |
| 某个 App 崩溃 | 该 App 是否加载了 18.3 框架 | 在 L3 把它停用，杀掉后重开该 App |
| `DisableJBFrameworkPath` 为 true 但用户没关总开关 | `webkit-override-status` 的「显式关闭」数是否等于收录应用数 | 相等说明所有应用都被显式关掉、名单为空，在 L3 恢复默认 |
| 守护进程没起来 | `launchctl print user/501/net.sunoaki.webkit-override-sync` | `state = running` 且 `pid` 非零；日志在 `/var/jb/var/log/sunoaki-webkit-override.log` |

## 十、禁止事项

1. 不要直接覆盖 `/var/jb/basebin/` 下的任何二进制。那些文件的 code directory 哈希写在 `basebin.tc` 的 trustcache 白名单里，换掉内容即失去执行许可；`systemhook.dylib` 尤其致命，覆盖后每个新进程都会在 dyld 阶段被 `SIGKILL`，连 `sshd` 都起不来，只能重新越狱。
2. 要换 basebin 库，唯一安全的做法是替换 `Dopamine.app` 里的 `basebin.tar` 后重新越狱，不在运行中的系统上直接覆盖文件。
3. 本手册与构建脚本不写入口令。口令只从 `/home/real186/project/ipad-pro-m2/.env` 的 `$IPAD_SUDO_PASSWORD` 读取。
