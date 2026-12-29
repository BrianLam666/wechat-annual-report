"""Extract a user's own WeChat messages and verified interaction stats for a target year.

Read-only against WeChat local data via wx-cli. Stores only the user's own full message text
in the local cache; counterpart messages are reduced to (timestamp, type, quote_flag) tuples.
Pure Python standard library.
"""
import argparse
import collections
import concurrent.futures
import datetime as dt
import hashlib
import json
import math
import re
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wx_common import find_wx, get_self_identity, is_me_message, run_wx_json  # noqa: E402

DEFAULT_THEMES = {
    "论文/科研": ["论文", "文献", "选题", "开题", "中期", "导师", "投稿", "期刊", "发表"],
    "统计/数据/代码": ["数据", "回归", "统计", "代码", "问卷", "抽样", "Stata", "Python", "变量", "显著"],
    "课程/作业/考试": ["作业", "课程", "考试", "期末", "上课", "课堂", "pre", "汇报"],
    "保研/考研/实习/工作": ["保研", "考研", "实习", "工作", "面试", "offer", "上班", "简历"],
    "AI工具": ["AI", "DeepSeek", "豆包", "Claude", "GPT", "Codex", "ChatGPT", "模型", "WorkBuddy"],
    "猫/宠物": ["猫", "小咪", "小狗", "修勾"],
    "吃饭/奶茶/美食": ["吃饭", "奶茶", "好吃", "火锅", "麦当劳", "外卖"],
    "回家/出行": ["回家", "车票", "高铁", "飞机", "旅游"],
    "熬夜/失眠/累/焦虑": ["失眠", "睡不着", "熬夜", "焦虑", "内耗", "难受", "崩溃"],
    "祝福/关心": ["生日快乐", "新年快乐", "辛苦", "加油", "抱抱", "心疼", "祝你"],
}

PLACEHOLDER_TAGS = {
    "[链接]", "[图片]", "[表情]", "[引用]", "[视频]", "[文件]", "[语音]",
    "[位置]", "[名片]", "[合并聊天记录]", "[系统]",
}

STOP_NGRAMS = {
    "就是", "可以", "我们", "你们", "自己", "现在", "没有", "知道", "时候", "还是",
    "这个", "那个", "因为", "如果", "但是", "然后", "觉得", "一些", "有点", "真的",
    "我感", "行了", "可能", "主要", "之前", "今天", "起来",
}
STOP_NGRAMS.update(list("的了是我你他在不也就都和有这那他们她们它一个什么怎么吗呢啊吧呀哦嘛呗哈嗯额诶哇噢"))


def safe_name(s):
    clean = re.sub(r"[^A-Za-z0-9_.-]", "_", s or "")[:60]
    return f"{clean}_{hashlib.sha1((s or '').encode('utf-8')).hexdigest()[:8]}"


