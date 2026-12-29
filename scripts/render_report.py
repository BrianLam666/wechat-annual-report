"""Render a self-contained HTML poem report + plain-text version from verified digest and LLM content.

Features:
- Resolves {{dotted.stat.path}} tokens inside LLM prose from verified digest.json (raises on missing keys).
- Produces two editions by default: personal (full labels) and share (anonymized labels + quote headers).
- Honors per-chapter / per-wish `share_exclude: true` for sensitive topics.
Pure Python standard library.
"""
import argparse
import html
import json
import re
import sys
from pathlib import Path


def resolve_path(obj, dotted):
    cur = obj
    for part in dotted.split("."):
        if isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return None, False
        elif isinstance(cur, dict):
            if part not in cur or cur[part] is None:
                return None, False
            cur = cur[part]
        else:
            return None, False
    return cur, True


def fmt_val(v):
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, int):
        return f"{v:,}"
    if isinstance(v, float):
        return f"{v:,.1f}".rstrip("0").rstrip(".") if v != int(v) else f"{int(v):,}"
    return str(v)


TOKEN_RE = re.compile(r"\{\{\s*([A-Za-z0-9_.]+)\s*\}\}")


def substitute_tokens(text, digest, missing):
    def repl(m):
        v, ok = resolve_path(digest, m.group(1))
        if not ok:
            missing.add(m.group(1))
            return m.group(0)
        return fmt_val(v)
    return TOKEN_RE.sub(repl, text)


def escape_keep_br(text, highlight=True):
    # Escape HTML first, then restore intentional <br> tags for poetic line breaks
    esc = html.escape(text, quote=False).replace("&lt;br&gt;", "<br>").replace("&lt;br/&gt;", "<br>")
    if highlight:
        # Turn **...** into <strong> safely after escaping
        esc = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", esc)
    return esc


def apply_share_mask(text, alias_map, extra_aliases, self_names):
    out = text
    # Mask quoted-sender labels: ↳ Someone: -> ↳ 朋友:
    out = re.sub(r"↳\s*[^:\n]{1,40}:", "↳ 一位朋友:", out)
    # Replace longest labels first to avoid partial collisions
    pairs = []
    for k, v in (extra_aliases or {}).items():
        if k:
            pairs.append((k, alias_map.get(v, v)))
    for k, v in alias_map.items():
        if k and k != "文件传输助手":
            pairs.append((k, v))
    for k in sorted(self_names or [], key=len, reverse=True):
        if k and len(k) >= 2:
            pairs.append((k, "你"))
    for k, v in sorted(pairs, key=lambda p: -len(p[0])):
        out = out.replace(k, v)
    return out


def build_kpi_html(digest):
    o = digest["overall"]
    m = digest["meta"]
    items = [
        (f"{o['my_total_msgs']:,}", "条", "你发出的消息"),
        (f"{o['active_days_in_complete']}", f"/ {m['elapsed_complete_days']} 天", "你在完整日历日里说过话"),
        (f"{o['my_text_msgs']:,}", "条文本", f"约 {o['my_chinese_chars'] / 10000:.1f} 万汉字"),
        (f"{o['short_le10_share_pct']}%", "是短句", "不超过十个字"),
        (f"{o['late_00_06_share_pct']}%", "在 0–6 点", "深夜发送的消息占比"),
        (f"{o['voice_msgs']}", "条语音", f"另有 {o['sticker_msgs']:,} 个独立表情"),
    ]
    cards = "".join(
        f'<div class="kpi"><div class="v">{html.escape(v)}</div><div class="u">{html.escape(u)}</div><div class="l">{html.escape(l)}</div></div>'
        for v, u, l in items
    )
    return f'<div class="kpi-grid">{cards}</div>'


def norm_verses(ch):
    if "blocks" in ch and ch["blocks"]:
        out = []
        for b in ch["blocks"]:
            if isinstance(b, dict) and "type" in b:
                out.append((b["type"], b.get("text", "")))
        return out
    out = []
    for v in ch.get("verses", []):
        if isinstance(v, str):
            out.append(("p", v))
        elif isinstance(v, dict):
            if "quote" in v:
                out.append(("quote", v["quote"]))
            elif "lead" in v:
                out.append(("lead", v["lead"]))
            elif "p" in v:
                out.append(("p", v["p"]))
    return out


