# gen/dyld 的 25600 字节签名体：设备实测复现与字段归属

本文回答一个问题：Dopamine 给 `/var/jb/basebin/gen/dyld` 签名时，`LC_CODE_SIGNATURE` 的 `datasize` 为什么是 25600，而 `ldid -S` 只有 7744 左右。答案是 Security.framework 的签名器会预留 18000 字节空位并按 16 字节对齐，这条规则已在设备上用 806 个签名校验。

全部读数来自 2026-12-03 对 iPad Pro 11 英寸 M2（`iPad14,4`）、iPadOS 16.1（20B82）、Dopamine 3.0.13 rootless 的实测，设备地址 `192.168.2.136`，越狱根 `/var/jb`。本轮以 `mobile` 身份运行，未取得 root，未替换 `/var/jb/basebin` 下的任何文件，所有中间产物写在 `/var/jb/tmp/rs1/` 与 `/tmp/rs1/`，没有重启。

证据按本仓库既有三档标注，定义与 `docs/ios16-launchd-xpc-resolution-gap.md` 一致：**已确证**指有设备读数原文或可用本文命令复现；**有源码支撑**指能指出代码位置但没有设备读数；**假设**指只有间接证据。一条论断的强度取它最弱的一环。

---

## 一、25600 由哪三部分组成

对现行 `/var/jb/basebin/gen/dyld`（974016 字节）读超级块，`dataoff=948416`、`datasize=25600`：

```
slot 0x0      off=28    magic=fade0c02  len=7559   CodeDirectory
slot 0x10000  off=7587  magic=fade0b01  len=8      CMS（空占位）
超级块头 + 2 个条目                          28
```

三部分相加是 7595，剩余 18005 字节全部为零。逐字节核对过：`set(data[base+7595:base+25600]) == {0}` 成立，末尾 32 字节也是零，与文件自身的尾部填充无法区分。

因此 25600 里没有任何 CMS 内容，也没有 entitlements 槽与 Requirements 槽。`slot 0x10000` 那 8 字节是 `fade0b0100000008`，即 `CSMAGIC_BLOBWRAPPER` 的空壳，ad-hoc 签名不携带证书，这正是它的标准形态。

**这一步是已确证**，读数为上面三行原文。

## 二、CodeDirectory 各字段

同一个签名体的 CodeDirectory：

| 字段 | 值 |
| --- | --- |
| `version` | `0x20400` |
| `flags` | `0x2`（`CS_ADHOC`） |
| `identifier` | `com.apple.dyld` |
| `nSpecialSlots` | 1 |
| `nCodeSlots` | 232 |
| `codeLimit` | 948416 |
| `hashSize` / `hashType` | 32 / 2（SHA-256） |
| `pageSize` | 2^12 |

`codeLimit` 等于 `dataoff`，说明签名覆盖签名体之前的全部 948416 字节。本文件 `nSpecialSlots=1`，唯一那个特殊槽是 `slot -1`，取值为 `1db6dc7b7c75f068…`，与出厂 `dyld.orig` 的 `slot -1` 逐字节相同。出厂签名另有一个 `slot -2`（`987920904eab650e…`），本文件没有这个槽，`nSpecialSlots` 从 2 降到 1 正是少了它。按 CodeDirectory 的负索引惯例编号，不按「第几个」计数。

**这一步是已确证**，字段由 `inspect-signature.py` 直接读出。

## 三、18005 字节的填充从哪里来

尺寸不是常量，而是

```
datasize = align16(superblob_length + 18000)
```

`7595 + 18000 = 25595`，向上取整到 16 的倍数得 25600。同一条规则解释出厂 `dyld.orig` 的签名：`7274 + 18000 = 25274`，向上取整得 25280，与设备读数一致。

identifier 只通过改变超级块长度影响结果：

