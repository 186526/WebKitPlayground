# 被 source，不单独执行。套件删掉 SIM_ROOT 整棵树之前用它拒绝那些一旦传错
# 就会删到宿主的取值，并把被拒绝的原值打进 stderr。
#
#   . "$HERE/sim-root-guard.sh"
#   require_safe_sim_root "$SIM_ROOT" || exit 1
#
# 只用 bash 内建与字符串展开，所以 bash 与 Python 测试都能在不装 dpkg、不跑
# unshare、不需要 deb 的情况下直接 source 它。展开里不出现数组：macOS 自带的
# bash 3.2 在 `set -u` 下读空数组会被当成未定义变量，而套件的测试在
# build-webkit.yml 的 macOS runner 上跑。
#
# 判据只对一条路径下结论：内核实际会走到的物理路径。做法是按组件逐个前进，
# 每到一个已存在的组件就 `cd ... && pwd -P` 一次，`..` 作用在解析之后的路径上。
# 先按字面折叠 `..` 再解析是不行的：符号链接后面跟 `..` 时，字面折叠与内核
# 给出的位置不同（链接指向更深的位置时尤其明显），判据放行的那一刻，rm -rf
# 删的是另一个目录。
#
# 判据拒绝两类会顺着链接删到别处的写法：取值本身是符号链接，以及取值里有一个
# `..` 落在符号链接之后。
#
# 第一类是链接本身。packaging/test-override-deb.sh:55 的 `rm -rf "$SIM_ROOT"`
# 遇到带尾斜杠的写法会把链接目标整棵树清空：GNU coreutils 9.12 实测
# `rm -rf lib` 只删链接、目标内容原样保留，`rm -rf lib/` 与 `rm -rf lib//`
# 却返回 0 并删掉目标里的每个文件。Linux 的 /bin、/lib、/lib64、/sbin 都指向
# /usr/*，所以只按解析结果判断会让 `SIM_ROOT=/lib/` 清空 /usr/lib。拒绝信息沿用
# scripts/uninstall-webkit-override.sh 与 scripts/install-webkit-override.sh 里
# 同一句 "is a symlink; refusing to follow it"。
#
# 第二类是链接之后的 `..`。同一个 rm 对 `lib/../lib`（`lib -> usr/lib`）返回 0
# 并清空 usr/lib，链接本身还在：字面折叠把它读成 `/lib`，内核先跟随链接再退一段，
# 读成 `/usr/lib`，两者是不同的目录。`/lib/../lib` 恰好不触发上面两条规则——它
# 本身不是链接，解析结果 /usr/lib 也是两层——所以这条需要单独的比较。
# sim_root_crossing 对同一段前缀同时走字面与物理两遍，每处理一个 `..` 比较两边
# 回退到的目录，不同就拒绝，拒绝信息同时写出两个目录。比较是无条件的：跨过链接的
# `..` 落在 /usr/lib 这种既不是根、也不是仓库根与 $HOME 的地方，所以不能只在落点
# 敏感的位置上拒绝，那样会放过同一类删除。
#
# 无条件比较之所以不会误伤套件自己的默认值，是因为默认值里不含链接：套件用
# `pwd -P` 拼 HERE（packaging/test-override-deb.sh:20），默认值的 `..` 只做字面
# 回退，两条读数逐段相同。把整个取值拿去做字面与物理的比较也能拒绝同一批写法，
# 但它同时会拒绝任何落在链接下面的合法路径，包括调用方自己的临时目录（macOS 的
# /var -> private/var），所以判据只在 `..` 处比较。
#
# 拒绝：空值、相对路径、本身是符号链接（含尾斜杠写法）、`..` 落在链接之后、
# 物理路径是根目录（/、//、/tmp/..、指向 / 的链接）、物理路径只有一层目录
# （/tmp、/home）、仓库根与 $HOME 本身及其上级目录、以及只有靠符号链接才落进
# $HOME 的写法。
# 接受：$HERE/../../.tmp/override-sim 这个默认值、/tmp/<x>/sim 这类至少两层、
# 且物理上不落在仓库根或 $HOME 的「本身或上级」的绝对路径。
#
# $HOME 之内只额外拒绝「靠链接才落进来」的写法，不拒绝字面就写在里面的路径：
# 套件的默认值（检出的 .tmp/override-sim）与 CI 的 runner.temp 都是这种字面
# 路径，一律拒绝会让两者都跑不起来。这一项需要知道调用方原样写了什么，
# sim_root_lexical 只为它服务，绝不参与仓库根与根目录的比较。
#
# 不存在的路径按已存在的前缀解析，剩下的部分按字面拼接。套件在调用判据之后才
# 建 SIM_ROOT，默认值通常还不存在，所以判据不能要求目录已存在。这样处理不会
# 少拒绝：内核遇到缺失组件就停在那里、什么也不删，而缺失组件在判据执行的这个
# 时刻不可能是符号链接，所以两个工具对已存在的前缀给出同一个答案。这个判断只
# 在检查的那一刻成立，判据是一次笔误检查，不防范另一个进程在检查之后把缺失的
# 组件换成符号链接，也不防范并发改写路径。

