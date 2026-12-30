"""Render a self-contained HTML poem report + plain-text version from verified digest and LLM content.

Features:
- Resolves {{dotted.stat.path}} tokens inside LLM prose from verified digest.json (raises on missing keys).
- Produces two editions by default: personal (full labels) and share (anonymized labels + quote headers).
- Honors per-chapter / per-wish `share_exclude: true` for sensitive topics.
- Anti-template guard: rejects copy-pasted sample keywords, canned chapter titles, and missing keyword evidence.
- Two-stage preview gate: `--preview` writes clearly marked draft files; `--confirmed-by-user` (final edition)
  refuses to run until preview files exist in the same output directory.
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
        part = part.strip()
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


TOKEN_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")

# Historical sample keywords that caused every user's report to look identical.
# Allowed only with an explicit, specific allow_keyword_override_reason.
RESERVED_EXAMPLE_KEYWORDS = {"接话", "在场", "手搓", "缝补"}

# Verbatim canned chapter titles from older INIT_CONTENT skeletons.
RESERVED_CHAPTER_TITLES = {
    "序章标题（建议从年初第一句话或跨年时刻切入）",
    "第1章：最重要的一段关系",
    "第2章：只属于自己的空间（文件传输助手/单人存档群）",
    "第3章：AI/工具/草稿纸，或深夜作息",
    "第4章：学业、工作与具体的人（协作与互助）",
    "第5章：语言指纹",
}

# Generic placeholder fragments that must never survive into rendered content.
PLACEHOLDER_MARKERS = (
    "（2字年度关键词", "（诗集标题", "（一句话副标题", "（在此写", "（从 query_cache.py",
    "（本章收束金句", "（结合此人真实细节", "（祝福1", "数据注脚：...",
)

PREVIEW_BANNER_HTML = (
    '<div style="position:sticky;top:0;z-index:999;background:#c84c38;color:#fff;'
    'font-family:PingFang SC,Microsoft YaHei,sans-serif;font-size:13px;line-height:1.6;'
    'padding:10px 16px;text-align:center;box-shadow:0 2px 10px rgba(0,0,0,0.12);">'
    '预览草稿 · 尚未确认 ｜ 关键词、标题、章节、祝福均可修改；请向助手确认后再生成正式版'
    '</div>'
)
PREVIEW_NOTICE_TXT = "【预览草稿 · 尚未确认】关键词、标题、章节、祝福均可修改；确认后再生成正式版。\n\n"


def validate_content(content):
    """Anti-template validation. Raises ValueError with actionable Chinese messages."""
    errs = []
    kw = str(content.get("keyword") or "").strip()
    title = str(content.get("title") or "").strip()

    if not kw or len(kw) > 8 or any(m in kw for m in PLACEHOLDER_MARKERS):
        errs.append("keyword 必填，且为 1–8 字的精炼动作/名词短语（不能是未填写的模板提示）。")
    if not title or any(m in title for m in PLACEHOLDER_MARKERS):
        errs.append("title 必填，需根据本人素材自拟诗集标题（不能用模板占位文字）。")

    override = str(content.get("allow_keyword_override_reason") or "").strip()
    kw_hit_reserved = kw in RESERVED_EXAMPLE_KEYWORDS
    title_hit_reserved = title in {f"{w}的人" for w in RESERVED_EXAMPLE_KEYWORDS}
    if (kw_hit_reserved or title_hit_reserved) and len(override) < 12:
        errs.append(
            f"关键词或标题撞上了历史示例（keyword={kw!r}, title={title!r}），极易导致每个人的报告千篇一律。"
            "请回到 digest.json 与 query_cache.py 重新找一个只属于此人的关键词；"
            "若本人数据确实强烈支撑该词，必须在 content.json 顶层填写 allow_keyword_override_reason"
            "（不少于 12 个字的具体数据理由，不能只写『很符合』）后重试。"
        )

    ev = content.get("keyword_evidence")
    if not isinstance(ev, list) or len(ev) < 3 or any(not str(x or "").strip() or len(str(x).strip()) < 4 for x in ev):
        errs.append(
            "keyword_evidence 必填且至少 3 条非空证据（字符串列表），"
            "每条写清来自 digest.json 的具体字段数值或 query_cache.py 查到的真实原话，证明关键词不是套模板来的。"
        )

    chs = content.get("chapters")
    if not isinstance(chs, list) or not chs:
        errs.append("chapters 至少要有 1 个章节（按此人数据亮点自由定数量与结构）。")
    else:
        for i, ch in enumerate(chs):
            if not isinstance(ch, dict):
                errs.append(f"第 {i + 1} 个章节必须是对象。")
                continue
            ctitle = str(ch.get("title") or "").strip()
            if not ctitle or ctitle in RESERVED_CHAPTER_TITLES or any(m in ctitle for m in PLACEHOLDER_MARKERS):
                errs.append(
                    f"第 {i + 1} 个章节 title={ctitle!r} 为空、是模板固定标题或含占位提示，"
                    "请根据本章具体素材自拟标题。"
                )
            if not norm_verses(ch):
                errs.append(f"章节「{ctitle or i + 1}」的 verses/blocks 为空，不能留空章。")

    ws = content.get("wishes")
    if not isinstance(ws, list) or not ws:
        errs.append("wishes 至少要保留 1 条定制祝福（条数不设上限，但每条都要有真实细节）。")
    else:
        for i, w in enumerate(ws):
            wt = w.get("text") if isinstance(w, dict) else w
            if not str(wt or "").strip() or any(m in str(wt) for m in PLACEHOLDER_MARKERS):
                errs.append(f"第 {i + 1} 条祝福为空或仍是占位模板，请替换为绑定此人细节的真实祝福。")

    # Scan prose for leftover template markers
    for ch in (chs or []):
        if isinstance(ch, dict):
            for _, t in norm_verses(ch):
                if any(m in t for m in PLACEHOLDER_MARKERS):
                    errs.append(f"章节「{ch.get('title', '')}」正文仍含模板占位提示，请替换。")
    if any(m in str(content.get("epilogue_intro") or "") for m in PLACEHOLDER_MARKERS):
        errs.append("epilogue_intro 仍含模板占位提示，请替换。")

    if errs:
        raise ValueError("反模板与完整性校验未通过：\n- " + "\n- ".join(errs))


def substitute_tokens(text, digest, missing):
    def repl(m):
        key = m.group(1).strip()
        v, ok = resolve_path(digest, key)
        if not ok:
            missing.add(key)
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


def render_one(digest, content, template, out_dir, share=False, preview=False):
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

    base = (f"{digest['meta']['year']}微信年度报告_"
            f"{'预览稿_' if preview else ''}{'脱敏分享版' if share else '本人收藏版'}")
    html_path = out_dir / f"{base}.html"
    txt_path = out_dir / f"{base}.txt"
    txt_body = render_txt(digest, content, share=share, aliases=aliases,
                          extra_aliases=extra_aliases, self_names=self_names,
                          skipped_titles=skipped_titles)
    if preview:
        if "<body>" in h:
            h = h.replace("<body>", "<body>\n" + PREVIEW_BANNER_HTML, 1)
        else:
            h = PREVIEW_BANNER_HTML + h
        txt_body = PREVIEW_NOTICE_TXT + txt_body
    html_path.write_text(h, encoding="utf-8")
    txt_path.write_text(txt_body, encoding="utf-8")
    return str(html_path), str(txt_path)


INIT_CONTENT = {
    "_guide": (
        "填写铁律：1) 先读 digest.json 找此人独有的数据亮点，再定关键词、章节与祝福，严禁照搬任何示例；"
        "2) keyword_evidence 必填：至少 3 条具体证据（digest.json 字段数值或 query_cache.py 查到的原话）；"
        "3) keyword 为 1–8 字动作/名词短语；历史示例词（接话/在场/手搓/缝补）默认被脚本拒绝，除非填写 allow_keyword_override_reason（≥12字专属数据理由）；"
        "4) chapters 数量与标题完全自由，每章 title 必须根据本章素材自拟，verses 不能为空；verses 中普通字符串用 <br> 换行，"
        "{'quote': '...'} 为本人原话逐字引用，{'lead': '...'} 为加粗高亮句；精确数字写 {{overall.my_total_msgs}} 这类路径由脚本替换（写错报错）；"
        "5) wishes 条数不设上限（1 条到十几条均可），每条绑定只属于此人的细节，宁缺毋滥；预览阶段可先在对话里给候选祝福池供用户挑选；"
        "6) 涉及健康、用药、性取向、收入、家庭隐私或他人敏感私事的章节/祝福加 'share_exclude': true；非会话名的昵称写 extra_aliases 映射；"
        "7) 必须先运行 --preview 给用户看预览稿，用户明确确认后才能加 --confirmed-by-user 生成正式版。"
    ),
    "keyword": "",
    "keyword_evidence": ["", "", ""],
    "allow_keyword_override_reason": "",
    "vinyl_label": "",
    "title": "",
    "subtitle": "",
    "side_a": "",
    "side_b": "",
    "badge": "",
    "to_name": "",
    "share_to_name": "亲爱的你",
    "chapters": [
        {"title": "", "verses": [], "note": "", "share_exclude": False}
    ],
    "epilogue_title": "",
    "epilogue_intro": "",
    "wishes": [],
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
    ap.add_argument("--preview", action="store_true",
                    help="Generate draft files marked as 预览稿 (with banner). Show to user and wait for confirmation.")
    ap.add_argument("--confirmed-by-user", action="store_true",
                    help="Generate final edition ONLY after the user has reviewed preview files and explicitly confirmed.")
    ap.add_argument("--no-verify-quotes", action="store_true", help="Skip verbatim quote verification against cache/")
    args = ap.parse_args()

    if args.init_content:
        Path(args.init_content).write_text(json.dumps(INIT_CONTENT, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Starter content written to {args.init_content}")
        return

    if not (args.digest and args.content and args.out_dir):
        ap.error("--digest, --content and --out-dir are required (unless --init-content)")

    if args.preview and args.confirmed_by_user:
        ap.error("--preview 与 --confirmed-by-user 不能同时使用：请先 --preview 给用户看，确认后再 --confirmed-by-user。")
    if not (args.preview or args.confirmed_by_user):
        ap.error("必须显式指定阶段：先加 --preview 生成预览稿给用户确认；用户确认后加 --confirmed-by-user 生成正式版。不允许跳过预览。")

    out_dir = Path(args.out_dir)
    if args.confirmed_by_user and not list(out_dir.glob("*微信年度报告_预览稿_*.html")):
        ap.error(
            f"在 {out_dir} 下没有找到任何预览稿（*微信年度报告_预览稿_*.html），拒绝直接生成正式版。"
            "请先用 --preview 生成预览稿并给用户确认，再用 --confirmed-by-user。"
        )

    tpl_path = Path(args.template) if args.template else Path(__file__).resolve().parent.parent / "assets" / "report_template.html"
    digest = json.loads(Path(args.digest).read_text(encoding="utf-8"))
    content = json.loads(Path(args.content).read_text(encoding="utf-8"))
    template = tpl_path.read_text(encoding="utf-8")

    try:
        validate_content(content)
    except ValueError as e:
        print(f"CONTENT VALIDATION ERROR (exit 6):\n{e}", file=sys.stderr)
        sys.exit(6)
    print(f"anti-template & completeness check OK: keyword={content['keyword']!r}, "
          f"chapters={len(content.get('chapters', []))}, wishes={len(content.get('wishes', []))}")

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
            h, t = render_one(digest, content, template, out_dir, share=False, preview=args.preview)
            outputs["full_html"], outputs["full_txt"] = h, t
        if args.mode in ("both", "share"):
            h, t = render_one(digest, content, template, out_dir, share=True, preview=args.preview)
            outputs["share_html"], outputs["share_txt"] = h, t
    except ValueError as e:
        print(f"RENDER ERROR: {e}", file=sys.stderr)
        sys.exit(4)

    if args.preview:
        outputs["status"] = "preview_pending_confirmation"
        outputs["next_step"] = (
            "把预览稿和候选关键词交给用户查看并停下等待。用户明确确认/选定后，"
            "将选定的关键词、章节和祝福写回 content.json，再加 --confirmed-by-user 重新运行生成正式版（届时自动去掉预览标记）。"
        )
    else:
        outputs["status"] = "final_confirmed"
    print(json.dumps(outputs, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
