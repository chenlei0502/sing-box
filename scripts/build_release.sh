#!/bin/bash
# 生成 code.tar.gz —— 裸脚本 `bash <(curl ...) install` 会从 release 下载它
# 结构必须与上游 233boy/sing-box 的 code.tar.gz 保持一致:
#   ./LICENSE ./README.md ./install.sh ./sing-box.sh ./src/ ./extras/ ./docs/ ./tools/ ./kernel/
set -e
cd "$(dirname "$0")/.."

VER="${1:-v1.21}"
OUT="dist"
PKG="$OUT/pkg"

rm -rf "$PKG"
mkdir -p "$PKG"

cp -a LICENSE README.md install.sh sing-box.sh src extras docs tools kernel "$PKG/"

# 清掉本地编译缓存, 别把 .pyc 打进发布包
find "$PKG" -name "__pycache__" -type d -prune -exec rm -rf {} + 2>/dev/null || true
find "$PKG" -name "*.pyc" -delete 2>/dev/null || true

# 语法自检
for f in install.sh sing-box.sh src/*.sh; do
    bash -n "$f" || {
        echo "语法错误: $f" >&2
        exit 1
    }
done

# 打包: 用 python 的 tarfile 生成, 避免 macOS 的 xattr/AppleDouble 扩展头
# (bsdtar 会写入 LIBARCHIVE.xattr.* , Linux 上解包会刷一串警告),
# 顺带把 mtime/uid/gid 归零, 让同一个 commit 每次打出完全一样的包。
if command -v python3 >/dev/null 2>&1; then
    python3 - "$PKG" "$OUT/code.tar.gz" <<'PYEOF'
import os, sys, tarfile
src, dst = sys.argv[1], sys.argv[2]
names = []
for root, dirs, files in os.walk(src):
    dirs.sort(); files.sort()
    for f in files:
        p = os.path.join(root, f)
        names.append((p, os.path.relpath(p, src)))
names.sort(key=lambda x: x[1])
with tarfile.open(dst, "w:gz", format=tarfile.GNU_FORMAT) as tf:
    for p, rel in names:
        ti = tf.gettarinfo(p, arcname=rel)
        ti.uid = ti.gid = 0
        ti.uname = ti.gname = "root"
        ti.mtime = 0
        with open(p, "rb") as fh:
            tf.addfile(ti, fh)
print("    (python tarfile 打包完成)")
PYEOF
else
    echo "没有 python3, 回退到 tar" >&2
    COPYFILE_DISABLE=1 tar czf "$OUT/code.tar.gz" -C "$PKG" .
fi
echo "==> $OUT/code.tar.gz  ($(du -h "$OUT/code.tar.gz" | cut -f1))"
echo "==> 内容:"
tar tzf "$OUT/code.tar.gz" | sed 's/^/    /'
