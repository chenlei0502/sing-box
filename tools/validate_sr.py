#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验 Shadowrocket 配置: 段落 / 节点字段 / 策略组引用 / 规则策略"""
import os
import re
import sys

VALID_PROTO = {"vless", "vmess", "trojan", "hysteria", "hysteria2", "tuic",
               "anytls", "ss", "http", "https", "socks5", "socks5-tls"}
VALID_TYPES = {"select", "url-test", "fallback", "load-balance", "random"}


def sections(path):
    secs, cur = {}, None
    for line in open(path, encoding="utf-8").read().splitlines():
        m = re.match(r"^\[(.+)\]$", line.strip())
        if m:
            cur = m.group(1)
            secs[cur] = []
        elif cur is not None:
            secs[cur].append(line)
    return secs


def main(path):
    secs = sections(path)
    errs, warns = [], []
    for need in ("General", "Proxy", "Proxy Group", "Rule"):
        if need not in secs:
            errs.append(f"缺少 [{need}] 段")

    proxy_names = []
    for ln in secs.get("Proxy", []):
        if not ln.strip():
            continue
        name, _, rest = ln.partition("=")
        name = name.strip()
        f = [x.strip() for x in rest.split(",")]
        if len(f) < 4:
            errs.append(f"[Proxy] 字段不足: {ln[:70]}")
            continue
        proto, host, port = f[0], f[1], f[2]
        if proto not in VALID_PROTO:
            errs.append(f"[Proxy] 未知协议 '{proto}' @ {name}")
        if not port.isdigit():
            errs.append(f"[Proxy] 端口非法 '{port}' @ {name}")
        if not host:
            errs.append(f"[Proxy] 地址为空 @ {name}")
        for kv in f[3:]:
            if "=" not in kv:
                errs.append(f"[Proxy] 参数缺少 '=' : {kv} @ {name}")
        proxy_names.append(name)

    group_names = []
    for ln in secs.get("Proxy Group", []):
        if not ln.strip():
            continue
        name, _, rest = ln.partition("=")
        name = name.strip()
        parts = [x.strip() for x in rest.split(",")]
        if parts[0] not in VALID_TYPES:
            errs.append(f"[Proxy Group] 未知类型 '{parts[0]}' @ {name}")
        group_names.append(name)
        for it in parts[1:]:
            if "=" in it or it in ("DIRECT", "REJECT", "PROXY"):
                continue
            if it not in proxy_names and it not in group_names:
                errs.append(f"[Proxy Group] 引用不存在: {it} @ {name}")

    valid = set(group_names) | {"DIRECT", "REJECT", "PROXY"}
    nrule = 0
    for ln in secs.get("Rule", []):
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        nrule += 1
        f = s.split(",")
        if f[0].upper() == "FINAL":
            pol = f[1] if len(f) > 1 else ""
        else:
            pol = f[2] if len(f) > 2 else ""
        if pol not in valid:
            errs.append(f"[Rule] 未知策略 '{pol}': {s[:60]}")

    print(f"节点 {len(proxy_names)} 个 | 策略组 {len(group_names)} 个 | 规则 {nrule} 条")
    for w in warns:
        print("⚠️ ", w)
    if errs:
        print("❌ 校验失败:")
        for e in errs:
            print("   -", e)
        return 1
    print("✅ 校验通过")
    return 0


if __name__ == "__main__":
    default = os.environ.get("SB_PREFIX", "Shadowrocket") + ".conf"
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else default))
