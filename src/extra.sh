#!/bin/bash
# ==========================================================================
#  chenlei0502 定制扩展
#
#  由 install.sh 在 sing-box 内核装好之后调用, 提供三件事:
#    1. 流量采集器   —— Clash API -> SQLite -> HTTP 面板 / 命令行报表
#    2. 订阅服务     —— Shadowrocket / Clash 静态订阅 (默认 18081)
#    3. 预置节点     —— 分享链接 links.txt -> 服务端 inbound
#
#  设计约束: 所有函数只 return 不 exit, 扩展失败绝不影响内核安装。
# ==========================================================================

EXTRAS_TRAFFIC_DIR=${EXTRAS_TRAFFIC_DIR:-/opt/sb-traffic}
EXTRAS_DATA_DIR=${EXTRAS_DATA_DIR:-/var/lib/sb-traffic}
EXTRAS_SUB_DIR=${EXTRAS_SUB_DIR:-/www/sub}
EXTRAS_SUB_PORT=${EXTRAS_SUB_PORT:-18081}
EXTRAS_CERT_DIR=${EXTRAS_CERT_DIR:-/etc/sing-box/bin}

extras_log() { printf "    %s\n" "$*"; }
extras_ok() { printf "    \033[32m✓\033[0m %s\n" "$*"; }
extras_warn() { printf "    \033[33m!\033[0m %s\n" "$*" >&2; }

# ---------------------------------------------------------------- 依赖
extras_need_pkg() {
    local p=$1
    type -P $p >/dev/null 2>&1 && return 0
    if [[ $cmd =~ apk ]]; then
        apk update >/dev/null 2>&1 && apk add $p >/dev/null 2>&1
    elif [[ $cmd =~ yum ]]; then
        yum install -y $p >/dev/null 2>&1
    elif [[ $cmd =~ zypper ]]; then
        zypper install -y $p >/dev/null 2>&1
    else
        $cmd update -y >/dev/null 2>&1 && $cmd install -y $p >/dev/null 2>&1
    fi
    type -P $p >/dev/null 2>&1
}

# ---------------------------------------------------------------- 自签证书
# TLS 节点 (tuic/trojan/anytls/hysteria2) 需要证书, 没有就现场签一张
extras_ensure_cert() {
    [[ -f $EXTRAS_CERT_DIR/tls.cer && -f $EXTRAS_CERT_DIR/tls.key ]] && return 0
    extras_need_pkg openssl || {
        extras_warn "没有 openssl, 跳过自签证书"
        return 1
    }
    mkdir -p $EXTRAS_CERT_DIR
    openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
        -subj "/CN=tls" \
        -keyout $EXTRAS_CERT_DIR/tls.key \
        -out $EXTRAS_CERT_DIR/tls.cer >/dev/null 2>&1 || {
        extras_warn "自签证书生成失败"
        return 1
    }
    chmod 600 $EXTRAS_CERT_DIR/tls.key
    chmod 644 $EXTRAS_CERT_DIR/tls.cer
    extras_ok "自签证书: $EXTRAS_CERT_DIR/tls.cer"
}

# ---------------------------------------------------------------- 流量采集器
extras_install_traffic() {
    local src=$is_sh_dir/extras/traffic
    [[ -f $src/sb_traffic.py ]] || {
        extras_warn "找不到采集器, 跳过"
        return 1
    }
    extras_need_pkg python3 || {
        extras_warn "没有 python3, 跳过流量采集器"
        return 1
    }
    mkdir -p $EXTRAS_TRAFFIC_DIR $EXTRAS_DATA_DIR
    cp -f $src/sb_traffic.py $EXTRAS_TRAFFIC_DIR/sb_traffic.py
    chmod +x $EXTRAS_TRAFFIC_DIR/sb_traffic.py

    # clash_api 是采集器的数据来源。233boy 脚本每次重写 config.json 都会丢掉
    # experimental.clash_api, 所以 secret 单独存文件, 由采集器自愈时写回配置。
    local secret_file=/etc/sing-box/.clash_api_secret
    if [[ ! -s $secret_file ]]; then
        if extras_need_pkg openssl; then
            openssl rand -hex 16 >$secret_file 2>/dev/null
        else
            python3 -c "import secrets;print(secrets.token_hex(16))" >$secret_file 2>/dev/null
        fi
        chmod 600 $secret_file
    fi

    # 把 experimental.clash_api 补回 config.json
    python3 $EXTRAS_TRAFFIC_DIR/sb_traffic.py heal >/dev/null 2>&1
    if [[ $is_systemd ]]; then
        systemctl restart sing-box >/dev/null 2>&1
    fi

    if [[ $is_systemd ]]; then
        cp -f $src/units/sb-traffic.service /etc/systemd/system/
        cp -f $src/units/sb-traffic-watchdog.service /etc/systemd/system/
        cp -f $src/units/sb-traffic-watchdog.timer /etc/systemd/system/
        systemctl daemon-reload >/dev/null 2>&1
        systemctl enable --now sb-traffic.service >/dev/null 2>&1
        systemctl enable --now sb-traffic-watchdog.timer >/dev/null 2>&1
        extras_ok "流量采集器: sb-traffic.service (面板 127.0.0.1:9091)"
    else
        extras_log "流量采集器: 请手动运行 python3 $EXTRAS_TRAFFIC_DIR/sb_traffic.py serve"
    fi
}

