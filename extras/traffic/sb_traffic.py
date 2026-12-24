#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sb_traffic.py —— sing-box 流量统计采集器

数据来源: sing-box 内置 Clash API (experimental.clash_api)
  GET /connections  ->  实时连接 + 全局累计 uploadTotal/downloadTotal
  每条连接的 metadata.type = "<InboundType>/<InboundTag>"  => 可按节点分账
  metadata.sourceIP                                     => 可按用户分账

产出:
  /var/lib/sb-traffic/traffic.db  (SQLite, 累积不丢失)
  HTTP 面板 127.0.0.1:9091/      (JSON + HTML 看板)

自愈:
  每 60 秒检查 /etc/sing-box/config.json 里的 experimental.clash_api,
  被 233boy 脚本覆盖时自动补回并重启 sing-box。

用法:
  python3 sb_traffic.py serve      # 采集 + 面板 (systemd 用这个)
  python3 sb_traffic.py report     # 命令行报表
"""
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# ------------------------------------------------------------------ 配置
DB_PATH      = os.environ.get("SB_DB", "/var/lib/sb-traffic/traffic.db")
API_BASE     = os.environ.get("SB_API", "http://127.0.0.1:9090")
SECRET_FILE  = os.environ.get("SB_SECRET_FILE", "/etc/sing-box/.clash_api_secret")
CFG_FILE     = os.environ.get("SB_CFG", "/etc/sing-box/config.json")
CONF_DIR     = os.environ.get("SB_CONF_DIR", "/etc/sing-box/conf")
POLL_SEC     = float(os.environ.get("SB_POLL", "3"))
WEB_PORT     = int(os.environ.get("SB_WEB_PORT", "9091"))
SELFHEAL_SEC = 60

NODE_META = {}


# ------------------------------------------------------------------ 工具
def log(msg):
    print("[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg), flush=True)


def get_secret():
    try:
        with open(SECRET_FILE) as f:
            return f.read().strip()
    except Exception:
        return ""


def api_get(path, timeout=5):
    """调用 Clash API"""
    req = urllib.request.Request(API_BASE + path)
    s = get_secret()
    if s:
        req.add_header("Authorization", "Bearer " + s)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def load_node_meta():
    """从 conf/*.json 读取每个 inbound 的 tag / type / port"""
    meta = {}
    try:
        files = sorted(os.listdir(CONF_DIR))
    except Exception:
        return meta
    for fn in files:
        if not fn.endswith(".json"):
            continue
        try:
            with open(os.path.join(CONF_DIR, fn)) as f:
                d = json.load(f)
        except Exception:
            continue
        for ib in (d.get("inbounds") or []):
            tag = ib.get("tag")
            if tag:
                meta[tag] = {
                    "proto": ib.get("type", "?"),
                    "port": ib.get("listen_port", 0),
                    "file": fn,
                }
    return meta


# ------------------------------------------------------------------ 数据库
def db_open():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    c.executescript("""
    CREATE TABLE IF NOT EXISTS nodes(
        tag TEXT PRIMARY KEY, proto TEXT, port INTEGER,
        upload INTEGER DEFAULT 0, download INTEGER DEFAULT 0,
        first_seen INTEGER, last_seen INTEGER);
    CREATE TABLE IF NOT EXISTS users(
        ip TEXT, node TEXT,
        upload INTEGER DEFAULT 0, download INTEGER DEFAULT 0,
        first_seen INTEGER, last_seen INTEGER,
        PRIMARY KEY(ip, node));
    CREATE TABLE IF NOT EXISTS conns(
        id TEXT PRIMARY KEY, node TEXT, ip TEXT,
        upload INTEGER DEFAULT 0, download INTEGER DEFAULT 0, ts INTEGER);
    CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
    """)
    c.commit()
    return c


def meta_get(c, k, default=None):
    r = c.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    return r[0] if r else default


def meta_set(c, k, v):
    c.execute("INSERT INTO meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
              (k, str(v)))


def human(n):
    n = float(n or 0)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return "%.2f %s" % (n, u)
        n /= 1024
    return "%.2f PB" % n


# ------------------------------------------------------------------ 采集
def collect_once(c):
    """轮询一次 /connections，把增量写入数据库。返回统计字典。"""
    try:
        data = api_get("/connections")
    except Exception as e:
        return {"ok": False, "err": str(e)}

    now = int(time.time())
    live = data.get("connections") or []
    g_up = int(data.get("uploadTotal") or 0)
    g_dn = int(data.get("downloadTotal") or 0)

    prev = {r[0]: (r[1], r[2]) for r in c.execute("SELECT id,upload,download FROM conns")}

    n_up, n_dn = defaultdict(int), defaultdict(int)
    u_up, u_dn = defaultdict(int), defaultdict(int)
    seen = set()

    for x in live:
        cid = x.get("id")
        if not cid:
            continue
        seen.add(cid)
        md = x.get("metadata") or {}
        typ = md.get("type") or ""
        parts = typ.split("/")
        node = parts[1] if len(parts) > 1 else (typ or "unknown")
        ip = md.get("sourceIP") or "-"
        u = int(x.get("upload") or 0)
        d = int(x.get("download") or 0)
        if cid in prev:
            du = max(0, u - prev[cid][0])
            dd = max(0, d - prev[cid][1])
        else:
            # 第一次见到这条连接：把连接建立以来的字节全部计入
            du, dd = u, d
        n_up[node] += du
        n_dn[node] += dd
        u_up[(ip, node)] += du
        u_dn[(ip, node)] += dd
        c.execute("INSERT INTO conns(id,node,ip,upload,download,ts) VALUES(?,?,?,?,?,?) "
                  "ON CONFLICT(id) DO UPDATE SET upload=excluded.upload, "
                  "download=excluded.download, ts=excluded.ts", (cid, node, ip, u, d, now))

    # 清理 1 小时前就没再出现的连接记录
    c.execute("DELETE FROM conns WHERE ts < ?", (now - 3600,))

    # 节点维度
    for tag in set(list(NODE_META.keys()) + list(n_up.keys())):
        m = NODE_META.get(tag, {})
        c.execute(
            "INSERT INTO nodes(tag,proto,port,upload,download,first_seen,last_seen) "
            "VALUES(?,?,?,?,?,?,?) ON CONFLICT(tag) DO UPDATE SET "
            "upload=upload+excluded.upload, download=download+excluded.download, "
            "last_seen=excluded.last_seen, proto=excluded.proto, port=excluded.port",
            (tag, m.get("proto", "?"), m.get("port", 0),
             n_up.get(tag, 0), n_dn.get(tag, 0), now, now))

    # 用户维度
    for (ip, node) in set(list(u_up.keys()) + list(u_dn.keys())):
        c.execute(
            "INSERT INTO users(ip,node,upload,download,first_seen,last_seen) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(ip,node) DO UPDATE SET "
            "upload=upload+excluded.upload, download=download+excluded.download, "
            "last_seen=excluded.last_seen",
            (ip, node, u_up.get((ip, node), 0), u_dn.get((ip, node), 0), now, now))

    # 重启检测: 全局累计值变小 => sing-box 重启过
    last_g = meta_get(c, "global_total", None)
    restarts = int(meta_get(c, "restarts", "0") or 0)
    if last_g is not None and (g_up + g_dn) < int(last_g):
        restarts += 1
        log("检测到 sing-box 重启 (全局累计归零), 重启次数 = %d" % restarts)
    meta_set(c, "global_total", g_up + g_dn)
    meta_set(c, "restarts", restarts)
    meta_set(c, "last_poll", now)
    meta_set(c, "global_up", g_up)
    meta_set(c, "global_dn", g_dn)
    meta_set(c, "live_conns", len(live))
    c.commit()

    return {"ok": True, "global_up": g_up, "global_dn": g_dn,
            "live": len(live), "restarts": restarts,
            "nodes": len(NODE_META), "err": None}


# ------------------------------------------------------------------ 自愈
def ensure_clash_api():
    """保证 config.json 里有 experimental.clash_api（被 233boy 脚本覆盖时补回）"""
    try:
        with open(CFG_FILE) as f:
            d = json.load(f)
    except Exception as e:
        return False, "读取 config.json 失败: %s" % e
    exp = d.get("experimental") or {}
    ca = exp.get("clash_api") or {}
    if ca.get("external_controller"):
        return True, "clash_api 正常 (%s)" % ca.get("external_controller")

    secret = get_secret()
    if not secret:
        return False, "缺少 secret 文件"
    exp["clash_api"] = {"external_controller": "127.0.0.1:9090",
                        "secret": secret, "default_mode": "rule"}
    d["experimental"] = exp
    try:
        tmp = CFG_FILE + ".sbnew"
        with open(tmp, "w") as f:
            json.dump(d, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, CFG_FILE)
        subprocess.run(["/etc/sing-box/bin/sing-box", "check",
                        "-c", CFG_FILE, "-C", CONF_DIR],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        subprocess.run(["systemctl", "restart", "sing-box"], check=False)
        log("自愈: 已补回 experimental.clash_api 并重启 sing-box")
        return True, "已修复"
    except Exception as e:
        return False, "修复失败: %s" % e


# ------------------------------------------------------------------ 报表
def build_stats(c):
    rows = c.execute(
        "SELECT tag, proto, port, upload, download, first_seen, last_seen "
        "FROM nodes ORDER BY (upload+download) DESC").fetchall()
    nodes = []
    for tag, proto, port, up, dn, fs, ls in rows:
        nodes.append({"tag": tag, "proto": proto, "port": port,
                      "upload": up, "download": dn,
                      "total": up + dn, "first_seen": fs, "last_seen": ls})
    urows = c.execute(
        "SELECT ip, node, upload, download, first_seen, last_seen "
        "FROM users ORDER BY (upload+download) DESC").fetchall()
    users = [{"ip": ip, "node": node, "upload": up, "download": dn,
              "total": up + dn, "first_seen": fs, "last_seen": ls}
             for ip, node, up, dn, fs, ls in urows]
    return {
        "nodes": nodes,
        "users": users,
        "totals": {
            "upload": sum(n["upload"] for n in nodes),
            "download": sum(n["download"] for n in nodes),
            "global_upload": int(meta_get(c, "global_up", 0) or 0),
            "global_download": int(meta_get(c, "global_dn", 0) or 0),
            "live_connections": int(meta_get(c, "live_conns", 0) or 0),
            "restarts": int(meta_get(c, "restarts", 0) or 0),
            "first_poll": meta_get(c, "first_poll", 0),
            "last_poll": meta_get(c, "last_poll", 0),
        },
    }


def print_report(c):
    st = build_stats(c)
    t = st["totals"]
    print("=" * 78)
    print("  sing-box 流量统计   生成于 " + time.strftime("%Y-%m-%d %H:%M:%S"))
    print("=" * 78)
    print("  节点总上传 : %s" % human(t["upload"]))
    print("  节点总下载 : %s" % human(t["download"]))
    print("  合计       : %s" % human(t["upload"] + t["download"]))
    print("  活跃连接   : %d    sing-box 重启次数: %d"
          % (t["live_connections"], t["restarts"]))
    print("-" * 78)
    print("  %-34s %-9s %-6s %12s %12s" % ("节点", "协议", "端口", "上传", "下载"))
    print("-" * 78)
    for n in st["nodes"]:
        print("  %-34s %-9s %-6s %12s %12s"
              % (n["tag"][:34], n["proto"], n["port"],
                 human(n["upload"]), human(n["download"])))
    print("-" * 78)
    print("  %-22s %-28s %12s %12s" % ("用户 IP", "节点", "上传", "下载"))
    print("-" * 78)
    for u in st["users"][:40]:
        print("  %-22s %-28s %12s %12s"
              % (u["ip"], u["node"][:28], human(u["upload"]), human(u["download"])))
    print("=" * 78)


# ------------------------------------------------------------------ Web
PAGE = """<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>sing-box 流量统计</title><style>
:root{--bg:#0d1117;--card:#161b22;--bd:#30363d;--fg:#c9d1d9;--dim:#8b949e;--ac:#58a6ff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);
font:14px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:1100px;margin:0 auto;padding:24px 16px}
h1{font-size:20px;margin:0 0 4px}.sub{color:var(--dim);font-size:13px;margin-bottom:20px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin-bottom:24px}
.card{background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:14px 16px}
.card .k{color:var(--dim);font-size:12px;margin-bottom:6px}
.card .v{font-size:20px;font-weight:600;color:var(--ac)}
.card .v small{font-size:12px;color:var(--dim);font-weight:400}
h2{font-size:15px;margin:24px 0 10px;color:var(--fg)}
table{width:100%;border-collapse:collapse;background:var(--card);
border:1px solid var(--bd);border-radius:10px;overflow:hidden;font-size:13px}
th,td{padding:9px 12px;text-align:left;border-bottom:1px solid var(--bd)}
th{background:#1c2128;color:var(--dim);font-weight:500;font-size:12px}
tr:last-child td{border-bottom:none}
td.n{text-align:right;font-variant-numeric:tabular-nums}
.bar{height:5px;background:var(--bd);border-radius:3px;overflow:hidden;margin-top:4px}
.bar i{display:block;height:100%;background:var(--ac)}
.pill{display:inline-block;padding:1px 7px;border-radius:10px;background:#1f6feb22;color:var(--ac);font-size:11px}
footer{color:var(--dim);font-size:12px;margin-top:24px;text-align:center}
</style></head><body><div class="wrap">
<h1>sing-box 流量统计</h1>
<div class="sub">数据源: Clash API · 每 3 秒采集 · <span id="tick"></span></div>
<div class="cards" id="cards"></div>
<h2>节点流量</h2><table id="nt"><thead><tr>
<th>节点</th><th>协议</th><th>端口</th><th style="text-align:right">上传</th>
<th style="text-align:right">下载</th><th style="text-align:right">合计</th></tr></thead><tbody></tbody></table>
<h2>用户流量</h2><table id="ut"><thead><tr>
<th>用户 IP</th><th>节点</th><th style="text-align:right">上传</th>
<th style="text-align:right">下载</th><th style="text-align:right">合计</th></tr></thead><tbody></tbody></table>
<footer>sing-box stack · 仅监听 127.0.0.1</footer>
</div><script>
function h(n){n=+n||0;var u=["B","KB","MB","GB","TB"],i=0;
while(n>=1024&&i<u.length-1){n/=1024;i++;}return n.toFixed(2)+" "+u[i]}
function go(){
 fetch("/api/stats").then(r=>r.json()).then(d=>{
  var t=d.totals,mx=Math.max.apply(null,d.nodes.map(n=>n.total).concat([1]));
  document.getElementById("tick").textContent="更新于 "+new Date().toLocaleTimeString();
  document.getElementById("cards").innerHTML=[
   ["总上传",h(t.upload)],["总下载",h(t.download)],
   ["合计",h(t.upload+t.download)],["活跃连接",t.live_connections],
   ["sing-box 重启",t.restarts+" 次"]
  ].map(c=>'<div class="card"><div class="k">'+c[0]+'</div><div class="v">'+c[1]+
   (c[0]==="sing-box 重启"?"":"")+'</div></div>').join("");
  document.querySelector("#nt tbody").innerHTML=d.nodes.map(n=>
   '<tr><td>'+n.tag+'</td><td><span class="pill">'+n.proto+'</span></td><td>'+n.port+
   '</td><td class="n">'+h(n.upload)+'</td><td class="n">'+h(n.download)+
   '</td><td class="n">'+h(n.total)+'<div class="bar"><i style="width:'+
   (n.total/mx*100).toFixed(1)+'%"></i></div></td></tr>').join("");
  document.querySelector("#ut tbody").innerHTML=d.users.map(u=>
   '<tr><td>'+u.ip+'</td><td>'+u.node+'</td><td class="n">'+h(u.upload)+
   '</td><td class="n">'+h(u.download)+'</td><td class="n">'+h(u.total)+'</td></tr>').join("");
 });
}
go();setInterval(go,5000);
</script></body></html>"""


class WebHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/api/stats"):
            try:
                c = db_open()
                body = json.dumps(build_stats(c), ensure_ascii=False).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception as e:
                self.send_error(500, str(e))
            return
        if self.path in ("/", "/index.html"):
            body = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_error(404)

    def log_message(self, *a):
        pass


def web_thread():
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", WEB_PORT), WebHandler)
        log("Web 面板: http://127.0.0.1:%d/" % WEB_PORT)
        srv.serve_forever()
    except Exception as e:
        log("Web 面板启动失败: %s" % e)


def collector_loop():
    global NODE_META
    NODE_META = load_node_meta()
    c = db_open()
    if not meta_get(c, "first_poll"):
        meta_set(c, "first_poll", int(time.time()))
        c.commit()
    last_heal = 0
    while True:
        r = collect_once(c)
        if not r["ok"]:
            log("采集失败: %s" % r["err"])
            # API 不通 -> 可能是 config.json 被覆盖了
            if time.time() - last_heal > SELFHEAL_SEC:
                last_heal = time.time()
                ok, msg = ensure_clash_api()
                log("自愈检查: %s" % msg)
        else:
            if time.time() - last_heal > SELFHEAL_SEC:
                last_heal = time.time()
                ensure_clash_api()
        time.sleep(POLL_SEC)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "serve"
    if mode == "report":
        c = db_open()
        print_report(c)
        return
    if mode == "heal":
        ok, msg = ensure_clash_api()
        print(("OK  " if ok else "FAIL") + " " + msg)
        return
    if mode == "serve":
        threading.Thread(target=web_thread, daemon=True).start()
        collector_loop()
        return
    print(__doc__)
    sys.exit(1)


if __name__ == "__main__":
    main()
