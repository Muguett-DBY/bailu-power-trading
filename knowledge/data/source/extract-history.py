"""Reproduce tariffs-526.txt from the official 34-page PDF with office[pdf-tools]."""

import csv
import hashlib
import json
import re
import sys
from pathlib import Path

import pdfplumber

ROOT = Path(__file__).resolve().parents[2]
NUMBER = "发改价格〔2023〕526号"


def standard(table):
    first = table[0].index("电量电价（元/千瓦时）")
    demand = table[1].index("需量电价（元/千瓦·月）")
    capacity = table[1].index("容量电价（元/千伏安·月）")
    labels = table[2]
    assert labels[demand:capacity] == labels[capacity:] and first in (1, 2)
    for row in table[3:]:
        if first == 1:
            customer, mode = row[0][:-5], row[0][-4:-1]
        else:
            if row[0]:
                customer = row[0]
            mode = row[1]
        assert customer and mode in ("单一制", "两部制")
        values = {}
        for j, rate in enumerate(row[first:], first):
            if not rate:
                continue
            k = int(j >= demand) + int(j >= capacity)
            cells = values.setdefault(labels[j], ["", "", ""])
            assert not cells[k] and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", rate)
            cells[k] = rate
        for voltage, prices in values.items():
            yield [customer, mode, "", voltage, *prices]


def shenzhen(table):
    # Each merged basic-price cell covers two load tiers and five voltage columns.
    for row in table[2:]:
        if row[0]:
            customer = row[0]
            fixed = row[-2:]
        for voltage, price in zip(table[1][2:7], row[2:7], strict=True):
            if price:
                yield [customer, "", row[1], voltage, price, *fixed]


def extract(pdf, published, grids):
    if hashlib.sha256(pdf.read_bytes()).hexdigest() != published["原件SHA256"]:
        raise ValueError("此文件与已核验的 526 号省级电网原件不一致。")
    lines = [f"@doc 《国家发展改革委{published['标题']}》（{NUMBER}）附件：省级电网输配电价表",
             "@from 2023年6月1日", "@until 2026年7月31日", "@source " + published["附件地址"]]
    with pdfplumber.open(pdf) as doc:
        for i, (page, grid) in enumerate(zip(doc.pages, grids, strict=True), 1):
            text = "".join(page.extract_text(x_tolerance=1, y_tolerance=3).split())
            heading, notes = re.split("注[：:]", text)
            name = grid["grid"]
            assert name + "输配电价表" in heading[:42]
            lines.append(f"@grid {grid['province']}|{name}|{i}")
            lines.extend("!" + note for note in re.split(r"(?<=。)(?=[0-9][.])", notes))
            raw, = page.extract_tables(table_settings={"intersection_tolerance": 5})
            table = [["".join((cell or "").split()) for cell in row] for row in raw]
            for row in shenzhen(table) if name == "深圳电网" else standard(table):
                lines.append("|".join(row))
    return "\n".join(lines) + "\n"


def main():
    with (ROOT / "documents/catalogue.csv").open(encoding="utf-8", newline="") as stream:
        records = [r for r in csv.DictReader(stream) if r["文号"] == NUMBER]
    notice, = (r for r in records if r["类型"] == "网页")
    annex, = (r for r in records if r["标题"] == "第三监管周期省级电网输配电价表")
    grids = json.loads((ROOT / "data/source/transmission-tariffs.json").read_text(encoding="utf-8"))["grids"]
    result = extract(Path(sys.argv[1]), {**annex, "标题": notice["标题"]}, grids)
    target = Path(sys.argv[2])
    target.write_text(result, encoding="utf-8", newline="\n")
    print(target, result.count("@grid "), "grids")


if __name__ == "__main__":
    main()
