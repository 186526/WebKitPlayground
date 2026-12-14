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
# 拒绝：空值、相对路径、规范化之后是根目录（/、//、/tmp/..、指向 / 的链接）、
# 只有一层目录的路径（/tmp、/home）、仓库根与 $HOME 本身及其上级目录、以及
# 解析之后落进 $HOME 而字面值不在其中的路径。
# 接受：$HERE/../../.tmp/override-sim 这个默认值、/tmp/<x>/sim 这类至少两层、
# 又不包含仓库根或 $HOME 的绝对路径。`..` 在路径中间照常参与规范化。
#
# 仓库根与 $HOME 用 `pwd -P` 取物理路径，所以规范化之后的值也要解析一次再比：
# 只按字面比较时，指向检出的符号链接会被放行，而随后的 rm -rf 会沿着链接删到
# 真正的目录。
#
# $HOME 之内只额外拒绝「靠链接才落进来」的写法，不拒绝字面就写在里面的路径：
# 套件的默认值（检出的 .tmp/override-sim）与 CI 的 runner.temp 都是这种字面
# 路径，一律拒绝会让两者都跑不起来。

sim_root_reject() {
  if [ "$3" = "$1" ]; then
    printf "拒绝 SIM_ROOT='%s'：%s\n" "$1" "$2" >&2
  else
    printf "拒绝 SIM_ROOT='%s'（解析为 '%s'）：%s\n" "$1" "$3" "$2" >&2
  fi
}

# 规范化只做字面运算：丢掉空段与 `.`，`..` 回退一段，已经在根目录时留在根目录。
# 只看 `${rest%%/*}` 与 `${rest#*/}` 两种截取，不对变量做单词切分，所以值里带
# `*` 或空格时不会被宿主的目录或词法规则改写。
sim_root_lexical() {
  local rest=${1#/} component result
  result=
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

# 字面结果再解析一次，交给内核跟随符号链接。解析只在目录存在时做，不存在的值
# 无从解析，保留字面结果。命令替换放在 if 里，`cd` 失败不会触发 `set -e`。
sim_root_resolve() {
  local lexical
  lexical=$(sim_root_lexical "$1")
  if [ -n "$lexical" ] && [ -d "$lexical" ]; then
    (cd "$lexical" && pwd -P)
  else
    printf '%s\n' "$lexical"
  fi
}

require_safe_sim_root() {
  local value=${1-}
  local lexical resolved repo_root home_root home_lexical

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

  lexical=$(sim_root_lexical "$value")
  resolved=$(sim_root_resolve "$value")

  # 根目录与单层目录两项在解析之后判断：`/tmp/link-to-root` 字面上是两层，
  # 解析之后只剩根目录，必须按根目录拒绝。
  if [ -z "$resolved" ]; then
    sim_root_reject "$value" "规范化之后是根目录" "$resolved"
    return 1
  fi
  case $resolved in
    /*/*) ;;
    *)
      sim_root_reject "$value" "只有一层目录，删除它会清空一个顶层目录" "$resolved"
      return 1
      ;;
  esac

  repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
  case $repo_root in
    "$resolved"|"$resolved"/*)
      sim_root_reject "$value" "与仓库根相同或是它的上级目录" "$resolved"
      return 1
      ;;
  esac

  if [ -n "${HOME:-}" ] && [ -d "$HOME" ]; then
    home_root=$(cd "$HOME" && pwd -P)
    home_lexical=$(sim_root_lexical "$HOME")
    case $home_root in
      "$resolved"|"$resolved"/*)
        sim_root_reject "$value" "与 \$HOME 相同或是它的上级目录" "$resolved"
        return 1
        ;;
    esac
    # 字面值看着在 $HOME 之外，解析后却落进去：删的是 $HOME 里的真目录，
    # 而调用方以为动的是别处。字面就在 $HOME 里的值不在这里拒绝，见文件头；
    # $HOME 自己带符号链接时（macOS 的 /var -> /private/var），字面拼写与解析
    # 拼写都要算「就在里面」。
    case $resolved in
      "$home_root"/*)
        case $lexical in
          "$home_root"/*|"$home_lexical"/*) ;;
          *)
            sim_root_reject "$value" "经符号链接解析后落进 \$HOME" "$resolved"
            return 1
            ;;
        esac
        ;;
    esac
  fi

  return 0
}
