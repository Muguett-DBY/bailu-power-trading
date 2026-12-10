package main

import (
	"bytes"
	"cmp"
	"encoding/csv"
	"errors"
	"fmt"
	"io"
	"os"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/shopspring/decimal"
	"github.com/xuri/excelize/v2"
	"golang.org/x/text/encoding/simplifiedchinese"
	"golang.org/x/text/transform"
)

// Price and load tables as trading centres and analysts export them: CSV (UTF-8 or
// GB18030) or the first worksheet that carries one. Column recognition follows
// GreenGrid's spot_report.py and data_import.py (Apache-2.0); the interval-end
// labels of the Shandong export are handled here as well.

type gridTable struct {
	Headers []string
	Rows    [][]string
}

func cellText(row []string, col int) string {
	if col < 0 || col >= len(row) {
		return ""
	}
	return row[col]
}

type gridRole int

const (
	roleOther gridRole = iota
	roleDateTime
	roleDayAhead
	roleRealTime
	roleDate
	rolePrice
	roleLoad
	roleEnergy
	roleIndex
	roleTime
)

type priceTable struct {
	Series     priceSeries
	Ahead      string
	RealTime   string
	Load       string
	Unit       string // common display unit; the series itself is yuan/kWh
	Interval   int    // minutes per row; 0 when the table has no usable timing
	EndLabels  bool   // the time column names the end of each interval
	HasPeriods bool   // the table carries an explicit time or period column
}

var (
	datePrefix    = regexp.MustCompile(`^(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?`)
	compactDate   = regexp.MustCompile(`^(\d{4})(\d{2})(\d{2})$`)
	excelSerial   = regexp.MustCompile(`^\d{5}$`)
	clockText     = regexp.MustCompile(`(\d{1,2}):(\d{2})(?::\d{2}(?:\.\d+)?)?`)
	clockExact    = regexp.MustCompile(`^(\d{1,2}):(\d{2})(?::\d{2}(?:\.\d+)?)?$`)
	clockRange    = regexp.MustCompile(`^(\d{1,2}):(\d{2})\s*[-~～—至到]\s*(\d{1,2}):(\d{2})$`)
	periodNumber  = regexp.MustCompile(`^(?:第)?(\d{1,3})(?:时段|点|期|号)?$`)
	leadingNumber = regexp.MustCompile(`^-?\d+(?:\.\d+)?`)
	serialEpoch   = time.Date(1899, 12, 30, 0, 0, 0, 0, time.UTC)
)

func decodeTable(raw []byte) string {
	raw = bytes.TrimPrefix(raw, []byte{0xEF, 0xBB, 0xBF})
	if utf8.Valid(raw) {
		return string(raw)
	}
	decoded, _, err := transform.Bytes(simplifiedchinese.GB18030.NewDecoder(), raw)
	if err != nil {
		return string(raw)
	}
	return string(decoded)
}

// The first line can be a title, so the delimiter is whichever separates the
// most cells on any of the first lines.
func sniffDelimiter(text string) (rune, error) {
	best, bestCount, lines := ',', 0, 0
	for _, line := range strings.Split(text, "\n") {
		if line = strings.TrimSuffix(line, "\r"); strings.TrimSpace(line) == "" {
			continue
		}
		if lines++; lines > 10 {
			break
		}
		for _, candidate := range []rune{',', '\t', ';'} {
			if count := strings.Count(line, string(candidate)); count > bestCount {
				best, bestCount = candidate, count
			}
		}
	}
	if bestCount == 0 {
		// 只有一列的价格或负荷序列没有分隔符：按逗号读成单列表格。
		// 粘贴进来的整段说明没有数值行，仍然拒绝，避免把散文当表格。
		if singleColumnTable(text) {
			return ',', nil
		}
		return ',', errors.New("表格里没有找到分隔符（逗号、制表符或分号）")
	}
	return best, nil
}

// singleColumnTable reports whether the text is a one-column table: a heading
// plus rows that parse as numbers, so a price or load series needs no delimiter.
func singleColumnTable(text string) bool {
	data, numeric := 0, 0
	for _, line := range strings.Split(text, "\n") {
		cell := strings.TrimSpace(strings.TrimSuffix(line, "\r"))
		if cell == "" {
			continue
		}
		data++
		if wholeNumber(cell) {
			numeric++
		}
	}
	return data > 0 && numeric > 0 && numeric*2 >= data
}

