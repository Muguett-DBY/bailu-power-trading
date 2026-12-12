package main

import (
	"errors"
	"fmt"
	"regexp"
	"strconv"
	"strings"

	"github.com/shopspring/decimal"
)

// A reference such as 〔2026〕1741号 must not become an amount or a transaction date.
var (
	retailReference = regexp.MustCompile(`(?:发改(?:能源|体改)规)?(?:[〔\[（(]\s*20\d\d\s*[〕\]）)]\s*)?(?:1741|1595)\s*号|第\s*\d+\s*条`)
	retailPeriod    = regexp.MustCompile(`(20\d{2})(?:\s*年(?:\s*(\d{1,2})\s*月)?|[-/](\d{1,2})(?:[-/]\d{1,2})?)`)
)

func readRetailRule(message string) (string, string) {
	edition := ""
	clean := retailReference.ReplaceAllStringFunc(message, func(ref string) string {
		if strings.HasPrefix(ref, "第") {
			return " "
		}
		current := "1741"
		if strings.Contains(ref, "1595") {
			current = "1595"
		}
		if edition != "" && edition != current {
			current = "check"
		}
		edition = current
		return " "
	})
	switch {
	case edition != "":
		return edition, clean
	case containsAny(message, "旧版", "2021年版", "旧办法", "旧口径"):
		return "1595", clean
	case containsAny(message, "新版", "2026年版", "新办法", "新口径"):
		return "1741", clean
	}
	if date := retailPeriod.FindStringSubmatch(clean); date != nil {
		year, _ := strconv.Atoi(date[1])
		month, _ := strconv.Atoi(date[2] + date[3])
		if date[3] != "" {
			clean = strings.Replace(clean, date[0], " ", 1)
		}
		switch {
		case month > 12 || year >= 2032:
			edition = "check"
		case year >= 2027:
			edition = "1741"
		case (year == 2026 && (month == 0 || month >= 11)) || year < 2021 || (year == 2021 && month < 12):
			edition = "check"
		default:
			edition = "1595"
		}
	}
	return edition, clean
}

type retailSecurity struct {
	Annual, Factor    decimal.Decimal
	Volume, MaxFactor decimal.Decimal
	Posted            decimal.Decimal
}

type securityEstimate struct {
	Annual, RoundTrip, Required decimal.Decimal
}

// Article 32 of 发改能源规〔2026〕1741号. The applicable factors come from the
// business region. The additional test is for qualifying two-way auctions only.
func estimateSecurity(in retailSecurity, twoWay bool) (securityEstimate, error) {
	var result securityEstimate
	if in.Annual.IsNegative() || in.Volume.IsNegative() || in.Posted.IsNegative() {
		return result, errors.New("电量和已提交额度不能为负数")
	}
	if in.Factor.LessThan(one) || in.Factor.GreaterThan(ten) {
		return result, errors.New("业务地调整系数须在 1 至 10 之间")
	}
	result.Annual = in.Annual.Shift(-2).Mul(in.Factor)
	result.Required = decimal.Max(decimal.NewFromInt(2000000), result.Annual)
	if twoWay {
		if in.MaxFactor.LessThan(in.Factor) || in.MaxFactor.GreaterThan(ten) {
			return securityEstimate{}, errors.New("适用调整系数最大值不能低于本次调整系数，也不能超过 10")
		}
		result.RoundTrip = in.Volume.Shift(-2).Mul(in.MaxFactor)
		result.Required = decimal.Max(result.Required, result.RoundTrip)
	}
	return result, nil
}

func estimateRetailGuarantee(m *chatMemory, q quantities) (string, error) {
	annual, factor := q.field("forecast_sales"), q.field("security_factor")
	volume, maximum := q.field("round_trip"), q.field("security_max")
	posted := q.field("submitted")
	var missing []string
	if !annual.set {
		missing = append(missing, "业务地预计年售电量（千瓦时）")
	}
	if !factor.set {
		missing = append(missing, "业务地调整系数（1 至 10）")
	}
	if q.twoWay && !volume.set {
		missing = append(missing, "往复交易量（千瓦时）")
	}
	if q.twoWay && !maximum.set {
		missing = append(missing, "适用调整系数最大值")
	}
	if len(missing) > 0 {
		m.pending = &pendingCalc{intent: intentGuarantee, q: q}
		return "按1741号试算还缺" + strings.Join(missing, "、") + "。请按业务地文件提供。" + vagueNote(q), nil
	}
	in := retailSecurity{Annual: annual.value, Factor: factor.value, Volume: volume.value, MaxFactor: maximum.value, Posted: posted.value}
	r, err := estimateSecurity(in, q.twoWay)
	if err != nil {
		return refuse(m, intentGuarantee, q, err.Error()), nil
	}
	var out strings.Builder
	fmt.Fprintf(&out, "**履约保障试算 %s**（1741号，自 2027 年 1 月 1 日起施行）\n\n", formatYuan(r.Required))
	fmt.Fprintf(&out, "预计年售电量 %s × 0.01 元/千瓦时 × %s = %s，最低 200 万元。\n",
		formatQuantity(in.Annual, "千瓦时"), in.Factor.String(), formatYuan(r.Annual))
	if q.twoWay {
		fmt.Fprintf(&out, "往复交易量 %s × 0.01 元/千瓦时 × %s = %s。与常规额度取较大值。\n",
			formatQuantity(in.Volume, "千瓦时"), in.MaxFactor.String(), formatYuan(r.RoundTrip))
	} else {
		out.WriteString("仅计常规额度。月度及以下集中交易若同时允许买卖，还要核对往复交易量和适用调整系数最大值。\n")
	}
	if posted.set {
		gap := r.Required.Sub(in.Posted)
		switch gap.Sign() {
		case 1:
			fmt.Fprintf(&out, "已提交 %s，试算缺口 %s。\n", formatYuan(in.Posted), formatYuan(gap))
		case -1:
			fmt.Fprintf(&out, "已提交 %s，高于试算额度 %s。退还须另行申请。\n", formatYuan(in.Posted), formatYuan(gap.Abs()))
		default:
			out.WriteString("已提交金额与试算额度相同。\n")
		}
	}
	if notes := q.barePrices(); len(notes) > 0 {
		out.WriteString(strings.Join(notes, "，") + "。\n")
	}
	out.WriteString("\n依据《售电公司管理办法》（发改能源规〔2026〕1741号）第三十二条、第三十七条、第五十条。分业务地核对系数和凭证结构。\nhttps://zfxxgk.ndrc.gov.cn/web/iteminfo.jsp?id=20683")
	return out.String() + vagueNote(q), nil
}
