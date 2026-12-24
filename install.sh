#!/bin/bash

author=233boy
# github=https://github.com/233boy/sing-box

# ====================== chenlei0502 定制版 ======================
# 脚本本体仓库: code.tar.gz 与 `sing-box update` 的来源
SH_REPO_OWNER="${SH_REPO_OWNER:-chenlei0502}"
SH_REPO_NAME="${SH_REPO_NAME:-sing-box}"
# 私有仓库请导出 GITHUB_TOKEN (或 GH_TOKEN), 用于下载 release 资源
wget_auth=()
if [[ -n "${GITHUB_TOKEN:-}" ]]; then
    wget_auth=(--header="Authorization: token ${GITHUB_TOKEN}")
elif [[ -n "${GH_TOKEN:-}" ]]; then
    wget_auth=(--header="Authorization: token ${GH_TOKEN}")
fi
# 脚本分支（拉 payload 用）
SH_REF="${SH_REF:-main}"
# 扩展开关
SKIP_EXTRAS=0
EXTRAS_NODES=""
EXTRAS_SUB_PORT=18081
# ==============================================================

# bash fonts colors
red='\e[31m'
yellow='\e[33m'
gray='\e[90m'
green='\e[92m'
blue='\e[94m'
magenta='\e[95m'
cyan='\e[96m'
none='\e[0m'
_red() { echo -e ${red}$@${none}; }
_blue() { echo -e ${blue}$@${none}; }
_cyan() { echo -e ${cyan}$@${none}; }
_green() { echo -e ${green}$@${none}; }
_yellow() { echo -e ${yellow}$@${none}; }
_magenta() { echo -e ${magenta}$@${none}; }
_red_bg() { echo -e "\e[41m$@${none}"; }

is_err=$(_red_bg 错误!)
is_warn=$(_red_bg 警告!)

err() {
    echo -e "\n$is_err $@\n" && exit 1
}

warn() {
    echo -e "\n$is_warn $@\n"
}

# root
[[ $EUID != 0 ]] && err "当前非 ${yellow}ROOT用户.${none}"

# apt-get, yum, zypper or apk
cmd=$(type -P apt-get || type -P yum || type -P zypper || type -P apk)

# ---- 端口占用检测 ----
# 没有 netstat/ss 时无法判断端口是否被占用
is_cant_test_port=0
is_used_port=""
ensure_port_check_tool() {
    if [[ $(type -P netstat) ]] || [[ $(type -P ss) ]]; then
        return 0
    fi
    local pkgs="" c
    # $cmd 是完整路径(如 /usr/bin/apt-get), 要用 basename 判断
    c=$(basename "${cmd:-}")
    case $c in
    apt-get) pkgs="iproute2" ;;
    yum|dnf) pkgs="iproute" ;;
    zypper) pkgs="iproute" ;;
    apk) pkgs="iproute2" ;;
    esac
    [[ -z $pkgs ]] && return 1
    warn "安装端口检测工具 > $pkgs"
    if [[ $cmd =~ apk ]]; then
        apk update &>/dev/null
        apk add $pkgs &>/dev/null
    else
        $cmd install -y $pkgs &>/dev/null || {
            $cmd update -y &>/dev/null
            $cmd install -y $pkgs &>/dev/null
        }
    fi
    [[ $(type -P netstat) ]] || [[ $(type -P ss) ]]
}
refresh_used_ports() {
    if [[ $(type -P netstat) ]]; then
        is_used_port="$(netstat -tunlp 2>/dev/null | sed -n 's/.*:\([0-9]\+\).*/\1/p' | sort -nu)"
    elif [[ $(type -P ss) ]]; then
        is_used_port="$(ss -tunlp 2>/dev/null | sed -n 's/.*:\([0-9]\+\).*/\1/p' | sort -nu)"
    else
        is_cant_test_port=1
        is_used_port=""
    fi
}
[[ ! $cmd ]] && err "此脚本仅支持 ${yellow}(Ubuntu or Debian or CentOS or SUSE or Alpine)${none}."

# systemd or openrc
is_systemd=$(type -P systemctl)
is_openrc=$(type -P rc-service)
[[ ! $is_systemd && ! $is_openrc ]] && {
    err "此系统缺少 ${yellow}(systemctl 或 rc-service)${none}, 请安装 systemd 或确认 OpenRC 已启用."
}

