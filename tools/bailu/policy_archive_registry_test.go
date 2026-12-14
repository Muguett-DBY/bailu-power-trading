package main

import (
	"bytes"
	"encoding/csv"
	"encoding/json"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

func TestBundledCatalogueCoversEveryPublishedTitle(t *testing.T) {
	root := filepath.Join("..", "..", "knowledge", "documents")
	f, err := os.Open(filepath.Join(root, "catalogue.csv"))
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	rows, err := csv.NewReader(f).ReadAll()
	if err != nil {
		t.Fatal(err)
	}
	files, omitted, err := bundledDocuments(root, "绿电交易价格")
	if err != nil || omitted != 0 || len(files) != len(rows)-1 {
		t.Fatalf("catalogue: %d files, %d omitted, %v; want %d", len(files), omitted, err, len(rows)-1)
	}
	for _, row := range rows[1:] {
		paths := cataloguePaths(rows[1:], "《"+row[1]+"》适用范围")
		if len(paths) == len(files) || !slices.Contains(paths, row[0]) {
			t.Errorf("title %q did not select %s", row[1], row[0])
		}
	}
}

func TestOfficialPolicyDatesAndSources(t *testing.T) {
	t.Parallel()
	home := filepath.Join("..", "..")
	for _, tc := range []struct {
		name string
		args []string
		want []string
	}{
		{"new rule starts later than its issue date", []string{"official", "发改能源规[2025]1656号", "--as-of", "2026-02-28"}, []string{"尚未施行", "印发 2025-12-17", "公开登记 2025-12-26", "施行 2026-03-01", "本地 ECNote 镜像"}},
		{"new rule starts on the cutoff", []string{"official", "cn-medium-2025-1656", "--as-of", "2026-03-01"}, []string{"落在已登记施行区间", "id=20581", "cn-medium-2020-889", "cn-green-2024-1123"}},
		{"old rule is explicitly repealed on the cutoff", []string{"official", "889号", "--as-of", "2026-03-01"}, []string{"已明确废止", "第九十八条", "补充依据"}},
		{"green power chapter is also repealed", []string{"official", "1123号", "--as-of", "2026-03-01"}, []string{"已明确废止", "明确废止 2026-03-01"}},
		{"original term includes its stated last day", []string{"official", "1217号", "--as-of", "2026-10-15"}, []string{"落在已登记施行区间", "原定有效期至 2026-10-15"}},
		{"original term is over without presumed replacement", []string{"official", "1217号", "--as-of", "2026-10-16"}, []string{"已过原定有效期，需核实后续安排"}},
		{"consultation is a draft", []string{"official", "cn-spot-2026-draft", "--as-of", "2026-11-27"}, []string{"文件性质 征求意见稿", "正文需打开官方来源链接"}},
		{"guangxi scope and linked amendment", []string{"official", "--province", "广西", "--category", "结算", "--as-of", "2026-11-27"}, []string{"【gx-spot-settlement-2026-v1】", "【gx-spot-settlement-2026-amendment】", "施行 2026-05-19", "36564.html", "36558.html", "正文需打开官方来源链接"}},
		{"tianjin notice distinguishes working scope", []string{"official", "津工信电力〔2026〕19号", "--as-of", "2026-11-19"}, []string{"文件性质 工作通知", "印发 2026-11-13", "五份附件"}},
		{"specific annex", []string{"official", "津工信电力[2026]19号附件5", "--limit", "1"}, []string{"tj-trading-2027-annex-5", "第七条", "1741号"}},
		{"annex in ordinary Chinese", []string{"official", "津工信电力﹝2026﹞19号附件五"}, []string{"tj-trading-2027-annex-5"}},
		{"no fuzzy substitution for missing annex", []string{"official", "1490号附件五"}, []string{"没有找到匹配的已核验政策"}},
		{"no substitution for a different year", []string{"official", "发改能源规〔2024〕1656号"}, []string{"没有找到匹配的已核验政策"}},
		{"order alias", []string{"official", "国家发展改革委令2024年第20号"}, []string{"国家发展改革委2024年第20号令"}},
		{"review period", []string{"official", "1595号", "--as-of", "2026-12-10"}, []string{"过渡安排"}},
		{"known future effective date", []string{"official", "north-grid-2026-306", "--as-of", "2026-12-01"}, []string{"尚未施行", "施行 2027-01-01", "本地官方原文转录"}},
		{"future assessment is bounded by review date", []string{"official", "north-grid-2026-306", "--as-of", "2027-01-01"}, []string{"按已核验日期推算", "核验日 2026-12-12"}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			var out bytes.Buffer
			args := append([]string{"policy", "--home", home}, tc.args...)
			if err := run(args, &out); err != nil {
				t.Fatal(err)
			}
			for _, want := range tc.want {
				if !strings.Contains(out.String(), want) {
					t.Errorf("missing %q in %s", want, &out)
				}
			}
		})
	}
}

