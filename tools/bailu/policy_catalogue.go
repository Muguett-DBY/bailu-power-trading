package main

import (
	"encoding/csv"
	"fmt"
	"os"
	"path/filepath"
	"strings"
)

// Only the published catalogue defines the built-in corpus. A new province
// cannot fall off the end of a project scan, and unlisted files cannot enter it.
func bundledDocuments(root, query string) ([]docFile, int, error) {
	dir, err := os.OpenRoot(root)
	if err != nil {
		return nil, 0, err
	}
	defer dir.Close()
	file, err := dir.Open("catalogue.csv")
	if err != nil {
		return nil, 0, err
	}
	defer file.Close()
	rows, err := csv.NewReader(file).ReadAll()
	if err != nil {
		return nil, 0, err
	}
	if len(rows) < 2 || len(rows[0]) < 9 || rows[0][0] != "文件" || rows[0][1] != "标题" || rows[0][8] != "文号" {
		return nil, 0, fmt.Errorf("官方文库目录 catalogue.csv 缺少文件、标题或文号")
	}
	paths := cataloguePaths(rows[1:], query)
	files := make([]docFile, 0, len(paths))
	omitted := 0
	for _, path := range paths {
		relative, err := filepath.Localize(path)
		if err != nil {
			return nil, 0, err
		}
		info, err := dir.Stat(relative)
		if err != nil {
			return nil, 0, err
		}
		if !info.Mode().IsRegular() || info.Size() > docMaxBytes {
			omitted++
			continue
		}
		files = append(files, docFile{Path: relative, Abs: filepath.Join(root, relative), Size: info.Size(), Mtime: info.ModTime().UnixMilli()})
	}
	return files, omitted, nil
}

// Keep every edition of a named rule and all attachments of a cited notice.
// A general subject query still searches the entire library.
func cataloguePaths(rows [][]string, query string) []string {
	matchNumber := policyNumberMatcher(query)
	q := policyReferenceText(query)
	var named, numbered, both, all []string
	for _, row := range rows {
		name, title, number := row[0], row[1], row[8]
		all = append(all, name)
		t := title != "" && strings.Contains(q, policyReferenceText(title))
		n := matchNumber(number)
		if t {
			named = append(named, name)
		}
		if n {
			numbered = append(numbered, name)
		}
		if t && n {
			both = append(both, name)
		}
	}
	switch {
	case len(both) > 0:
		return both
	case len(numbered) > 0:
		return numbered
	case len(named) > 0:
		return named
	default:
		return all
	}
}