# wget installed or none
is_wget=$(type -P wget)

# x64
case $(uname -m) in
amd64 | x86_64)
    is_arch=amd64
    ;;
*aarch64* | *armv8*)
    is_arch=arm64
    ;;
*)
    err "此脚本仅支持 64 位系统..."
    ;;
esac

is_core=sing-box
is_core_name=sing-box
is_core_dir=/etc/$is_core
is_core_bin=$is_core_dir/bin/$is_core
# 定制内核（带 experimental.v2ray_api）：官方 release 里 v2ray_api 是空壳，
# 没有它内核不上报 user>>>dev-N 级计数器，流量只能按节点统计、按不了用户/终端。
CUSTOM_KERNEL_REPO=${CUSTOM_KERNEL_REPO:-chenlei0502/sing-box}
CUSTOM_KERNEL_TAG=${CUSTOM_KERNEL_TAG:-v1.14.10-custom}
is_custom_core=0
is_core_repo=SagerNet/$is_core
is_conf_dir=$is_core_dir/conf
is_log_dir=/var/log/$is_core
is_sh_bin=/usr/local/bin/$is_core
is_sh_dir=$is_core_dir/sh
is_sh_repo=$SH_REPO_OWNER/$SH_REPO_NAME
is_pkg="wget tar bash"
# Alpine: gcompat provides glibc compatibility for prebuilt binaries
[[ $cmd =~ apk ]] && is_pkg="$is_pkg gcompat jq"
is_config_json=$is_core_dir/config.json
tmp_var_lists=(
    tmpcore
    tmpsh
    tmpjq
    is_core_ok
    is_sh_ok
    is_jq_ok
    is_pkg_ok
)

# tmp dir
tmpdir=$(mktemp -u)
[[ ! $tmpdir ]] && {
    tmpdir=/tmp/tmp-$RANDOM
}

# set up var
for i in ${tmp_var_lists[*]}; do
    export $i=$tmpdir/$i
done

# load bash script.
load() {
    . $is_sh_dir/src/$1
}

# wget add --no-check-certificate
_wget() {
    [[ $proxy ]] && export https_proxy=$proxy
    # 必须用 "$@"：$* 会把 --header="Authorization: token xxx" 里的空格拆开，
    # 导致 wget 把 token/xxx 当成要下载的 URL。
    wget --no-check-certificate "$@"
}

# 安装 sb-stats —— 采集器靠它读内核 v2ray_api 的终端级计数器
ensure_sb_stats() {
    [[ -n ${CUSTOM_KERNEL_REPO:-} ]] || return 0
    [[ -x $is_core_dir/bin/sb-stats ]] && return 0
    mkdir -p $is_core_dir/bin
    local url="https://github.com/${CUSTOM_KERNEL_REPO}/releases/download/${CUSTOM_KERNEL_TAG}/sb-stats-linux-${is_arch}"
    if _wget -t 5 -c "$url" -O $is_core_dir/bin/sb-stats >/dev/null 2>&1 && [[ -s $is_core_dir/bin/sb-stats ]]; then
        chmod +x $is_core_dir/bin/sb-stats
        msg ok "sb-stats 已安装(终端级精确流量统计)"
    else
        rm -f $is_core_dir/bin/sb-stats
        msg warn "sb-stats 下载失败, 流量统计会退化到节点级"
    fi
}

# print a mesage
msg() {
    case $1 in
    warn)
        local color=$yellow
        ;;
    err)
        local color=$red
        ;;
    ok)
        local color=$green
        ;;
    esac

    echo -e "${color}$(date +'%T')${none}) ${2}"
}

# show help msg
show_help() {
    echo -e "Usage: $0 [-f xxx | -l | -p xxx | -v xxx | -h]"
    echo -e "  -f, --core-file <path>          自定义 $is_core_name 文件路径, e.g., -f /root/$is_core-linux-amd64.tar.gz"
    echo -e "  -l, --local-install             本地获取安装脚本, 使用当前目录"
    echo -e "  -p, --proxy <addr>              使用代理下载, e.g., -p http://127.0.0.1:2333"
    echo -e "  -v, --core-version <ver>        自定义 $is_core_name 版本, e.g., -v v1.8.13"
    echo -e "  -n, --nodes <file>              用分享链接文件预置节点, e.g., -n /root/links.txt"
    echo -e "      --skip-extras               不安装流量统计 / 订阅服务扩展"
    echo -e "      --sub-port <port>           订阅服务端口 (默认 18081)"
    echo -e "  -h, --help                      显示此帮助界面\n"

    exit 0
}

