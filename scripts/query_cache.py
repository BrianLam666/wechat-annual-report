"""Query locally cached own messages without re-fetching WeChat (stdlib only).

Used after extract_year.py to pull verbatim quotes, time-window anecdotes, and theme samples
so every quotation in the poem comes from real records and fits in the model's context window.
"""
import argparse
import collections
import datetime as dt
import json
import random
import re
from pathlib import Path

BANNED_SUBSTR = ["<?xml", "[链接]", "原文", "###", "以下是"]


def load_records(cache_dir, chat_filter=None):
    out = []
    for p in sorted(Path(cache_dir).glob("*.json")):
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if chat_filter and chat_filter.lower() not in (r.get("chat") or "").lower() and chat_filter.lower() not in (r.get("username") or "").lower():
            continue
        for m in r.get("mine", []):
            out.append({
                "time": m["time"], "chat": r["chat"], "chat_type": r["chat_type"],
                "type": m["type"], "content": (m.get("content") or "").replace("\n", " ").strip(),
            })
    out.sort(key=lambda z: z["time"])
    return out


def is_natural(t, min_len=10, max_len=110):
    if not (min_len <= len(t) <= max_len):
        return False
    if t.startswith(("<?xml", "[链接]", "[引用]")):
        return False
    if any(b in t for b in BANNED_SUBSTR) or "↳" in t:
        return False
    return True


def main():
    ap = argparse.ArgumentParser(description="Search cached own messages for quotes and anecdotes")
    ap.add_argument("--workdir", required=True, help="Same workdir used by extract_year.py")
    ap.add_argument("--chat", help="Filter by chat name or username substring")
    ap.add_argument("--keyword", action="append", default=[], help="Keyword(s) that must appear (repeatable; OR within one run via --any)")
    ap.add_argument("--any", action="store_true", help="Match ANY of the --keyword values instead of ALL")
    ap.add_argument("--start", help="Start time YYYY-MM-DD or 'YYYY-MM-DD HH:MM'")
    ap.add_argument("--end", help="End time YYYY-MM-DD or 'YYYY-MM-DD HH:MM'")
    ap.add_argument("--min-len", type=int, default=1)
    ap.add_argument("--max-len", type=int, default=120)
    ap.add_argument("--natural", action="store_true", help="Exclude XML/links/quote chains for clean prose quotes")
    ap.add_argument("--limit", type=int, default=30)
    ap.add_argument("--stride", action="store_true", help="Sample evenly across the matching timeline instead of taking the first N")
    ap.add_argument("--presets", action="store_true", help="Print curated pools (wishes, voice, longest, moments) as JSON")
    args = ap.parse_args()

    cache_dir = Path(args.workdir).resolve() / "cache"
    recs = load_records(cache_dir, args.chat)

    if args.presets:
        texts = [r for r in recs if r["type"] == "文本"]
        wishes = [r for r in texts if is_natural(r["content"], 4, 120) and ("生日快乐" in r["content"] or "新年快乐" in r["content"])]
        marks = ["就像", "好像", "不如", "宁愿", "其实", "凭什么", "为什么", "自由", "浪漫", "命运", "幸福", "意义", "希望", "喜欢"]
        voice = [r for r in texts if is_natural(r["content"], 14, 55) and any(w in r["content"] for w in marks)]
        longest = sorted([r for r in texts if is_natural(r["content"], 60, 400)], key=lambda z: -len(z["content"]))
        dedup, seen = [], set()
        for r in longest:
            k = r["content"][:30]
            if k not in seen:
                seen.add(k)
                dedup.append(r)
        random.seed(42)
        v_sample = random.sample(voice, min(30, len(voice))) if voice else []
        out = {
            "wishes_sample": wishes[:25],
            "voice_pool_size": len(voice),
            "voice_sample": v_sample,
            "longest_dedup_top20": dedup[:20],
        }
        s = json.dumps(out, ensure_ascii=False, indent=2)
        out_file = Path(args.workdir).resolve() / "presets_quotes.json"
        out_file.write_text(s, encoding="utf-8")
        print(s[:12000])
        print(f"\n[saved full JSON to {out_file}]")
        return

    matched = []
    for r in recs:
        if r["type"] != "文本":
            continue
        t = r["content"]
        if args.natural and not is_natural(t, args.min_len, args.max_len):
            continue
        if not args.natural and not (args.min_len <= len(t) <= args.max_len):
            continue
        if args.start and r["time"] < args.start:
            continue
        if args.end:
            end = args.end if len(args.end) > 10 else args.end + " 23:59"
            if r["time"] > end:
                continue
        if args.keyword:
            if args.any and not any(k in t for k in args.keyword):
                continue
            if not args.any and not all(k in t for k in args.keyword):
                continue
        matched.append(r)

    if args.stride and len(matched) > args.limit:
        step = len(matched) / args.limit
        picks = [matched[int(i * step)] for i in range(args.limit)]
    else:
        picks = matched[: args.limit]

    print(f"matched={len(matched)} returned={len(picks)}")
    for r in picks:
        print(f"{r['time']} | @{r['chat']} | {r['content']}")


if __name__ == "__main__":
    main()