func TestOfficialPolicyCatalogueLinks(t *testing.T) {
	t.Parallel()
	home := filepath.Join("..", "..")
	registry, err := readPolicyRegistry(home)
	if err != nil {
		t.Fatal(err)
	}
	archive, err := os.ReadFile(filepath.Join(home, "knowledge", "ecnote", "index.json"))
	if err != nil {
		t.Fatal(err)
	}
	var records []policyRecord
	if err := json.Unmarshal(archive, &records); err != nil {
		t.Fatal(err)
	}
	recordIDs := make(map[string]bool, len(records))
	for _, record := range records {
		recordIDs[record.ID] = true
	}
	officialIDs := make(map[string]bool, len(registry.Documents))
	for _, doc := range registry.Documents {
		if officialIDs[doc.ID] {
			t.Errorf("duplicate official policy ID %s", doc.ID)
		}
		officialIDs[doc.ID] = true
	}
	seenArchiveIDs := make(map[string]bool)
	for _, doc := range registry.Documents {
		for _, id := range doc.Related {
			if !officialIDs[id] {
				t.Errorf("official policy %s relates to missing official policy %s", doc.ID, id)
			}
		}
		for _, id := range doc.ArchiveIDs {
			if !recordIDs[id] || seenArchiveIDs[id] {
				t.Errorf("official policy %s links to missing or duplicate archive ID %s", doc.ID, id)
			}
			seenArchiveIDs[id] = true
		}
		if doc.LocalDocument != "" {
			if _, err := os.Stat(filepath.Join(home, "knowledge", "documents", doc.LocalDocument)); err != nil {
				t.Errorf("official policy %s links to missing transcript: %v", doc.ID, err)
			}
		}
	}
}