# install dependent pkg
install_pkg() {
    cmd_not_found=
    for i in $*; do
        [[ ! $(type -P $i) ]] && cmd_not_found="$cmd_not_found,$i"
    done
    if [[ $cmd_not_found ]]; then
        pkg=$(echo $cmd_not_found | sed 's/,/ /g')
        msg warn "安装依赖包 >${pkg}"
        if [[ $cmd =~ apk ]]; then
            apk update &>/dev/null
            apk add $pkg &>/dev/null
        else
            $cmd install -y $pkg &>/dev/null
            if [[ $? != 0 ]]; then
                [[ $cmd =~ yum ]] && yum install epel-release -y &>/dev/null
                if [[ $cmd =~ zypper ]]; then
                    $cmd --non-interactive refresh &>/dev/null
                else
                    $cmd update -y &>/dev/null
                fi
                $cmd install -y $pkg &>/dev/null
            fi
        fi
        [[ $? == 0 ]] && >$is_pkg_ok
    else
        >$is_pkg_ok
    fi
}

# download file
download() {
    case $1 in
    core)
        use_auth=0
        # ---- 优先定制内核（裸二进制，不是 tar 包）----
        if [[ -n ${CUSTOM_KERNEL_REPO:-} ]]; then
            local ck_link="https://github.com/${CUSTOM_KERNEL_REPO}/releases/download/${CUSTOM_KERNEL_TAG}/sing-box-linux-${is_arch}"
            msg warn "下载定制内核 > ${ck_link}"
            if _wget -t 5 -c "$ck_link" -O $tmpcore.custom >/dev/null 2>&1 && [[ -s $tmpcore.custom ]]; then
                mkdir -p $is_core_dir/bin
                cp -f $tmpcore.custom $is_core_bin
                chmod +x $is_core_bin
                is_custom_core=1
                # 空标记: 让 check_status 认定「内核已就绪」; 真正的二进制已在上面就位
                >$is_core_ok
                # 顺带把读 v2ray_api stats 的小工具 sb-stats 装上
                _wget -t 5 -c "https://github.com/${CUSTOM_KERNEL_REPO}/releases/download/${CUSTOM_KERNEL_TAG}/sb-stats-linux-${is_arch}" \
                    -O $is_core_dir/bin/sb-stats >/dev/null 2>&1 &&
                    chmod +x $is_core_dir/bin/sb-stats ||
                    rm -f $is_core_dir/bin/sb-stats
                return 0
            fi
            msg warn "定制内核下载失败, 退回官方内核(流量只能统计到节点级)"
        fi
        [[ ! $is_core_ver ]] && is_core_ver=$(_wget -qO- "https://api.github.com/repos/${is_core_repo}/releases/latest?v=$RANDOM" | grep tag_name | grep -E -o 'v([0-9.]+)')
        [[ $is_core_ver ]] && link="https://github.com/${is_core_repo}/releases/download/${is_core_ver}/${is_core}-${is_core_ver:1}-linux-${is_arch}.tar.gz"
        name=$is_core_name
        tmpfile=$tmpcore
        is_ok=$is_core_ok
        ;;
    sh)
        name="$is_core_name 脚本"
        tmpfile=$tmpsh
        is_ok=$is_sh_ok
        use_auth=0
        if [ ${#wget_auth[@]} -gt 0 ]; then
            use_auth=1
            # 私有仓库: github.com 的 release 直链对私有库一律 404,
            # 改走 codeload 的 tarball（带 token 可读私有库）
            link=https://codeload.github.com/${is_sh_repo}/tar.gz/refs/heads/${SH_REF}
        else
            link=https://github.com/${is_sh_repo}/releases/latest/download/code.tar.gz
        fi
        ;;
    jq)
        use_auth=0
        link=https://github.com/jqlang/jq/releases/download/jq-1.7.1/jq-linux-$is_arch
        name="jq"
        tmpfile=$tmpjq
        is_ok=$is_jq_ok
        ;;
    esac

    [[ $link ]] && {
        msg warn "下载 ${name} > ${link}"
        local auth=()
        [[ $use_auth == 1 ]] && auth=(${wget_auth[@]+"${wget_auth[@]}"})
        if _wget -t 3 -q -c ${auth[@]+"${auth[@]}"} "$link" -O $tmpfile; then
            mv -f $tmpfile $is_ok
        fi
    }
}