// wholeNumber reports whether the cell is a number by itself. Leading digits in
// prose, such as "2026年…说明", must not turn a paragraph into a table.
func wholeNumber(text string) bool {
	text = strings.NewReplacer("－", "-", "−", "-", " ", "", ",", "", "，", "").Replace(strings.TrimSpace(text))
	if text == "" {
		return false
	}
	_, err := decimal.NewFromString(text)
	return err == nil
}

func splitGridRows(text string) ([][]string, error) {
	delimiter, err := sniffDelimiter(text)
	if err != nil {
		return nil, err
	}
	reader := csv.NewReader(strings.NewReader(text))
	reader.Comma, reader.LazyQuotes, reader.FieldsPerRecord = delimiter, true, -1
	reader.TrimLeadingSpace = true
	var rows [][]string
	for {
		record, err := reader.Read()
		if errors.Is(err, io.EOF) {
			return rows, nil
		}
		if err != nil {
			return nil, fmt.Errorf("表格格式无法解析：%w", err)
		}
		cells, empty := make([]string, len(record)), true
		for i, cell := range record {
			if cells[i] = strings.TrimSpace(cell); cells[i] != "" {
				empty = false
			}
		}
		if !empty {
			rows = append(rows, cells)
		}
	}
}

func readGridCSV(path string) (gridTable, error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return gridTable{}, err
	}
	rows, err := splitGridRows(decodeTable(raw))
	if err != nil {
		return gridTable{}, err
	}
	return gridFromRows(rows)
}

// readGridWorkbook reads the first worksheet that carries numbers under a value
// column; a cover sheet whose title merely mentions prices and dates is skipped.
func readGridWorkbook(path string) (gridTable, string, error) {
	book, err := excelize.OpenFile(path)
	if err != nil {
		return gridTable{}, "", err
	}
	defer book.Close()
	for _, sheet := range book.GetSheetList() {
		rows, err := gridSheetRows(book, sheet, 200000)
		if err != nil {
			return gridTable{}, "", err
		}
		table, err := gridFromRows(rows)
		if err != nil || !gridHasNumbers(table) {
			continue
		}
		return table, sheet, nil
	}
	return gridTable{}, "", errors.New("工作簿里没有找到带时间列和价格或负荷列的工作表")
}

func gridHasNumbers(table gridTable) bool {
	var columns []int
	for i, name := range table.Headers {
		switch classifyHeader(name) {
		case roleDayAhead, roleRealTime, rolePrice, roleLoad, roleEnergy:
			columns = append(columns, i)
		}
	}
	for _, row := range table.Rows {
		for _, column := range columns {
			if column < len(row) {
				if _, ok := parseCellNumber(row[column]); ok {
					return true
				}
			}
		}
	}
	return false
}

func gridSheetRows(book *excelize.File, sheet string, limit int) ([][]string, error) {
	rows, err := book.Rows(sheet)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var table [][]string
	for len(table) < limit && rows.Next() {
		cells, err := rows.Columns()
		if err != nil {
			return nil, err
		}
		empty := true
		for i := range cells {
			if cells[i] = strings.TrimSpace(cells[i]); cells[i] != "" {
				empty = false
			}
		}
		if !empty {
			table = append(table, cells)
		}
	}
	return table, rows.Error()
}

func normalizeHeader(name string) string {
	return strings.ToLower(strings.NewReplacer(" ", "", "　", "", "（", "(", "）", ")", "：", ":", "＿", "_").Replace(strings.TrimSpace(name)))
}

func containsAny(text string, keywords ...string) bool {
	return slices.ContainsFunc(keywords, func(keyword string) bool { return strings.Contains(text, keyword) })
}

func forecastHeader(header string) bool {
	return containsAny(header, "预测", "预估", "forecast", "predict", "estimated")
}

func classifyHeader(name string) gridRole {
	header := normalizeHeader(name)
	if containsAny(header, "发布", "录入", "更新时间", "采集时间", "报送时间", "申报时间", "publish", "issued", "created", "updated", "ingest") {
		return roleOther
	}
	price := containsAny(header, "价格", "电价", "均价", "price", "元/", "yuan/") ||
		containsAny(header, "出清", "结算点", "spot") && !containsAny(header, "电量", "成交量", "出清量", "功率", "时刻", "时间", "时段", "quantity", "volume", "time")
	actualPrice := price && !forecastHeader(header)
	switch {
	case containsAny(header, "datetime", "date_time", "日期时间", "时间戳", "timestamp", "deliverydatetime"):
		return roleDateTime
	case actualPrice && containsAny(header, "日前", "day-ahead", "dayahead", "day_ahead"), header == "日前", header == "dayahead", header == "day-ahead", header == "day_ahead":
		return roleDayAhead
	case actualPrice && containsAny(header, "实时", "real-time", "realtime", "real_time"), header == "实时", header == "realtime", header == "real-time", header == "real_time":
		return roleRealTime
	case containsAny(header, "日期", "date", "交易日"):
		return roleDate
	case actualPrice:
		return rolePrice
	case containsAny(header, "负荷", "用电量", "出力", "load", "功率"):
		return roleLoad
	case containsAny(header, "电量", "energy"):
		return roleEnergy
	case containsAny(header, "序号", "编号", "点号"):
		return roleIndex
	case containsAny(header, "时刻", "时间", "时段", "time"):
		return roleTime
	}
	return roleOther
}