def render_chapter_html(ch, idx, total, digest, is_epilogue=False, share=False, aliases=None, extra_aliases=None, self_names=None):
    aliases = aliases or {}
    extra_aliases = extra_aliases or {}
    self_names = self_names or []
    missing = set()

    def prep(s):
        s = substitute_tokens(s or "", digest, missing)
        if share:
            s = apply_share_mask(s, aliases, extra_aliases, self_names)
        return s

    if is_epilogue:
        kick_default = f"EPILOGUE · FOR {digest['meta']['year'] + 1}"
    elif idx == 0:
        kick_default = "PROLOGUE"
    else:
        kick_default = f"CHAPTER {idx:02d}"
    kicker = prep(ch.get("kicker") or kick_default)
    title = prep(ch.get("title", ""))
    page_label = f"{idx + 1:02d} / {total:02d}"

    chips_html = ""
    chips = ch.get("chips")
    if ch.get("auto_chips"):
        cp = [(w, f"{n:,} 条消息提到") for w, n in digest["overall"].get("catchphrases_msg_hits_top", [])[:6]]
        for tag, n in digest["overall"].get("bracket_emojis_top", [])[:2]:
            cp.append((tag, f"{n:,} 个"))
        chips = cp
    if chips:
        if isinstance(chips[0], dict):
            items = [(c.get("w", ""), c.get("c", "")) for c in chips]
        else:
            items = [(str(c[0]), prep(str(c[1]))) for c in chips]
        if share:
            items = [(apply_share_mask(w, aliases, extra_aliases, self_names), apply_share_mask(c, aliases, extra_aliases, self_names)) for w, c in items]
        inner = "".join(f'<div class="chip"><div class="w">{html.escape(w)}</div><div class="c">{html.escape(c)}</div></div>' for w, c in items)
        chips_html = f'<div class="chips">{inner}</div>'

    paras = []
    for kind, text in norm_verses(ch):
        esc = escape_keep_br(prep(text))
        if kind == "quote":
            paras.append(f'<p class="quote-line">{esc}</p>')
        elif kind == "lead":
            paras.append(f'<p class="lead">{esc}</p>')
        else:
            paras.append(f"<p>{esc}</p>")

    note = prep(ch.get("note", ""))
    note_html = f'<div class="note">{escape_keep_br(note)}</div>' if note else ""

    card_cls = "card wish-card" if is_epilogue else "card"
    return (
        f'<section class="{card_cls}">\n'
        f'  <div class="ch-head"><div><div class="ch-num">{html.escape(kicker)}</div>'
        f'<div class="ch-title">{html.escape(title)}</div></div>'
        f'<div class="page">{page_label}</div></div>\n'
        f'  {chips_html}\n'
        f'  <div class="verse">\n    ' + "\n    ".join(paras) + "\n  </div>\n"
        + (f"  {note_html}\n" if note_html else "")
        + "</section>"
    )


