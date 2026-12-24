#!/bin/bash

author=233boy
# github=https://github.com/233boy/sing-box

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

_rm() {
    rm -rf "$@"
}
_cp() {
    cp -rf "$@"
}
_sed() {
    sed -i "$@"
}
_mkdir() {
    mkdir -p "$@"
}

is_err=$(_red_bg 错误!)
is_warn=$(_red_bg 警告!)

err() {
    echo -e "\n$is_err $@\n"
    [[ $is_dont_auto_exit ]] && return
    exit 1
}

warn() {
    echo -e "\n$is_warn $@\n"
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

# load bash script.
load() {
    . $is_sh_dir/src/$1
}

# wget add --no-check-certificate
_wget() {
    # [[ $proxy ]] && export https_proxy=$proxy
    wget --no-check-certificate ${wget_auth[@]+"${wget_auth[@]}"} "$@"
}

# 私有仓库鉴权 (可选)
wget_auth=()
if [[ -n "${GITHUB_TOKEN:-}" ]]; then
    wget_auth=(--header="Authorization: token ${GITHUB_TOKEN}")
elif [[ -n "${GH_TOKEN:-}" ]]; then
    wget_auth=(--header="Authorization: token ${GH_TOKEN}")
fi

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
# 载入时确保有端口检测工具（只在缺失时才安装）
ensure_port_check_tool &>/dev/null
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

# x64
case $(uname -m) in
amd64 | x86_64)
    is_arch="amd64"
    ;;
*aarch64* | *armv8*)
    is_arch="arm64"
    ;;
*)
    err "此脚本仅支持 64 位系统..."
    ;;
esac

is_core=sing-box
is_core_name=sing-box
is_core_dir=/etc/$is_core
is_core_bin=$is_core_dir/bin/$is_core
is_core_repo=SagerNet/$is_core
# 定制内核仓库：带 experimental.v2ray_api, 才能按用户/终端统计流量。
# 内核源码 + 补丁 + 构建脚本见本仓库 kernel/ 目录。
# 定制内核（带 experimental.v2ray_api）发布在本仓库的固定 tag release 上
CUSTOM_KERNEL_REPO=${CUSTOM_KERNEL_REPO:-chenlei0502/sing-box}
CUSTOM_KERNEL_TAG=${CUSTOM_KERNEL_TAG:-v1.14.10-custom}
is_sb_stats_bin=$is_core_dir/bin/sb-stats
is_conf_dir=$is_core_dir/conf
is_log_dir=/var/log/$is_core
is_sh_bin=/usr/local/bin/$is_core
is_sh_dir=$is_core_dir/sh
is_sh_repo=${SH_REPO_OWNER:-chenlei0502}/${SH_REPO_NAME:-sing-box}
is_pkg="wget unzip tar qrencode bash"
is_config_json=$is_core_dir/config.json
is_caddy_bin=/usr/local/bin/caddy
is_caddy_dir=/etc/caddy
is_caddy_repo=caddyserver/caddy
is_caddyfile=$is_caddy_dir/Caddyfile
is_caddy_conf=$is_caddy_dir/$author
is_systemd=$(type -P systemctl)
is_openrc=$(type -P rc-service)
if [[ $is_systemd ]]; then
    is_caddy_service=$(systemctl list-units --full -all | grep caddy.service)
elif [[ $is_openrc ]]; then
    [[ -f /etc/init.d/caddy ]] && is_caddy_service=1
fi
is_http_port=80
is_https_port=443

# core ver
is_core_ver=$($is_core_bin version | head -n1 | cut -d " " -f3)

if [[ $(pgrep -f $is_core_bin) ]]; then
    is_core_status=$(_green running)
else
    is_core_status=$(_red_bg stopped)
    is_core_stop=1
fi
if [[ -f $is_caddy_bin && -d $is_caddy_dir && $is_caddy_service ]]; then
    is_caddy=1
    if [[ $is_systemd ]]; then
        [[ -f /lib/systemd/system/caddy.service && ! $(grep '\-\-adapter caddyfile' /lib/systemd/system/caddy.service) ]] && {
            load systemd.sh
            install_service caddy
            systemctl restart caddy &
        }
    fi
    is_caddy_ver=$($is_caddy_bin version | head -n1 | cut -d " " -f1)
    is_tmp_http_port=$(grep -E '^ {2,}http_port|^http_port' $is_caddyfile | grep -E -o [0-9]+)
    is_tmp_https_port=$(grep -E '^ {2,}https_port|^https_port' $is_caddyfile | grep -E -o [0-9]+)
    [[ $is_tmp_http_port ]] && is_http_port=$is_tmp_http_port
    [[ $is_tmp_https_port ]] && is_https_port=$is_tmp_https_port
    if [[ $(pgrep -f $is_caddy_bin) ]]; then
        is_caddy_status=$(_green running)
    else
        is_caddy_status=$(_red_bg stopped)
        is_caddy_stop=1
    fi
fi

# 定制扩展 (提供 extras_backup_conf 等)
[[ -f $is_sh_dir/src/extra.sh ]] && load extra.sh
load core.sh
[[ ! $args ]] && args=main
main $args