# 解包 payload 到目标目录，自动处理"多一层顶层目录"的 tarball
#   - codeload 的 tarball: 顶层是 <repo>-<branch>/
#   - release 的 code.tar.gz: 顶层就是本体 (install.sh / src / extras ...)
# 不依赖外部标志位，避免在不同 shell 里判断失误
extract_payload() {
    local src=$1 dst=$2 t only dirs files
    [[ -f $src ]] || return 1
    t=$(mktemp -d) || return 1
    if ! tar zxf "$src" -C "$t"; then
        rm -rf "$t"
        return 1
    fi
    dirs=$(find "$t" -mindepth 1 -maxdepth 1 -type d | wc -l)
    files=$(find "$t" -mindepth 1 -maxdepth 1 -type f | wc -l)
    if [[ $dirs -eq 1 && $files -eq 0 ]]; then
        only=$(find "$t" -mindepth 1 -maxdepth 1 -type d | head -1)
        # 确认这一层确实是仓库根（含 install.sh 或 src/）
        if [[ -f "$only/install.sh" || -d "$only/src" ]]; then
            cp -a "$only"/. "$dst"/ 2>/dev/null
        else
            cp -a "$t"/. "$dst"/ 2>/dev/null
        fi
    else
        cp -a "$t"/. "$dst"/ 2>/dev/null
    fi
    rm -rf "$t"
    return 0
}

# get server ip
get_ip() {
    export "$(_wget -4 -qO- https://one.one.one.one/cdn-cgi/trace | grep ip=)" &>/dev/null
    [[ -z $ip ]] && export "$(_wget -6 -qO- https://one.one.one.one/cdn-cgi/trace | grep ip=)" &>/dev/null
}

# check background tasks status
check_status() {
    # dependent pkg install fail
    [[ ! -f $is_pkg_ok ]] && {
        msg err "安装依赖包失败"
        if [[ $cmd =~ apk ]]; then
            msg err "请尝试手动安装依赖包: apk update; apk add $is_pkg"
        else
            msg err "请尝试手动安装依赖包: $cmd update -y; $cmd install -y $is_pkg"
        fi
        is_fail=1
    }

    # download file status
    if [[ $is_wget ]]; then
        [[ ! -f $is_core_ok ]] && {
            msg err "下载 ${is_core_name} 失败"
            is_fail=1
        }
        [[ ! -f $is_sh_ok ]] && {
            msg err "下载 ${is_core_name} 脚本失败"
            is_fail=1
        }
        [[ ! -f $is_jq_ok ]] && {
            msg err "下载 jq 失败"
            is_fail=1
        }
    else
        [[ ! $is_fail ]] && {
            is_wget=1
            [[ ! $is_core_file ]] && download core &
            [[ ! $local_install ]] && download sh &
            [[ $jq_not_found ]] && download jq &
            get_ip
            wait
            check_status
        }
    fi

    # found fail status, remove tmp dir and exit.
    [[ $is_fail ]] && {
        exit_and_del_tmpdir
    }
}