def render_txt(digest, content, share=False, aliases=None, extra_aliases=None, self_names=None, skipped_titles=None):
    aliases = aliases or {}
    extra_aliases = extra_aliases or {}
    self_names = self_names or []

    def prep(s):
        miss = set()
        s = substitute_tokens(s or "", digest, miss)
        if miss:
            raise ValueError(f"Unresolved tokens in text: {sorted(miss)}")
        if share:
            s = apply_share_mask(s, aliases, extra_aliases, self_names)
        return re.sub(r"\*\*([^*]+)\*\*", r"\1", s).replace("<br>", "\n")

    kw = prep(content.get("keyword", ""))
    lines = [
        f"{digest['meta']['year']} 微信年度诗篇｜{prep(content.get('title', ''))}",
        prep(content.get("subtitle", "")),
        f"年度关键词：「{kw}」 · 称号「{prep(content.get('badge', ''))}」",
        "",
        "【数据速览（脚本核验）】",
        f"· 全年你发出 {digest['overall']['my_total_msgs']:,} 条消息，其中文本 {digest['overall']['my_text_msgs']:,} 条（约 {digest['overall']['my_chinese_chars']:,} 汉字）",
        f"· 完整日历日 {digest['meta']['elapsed_complete_days']} 天里，你有 {digest['overall']['active_days_in_complete']} 天说过话，{digest['overall']['silent_days_in_complete']} 天安静",
        f"· ≤10 字短句占 {digest['overall']['short_le10_share_pct']}%，0–6 点消息占 {digest['overall']['late_00_06_share_pct']}%，语音 {digest['overall']['voice_msgs']} 条",
        "",
    ]
    chapters = [c for c in content.get("chapters", []) if not (share and c.get("share_exclude"))]
    for ch in chapters:
        lines.append(f"■ {prep(ch.get('title', ''))}")
        if ch.get("auto_chips"):
            lines.append("  " + " / ".join(f"{w}（{n:,}）" for w, n in digest["overall"]["catchphrases_msg_hits_top"][:6]))
        for kind, t in norm_verses(ch):
            body = prep(t)
            if kind == "quote":
                for ln in body.split("\n"):
                    lines.append(f"  > {ln}")
            else:
                lines.append(body)
        if ch.get("note"):
            lines.append(f"（{prep(ch['note'])}）")
        lines.append("")

    wishes = [w for w in content.get("wishes", []) if not (share and isinstance(w, dict) and w.get("share_exclude"))]
    if wishes or content.get("epilogue_intro"):
        lines.append(f"■ 新的一年（{digest['meta']['year'] + 1}）")
        if content.get("epilogue_intro"):
            lines.append(prep(content["epilogue_intro"]))
        for i, w in enumerate(wishes, 1):
            wt = w["text"] if isinstance(w, dict) else str(w)
            lines.append(f"{i}. {prep(wt)}")
        lines.append("")

    lines.extend([
        f"#我的{ digest['meta']['year'] }年度报告 #微信年度诗篇",
        "",
        "—— 口径说明 ——",
        f"统计区间 {digest['meta']['start_date']} 至 {digest['meta']['until_date']}（完整日历日统计至 {digest['meta']['complete_days_end']}），"
        f"本地微信缓存经 wx-cli 只读读取；{digest['meta']['sessions_ok']} 个会话成功计入，{len(digest['meta']['sessions_failed'])} 个失败未计入。"
        "只统计本人发送的非系统消息，按会话 username 精确查询；图片/表情/语音原文件未解析内容。",
    ])
    for c in content.get("extra_caveats", []):
        lines.append(f"· {prep(c)}")
    if share:
        lines.append("· 本版已自动隐去会话昵称与引用抬头，但仍请你在发布前通读一遍，确认没有具体地名、单位或私人细节。")
    if skipped_titles:
        lines.append("· 分享版已省略涉及私人话题的章节：" + "、".join(skipped_titles))
    return "\n".join(lines)


def collect_quotes(content):
    qs = []
    for ch in content.get("chapters", []):
        for kind, text in norm_verses(ch):
            if kind == "quote" and text:
                qs.append(text)
    return qs


def load_own_texts(cache_dir):
    texts = []
    for p in Path(cache_dir).glob("*.json"):
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        for m in r.get("mine", []):
            c = (m.get("content") or "").replace("\n", " ").strip()
            c = re.sub(r"\s+", " ", c)
            if c:
                texts.append(c)
    return texts


def verify_quotes(content, cache_dir):
    quotes = collect_quotes(content)
    if not quotes:
        return 0, []
    texts = load_own_texts(cache_dir)
    if not texts:
        return 0, []
    bad = []
    for q in quotes:
        # Support multi-line quote blocks via separator ' / ' only if each segment is verbatim? Require each line verbatim.
        qn = re.sub(r"\s+", " ", q.replace("<br>", " ").replace("「", "").replace("」", "")).strip()
        found = any(qn in t for t in texts)
        if not found:
            bad.append(q[:80])
    return len(quotes), bad


