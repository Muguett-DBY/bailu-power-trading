"""Stateless public evidence for chat, MCP and knowledge connectors. No user workspace."""
import argparse
import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

if __package__:
    from . import bot_export, lookup
    from .handbook_questions import question_scope
    from .policy_text import SPLIT_MARKETS, canonical_area, region_name
else:
    import bot_export
    import lookup
    from handbook_questions import question_scope
    from policy_text import SPLIT_MARKETS, canonical_area, region_name

KNOWLEDGE = Path(__file__).resolve().parents[1] / "knowledge"
PUBLIC = ("handbook", "registry", "official", "ecnote")
# A mention can be an IM placeholder or a display name. Never interpret HTML or fetch a URL.
PREFIX = re.compile(r"^(?:(?:<at\b[^>]*>[^<]*</at>|[@＠][^\s，,：:]+(?=[\s，,：:])|您好|你好|请问|请帮我查一下|帮我查一下)"
                    r"[\s,，:：、！!]*)+", re.I)
LINK_REQUEST = re.compile(r"[\s,，。；;]+(?:请|麻烦)?(?:附上?|给出?|带上?|补上?|列出)(?:相关|官方|政策|原文|附件|出处|的|和|及|链接|网址|依据)+[。！？?]*$")
REPEAT = re.compile(r"^(?:那|这个|上面|刚才|相关|政策|官方|的|请|麻烦|给我|给个|发个|补个|附上?|来源|出处|依据|原文|和|附件|呢|链接|在哪|是什么|网址|再说一遍|[，。?？\s])+$")
SCOPE_QUESTION = re.compile(r"配额|偏差|零售|现货限价|签约[量比]|峰谷|分时电价|考核|抵.{0,4}碳|绿电.*碳排|结算价|代理购电")
FOLLOW_REFERENCE = re.compile(r"(?:那|还有|改查|再查|看)?((?:附件[0-9一二三四五六七八九十]+|第[0-9一二三四五六七八九十百零.]+[条节])+)(?:呢|的原文|怎么规定的)?$")
DOC_NO = re.compile(r"(?:[一-龥]{1,12}[〔［【\[](?:19|20)\d\d[〕］】\]])?\d{1,6}号")
DOC_TITLE = re.compile("《[^《》]+》")
REFERENCE = re.compile(r"第.{1,10}[条章节项]|\d号|附件\s*[一二三四五六七八九十\d]|《|〔")
AMOUNT = re.compile(r"(?<![\d.])\d[\d,，]*(?:\.\d+)?\s*(?:万|亿)?(?:兆瓦时|千瓦时|度电?|[mk]wh)(?![a-z])", re.I)
AMOUNT_FOLLOW = re.compile(r"(?:那|如果)?(?:改成|换成|改为|按|是)?(?:呢|的话呢|怎么算|算呢)?")
LOCAL_PATH = re.compile(r"(?:\b[A-Za-z]:[\\/]|(?:\.\.?/)?(?:knowledge|scripts|\.bailu[^/\s]*)/)[^\s，。；、）]+")
LINK = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")


