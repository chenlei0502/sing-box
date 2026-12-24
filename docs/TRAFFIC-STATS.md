# 流量统计方案分析（sing-box / <你的服务器IP>）

> 结论先给：**可以做，而且官方二进制就够用** —— 但要用 **Clash API**，
> 不要用文档里看着更"正统"的 **V2Ray API**（官方二进制里根本没编译进去）。
>
> 依据：sing-box 官方文档 + `SagerNet/sing-box` 源码 + 对 `v1.14.10 linux-amd64`
> 官方二进制的符号实证（服务器上跑的就是这个版本）。

---

## 1. 官方提供的两条路，只有半条能用

### 1.1 V2Ray API —— 文档有，官方二进制没有 ❌

官方文档 [V2Ray API](https://sing-box.sagernet.org/en/docs/configuration/experimental/v2ray-api/) 写得很明确：

```json
{
  "listen": "127.0.0.1:8080",
  "stats": {
    "enabled": true,
    "inbounds": ["socks-in"],
    "outbounds": ["proxy", "direct"],
    "users": ["sekai"]
  }
}
```

`stats.users` 就是标准的「按用户统计」——计数器名字是
`user>>><email>>>>traffic>>>uplink` / `...downlink`（源码 `experimental/v2rayapi/stats.go`）。

**但是**：

| 证据 | 结果 |
|---|---|
| 文档页顶部提示 | `V2Ray API is not included by default, see Installation.` |
| 官方构建标签 `release/DEFAULT_BUILD_TAGS` | `with_quic,with_dhcp,with_wireguard,with_utls,with_acme,**with_clash_api**,with_tailscale,…` —— **没有 `with_v2ray_api`** |
| 官方二进制里的构建标签字符串 | `…with_acme,with_clash_api,…` —— 同样没有 `with_v2ray_api` |
| 二进制里 `v2ray.core.app.stats.command.StatsService` 符号数 | **0** |
| 二进制里的报错文案 | `v2ray api is not included in this build, rebuild with -tags with_v2ray_api` |

→ 在官方二进制上写 `experimental.v2ray_api` = **sing-box 直接启动失败**。
想用就得自己装 Go 工具链、`go build -tags with_v2ray_api` 重新编译，
再顶掉 233boy 脚本管理的二进制。**成本与收益完全不成比例，放弃。**

### 1.2 Clash API —— 官方二进制自带 ✅，而且带累计计数器

官方二进制符号检查：

| 符号 | 数量 | 含义 |
|---|---|---|
| `clash-api` | 1 | ✅ Clash API 已编译进去 |
| `traffic manager` | 2 | ✅ 流量管理器已编译进去 |
| `downloadTotal` | 1 | ✅ `/connections` 的累计字段在 |

**关键点：sing-box 1.14 内置了 `trafficcontrol.Manager`**
（源码 `common/trafficcontrol/manager.go` + `tracker.go`），它给**每一条被路由的连接**
（TCP 连接 + UDP 包连接）挂上 `Upload`/`Download` 两个原子计数器，
并提供 `Total()` 返回**进程启动以来的累计上下行字节数**。

Clash API 把这套东西原样暴露出来了（源码 `experimental/clashapi/server.go`）：

```
r.Get("/traffic", traffic(s.ctx, trafficManager))        ← 每秒增量流
r.Mount("/connections", connectionRouter(...))           ← 累计总量 + 每连接明细
```

---

## 2. 推荐方案 A：Clash API `/connections`

### 2.1 开启（一处配置）

`/etc/sing-box/config.json` 顶层加：

```json
"experimental": {
  "clash_api": {
    "external_controller": "127.0.0.1:9090",
    "secret": "<随机串>"
  }
}
```

> 只监听 `127.0.0.1`，别开 `0.0.0.0`；开了 `secret` 就要带
> `Authorization: Bearer <secret>` 请求头。

### 2.2 取数

```bash
curl -s -H "Authorization: Bearer $SECRET" http://127.0.0.1:9090/connections
```

返回结构（源码 `connectionsSnapshot` + `connectionObject.MarshalJSON`）：

```json
{
  "uploadTotal": 123456,        ← 累计上行（进程启动以来）
  "downloadTotal": 987654,      ← 累计下行（进程启动以来）
  "memory": 12345678,
  "connections": [
    {
      "id": "uuid",
      "metadata": {
        "network": "tcp",
        "type": "vless/VLESS-REALITY-443.json",   ← 入站类型/标签 = 节点标识
        "sourceIP": "111.60.22.226",
        "destinationIP": "1.1.1.1",
        "sourcePort": "54321", "destinationPort": "443",
        "host": "example.com"
      },
      "upload": 4096, "download": 65536,           ← 该连接累计
      "start": "2026-12-23T07:00:00Z",
      "chains": ["direct"], "rule": "final"
    }
  ]
}
```

### 2.3 三个接口的语义（容易搞混，源码已确认）

| 接口 | 语义 | 用途 |
|---|---|---|
| `GET /connections` | `uploadTotal`/`downloadTotal` = **累计总量** | ⭐ 记总账用这个 |
| `GET /traffic` | 每秒吐一行 `{"up":Δ,"down":Δ}` 的**增量流** | 实时速度曲线，**不能**当总量 |
| `GET /connections`（每条） | 单连接的累计 + `metadata.type` | ⭐ 按节点分账 |

### 2.4 按节点（=按用户）拆分

`metadata.type` = `<InboundType>/<InboundTag>`，我们 7 个入站的 tag 各不相同：

```
vless/VLESS-REALITY-443.json
vless/VLESS-REALITY-35291.json
hysteria2/Hysteria2-31707.json
tuic/TUIC-2096.json
trojan/Trojan-2087.json
anytls/AnyTLS-8443.json
shadowsocks/Shadowsocks-1080.json
```

采集器维护 `conn_id → (type, last_upload, last_download)`：
每轮用当前值覆盖；发现某个 id 从列表消失 = 连接已关闭 → 把它的最终值**固化**进账本。
这样即使连接断了、sing-box 只保留最近 1000 条已关闭连接，账也不会丢。

> ⚠️ Clash API 的 `/connections` **不返回 user email**，所以「按用户」只能按入站节点区分。
> 我们这里每个节点只有 1 个用户，两者等价。要真按用户拆，得走 1.1 的 v2ray_api（编译成本过高）。

---

## 3. 方案 B：内核之外（不碰 sing-box，适合交叉校验）

### 3.1 nftables / iptables 计数器（按端口 = 按节点）

每个节点一个独立端口，天然可分账：

```bash
# 上行（客户端 → 服务器）
iptables -A INPUT  -p tcp --dport 443    -j ACCEPT   # vless reality
iptables -A INPUT  -p tcp --dport 35291  -j ACCEPT   # vless reality
iptables -A INPUT  -p udp --dport 31707  -j ACCEPT   # hysteria2
iptables -A INPUT  -p udp --dport 2096   -j ACCEPT   # tuic
iptables -A INPUT  -p tcp --dport 2087   -j ACCEPT   # trojan
iptables -A INPUT  -p tcp --dport 8443   -j ACCEPT   # anytls
iptables -A INPUT  -p tcp --dport 1080   -j ACCEPT   # ss2022
# 下行（服务器 → 客户端）用 OUTPUT 的 --sport
iptables -A OUTPUT -p tcp --sport 443    -j ACCEPT
...
```

查：`iptables -L -v -n` 的 pkts/bytes 列就是累计值；`iptables -Z` 归零。

- ✅ 规则在就一直累加，**重启不丢**
- ✅ 零依赖，shell 就够
- ⚠️ 口径是**线路字节**（含 TLS/QUIC 头、握手、重传），比方案 A 的载荷口径大几个百分点
- ⚠️ 要注意别跟 `ufw`/`firewalld` 的规则打架

### 3.2 vnstat（整机口径）

```bash
apt install -y vnstat      # 按网卡/小时/天/月出报表，自带 SQLite
vnstat --oneline b
```

- ✅ 有历史库、日报月报、图表
- ⚠️ 含 SSH、apt、订阅服务等非代理流量
- ⚠️ 只有整网卡一个维度，分不出节点

### 3.3 云厂商面板（最省事）

Evoxt 控制台一般直接显示**月度出站流量**和配额 —— 你要回答「这个月用了多少」，看这里比自建统计更快。

---

## 4. 方案对比与推荐

| 方案 | 官方支持 | 粒度 | 抗重启 | 落地成本 | 评价 |
|---|---|---|---|---|---|
| **A. Clash API `/connections`** | ✅ 官方二进制内置 | 全局累计 + **按入站节点** | ❌ 内存（需自己落盘） | 改 1 处配置 + 1 个采集脚本 | ⭐⭐⭐ **主方案** |
| B. V2Ray API stats | ❌ 官方二进制不含 | 按 user email（最标准） | ❌ 内存 | **需自己编译 sing-box** | ⭐ 不划算 |
| C. nftables 计数器 | 系统级 | 按端口 | ✅ | 纯 shell | ⭐⭐ **交叉校验** |
| D. vnstat | 系统级 | 整机 | ✅ | apt install | ⭐⭐ 整机月报表 |
| E. 云厂商面板 | — | 整机月流量 | ✅ | 0 | ⭐⭐⭐ 配额核对 |

**建议组合：A（记总账 + 分节点） + C（线路字节交叉校验） + E（配额核对）。**

---

## 5. 落地时的坑（务必按顺序处理）

1. **累计值是内存态，sing-box 重启归零。**
   采集器必须检测 sing-box 进程是否重启（记录 PID / `systemctl show -p ActiveEnterTimestamp`），
   重启时把旧 baseline 累加进历史账本再重新计数。`Total()` 会**突然掉到 0**，
   不处理就会算出一堆负数。

2. **口径差异**：A 是**载荷字节**（sing-box 从客户端读写的数据），
   C 是**线路字节**（含加密头 + 重传）。两者相差 3~8% 属正常，
   对外报数时说明用哪个口径。

3. **`/traffic` 不能当总量用** —— 它是每秒增量流，一秒一条 JSON。
   要总量就用 `/connections` 的 `uploadTotal`/`downloadTotal`。

4. **DNS 流量**：`Total()` 把 DNS 出站也算进去（`/connections` 的列表里反而过滤掉了 DNS）。
   量很小，但要做「纯代理流量」口径时要减掉。

5. **`secret` 一定要设**，且 `external_controller` 只绑 `127.0.0.1`。
   我们的 18081 订阅端口是公网暴露的，别把 9090 也暴露出去。

6. **233boy 脚本会重写配置**。手工加的 `experimental.clash_api` 在脚本重跑时可能丢失，
   需要把这段固化进脚本或写个 systemd 守护来校验。

7. **UDP 节点（Hysteria2/TUIC）的包计数**走 `RoutedPacketConnection`，
   字节口径和 TCP 一致，不会有系统性偏差。

---

## 6. 待实施（等服务器 SSH 恢复后执行）

- [ ] 确认 `/etc/sing-box/config.json` 现有 `experimental` 段（233boy 脚本可能已自带 clash_api）
- [ ] 开启 `clash_api`（`127.0.0.1:9090` + `secret`），`sing-box check` 通过后重启
- [ ] 写采集器 `tools/sr_traffic.py`（纯标准库，无依赖）：
      读 `/connections` → 写 `/var/lib/sr-traffic/ledger.json`（含历史、按节点分账、重启检测）
- [ ] systemd timer 每 10s 采集一次；或常驻进程 + 落盘
- [ ] 加 iptables 计数规则做交叉校验
- [ ] 加一个只读查询命令：`./tools/rr.sh 'sr-traffic show'`（今日/总计/按节点）
- [ ] 可选：把统计结果也挂到订阅落地页 `http://<你的服务器IP>:18081/`

---

## 7. 按用户 / 按终端精确计费（v2ray_api stats 口径）

前面 1~6 节是「节点级」统计：能知道这台机器总用了多少、每个节点用了多少，
但**不知道是哪个用户用掉的**。要按用户（终端）计费，必须走内核的
`experimental.v2ray_api`。

### 7.1 为什么官方内核不行

上游 sing-box 把 v2ray_api 放在 build tag 后面：

| 文件 | build tag | 作用 |
|---|---|---|
| `include/v2rayapi.go` | `with_v2ray_api` | 真实现 |
| `include/v2rayapi_stub.go` | `!with_v2ray_api` | 空壳，报错 |

官方 release 二进制是**空壳**：

```
$ sing-box api ...   # 或直接看 include/v2rayapi_stub.go
v2ray api is not included in this build, rebuild with -tags with_v2ray_api
```

`sing-box version` 的 Tags 里没有 `with_v2ray_api` 就是官方版。

### 7.2 定制内核（仓库 kernel/ 目录）

| 文件 | 说明 |
|---|---|
| `kernel/build_kernel.sh` | 一键编译：拉上游 → 打补丁 → 编内核 + sb-stats |
| `kernel/patches/v2rayapi-stats-all-users.patch` | 白名单为空 = 统计**全部**用户（上游默认要求白名单非空才计数 user） |
| `kernel/cmd/sb-stats/main.go` | 读 stats 的小工具，输出 `user>>>dev-N>>>traffic>>>uplink` 这样的 JSON |

编译：

```bash
bash kernel/build_kernel.sh                  # amd64
GOARCH=arm64 bash kernel/build_kernel.sh     # arm64
# 产物: dist/kernel/sing-box-linux-<arch>  dist/kernel/sb-stats-linux-<arch>
```

发布：把两个产物传到 `CUSTOM_KERNEL_REPO`（默认 `chenlei0502/sing-box-kernel`）
的 release，命名 `sing-box-linux-<arch>` / `sb-stats-linux-<arch>`，
安装脚本就会优先拉定制内核（拉不到才退回官方，并提示流量只能统计到节点级）。

### 7.3 内核配置

```json
{
  "experimental": {
    "v2ray_api": {
      "listen": "127.0.0.1:10000",
      "stats": { "enabled": true }
    }
  }
}
```

`stats` 里不填 `users` = 统计全部（补丁把「白名单为空」当成「全统计」）。

⚠️ 233boy 脚本每次重装/升级节点都会重写 `config.json`，`experimental` 整块被冲掉，
一冲掉内核就不再上报终端级计数器，流量悄悄退化成节点级。
所以装了采集器的机器必须有自愈：`src/extra.sh` 的 `extras_ensure_v2ray_api`
+ 采集器自己的 `heal_v2ray_api()`（每 5 分钟检查一次，缺了补回并重启内核）。

### 7.4 采集器

`extras/traffic/sb_report.py`（与 FastVPN 平台仓 `scripts/sb_report.py` 保持同步）：

- 每 3 秒拉一次 stats 快照，和上次基线做差 → 本轮增量
- 内核重启导致计数归零时，基线自动重置，不会算成负数
- 每 30 秒 POST 到平台：`/api/v1/admin/singbox/traffic/report`
  （`Header: X-Traffic-Token`，令牌在后台「流量统计」页面拿）
- 环境变量写在 `/opt/sb-traffic/sb-report.env`（权限 600），systemd 单元 `sb-report.service`

统计口径对照：

| 口径 | 计数器 | 粒度 | 说明 |
|---|---|---|---|
| 终端 | `user>>>dev-3>>>traffic>>>uplink` | 用户 × 终端 | 跨节点汇总，计费用这个 |
| 节点 | `inbound>>>vless-reality-443-443>>>traffic>>>downlink` | 入站节点 | 看板用这个 |
| 整机 | Clash API `uploadTotal/downloadTotal` | 机器 | 交叉校验 |

### 7.5 Shadowsocks 必须开多用户

SS 2022 单密码模式下，所有人共用一个密码，流量全记在
`inbound>>>ss-1080-1080` 上，**归不到任何用户**。
sing-box 支持 SS 多用户（`option.ShadowsocksInboundOptions.Users`）：

```json
{
  "type": "shadowsocks",
  "method": "2022-blake3-aes-256-gcm",
  "password": "<主密钥 base64 PSK>",       // 必须保留，否则内核起不来
  "users": [
    { "name": "dev-3", "password": "<base64 PSK>" },
    { "name": "dev-4", "password": "<base64 PSK>" }
  ]
}
```

坑：2022 系列走多用户时，**主密钥和每个用户密码都必须是合法 base64 PSK**，
长度还要对上加密方式（aes-256-gcm / chacha20 是 32 字节，aes-128-gcm 是 16 字节），
否则内核直接报错起不来。

> 切换成多用户后，客户端的 SS 密码会变，**用户必须重新导入订阅**。

### 7.6 一台设备 = 一个终端 = 一套凭据

同一个人可能有手机、电脑、平板三台设备。要分别计费：

- 平台给每个用户开 N 台终端（后台「订阅设置」默认 3 台）
- 每台终端在每个节点上有**独立凭据**，写进内核 `users[].name`（= `dev-N`）
- 内核按 `metadata.User` 把流量报到 `user>>>dev-N`，采集器据此归账
- 每台终端有**独立的订阅链接**：`/api/v1/subscribe/<token>?device=<终端ID>`
  —— 客户端各自导入自己的那条，两台设备才不会挤成一台

### 7.7 新节点部署检查清单

```bash
sing-box version | grep with_v2ray_api      # 有才支持终端级统计
python3 -c "import json;print(json.load(open('/etc/sing-box/config.json'))['experimental'])"
/etc/sing-box/bin/sb-stats                 # 能输出 user>>>dev-N 就对了
systemctl status sb-report                 # 采集器在跑
journalctl -u sb-report -n 50 | grep 上报   # 有「已上报 N 个终端」
```