def method_html(digest, content, share, skipped_titles, prep):
    m = digest["meta"]
    o = digest["overall"]
    parts = [
        f"1. 统计区间：{m['start_date']} 至 {m['until_date']}（完整日历日口径截至 {m['complete_days_end']}，共 {m['elapsed_complete_days']} 个完整日）。"
        f"本机微信桌面版本地缓存经 wx-cli 只读读取，{m['sessions_ok']} 个非公众号会话成功计入，{len(m['sessions_failed'])} 个加载失败未计入。",
        f"2. 本人发言判定：私聊取发送者非空的消息，群聊优先匹配本人 wxid（{m['self_wxid'] or '未取到，按昵称兜底'}）。"
        f"你共发送 {o['my_total_msgs']:,} 条（不含系统消息），其中文本 {o['my_text_msgs']:,} 条、约 {o['my_chinese_chars']:,} 汉字；"
        f"汉字数包含你粘贴进聊天或存档群的资料与提示词，图片、表情包原图与语音未做内容解析。",
        "3. 引用原话：正文中以引用块呈现的原话均摘自你本人当年发出的文本消息；数据注脚中的比例与计数来自本地脚本汇总。",
    ]
    if m["sessions_failed"]:
        parts.append("4. 未能读取的会话：" + "、".join(prep(f["chat"]) for f in m["sessions_failed"][:10]) + "。")
    if m.get("truncated_sessions"):
        parts.append("提示：以下会话达到单会话安全上限，可能存在截断：" + "、".join(prep(c) for c in m["truncated_sessions"]))
    for c in content.get("extra_caveats", []):
        parts.append("补充说明：" + prep(c))
    if skipped_titles:
        parts.append("隐私处理：分享版自动省略了涉及私人话题的章节：" + html.escape("、".join(skipped_titles), quote=False) + "。")
    if share:
        parts.append("隐私提示：本版为自动脱敏分享版，已替换已知会话名称并隐去引用对象抬头；截图或公开发布前请务必再人工通读一遍。")
    return "".join(f"<p>{p}</p>" for p in parts)


