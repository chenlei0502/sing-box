#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shadowrocket / Clash 订阅静态服务"""
import http.server, socketserver, os, time

ROOT = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("SUB_PORT", "18081"))
LOG = "/var/log/singbox-sub.log"


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=ROOT, **kw)

    def guess_type(self, path):
        p = str(path).split("?")[0]
        if p.endswith(("Shadowrocket", ".txt", ".conf", ".yaml", ".yml")):
            return "text/plain; charset=utf-8"
        if p.endswith(".html"):
            return "text/html; charset=utf-8"
        return super().guess_type(path)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        super().end_headers()

    def log_message(self, fmt, *args):
        try:
            with open(LOG, "a", encoding="utf-8") as f:
                f.write("%s  %s  %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"),
                                         self.client_address[0], fmt % args))
        except Exception:
            pass


socketserver.TCPServer.allow_reuse_address = True
with socketserver.TCPServer(("0.0.0.0", PORT), Handler) as httpd:
    httpd.serve_forever()