| identifier | 超级块 | datasize |
| --- | --- | --- |
| `a` | 7582 | 25584 |
| `com.apple.dyld` | 7595 | 25600 |
| `bbbb` | 7585 | 25600 |
| 48 个字符 | 7629 | 25632 |

用 `verify-padding.py` 对设备上 806 个带签名的文件跑同一条规则，覆盖 `/usr/lib`、`/usr/bin`、`/usr/sbin`、`System/Library/Frameworks`、`System/Library/PrivateFrameworks` 与 `MobileSafari.app`，**806 个全部成立，0 个例外**。这 806 个全部是 Apple 出厂签名：六个根目录对 `mobile` 均不可写，逐文件读 mtime，2026-11-01 之后被修改过的数量为 0，identifier 里也没有脚本产物的标识；本目录脚本签出的文件都在 `/var/jb/tmp` 与 `/tmp` 下，不在采样路径内。因此这 806 个样本证明的是 Apple 的签名器符合同一条规则，本目录脚本是否符合同一条规则由第五节的产物另行证明。

**这一步是已确证**：806 个样本的读数在设备上可重跑。18000 这个常数本身的来由**是假设**——签名器源码不在本仓库，本文只给出实测规律，不解释它为什么取 18000。

## 四、`ldid` 为什么给不出 25600

`ldid -S` 对同一个 949006 字节的合并产物签出 `dataoff=949008 datasize=7744`，超级块 7729，填充 15 字节。`dataoff` 恒等于合并后的长度，所以这一行是 949006 加对齐，948416 属于 948414 那一行。`ldid` 用文件的 basename 作 identifier，所以要固定一个名字才能比较；把文件改名为 `l1` 再签，`datasize` 就变成 7728、填充 1 字节，差值正是 identifier 长度差。Security.framework 那一份的 identifier 是 `com.apple.dyld`，按同样长度比较，两者的差距仍然全在预留空位。

两条签名还有一个结构性差异：`ldid` 会写一个 120 字节的 Requirements 槽，Security.framework 这一份没有 Requirements 槽，特殊槽只有 1 个。所以两者的槽表本身就不相同，不只是填充长度不同。

两者签出的 CodeDirectory 版本、哈希算法、页面大小都相同，所以差异可以精确归到「填充」这一项，与哈希内容无关。`ldid` 的产物本身可用，只是尺寸不是 Dopamine 现场那一份。

**这一步是已确证**，`ldid -S` 的读数在同一设备上取得。

## 五、逐字节复现现行的 gen/dyld

`basebin_generate_internal()` 依次做四件事：复制 `dyld.orig`、调用 `apply_dyld_patch`、用 `MachOMerger` 合并 dyldhook、调用 `resign_file`。四步全部复现后，产物与设备上现行文件相同：

```
work=/var/jb/tmp/rs1
scripts=/var/jb/tmp/basebin-resign     # where tools/basebin-resign/ was copied
mkdir -p $work && cd $work
cp /var/jb/basebin/gen/dyld.orig dyld.inflight
python3 $scripts/patch_dyld.py dyld.inflight DOPA3.0.13
/var/jb/basebin/MachOMerger dyld.inflight /var/jb/basebin/dyldhook_merge.arm64e.iOS16-17.dylib dyld.inflight
python3 $scripts/seccodesign.py dyld.inflight com.apple.dyld 1
```

`$scripts` 指到 `tools/basebin-resign/` 那份拷贝，所有脚本都用绝对路径调用，因此在任意工作目录下都能执行；`mkdir -p $work` 保证 `cd $work` 不会失败。`tools/basebin-resign/reproduce.sh` 是同一套四步，脚本位置由 `$(dirname "$0")` 自行解析。两份配方的写法以 `tools/basebin-resign/README.md` 为准，改动时同步修改。

结果 974016 字节，sha256 `486620f0c5ce26e602f0155412375d9c9d564f10b014fee2c369cd58e55751ba`，与 `/var/jb/basebin/gen/dyld` 的 sha256 相同。

