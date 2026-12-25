# 中转 / 流量转发（relay）
#
# 用途：国内优化的中转机 → 落地机。用户连中转机，中转机把流量 DNAT 转发到
# 落地机的 sing-box 端口，用户看到的节点地址就是中转机 IP。
#
# 用法：
#   sing-box relay add <落地IP> <端口...>      # 同端口转发
#   sing-box relay add <落地IP> 10086:443      # 本地端口:落地端口 映射
#   sing-box relay del <本地端口...>
#   sing-box relay list
#
# 落地IP + 端口也可以直接从平台节点表里抄：
#   sing-box relay add 38.109.200.201 443 2087 8443 1080
#
# 说明：
#   - 规则只加自己那几条，不做整表 iptables-restore（Docker / 面板的规则不受影响）
#   - 开机自动恢复（systemd: singbox-relay.service）

_relay_conf=/etc/sing-box/relay.conf
_relay_apply=/etc/sing-box/relay-apply.sh
_relay_unit=/etc/systemd/system/singbox-relay.service
_relay_sysctl=/etc/sysctl.d/99-singbox-relay.conf

_relay_ip() {
	ip -4 addr show | grep -oP 'inet \K[\d.]+' | grep -v '^127\.' | head -1
}

_relay_init() {
	mkdir -p /etc/sing-box
	touch "$_relay_conf"
	if [[ ! -f "$_relay_sysctl" ]]; then
		cat >"$_relay_sysctl" <<'CONF'
# sing-box 中转转发需要开启转发
net.ipv4.ip_forward = 1
net.ipv4.conf.all.forwarding = 1
CONF
	fi
	sysctl -p "$_relay_sysctl" &>/dev/null
}

# 生成开机自动执行的脚本（内容由 relay.conf 生成）
_relay_write_apply() {
	cat >"$_relay_apply" <<'APPLY'
#!/bin/bash
# sing-box relay: 自动生成，请勿手改（改规则请用 sing-box relay add/del）
conf=/etc/sing-box/relay.conf
[[ -f "$conf" ]] || exit 0
while read -r lport proto rip rport; do
	[[ -z "$lport" ]] && continue
	iptables -t nat -C PREROUTING -p "$proto" --dport "$lport" -j DNAT --to-destination "$rip:$rport" 2>/dev/null ||
		iptables -t nat -A PREROUTING -p "$proto" --dport "$lport" -j DNAT --to-destination "$rip:$rport"
	iptables -t nat -C OUTPUT -p "$proto" --dport "$lport" -j DNAT --to-destination "$rip:$rport" 2>/dev/null ||
		iptables -t nat -A OUTPUT -p "$proto" --dport "$lport" -j DNAT --to-destination "$rip:$rport"
	iptables -t nat -C POSTROUTING -p "$proto" -d "$rip" --dport "$rport" -j MASQUERADE 2>/dev/null ||
		iptables -t nat -A POSTROUTING -p "$proto" -d "$rip" --dport "$rport" -j MASQUERADE
	iptables -C FORWARD -p "$proto" --dport "$lport" -j ACCEPT 2>/dev/null ||
		iptables -A FORWARD -p "$proto" --dport "$lport" -j ACCEPT
	iptables -C FORWARD -p "$proto" -d "$rip" --dport "$rport" -j ACCEPT 2>/dev/null ||
		iptables -A FORWARD -p "$proto" -d "$rip" --dport "$rport" -j ACCEPT
done <"$conf"
APPLY
	chmod +x "$_relay_apply"
}

_relay_write_unit() {
	cat >"$_relay_unit" <<UNIT
[Unit]
Description=sing-box relay (中转/流量转发)
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/bin/bash $_relay_apply
ExecReload=/bin/bash $_relay_apply
ExecStop=/bin/bash -c "sed -i 's/^/-/' /etc/sing-box/relay.conf && /bin/bash $_relay_apply"

[Install]
WantedBy=multi-user.target
UNIT
	systemctl daemon-reload &>/dev/null
	systemctl enable singbox-relay.service &>/dev/null
}

_relay_apply_now() {
	_relay_write_apply
	bash "$_relay_apply"
}

_relay_remove_rules() {
	[[ -f "$_relay_conf" ]] || return 0
	local lport proto rip rport
	while read -r lport proto rip rport; do
		[[ -z "$lport" ]] && continue
		iptables -t nat -D PREROUTING -p "$proto" --dport "$lport" -j DNAT --to-destination "$rip:$rport" 2>/dev/null
		iptables -t nat -D OUTPUT -p "$proto" --dport "$lport" -j DNAT --to-destination "$rip:$rport" 2>/dev/null
		iptables -t nat -D POSTROUTING -p "$proto" -d "$rip" --dport "$rport" -j MASQUERADE 2>/dev/null
		iptables -D FORWARD -p "$proto" --dport "$lport" -j ACCEPT 2>/dev/null
		iptables -D FORWARD -p "$proto" -d "$rip" --dport "$rport" -j ACCEPT 2>/dev/null
	done <"$_relay_conf"
}

relay_add() {
	local rip="$1"
	shift
	[[ -z "$rip" || $# -eq 0 ]] && err "用法: sing-box relay add <落地IP> <端口...>"
	_relay_init
	# 先把旧规则摘掉，等会儿按新配置重加
	_relay_remove_rules
	local spec lport rport proto
	for spec in "$@"; do
		if [[ "$spec" == *:* ]]; then
			lport="${spec%%:*}"
			rport="${spec##*:}"
		else
			lport="$spec"
			rport="$spec"
		fi
		[[ "$lport" =~ ^[0-9]+$ && "$rport" =~ ^[0-9]+$ ]] || err "端口格式不对: $spec"
		for proto in tcp udp; do
			# 同一端口只保留一条
			grep -vE "^${lport} ${proto} " "$_relay_conf" >"$_relay_conf.tmp" 2>/dev/null
			mv "$_relay_conf.tmp" "$_relay_conf"
			echo "$lport $proto $rip $rport" >>"$_relay_conf"
		done
	done
	_relay_apply_now
	_relay_write_unit
	_green "..中转规则已生效.."
	relay_list
}

relay_del() {
	[[ $# -eq 0 ]] && err "用法: sing-box relay del <本地端口...>"
	_relay_init
	_relay_remove_rules
	local p
	for p in "$@"; do
		grep -vE "^${p} " "$_relay_conf" >"$_relay_conf.tmp" 2>/dev/null
		mv "$_relay_conf.tmp" "$_relay_conf"
	done
	_relay_apply_now
	_green "..已删除中转规则.."
	relay_list
}

relay_list() {
	echo
	echo "本机对外地址: $(_relay_ip)"
	echo "规则文件: $_relay_conf"
	echo
	printf "%-8s %-6s %-16s %s\n" "本地端口" "协议" "落地地址" "落地端口"
	if [[ -s "$_relay_conf" ]]; then
		while read -r lport proto rip rport; do
			[[ -z "$lport" ]] && continue
			printf "%-8s %-6s %-16s %s\n" "$lport" "$proto" "$rip" "$rport"
		done <"$_relay_conf"
	else
		echo "（还没有规则）"
	fi
	echo
}
