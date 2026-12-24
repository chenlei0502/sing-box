#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
node2clash.py —— 把 sing-box / v2ray 分享链接 转码成 Clash Verge (Mihomo) 配置文件

支持协议: vless(realty/tls) / trojan / vmess / hysteria2(hy2) / shadowsocks / tuic / anytls

用法:
    python3 node2clash.py "<vless://...>"                      # 输出到 stdout
    python3 node2clash.py "<url1>" "<url2>" -o clash.yaml       # 多节点 -> 文件
    python3 node2clash.py -f links.txt -o clash.yaml            # 从文件批量读取
    python3 node2clash.py "<url>" -o clash.yaml --group 我的节点  # 自定义组名
"""
import argparse
import base64
import json
import os
import sys
from urllib.parse import urlsplit, parse_qs, unquote

# ---------------------------------------------------------------- helpers

def b64d(s: str) -> str:
    s = s.strip()
    s += "=" * (-len(s) % 4)
    try:
        return base64.urlsafe_b64decode(s).decode("utf-8", "replace")
    except Exception:
        try:
            return base64.b64decode(s).decode("utf-8", "replace")
        except Exception:
            return ""


def q(qs, key, default=""):
    """取 query 参数, 忽略大小写"""
    for k, v in qs.items():
        if k.lower() == key.lower():
            return v[0] if isinstance(v, list) else v
    return default


def truthy(v) -> bool:
    return str(v).lower() in ("1", "true", "yes", "on")


# ---------------------------------------------------------------- parsers

def parse_vless(u):
    sp = urlsplit(u)
    qs = parse_qs(sp.query)
    name = unquote(sp.fragment) or "vless"
    uuid = sp.username or ""
    host = sp.hostname
    port = sp.port or 443
    sni = q(qs, "sni") or q(qs, "servername") or q(qs, "peer")
    p = {
        "name": name, "type": "vless",
        "server": host, "port": port,
        "uuid": uuid,
        "udp": True,
        "tls": truthy(q(qs, "security", "")) or sni != "",
        "network": q(qs, "type", "tcp") or "tcp",
    }
    flow = q(qs, "flow")
    if flow:
        p["flow"] = flow
    if p["network"] not in ("tcp",):
        p["network"] = q(qs, "type", "tcp")
    if sni:
        p["servername"] = sni
    fp = q(qs, "fp")
    if fp:
        p["client-fingerprint"] = fp
    if p.get("tls"):
        if q(qs, "security").lower() == "reality":
            ro = {}
            pbk = q(qs, "pbk")
            if pbk:
                ro["public-key"] = pbk
            sid = q(qs, "sid", "")
            ro["short-id"] = sid
            p["reality-opts"] = ro
            p["client-fingerprint"] = fp or "chrome"
        elif truthy(q(qs, "allowinsecure")) or truthy(q(qs, "insecure")):
            p["skip-cert-verify"] = True
    ws = q(qs, "path")
    host_hdr = q(qs, "host")
    if p["network"] in ("ws", "grpc", "http", "h2", "httpupgrade"):
        opts = {}
        if p["network"] == "ws":
            opts["path"] = ws or "/"
            if host_hdr:
                opts["headers"] = {"Host": host_hdr}
        elif p["network"] == "grpc":
            opts["grpc-service-name"] = ws or ""
        p["ws-opts" if p["network"] == "ws" else "grpc-opts"] = opts
    elif host_hdr and p["network"] == "tcp":
        pass
    return p


def parse_vmess(u):
    body = u[len("vmess://"):].split("#")[0]
    raw = b64d(body)
    try:
        j = json.loads(raw)
    except Exception:
        raise ValueError("vmess 链接 base64 解码后不是合法 JSON")
    def g(k, d=""):
        v = j.get(k, d)
        return v if v not in (None, "") else d
    net = g("net", "tcp")
    tls = str(g("tls", "none")).lower() in ("tls", "reality")
    p = {
        "name": g("ps", "vmess"),
        "type": "vmess",
        "server": g("add"),
        "port": int(g("port", 443)),
        "uuid": g("id"),
        "alterId": int(g("aid", 0) or 0),
        "cipher": g("scy", "auto") or "auto",
        "udp": True,
        "tls": tls,
        "network": net,
    }
    host = g("host")
    path = g("path")
    if tls and host and "sni" not in p:
        p["servername"] = host
    if net == "ws":
        p["ws-opts"] = {"path": path or "/"}
        if host:
            p["ws-opts"]["headers"] = {"Host": host}
    elif net == "grpc":
        p["grpc-opts"] = {"grpc-service-name": path or ""}
    if tls:
        p["skip-cert-verify"] = True
    return p


def parse_trojan(u):
    sp = urlsplit(u)
    qs = parse_qs(sp.query)
    name = unquote(sp.fragment) or "trojan"
    p = {
        "name": name, "type": "trojan",
        "server": sp.hostname, "port": sp.port or 443,
        "password": unquote(sp.username or ""),
        "udp": True,
        "tls": True,
        "network": q(qs, "type", "tcp") or "tcp",
    }
    sni = q(qs, "sni") or q(qs, "peer")
    if sni:
        p["servername"] = sni
    if truthy(q(qs, "allowinsecure")) or truthy(q(qs, "insecure")):
        p["skip-cert-verify"] = True
    fp = q(qs, "fp")
    if fp:
        p["client-fingerprint"] = fp
    net = p["network"]
    if net in ("ws", "grpc"):
        path = q(qs, "path")
        if net == "ws":
            p["ws-opts"] = {"path": path or "/"}
            h = q(qs, "host")
            if h:
                p["ws-opts"]["headers"] = {"Host": h}
        else:
            p["grpc-opts"] = {"grpc-service-name": path or ""}
    return p


def parse_hysteria2(u):
    sp = urlsplit(u.replace("hy2://", "hysteria2://"))
    qs = parse_qs(sp.query)
    name = unquote(sp.fragment) or "hysteria2"
    p = {
        "name": name, "type": "hysteria2",
        "server": sp.hostname, "port": sp.port or 443,
        "password": unquote(sp.username or ""),
    }
    alpn = q(qs, "alpn")
    if alpn:
        p["alpn"] = [x for x in alpn.split(",") if x]
    sni = q(qs, "sni")
    if sni:
        p["sni"] = sni
    if truthy(q(qs, "insecure")) or truthy(q(qs, "allowinsecure")):
        p["skip-cert-verify"] = True
    # 证书指纹固定 (Mihomo 字段名 fingerprint)
    pin = q(qs, "pinsha256")
    if pin:
        p["fingerprint"] = pin.replace(":", "").upper()
    obfs = q(qs, "obfs")
    if obfs:
        p["obfs"] = "salamander"
        p["obfs-password"] = q(qs, "obfs-password")
    return p


def parse_tuic(u):
    sp = urlsplit(u)
    qs = parse_qs(sp.query)
    name = unquote(sp.fragment) or "tuic"
    user = unquote(sp.username or "")
    pw = unquote(sp.password or "")
    p = {
        "name": name, "type": "tuic",
        "server": sp.hostname, "port": sp.port or 443,
        "uuid": user, "password": pw,
        "udp": True,
        "alpn": [x for x in q(qs, "alpn").split(",") if x] or ["h3"],
        "sni": q(qs, "sni") or sp.hostname,
        "skip-cert-verify": truthy(q(qs, "allowinsecure")) or truthy(q(qs, "insecure")),
    }
    return p


def parse_ss(u):
    sp = urlsplit(u)
    qs = parse_qs(sp.query)
    name = unquote(sp.fragment) or "ss"
    body = u[len("ss://"):].split("#")[0]
    if "@" in body:
        userinfo, hostport = body.rsplit("@", 1)
        cred = b64d(userinfo)
        if ":" not in cred:                     # 可能是明文 method:password
            cred = unquote(userinfo)
        method, password = cred.split(":", 1)
    else:
        cred = b64d(body)
        method, password = cred.split(":", 1)
        hostport = sp.netloc
    if "]" in hostport:
        host, port = hostport.rsplit(":", 1)
        host = host.strip("[]")
    else:
        host, port = hostport.split(":", 1)
    p = {
        "name": name, "type": "ss",
        "server": host, "port": int(port),
        "cipher": method, "password": password,
        "udp": True,
    }
    return p


def parse_anytls(u):
    sp = urlsplit(u)
    qs = parse_qs(sp.query)
    p = {
        "name": unquote(sp.fragment) or "anytls",
        "type": "anytls",
        "server": sp.hostname, "port": sp.port or 443,
        "password": unquote(sp.username or ""),
        "udp": True,
        "tls": True,
    }
    sni = q(qs, "sni")
    if sni:
        p["sni"] = sni
    if truthy(q(qs, "insecure")) or truthy(q(qs, "allowinsecure")):
        p["skip-cert-verify"] = True
    return p


PARSERS = {
    "vless": parse_vless, "vmess": parse_vmess, "trojan": parse_trojan,
    "hysteria2": parse_hysteria2, "tuic": parse_tuic, "ss": parse_ss,
    "anytls": parse_anytls,
}


def parse_link(u: str):
    u = u.strip()
    scheme = u.split("://", 1)[0].lower()
    if scheme in ("hy2",):
        scheme = "hysteria2"
    fn = PARSERS.get(scheme)
    if not fn:
        raise ValueError("暂不支持的协议: %s" % scheme)
    return fn(u)


# ---------------------------------------------------------------- yaml 输出

def ystr(v):
    """安全的 YAML 双引号字符串"""
    return json.dumps(str(v), ensure_ascii=False)


def dump_proxy(p):
    lines = []
    a = lines.append
    a("  - name: %s" % ystr(p["name"]))
    a("    type: %s" % ystr(p["type"]))
    a("    server: %s" % ystr(p["server"]))
    a("    port: %d" % p["port"])
    for k in ("uuid", "password", "cipher", "flow", "servername", "sni",
              "client-fingerprint", "fingerprint", "alterId"):
        if k in p and p[k] not in (None, ""):
            if k == "alterId":
                a("    alterId: %d" % p[k])
            else:
                a("    %s: %s" % (k, ystr(p[k])))
    for k in ("udp", "tls", "skip-cert-verify"):
        if k in p:
            a("    %s: %s" % (k, "true" if p[k] else "false"))
    if p.get("network") and p["network"] != "tcp":
        a("    network: %s" % ystr(p["network"]))
    if "alpn" in p and p["alpn"]:
        a("    alpn:")
        for x in p["alpn"]:
            a("      - %s" % ystr(x))
    if "reality-opts" in p:
        a("    reality-opts:")
        for k, v in p["reality-opts"].items():
            a("      %s: %s" % (k, ystr(v)))
    for optk in ("ws-opts", "grpc-opts"):
        if optk in p:
            a("    %s:" % optk)
            for k, v in p[optk].items():
                if k == "headers":
                    a("      headers:")
                    for hk, hv in v.items():
                        a("        %s: %s" % (hk, ystr(hv)))
                else:
                    a("      %s: %s" % (k, ystr(v)))
    if "obfs" in p:
        a("    obfs: %s" % ystr(p["obfs"]))
        a("    obfs-password: %s" % ystr(p.get("obfs-password", "")))
    return lines


def build_profile(proxies, group_name="PROXY"):
    L = []
    a = L.append
    a("# Clash Verge / Mihomo 配置 (由 node2clash.py 自动生成)")
    a("# 节点数: %d" % len(proxies))
    a("")
    a("mixed-port: 7890")
    a("allow-lan: false")
    a("bind-address: 127.0.0.1")
    a("mode: rule")
    a("log-level: info")
    a("ipv6: false")
    a("external-controller: 127.0.0.1:9090")
    a("unified-delay: true")
    a("tcp-concurrent: true")
    a("")
    a("dns:")
    a("  enable: true")
    a("  ipv6: false")
    a("  enhanced-mode: fake-ip")
    a("  fake-ip-range: 198.18.0.1/16")
    a("  default-nameserver:")
    a("    - 223.5.5.5")
    a("    - 119.29.29.29")
    a("  nameserver:")
    a("    - https://223.5.5.5/dns-query")
    a("    - https://doh.pub/dns-query")
    a("  fallback:")
    a("    - https://1.1.1.1/dns-query")
    a("    - https://dns.google/dns-query")
    a("  fallback-filter:")
    a("    geoip: true")
    a("    geoip-code: CN")
    a("")
    a("proxies:")
    for p in proxies:
        L.extend(dump_proxy(p))
    a("")
    a("proxy-groups:")
    if len(proxies) > 1:
        a("  - name: 自动选择")
        a("    type: url-test")
        a("    url: https://www.gstatic.com/generate_204")
        a("    interval: 300")
        a("    tolerance: 50")
        a("    proxies:")
        for p in proxies:
            a("      - %s" % ystr(p["name"]))
    a("  - name: %s" % ystr(group_name))
    a("    type: select")
    a("    proxies:")
    if len(proxies) > 1:
        a("      - 自动选择")
    for p in proxies:
        a("      - %s" % ystr(p["name"]))
    a("      - DIRECT")
    a("")
    a("rules:")
    a("  - GEOIP,LAN,DIRECT,no-resolve")
    a("  - GEOSITE,private,DIRECT")
    a("  - GEOSITE,cn,DIRECT")
    a("  - GEOIP,CN,DIRECT")
    a("  - MATCH,%s" % group_name)
    a("")
    return "\n".join(L)


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description="sing-box/v2ray 分享链接 -> Clash Verge (Mihomo) 配置")
    ap.add_argument("urls", nargs="*", help="分享链接")
    ap.add_argument("-f", "--file", help="从文件读取链接(每行一个, # 开头为注释)")
    ap.add_argument("-o", "--output", help="输出文件(默认 stdout)")
    ap.add_argument("--group", default="PROXY", help="策略组名称, 默认 PROXY")
    ap.add_argument("--name", help="给单个节点改名")
    args = ap.parse_args()

    links = list(args.urls)
    if args.file:
        with open(args.file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    links.append(line)
    if not links:
        ap.error("请提供至少一个分享链接, 或用 -f 指定文件")

    proxies, errors = [], []
    for u in links:
        try:
            proxies.append(parse_link(u))
        except Exception as e:
            errors.append("  %s -> %s" % (u[:60], e))
    if args.name and len(proxies) == 1:
        proxies[0]["name"] = args.name
    if not proxies:
        print("没有可解析的节点:", file=sys.stderr)
        for e in errors:
            print(e, file=sys.stderr)
        sys.exit(1)
    for e in errors:
        print("跳过: %s" % e, file=sys.stderr)

    text = build_profile(proxies, args.group)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(text)
        print("已写入 %s (%d 个节点)" % (os.path.abspath(args.output), len(proxies)))
    else:
        print(text)


if __name__ == "__main__":
    main()
