package main

import (
	"encoding/json"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
)

// The archive supplies publication metadata and document text. Its dates and
// status labels describe the snapshot, and do not establish legal validity.
type policyRecord struct {
	policySnapshot
	root      *os.Root
	ID        string `json:"id"`
	Title     string `json:"title"`
	Province  string `json:"province"`
	Category  string `json:"category"`
	Date      string `json:"date"`
	Status    string `json:"status"`
	Publisher string `json:"publisher"`
	Number    string `json:"doc_no"`
}

var policyID = regexp.MustCompile(`^[A-Za-z0-9_-]+$`)
var archiveReference = regexp.MustCompile(`(?i)^[A-Z]{2,8}-[A-Z0-9]+-(?:[A-Z]+-)?20[0-9]{2}(?:[0-9]{4})?-[A-Z0-9-]+$`)

func projectPolicyArchive(home string) (string, error) {
	home, err := filepath.Abs(home)
	if err != nil {
		return "", err
	}
	for dir := home; ; dir = filepath.Dir(dir) {
		record, err := os.ReadFile(filepath.Join(dir, ".bailu-install.json"))
		if err == nil {
			var installed struct {
				Framework string `json:"framework"`
			}
			if err := json.Unmarshal(record, &installed); err != nil {
				return "", fmt.Errorf("读取部署记录：%w", err)
			}
			if filepath.Join(dir, installed.Framework) == home {
				archive := filepath.Join(dir, ".bailu", "ecnote")
				if _, err := os.Stat(filepath.Join(archive, "index.json")); err == nil {
					return archive, nil
				} else if !os.IsNotExist(err) {
					return "", err
				}
				break
			}
		} else if !os.IsNotExist(err) {
			return "", err
		}
		if filepath.Dir(dir) == dir {
			break
		}
	}
	return filepath.Join(home, "knowledge", "ecnote"), nil
}

func policyCommand(o options, out io.Writer) error {
	if len(o.words) == 0 {
		return fmt.Errorf("请选择 bailu policy search、bailu policy show 或 bailu policy official")
	}
	var allowed []string
	switch o.words[0] {
	case "official":
		return officialPolicies(o, out)
	case "search":
		allowed = []string{"archive", "province", "category", "status", "published-by", "text", "limit", "as-of"}
	case "show":
		allowed = []string{"archive", "as-of"}
		if len(o.words) < 2 || !policyID.MatchString(o.words[1]) {
			return fmt.Errorf("bailu policy show 需要有效的文档 ID")
		}
	default:
		return fmt.Errorf("不认识的政策库命令 %q", o.words[0])
	}
	if err := o.only(allowed...); err != nil {
		return err
	}
	asOf, err := policyDate(o, "as-of")
	if err != nil {
		return err
	}
	archive := o.flag("archive", "")
	var bundled, evidencePath string
	var registry policyRegistry
	if archive == "" {
		home, err := frameworkDir(o.home)
		if err != nil {
			return err
		}
		archive, err = projectPolicyArchive(home)
		if err != nil {
			return err
		}
		bundled = filepath.Join(home, "knowledge", "ecnote")
		evidencePath = filepath.Join(bundled, "evidence.json")
		registry, err = readPolicyRegistry(home)
		if err != nil {
			return err
		}
	} else if asOf != "" {
		return fmt.Errorf("--as-of 需要框架自带的官方政策目录，去掉 --archive 或使用 bailu policy official")
	}
	if _, err := os.Stat(filepath.Join(archive, ".sync-change", ".ready")); err == nil {
		return fmt.Errorf("ECNote 更新尚未提交，请先运行 ecnote_sync.py --update")
	}
	root, err := os.OpenRoot(archive)
	if err != nil {
		return fmt.Errorf("打开政策库 %s：%w", archive, err)
	}
	defer root.Close()
	records, err := policyRows(root)
	if err != nil {
		return err
	}
	_, marker := root.Stat(".overlay-v1")
	if bundled == "" && marker == nil {
		return fmt.Errorf("这是项目增量目录，请用 --home 指向项目中的框架目录")
	}
	if bundled != "" && archive != bundled {
		// Full copies from early installations need no seed to work. When
		// available, merge new IDs and corrected paginated texts too.
		if _, err := os.Stat(filepath.Join(bundled, "index.json")); err == nil || marker == nil || !os.IsNotExist(err) {
			seed, err := os.OpenRoot(bundled)
			if err != nil {
				return err
			}
			defer seed.Close()
			records, err = mergePolicyRows(root, records, seed)
			if err != nil {
				return err
			}
		}
	}
	verified := registry.byArchiveID()
	if o.words[0] == "show" {
		for _, record := range records {
			if record.ID == o.words[1] {
				return showPolicy(record, strings.Join(o.words[2:], " "), verified[record.ID], asOf, evidencePath, out)
			}
		}
		return fmt.Errorf("政策库里没有文档 %s", o.words[1])
	}
	return searchPolicies(records, o, verified, asOf, out)
}