// findHeader returns the first row naming both a time and a value, so title rows
// above it are skipped; a table of values without any time column still counts.
func findHeader(rows [][]string) (int, bool) {
	valuedOnly := -1
	for i, row := range rows {
		if i >= 30 {
			break
		}
		timed, valued := false, false
		for _, cell := range row {
			switch classifyHeader(cell) {
			case roleDate, roleTime, roleDateTime, roleIndex:
				timed = true
			case roleDayAhead, roleRealTime, rolePrice, roleLoad, roleEnergy:
				valued = true
			}
		}
		if timed && valued {
			return i, true
		}
		if valued && valuedOnly < 0 {
			valuedOnly = i
		}
	}
	return valuedOnly, valuedOnly >= 0
}

func gridFromRows(rows [][]string) (gridTable, error) {
	header, ok := findHeader(rows)
	if !ok {
		return gridTable{}, errors.New("无法识别表头：需要包含价格或负荷列")
	}
	return gridTable{Headers: rows[header], Rows: rows[header+1:]}, nil
}

func parseDate(text string) (string, bool) {
	text = strings.TrimSpace(text)
	if match := datePrefix.FindStringSubmatch(text); match != nil {
		year, month, day := atoi(match[1]), atoi(match[2]), atoi(match[3])
		date := time.Date(year, time.Month(month), day, 0, 0, 0, 0, time.UTC)
		if date.Year() != year || int(date.Month()) != month || date.Day() != day {
			return "", false
		}
		return date.Format("2006-01-02"), true
	}
	if match := compactDate.FindStringSubmatch(text); match != nil {
		return match[1] + "-" + match[2] + "-" + match[3], true
	}
	if excelSerial.MatchString(text) {
		return serialEpoch.AddDate(0, 0, atoi(text)).Format("2006-01-02"), true
	}
	return "", false
}

func atoi(text string) int {
	value, _ := strconv.Atoi(text)
	return value
}

// parseClock reads a time-of-day label; 24:00 is the end of the day and allowed.
func parseClock(text string) (int, bool) {
	text = strings.TrimSpace(text)
	if match := clockRange.FindStringSubmatch(text); match != nil {
		text = match[1] + ":" + match[2]
	}
	if match := clockExact.FindStringSubmatch(text); match != nil {
		hour, minute := atoi(match[1]), atoi(match[2])
		if hour > 24 || minute > 59 || hour == 24 && minute != 0 {
			return 0, false
		}
		return hour*60 + minute, true
	}
	// A fraction of a day is how a spreadsheet stores a time.
	if value, err := parseBareNumber(text); err == nil && !value.IsNegative() && value.LessThan(decimal.NewFromInt(1)) {
		return int(value.Mul(decimal.NewFromInt(1440)).Round(0).IntPart()), true
	}
	return 0, false
}

func splitDateTime(text string) (string, int, bool) {
	date, ok := parseDate(text)
	if !ok {
		return "", 0, false
	}
	clock := clockText.FindString(strings.TrimSpace(text))
	if clock == "" {
		return "", 0, false
	}
	minutes, ok := parseClock(clock)
	return date, minutes, ok
}

func parseIndex(text string) (int, bool) {
	match := periodNumber.FindStringSubmatch(strings.TrimSpace(text))
	if match == nil {
		return 0, false
	}
	index := atoi(match[1])
	return index, index >= 1 && index <= 288
}

func parseCellNumber(text string) (decimal.Decimal, bool) {
	text = strings.NewReplacer("－", "-", "−", "-", " ", "", ",", "", "，", "").Replace(strings.TrimSpace(text))
	if value, err := decimal.NewFromString(text); err == nil {
		return value, true
	}
	if match := leadingNumber.FindString(text); match != "" {
		if value, err := decimal.NewFromString(match); err == nil {
			return value, true
		}
	}
	return decimal.Zero, false
}

