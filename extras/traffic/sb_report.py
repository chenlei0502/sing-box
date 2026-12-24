#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sb_report.py —— sing-box 流量采集器（把流量上报到 FastVPN 平台）

为什么需要它
------------
平台只负责「记账」，真正知道流量数字的是节点服务器上的 sing-box 内核。
这台机器上跑一个采集器：定期问内核「刚才每个节点、每个终端用了多少流量」，
再把增量 POST 给平台，平台累加进 singbox_traffic_* 表。

数据来源（两种口径，自动选最优的）
----------------------------------
★ 首选：sing-box V2Ray Stats API（内核侧精确计数）
       定制内核编了 with_v2ray_api，打开 experimental.v2ray_api.stats 后，
       内核会按 users[].name（dev-<设备ID>）和 inbound tag 累计字节数，
       计数器的名字长这样：
           user>>>dev-3>>>traffic>>>uplink       该终端的累计上传
           user>>>dev-3>>>traffic>>>downlink     该终端的累计下载
           inbound>>>vless-reality-443-443>>>traffic>>>downlink  该节点的累计下载
       读这个接口靠随内核一起装的 /etc/sing-box/bin/sb-stats（Go 写的 gRPC 小助手，
       因为 Stats API 只有 gRPC，Python 不好直接连）。

       ✅ 优点：计数在内核里，短连接（网页请求）不丢、UDP 不丢、
                 用户名直接就有，不需要猜；增量 = 本次值 - 上次值，误差 0.2% 以内。
       ⚠️ 缺点：需要定制内核。官方内核没编 with_v2ray_api 时会自动降级。

↓ 降级：Clash API + 访问日志（官方内核也能用）
1) 字节数：sing-box 内置 Clash API
       GET http://127.0.0.1:9090/connections
       每条连接带 upload/download 累计值、metadata.type = "<协议>/<inbound tag>"、
       metadata.sourceIP / metadata.sourcePort。
       ⚠️ Clash API **不返回用户名**。

2) 用户名：sing-box 访问日志
       /var/log/sing-box/access.log
       inbound/vless[vless-reality-443-443]: inbound connection from 111.60.22.226:5912
       inbound/vless[vless-reality-443-443]: [dev-3] inbound connection to ...
       日志里带 users[].name（平台写入的 dev-<设备ID>），把
       (节点tag, 源IP, 源端口) -> dev-N 这张映射表建起来，
       就能把 Clash API 的字节数挂到具体终端上。

       ⚠️ 缺点：靠轮询差分，连接在两次轮询之间来了又走就丢了（实测少 30~55%）。

上报地址
    POST {SB_REPORT_URL}
    Header: X-Traffic-Token: {SB_TOKEN}

环境变量（写在 /opt/sb-traffic/sb-report.env，权限 600）
    SB_TOKEN            上报令牌（后台「流量统计」页面可以查看 / 重置）
    SB_SERVER_ID        平台上的服务器ID（0 表示按地址反查）
    SB_SERVER_HOST      服务器对外地址
    SB_REPORT_URL       平台上报地址，默认 http://127.0.0.1:8010/api/v1/admin/singbox/traffic/report
    SB_REPORT_INTERVAL  上报间隔（秒），默认 300（5 分钟）
    SB_API              Clash API 地址，默认 http://127.0.0.1:9090
    SB_SECRET_FILE      Clash API 密钥文件，默认 /etc/sing-box/.clash_api_secret
    SB_ACCESS_LOG       访问日志，默认 /var/log/sing-box/access.log
    SB_POLL             轮询间隔（秒），默认 3
    SB_STATS            统计口径：auto（默认，有定制内核就用 stats）/ 1 / 0
    SB_STATS_BIN        sb-stats 可执行文件，默认 /etc/sing-box/bin/sb-stats
    SB_STATS_ADDR       sing-box v2ray_api 监听地址，默认 127.0.0.1:10000
    SB_STATS_BASE       统计基线文件（重启后接着算增量），默认 /var/lib/sb-traffic/.stats_base.json
    SB_LOG_BACKFILL     启动时回读日志的字节数，默认 1048576（1MB，用来认领存量连接）

