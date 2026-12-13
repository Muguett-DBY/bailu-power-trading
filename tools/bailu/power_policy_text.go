package main

import (
	"regexp"
	"slices"
	"strconv"
	"strings"
	"unicode/utf8"
)

var (
	policyDocNumber   = regexp.MustCompile(`[0-9]{1,6}号`)
	policyCalendarDay = regexp.MustCompile(`月[0-9]{1,2}号`)
	policyAnnex       = regexp.MustCompile(`附件([0-9一二三四五六七八九十百零〇]+)`)
	policyOrderYear   = regexp.MustCompile(`(?:19|20)\d\d年第\d+号`)
	policyYearNumber  = regexp.MustCompile(`〔(?:19|20)\d\d〕\d+号`)
	foldPolicyRef     = strings.NewReplacer("[", "〔", "]", "〕", "【", "〔", "】", "〕",
		"［", "〔", "］", "〕", "﹝", "〔", "﹞", "〕", "(", "〔", ")", "〕", "（", "〔", "）", "〕", " ", "", "　", "")
)

func policyReferenceText(query string) string {
	return policyCalendarDay.ReplaceAllString(foldPolicyRef.Replace(fullWidthDigits.Replace(query)), " ")
}

func annexReference(query string) int {
	if match := policyAnnex.FindStringSubmatch(foldPolicyRef.Replace(fullWidthDigits.Replace(query))); match != nil {
		n, _ := numeralValue(match[1])
		return n
	}
	return 0
}

// A qualified document number must not collapse to its trailing sequence.
// For instance, “2026年第42号令” and “沪发改价管〔2026〕42号” are different.
func policyNumberMatcher(query string) func(string) bool {
	folded := policyReferenceText(query)
	short := policyDocNumber.FindAllString(folded, -1)
	yearOrder := policyOrderYear.FindString(folded)
	order := containsAny(folded, "号令", "令第") || yearOrder != ""
	qualified := policyYearNumber.MatchString(folded)
	return func(number string) bool {
		if len(short) == 0 || !strings.Contains(number, "号") {
			return false
		}
		number = foldPolicyRef.Replace(fullWidthDigits.Replace(number))
		if qualified {
			return policyYearNumber.MatchString(number) && strings.Contains(folded, number)
		}
		if !slices.Contains(short, policyDocNumber.FindString(number)) {
			return false
		}
		return !order || strings.Contains(number, "令") && strings.Contains(number, yearOrder)
	}
}

// Fields from the ECNote JSON index. Check a selected document when reading
// it, without scanning the entire archive at startup.
type policySnapshot struct {
	Clauses int    `json:"clauses,omitempty"`
	Channel string `json:"channel,omitempty"`
	Chars   int    `json:"chars,omitempty"`
	Pages   int    `json:"pages,omitempty"`
	Quality string `json:"quality,omitempty"`
}

const snapshotPortalPattern = `https://(?:[a-z0-9-]+\.)+(?:sgcc\.com\.cn|gov\.cn|jspec\.com\.cn)(?::\d{2,5})?/[a-z0-9._~%/-]+(?:\?fileId=[a-z0-9._%+=-]+)?`

var (
	missingTariffHours  = regexp.MustCompile(`(?:高峰|低谷|深谷|尖峰|平)时段[-—–](?:[，；。-]|$)`)
	missingDatePart     = regexp.MustCompile(`[自至]\s*(?:年\s*[0-9０-９]{1,2}\s*月|月\s*[0-9０-９]{1,2}\s*日)`)
	missingPolicyNumber = regexp.MustCompile(`〔\s*(?:19|20)\d{2}\s*〕\s*号`)
	missingParameter    = regexp.MustCompile(`(?:每千瓦时|每兆瓦时|标准为|标准调整为|不(?:得)?超过|分别为|费用为|均为|下限为|上限为|限价为|上涨|降低至|降至|调整为|电价为|不高于|不低于)[\s　]*(?:元[/／，。]|万元[，。]|元每)` +
		`|(?:不(?:得)?低于|不高于|不超过|分别为|降至|降低|增长|占比为|上浮|下浮|上限为|下限为|均为|大于|小于)[\s　]*[%％]` +
		`|(?:结束|完成|到期|签订|出具|到达|收到|通知|生效)后[\s　]*(?:个(?:工作日|月|小时|自然日)|天内|日内)` +
		`|(?:不(?:得)?低于|不高于|不超过|上限为|下限为|等于|大于|小于)[\s　]*(?:万?千瓦时?|兆瓦时?|[kKM]Wh?)(?:/|，|。|以上|以下)`)
	snapshotAttachments = regexp.MustCompile(`附件\s*\d+`)
	snapshotHeaders     = regexp.MustCompile(`(?m)^##(?: \[第 \d+ 页\]|# \[#U\d+\]).*$`)
	snapshotSource      = regexp.MustCompile(`(?i)来源[：:]\s*(` + snapshotPortalPattern + `)\s+采集时间[：:]`)
	snapshotPortal      = regexp.MustCompile(`(?i)^` + snapshotPortalPattern + `$`)
)