// indexStep maps a period count to its minutes: 96 points are a quarter hour each.
func indexStep(count int) int {
	switch count {
	case 288:
		return 5
	case 96:
		return 15
	case 48:
		return 30
	case 24:
		return 60
	}
	if count > 0 && count <= 1440 && 1440%count == 0 {
		return 1440 / count
	}
	return 0
}

func mostCommon(counts map[int]int) int {
	best := 0
	for value, count := range counts {
		if count > counts[best] || count == counts[best] && value < best {
			best = value
		}
	}
	return best
}

func parsePriceTable(table gridTable) (priceTable, error) {
	dateCol, timeCol, clockCol, indexCol, aheadCol, realCol, priceCol, loadCol := -1, -1, -1, -1, -1, -1, -1, -1
	loadPriority := 0
	prefer := func(current, candidate int, priority func(string) bool) int {
		if current < 0 || priority(table.Headers[candidate]) && !priority(table.Headers[current]) {
			return candidate
		}
		return current
	}
	delivery := func(name string) bool {
		return containsAny(normalizeHeader(name), "交割", "交付", "运行", "交易日", "结算", "delivery", "settlement")
	}
	actual := func(name string) bool {
		return containsAny(normalizeHeader(name), "实际", "实测", "actual", "observed", "metered")
	}
	for i, name := range table.Headers {
		switch classifyHeader(name) {
		case roleDateTime:
			clockCol = prefer(clockCol, i, delivery)
		case roleDate:
			dateCol = prefer(dateCol, i, delivery)
		case roleTime:
			timeCol = prefer(timeCol, i, delivery)
		case roleIndex:
			if indexCol < 0 {
				indexCol = i
			}
		case roleDayAhead:
			aheadCol = prefer(aheadCol, i, actual)
		case roleRealTime:
			realCol = prefer(realCol, i, actual)
		case rolePrice:
			priceCol = prefer(priceCol, i, actual)
		case roleLoad, roleEnergy:
			header := normalizeHeader(name)
			if containsAny(header, "申报", "成交量", "报价量") {
				continue
			}
			priority := 2
			if forecastHeader(header) {
				priority = 1
			} else if actual(header) {
				priority = 3
			}
			if priority > loadPriority {
				loadCol, loadPriority = i, priority
			}
		}
	}
	// A lone price column, such as a settlement-point price, is the primary series.
	if aheadCol < 0 && priceCol >= 0 {
		aheadCol, priceCol = priceCol, -1
	}
	if aheadCol < 0 && realCol < 0 {
		return priceTable{}, errors.New("表里没有找到价格列（日前价格、实时价格或电价）")
	}
	for _, col := range []int{aheadCol, realCol} {
		if col < 0 {
			continue
		}
		name := table.Headers[col]
		role, metered := classifyHeader(name), actual(name)
		for i, other := range table.Headers {
			if i != col && classifyHeader(other) == role && actual(other) == metered {
				return priceTable{}, fmt.Errorf("价格列「%s」与「%s」用途相同，请按市场与交割点筛选后保留所需列", name, other)
			}
		}
	}
	type entry struct {
		row     priceRow
		minutes int
		index   int
		clocked bool
	}
	entries := make([]entry, 0, len(table.Rows))
	var aheadPrices, realPrices []decimal.Decimal
	for i, cells := range table.Rows {
		cell := func(col int) string {
			if col < 0 || col >= len(cells) {
				return ""
			}
			return cells[col]
		}
		var item entry
		item.row = priceRow{Index: i + 1}
		if dateCol >= 0 {
			item.row.Date, _ = parseDate(cell(dateCol))
		}
		if clockCol >= 0 {
			if date, minutes, ok := splitDateTime(cell(clockCol)); ok {
				item.row.Date, item.row.Label, item.minutes, item.clocked = date, cell(clockCol), minutes, true
			}
		}
		if timeCol >= 0 && !item.clocked {
			item.row.Label = cell(timeCol)
			if minutes, ok := parseClock(item.row.Label); ok {
				item.minutes, item.clocked = minutes, true
			} else if index, ok := parseIndex(item.row.Label); ok {
				item.index = index
			}
		}
		if indexCol >= 0 && !item.clocked && item.index == 0 {
			if index, ok := parseIndex(cell(indexCol)); ok {
				item.index, item.row.Label = index, cell(indexCol)
			}
		}
		if value, ok := parseCellNumber(cell(aheadCol)); ok {
			item.row.DayAhead, aheadPrices = &value, append(aheadPrices, value)
		}
		if realCol >= 0 {
			if value, ok := parseCellNumber(cell(realCol)); ok {
				item.row.RealTime, realPrices = &value, append(realPrices, value)
			}
		}
		if value, ok := parseCellNumber(cell(loadCol)); ok {
			item.row.Load = &value
		}
		if item.row.DayAhead != nil || item.row.RealTime != nil {
			entries = append(entries, item)
		}
	}
	if len(entries) == 0 {
		return priceTable{}, errors.New("表里没有可用的价格数据")
	}

	aheadUnit, aheadScale := priceColumnScale(cellText(table.Headers, aheadCol), aheadPrices)
	realUnit, realScale := priceColumnScale(cellText(table.Headers, realCol), realPrices)
	unit := aheadUnit
	if len(aheadPrices) == 0 || (len(realPrices) > 0 && realUnit != aheadUnit) {
		unit = realUnit
		if len(aheadPrices) > 0 {
			unit = "元/兆瓦时"
		}
	}

	gaps, maxIndex := map[int]int{}, 0
	type clockPoint struct {
		date    string
		minutes int
	}
	clocks := make([]clockPoint, 0, len(entries))
	hasEnd, hasZero, highest := false, false, 0
	for _, item := range entries {
		maxIndex = max(maxIndex, item.index)
		if !item.clocked {
			continue
		}
		clocks = append(clocks, clockPoint{item.row.Date, item.minutes})
		hasEnd = hasEnd || item.minutes >= 1440
		hasZero = hasZero || item.minutes == 0
		highest = max(highest, item.minutes)
	}
	compareClock := func(a, b clockPoint) int {
		return cmp.Or(cmp.Compare(a.date, b.date), cmp.Compare(a.minutes, b.minutes))
	}
	if !slices.IsSortedFunc(clocks, compareClock) {
		slices.SortFunc(clocks, compareClock)
	}
	for i := 1; i < len(clocks); i++ {
		if gap := clocks[i].minutes - clocks[i-1].minutes; clocks[i].date == clocks[i-1].date && gap > 0 && gap <= 240 {
			gaps[gap]++
		}
	}
	interval := mostCommon(gaps)
	if interval == 0 && maxIndex > 0 {
		interval = indexStep(maxIndex)
	}
	// A 24:00 row settles it. Without one, labels that run from one interval past midnight
	// to one interval before it are the same convention with the last row left out.
	endLabels := hasEnd || !hasZero && interval > 0 && highest == 1440-interval
	parsed := priceTable{
		Series: priceSeries{Rows: make([]priceRow, len(entries))}, Interval: interval, EndLabels: endLabels, Unit: unit,
		HasPeriods: clockCol >= 0 || timeCol >= 0 || indexCol >= 0,
	}
	if aheadCol >= 0 {
		parsed.Ahead = table.Headers[aheadCol]
	}
	if realCol >= 0 {
		parsed.RealTime = table.Headers[realCol]
	}
	if loadCol >= 0 {
		parsed.Load = table.Headers[loadCol]
	}
	for i, item := range entries {
		row := item.row
		switch {
		case item.clocked:
			row.Timed, row.Minutes = true, item.minutes
			if endLabels && interval > 0 {
				row.Minutes = (item.minutes - interval + 1440) % 1440
			}
		case item.index > 0 && interval > 0:
			row.Timed, row.Minutes = true, (item.index-1)*interval%1440
		}
		if row.DayAhead != nil {
			scaled := row.DayAhead.Mul(aheadScale)
			row.DayAhead = &scaled
		}
		if row.RealTime != nil {
			scaled := row.RealTime.Mul(realScale)
			row.RealTime = &scaled
		}
		parsed.Series.Rows[i] = row
	}
	return parsed, nil
}

func priceColumnScale(header string, prices []decimal.Decimal) (string, decimal.Decimal) {
	header = normalizeHeader(header)
	switch {
	case containsAny(header, "kwh", "千瓦时", "元/度", "/度"):
		return "元/千瓦时", one
	case containsAny(header, "mwh", "兆瓦时"):
		return "元/兆瓦时", decimal.New(1, -3)
	}
	// Keep magnitude inference for unlabeled legacy exports, independently for each column.
	total := decimal.Zero
	for _, price := range prices {
		total = total.Add(price.Abs())
	}
	if len(prices) > 0 && total.LessThan(decimal.NewFromInt(5*int64(len(prices)))) {
		return "元/千瓦时", one
	}
	return "元/兆瓦时", decimal.New(1, -3)
}
