"""Re-read selected public ECNote entries for maintainers, without changing the release."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import time
from pathlib import Path

if __package__:
    from . import ecnote_sync as sync
    from .knowledge_coverage import WARNING_LABELS, check_archive
else:
    import ecnote_sync as sync
    from knowledge_coverage import WARNING_LABELS, check_archive


def review(seed, target, identifiers, fetcher, max_seconds, checkpoint=None):
    """Only known public documents may be requested. Never replace a partial source in place."""
    known = {row["id"]: row for row in seed.load()}
    requested = list(dict.fromkeys(identifiers))
    if not requested or any(key not in known for key in requested):
        raise ValueError("请提供已收录的 ECNote 文档 ID，用空格隔开。")
    target.mkdir(parents=True, exist_ok=False)
    staged = sync.Archive(target)
    staged.docs.mkdir()
    deadline = time.monotonic() + max_seconds
    completed, skipped = [], {}
    stop = ""
    consecutive = 0
    for pos, key in enumerate(requested, 1):
        try:
            doc = sync.fetch_document(fetcher, key, deadline, checkpoint or target / "progress",
                                      large_page=known[key]["clauses"] >= 20)
        except (sync.RateLimited, sync.BudgetReached) as error:
            stop = str(error)
            break
        except sync.SyncError as error:
            skipped[key] = str(error)
            consecutive += 1
            if consecutive >= 3:
                stop = fetcher.defer("连续三份未能取到完整正文，先核对站点状态",
                                     datetime.now(timezone.utc) + timedelta(minutes=30))
                break
            continue
        consecutive = 0
        fields = doc.fields
        for name in ("date", "status", "publisher", "doc_no"):
            if not fields.get(name):
                fields[name] = known[key].get(name, "")
        fields.update(channel=fetcher.used, chars=len(doc.body))
        staged.write_document(fields, doc.body)
        completed.append(fields)
        if pos % 10 == 0 or pos == 1 or pos == len(requested):
            print(f"{pos}/{len(requested)}，完整 {len(completed)} 份，已请求 {fetcher.requests} 页。", flush=True)

    staged.write(completed)
    errors, warnings = [], {name: [] for name in WARNING_LABELS}
    check_archive(target, errors, warnings)
    if errors:
        raise ValueError("；".join(errors[:3]))
    done = {row["id"] for row in completed}
    result = {
        "requested": len(requested), "completed": len(done), "requests": fetcher.requests,
        "remaining": [key for key in requested if key not in done],
        "failures": skipped, "stop": stop,
        "warnings": {name: len(items) for name, items in warnings.items() if items},
    }
    (target / "review.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description="仅供获授权的维护者按 ID 复核分页，不修改或发布快照")
    parser.add_argument("--ids", required=True, help="已收录的公开文档 ID，以空格分隔")
    parser.add_argument("--output", required=True, type=Path, help="用于存放复核结果的新目录")
    parser.add_argument("--checkpoint", type=Path, help="中断时保留已核对的分页，下一轮复用此目录")
    parser.add_argument("--max-seconds", type=int, default=240)
    args = parser.parse_args()
    seed = sync.Archive(sync.FRAMEWORK / "knowledge" / "ecnote")
    client = sync.Fetcher(transport="direct", interval=100.0, retries=1, pause_file=seed.path / sync.PAUSE_NAME)
    result = review(seed, args.output, args.ids.split(), client, args.max_seconds, args.checkpoint)
    print(f"归档 {result['completed']}/{result['requested']}，待核 {len(result['remaining'])}。{result['stop']}")
    if result["remaining"]:
        print("本轮只生成已核完的文件。剩余 ID 见复核包 review.json，确认原因和限速后再继续。")


if __name__ == "__main__":
    main()