def fetch_one_session(wx_path, session, year, start_ts, end_ts, me_info, cache_dir, page_size, max_msgs, refresh):
    ch = session.get("chat") or ""
    uname = session.get("username") or ""
    ctype = session.get("chat_type") or ""
    key = uname or ch  # CRITICAL: query by stable username, never display name (avoids alias lookup failures)
    cache_key = f"{year}|{end_ts}|{key}"
    cache_file = cache_dir / f"{safe_name(key)}.json"

    if cache_file.exists() and not refresh:
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if cached.get("cache_key") == cache_key and cached.get("me_rule") == me_info["rule_tag"]:
                return cached
        except Exception:
            pass

    t0 = time.time()
    msgs = []
    offset = 0
    truncated = False
    try:
        while True:
            batch_obj = run_wx_json(
                wx_path,
                ["history", key, "--since", f"{year}-01-01", "--until", dt.datetime.fromtimestamp(end_ts - 1).strftime("%Y-%m-%d"),
                 "-n", str(page_size), "--offset", str(offset), "--json"],
                timeout=240,
            )
            batch = batch_obj.get("messages", []) if isinstance(batch_obj, dict) else batch_obj
            if not batch:
                break
            msgs.extend(batch)
            offset += len(batch)
            if len(batch) < page_size:
                break
            if offset >= max_msgs:
                truncated = True
                break
    except Exception as e:
        return {"chat": ch, "username": uname, "chat_type": ctype, "error": str(e)[:200], "my_count": 0, "mine": [], "theirs_meta": []}

    mine, theirs_meta = [], []
    total_non_system = 0
    for m in msgs:
        ts = m.get("timestamp") or 0
        if not (start_ts <= ts < end_ts):
            continue
        if m.get("type") == "系统":
            continue
        total_non_system += 1
        if is_me_message(m, ctype, me_info["self_wxid"], me_info["self_names"]):
            mine.append({
                "time": m.get("time", ""),
                "ts": ts,
                "type": m.get("type", ""),
                "content": m.get("content") or "",
            })
        elif ctype == "private":
            c = m.get("content") or ""
            theirs_meta.append([ts, m.get("type", ""), 1 if "↳" in c else 0])

    mine.sort(key=lambda x: x["ts"])
    theirs_meta.sort(key=lambda x: x[0])
    rec = {
        "cache_key": cache_key,
        "me_rule": me_info["rule_tag"],
        "chat": ch,
        "username": uname,
        "chat_type": ctype,
        "total_msgs": total_non_system,
        "my_count": len(mine),
        "mine": mine,
        "theirs_meta": theirs_meta,
        "truncated": truncated,
        "elapsed": round(time.time() - t0, 2),
    }
    tmp = cache_file.with_suffix(".tmp")
    tmp.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    tmp.replace(cache_file)
    return rec


def median_reply_minutes(events):
    """events: sorted list of (ts, is_me). Compute reply gaps <= 1h for sender switches."""
    me_resp, they_resp = [], []
    for i in range(1, len(events)):
        prev_ts, prev_me = events[i - 1]
        ts, me = events[i]
        gap = ts - prev_ts
        if prev_me != me and 0 < gap <= 3600:
            (me_resp if me else they_resp).append(gap / 60.0)
    return {
        "my_reply_to_them_median_min": round(statistics.median(me_resp), 1) if me_resp else None,
        "their_reply_to_me_median_min": round(statistics.median(they_resp), 1) if they_resp else None,
    }


def private_stats(rec):
    mine, theirs = rec["mine"], rec["theirs_meta"]
    events = sorted([(m["ts"], True) for m in mine] + [(t[0], False) for t in theirs], key=lambda x: x[0])
    total = len(events)
    if not total:
        return None
    by_day = collections.defaultdict(list)
    dates = set()
    late_n = 0
    for ts, is_me in events:
        d = dt.datetime.fromtimestamp(ts)
        by_day[d.date().isoformat()].append(is_me)
        dates.add(d.date().isoformat())
        if d.hour < 6:
            late_n += 1
    my_init = sum(1 for v in by_day.values() if v and v[0])
    my_q = sum(1 for m in mine if "↳" in m["content"])
    their_q = sum(1 for t in theirs if t[2])
    r = {
        "label": rec["chat"],
        "username": rec["username"],
        "total": total,
        "mine": len(mine),
        "theirs": len(theirs),
        "my_share_pct": round(len(mine) / total * 100, 1),
        "active_days": len(dates),
        "my_init_days": my_init,
        "their_init_days": len(dates) - my_init,
        "late_00_06_msgs": late_n,
        "my_quotes_in_chat": my_q,
        "their_quotes_in_chat": their_q,
        "first_time": dt.datetime.fromtimestamp(events[0][0]).strftime("%Y-%m-%d %H:%M"),
        "last_time": dt.datetime.fromtimestamp(events[-1][0]).strftime("%Y-%m-%d %H:%M"),
    }
    r.update(median_reply_minutes(events))
    return r


