package main

import (
	"regexp"
	"strings"
	"unicode/utf8"
)

var missingTariffHours = regexp.MustCompile(`(?:高峰|低谷|深谷|尖峰|平)时段[-—–](?:[，；。-]|$)`)

func policyArchiveLimitation(body string) string {
	if _, rest, heading := strings.Cut(body, "\n\n"); heading && strings.HasPrefix(body, "# ") && strings.HasPrefix(rest, "> ") {
		if _, text, cited := strings.Cut(rest, "\n\n"); cited {
			body = strings.TrimSpace(text)
		}
	}
	switch {
	case strings.ContainsRune(body, '\uFFFD'):
		return "快照正文存在提取乱码"
	case strings.Contains(body, "[本件原件为扫描件/无文本层"):
		return "快照仅收录扫描件的目录信息"
	case utf8.RuneCountInString(body) <= 500 && strings.Contains(body, "已发布") &&
		strings.Contains(body, "请登录") && strings.Contains(body, "查看具体内容"):
		return "快照仅收录登录平台查看的通知"
	case body == "扫一扫在手机打开当前页面相关稿件：" || body == "云南省能源局附件下载:扫一扫在手机上查看当前页面关闭窗口":
		return "快照仅保留了网页导航文字"
	case missingTariffHours.MatchString(body):
		return "快照缺少分时电价的时段参数"
	default:
		return ""
	}
}