def render_one(digest, content, template, out_dir, share=False):
    out_dir.mkdir(parents=True, exist_ok=True)
    aliases = digest.get("_privacy_aliases", {})
    extra_aliases = content.get("extra_aliases", {})
    self_names = content.get("self_names_for_mask", [digest["meta"].get("self_display")])

    chapters_all = content.get("chapters", [])
    skipped_titles = [c.get("title", "未命名章节") for c in chapters_all if share and c.get("share_exclude")]
    chapters = [c for c in chapters_all if not (share and c.get("share_exclude"))]

    ep_ch = {
        "kicker": content.get("epilogue_kicker"),
        "title": content.get("epilogue_title", "这一年，谢谢你。新的一年——"),
        "verses": [],
        "note": content.get("epilogue_note", "「不是一串冷冰冰的数字，而是一年里你说过的每一句“我在”。」"),
    }
    wishes = [w for w in content.get("wishes", []) if not (share and isinstance(w, dict) and w.get("share_exclude"))]
    miss_w = set()
    w_lis = []
    for i, w in enumerate(wishes, 1):
        wt = w["text"] if isinstance(w, dict) else str(w)
        wt = substitute_tokens(wt, digest, miss_w)
        if share:
            wt = apply_share_mask(wt, aliases, extra_aliases, self_names)
        w_lis.append(f'<li><span class="num">{i}</span>{escape_keep_br(wt)}</li>')
    if miss_w:
        raise ValueError(f"Unresolved tokens in wishes: {sorted(miss_w)}")

    ep_rendered = render_chapter_html(ep_ch, len(chapters), len(chapters) + 1, digest,
                                     is_epilogue=True, share=share, aliases=aliases,
                                     extra_aliases=extra_aliases, self_names=self_names)
    ep_intro_html = ""
    if content.get("epilogue_intro"):
        intro = substitute_tokens(content["epilogue_intro"], digest, miss_w)
        if miss_w:
            raise ValueError(f"Unresolved tokens in epilogue_intro: {sorted(miss_w)}")
        if share:
            intro = apply_share_mask(intro, aliases, extra_aliases, self_names)
        ep_intro_html = f'<div class="verse" style="margin-bottom:18px;"><p>{escape_keep_br(intro)}</p></div>'
    block = ep_intro_html + ('<ul class="wish-list">' + "".join(w_lis) + "</ul>" if w_lis else "")
    if block:
        if '<div class="note">' in ep_rendered:
            ep_rendered = ep_rendered.replace('<div class="note">', block + '<div class="note">', 1)
        else:
            ep_rendered = ep_rendered.replace("\n</section>", block + "\n</section>", 1)

    total_cards = len(chapters) + 1  # chapters include prologue; plus epilogue
    ch_htmls = []
    for i, ch in enumerate(chapters):
        ch_htmls.append(render_chapter_html(ch, i, total_cards, digest, is_epilogue=False,
                                           share=share, aliases=aliases, extra_aliases=extra_aliases, self_names=self_names))

    tag_suffix = "share" if share else "full"
    to_name = content.get("share_to_name", "亲爱的你") if share else content.get("to_name", digest["meta"]["self_display"])
    kw_short = content.get("vinyl_label") or content.get("keyword", "")[:3]

    page_title = ((content.get("share_title") or f"{digest['meta']['year']} 微信年度诗篇") if share
                  else f"你的 {digest['meta']['year']} 微信年度诗篇｜{content.get('title', '')}")
    replacements = {
        "__PAGE_TITLE__": html.escape(page_title),
        "__YEAR__": str(digest["meta"]["year"]),
        "__TITLE__": html.escape(content.get("title", "微信年度诗篇")),
        "__SUBTITLE__": html.escape(content.get("subtitle", "")),
        "__VINYL_LABEL__": html.escape(kw_short[:4]),
        "__SIDE_A__": html.escape(content.get("side_a", "日常与碎话")),
        "__SIDE_B__": html.escape(content.get("side_b", "认真与回应")),
        "__TO_NAME__": html.escape(to_name),
        "__KEYWORD__": html.escape(content.get("keyword", "")),
        "__BADGE__": html.escape(content.get("badge", "认真生活的人")),
        "__KPI_HTML__": build_kpi_html(digest),
        "__CHAPTERS_HTML__": "\n".join(ch_htmls),
        "__EPILOGUE_HTML__": ep_rendered,
        "__HASHTAGS__": html.escape(content.get("hashtags", "#年度报告 #微信年度诗篇 #这一年谢谢自己")),
    }
    h = template
    for k, v in replacements.items():
        h = h.replace(k, v)

    # Method section tokens
    def method_prep(s):
        miss = set()
        s2 = substitute_tokens(s, digest, miss)
        if miss:
            raise ValueError(f"Unresolved tokens in method/caveats: {sorted(miss)}")
        return escape_keep_br(s2, highlight=False)

    h = h.replace("__METHOD_HTML__", method_html(digest, content, share, skipped_titles, method_prep))

    if "__" + "METHOD_HTML__" in h or re.search(r"__[A-Z_]+__", h):
        leftover = re.findall(r"__[A-Z_]+__", h)
        if leftover:
            raise ValueError(f"Template placeholders left unreplaced: {leftover}")

    base = f"{digest['meta']['year']}微信年度报告_{'脱敏分享版' if share else '本人收藏版'}"
    html_path = out_dir / f"{base}.html"
    txt_path = out_dir / f"{base}.txt"
    html_path.write_text(h, encoding="utf-8")
    txt_path.write_text(render_txt(digest, content, share=share, aliases=aliases,
                                   extra_aliases=extra_aliases, self_names=self_names,
                                   skipped_titles=skipped_titles), encoding="utf-8")
    return str(html_path), str(txt_path)


