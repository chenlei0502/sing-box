#!/bin/bash
# 在节点服务器上执行命令（root + 专用密钥）
#
# 用法:
#   ./tools/rr.sh 'sing-box status'
#   ./tools/rr.sh 'systemctl status singbox-sub.service'
#
# 可用环境变量:
#   SB_HOST  默认 <你的服务器IP>
#   SB_PORT  默认 22
#   SB_USER  默认 root
#   SB_KEY   默认 $HOME/.ssh/id_ed25519_singbox
: "${SB_HOST:=<你的服务器IP>}"
: "${SB_PORT:=22}"
: "${SB_USER:=root}"
: "${SB_KEY:=$HOME/.ssh/id_ed25519_singbox}"

if [[ ! -f $SB_KEY ]]; then
    echo "找不到私钥: $SB_KEY" >&2
    echo "设置 SB_KEY=/path/to/id_ed25519 指向你的密钥" >&2
    exit 1
fi

exec ssh -i "$SB_KEY" \
    -o StrictHostKeyChecking=no \
    -o UserKnownHostsFile=/dev/null \
    -o LogLevel=ERROR \
    -o ServerAliveInterval=30 \
    -p "$SB_PORT" "$SB_USER@$SB_HOST" "$@"
