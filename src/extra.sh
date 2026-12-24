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

    # ---------------------------------------------------------------- 平台上报口径
    # sb_traffic.py 是本地 SQLite + 面板(独立使用);
    # sb_report.py 是「上报到 FastVPN 平台」的精确口径采集器(按终端归因)。
    if [[ -f $src/sb_report.py ]]; then
        cp -f $src/sb_report.py $EXTRAS_TRAFFIC_DIR/sb_report.py
        chmod +x $EXTRAS_TRAFFIC_DIR/sb_report.py
        # 上报令牌: 后台「流量统计」页面复制。留空也没关系, 填好再 restart 即可。
        if [[ ! -f $EXTRAS_TRAFFIC_DIR/sb-report.env ]]; then
            {
                echo "SB_TOKEN="
                echo "SB_SERVER_ID=0"
                echo "SB_REPORT_URL=http://127.0.0.1:8010/api/v1/admin/singbox/traffic/report"
                echo "SB_REPORT_INTERVAL=30"
                echo "SB_POLL=3"
                echo "SB_STATS=auto"
                echo "SB_STATS_BIN=/etc/sing-box/bin/sb-stats"
            } >$EXTRAS_TRAFFIC_DIR/sb-report.env
            chmod 600 $EXTRAS_TRAFFIC_DIR/sb-report.env
        fi
        if [[ $is_systemd ]]; then
            cp -f $src/units/sb-report.service /etc/systemd/system/
            systemctl enable sb-report.service >/dev/null 2>&1
            systemctl restart sb-report.service >/dev/null 2>&1
            extras_ok "上报采集器: sb-report.service (令牌在 $EXTRAS_TRAFFIC_DIR/sb-report.env 里填 SB_TOKEN)"
        fi
    fi

    # ---------------------------------------------------------------- v2ray_api.stats
    # 终端级计费要靠内核的 v2ray_api 统计(上报 user>>>dev-N 级计数器)。
    # 233boy 脚本每次重写 config.json 都会把这块冲掉, 这里补回去。
    extras_ensure_v2ray_api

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

# 保证 config.json 里有 experimental.v2ray_api.stats(缺了就补 + 重启内核)
extras_ensure_v2ray_api() {
    local cfg=/etc/sing-box/config.json
    [[ -f $cfg ]] || return 1
    local patched
    local bak="$cfg.extras.bak"
    [[ -f $cfg ]] && cp -f $cfg "$bak"
    patched=$(python3 - "$cfg" <<'PYEOF' 2>/dev/null
import json, sys
path = sys.argv[1]
try:
    d = json.load(open(path, encoding="utf-8"))
except Exception:
    print("skip")
    sys.exit(0)
changed = False
exp = d.get("experimental") or {}
v2 = exp.get("v2ray_api") or {}
if (v2.get("stats") or {}).get("enabled") is not True:
    v2.setdefault("listen", "127.0.0.1:10000")
    v2["stats"] = {"enabled": True}
    exp["v2ray_api"] = v2
    d["experimental"] = exp
    changed = True
# DNS 只解析 IPv4: 这类 VPS 往往没有可用 IPv6 出口, 解析到 AAAA 后
# dial 会卡 5 秒超时, 表现为「节点很慢 / 首次打开网页转圈」。
#
# sing-box 1.12 起 DNS server 必须用「新格式」(type/server),
# 旧格式(address)在 1.14 已被移除 —— 写旧格式内核会直接启动失败。
def _migrate_dns_server(s):
    """旧格式 DNS server -> 新格式(type/server)。"""
    if not isinstance(s, dict):
        return None
    if s.get("type"):
        out = dict(s)
        out.setdefault("tag", "dns")
        return out
    addr = str(s.get("address") or "").strip()
    tag = s.get("tag") or "dns"
    if not addr or addr in ("local", "localhost"):
        return {"type": "local", "tag": tag}
    for prefix, typ in (("https://", "https"), ("tls://", "tls"),
                        ("quic://", "quic"), ("h3://", "h3")):
        if addr.startswith(prefix):
            return {"type": typ, "server": addr, "tag": tag}
    return {"type": "udp", "server": addr, "tag": tag}


dns = d.get("dns")
if not isinstance(dns, dict):
    dns = {}
if dns.get("strategy") != "ipv4_only":
    dns["strategy"] = "ipv4_only"
    changed = True
servers = dns.get("servers")
if not isinstance(servers, list) or not servers:
    new_servers = [{"type": "local", "tag": "local"}]
else:
    new_servers = [m for m in (_migrate_dns_server(s) for s in servers) if m]
if new_servers != servers:
    dns["servers"] = new_servers
    changed = True
if dns:
    d["dns"] = dns
if not changed:
    print("skip")
    sys.exit(0)
json.dump(d, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("patched")
PYEOF
)
    if [[ $patched == patched ]]; then
        # 写完先校验: 校验不过就回滚。
        # 内核起不来比少个统计功能致命得多。
        if ! $is_core_bin check -c "$cfg" >/dev/null 2>&1; then
            [[ -f $bak ]] && mv -f "$bak" "$cfg"
            extras_warn "补配置后校验失败, 已回滚(内核保持原样)"
            return 1
        fi
        rm -f "$bak"
        if [[ $is_systemd ]]; then
            systemctl restart sing-box >/dev/null 2>&1
        fi
        extras_ok "已补回 experimental.v2ray_api.stats + DNS 走 IPv4 并重启 sing-box"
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
