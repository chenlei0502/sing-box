// sb-stats —— 读取 sing-box V2Ray Stats API 的按用户累计流量，输出 JSON。
//
// 用法：
//   sb-stats [-addr 127.0.0.1:10000] [-reset] [-pattern user>>>]
//
// 说明：
//   sing-box 服务端在 init() 里把 gRPC 服务名覆写为 v2ray 兼容名
//   "v2ray.core.app.stats.command.StatsService"，而官方生成的客户端 stub
//   硬编码了 "/experimental.v2rayapi.StatsService/..."，直接用 stub 会
//   Unimplemented，所以这里用 conn.Invoke 直接指定完整方法名。
//
// 输出：
//   {"ok":true,"reset":false,"counters":{"user>>>dev-3>>>traffic>>>uplink":123}}
package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"time"

	"github.com/sagernet/sing-box/experimental/v2rayapi"
	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials/insecure"
)

const statsMethod = "/v2ray.core.app.stats.command.StatsService/QueryStats"

func main() {
	addr := flag.String("addr", "127.0.0.1:10000", "sing-box experimental.v2ray_api listen 地址")
	reset := flag.Bool("reset", false, "查询后把服务端计数器清零（返回的是本周期增量）")
	pattern := flag.String("pattern", "", "只返回名字包含该子串的计数器（留空返回全部）")
	timeout := flag.Duration("timeout", 10*time.Second, "gRPC 超时")
	flag.Parse()

	ctx, cancel := context.WithTimeout(context.Background(), *timeout)
	defer cancel()

	conn, err := grpc.NewClient(*addr, grpc.WithTransportCredentials(insecure.NewCredentials()))
	if err != nil {
		fail("connect error: %v", err)
	}
	defer conn.Close()

	req := &v2rayapi.QueryStatsRequest{Reset_: *reset}
	if *pattern != "" {
		req.Pattern = *pattern
		req.Patterns = []string{*pattern}
	}
	resp := &v2rayapi.QueryStatsResponse{}
	if err := conn.Invoke(ctx, statsMethod, req, resp); err != nil {
		fail("query error: %v", err)
	}

	counters := make(map[string]int64, len(resp.GetStat()))
	for _, s := range resp.GetStat() {
		counters[s.GetName()] = s.GetValue()
	}
	out := map[string]any{
		"ok":       true,
		"reset":    *reset,
		"counters": counters,
		"ts":       time.Now().Unix(),
	}
	enc := json.NewEncoder(os.Stdout)
	if err := enc.Encode(out); err != nil {
		fail("encode error: %v", err)
	}
}

func fail(format string, args ...any) {
	fmt.Fprintf(os.Stderr, format+"\n", args...)
	os.Exit(1)
}
