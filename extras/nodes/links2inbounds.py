#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
link2inbound.py —— 分享链接 -> sing-box 服务端 inbound JSON

用于一键部署时把「客户端分享链接」还原成「服务器端 inbound 配置」。

关键点:
  * REALITY 链接里只有公钥(pbk)，服务端需要私钥(private_key)。
    这里调用 `sing-box generate reality-keypair` 现场生成一对新的，
    并把新的公钥回写到输出的分享链接里 —— 保证服务端和客户端一定配得上。
  * 非 REALITY 的 TLS 节点统一用 /etc/sing-box/bin/tls.{cer,key} 自签证书。

用法:
    python3 link2inbound.py --links links.txt --host 1.2.3.4 \
        --out-dir /etc/sing-box/conf --out-links /etc/sing-box/links.txt \
        --sing-box /etc/sing-box/bin/sing-box
"""
import argparse
import base64
import json
import os
import subprocess
import sys
from urllib.parse import urlsplit, parse_qs, unquote


def b64d(s):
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
    for k, v in qs.items():
        if k.lower() == key.lower():
            return v[0] if isinstance(v, list) else v
    return default


def gen_reality_keypair(sing_box):
    out = subprocess.run([sing_box, "generate", "reality-keypair"],
                         capture_output=True, text=True, check=True).stdout
    priv = pub = ""
    for line in out.splitlines():
        if "PrivateKey" in line:
            priv = line.split(":", 1)[1].strip()
        elif "PublicKey" in line:
            pub = line.split(":", 1)[1].strip()
    if not priv or not pub:
        raise RuntimeError("reality-keypair 生成失败: %r" % out)
    return priv, pub


CERT = {"certificate_path": "/etc/sing-box/bin/tls.cer",
        "key_path": "/etc/sing-box/bin/tls.key"}


def parse(link, host, sing_box):
    """返回 (inbound_dict, 修正后的分享链接 or None)"""
    link = link.strip()
    if not link:
        return None, None
    u = urlsplit(link)
    scheme = u.scheme.lower()
    qs = parse_qs(u.query)
    name = unquote(u.fragment) or "node"
    port = u.port

    if scheme == "vless":
        uuid = u.username
        sec = q(qs, "security", "none")
        sni = q(qs, "sni") or q(qs, "host") or "www.microsoft.com"
        flow = q(qs, "flow")
        sid = q(qs, "sid")
        if sec == "reality":
            priv, pub = gen_reality_keypair(sing_box)
            ib = {
                "tag": "vless-reality-%d" % port,
                "type": "vless",
                "listen": "::",
                "listen_port": port,
                "users": [{"uuid": uuid, "flow": flow or "xtls-rprx-vision"}],
                "tls": {
                    "enabled": True,
                    "server_name": sni,
                    "reality": {
                        "enabled": True,
                        "handshake": {"server": sni, "server_port": 443},
                        "private_key": priv,
                        "short_id": [sid] if sid else [""],
                    },
                },
            }
            new = ("vless://%s@%s:%d?encryption=none&security=reality&flow=%s&type=tcp"
                   "&sni=%s&pbk=%s&fp=chrome#%s"
                   % (uuid, host, port, flow or "xtls-rprx-vision", sni, pub, name))
            return ib, new
        ib = {
            "tag": "vless-tls-%d" % port,
            "type": "vless",
            "listen": "::",
            "listen_port": port,
            "users": [{"uuid": uuid}],
            "tls": dict(CERT, enabled=True, server_name=sni),
        }
        new = ("vless://%s@%s:%d?encryption=none&security=tls&type=tcp&sni=%s#%s"
               % (uuid, host, port, sni, name))
        return ib, new

    if scheme == "trojan":
        pw = unquote(u.username or "")
        sni = q(qs, "sni") or q(qs, "host") or "tls"
        ib = {
            "tag": "trojan-%d" % port,
            "type": "trojan",
            "listen": "::",
            "listen_port": port,
            "users": [{"password": pw}],
            "tls": dict(CERT, enabled=True, server_name=sni),
        }
        new = "trojan://%s@%s:%d?type=tcp&security=tls&insecure=1&allowInsecure=1#%s" % (pw, host, port, name)
        return ib, new

    if scheme in ("hysteria2", "hy2"):
        pw = unquote(u.username or "")
        sni = q(qs, "sni") or "tls"
        ib = {
            "tag": "hysteria2-%d" % port,
            "type": "hysteria2",
            "listen": "::",
            "listen_port": port,
            "users": [{"password": pw}],
            "tls": dict(CERT, enabled=True, server_name=sni, alpn=["h3"]),
        }
        new = "hysteria2://%s@%s:%d?alpn=h3&insecure=1&allowInsecure=1#%s" % (pw, host, port, name)
        return ib, new

    if scheme == "tuic":
        uuid = unquote(u.username or "")
        pw = unquote(u.password or "")
        sni = q(qs, "sni") or "tls"
        ib = {
            "tag": "tuic-%d" % port,
            "type": "tuic",
            "listen": "::",
            "listen_port": port,
            "users": [{"uuid": uuid, "password": pw}],
            "congestion_control": q(qs, "congestion_control", "bbr"),
            "tls": dict(CERT, enabled=True, server_name=sni, alpn=["h3"]),
        }
        new = ("tuic://%s:%s@%s:%d?alpn=h3&insecure=1&allowInsecure=1&congestion_control=bbr#%s"
               % (uuid, pw, host, port, name))
        return ib, new

    if scheme == "ss":
        body = u.netloc.split("@")[0]
        raw = b64d(body)
        if ":" in raw:
            method, pw = raw.split(":", 1)
        else:
            method, pw = "2022-blake3-aes-256-gcm", raw
        pw = unquote(pw)
        ib = {
            "tag": "ss-%d" % port,
            "type": "shadowsocks",
            "listen": "::",
            "listen_port": port,
            "method": method,
            "password": pw,
        }
        enc = base64.urlsafe_b64encode(("%s:%s" % (method, pw)).encode()).decode().rstrip("=")
        new = "ss://%s@%s:%d#%s" % (enc, host, port, name)
        return ib, new

    if scheme == "anytls":
        pw = unquote(u.username or "")
        sni = q(qs, "sni") or "tls"
        ib = {
            "tag": "anytls-%d" % port,
            "type": "anytls",
            "listen": "::",
            "listen_port": port,
            "users": [{"password": pw}],
            "tls": dict(CERT, enabled=True, server_name=sni),
        }
        new = "anytls://%s@%s:%d?insecure=1&allowInsecure=1#%s" % (pw, host, port, name)
        return ib, new

    return None, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--links", required=True)
    ap.add_argument("--host", required=True)
    ap.add_argument("--out-dir", default="/etc/sing-box/conf")
    ap.add_argument("--out-links", default="/etc/sing-box/links.txt")
    ap.add_argument("--sing-box", default="/etc/sing-box/bin/sing-box")
    a = ap.parse_args()

    links = []
    with open(a.links) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                links.append(line)
    if not links:
        print("链接文件为空: %s" % a.links, file=sys.stderr)
        return 1

    os.makedirs(a.out_dir, exist_ok=True)
    out_links, written = [], []
    for i, link in enumerate(links):
        ib, new = parse(link, a.host, a.sing_box)
        if not ib:
            print("跳过不支持的链接: %s" % link[:60], file=sys.stderr)
            continue
        fn = os.path.join(a.out_dir, "sb-%s.json" % ib["tag"])
        with open(fn, "w") as f:
            json.dump({"inbounds": [ib]}, f, indent=2, ensure_ascii=False)
            f.write("\n")
        written.append(fn)
        out_links.append(new)

    with open(a.out_links, "w") as f:
        f.write("\n".join(out_links) + "\n")
    print("生成 %d 个 inbound -> %s" % (len(written), a.out_dir))
    print("分享链接 -> %s" % a.out_links)
    return 0


if __name__ == "__main__":
    sys.exit(main())
