get_latest_version() {
    case $1 in
    core)
        name=$is_core_name
        url="https://api.github.com/repos/${is_core_repo}/releases/latest?v=$RANDOM"
        ;;
    sh)
        name="$is_core_name 脚本"
        url="https://api.github.com/repos/$is_sh_repo/releases/latest?v=$RANDOM"
        ;;
    caddy)
        name="Caddy"
        url="https://api.github.com/repos/$is_caddy_repo/releases/latest?v=$RANDOM"
        ;;
    esac
    latest_ver=$(_wget -qO- $url | grep tag_name | grep -E -o 'v([0-9.]+)')
    [[ ! $latest_ver ]] && {
        err "获取 ${name} 最新版本失败."
    }
    unset name url
}
download() {
    latest_ver=$2
    [[ ! $latest_ver ]] && get_latest_version $1
    # tmp dir
    tmpdir=$(mktemp -u)
    [[ ! $tmpdir ]] && {
        tmpdir=/tmp/tmp-$RANDOM
    }
    mkdir -p $tmpdir
    case $1 in
    core)
        name=$is_core_name
        tmpfile=$tmpdir/$is_core.tar.gz
        # ---------------------------------------------------------------
        # 优先装「定制内核」（带 experimental.v2ray_api）。
        # 官方 release 里 v2ray_api 是空壳, 没有它内核就不会上报
        # user>>>dev-N 级计数器, 流量只能按节点统计, 按不了用户/终端。
        # 定制内核由 kernel/build_kernel.sh 编译, 发布到 CUSTOM_KERNEL_REPO。
        # ---------------------------------------------------------------
        local custom_ok=0
        if [[ -n ${CUSTOM_KERNEL_REPO:-} ]]; then
            link="https://github.com/${CUSTOM_KERNEL_REPO}/releases/download/${CUSTOM_KERNEL_TAG}/sing-box-linux-${is_arch}"
            if _wget -t 5 -c "$link" -O "$tmpdir/sing-box-custom" >/dev/null 2>&1 &&
                [[ -s $tmpdir/sing-box-custom ]]; then
                cp -f "$tmpdir/sing-box-custom" $is_core_bin
                chmod +x $is_core_bin
                custom_ok=1
                # 顺带把读 stats 的小工具 sb-stats 一起装上
                link="https://github.com/${CUSTOM_KERNEL_REPO}/releases/download/${CUSTOM_KERNEL_TAG}/sb-stats-linux-${is_arch}"
                _wget -t 5 -c "$link" -O "$is_core_dir/bin/sb-stats" >/dev/null 2>&1 &&
                    chmod +x "$is_core_dir/bin/sb-stats" ||
                    rm -f "$is_core_dir/bin/sb-stats"
            fi
        fi
        if [[ $custom_ok == 1 ]]; then
            msg "已安装定制内核 (含 v2ray_api)"
        else
            [[ -n ${CUSTOM_KERNEL_REPO:-} ]] &&
                warn "定制内核下载失败, 退回官方内核(流量只能统计到节点级)"
            link="https://github.com/${is_core_repo}/releases/download/${latest_ver}/${is_core}-${latest_ver:1}-linux-${is_arch}.tar.gz"
            download_file
            tar zxf $tmpfile --strip-components 1 -C $is_core_dir/bin
            chmod +x $is_core_bin
        fi
        ;;
    sh)
        name="$is_core_name 脚本"
        tmpfile=$tmpdir/sh.tar.gz
        if [ ${#wget_auth[@]} -gt 0 ]; then
            # 私有仓库走 codeload tarball（github.com release 直链对私有库 404）
            link="https://codeload.github.com/${is_sh_repo}/tar.gz/refs/tags/${latest_ver}"
            download_file_auth
        else
            link="https://github.com/${is_sh_repo}/releases/download/${latest_ver}/code.tar.gz"
            download_file
        fi
        extract_payload $tmpfile $is_sh_dir
        chmod +x $is_sh_bin ${is_sh_bin/$is_core/sb}
        ;;
    caddy)
        name="Caddy"
        tmpfile=$tmpdir/caddy.tar.gz
        # https://github.com/caddyserver/caddy/releases/download/v2.6.4/caddy_2.6.4_linux_amd64.tar.gz
        link="https://github.com/${is_caddy_repo}/releases/download/${latest_ver}/caddy_${latest_ver:1}_linux_${is_arch}.tar.gz"
        download_file
        tar zxf $tmpfile -C $tmpdir
        cp -f $tmpdir/caddy $is_caddy_bin
        chmod +x $is_caddy_bin
        ;;
    esac
    rm -rf $tmpdir
    unset latest_ver
}
download_file() {
    if ! _wget -t 5 -c "$link" -O $tmpfile; then
        rm -rf $tmpdir
        err "\n下载 ${name} 失败.\n"
    fi
}

# 带鉴权头的下载（只用于私有仓库）
download_file_auth() {
    if ! _wget -t 5 -c ${wget_auth[@]+"${wget_auth[@]}"} "$link" -O $tmpfile; then
        rm -rf $tmpdir
        err "\n下载 ${name} 失败.\n"
    fi
}