# ---------------------------------------------------------------- 订阅服务
extras_export_links() {
    local links=/etc/sing-box/links.txt
    [[ -f $links ]] || return 1
    mkdir -p $EXTRAS_SUB_DIR
    cp -f $links $EXTRAS_SUB_DIR/links.txt
    base64 -w0 $links >$EXTRAS_SUB_DIR/links.base64.txt 2>/dev/null ||
        base64 $links | tr -d '\n' >$EXTRAS_SUB_DIR/links.base64.txt
    chmod 644 $EXTRAS_SUB_DIR/links.txt $EXTRAS_SUB_DIR/links.base64.txt
    extras_ok "订阅文件已导出: $EXTRAS_SUB_DIR/links.txt"
}

# 模板单独存一份 (.index.html.tpl), 每次都从未渲染的模板重新生成,
# 否则节点数量/时间在第二次渲染时就不会更新了。
extras_render_index() {
    local tpl=$EXTRAS_SUB_DIR/.index.html.tpl
    local f=$EXTRAS_SUB_DIR/index.html
    [[ -f $tpl ]] || tpl=$f
    [[ -f $tpl ]] || return 0
    local n=0 host
    n=$(ls $is_conf_dir 2>/dev/null | grep -c '\.json$')
    host=${ip:-127.0.0.1}
    sed -e "s#{{HOST}}#$host#g" \
        -e "s#{{PORT}}#$EXTRAS_SUB_PORT#g" \
        -e "s#{{NODES}}#$n#g" \
        -e "s#{{TIME}}#$(date '+%Y-%m-%d %H:%M')#g" \
        "$tpl" >$f.tmp 2>/dev/null && mv -f $f.tmp $f
    rm -f $f.tmp
}

extras_install_sub() {
    local src=$is_sh_dir/extras/sub
    [[ -f $src/server.py ]] || {
        extras_warn "找不到订阅服务, 跳过"
        return 1
    }
    extras_need_pkg python3 || return 1
    mkdir -p $EXTRAS_SUB_DIR
    cp -f $src/server.py $EXTRAS_SUB_DIR/server.py
    if [[ -f $src/index.html ]]; then
        cp -f $src/index.html $EXTRAS_SUB_DIR/.index.html.tpl
        cp -f $src/index.html $EXTRAS_SUB_DIR/index.html
    fi
    chmod +x $EXTRAS_SUB_DIR/server.py
    extras_export_links
    extras_render_index

    # 放行订阅端口
    if [[ $(type -P firewall-cmd) ]] && firewall-cmd --state >/dev/null 2>&1; then
        firewall-cmd --permanent --add-port=$EXTRAS_SUB_PORT/tcp >/dev/null 2>&1
        firewall-cmd --reload >/dev/null 2>&1
        extras_ok "防火墙已放行 $EXTRAS_SUB_PORT/tcp (firewalld)"
    elif [[ $(type -P ufw) ]] && ufw status 2>/dev/null | grep -q "Status: active"; then
        ufw allow $EXTRAS_SUB_PORT/tcp >/dev/null 2>&1
        extras_ok "防火墙已放行 $EXTRAS_SUB_PORT/tcp (ufw)"
    fi

    if [[ $is_systemd ]]; then
        cp -f $is_sh_dir/extras/units/singbox-sub.service /etc/systemd/system/
        sed -i "s#^Environment=SUB_PORT=.*#Environment=SUB_PORT=$EXTRAS_SUB_PORT#" \
            /etc/systemd/system/singbox-sub.service
        systemctl daemon-reload >/dev/null 2>&1
        systemctl enable --now singbox-sub.service >/dev/null 2>&1
        extras_ok "订阅服务: singbox-sub.service (端口 $EXTRAS_SUB_PORT)"
    else
        extras_log "订阅服务: python3 $EXTRAS_SUB_DIR/server.py (端口 $EXTRAS_SUB_PORT)"
    fi
}

# ---------------------------------------------------------------- 预置节点
extras_seed_nodes() {
    [[ -n "$EXTRAS_NODES" ]] || return 0
    [[ -f "$EXTRAS_NODES" ]] || {
        extras_warn "节点文件不存在: $EXTRAS_NODES"
        return 1
    }
    local conv=$is_sh_dir/extras/nodes/links2inbounds.py
    [[ -f $conv ]] || {
        extras_warn "找不到节点转换器, 跳过"
        return 1
    }
    extras_need_pkg python3 || return 1
    extras_ensure_cert
    python3 $conv --links "$EXTRAS_NODES" --host "${ip:-127.0.0.1}" \
        --out-dir $is_conf_dir \
        --out-links /etc/sing-box/links.txt \
        --sing-box $is_core_bin >/dev/null 2>&1 || {
        extras_warn "节点生成失败"
        return 1
    }
    extras_ok "已预置 $(ls $is_conf_dir | grep -c '^sb-.*\.json$') 个节点"
    extras_export_links
    # 节点补齐后重新渲染订阅页, 让页面上的节点数量正确
    extras_render_index
}

# ---------------------------------------------------------------- 卸载备份
# 233boy 的 uninstall 会 rm -rf /etc/sing-box, 节点配置一起没了。
# 这里在删之前先备份一份到 /root。
extras_backup_conf() {
    [[ -d $is_conf_dir ]] || return 0
    local ts bak
    ts=$(date +%Y%m%d-%H%M%S)
    bak=/root/sing-box-conf-backup-$ts.tar.gz
    tar czf $bak -C $(dirname $is_conf_dir) $(basename $is_conf_dir) 2>/dev/null && {
        printf "\n    \033[32m✓\033[0m 节点配置已备份: %s\n" "$bak"
    }
}

# ---------------------------------------------------------------- 主入口
extras_install() {
    printf "\n  \033[36m==> 定制扩展 (流量统计 / 订阅服务)\033[0m\n"
    extras_install_traffic
    extras_install_sub
    # 注意: 预置节点由 install.sh 单独调用 (SKIP_EXTRAS=1 时也要预置), 不要在这里重复调
    return 0
}