两代钩子对应两套正确读数，不能混说：

| 钩子 | 合并后 | 签名后 | sha256 |
| --- | --- | --- | --- |
| `dyldhook_merge.arm64e.iOS16-17.dylib` 74352 字节（3.0.13 出厂） | 948414 | 974016 | `486620f0c5ce26e6…` |
| 同名文件 75952 字节（打补丁树） | 949006 | 974608 | `6920d1ddecc00d6a…` |

任务里给的坐标 `dataoff=949008`、`datasize=25600` 属于第二行：`949008 + 25600 = 974608`。它与第一行的 `948416 + 25600 = 974016` 是两个钩子版本各自自洽的结果，不是同一个文件的两组读数。

`patch_dyld.py` 只改内容、不改长度，所以有无这一步不影响两个长度，只影响哈希：

| 钩子 | 补丁 | 合并后 | 签名后 | sha256 前缀 |
| --- | --- | --- | --- | --- |
| 74352 | 跳过 | 948414 | 974016 | `224ebff73bbc629d` |
| 74352 | 执行 | 948414 | 974016 | `486620f0c5ce26e6` |
| 75952 | 跳过 | 949006 | 974608 | `b4c8519784e1ae89` |
| 75952 | 执行 | 949006 | 974608 | `6920d1ddecc00d6a` |

因此只比长度无法区分补丁是否执行过，校验必须带 sha256。

**这一步是已确证**，四行读数均为本轮在设备上的实跑结果。

`preserveMetadata` 取真或取假，对这个镜像产出完全相同（`cmp` 无差异）。原因是合并产物在签名前不带签名，没有 identifier、Requirements、entitlements 或资源规则可供保留，掩码实际不起作用。

## 六、C 版工具与设备上的两条约束

`tools/basebin-resign/src/seccodesign.c` 与 Python 版调用同一套 SPI，区别只在于显式声明。先把 `$scripts/src/seccodesign.c` 拷到工作目录，再就地编译：

```
work=/var/jb/tmp/rs1
scripts=/var/jb/tmp/basebin-resign     # where tools/basebin-resign/ was copied
mkdir -p $work && cd $work
cp $scripts/src/seccodesign.c .
/var/jb/usr/bin/clang -arch arm64e -mios-version-min=16.0 \
    -isysroot /var/jb/usr/share/SDKs/iPhoneOS.sdk \
    -O1 -Wall -o seccodesignc seccodesign.c \
    -framework CoreFoundation -framework Security
```

产物 51616 字节，`cpusubtype=0x80000002`，是 arm64e PAC-ABI。上面第五节的四行读数中，签名这一步由这个 C 版程序完成。

两条约束各自用单变量隔离过：

- **`/tmp` 不可执行。** 同一个已签名二进制放在 `/var/jb/tmp/rs1/` 运行，打印 usage 并返回 0；复制到 `/tmp/rs1/` 运行，被 `Killed: 9`，返回 137。因此构建与运行都必须放在 `/var/jb` 下。
- **自建二进制需要先签名。** `ldid -S` 之后即可运行；`jbctl trustcache add` 要求 root，对这个二进制不是必需的。

两条都是**已确证**，对照实验中除所在目录外没有第二个变量。

## 七、未验证

- 以 `root` 运行 `seccodesignc` 未执行。本文所有读数都以 `mobile` 身份取得。
- 806 个样本只覆盖第六节列出的那些目录，是这台设备上的测量，不是对全部 Darwin 平台的论断。
- `+18000` 只是实测规律，签名器里决定该常数的代码不在本仓库，本文不解释其取值依据。
- 签名体写入后没有在设备上加载该 `dyld`，也没有替换 `/var/jb/basebin/gen/dyld`。本文只核对字节与字段，不涉及加载行为。

工具源码与可复跑脚本在 `WebKitPlayground/tools/basebin-resign/`，使用说明见该目录 `README.md`。