# parameters check
pass_args() {
    while [[ $# -gt 0 ]]; do
        case $1 in
        -f | --core-file)
            [[ -z $2 ]] && {
                err "($1) 缺少必需参数, 正确使用示例: [$1 /root/$is_core-linux-amd64.tar.gz]"
            } || [[ ! -f $2 ]] && {
                err "($2) 不是一个常规的文件."
            }
            is_core_file=$2
            shift 2
            ;;
        -l | --local-install)
            [[ ! -f ${PWD}/src/core.sh || ! -f ${PWD}/$is_core.sh ]] && {
                err "当前目录 (${PWD}) 非完整的脚本目录."
            }
            local_install=1
            shift 1
            ;;
        -p | --proxy)
            [[ -z $2 ]] && {
                err "($1) 缺少必需参数, 正确使用示例: [$1 http://127.0.0.1:2333 or -p socks5://127.0.0.1:2333]"
            }
            proxy=$2
            shift 2
            ;;
        -v | --core-version)
            [[ -z $2 ]] && {
                err "($1) 缺少必需参数, 正确使用示例: [$1 v1.8.13]"
            }
            is_core_ver=v${2//v/}
            shift 2
            ;;
        -n | --nodes)
            [[ -z $2 ]] && {
                err "($1) 缺少必需参数, 正确使用示例: [$1 /root/links.txt]"
            }
            EXTRAS_NODES=$2
            shift 2
            ;;
        --skip-extras)
            SKIP_EXTRAS=1
            shift 1
            ;;
        --sub-port)
            [[ -z $2 ]] && {
                err "($1) 缺少必需参数, 正确使用示例: [$1 18081]"
            }
            EXTRAS_SUB_PORT=$2
            shift 2
            ;;
        @)
            # 兼容 233boy 文档里的写法: bash <(curl -Ls ...) @ install
            shift 1
            [[ $1 == "install" ]] && shift 1
            ;;
        -h | --help)
            show_help
            ;;
        *)
            echo -e "\n${is_err} ($@) 为未知参数...\n"
            show_help
            ;;
        esac
    done
    [[ $is_core_ver && $is_core_file ]] && {
        err "无法同时自定义 ${is_core_name} 版本和 ${is_core_name} 文件."
    }
}

# exit and remove tmpdir
exit_and_del_tmpdir() {
    rm -rf $tmpdir
    [[ ! $1 ]] && {
        msg err "哦豁.."
        msg err "安装过程出现错误..."
        echo -e "反馈问题) https://github.com/${is_sh_repo}/issues"
        echo
        exit 1
    }
    # 注意: 上一条 [[ ]] 判断失败会让 $? = 1, 直接 exit 会把错误码带出去
    exit 0
}