INIT_CONTENT = {
    "_guide": "填写说明：1) 所有 {{overall.my_total_msgs}} 这类 {{路径}} 占位符会从 digest.json 自动替换为精确数字；2) verses 中普通字符串为诗段（用 <br> 换行），{'quote': '...'} 为原话引用块（必须来自 query_cache.py 查到的真实原话），{'lead': '...'} 为加粗高亮句；3) 涉及健康、性取向、收入、家庭隐私或他人敏感私事的章节加 'share_exclude': true，分享版会自动省略；4) 文中出现的非会话名昵称（如 TA 的专属昵称）写进 extra_aliases 映射，例如 {'阿柚': '柚子茶'}，分享版会一并替换。",
    "keyword": "（2字年度关键词，如：接话）",
    "vinyl_label": "（唱片中心2-3字）",
    "title": "（诗集标题，如：接话的人）",
    "subtitle": "（一句话副标题）",
    "side_a": "A面短语",
    "side_b": "B面短语",
    "badge": "年度称号",
    "to_name": "（本人昵称）",
    "chapters": [
        {"title": "序章标题（建议从年初第一句话或跨年时刻切入）", "verses": [], "note": "数据注脚：...", "share_exclude": False},
        {"title": "第1章：最重要的一段关系", "verses": [], "note": "数据注脚：...", "share_exclude": False},
        {"title": "第2章：只属于自己的空间（文件传输助手/单人存档群）", "verses": [], "note": "数据注脚：...", "share_exclude": False},
        {"title": "第3章：AI/工具/草稿纸，或深夜作息", "verses": [], "note": "数据注脚：...", "share_exclude": False},
        {"title": "第4章：学业、工作与具体的人（协作与互助）", "verses": [], "note": "数据注脚：...", "share_exclude": False},
        {"title": "第5章：语言指纹", "auto_chips": True, "verses": [], "note": "数据注脚：...", "share_exclude": False}
    ],
    "epilogue_title": "新的一年——",
    "epilogue_intro": "（一首短引入诗，可用 {{路径}} 引用数字）",
    "wishes": ["（祝福1：结合此人真实细节，不要通用套话）", "（祝福2）", "（祝福3）", "（祝福4）", "（祝福5）"],
    "extra_aliases": {},
    "extra_caveats": []
}


def main():
    ap = argparse.ArgumentParser(description="Render verified WeChat annual poem report (HTML + TXT)")
    ap.add_argument("--digest", help="Path to digest.json from extract_year.py")
    ap.add_argument("--content", help="Path to LLM-written content.json")
    ap.add_argument("--template", help="Path to report_template.html (defaults to bundled asset)")
    ap.add_argument("--out-dir", help="Output directory")
    ap.add_argument("--init-content", help="Write a starter content.json template to this path and exit")
    ap.add_argument("--mode", choices=["both", "full", "share"], default="both")
    ap.add_argument("--no-verify-quotes", action="store_true", help="Skip verbatim quote verification against cache/")
    args = ap.parse_args()

    if args.init_content:
        Path(args.init_content).write_text(json.dumps(INIT_CONTENT, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Starter content written to {args.init_content}")
        return

    if not (args.digest and args.content and args.out_dir):
        ap.error("--digest, --content and --out-dir are required (unless --init-content)")

    tpl_path = Path(args.template) if args.template else Path(__file__).resolve().parent.parent / "assets" / "report_template.html"
    digest = json.loads(Path(args.digest).read_text(encoding="utf-8"))
    content = json.loads(Path(args.content).read_text(encoding="utf-8"))
    template = tpl_path.read_text(encoding="utf-8")

    cache_dir = Path(args.digest).resolve().parent / "cache"
    if not args.no_verify_quotes and cache_dir.is_dir():
        n_q, bad_q = verify_quotes(content, cache_dir)
        if bad_q:
            print("QUOTE VERIFICATION FAILED — 以下引用在你本人的消息缓存中找不到一字不差的原文（可截短但不可改写）：",
                  file=sys.stderr)
            for b in bad_q:
                print(f"  - {b}", file=sys.stderr)
            sys.exit(5)
        print(f"quote verification OK: {n_q}/{n_q} quotes matched verbatim in own messages")

    outputs = {}
    try:
        if args.mode in ("both", "full"):
            h, t = render_one(digest, content, template, Path(args.out_dir), share=False)
            outputs["full_html"], outputs["full_txt"] = h, t
        if args.mode in ("both", "share"):
            h, t = render_one(digest, content, template, Path(args.out_dir), share=True)
            outputs["share_html"], outputs["share_txt"] = h, t
    except ValueError as e:
        print(f"RENDER ERROR: {e}", file=sys.stderr)
        sys.exit(4)

    print(json.dumps(outputs, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
