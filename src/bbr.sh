# BBR 拥塞控制 + 网络参数调优
#
# 只写 /etc/sysctl.d/99-singbox-bbr.conf，不去改 /etc/sysctl.conf：
# sysctl --system 会先读 /etc/sysctl.conf 再按文件名顺序读 /etc/sysctl.d/，
# 所以这个文件里的值最后生效，重复执行也安全。
#
# 参数来自社区常用的 BBR 调优清单（teddysun 那篇）：
#   - 收发缓冲区拉大：国际线路丢包时，缓冲区大一点能少丢很多数据
#   - tcp_fastopen=3：握手省一个 RTT
#   - tcp_mtu_probing=1：路径 MTU 被中间设备截断时能自动探测
#   - tcp_slow_start_after_idle=0：空闲后重新加速，不用从慢启动重来
_bbr_conf=/etc/sysctl.d/99-singbox-bbr.conf

_open_bbr() {
	cat >"$_bbr_conf" <<'CONF'
# sing-box BBR 调优（自动生成，改动会在下次执行时被覆盖）
net.core.rmem_max = 16777216
net.core.wmem_max = 16777216
net.core.rmem_default = 1048576
net.core.wmem_default = 1048576
net.ipv4.tcp_rmem = 4096 87380 16777216
net.ipv4.tcp_wmem = 4096 65536 16777216
net.ipv4.tcp_congestion_control = bbr
net.core.default_qdisc = fq
net.ipv4.tcp_fastopen = 3
net.ipv4.tcp_mtu_probing = 1
net.ipv4.tcp_slow_start_after_idle = 0
net.ipv4.tcp_notsent_lowat = 16384
net.core.somaxconn = 4096
net.core.netdev_max_backlog = 5000
net.ipv4.tcp_max_syn_backlog = 8192
net.ipv4.tcp_fin_timeout = 15
net.ipv4.tcp_tw_reuse = 1
net.ipv4.tcp_keepalive_time = 300
net.ipv4.tcp_keepalive_intvl = 30
net.ipv4.tcp_keepalive_probes = 5
net.ipv4.ip_local_port_range = 10240 65535
net.ipv4.tcp_syncookies = 1
CONF
	sysctl --system &>/dev/null
	echo
	_green "..已经启用 BBR 优化...."
	echo
}

_try_enable_bbr() {
	local _test1=$(uname -r | cut -d\. -f1)
	local _test2=$(uname -r | cut -d\. -f2)
	if [[ $_test1 -eq 4 && $_test2 -ge 9 ]] || [[ $_test1 -ge 5 ]]; then
		_open_bbr
	else
		err "不支持启用 BBR 优化."
	fi
}
