package main

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestSnapshotQuotability(t *testing.T) {
	const portal = "https://pmos.ah.sgcc.com.cn:20080/download?fileId=A3-765"
	if url, hint := snapshotLinks("source_hint: " + portal + "\nurl: https://example.com/doc"); url != "https://example.com/doc" || hint != portal {
		t.Fatal("未能区分收录页面与原件入口")
	}
	if _, hint := snapshotLinks("source_hint: " + portal + "&key=unknown"); hint != "" {
		t.Fatal("意外保留其他查询参数")
	}
	row := "来源：" + portal + " 采集时间：2026-05-21 [本件原件为扫描件/无文本层]"
	if snapshotSourceHint(row) != portal || snapshotSourceHint(strings.Replace(row, ".cn:", ".cn.example.org:", 1)) != "" {
		t.Fatal("快照标注的原件地址识别有误")
	}
	if consultationNotice("关于征求《交易规则》意见的通知", "现行有效") == "" ||
		consultationNotice("交易规则", "征求意见") == "" || consultationNotice("关于交易工作的意见", "现行有效") != "" {
		t.Fatal("拟议规则与正式文件的区分有误")
	}
	const complete = "## [第 1 页](https://example.org)\n\n### [#U0001] 正文\n\n第一条 数据归档。"
	const quantified = "单位为元/兆瓦时，电价为 112 元/兆瓦时。交易周期结束后 6 个月，申报量不低于 5%。"
	if reason := (policySnapshot{}).limitation(quantified, ""); reason != "" {
		t.Fatal(reason)
	}
	const revoked = "原《办法》（发改价格规〔2021〕1455 号）同时废止。"
	var snap policySnapshot
	if snap.limitation(revoked, "发改价格规〔2021〕1455号") == "" || snap.limitation(revoked, "发改价格规〔2025〕1490号") != "" {
		t.Fatal("快照文号与正文所列废止文号的核对有误")
	}
	index := policySnapshot{Clauses: 1, Pages: 1}
	if reason := index.limitation(complete, ""); reason != "" {
		t.Fatal(reason)
	}
	for _, tc := range []struct {
		snapshot policySnapshot
		body     string
	}{
		{index, strings.ReplaceAll(complete, "0001", "0002")},
		{index, strings.ReplaceAll(complete, "第一条 数据归档。", "已发布，请登录交易平台。")},
		{policySnapshot{Quality: "低质文本"}, complete},
		{policySnapshot{Quality: "扫描转录"}, complete},
		{index, "# 关于修订电力中长期...\n\n> 交易中心\n\n" + complete},
		{index, "# 关于修订电力中长期…\n\n> 交易中心\n\n" + complete},
		{policySnapshot{}, "OCR 文本，可能有误 · 置信度 92.78%"},
		{policySnapshot{}, "本方案自发布之日起执行，有效期至月３１日。"},
		{policySnapshot{}, "适用于截至年 12 月 31 日止执行的交易。"},
		{policySnapshot{Clauses: 20, Channel: "reader"}, strings.Repeat("一条\n\n", 19) + "末条"},
		{policySnapshot{Clauses: 22}, "[#U0001]第一段\n\n[#U0002]第二段"},
		{policySnapshot{}, "本月限价为 元/兆瓦时。"},
		{policySnapshot{}, "交易周期结束后个月。"},
		{policySnapshot{}, "最低申报量不低于％。"},
		{policySnapshot{}, "可调节电量应不小于兆瓦时，另有规定除外。"},
		{policySnapshot{}, "按发改价格〔2026〕号印发。"},
		{policySnapshot{}, "附件1：价格表 附件2：时段表"},
	} {
		if tc.snapshot.limitation(tc.body, "") == "" {
			t.Errorf("unreliable text returned as a quotation: %s", tc.body)
		}
	}
}

func TestPolicyArchiveSearchAndShow(t *testing.T) {
	t.Parallel()
	root := t.TempDir()
	if err := os.Mkdir(filepath.Join(root, "docs"), 0755); err != nil {
		t.Fatal(err)
	}
	entries := []policyRecord{
		{ID: "TJ-OLD", Title: "天津结算试行办法", Province: "天津", Category: "结算", Date: "2026-01-01", Status: "已废止", Number: "津示例〔2026〕1号"},
		{ID: "TJ-DRAFT", Title: "天津结算修订稿", Province: "天津", Category: "结算", Date: "2026-10-01", Status: "征求意见"},
		{ID: "HE-NEW", Title: "河北结算办法", Province: "河北", Category: "结算", Date: "2026-01-20", Status: "现行有效"},
	}
	index, err := json.Marshal(entries)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(root, "index.json"), index, 0644); err != nil {
		t.Fatal(err)
	}
	for _, entry := range entries {
		text := "---\r\nurl: \"https://example.com/doc/" + entry.ID + "\"\r\n---\r\n第一条 披露计划。\r\n第二条 结算周期为自然月。\r\n"
		if err := os.WriteFile(filepath.Join(root, "docs", entry.ID+".md"), []byte(text), 0644); err != nil {
			t.Fatal(err)
		}
	}
	for _, tc := range []struct {
		name   string
		args   []string
		want   []string
		absent string
	}{
		{"filters", []string{"search", "--province", "天津", "--category", "结算", "--published-by", "2026-03-01", "--text", "自然月"}, []string{"TJ-OLD", "收录标签"}, "TJ-DRAFT"},
		{"latest body match", []string{"search", "--text", "自然月", "--limit", "1"}, []string{"TJ-DRAFT"}, "TJ-OLD"},
		{"number", []string{"search", "津示例〔2026〕1号", "--limit", "1"}, []string{"TJ-OLD"}, "HE-NEW"},
		{"excerpt", []string{"show", "TJ-OLD", "结算周期"}, []string{"【第二条】", "https://example.com/doc/TJ-OLD", "已废止"}, "披露计划"},
		{"empty search", []string{"search", "--province", "广东"}, []string{"没有找到匹配文档"}, "TJ-OLD"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var out bytes.Buffer
			args := append([]string{"policy", "--archive", root}, tc.args...)
			if err := run(args, &out); err != nil {
				t.Fatal(err)
			}
			for _, want := range tc.want {
				if !strings.Contains(out.String(), want) {
					t.Errorf("missing %q in %s", want, &out)
				}
			}
			if strings.Contains(out.String(), tc.absent) {
				t.Errorf("unexpected %q in %s", tc.absent, &out)
			}
		})
	}
	for _, args := range [][]string{{"show", "../private"}, {"search", "--published-by", "2026-13-01"}} {
		cmd := append([]string{"policy", "--archive", root}, args...)
		if err := run(cmd, &bytes.Buffer{}); err == nil {
			t.Errorf("invalid arguments accepted: %v", args)
		}
	}
}
