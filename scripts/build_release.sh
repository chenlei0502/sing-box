#!/bin/bash
# 生成 code.tar.gz —— 裸脚本 `bash <(curl ...) install` 会从 release 下载它
# 结构必须与上游 233boy/sing-box 的 code.tar.gz 保持一致:
#   ./LICENSE ./README.md ./install.sh ./sing-box.sh ./src/ ./extras/ ./docs/ ./tools/
set -e
cd "$(dirname "$0")/.."

VER="${1:-v1.21}"
OUT="dist"
PKG="$OUT/pkg"

rm -rf "$PKG"
mkdir -p "$PKG"

cp -a LICENSE README.md install.sh sing-box.sh src extras docs tools "$PKG/"

# 语法自检
for f in install.sh sing-box.sh src/*.sh; do
    bash -n "$f" || {
        echo "语法错误: $f" >&2
        exit 1
    }
done

tar czf "$OUT/code.tar.gz" -C "$PKG" .
echo "==> $OUT/code.tar.gz  ($(du -h "$OUT/code.tar.gz" | cut -f1))"
echo "==> 内容:"
tar tzf "$OUT/code.tar.gz" | sed 's/^/    /'
