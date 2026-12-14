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
# 拒绝：空值、相对路径、物理路径是根目录（/、//、/tmp/..、指向 / 的链接）、
# 物理路径只有一层目录（/tmp、/home）、仓库根与 $HOME 本身及其上级目录、以及
# 只有靠符号链接才落进 $HOME 的写法。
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
# 少拒绝：内核遇到缺失组件就停在那里、什么也不删，而缺失组件不可能是符号
# 链接，所以两个工具对已存在的前缀给出同一个答案。

sim_root_reject() {
  if [ "$3" = "$1" ]; then
    printf "拒绝 SIM_ROOT='%s'：%s\n" "$1" "$2" >&2
  else
    printf "拒绝 SIM_ROOT='%s'（解析为 '%s'）：%s\n" "$1" "$3" "$2" >&2
  fi
}

# 内核会走到的物理路径。
#
# 按 `/` 切段逐段前进：`.` 与空段跳过，`..` 把当前物理路径回退一段，其余组件
# 先与当前路径拼接，存在（含悬空链接）就 `cd ... && pwd -P` 让内核跟随链接，
# 不存在就保留字面拼接。`..` 的每次回退都作用在已经解析过的路径上，所以和内核
# 在同一位置取父目录。
#
# 只看 `${rest%%/*}` 与 `${rest#*/}` 两种截取，不做单词切分，值里带 `*` 或
# 空格时不会被宿主的目录或词法规则改写。命令替换放在 if 里，`cd` 失败
# （悬空链接、链接环）不会触发 `set -e`。
sim_root_physical() {
  local rest=$1 component current=/ next resolved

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
        current=${current%/*}
        if [ -z "$current" ]; then
          current=/
        elif [ "${current#/}" != "$current" ]; then
          current=/${current#/}
        fi
        ;;
      *)
        # 当前位置是根时直接拼成 /<组件>，否则拼成 <当前位置>/<组件>：只拼一次
        # 斜杠，避免 / + /tmp 得到 //tmp 这种与 pwd -P 的写法不一致的结果。
        if [ "$current" = "/" ]; then
          next=/$component
        else
          next=$current/$component
        fi
        if [ -e "$next" ] || [ -L "$next" ]; then
          if resolved=$(cd "$next" && pwd -P); then
            current=$resolved
          else
            current=$next
          fi
        else
          current=$next
        fi
        ;;
    esac
  done

  printf '%s\n' "$current"
}

# 调用方原样写下的值的字面规范化：丢掉空段与 `.`，`..` 按字面回退一段。只用于
# 判断「是不是字面就写在 $HOME 里」，不参与任何其它比较。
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
  local physical typed repo_root home_root home_lexical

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

  physical=$(sim_root_physical "$value")
  typed=$(sim_root_lexical "$value")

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