def check_public_checkout():
    """Refuse to serve a work-in-progress or an untracked handbook on the network."""
    root = KNOWLEDGE.parent
    if not (root / ".git").exists():
        raise ValueError("机器人服务需要单独克隆的公开框架仓库。")
    files = ["knowledge/" + part for part in ("handbook", "policy_registry.json", "documents", "ecnote/index.json",
                                              "ecnote/docs", "ecnote/evidence.json")]
    try:
        changes = subprocess.check_output(
            ["git", "--no-optional-locks", "status", "--porcelain", "--ignored", "-uall", "--", *files],
            cwd=root, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError("无法核对白露公共库，请检查 Git 和仓库目录。") from exc
    if changes:
        raise ValueError("公共库存在本地修改或额外文件。请用单独的干净公开副本启动，保留现有资料。")


def clean(text):
    text = PREFIX.sub("", text.strip())
    text = LINK_REQUEST.sub("", text)
    text = re.sub(r"^(?:请)?(?:给个|发个|有|给下|有没有|补个)(?=链接|原文|出处|依据)", "", text)
    if not REFERENCE.search(text):
        text = re.sub(r"(?<=[一-龥])\s+(?=[一-龥])", "", text)
    return canonical_area(re.sub(r"\s+", " ", text).strip(" \t，,。？！?!"))


def clarify(message):
    return {"status": "clarify", "answer": message, "results": [], "issues": []}


def scope(question, region, previous, day):
    """Resolve an explicit market first. Never recover a person or group from global state."""
    if (when := lookup.BUSINESS_DAY.match(question)) and REFERENCE.search(question):
        requested = date(*map(int, when.groups())).isoformat()
        if day and requested != day:
            return clarify("问题中的日期与指定的交易日不同。请确认要查哪一天。")
        day = requested
        question = question[when.end():].lstrip(" ，,")
    context = question_scope(question, region)
    if context is None:
        return clarify("涉及不同地区，请一次指定一个市场。先查哪个省或电网？")
    place, subject = context
    prior_day = lookup.BUSINESS_DAY.match(previous)
    if prior_day:
        previous = previous[prior_day.end():].lstrip(" ，,")
    prior = question_scope(previous, "") if previous else None
    bare_area = place and re.fullmatch(r"(?:那|换成|换到|改成|如果是|放到|在)?(?:省|市|地区|市场)?(?:的呢|呢|又如何|怎么样)?", subject)
    repeat = REPEAT.fullmatch(question) and re.search("来源|出处|依据|原文|链接|网址|再说一遍", question)
    reference = FOLLOW_REFERENCE.fullmatch(question.replace(" ", ""))
    rest, amounts = AMOUNT.subn("", question)
    changed_amount = amounts == 1 and AMOUNT_FOLLOW.fullmatch(rest.replace(" ", ""))
    if prior_day and not day and (reference or bare_area or repeat or changed_amount):
        day = date(*map(int, prior_day.groups())).isoformat()
    if reference:
        documents = set(DOC_NO.findall(previous) or DOC_TITLE.findall(previous))
        if len(documents) != 1 or not prior or (place and prior[0] and prior[0] != place):
            return clarify("这个条款或附件属于哪份文件？请补充文号。")
        place = place or prior[0]
        question = documents.pop()
        if reference[1].startswith("第"):
            parents = set(re.findall(r"附件[0-9一二三四五六七八九十]+", previous.replace(" ", "")))
            if len(parents) > 1:
                return clarify("这条规定属于哪个附件？请补充附件号。")
            if parents:
                question += parents.pop()
        question += reference[1]
    elif bare_area or repeat or changed_amount:
        if not prior or not prior[1].strip():
            return clarify("你要查哪一项业务或哪份文件？请补充地区和关键词。")
        # Do not carry a province-bound document number across markets.
        if bare_area and REFERENCE.search(previous):
            return clarify("换了市场，请给出要查的业务或当地文件名。")
        question = prior[1] if bare_area else previous
        if not bare_area and region and prior[0] and region != prior[0]:
            return clarify("上次的问题与这次的地区不同，请确认要查的市场。")
        place = place or prior[0]
    elif prior and not place and (re.match(r"^(那|再问|还有|改成|如果|这个|它的)", question)
                                  or question.endswith("呢")):
        place = prior[0]
    if place in SPLIT_MARKETS and not REFERENCE.search(question):
        a, b = SPLIT_MARKETS[place]
        return clarify(f"想查{a}还是{b}？两个市场的规则可能不同。")
    if not place and SCOPE_QUESTION.search(question) and not (REFERENCE.search(question)
            or re.search(r"全国|国家|什么是|是什么|什么意思|定义|概念|区别", question)):
        return clarify("请先告诉我交易所在的省份或电网，方便核对当地规则。")
    return question, place, day


def handbook_text(row):
    # A lead is often truncated before a condition, an exception or a formula.
    path = KNOWLEDGE / "handbook" / Path(row["path"]).name
    lines = path.read_text(encoding="utf-8").splitlines()[row["line"]:]
    paragraphs = []
    for line in lines:
        if line.startswith(("## ", "依据：")):
            break
        if line.strip() and not line.startswith(("关键词：", "> ", "# ")):
            paragraphs.append(line.strip())
    if sum(map(len, paragraphs)) <= 620:
        return "\n".join(paragraphs)
    hit = row.get("excerpt", "").strip("…")
    # Preserve an overview and the closing qualification for long topics.
    focus = next((p for p in paragraphs if hit and hit in p and len(p) <= 600), row.get("excerpt", ""))
    selected = [focus]
    if paragraphs and len(paragraphs[0]) + len(focus) <= 600:
        selected.insert(0, paragraphs[0])
    if paragraphs and sum(map(len, selected)) + len(paragraphs[-1]) <= 620:
        selected.append(paragraphs[-1])
    return "\n".join(dict.fromkeys(selected))


def evidence(row, position, day=""):
    source = row["source"]
    related = row.get("match") == "related"
    status = row.get("version_status") or row.get("status")
    notes = [v for v in (status, *row.get("warnings", ())) if v]
    if related:
        notes.insert(0, "相关手册，适用范围待核")
    if source == "ecnote":
        notes.insert(0, "ECNote 仅供定位，原文和效力待核")
    if source == "handbook":
        excerpt = handbook_text(row)
    else:
        excerpt = row.get("excerpt") or row.get("basis") or ""
    if not excerpt:
        notes.append("仅命中目录，条文待核")
    if when := row.get("as_of") or day:
        notes.append("查询日期 " + when)
    if row.get("checked_on"):
        notes.append("核验日 " + row["checked_on"])
    title = row["title"]
    location = row.get("location", "")
    if row.get("through_page"):
        location += "至第 " + row["through_page"] + " 页"
    heading = " · ".join(filter(None, [title, row.get("region"), row.get("article"), location, row.get("number")]))
    refs = [LINK.sub(r"\1 \2", ref) for ref in bot_export.links(row.get("citations", ()))]
    excerpt = bot_export.public_text(excerpt)
    extra = ()
    if source == "handbook" and (basis := bot_export.public_text(row.get("basis", ""))):
        if refs:
            extra = bot_export.URL.findall(basis)
        else:
            refs.append("手册所列依据 " + basis)
    elif source == "ecnote":
        extra = row.get("official_references", ())
    for url in extra:
        if bot_export.public_url(url) and not any(url in ref for ref in refs):
            refs.append("相关原件，适用性待核 " + url)
    if not any("://" in ref for ref in refs):
        notes.append("官方出处待核")
    if source == "ecnote":
        refs.append("快照定位 " + row["url"])
    if len(refs) > 3:
        notes.append("仅列前三项出处，其他依据待核")
    parts = [heading, " · ".join(dict.fromkeys(n.rstrip("。，") for n in notes)), excerpt, *refs[:3]]
    content = LOCAL_PATH.sub("", "\n".join(s for s in parts if s))
    # Rank bands for external knowledge clients, not confidence probabilities.
    score = .45 if source == "ecnote" else .65 if related else .95 if excerpt else .55
    related = related or source == "ecnote"
    return {"source": source, "title": title, "content": content, "score": round(score - .05 * position, 2),
            "related": related, "status": "related" if related else "matched", "citations": refs[:3]}


def search(question: str, *, region: str = "", day: str = "", previous: str = "", limit: int = 3) -> dict:
    """Retrieve evidence, not model-generated advice. Callers supply their own scoped follow-up context."""
    if not 1 <= limit <= 5 or len(question) > 512 or len(previous) > 512 or len(region) > 24:
        raise ValueError("问题和上轮问题最多各 512 字，地区最多 24 字，条数 1 到 5。")
    if day:
        try:
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day):
                raise ValueError
            day = date.fromisoformat(day).isoformat()
        except ValueError as exc:
            raise ValueError("交易日请用有效日期 YYYY-MM-DD。") from exc
    if not question.strip():
        raise ValueError("请给出电力或碳市场问题。")
    question = clean(question)
    if not question:
        return clarify("想查哪项电力交易或碳市场规则？可以告诉我地区和业务。")
    result = scope(question, region_name(region), clean(previous), day)
    if isinstance(result, dict):
        return result
    question, region, day = result
    if not REFERENCE.search(question):
        question = re.sub("签约量(?=最低|至少|不得低于)", "签约比例", question)
        question = AMOUNT.sub("", question).replace("这边", "").replace("咋", "怎么").rstrip("呀啊")
        question = re.sub(r"(?:我们|我司|公司|企业|客户)?(?:购买了?|买了?|购入了?)(?=绿电|绿证)", "", question)
        question = re.sub(r"[，,。]?请?(?:附|给|带)(?:上|个)?(?:官方|发布页|原文|链接|和|附件|政策|依据)+$", "", question)
    if not question.strip():
        return clarify("要查什么规则？请补充地区和业务。")
    # Never search a caller's project or its ECNote overlay. An unrecognised
    # message must not trigger an exhaustive scan of thousands of documents.
    try:
        data = lookup.lookup(KNOWLEDGE, None, [question], region=region, day=day, limit=limit + 2,
                             sources=PUBLIC, targeted_only=True)
    except ValueError as exc:
        raise ValueError("请核对检索词、日期和文号。") from exc
    rows = list(lookup.display_rows(data["results"]))
    issues = data["issues"]
    if any("多个版本或附件" in s for s in issues):
        return clarify("找到了多个版本或附件。请补充交易日、完整文号或附件号。")
    if not rows:
        return {"status": "not_found", "results": [], "issues": issues,
                "answer": "未找到可核对的依据。" + (issues[0] if issues else "请补充地区、文件全名或文号。")}
    results = [evidence(r, i, day) for i, r in enumerate(rows[:limit])]
    best = results[0]
    warnings = [s for s in issues if not s.startswith(("列出相关手册", "ECNote"))]
    answer = "\n".join([*warnings, best["content"]])
    return {"status": best["status"], "answer": answer, "results": results, "issues": issues}


def main():
    parser = argparse.ArgumentParser(description="只读检索白露内置公开资料，默认输出适合聊天的首条证据。")
    parser.add_argument("question")
    parser.add_argument("--previous", default="")
    parser.add_argument("--region", default="")
    parser.add_argument("--day", default="")
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        reply = search(args.question, region=args.region, day=args.day, previous=args.previous, limit=args.limit)
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(reply, ensure_ascii=False) if args.json else reply["answer"])


if __name__ == "__main__":
    main()