# main
main() {

    # ------------------------------------------------------------------
    # check old version
    #   已经装过了 -> 一键安装命令本身就是「安装 + 升级」入口，
    #   这里不再硬拦，直接按升级流程重跑一遍（会拉最新 payload 覆盖）。
    #   只有在 SB_RESUME 已置位（内部重跑）时才彻底跳过本段。
    # ------------------------------------------------------------------
    if [[ -z ${SB_RESUME:-} ]] && [[ -f $is_sh_bin && -d $is_core_dir/bin && -d $is_sh_dir && -d $is_conf_dir ]]; then
        msg warn "检测到脚本已安装, 自动升级到最新版（如需完全重装请用 ${green}${is_core} reinstall${none}）"
        SB_RESUME=1
    fi

    # check parameters
    [[ $# -gt 0 ]] && pass_args $@

    # show welcome msg
    clear
    echo
    echo "........... $is_core_name script by $author .........."
    echo

    # start installing...
    msg warn "开始安装..."
    [[ $is_core_ver ]] && msg warn "${is_core_name} 版本: ${yellow}$is_core_ver${none}"
    [[ $proxy ]] && msg warn "使用代理: ${yellow}$proxy${none}"
    # create tmpdir
    mkdir -p $tmpdir
    # if is_core_file, copy file
    [[ $is_core_file ]] && {
        cp -f $is_core_file $is_core_ok
        msg warn "${yellow}${is_core_name} 文件使用 > $is_core_file${none}"
    }
    # local dir install sh script
    [[ $local_install ]] && {
        >$is_sh_ok
        msg warn "${yellow}本地获取安装脚本 > $PWD ${none}"
    }

    if [[ $is_systemd ]]; then
        timedatectl set-ntp true &>/dev/null
        [[ $? != 0 ]] && {
            is_ntp_on=1
        }
    fi

    # install dependent pkg
    if [[ $cmd =~ apk ]]; then
        # Alpine: force install full versions to replace BusyBox applets
        apk update &>/dev/null
        apk add $is_pkg &>/dev/null
        [[ $? == 0 ]] && >$is_pkg_ok
    else
        install_pkg $is_pkg &
    fi

    # jq
    if [[ $(type -P jq) ]]; then
        >$is_jq_ok
    else
        jq_not_found=1
    fi
    # if wget installed. download core, sh, jq, get ip
    [[ $is_wget ]] && {
        [[ ! $is_core_file ]] && download core &
        [[ ! $local_install ]] && download sh &
        [[ $jq_not_found ]] && download jq &
        get_ip
    }

    # waiting for background tasks is done
    wait

    # check background tasks status
    check_status

    # 端口检测工具（netstat/ss），没有它没法判断端口占用
    ensure_port_check_tool

    # test $is_core_file
    if [[ $is_core_file ]]; then
        mkdir -p $tmpdir/testzip
        tar zxf $is_core_ok --strip-components 1 -C $tmpdir/testzip &>/dev/null
        [[ $? != 0 ]] && {
            msg err "${is_core_name} 文件无法通过测试."
            exit_and_del_tmpdir
        }
        [[ ! -f $tmpdir/testzip/$is_core ]] && {
            msg err "${is_core_name} 文件无法通过测试."
            exit_and_del_tmpdir
        }
    fi

    # get server ip.
    [[ ! $ip ]] && {
        msg err "获取服务器 IP 失败."
        exit_and_del_tmpdir
    }

    # create sh dir...
    mkdir -p $is_sh_dir

    # copy sh file or unzip sh zip file.
    if [[ $local_install ]]; then
        cp -rf $PWD/* $is_sh_dir
    else
        extract_payload $is_sh_ok $is_sh_dir
    fi

    # ------------------------------------------------------------------
    # 自更新: raw.githubusercontent.com 在部分地区会命中旧缓存,
    # 引导脚本可能是老版本(不会装定制内核)。payload 里才是最新脚本,
    # 不一致就直接换用 payload 版本重跑。
    # ------------------------------------------------------------------
    if [[ -z ${SB_RESUME:-} && -f $is_sh_dir/install.sh ]]; then
        if ! cmp -s "$is_sh_dir/install.sh" "$0" 2>/dev/null; then
            msg warn "检测到更新版脚本, 自动切换到最新版重跑"
            SB_RESUME=1 exec bash "$is_sh_dir/install.sh" "$@"
        fi
    fi

    # create core bin dir
    mkdir -p $is_core_dir/bin
    # copy core file or unzip core zip file
    if [[ $is_core_file ]]; then
        cp -rf $tmpdir/testzip/* $is_core_dir/bin
    else
        # 定制内核是裸二进制(is_core_ok 为空标记), 官方内核是 tar 包(非空)
        [[ -s $is_core_ok ]] && tar zxf $is_core_ok --strip-components 1 -C $is_core_dir/bin
    fi

    # sb-stats 必须在这里同步装好: 放在后台下载会被脚本退出时的 SIGHUP 打断,
    # 表现为「终端级统计悄悄退化成节点级」
    ensure_sb_stats

    # add alias
    echo "alias sb=$is_sh_bin" >>/root/.bashrc
    echo "alias $is_core=$is_sh_bin" >>/root/.bashrc

    # core command
    ln -sf $is_sh_dir/$is_core.sh $is_sh_bin
    ln -sf $is_sh_dir/$is_core.sh ${is_sh_bin/$is_core/sb}

    # jq
    [[ $jq_not_found ]] && mv -f $is_jq_ok /usr/bin/jq

    # chmod
    chmod +x $is_core_bin $is_sh_bin /usr/bin/jq ${is_sh_bin/$is_core/sb}

    # create log dir
    mkdir -p $is_log_dir

    # show a tips msg
    msg ok "生成配置文件..."

    # create service
    load systemd.sh
    is_new_install=1
    install_service $is_core &>/dev/null

    # create condf dir
    mkdir -p $is_conf_dir

    load core.sh
    # create a config
    # 已经有主配置(平台在管 / 用户自己加过节点)就原样保留:
    # 脚本重新生成的配置会冲掉 experimental.v2ray_api.stats 和已有 inbound,
    # 内核起不来 = 全部节点断线。
    if [[ -f $is_config_json ]]; then
        msg warn "检测到已有主配置, 保留原配置(不覆盖面板管理的 experimental/stats)"
    else
        add hy2
    fi
    # wait for background tasks (e.g., OpenRC service start)
    wait

    # ---- chenlei0502 定制扩展 (流量统计 / 订阅服务 / 预置节点) ----
    if [[ -f $is_sh_dir/src/extra.sh ]]; then
        load extra.sh
        [[ $SKIP_EXTRAS == 1 ]] || extras_install
        extras_seed_nodes
    fi

    # remove tmp dir and exit.
    exit_and_del_tmpdir ok
}

# start.
main $@