func TestPolicyCommandUsesProjectSnapshotAndPublishedEvidence(t *testing.T) {
	t.Parallel()
	project := t.TempDir()
	home := filepath.Join(project, "framework")
	cache := filepath.Join(project, ".bailu", "ecnote")
	files := map[string]string{
		filepath.Join(project, ".bailu-install.json"): `{"framework":"framework"}`,
		filepath.Join(home, "knowledge", "policy_registry.json"): `{"documents":[{
			"id":"verified-old", "province":"国家", "archive_ids":["OLD"], "repealed_on":"2026-03-01",
			"checked_on":"2026-11-27", "source_url":"https://example.org/rule", "basis":"修订通知"}]}`,
		filepath.Join(home, "knowledge", "handbook", "placeholder.md"): "handbook",
		filepath.Join(home, "knowledge", "ecnote", "evidence.json"):    `{"DAMAGED":["https://example.org/policy.pdf"]}`,
		filepath.Join(cache, "index.json"): `[
			{"id":"OLD","title":"旧政策","status":"现行有效"},
			{"id":"DAMAGED","title":"Cached policy"},
			{"id":"SCAN","title":"扫描文件"},
			{"id":"FOOTER","title":"导航文字"}]`,
		filepath.Join(cache, "docs", "OLD.md"):     "---\nurl: https://example.org/cached\n---\n\n附则：政策条款。\n",
		filepath.Join(cache, "docs", "DAMAGED.md"): "---\nurl: https://example.org/cached\n---\n\n坏字\ufffd\n",
		filepath.Join(cache, "docs", "SCAN.md"):    "---\nurl: https://example.org/cached\n---\n\n[本件原件为扫描件/无文本层]\n",
		filepath.Join(cache, "docs", "FOOTER.md"):  "---\nurl: https://example.org/cached\n---\n\n扫一扫在手机打开当前页面相关稿件：\n",
	}
	for path, content := range files {
		if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	for _, tc := range []struct {
		name string
		args []string
		want []string
	}{
		{"archive search reports both archive and official status", []string{"search", "OLD", "--limit", "1", "--as-of", "2026-03-01"}, []string{"现行有效", "官方版本 国家", "已明确废止"}},
		{"archive excerpt reports official proof separately", []string{"show", "OLD", "附则", "--as-of", "2026-03-01"}, []string{"收录标签 现行有效", "官方来源", "核验依据", "已明确废止"}},
		{"status filter prefers verified repeal", []string{"search", "OLD", "--status", "已废止", "--limit", "1", "--as-of", "2026-03-01"}, []string{"OLD", "已明确废止"}},
		{"damaged text uses official reference", []string{"show", "DAMAGED"}, []string{"Cached policy", "仅用于定位", "https://example.org/policy.pdf"}},
		{"a scanned document is a locator", []string{"show", "SCAN"}, []string{"仅收录扫描件的目录信息", "仅用于定位"}},
		{"a web footer is a locator", []string{"show", "FOOTER"}, []string{"仅保留了网页导航文字", "仅用于定位"}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var out bytes.Buffer
			args := append([]string{"policy", "--home", home}, tc.args...)
			if err := run(args, &out); err != nil {
				t.Fatal(err)
			}
			for _, want := range tc.want {
				if !strings.Contains(out.String(), want) {
					t.Errorf("missing %q in %s", want, &out)
				}
			}
		})
	}
}

func TestPolicyOverlayReadsTheSelectedBody(t *testing.T) {
	project := t.TempDir()
	home := filepath.Join(project, "framework")
	cache := filepath.Join(project, ".bailu", "ecnote")
	bundled := filepath.Join(home, "knowledge", "ecnote")
	files := map[string]string{
		filepath.Join(project, ".bailu-install.json"):                  `{"framework":"framework"}`,
		filepath.Join(home, "knowledge", "policy_registry.json"):       `{"documents":[]}`,
		filepath.Join(home, "knowledge", "handbook", "placeholder.md"): "handbook",
		filepath.Join(cache, ".overlay-v1"):                            "1",
		filepath.Join(cache, "index.json"):                             `[{"id":"A","title":"更新版"},{"id":"C","title":"旧版缺页"},{"id":"D","title":"本地新增"}]`,
		filepath.Join(bundled, "index.json"):                           `[{"id":"A","title":"旧版"},{"id":"B","title":"框架内置"},{"id":"C","title":"补页版","pages":1,"clauses":1}]`,
	}
	for _, row := range []struct{ root, id, text string }{
		{bundled, "A", "原副本"}, {cache, "A", "市场规则更新"}, {bundled, "B", "内置市场规则"},
		{bundled, "C", "## [第 1 页](https://example.org)\n\n### [#U0001] 条文\n\n已补市场规则"},
		{cache, "C", "旧副本"}, {cache, "D", "项目市场规则"},
	} {
		files[filepath.Join(row.root, "docs", row.id+".md")] = "---\nurl: https://example.org\n---\n\n" + row.text
	}
	for path, text := range files {
		if err := os.MkdirAll(filepath.Dir(path), 0755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(path, []byte(text), 0644); err != nil {
			t.Fatal(err)
		}
	}
	for id, want := range map[string]string{"A": "市场规则更新", "B": "内置市场规则", "C": "已补市场规则", "D": "项目市场规则"} {
		var out bytes.Buffer
		if err := run([]string{"policy", "--home", home, "show", id}, &out); err != nil || !strings.Contains(out.String(), want) {
			t.Errorf("show %s: %v, %s", id, err, &out)
		}
	}
	var out bytes.Buffer
	if err := run([]string{"policy", "--home", home, "search", "--text", "市场规则"}, &out); err != nil || strings.Count(out.String(), "\n- ") != 4 {
		t.Errorf("overlay text search: %v, %s", err, &out)
	}
}