func snapshotLinks(front string) (source, hint string) {
	for line := range strings.SplitSeq(front, "\n") {
		if value, found := strings.CutPrefix(line, "url:"); found {
			source = strings.Trim(strings.TrimSpace(value), `"'`)
		} else if value, found := strings.CutPrefix(line, "source_hint: "); found && snapshotPortal.MatchString(value) {
			hint = value
		}
	}
	return source, hint
}

// A portal link from a scan's metadata is an unverified locator, never a rule citation.
func snapshotSourceHint(body string) string {
	if match := snapshotSource.FindStringSubmatch(body); len(match) > 1 {
		return match[1]
	}
	return ""
}

func (s policySnapshot) incomplete(body string, size int) bool {
	if s.Chars != 0 && size != s.Chars {
		return true
	}
	if s.Pages != 0 {
		pages, units := 0, 0
		for line := range strings.SplitSeq(body, "\n") {
			if suffix, ok := strings.CutPrefix(line, "## [第 "); ok {
				pages++
				number, _, _ := strings.Cut(suffix, " 页](")
				if n, err := strconv.Atoi(number); err != nil || n != pages {
					return true
				}
			} else if suffix, ok := strings.CutPrefix(line, "### [#U"); ok {
				units++
				number, _, _ := strings.Cut(suffix, "]")
				if n, err := strconv.Atoi(number); err != nil || n != units {
					return true
				}
			}
		}
		return pages != s.Pages || units != s.Clauses
	}
	if s.Clauses == 0 {
		return false
	}
	if strings.Contains(body, "[#U") {
		seen := make(map[string]bool)
		for _, suffix := range strings.Split(body, "[#U")[1:] {
			number, _, _ := strings.Cut(suffix, "]")
			seen[number] = true
		}
		return len(seen) < s.Clauses
	}
	return (s.Channel == "direct" || s.Channel == "reader") && strings.Count(body, "\n\n")+1 < s.Clauses
}

func consultationNotice(title, status string) string {
	_, request, _ := strings.Cut(title, "征求")
	if status == "征求意见" || strings.Contains(request, "意见") {
		return "征求意见材料，草案不能作为生效依据"
	}
	return ""
}

func (s policySnapshot) limitation(body, number string) string {
	if title, rest, heading := strings.Cut(body, "\n\n"); heading && strings.HasPrefix(title, "# ") && strings.HasPrefix(rest, "> ") {
		if strings.HasSuffix(title, "...") || strings.HasSuffix(title, "…") {
			return "收录标题被截短，文件全称待核"
		}
		if _, text, cited := strings.Cut(rest, "\n\n"); cited {
			body = strings.TrimSpace(text)
		}
	}
	if strings.Contains(body, "同时废止") && number != "" && number != "无" {
		text := policyReferenceText(strings.Join(strings.Fields(body), ""))
		code := policyReferenceText(number)
		if strings.Contains(text, code+"〕同时废止") || strings.Contains(text, code+"同时废止") {
			return "快照把正文列明同时废止的文号标为本件文号，版本冲突"
		}
	}
	size := utf8.RuneCountInString(body)
	if strings.ContainsRune(body, '\uFFFD') {
		return "快照正文存在提取乱码"
	}
	if strings.Contains(body, "[本件原件为扫描件/无文本层") {
		return "快照仅收录扫描件的目录信息"
	}
	if s.Quality == "扫描转录" || strings.Contains(body, "OCR 文本，可能有误") {
		return "扫描转录可能错字错数，引用请核对发布机关原件"
	}
	if s.incomplete(body, size) {
		return "快照分页、条文或字数不全"
	}
	if s.Pages == 0 && s.Clauses == 20 && (s.Channel == "reader" || s.Channel == "direct") {
		return "旧快照仅存 20 个单元，缺少页次，尚不能确认收齐"
	}
	if size < 2048 && strings.HasPrefix(body, "## [第 ") {
		body = strings.TrimSpace(snapshotHeaders.ReplaceAllString(body, ""))
		size = utf8.RuneCountInString(body)
	}
	switch {
	case size <= 500 && containsAny(body, "登录", "登陆") && containsAny(body, "已发布", "更多信息"):
		return "快照仅收录登录平台查看的通知"
	case size <= 500 && (containsAny(body, "附件查看路径", "扉页.indd") ||
		strings.Contains(body, "展示图") && strings.Contains(body, "红色") && strings.Contains(body, "黄色") ||
		size < 200 && len(snapshotAttachments.FindAllStringIndex(body, 2)) == 2):
		return "快照只提供附件或图件线索"
	case body == "扫一扫在手机打开当前页面相关稿件：" || body == "云南省能源局附件下载:扫一扫在手机上查看当前页面关闭窗口":
		return "快照仅保留了网页导航文字"
	case missingTariffHours.MatchString(body):
		return "快照缺少分时电价的时段参数"
	case missingDatePart.MatchString(body):
		return "快照中有日期缺少年份或月份，请核对原件"
	case s.Quality == "低质文本":
		return "快照标记为低质文本"
	case missingParameter.MatchString(body):
		return "快照中的价格、比例、期限或电量参数疑似缺数，请核对原件"
	case missingPolicyNumber.MatchString(body):
		return "快照正文存在残缺文号"
	default:
		return ""
	}
}
