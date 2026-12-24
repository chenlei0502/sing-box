#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
node2shadowrocket.py —— 把 links.txt (VLESS/Hysteria2/TUIC/Trojan/AnyTLS/SS 分享链接)
                        转换成 Shadowrocket 专用配置。

输出 (默认写到项目根目录):
  <PREFIX>.conf        完整配置: [General]+[Proxy]+[Proxy Group]+[Rule]
  <PREFIX>.txt         纯分享链接, 一行一条 (零风险, Shadowrocket 原生可解析)
  <PREFIX>.base64.txt  上面链接的 base64 (可直接当订阅 URL 返回)

  PREFIX 可用环境变量覆盖: SB_PREFIX=Shadowrocket-1.2.3.4

字段名依据: Shadowrocket 官方手册「编写本地节点」章节 + 官方群组 lazy_group.conf 模板。
用法: python3 tools/node2shadowrocket.py
"""

import base64
import os
import re
import sys
import urllib.parse as urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LINKS_FILE = os.path.join(ROOT, "links.txt")
REF_FILE = os.path.join(ROOT, "reference", "default.conf")
PREFIX = os.environ.get("SB_PREFIX", "Shadowrocket")

SEL = "节点选择"        # select 组: 规则里引用的策略
AUTO = "自动选择"       # url-test 组: 自动挑延迟最低
FB = "故障转移"         # fallback 组
LB = "负载均衡"         # load-balance 组
TEST_URL = "http://www.gstatic.com/generate_204"


# --------------------------------------------------------------------------- #
# 解析
# --------------------------------------------------------------------------- #
def parse_query(qs):
    return {k.lower(): v for k, v in urlparse.parse_qsl(qs, keep_blank_values=True)}


def parse_link(link):
    link = link.strip()
    if not link or link.startswith("#"):
        return None
    scheme, rest = link.split("://", 1)
    scheme = scheme.lower()

    frag = ""
    if "#" in rest:
        rest, frag = rest.split("#", 1)
    name = urlparse.unquote(frag).strip() or "node"

    qs = ""
    if "?" in rest:
        rest, qs = rest.split("?", 1)
    q = parse_query(qs)

    userinfo, hostport = "", rest
    if "@" in rest:
        userinfo, hostport = rest.rsplit("@", 1)
    host, _, port = hostport.rpartition(":")
    host = host.strip("[]")
    try:
        port = int(port)
    except ValueError:
        port = 0

    node = {"scheme": scheme, "name": name, "host": host, "port": port,
            "user": userinfo, "q": q, "link": link}
    return node


def b64d(s):
    s = s.strip()
    s += "=" * (-len(s) % 4)
    try:
        return base64.urlsafe_b64decode(s).decode("utf-8", "replace")
    except Exception:
        return ""


# --------------------------------------------------------------------------- #
# 各协议 -> Shadowrocket 本地节点行
# 格式: 名称=协议,地址,端口,key=value,...
# --------------------------------------------------------------------------- #
def sr_vless(n):
    q = n["q"]
    sni = q.get("sni") or q.get("peer") or n["host"]
    pbk = q.get("pbk") or q.get("public-key") or ""
    fp = q.get("fp") or "chrome"
    p = [f'password={n["user"]}', "tls=true"]
    if q.get("security") == "reality":
        if pbk:
            p += [f"public-key={pbk}", f"pbk={pbk}"]
        sid = q.get("sid") or q.get("short-id") or ""
        if sid:
            p += [f"short-id={sid}", f"sid={sid}"]
    p += [f"peer={sni}", f"sni={sni}"]
    if q.get("flow"):
        p.append(f'flow={q["flow"]}')
    p += [f"fingerprint={fp}", "udp=1", "tfo=1"]
    if q.get("type") and q["type"] not in ("tcp", "raw", ""):
        p.append(f'obfs={q["type"]}')
    p += ["allowInsecure=1"]
    return f'{n["name"]}=vless,{n["host"]},{n["port"]},' + ",".join(p)


def sr_hysteria2(n):
    q = n["q"]
    sni = q.get("sni") or q.get("peer") or n["host"]
    p = [f'auth={n["user"]}', "udp=1", f'peer={sni}', f'sni={sni}']
    alpn = q.get("alpn")
    if alpn:
        p.append(f"alpn={alpn}")
    p += ["allowInsecure=1"]
    return f'{n["name"]}=hysteria2,{n["host"]},{n["port"]},' + ",".join(p)


def sr_tuic(n):
    q = n["q"]
    sni = q.get("sni") or q.get("peer") or n["host"]
    userinfo = n["user"]
    if ":" in userinfo:
        uuid, pw = userinfo.split(":", 1)
    else:
        uuid, pw = userinfo, userinfo
    p = [f"user={uuid}", f"password={pw}", "udp=1", f'peer={sni}', f'sni={sni}']
    alpn = q.get("alpn") or "h3"
    p.append(f"alpn={alpn}")
    p += ["allowInsecure=1"]
    return f'{n["name"]}=tuic,{n["host"]},{n["port"]},' + ",".join(p)


def sr_trojan(n):
    q = n["q"]
    sni = q.get("sni") or q.get("peer") or n["host"]
    p = [f'password={n["user"]}', f'peer={sni}', f'sni={sni}', "udp=1", "tfo=1",
         "allowInsecure=1"]
    return f'{n["name"]}=trojan,{n["host"]},{n["port"]},' + ",".join(p)


def sr_anytls(n):
    q = n["q"]
    sni = q.get("sni") or q.get("peer") or n["host"]
    p = [f'password={n["user"]}', f'peer={sni}', f'sni={sni}', "udp=1", "tfo=1",
         "allowInsecure=1"]
    return f'{n["name"]}=anytls,{n["host"]},{n["port"]},' + ",".join(p)


def sr_ss(n):
    blob = n["user"]
    plain = b64d(blob)
    method, pw = "", blob
    if plain and ":" in plain:
        method, pw = plain.split(":", 1)
    p = [f"password={pw}"]
    if method:
        p.append(f"method={method}")
    p += ["udp=1", "tfo=1"]
    return f'{n["name"]}=ss,{n["host"]},{n["port"]},' + ",".join(p)


DISPATCH = {"vless": sr_vless, "hysteria2": sr_hysteria2, "hy2": sr_hysteria2,
            "tuic": sr_tuic, "trojan": sr_trojan, "anytls": sr_anytls, "ss": sr_ss}


# --------------------------------------------------------------------------- #
# 参考配置 (default.conf) 分段读取
# --------------------------------------------------------------------------- #
def read_sections(path):
    secs, cur, buf = {}, None, []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            m = re.match(r"^\[(.+)\]\s*$", line)
            if m:
                if cur is not None:
                    secs[cur] = buf
                cur, buf = m.group(1).strip(), []
            else:
                buf.append(line)
    if cur is not None:
        secs[cur] = buf
    return secs


def rewrite_rule_policy(lines, old="PROXY", new=SEL):
    out = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            out.append(line)
            continue
        fields = stripped.split(",")
        if old in fields:
            fields = [new if f == old else f for f in fields]
            out.append(",".join(fields))
        else:
            out.append(line)
    return out


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def main():
    links_file = sys.argv[1] if len(sys.argv) > 1 else LINKS_FILE
    ref_file = sys.argv[2] if len(sys.argv) > 2 else REF_FILE

    with open(links_file, encoding="utf-8") as f:
        links = [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]

    nodes, proxy_lines, names = [], [], []
    for ln in links:
        n = parse_link(ln)
        if not n:
            continue
        fn = DISPATCH.get(n["scheme"])
        if not fn:
            print(f"  !! 跳过不支持的协议: {n['scheme']}")
            continue
        nodes.append(n)
        proxy_lines.append(fn(n))
        names.append(n["name"])

    if not nodes:
        print("没有解析到任何节点，退出")
        return 1

    # ---- [General] / [Rule] / [Host] / [URL Rewrite] 来自参考配置 ----
    if os.path.exists(ref_file):
        secs = read_sections(ref_file)
    else:
        print(f"  !! 找不到参考配置 {ref_file}，将生成精简版")
        secs = {}

    general = secs.get("General", [
        "bypass-system = true",
        "skip-proxy = 192.168.0.0/16, 10.0.0.0/8, 172.16.0.0/12, localhost, *.local, captive.apple.com",
        "dns-server = system",
        "fallback-dns-server = system",
        "ipv6 = true",
        "prefer-ipv6 = false",
        "udp-policy-not-supported-behaviour = REJECT",
    ])
    rules = rewrite_rule_policy(secs.get("Rule", ["FINAL," + SEL]))
    host = secs.get("Host", [])
    rewrite = secs.get("URL Rewrite", [])

    # ---- [Proxy Group] ----
    groups = []
    url_opts = f"url={TEST_URL},interval=600,tolerance=50,timeout=5,select=0"
    groups.append(f"{AUTO} = url-test,{','.join(names)},{url_opts}")
    groups.append(f"{FB} = fallback,{','.join(names)},url={TEST_URL},interval=600,timeout=5")
    groups.append(f"{LB} = load-balance,{','.join(names)},url={TEST_URL},interval=600")
    groups.append(f"{SEL} = select,{AUTO},{FB},{LB},{','.join(names)},DIRECT,select=0")

    # ---- 组装 ----
    out = []
    out.append("# Shadowrocket 配置 —— 由 node2shadowrocket.py 自动生成")
    out.append(f"# 节点数: {len(nodes)}   服务器: {nodes[0]['host']}")
    out.append("")
    out.append("[General]")
    out += general
    out.append("")
    out.append("[Proxy]")
    out += proxy_lines
    out.append("")
    out.append("[Proxy Group]")
    out += groups
    out.append("")
    out.append("[Rule]")
    out += rules
    if host:
        out.append("")
        out.append("[Host]")
        out += host
    if rewrite:
        out.append("")
        out.append("[URL Rewrite]")
        out += rewrite
    out.append("")

    conf_path = os.path.join(ROOT, PREFIX + ".conf")
    with open(conf_path, "w", encoding="utf-8") as f:
        f.write("\n".join(out))

    links_txt = "\n".join(n["link"] for n in nodes) + "\n"
    links_path = os.path.join(ROOT, PREFIX + ".txt")
    with open(links_path, "w", encoding="utf-8") as f:
        f.write(links_txt)

    b64 = base64.b64encode(links_txt.encode("utf-8")).decode("ascii")
    b64_path = os.path.join(ROOT, PREFIX + ".base64.txt")
    with open(b64_path, "w", encoding="utf-8") as f:
        f.write(b64 + "\n")

    print(f"✅ {conf_path}")
    print(f"✅ {links_path}")
    print(f"✅ {b64_path}")
    print(f"   节点 {len(nodes)} 个 / 规则 {len([r for r in rules if r.strip() and not r.strip().startswith('#')])} 条")
    for n in nodes:
        print(f"   - {n['name']:<26} {n['scheme']:<10} {n['host']}:{n['port']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
