#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 Shadowrocket 订阅/一键导入二维码 (需要 segno: /tmp/qrvenv/bin/python)"""
import os, sys, segno

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "sub")
os.makedirs(OUT, exist_ok=True)

# 用法: python3 tools/make_qr.py [服务器IP] [订阅端口] [订阅路径前缀]
HOST = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("SB_HOST", "")
PORT = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("SB_PORT", "18081")
PREFIX = sys.argv[3] if len(sys.argv) > 3 else os.environ.get("SB_SUB_PREFIX", "Shadowrocket")
if not HOST:
    sys.exit("用法: python3 tools/make_qr.py <服务器IP> [端口] [订阅路径前缀]")

SUB = f"http://{HOST}:{PORT}/{PREFIX}"
CFG = f"http://{HOST}:{PORT}/{PREFIX}.conf"

items = [
    ("qr-subscribe.png", SUB),
    ("qr-deeplink.png", f"shadowrocket://add/{SUB}"),
    ("qr-config.png", f"shadowrocket://config/add/{CFG}"),
]
for fn, data in items:
    qr = segno.make(data, error="m")
    p = os.path.join(OUT, fn)
    qr.save(p, scale=8, border=2, dark="#0b1b3a", light="#ffffff")
    print(f"✅ {p}  <- {data}")
