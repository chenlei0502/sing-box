#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 Shadowrocket 订阅/一键导入二维码 (需要 segno: /tmp/qrvenv/bin/python)"""
import os, segno

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "sub")
os.makedirs(OUT, exist_ok=True)

SUB = "http://<你的服务器IP>:18081/Shadowrocket"
CFG = "http://<你的服务器IP>:18081/Shadowrocket.conf"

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
