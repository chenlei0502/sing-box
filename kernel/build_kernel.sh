#!/bin/bash
# 编译「带 v2ray_api 的定制内核」。
#
# 为什么需要定制：
#   上游 sing-box 把 experimental.v2ray_api 放在 build tag 后面，
#   官方 release 二进制里是空壳（include/v2rayapi_stub.go）：
#       "v2ray api is not included in this build, rebuild with -tags with_v2ray_api"
#   而「按用户/按终端精确计流量」必须靠它上报 user>>>dev-N 级计数器。
#
# 另外打一个补丁：白名单为空时统计全部用户
#   （上游要求 users 白名单非空才计数 user，改成空 = 全统计）。
#
# 用法：
#   bash kernel/build_kernel.sh                 # 当前架构
#   GOARCH=arm64 bash kernel/build_kernel.sh    # 指定架构
#   SB_VERSION=v1.14.10 bash kernel/build_kernel.sh
#
# 产物：
#   dist/kernel/sing-box-linux-<arch>       内核
#   dist/kernel/sb-stats-linux-<arch>        读 stats 的小工具（Go）
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

SB_VERSION="${SB_VERSION:-v1.14.10}"
GOARCH="${GOARCH:-amd64}"
GOOS="${GOOS:-linux}"
OUT="dist/kernel"
WORK="${WORK:-/tmp/sb-build}"
TAGS="with_quic,with_clash_api,with_v2ray_api"

command -v go >/dev/null 2>&1 || {
    echo "需要 Go 环境（go1.22+）：https://go.dev/dl/" >&2
    exit 1
}

echo "==> 拉取 sing-box ${SB_VERSION}"
rm -rf "$WORK"
git clone --depth 1 --branch "$SB_VERSION" https://github.com/SagerNet/sing-box "$WORK"

echo "==> 打补丁：白名单为空 = 统计全部用户"
cd "$WORK"
git apply "$OLDPWD/kernel/patches/v2rayapi-stats-all-users.patch"
echo "    ok"

echo "==> 复制 sb-stats 工具源码"
mkdir -p cmd/sb-stats
cp -R "$OLDPWD/kernel/cmd/sb-stats/." cmd/sb-stats/

echo "==> 编译内核（tags: ${TAGS}）"
CGO_ENABLED=0 GOOS="$GOOS" GOARCH="$GOARCH" \
    go build -tags "$TAGS" -ldflags "-s -w" -o "$WORK/sing-box" ./cmd/sing-box

echo "==> 编译 sb-stats"
CGO_ENABLED=0 GOOS="$GOOS" GOARCH="$GOARCH" \
    go build -ldflags "-s -w" -o "$WORK/sb-stats" ./cmd/sb-stats

mkdir -p "$OUT"
cp "$WORK/sing-box" "$OUT/sing-box-linux-${GOARCH}"
cp "$WORK/sb-stats" "$OUT/sb-stats-linux-${GOARCH}"
chmod +x "$OUT/sing-box-linux-${GOARCH}" "$OUT/sb-stats-linux-${GOARCH}"

echo "==> 完成："
ls -la "$OUT"
"$OUT/sing-box-linux-${GOARCH}" version | head -6