func policyRows(root *os.Root) ([]policyRecord, error) {
	data, err := root.ReadFile("index.json")
	if err != nil {
		return nil, fmt.Errorf("读取政策库目录：%w", err)
	}
	var records []policyRecord
	if err := json.Unmarshal(data, &records); err != nil {
		return nil, fmt.Errorf("解析政策库目录：%w", err)
	}
	for i := range records {
		records[i].root = root
	}
	return records, nil
}

func mergePolicyRows(local *os.Root, changes []policyRecord, seed *os.Root) ([]policyRecord, error) {
	records, err := policyRows(seed)
	if err != nil {
		return nil, err
	}
	files, err := fs.ReadDir(local.FS(), "docs")
	if err != nil && !os.IsNotExist(err) {
		return nil, err
	}
	present := make(map[string]bool, len(files))
	for _, file := range files {
		if id, ok := strings.CutSuffix(file.Name(), ".md"); ok && !file.IsDir() {
			present[id] = true
		}
	}
	index := make(map[string]int, len(records))
	for i, record := range records {
		index[record.ID] = i
	}
	for _, change := range changes {
		if !present[change.ID] {
			continue
		}
		if i, ok := index[change.ID]; ok {
			if change.Pages != 0 || records[i].Pages == 0 {
				records[i] = change
			}
		} else {
			index[change.ID] = len(records)
			records = append(records, change)
		}
	}
	return records, nil
}

func searchPolicies(records []policyRecord, o options, verified map[string]officialPolicy, asOf string, out io.Writer) error {
	limit, err := policyLimit(o)
	if err != nil {
		return err
	}
	province, category, status := marketNames.Replace(o.flag("province", "")), o.flag("category", ""), o.flag("status", "")
	before, err := policyDate(o, "published-by")
	if err != nil {
		return err
	}
	phrase := o.flag("text", "")
	query := strings.TrimSpace(strings.Join(o.words[1:], " "))
	candidates := make([]policyRecord, 0, len(records))
	for _, record := range records {
		label := record.Status
		if official, ok := verified[record.ID]; ok {
			cutoff := asOf
			if cutoff == "" {
				cutoff = official.CheckedOn
			}
			if official.RepealedOn != "" && official.RepealedOn <= cutoff {
				label = "已废止"
			}
		}
		if !marketIncludes(province, record.Province) || category != "" && record.Category != category ||
			status != "" && label != status || before != "" && (record.Date == "" || record.Date > before) {
			continue
		}
		candidates = append(candidates, record)
	}
	slices.SortFunc(candidates, func(left, right policyRecord) int {
		if cmp := strings.Compare(right.Date, left.Date); cmp != 0 {
			return cmp
		}
		return strings.Compare(left.ID, right.ID)
	})
	if phrase != "" {
		filtered := candidates[:0]
		for _, record := range candidates {
			_, body, err := readPolicy(record.root, record.ID)
			if err != nil {
				return err
			}
			if strings.Contains(body, phrase) {
				filtered = append(filtered, record)
				// With no ranking query the matching documents are already in result order.
				if query == "" && len(filtered) == limit {
					break
				}
			}
		}
		candidates = filtered
	}
	if query != "" {
		var exact, remaining []policyRecord
		match := policyNumberMatcher(query)
		for _, record := range candidates {
			if strings.EqualFold(query, record.ID) || match(record.Number) || record.Number != "" && query == record.Number {
				exact = append(exact, record)
			} else {
				remaining = append(remaining, record)
			}
		}
		candidates = exact
		if slots := limit - len(exact); slots > 0 && !policyDocNumber.MatchString(policyReferenceText(query)) && !archiveReference.MatchString(query) {
			indexed := make([]tokenWeights, 0, len(remaining))
			for _, record := range remaining {
				indexed = append(indexed, indexTokens([]weightedText{
					{record.Title, 3}, {record.Number, 2}, {record.Category, 1}, {record.Publisher, 1}, {record.Province, 0.5},
				}))
			}
			for _, i := range newTokenIndex(indexed...).search(query, slots, 0.5) {
				candidates = append(candidates, remaining[i])
			}
		}
	}
	var result strings.Builder
	result.WriteString("ECNote 收录快照。日期为目录所列日期，状态为收录标签，适用版本以发布机关原文为准。\n")
	if len(candidates) == 0 {
		result.WriteString("没有找到匹配文档。\n")
	}
	for _, record := range candidates[:min(limit, len(candidates))] {
		status := record.Status
		if notice := consultationNotice(record.Title, status); notice != "" {
			status = notice
		}
		fmt.Fprintf(&result, "\n- %s（%s）\n  %s｜%s｜%s｜%s｜%s\n", record.Title, record.ID,
			record.Province, record.Category, record.Date, status, record.Number)
		if official, ok := verified[record.ID]; ok {
			fmt.Fprintf(&result, "  官方版本 %s｜%s\n  %s\n", official.Province, official.status(asOf), official.SourceURL)
		} else if asOf != "" {
			result.WriteString("  官方版本未核验\n")
		}
	}
	_, err = io.WriteString(out, result.String())
	return err
}