def build_digest(ok_recs, failed_recs, year, start_ts, end_ts, complete_end_day, me_info, themes, elapsed_sec):
    all_mine = []
    priv_stats = []
    grp_stats = []
    filehelper = None
    for r in ok_recs:
        for m in r["mine"]:
            d = dt.datetime.fromtimestamp(m["ts"])
            all_mine.append({
                "chat": r["chat"], "chat_type": r["chat_type"], "username": r["username"],
                "time": m["time"], "ts": m["ts"], "type": m["type"], "content": m["content"], "dt": d,
            })
        if r["chat_type"] == "private":
            ps = private_stats(r)
            is_fh = (r["username"] == "filehelper" or r["chat"] in ("文件传输助手", "filehelper"))
            if ps and is_fh:
                filehelper = ps
            elif ps:
                priv_stats.append(ps)
        else:
            share = r["my_count"] / max(1, r["total_msgs"]) * 100
            days_s = len({m["time"][:10] for m in r["mine"]})
            grp_stats.append({
                "label": r["chat"], "username": r["username"], "my_count": r["my_count"],
                "total_msgs": r["total_msgs"], "my_share_pct": round(share, 1),
                "active_days": days_s,
                "solo_group": r["total_msgs"] >= 20 and share >= 99.0,
                "first_my": r["mine"][0]["time"] if r["mine"] else "",
                "last_my": r["mine"][-1]["time"] if r["mine"] else "",
            })

    all_mine.sort(key=lambda z: z["ts"])
    by_type = collections.Counter(m["type"] for m in all_mine)
    texts_raw = [m for m in all_mine if m["type"] == "文本"]
    clean_texts = [m["content"].replace("\n", " ").strip() for m in texts_raw
                   if m["content"].strip() and not m["content"].lstrip().startswith("<?xml")]
    cn_chars = sum(len(re.findall(r"[一-鿿]", t)) for t in clean_texts)
    le10 = sum(1 for t in clean_texts if len(t) <= 10)

    active_dates = {m["time"][:10] for m in all_mine}
    start_day = dt.date(year, 1, 1)
    complete_dates = []
    cur = start_day
    while cur <= complete_end_day:
        complete_dates.append(cur.isoformat())
        cur += dt.timedelta(days=1)
    silent_dates = [d for d in complete_dates if d not in active_dates]

    by_day_cnt = collections.Counter(m["time"][:10] for m in all_mine)
    top_days = []
    for day, cnt in by_day_cnt.most_common(10):
        top_c = collections.Counter(m["chat"] for m in all_mine if m["time"][:10] == day).most_common(3)
        top_days.append({"date": day, "count": cnt, "top_chats": [[c, n] for c, n in top_c]})

    by_month = {f"{i:02d}": 0 for i in range(1, 13)}
    for m in all_mine:
        by_month[f"{m['dt'].month:02d}"] += 1
    by_hour = {f"{i:02d}": 0 for i in range(24)}
    for m in all_mine:
        by_hour[f"{m['dt'].hour:02d}"] += 1
    late_cnt = sum(v for h, v in by_hour.items() if int(h) < 6)
    late_priv = collections.Counter(m["chat"] for m in all_mine if m["dt"].hour < 6 and m["chat_type"] == "private")

    # Text bursts: consecutive text messages in same chat with <=60s gap
    by_chat_mine = collections.defaultdict(list)
    for m in all_mine:
        by_chat_mine[m["chat"]].append(m)
    max_burst = None
    bursts_3plus = 0
    for ch, ms in by_chat_mine.items():
        cur = []
        for m in ms + [None]:
            if m is None or m["type"] != "文本" or (cur and m["ts"] - cur[-1]["ts"] > 60):
                if len(cur) >= 3:
                    bursts_3plus += 1
                    if max_burst is None or len(cur) > max_burst["length"]:
                        max_burst = {
                            "length": len(cur), "chat": ch, "start_time": cur[0]["time"],
                            "samples": [x["content"].replace("\n", " ")[:40] for x in cur[:6]],
                        }
                cur = [m] if (m is not None and m["type"] == "文本") else []
            else:
                cur.append(m)

    emj = collections.Counter()
    ats = collections.Counter()
    qs = collections.Counter()
    openers = collections.Counter()
    for t in clean_texts:
        for e in re.findall(r"\[([^\[\]\s]{1,8})\]", t):
            tag = f"[{e}]"
            if tag not in PLACEHOLDER_TAGS:
                emj[tag] += 1
        w2 = re.sub(r"^\[[^\]]+\]", "", t).strip()[:2]
        if len(w2) == 2:
            openers[w2] += 1
    # Count @ and quoted names across ALL my messages (WeChat quotes are often typed as 链接/文件, not 文本)
    for m in all_mine:
        for a in re.findall(r"@([^\s@]{1,20})", m["content"]):
            ats[a] += 1
        for q in re.findall(r"↳\s*([^:\n]{1,40}):", m["content"]):
            qs[q.strip()] += 1

    # Candidate ngrams -> count messages containing each candidate (strip bracket tags first)
    no_bracket_texts = [re.sub(r"\[[^\[\]]{1,10}\]", " ", t) for t in clean_texts]
    bad_chars = set("的了是我你他在不也就都和有这那它一个什么怎么吗呢啊吧呀哦嘛呗哈嗯额诶哇噢")
    ngram_candidates = collections.Counter()
    for t in no_bracket_texts:
        s2 = re.sub(r"[^一-鿿]", " ", t)
        for seg in s2.split():
            for n in (2, 3):
                for i in range(len(seg) - n + 1):
                    w = seg[i:i + n]
                    # exclude if exact stopword, or pure 1-char grammatical function character at edge for 2-char
                    if w in STOP_NGRAMS or all(ch in bad_chars for ch in w):
                        continue
                    if n == 2 and (w[0] in bad_chars and w[1] in bad_chars):
                        continue
                    if len(set(w)) == 1 and w != "哈哈":
                        continue
                    ngram_candidates[w] += 1
    phrase_hits = []
    seen_words = []
    for w, raw_c in ngram_candidates.most_common(600):
        if raw_c < 15 or len(phrase_hits) >= 45:
            break
        # skip substring duplicates like 我感/感觉 overlap or 老师老师
        if any(w in sw or sw in w for sw in seen_words[:200]):
            continue
        msg_cnt = sum(1 for t in no_bracket_texts if w in t)
        phrase_hits.append([w, msg_cnt])
        seen_words.append(w)
    # deduplicate substrings (if '不行了' exists, skip '不行' only when it is pure subset with near count? keep both, LLM can choose)
    phrase_hits.sort(key=lambda x: -x[1])
    catchphrases = phrase_hits[:45]

    # Theme monthly counts (message contains any group keyword)
    theme_stats = {}
    clean_with_m = [(m["content"], m["dt"].month) for m in texts_raw if m["content"].strip() and not m["content"].lstrip().startswith("<?xml")]
    for name, words in themes.items():
        mc = {f"{i:02d}": 0 for i in range(1, 13)}
        for content, mo in clean_with_m:
            if any(w in content for w in words):
                mc[f"{mo:02d}"] += 1
        tot = sum(mc.values())
        peak_m = max(mc.items(), key=lambda kv: kv[1])[0] if tot else None
        theme_stats[name] = {"total": tot, "peak_month": peak_m, "by_month": mc}

    # Private rankings
    priv_by_mine = sorted(priv_stats, key=lambda z: -z["mine"])
    priv_by_total = sorted(priv_stats, key=lambda z: -z["total"])
    solo_groups = [g for g in grp_stats if g["solo_group"]]
    solo_total_mine = sum(g["my_count"] for g in solo_groups)

    # Alias map for share version (deterministic)
    aliases = {}
    if filehelper:
        aliases[filehelper["label"]] = "文件传输助手"
    for i, p in enumerate(priv_by_total):
        letter = chr(ord("A") + i) if i < 26 else f"F{i}"
        aliases[p["label"]] = f"朋友{letter}"
    grp_by_total = sorted(grp_stats, key=lambda z: -z["total_msgs"])
    for i, g in enumerate(grp_by_total):
        letter = chr(ord("A") + i) if i < 26 else f"G{i}"
        aliases[g["label"]] = f"群聊{letter}"

    digest = {
        "meta": {
            "year": year,
            "start_date": f"{year}-01-01",
            "until_date": dt.datetime.fromtimestamp(end_ts - 1).strftime("%Y-%m-%d"),
            "complete_days_end": complete_end_day.isoformat(),
            "elapsed_complete_days": len(complete_dates),
            "partial_last_day": complete_end_day < dt.datetime.fromtimestamp(end_ts - 1).date(),
            "sessions_scanned": len(ok_recs) + len(failed_recs),
            "sessions_ok": len(ok_recs),
            "sessions_failed": [{"chat": f["chat"], "username": f.get("username"), "error": f.get("error")} for f in failed_recs],
            "truncated_sessions": [r["chat"] for r in ok_recs if r.get("truncated")],
            "self_wxid": me_info["self_wxid"],
            "self_display": me_info["self_names"][0] if me_info["self_names"] else (me_info["self_wxid"] or "我"),
            "extract_elapsed_sec": round(elapsed_sec, 1),
        },
        "overall": {
            "my_total_msgs": len(all_mine),
            "my_by_type": dict(by_type.most_common()),
            "my_text_msgs": len(texts_raw),
            "my_clean_text_msgs": len(clean_texts),
            "my_chinese_chars": cn_chars,
            "my_avg_cn_chars_per_clean_text": round(cn_chars / max(1, len(clean_texts)), 1),
            "short_le10_share_pct": round(le10 / max(1, len(clean_texts)) * 100, 1),
            "active_days_all": len(active_dates),
            "active_days_in_complete": len(complete_dates) - len(silent_dates),
            "silent_days_in_complete": len(silent_dates),
            "silent_dates": silent_dates,
            "late_00_06_msgs": late_cnt,
            "late_00_06_share_pct": round(late_cnt / max(1, len(all_mine)) * 100, 2),
            "voice_msgs": by_type.get("语音", 0),
            "sticker_msgs": by_type.get("表情", 0),
            "by_month": by_month,
            "by_hour": by_hour,
            "top_days": top_days,
            "max_burst": max_burst,
            "bursts_3plus": bursts_3plus,
            "bracket_emojis_top": emj.most_common(20),
            "catchphrases_msg_hits_top": catchphrases,
            "openers_2char_top": openers.most_common(20),
            "question_text_count": sum(1 for t in clean_texts if ("？" in t or "?" in t)),
        },
        "themes": theme_stats,
        "private_top_by_mine": priv_by_mine[:20],
        "private_top_by_total": priv_by_total[:20],
        "top_late_night_private": [[c, n] for c, n in late_priv.most_common(10)],
        "groups_top_by_mine": sorted(grp_stats, key=lambda z: -z["my_count"])[:20],
        "groups_top_by_total": grp_by_total[:15],
        "special_spaces": {
            "filehelper": filehelper,
            "solo_groups_count": len(solo_groups),
            "solo_groups_my_msgs": solo_total_mine,
            "solo_groups_top": sorted(solo_groups, key=lambda z: -z["my_count"])[:12],
        },
        "my_top_quoted_names": qs.most_common(15),
        "my_top_at_names": ats.most_common(15),
        "first_my_messages": [
            {"time": m["time"], "chat": m["chat"], "type": m["type"], "content": m["content"].replace("\n", " ")[:120]}
            for m in all_mine[:10]
        ],
        "last_my_messages": [
            {"time": m["time"], "chat": m["chat"], "type": m["type"], "content": m["content"].replace("\n", " ")[:120]}
            for m in all_mine[-10:]
        ],
        "_privacy_aliases": aliases,
    }
    return digest


