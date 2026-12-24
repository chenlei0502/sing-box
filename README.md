# sing-box 一键部署（chenlei0502 定制版）

基于 [233boy/sing-box](https://github.com/233boy/sing-box) 的定制分支：在原版「一条命令装好 sing-box + 节点管理」之上，
补上了 **流量统计**、**手机订阅**、**分享链接预置节点** 三件事。

---

## 1. 一条命令装好

```bash
bash <(curl -Ls https://raw.githubusercontent.com/chenlei0502/sing-box/main/install.sh) @ install
```

或者不带参数（等价）：

```bash
bash <(curl -Ls https://raw.githubusercontent.com/chenlei0502/sing-box/main/install.sh)
```

> 兼容 Ubuntu / Debian / CentOS / SUSE / Alpine，amd64 与 arm64。
> 内核二进制取自官方 [SagerNet/sing-box](https://github.com/SagerNet/sing-box) release。

### 私有仓库怎么拉（当前仓库是 private，必读）

裸 `curl` 拿不到 private 仓库内容，**必须带 token**。节点机一条命令：

```bash
export GITHUB_TOKEN=ghp_xxxxxxxxxxxxxxxx      # 有 repo 读权限的 PAT
curl -fsSL -H "Authorization: token $GITHUB_TOKEN" \
  https://raw.githubusercontent.com/chenlei0502/sing-box/main/install.sh | bash -s -- @ install
```

脚本内部下载 payload（`code.tar.gz`）时会自动带上同一个 token，无需额外配置。
`GITHUB_TOKEN` 或 `GH_TOKEN` 任选其一。

> **CDN 缓存提醒**：`raw.githubusercontent.com` 有几秒～几分钟的缓存。
> 刚推了新版本却装到旧脚本时，在 URL 后加随机参数破缓存：
> `.../main/install.sh?t=$(date +%s)`

### 想固定到某个版本（生产推荐）

```bash
export GITHUB_TOKEN=ghp_xxxxxxxxxxxxxxxx
curl -fsSL -H "Authorization: token $GITHUB_TOKEN" \
  https://raw.githubusercontent.com/chenlei0502/sing-box/v1.21/install.sh | bash -s -- @ install
```

### 想改脚本来源仓库

```bash
SH_REPO_OWNER=你的账号 SH_REPO_NAME=你的仓库 \
  bash <(curl -Ls https://raw.githubusercontent.com/你的账号/你的仓库/main/install.sh) @ install
```

---

## 2. 装完得到什么

| 组件 | 位置 | 说明 |
|---|---|---|
| sing-box 内核 | `/etc/sing-box/bin/sing-box` | 官方 release 二进制 |
| 管理脚本 | `/etc/sing-box/sh/` | `sing-box` / `sb` 命令 |
| 节点配置 | `/etc/sing-box/conf/*.json` | 每个节点一个文件，`sing-box add` 自动生成 |
| 主配置 | `/etc/sing-box/config.json` | log / dns / ntp / outbounds |
| 自签证书 | `/etc/sing-box/bin/tls.{cer,key}` | TLS 类节点用，CN=tls |
| Clash API | `127.0.0.1:9090` | 流量统计的数据来源，secret 在 `/etc/sing-box/.clash_api_secret` |
| 流量采集器 | `/opt/sb-traffic/` | systemd `sb-traffic.service`，SQLite + 面板 |
| 订阅服务 | `/www/sub/` | systemd `singbox-sub.service`，默认 18081 |
| 分享链接 | `/etc/sing-box/links.txt` | 客户端订阅用 |

systemd 服务：

```
sing-box.service          # 内核
sb-traffic.service        # 流量采集
sb-traffic-watchdog.timer # 每 5 分钟自愈 Clash API
singbox-sub.service       # 订阅服务
```

---

## 3. 安装参数

| 参数 | 说明 |
|---|---|
| `-n, --nodes <file>` | 用分享链接文件预置节点（每行一条 `vless://` / `hy2://` / `tuic://` / `trojan://` / `ss://` / `anytls://`） |
| `--skip-extras` | 只装内核，不装流量统计 / 订阅服务 |
| `--sub-port <port>` | 订阅服务端口，默认 `18081` |
| `-p, --proxy <addr>` | 下载走代理，如 `-p http://127.0.0.1:2333` |
| `-v, --core-version <ver>` | 指定内核版本，如 `-v v1.14.10` |
| `-l, --local-install` | 用当前目录当脚本目录（离线安装） |

示例：装好内核并顺手把几个节点一次性铺上

```bash
# 把分享链接每行一条写进 /root/links.txt，然后：
bash <(curl -Ls https://raw.githubusercontent.com/chenlei0502/sing-box/main/install.sh) @ install -n /root/links.txt
```

> REALITY 节点：链接里只有公钥，脚本会现场调 `sing-box generate reality-keypair` 生成新私钥，
> 并把新公钥回写进 `/etc/sing-box/links.txt`，保证服务端和客户端一定配得上。

---

## 4. 日常管理

```bash
sing-box add          # 交互式添加节点
sing-box list         # 列出所有节点
sing-box status       # 运行状态
sing-box log          # 实时日志
sing-box restart      # 重启
sing-box update       # 升级脚本 + 内核（升级的是本仓库的 release）
sing-box uninstall    # 卸载
```

节点配置目录 `/etc/sing-box/conf/`，每个文件一个节点，改完执行 `sing-box restart`。

---

## 5. 流量统计

```bash
python3 /opt/sb-traffic/sb_traffic.py report   # 命令行报表（按节点/按用户）
curl http://127.0.0.1:9091/                    # JSON 面板
```

数据落在 `/var/lib/sb-traffic/traffic.db`（SQLite，累积不丢）。
原理与踩坑详见 [`docs/TRAFFIC-STATS.md`](docs/TRAFFIC-STATS.md)。

> **自愈**：`233boy` 脚本在 `reinstall` / `update` 时会重写 `config.json`，
> 把 `experimental.clash_api` 冲掉。采集器每 60 秒自检一次，缺失就补回并重启内核；
> systemd timer 每 5 分钟再兜一次底。

---

## 6. 手机订阅

装完直接访问：

```
http://<服务器IP>:18081/           # 订阅页（一键导入按钮 + 二维码）
http://<服务器IP>:18081/links.txt  # 纯分享链接，一行一条
```

Shadowrocket 一键导入链接：

```
shadowrocket://add/http://<服务器IP>:18081/links.txt
```

---

## 7. 卸载注意

`sing-box uninstall` 会 `rm -rf /etc/sing-box`，**节点配置会一起没了**。
本仓库在卸载前会自动备份一份到：

```
/root/sing-box-conf-backup-<时间戳>.tar.gz
```

---

## 8. 目录结构

```
/etc/sing-box/
├── bin/sing-box          # 内核
├── bin/tls.{cer,key}     # 自签证书
├── config.json           # 主配置（含 clash_api）
├── conf/                 # 每个节点一个 json
├── links.txt             # 分享链接
├── sh/                   # 管理脚本 (src/ + extras/)
└── .clash_api_secret     # clash_api secret
/opt/sb-traffic/          # 流量采集器
/www/sub/                 # 订阅服务
/var/lib/sb-traffic/      # SQLite 数据
```

---

## 9. 文档

| 文档 | 内容 |
|---|---|
| [docs/部署与客户端配置.md](docs/部署与客户端配置.md) | Clash Verge / Shadowrocket 配置、速度排查、SSH 密钥、hairpin 修复 |
| [docs/TRAFFIC-STATS.md](docs/TRAFFIC-STATS.md) | 流量统计方案与实现细节 |

---

## 10. 工具

| 脚本 | 用途 |
|---|---|
| `tools/node2clash.py` | 分享链接 → Clash / Clash Verge 配置 |
| `tools/node2shadowrocket.py` | 分享链接 → Shadowrocket 完整配置 |
| `tools/validate_sr.py` | 校验 Shadowrocket 配置 |
| `tools/make_qr.py` | 生成二维码（订阅页用） |

---

## 11. 相关仓库

- 本仓库 `chenlei0502/sing-box` —— sing-box 内核 + 节点 + 流量统计 + 订阅
- `chenlei0502/fastvpn-stack` —— FastVPN 管理平台（Docker 一键部署）

## License

沿用上游 [LICENSE](LICENSE)。