func readPolicy(root *os.Root, id string) (front, body string, err error) {
	if !policyID.MatchString(id) {
		return "", "", fmt.Errorf("政策库目录包含无效的文档 ID %q", id)
	}
	data, err := root.ReadFile(filepath.Join("docs", id+".md"))
	if err != nil {
		return "", "", fmt.Errorf("读取政策库文档 %s：%w", id, err)
	}
	text := strings.ReplaceAll(string(data), "\r\n", "\n")
	text, opened := strings.CutPrefix(text, "---\n")
	front, body, closed := strings.Cut(text, "\n---\n")
	if !opened || !closed {
		return "", "", fmt.Errorf("政策库文档 %s 缺少元数据", id)
	}
	return front, strings.TrimSpace(body), nil
}

func showPolicy(record policyRecord, query string, official officialPolicy, asOf, evidencePath string, out io.Writer) error {
	front, body, err := readPolicy(record.root, record.ID)
	if err != nil {
		return err
	}
	source, hint := snapshotLinks(front)
	var result strings.Builder
	fmt.Fprintf(&result, "【%s】\n文档 ID %s\n目录日期 %s｜收录标签 %s｜发布者 %s｜文号 %s\n镜像来源 %s\n",
		record.Title, record.ID, record.Date, record.Status, record.Publisher, record.Number, source)
	if official.ID != "" {
		official.writeEvidence(&result, asOf)
	} else {
		result.WriteString("官方版本未核验。适用版本以发布机关原文为准。\n")
	}
	if record.Status == "" {
		result.WriteString("收录目录没有标注状态。\n")
	}
	limitation := consultationNotice(record.Title, record.Status)
	if limitation == "" {
		limitation = record.limitation(body, record.Number)
	}
	if limitation != "" {
		fmt.Fprintln(&result, limitation+"，仅用于定位。请从发布机关原件提取条款和数字。")
		var references []byte
		if hint == "" {
			hint = snapshotSourceHint(body)
		}
		var readErr error
		if evidencePath == "" {
			references, readErr = record.root.ReadFile("evidence.json")
		} else {
			references, readErr = os.ReadFile(evidencePath)
		}
		if readErr == nil {
			var links map[string][]string
			if err := json.Unmarshal(references, &links); err != nil {
				return fmt.Errorf("解析快照补充来源：%w", err)
			}
			for _, link := range links[record.ID] {
				fmt.Fprintln(&result, "补充来源", link)
				if link == hint {
					hint = ""
				}
			}
		} else if !os.IsNotExist(readErr) {
			return fmt.Errorf("读取快照补充来源：%w", readErr)
		}
		if hint != "" && hint != official.SourceURL {
			fmt.Fprintln(&result, "快照标注的原件入口（未核验）", hint)
		}
		_, err = io.WriteString(out, result.String())
		return err
	}
	result.WriteByte('\n')
	if strings.TrimSpace(query) == "" {
		result.WriteString(body)
	} else {
		chunks := chunkDocuments(record.ID, []docPage{{Text: body}})
		hits := searchChunks(chunks, query, 4, 0.5)
		if len(hits) == 0 {
			result.WriteString("该文档中没有找到匹配片段。")
		}
		for _, hit := range hits {
			if hit.Article != "" {
				fmt.Fprintf(&result, "【%s】\n", hit.Article)
			}
			fmt.Fprintf(&result, "%s\n\n", hit.Text)
		}
	}
	_, err = fmt.Fprintln(out, result.String())
	return err
}