sim_root_reject() {
  if [ "$3" = "$1" ]; then
    printf "拒绝 SIM_ROOT='%s'：%s\n" "$1" "$2" >&2
  else
    printf "拒绝 SIM_ROOT='%s'（解析为 '%s'）：%s\n" "$1" "$3" "$2" >&2
  fi
}

# 去掉尾部斜杠，重复的也去干净：/lib/ 与 /lib// 都变成 /lib，/ 保持 /。
#
# 这一步必须先于符号链接判断：`[ -L "/lib/" ]` 会顺着尾斜杠解析到目标目录，
# 对链接本身给出否定答案，而 `rm -rf /lib/` 删的正是目标里的内容。
sim_root_strip_slashes() {
  local value=$1
  while [ "${#value}" -gt 1 ] && [ "${value%/}" != "$value" ]; do
    value=${value%/}
  done
  printf '%s\n' "$value"
}

# 路径的父目录；根目录的父目录仍是根。
sim_root_parent() {
  local parent=${1%/*}
  if [ -z "$parent" ]; then
    printf '/\n'
  elif [ "${parent#/}" != "$parent" ]; then
    printf '%s\n' "$parent"
  else
    printf '/%s\n' "$parent"
  fi
}

# 把组件拼到当前位置上。当前位置是根时直接拼成 /<组件>，否则拼成
# <当前位置>/<组件>：只拼一次斜杠，避免 / + /tmp 得到 //tmp 这种与 pwd -P
# 的写法不一致的结果。
sim_root_child() {
  if [ "$1" = "/" ]; then
    printf '/%s\n' "$2"
  else
    printf '%s/%s\n' "$1" "$2"
  fi
}

# 让内核解析一个已经拼好的路径：存在（含悬空链接）就 `cd ... && pwd -P`，
# 不存在或 `cd` 失败（悬空链接、链接环、路径经过普通文件）都原样返回。
#
# `cd` 放在 if 里，失败不会触发 `set -e`；它的报错信息也在这里丢掉，判据放行时
# stderr 必须是空的。
sim_root_follow() {
  local path=$1 resolved
  if [ -e "$path" ] || [ -L "$path" ]; then
    if resolved=$(cd "$path" 2>/dev/null && pwd -P); then
      printf '%s\n' "$resolved"
      return 0
    fi
  fi
  printf '%s\n' "$path"
}

# 内核会走到的物理路径。
#
# 按 `/` 切段逐段前进：`.` 与空段跳过，`..` 把当前物理路径回退一段，其余组件
# 先拼到当前位置上再交给内核解析，所以链接在这里就被跟随。`..` 的每次回退都作用
# 在已经解析过的路径上，和内核在同一位置取父目录。
#
# 只看 `${rest%%/*}` 与 `${rest#*/}` 两种截取，不做单词切分，值里带 `*` 或
# 空格时不会被宿主的目录或词法规则改写。
sim_root_physical() {
  local rest=$1 component current=/

  while [ "${rest#/}" != "$rest" ]; do
    rest=${rest#/}
  done

  while [ -n "$rest" ]; do
    case $rest in
      */*) component=${rest%%/*}; rest=${rest#*/} ;;
      *) component=$rest; rest= ;;
    esac
    case $component in
      ''|.) ;;
      ..) current=$(sim_root_parent "$current") ;;
      *) current=$(sim_root_follow "$(sim_root_child "$current" "$component")") ;;
    esac
  done

  printf '%s\n' "$current"
}

# 有没有一个 `..` 落在符号链接后面。
#
# 同一段前缀走两遍：lexical 只做字面拼接与回退，physical 每步都跟随链接。每次
# 处理到 `..` 就回退两个游标并比较，不同说明内核从调用方没写过的目录里退出来，
# 而 rm -rf 删的是内核那一条。
#
# 只在这里比较、不比较整个取值：整值比较会拒绝任何落在链接下面的合法路径，包括
# 调用方自己的临时目录（macOS 的 /var -> private/var）；这条规则只该在 `..` 真的
# 跨过链接时才开口。
#
# 有跨越时打印 `<字面>|<物理>` 并返回 0，没有则返回 1 且不打印。打印的是两条
# 读数在跨越那一刻各自退到的目录，也就是内核从哪儿退出来、字面折叠又从哪儿退出来：
# `lib/../lib` 打印 `lib|usr`（绝对路径是 `/lib|/usr`）。不打印两条读数走完整段
# 之后的落点：链接指向同级目录时（`work -> real` 这种）两个落点会拼成同一个字符串，
# 拒绝信息就看不出是哪一步分了岔。
sim_root_crossing() {
  local rest=$1 component lexical=/ physical=/

  while [ "${rest#/}" != "$rest" ]; do
    rest=${rest#/}
  done

  while [ -n "$rest" ]; do
    case $rest in
      */*) component=${rest%%/*}; rest=${rest#*/} ;;
      *) component=$rest; rest= ;;
    esac
    case $component in
      ''|.) ;;
      ..)
        lexical=$(sim_root_parent "$lexical")
        physical=$(sim_root_parent "$physical")
        if [ "$lexical" != "$physical" ]; then
          printf '%s|%s\n' "$lexical" "$physical"
          return 0
        fi
        ;;
      *)
        lexical=$(sim_root_child "$lexical" "$component")
        physical=$(sim_root_follow "$(sim_root_child "$physical" "$component")")
        ;;
    esac
  done

  return 1
}

# 字面规范化：丢掉空段与 `.`，`..` 按字面回退一段。只用于判断「是不是字面就
# 写在 $HOME 里」，不参与任何其它比较。
sim_root_lexical() {
  local rest=$1 component result=
  while [ -n "$rest" ]; do
    case $rest in
      */*) component=${rest%%/*}; rest=${rest#*/} ;;
      *) component=$rest; rest= ;;
    esac
    case $component in
      ''|.) ;;
      ..) result=${result%/*} ;;
      *) result=$result/$component ;;
    esac
  done
  printf '%s\n' "$result"
}

require_safe_sim_root() {
  local value=${1-}
  local stripped physical typed repo_root home_root home_lexical crossing

  if [ -z "$value" ]; then
    sim_root_reject "$value" "值为空" "$value"
    return 1
  fi
  case $value in
    /*) ;;
    *)
      sim_root_reject "$value" "不是绝对路径" "$value"
      return 1
      ;;
  esac

  stripped=$(sim_root_strip_slashes "$value")

  if [ -L "$stripped" ]; then
    sim_root_reject "$value" "is a symlink; refusing to follow it" "$stripped"
    return 1
  fi

  if crossing=$(sim_root_crossing "$stripped"); then
    sim_root_reject "$value" \
      "a .. component after a symlink reaches '${crossing#*|}', but folding it literally reaches '${crossing%%|*}'" \
      "$stripped"
    return 1
  fi

  physical=$(sim_root_physical "$stripped")
  typed=$(sim_root_lexical "$stripped")

  if [ "$physical" = "/" ]; then
    sim_root_reject "$value" "规范化之后是根目录" "$physical"
    return 1
  fi
  case $physical in
    /*/*) ;;
    *)
      sim_root_reject "$value" "只有一层目录，删除它会清空一个顶层目录" "$physical"
      return 1
      ;;
  esac

  repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
  case $repo_root in
    "$physical"|"$physical"/*)
      sim_root_reject "$value" "与仓库根相同或是它的上级目录" "$physical"
      return 1
      ;;
  esac

  if [ -n "${HOME:-}" ] && [ -d "$HOME" ]; then
    home_root=$(cd "$HOME" && pwd -P)
    home_lexical=$(sim_root_lexical "$HOME")
    case $home_root in
      "$physical"|"$physical"/*)
        sim_root_reject "$value" "与 \$HOME 相同或是它的上级目录" "$physical"
        return 1
        ;;
    esac
    # 物理路径落在 $HOME 里面：只有原样写法也落在 $HOME 里（两种拼写都算，
    # $HOME 自己带符号链接时 macOS 是 /var -> /private/var）才放行。原样写法
    # 在外面而物理路径在里面，正是符号链接加 `..` 隐藏删除位置的那种输入。
    case $physical in
      "$home_root"/*)
        case $typed in
          "$home_root"/*|"$home_lexical"/*) ;;
          *)
            sim_root_reject "$value" "经符号链接解析后落进 \$HOME" "$physical"
            return 1
            ;;
        esac
        ;;
    esac
  fi

  return 0
}