def main():
    ap = argparse.ArgumentParser(description="Extract own WeChat messages and verified stats for a year")
    ap.add_argument("--year", type=int, required=True)
    ap.add_argument("--until", help="Inclusive end date YYYY-MM-DD (default: today for current year, Dec 31 for past years)")
    ap.add_argument("--workdir", required=True, help="Output working directory (kept local)")
    ap.add_argument("--wx", help="Path to wx binary")
    ap.add_argument("--me-name", action="append", default=[], help="Extra self display nickname if needed")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--refresh", action="store_true", help="Ignore local cache and re-fetch from wx")
    ap.add_argument("--include-folded", action="store_true", help="Include folded group chats")
    ap.add_argument("--exclude", default="", help="Comma-separated substrings of chat names/usernames to exclude")
    ap.add_argument("--page-size", type=int, default=50000)
    ap.add_argument("--max-msgs", type=int, default=1000000, help="Per-session safety cap")
    ap.add_argument("--themes-json", help="Optional JSON file overriding theme keyword groups")
    args = ap.parse_args()

    t_start = time.time()
    wx_path = find_wx(args.wx)
    if not wx_path:
        print("ERROR: wx-cli not found. Run scripts/ensure_wx.py --install first.", file=sys.stderr)
        sys.exit(2)

    today = dt.date.today()
    until_str = args.until or (today.isoformat() if args.year >= today.year else f"{args.year}-12-31")
    until_day = dt.date.fromisoformat(until_str)
    start_day = dt.date(args.year, 1, 1)
    start_ts = int(dt.datetime.combine(start_day, dt.time.min).timestamp())
    end_ts = min(int(dt.datetime.combine(until_day + dt.timedelta(days=1), dt.time.min).timestamp()), int(time.time()))
    complete_end_day = min(until_day, today) if until_day < today else (today - dt.timedelta(days=1))
    if complete_end_day < start_day:
        complete_end_day = start_day - dt.timedelta(days=1)

    workdir = Path(args.workdir).resolve()
    cache_dir = workdir / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    me_info = get_self_identity(wx_path, extra_names=args.me_name)
    me_info["rule_tag"] = f"selfid:{me_info['self_wxid']}|names:{','.join(me_info['self_names'])}"
    print(f"self_wxid={me_info['self_wxid']} self_names={me_info['self_names']} doctor_ok={me_info['doctor_ok']}", flush=True)
    if not me_info["self_wxid"] and not me_info["self_names"]:
        print("ERROR: cannot determine self identity from wx doctor/contacts. Pass --me-name <你的微信昵称>.", file=sys.stderr)
        sys.exit(3)

    s_obj = run_wx_json(wx_path, ["sessions", "-n", "5000", "--json"], timeout=120)
    sessions = s_obj.get("sessions", s_obj) if isinstance(s_obj, dict) else s_obj
    excl = [x.strip() for x in args.exclude.split(",") if x.strip()]
    skip_types = set() if args.include_folded else {"official_account", "folded"}
    targets = []
    seen_keys = set()
    for s in sessions:
        if s.get("chat_type") in skip_types:
            continue
        if s.get("timestamp", 0) and s.get("timestamp", 0) < start_ts:
            continue
        ch = s.get("chat") or ""
        un = s.get("username") or ch
        if un in seen_keys:
            continue
        if any(x in ch or x in un for x in excl):
            continue
        seen_keys.add(un)
        targets.append(s)

    print(f"fetching {len(targets)} candidate sessions for {args.year}...", flush=True)
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(fetch_one_session, wx_path, s, args.year, start_ts, end_ts, me_info,
                          cache_dir, args.page_size, args.max_msgs, args.refresh) for s in targets]
        for i, f in enumerate(concurrent.futures.as_completed(futs), 1):
            results.append(f.result())
            if i % 50 == 0 or i == len(targets):
                print(f"progress {i}/{len(targets)} elapsed={round(time.time() - t_start, 1)}s", flush=True)

    ok_recs = [r for r in results if not r.get("error")]
    failed_recs = [r for r in results if r.get("error")]
    themes = json.loads(Path(args.themes_json).read_text(encoding="utf-8")) if args.themes_json else DEFAULT_THEMES

    digest = build_digest(ok_recs, failed_recs, args.year, start_ts, end_ts, complete_end_day, me_info, themes, time.time() - t_start)
    digest_path = workdir / "digest.json"
    digest_path.write_text(json.dumps(digest, ensure_ascii=False, indent=2), encoding="utf-8")

    o = digest["overall"]
    m = digest["meta"]
    print(json.dumps({
        "digest_path": str(digest_path),
        "my_total_msgs": o["my_total_msgs"],
        "my_text_msgs": o["my_text_msgs"],
        "my_chinese_chars": o["my_chinese_chars"],
        "active_days_in_complete": o["active_days_in_complete"],
        "silent_days_in_complete": o["silent_days_in_complete"],
        "elapsed_complete_days": m["elapsed_complete_days"],
        "check_active_plus_silent": (o["active_days_in_complete"] + o["silent_days_in_complete"] == m["elapsed_complete_days"]),
        "sessions_ok": m["sessions_ok"],
        "sessions_failed": len(m["sessions_failed"]),
        "top5_private_by_mine": [(p["label"], p["mine"], p["total"]) for p in digest["private_top_by_mine"][:5]],
        "top5_private_by_total": [(p["label"], p["total"], p["mine"]) for p in digest["private_top_by_total"][:5]],
        "elapsed_sec": m["extract_elapsed_sec"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