重启前结算
    平台在重启内核前会执行 `systemctl kill -s SIGUSR2 sb-report`，
    采集器收到后立刻把这一轮的增量上报一次。这样内核计数归零时，
    「重启前最后一段流量」已经进账，不会凭空消失。

用法
    python3 sb_report.py            # 前台跑（调试用）
    systemctl restart sb-report     # 正式跑（systemd）
"""

import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

# ------------------------------------------------------------------ 配置
API_BASE = os.environ.get("SB_API", "http://127.0.0.1:9090")
SECRET_FILE = os.environ.get("SB_SECRET_FILE", "/etc/sing-box/.clash_api_secret")
ACCESS_LOG = os.environ.get("SB_ACCESS_LOG", "/var/log/sing-box/access.log")
LOG_BACKFILL = int(os.environ.get("SB_LOG_BACKFILL", str(1024 * 1024)) or 0)
REPORT_URL = os.environ.get(
    "SB_REPORT_URL",
    "http://127.0.0.1:8010/api/v1/admin/singbox/traffic/report",
)
TOKEN = os.environ.get("SB_TOKEN", "").strip()
SERVER_ID = int(os.environ.get("SB_SERVER_ID", "0") or 0)
SERVER_HOST = os.environ.get("SB_SERVER_HOST", "").strip()
REPORT_INTERVAL = int(os.environ.get("SB_REPORT_INTERVAL", "300") or 300)
POLL_SEC = float(os.environ.get("SB_POLL", "3") or 3)

# ---- V2Ray Stats（首选口径）----
STATS_MODE = os.environ.get("SB_STATS", "auto").strip().lower()   # auto / 1 / 0
STATS_BIN = os.environ.get("SB_STATS_BIN", "/etc/sing-box/bin/sb-stats").strip()
STATS_ADDR = os.environ.get("SB_STATS_ADDR", "127.0.0.1:10000").strip()
STATS_BASE_FILE = os.environ.get(
    "SB_STATS_BASE", "/var/lib/sb-traffic/.stats_base.json"
).strip()
# 内核主配置（233boy 脚本每次重装/升级节点都会重写它，把 experimental 冲掉）
SB_CFG_FILE = os.environ.get("SB_CFG", "/etc/sing-box/config.json").strip()
# 自愈：多久检查一次 experimental.v2ray_api 有没有掉
SB_HEAL_INTERVAL = int(os.environ.get("SB_HEAL_INTERVAL", "300") or 300)
# 开启统计的内核需要 experimental.v2ray_api.stats
SB_SERVICE = os.environ.get("SB_SERVICE", "sing-box").strip()

# 连接 id -> (upload, download, tag)
_seen = {}
# tag -> {"upload": .., "download": ..}   本轮还没上报的增量
_buckets = {}
# (tag, device) -> {"upload": .., "download": ..}  终端维度增量
_dev_buckets = {}
# 访问日志里解析出来的连接信息
_log_conn = {}    # conn_id -> (tag, ip, port)
_log_dev = {}     # conn_id -> dev-N
_key_dev = {}     # (tag, ip, port) -> dev-N
_running = True

# 全局累计基准（用于兜底，防止连接秒断导致流量丢失）
_last_global_up = None
_last_global_dn = None

# 重启前结算：平台在重启内核前会发 SIGUSR2，让采集器立刻把这一轮增量报上去，
# 这样「重启前最后一段流量」不会因为内核计数归零而凭空消失。
_flush_requested = False
# 内核重启次数（自己数，比 systemd 的 NRestarts 准 —— 手动 restart 不计入 NRestarts）
_restart_count = 0
RESTART_FILE = os.environ.get(
    "SB_RESTART_FILE", "/var/lib/sb-traffic/.restarts.json"
).strip()

# ---- V2Ray Stats 口径的状态 ----
_stats_base = {}      # 计数器名 -> 上一次的值
_stats_ok = False     # 当前是否用的 stats 口径

# 日志解析
RE_LOG_FROM = re.compile(
    r"\[(\d+)\s+\d+ms\].*?inbound/([\w\-]+)\[([^\]]+)\]:\s+inbound connection from\s+"
    r"\[?([0-9a-fA-F:.]+)\]?:(\d+)"
)
RE_LOG_USER = re.compile(
    r"\[(\d+)\s+\d+ms\].*?inbound/([\w\-]+)\[([^\]]+)\]:\s+\[([^\]]+)\]\s+inbound connection to"
)


def log(msg):
    print("[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg), flush=True)


def get_secret():
    try:
        with open(SECRET_FILE) as f:
            return f.read().strip()
    except Exception:
        return ""


def api_get(path, timeout=5):
    req = urllib.request.Request(API_BASE + path)
    secret = get_secret()
    if secret:
        req.add_header("Authorization", "Bearer " + secret)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def parse_type(meta_type):
    """'vless/vless-reality-35291-35291' -> ('vless', 'vless-reality-35291-35291')"""
    if not meta_type or "/" not in meta_type:
        return "", ""
    proto, _, tag = meta_type.partition("/")
    return proto.strip(), tag.strip()


def norm_ip(ip):
    """IPv4-mapped IPv6 归一化成 IPv4，日志和 API 两边才能对上。"""
    ip = (ip or "").strip()
    if ip.startswith("::ffff:"):
        ip = ip[7:]
    return ip


def norm_port(p):
    try:
        return str(int(p))
    except Exception:
        return str(p or "")


# ------------------------------------------------------------------ 访问日志

def _apply_log_line(line):
    """吃一行访问日志，更新 (tag, ip, port) -> device 映射。"""
    m = RE_LOG_FROM.search(line)
    if m:
        cid, _proto, tag, ip, port = m.groups()
        _log_conn[cid] = (tag, norm_ip(ip), norm_port(port))
        return
    m = RE_LOG_USER.search(line)
    if m:
        cid, _proto, tag, device = m.groups()
        device = device.strip()
        if not device:
            return
        _log_dev[cid] = device
        info = _log_conn.get(cid)
        if info:
            _key_dev[info] = device


def read_access_log(backfill=0):
    """增量读访问日志。backfill>0 时先回读文件尾部这么多字节。"""
    try:
        size = os.path.getsize(ACCESS_LOG)
    except Exception:
        return
    pos = _log_pos[0]
    if backfill and size > backfill:
        pos = max(0, size - backfill)
    if size < pos:          # 日志被轮转了
        pos = 0
    if size == pos:
        return
    try:
        with open(ACCESS_LOG, "r", errors="replace") as f:
            f.seek(pos)
            data = f.read()
            new_pos = f.tell()
    except Exception:
        return
    _log_pos[0] = new_pos
    for line in data.splitlines():
        if "inbound connection" in line:
            _apply_log_line(line)


_log_pos = [0]


def lookup_device(tag, ip, port):
    """(tag, ip, port) -> dev-N；认不出来返回空串。"""
    key = (tag, norm_ip(ip), norm_port(port))
    dev = _key_dev.get(key)
    if dev:
        return dev
    # 端口对不上时退化到「同 tag 同 IP」，应付 NAT/端口复用
    for (t, i, _p), d in _key_dev.items():
        if t == tag and i == key[1]:
            return d
    return ""


# ------------------------------------------------------------------ V2Ray Stats

def load_stats_base() -> None:
    """读上次记的统计基线（采集器重启后接着算增量）。"""
    global _stats_base
    try:
        with open(STATS_BASE_FILE, "r") as f:
            data = json.load(f)
        if isinstance(data, dict):
            _stats_base = {str(k): int(v) for k, v in data.items()}
    except Exception:
        _stats_base = {}


def load_restart_count() -> None:
    """读上次记的内核重启次数（采集器自己重启也不丢）。"""
    global _restart_count
    try:
        with open(RESTART_FILE, "r") as f:
            data = json.load(f)
        _restart_count = int(data.get("restarts") or 0)
    except Exception:
        _restart_count = 0


def save_restart_count() -> None:
    try:
        folder = os.path.dirname(RESTART_FILE)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp = RESTART_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"restarts": _restart_count}, f)
        os.replace(tmp, RESTART_FILE)
    except Exception:
        pass


def save_stats_base() -> None:
    try:
        folder = os.path.dirname(STATS_BASE_FILE)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp = STATS_BASE_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(_stats_base, f)
        os.replace(tmp, STATS_BASE_FILE)
    except Exception:
        pass


def fetch_stats():
    """问内核要一份计数器快照。不可用返回 None（调用方降级）。"""
    if not STATS_BIN or not os.path.exists(STATS_BIN):
        return None
    try:
        out = subprocess.run(
            [STATS_BIN, "-addr", STATS_ADDR],
            capture_output=True, text=True, timeout=20,
        )
        if out.returncode != 0:
            return None
        data = json.loads(out.stdout or "{}")
        if not data.get("ok"):
            return None
        counters = data.get("counters")
        if not isinstance(counters, dict):
            return None
        return counters
    except Exception:
        return None


def stats_delta(counters: dict):
    """把计数器快照换算成本轮增量。

    返回 (device_delta, node_delta, restarted)：
        device_delta: {"dev-3": {"upload": .., "download": ..}}   终端维度（跨本机所有节点）
        node_delta:   {"vless-reality-443-443": {...}}           节点维度
        restarted:    True 表示中途发现内核重启过（计数归零）

    内核重启会把内存里的计数清零，所以新值比基线小的时候，
    说明这是新内核重新从 0 开始的，把当前值整段算进来。
    """
    global _stats_base
    device_delta: dict = {}
    node_delta: dict = {}
    restarted = False
    for name, raw in counters.items():
        try:
            val = int(raw)
        except (TypeError, ValueError):
            continue
        parts = str(name).split(">>>")
        if len(parts) < 4:
            continue
        kind, key, direction = parts[0], parts[1], parts[3]
        if direction not in ("uplink", "downlink"):
            continue
        base = _stats_base.get(name)
        if base is None:
            delta = val                       # 第一次见到，整段算新增
        elif val < base:
            delta = val                       # 内核重启过，计数从 0 重新来
            restarted = True
        else:
            delta = val - base
        _stats_base[name] = val
        if delta <= 0:
            continue
        if kind == "user":
            bucket = device_delta.setdefault(key, {"upload": 0, "download": 0})
        elif kind == "inbound":
            bucket = node_delta.setdefault(key, {"upload": 0, "download": 0})
        else:
            continue
        if direction == "uplink":
            bucket["upload"] += delta
        else:
            bucket["download"] += delta
    return device_delta, node_delta, restarted


# ------------------------------------------------------------------ 轮询

def poll_stats():
    """用 V2Ray Stats 口径取一轮增量。返回 False 表示不可用，要降级。"""
    global _stats_ok
    counters = fetch_stats()
    if counters is None:
        _stats_ok = False
        return False
    _stats_ok = True
    device_delta, node_delta, restarted = stats_delta(counters)
    if restarted:
        global _restart_count
        _restart_count += 1
        save_restart_count()
        log("检测到内核重启，统计基线已重置（累计重启 %d 次）" % _restart_count)
    for tag, val in node_delta.items():
        bucket = _buckets.setdefault(tag, {"upload": 0, "download": 0})
        bucket["upload"] += val["upload"]
        bucket["download"] += val["download"]
    for dev, val in device_delta.items():
        # tag 用 "*" 表示「这台服务器上该终端的合计」（跨节点）
        bucket = _dev_buckets.setdefault(("*", dev), {"upload": 0, "download": 0})
        bucket["upload"] += val["upload"]
        bucket["download"] += val["download"]
    save_stats_base()
    return True


def poll_once():
    """拉一次连接列表，把增量记进 _buckets / _dev_buckets。"""
    global _last_global_up, _last_global_dn

    if STATS_MODE != "0" and poll_stats():
        return

    read_access_log()
    data = api_get("/connections")
    conns = data.get("connections") or []
    alive = set()
    known_up = 0
    known_dn = 0
    for c in conns:
        cid = str(c.get("id") or "")
        if not cid:
            continue
        alive.add(cid)
        up = int(c.get("upload") or 0)
        dn = int(c.get("download") or 0)
        md = c.get("metadata") or {}
        proto, tag = parse_type(md.get("type"))
        if not tag:
            continue
        last = _seen.get(cid)
        if last is None:
            # 新连接：本次看到的数字就是它到现在的总量
            _seen[cid] = (up, dn, tag)
            continue
        d_up = max(0, up - last[0])
        d_dn = max(0, dn - last[1])
        if d_up or d_dn:
            bucket = _buckets.setdefault(tag, {"upload": 0, "download": 0})
            bucket["upload"] += d_up
            bucket["download"] += d_dn
            known_up += d_up
            known_dn += d_dn

            device = lookup_device(tag, md.get("sourceIP"), md.get("sourcePort"))
            if device:
                db = _dev_buckets.setdefault((tag, device), {"upload": 0, "download": 0})
                db["upload"] += d_up
                db["download"] += d_dn
        _seen[cid] = (up, dn, tag)
    # 清掉已断开的连接（它们的最后一段增量已经在上面的轮次里计过了）
    for cid in list(_seen.keys()):
        if cid not in alive:
            _seen.pop(cid, None)

    # 兜底：内核全局计数比逐条加起来还多，说明有连接在两次轮询之间
    # 来了又走了。把差额记到 other 标签，别让流量凭空消失。
    total_up = int(data.get("uploadTotal") or 0)
    total_dn = int(data.get("downloadTotal") or 0)
    if _last_global_up is not None:
        gap_up = max(0, (total_up - _last_global_up) - known_up)
        gap_dn = max(0, (total_dn - _last_global_dn) - known_dn)
        if gap_up or gap_dn:
            other = _buckets.setdefault("other", {"upload": 0, "download": 0})
            other["upload"] += gap_up
            other["download"] += gap_dn
    _last_global_up = total_up
    _last_global_dn = total_dn


def restarts():
    """内核重启次数（systemd 的 NRestarts）。取不到就返回 0。"""
    try:
        out = subprocess.run(
            ["systemctl", "show", "-p", "NRestarts", "--value", "sing-box"],
            capture_output=True, text=True, timeout=5,
        )
        return int((out.stdout or "0").strip() or 0)
    except Exception:
        return 0


def build_nodes():
    nodes = []
    for tag, val in _buckets.items():
        if not val["upload"] and not val["download"]:
            continue
        proto = ""
        port = 0
        if tag != "other" and "-" in tag:
            proto = tag.split("-", 1)[0]
            try:
                port = int(tag.rsplit("-", 1)[1])
            except ValueError:
                port = 0
        item = {
            "tag": tag,
            "proto": proto,
            "port": port,
            "upload": val["upload"],
            "download": val["download"],
        }
        devs = []
        for (t, device), dv in _dev_buckets.items():
            if t != tag:
                continue
            if not dv["upload"] and not dv["download"]:
                continue
            devs.append({
                "device": device,
                "upload": dv["upload"],
                "download": dv["download"],
            })
        if devs:
            item["devices"] = devs
        nodes.append(item)
    return nodes


def build_users():
    """终端维度的合计增量（stats 口径下跨本机所有节点）。"""
    users = []
    for (tag, device), val in _dev_buckets.items():
        if tag != "*":
            continue
        if not val["upload"] and not val["download"]:
            continue
        users.append({
            "device": device,
            "upload": val["upload"],
            "download": val["download"],
        })
    return users


def report():
    """把本轮增量 POST 给平台。成功才清空桶。"""
    nodes = build_nodes()
    users = build_users()
    if not nodes and not users:
        log("本轮没有流量，跳过上报")
        return False
    payload = {
        "server_id": SERVER_ID,
        "server_host": SERVER_HOST,
        "restarts": max(_restart_count, restarts()),
        "mode": "stats" if _stats_ok else "clash",
        "nodes": nodes,
    }
    if users:
        payload["users"] = users
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        REPORT_URL, data=body, method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Traffic-Token": TOKEN,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        if data.get("success"):
            total = sum(n["upload"] + n["download"] for n in nodes)
            total += sum(u["upload"] + u["download"] for u in users)
            devs = sum(len(n.get("devices") or []) for n in nodes) + len(users)
            log("[%s] 已上报 %d 个节点 / %d 个终端，共 %s"
                % ("stats" if _stats_ok else "clash", len(nodes), devs, human(total)))
            _buckets.clear()
            _dev_buckets.clear()
            return True
        log("平台返回失败：%s" % data.get("message"))
    except urllib.error.HTTPError as e:
        log("上报 HTTP %s：%s" % (e.code, e.read()[:200].decode("utf-8", "replace")))
    except Exception as e:
        log("上报失败：%s" % e)
    return False


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return "%.1f%s" % (n, unit)
        n /= 1024.0
    return str(n)


def stop(signum, frame):
    global _running
    _running = False
    log("收到信号 %s，退出前再报一次" % signum)


def flush_now(signum, frame):
    """SIGUSR2：立刻把当前增量上报一次（平台重启内核前用来结算流量）。"""
    global _flush_requested
    _flush_requested = True
    log("收到 SIGUSR2，立刻结算并上报一次流量")


# ------------------------------------------------------------------ 自愈
def heal_v2ray_api() -> bool:
    """保证 config.json 里有 experimental.v2ray_api.stats。

    233boy 脚本每次重装/升级节点都会重写 config.json，
    experimental 整块被冲掉 -> 内核不再上报 user>>>dev-N 级计数器，
    流量就只能退化到节点级，终端归因全丢。这里自动补回并重启内核。

    白名单留空 = 统计全部用户（users 不填）。
    """
    if not os.path.exists(SB_CFG_FILE):
        return False
    try:
        with open(SB_CFG_FILE, "r", encoding="utf-8") as fp:
            conf = json.load(fp)
    except Exception as e:
        log("自愈检查：读取 %s 失败 %s" % (SB_CFG_FILE, e))
        return False
    exp = conf.get("experimental") or {}
    v2 = exp.get("v2ray_api") or {}
    stats = v2.get("stats") or {}
    if stats.get("enabled") is True:
        return False
    log("自愈：config.json 缺少 experimental.v2ray_api.stats，正在补回")
    exp["v2ray_api"] = {
        "listen": v2.get("listen") or STATS_ADDR,
        "stats": {"enabled": True},
    }
    conf["experimental"] = exp
    try:
        with open(SB_CFG_FILE, "w", encoding="utf-8") as fp:
            json.dump(conf, fp, ensure_ascii=False, indent=2)
    except Exception as e:
        log("自愈：写回 %s 失败 %s" % (SB_CFG_FILE, e))
        return False
    try:
        subprocess.run(["systemctl", "restart", SB_SERVICE], timeout=60,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        log("自愈：已补回 v2ray_api.stats 并重启 %s" % SB_SERVICE)
    except Exception as e:
        log("自愈：重启 %s 失败 %s" % (SB_SERVICE, e))
    return True


def main():
    global _flush_requested
    if not TOKEN:
        log("没配置 SB_TOKEN，无法上报（去后台「流量统计」页面复制令牌）")
        return 2
    log("采集器启动：上报地址 %s，间隔 %ds" % (REPORT_URL, REPORT_INTERVAL))
    load_restart_count()
    if STATS_MODE != "0":
        load_stats_base()
        probe = fetch_stats()
        if probe is None:
            log("⚠️ 内核 stats 接口不可用（%s），降级为 Clash API 口径" % STATS_ADDR)
        else:
            log("✓ 使用内核 stats 精确口径（%s），已记录 %d 个计数器基线"
                % (STATS_ADDR, len(_stats_base)))
    read_access_log(backfill=LOG_BACKFILL)
    log("回读访问日志：识别到 %d 条终端映射" % len(_key_dev))
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGUSR2, flush_now)
    next_report = time.time() + REPORT_INTERVAL
    next_heal = time.time() + SB_HEAL_INTERVAL
    while _running:
        try:
            poll_once()
        except Exception as e:
            log("轮询失败：%s" % e)
        if time.time() >= next_heal:
            try:
                heal_v2ray_api()
            except Exception as e:
                log("自愈失败：%s" % e)
            next_heal = time.time() + SB_HEAL_INTERVAL
        if _flush_requested:
            _flush_requested = False
            try:
                report()
            except Exception as e:
                log("结算上报失败：%s" % e)
        if time.time() >= next_report:
            report()
            next_report = time.time() + REPORT_INTERVAL
        time.sleep(POLL_SEC)
    try:
        report()
    except Exception:
        pass
    log("采集器退出")
    return 0


if __name__ == "__main__":
    sys.exit(main())
