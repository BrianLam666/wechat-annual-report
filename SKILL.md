---
name: wechat-annual-report
description: 基于本机微信本地缓存生成个人微信年度报告与小红书风格「年度诗篇」（自动统计本人发言、互动关系、语言指纹，产出带核验数字的离线 HTML 卡片报告、纯文本版与自动脱敏分享版）。当用户要求生成微信年度报告、微信年终总结、微信年度诗篇、WeChat Wrapped、复盘今年和谁聊得最多聊了什么并做成报告，或为朋友批量生成时触发。Windows 微信 4.x 已实测；macOS 需用户先自行配好 wx-cli。
agent_created: true
---

# 微信年度报告 · 年度诗篇生成器

把本机微信里真实发生过的痕迹，先变成**核验无误的数据底数**，再写成**有具体意象的现代诗**。脚本负责取数、统计、数字占位替换与脱敏；模型负责找故事、挑原话、写诗和定制祝福。

## 硬边界（不可突破）

- 全程**只读**微信本地数据：不代发消息、不标已读、不改数据库、不通过 GUI 点击微信窗口。
- 所有原始数据、缓存和报告只写在本机工作目录；**不把聊天记录或密钥上传到任何外部网站或云文档**。
- 图片、表情包原图、视频和语音只能拿到占位标记时，明确写明「未解析画面/语音内容」，绝不脑补。
- 原话引用必须来自脚本输出，一字不改；他人原话不进诗，只用互动统计概括关系。
- 统计本人发言时**严禁**把群总消息量当成用户发言；查会话**必须**用 `username`（wxid / chatroom id），不用显示名模糊查询（脚本已内置，勿绕过脚本改用显示名查询）。
- **个性化硬要求**：关键词、诗集标题、章节标题与结构、祝福内容必须由**当前用户本人的 `digest.json` 数据亮点和原话**推导，严禁把某个示例关键词或固定章节模板套给所有人。`content.json` 必须带至少 3 条 `keyword_evidence` 证据。
- **先预览、后正式（强制卡点）**：任何报告都必须先生成「预览稿」给用户过目，**等用户明确确认后**才能生成正式版。用户未确认前，不得直接产出无预览标记的正式文件；用户要求修改时，改完重新预览，直到用户点头。报告全程只存在本地，不上传任何外部平台。

## 依赖说明

- 仅需 `wx-cli`（Windows 可执行文件约 11.3 MB）与 Python 3 标准库；**不需要 ffmpeg，不需要任何 pip 包**。
- 本机已有可用 `wx.exe` 时直接复用；没有时在告知用户来源（`jackwener/wx-cli-again` GitHub Release）、体积与用途后，用 `ensure_wx.py --install` 自动下载（强制校验官方 SHA256）并执行 `wx init`。
- Windows 微信 4.x 已在本机实测通过；macOS 流程（`sudo wx init`、SIP 调试保护设置）未在本机实测，给 Mac 用户指引后让用户自行完成初始化，确认 `wx doctor` 全绿再继续。

## 标准执行流程（SOP）

以下 `{SKILL_DIR}` 指本 `SKILL.md` 所在目录（即技能根目录），`{WORKDIR}` 为本地工作目录（建议 `<当前工作区>/.workbuddy/annual_report_<年份>/`）。

### 1. 确认参数
- 确认年份（默认今年）、截止日期（可选，格式 `YYYY-MM-DD`）、输出目录（默认当前工作区下的 `微信年度报告_<年份>/`）、以及是否需要排除不想分析的聊天（`--exclude`）。
- 用户已经明确要生成报告时直接开始，不要反复盘问；仅当首次需要联网下载第三方 `wx.exe` 而用户尚未授权安装时，先简短说明再征得同意。

### 2. 环境自检与初始化
运行：
```bash
python "{SKILL_DIR}/scripts/ensure_wx.py"
```
- 若未找到 `wx` 且用户同意安装（Windows）：运行 `python "{SKILL_DIR}/scripts/ensure_wx.py" --install`，记下返回的 `wx_path`，后续所有脚本均加 `--wx "<wx_path>"`。
- 检查返回 JSON 中的 `doctor_ok`：
  - 为 `true` 才进入下一步。
  - 为 `false` 时，查看 `checks` 中 `ok=false` 的项目及其 `fix`（常见为微信未登录、密钥缺失需重跑 `wx init`），如实告诉用户卡在哪一步并给出修复指令；**自检不过就停止，不用其他方式硬凑**。

### 3. 拉取全年数据并生成核验底数
运行（耗时常在 1–5 分钟，建议后台运行或设置长 timeout，完成后读取结果）：
```bash
python "{SKILL_DIR}/scripts/extract_year.py" --year <年份> --workdir "{WORKDIR}" [--until YYYY-MM-DD] [--wx <wx路径>] [--exclude "会话1,会话2"]
```
- 脚本会自动：从 `wx doctor` 提取本人 `wxid` 与昵称 → 按 `username` 并发拉取 `history`（带分页防截断）→ 只缓存本人正文（对方消息仅存时间戳元数据）→ 计算 `digest.json`。
- 支持断点缓存：同一 `{WORKDIR}` 重跑分析会秒级复用缓存；只有 `--refresh` 才重新拉取微信。
- 检查结果 JSON 中的 `check_active_plus_silent` 必须为 `true`；记下 `sessions_failed`（未计入会话）和 `truncated_sessions`（达安全上限的会话），脚本会自动写入报告口径说明。

### 4. 阅读底数、挑证据与原话
1. 读取 `{WORKDIR}/digest.json`（含总发言、类型分布、汉字数、短句比例、活跃/沉默日、逐月与逐小时分布、口头禅候选、表情、主题月分布、单聊/群聊 Top 榜、单人存档群、文件传输助手、最早/最晚发言）。
2. 加载 `references/poem_style.md` 并通读写作规范。
3. 用 `query_cache.py` 在本地缓存里补充具体故事与**本人原话**（无需重新访问微信，输出注意用 `--limit` 控制条数，避免撑爆上下文）：
   ```bash
   # 跨年或特定节日时刻原话
   python "{SKILL_DIR}/scripts/query_cache.py" --workdir "{WORKDIR}" --start "2025-12-31 23:50" --end "2026-01-01 02:00" --limit 20
   # 某重要会话里中等长度的生活碎话（均匀抽样）
   python "{SKILL_DIR}/scripts/query_cache.py" --workdir "{WORKDIR}" --chat "对方会话名" --natural --min-len 10 --max-len 90 --stride --limit 25
   # 关键词原话（如祝福、吃饭、选题）
   python "{SKILL_DIR}/scripts/query_cache.py" --workdir "{WORKDIR}" --keyword "生日快乐" --natural --limit 15
   # 一键生成祝福/比喻观点/长文精选素材池
   python "{SKILL_DIR}/scripts/query_cache.py" --workdir "{WORKDIR}" --presets
   ```

### 5. 写 `content.json`（文学部分交给模型）
先生成填写骨架：
```bash
python "{SKILL_DIR}/scripts/render_report.py" --init-content "{WORKDIR}/content.json"
```
然后按 `references/poem_style.md` 填写 `content.json`（**禁止机械套模板**）：
- 先做数据侦查：看 `my_by_type`（文件/链接/图片/语音占比）、`themes` 的 `by_month` 季节性、`catchphrases_msg_hits_top`、`openers_2char_top`、`special_spaces`、关系榜 `first_time` / `my_init_days` / 回复间隔中位数等，找出**只属于这个人的 2–3 个关键词候选**，各配至少 3 条数据或原话证据。
- 结构：`keyword`、`keyword_evidence`（必填，≥3 条具体证据字符串列表）、`vinyl_label`、`title`、`subtitle`、`side_a`、`side_b`、`badge`、`to_name`、`chapters`、`epilogue_title`、`epilogue_intro`、`wishes`。
  - `keyword`：1–8 字动作/名词短语。脚本内置历史示例词（接话/在场/手搓/缝补）拦截表，撞上默认拒绝；确需使用必须填 `allow_keyword_override_reason`（≥12 字专属数据理由）。
  - `title` 与章节 `title`：全部根据素材自拟，不要清一色「××的人」，严禁使用「第1章：最重要的一段关系」这类模板章节名。
  - `chapters`：数量弹性（常见 3–10 章，按素材丰俭定，可参照 `poem_style.md` 的 12 个候选维度菜单自由组合或自创新的维度），每章 `verses` 不能为空。
  - `wishes`：**条数完全不设限**（1 条到十几条均可，也可按用户指定数量），唯一标准是每条绑定只属于此人的真实细节，宁缺毋滥。
- 诗段写法：`verses` 列表中，普通字符串为诗段（段内换行用 `<br>`），`{"quote": "原话"}` 生成左侧竖线引用块，`{"lead": "金句"}` 生成高亮收尾句，句内可用 `**文字**` 加朱砂色强调。章节也可单独设 `"auto_chips": true` 自动展示高频词与表情胶囊。
- 数字写法：精确统计用 `{{overall.my_total_msgs}}` 等占位路径指向 `digest.json` 字段；脚本会自动填入并加千分位。
- 隐私写法：涉及健康、用药、性取向、收入、家庭矛盾、他人私事的章节加 `"share_exclude": true`（敏感祝福写成 `{"text": "...", "share_exclude": true}`）；昵称别名（如某人的专属昵称 `阿柚` 对应会话 `柚子茶`）写进 `extra_aliases`（`{"阿柚": "柚子茶"}`）。正文提具体的人优先用 `{{private_top_by_mine.0.label}}` 占位符，方便脱敏版自动替换。

### 6. 生成「预览稿」并停下来交给用户确认（强制卡点）
运行（必须加 `--preview`）：
```bash
python "{SKILL_DIR}/scripts/render_report.py" --digest "{WORKDIR}/digest.json" --content "{WORKDIR}/content.json" --out-dir "<输出目录>" --preview
```
- 脚本产出 4 个**带预览标记**的文件：
  - `<年份>微信年度报告_预览稿_本人收藏版.html` / `.txt`
  - `<年份>微信年度报告_预览稿_脱敏分享版.html` / `.txt`
  （HTML 顶部有醒目的「预览草稿 · 尚未确认」横幅，TXT 开头也有预览提示；文件名也含「预览稿」。）
- 预览同样会做**原话逐字校验**（错误码 5）、**反模板与完整性校验**（错误码 6：缺 `keyword_evidence`、关键词撞历史示例、章节名套模板、留空章/占位祝福等）和**数字占位校验**（错误码 4）。若报 `QUOTE VERIFICATION FAILED`：用 `query_cache.py --keyword ...` 查真实原文替换，**不要绕过校验或加 `--no-verify-quotes` 硬塞假语录**。
- 生成成功后：
  1. 用 `present_files` 把 `预览稿_本人收藏版.html` 放第一位打开，同时附 `预览稿_脱敏分享版.html`（或 `.txt`）。
  2. 在回复正文里一并给出：**2–3 个候选关键词及各自的数据依据**（标明预览稿当前用的是哪个）、**章节标题清单**、**编号候选祝福池**（6–12 条或按用户期望数量多给候选，方便用户勾选/删改）。
  3. 明确问用户：「关键词用哪个？章节要删/加/改名吗？祝福留哪几条？预览稿确认后我再出正式版。」然后**停止本轮任务，等用户回复**。未经用户明确确认，严禁进入第 7 步。

### 7. 用户确认后生成正式版、验收与交付
- 把用户确认的结果写回 `content.json`（选定的关键词及相关标题/诗段调整、删增后的 `chapters`、用户挑中的 `wishes`）。
- 运行（必须加 `--confirmed-by-user`）：
  ```bash
  python "{SKILL_DIR}/scripts/render_report.py" --digest "{WORKDIR}/digest.json" --content "{WORKDIR}/content.json" --out-dir "<输出目录>" --confirmed-by-user
  ```
  - 脚本会检查 `<输出目录>` 下确实存在 `--preview` 生成的预览稿，否则直接报错拒绝运行（防止跳过预览）。
  - 正式版不含任何「预览草稿」字样，输出：
    - `<年份>微信年度报告_本人收藏版.html` / `.txt`
    - `<年份>微信年度报告_脱敏分享版.html` / `.txt`
- 生成后用 Grep 检查 HTML 中不存在残留的 `{{`、`__TITLE__` 或「预览草稿」字样；环境支持时打开 HTML 截图抽查封面与中间章节排版（不要高频重试）。
- 用 `present_files` 把正式版 `本人收藏版.html` 放第一位打开预览，附本人收藏版 `.txt` 与脱敏分享版 `.html`（可一起给 `.txt`）。
- 在回复里写清：年度关键词与标题的由来（对应哪些数据证据）、最终章节与祝福条数、核心实测数字、**所有文件均只存在本地、未上传云端或发布到任何外部平台**。
- 主动提醒：① 图片/语音未解析；② 若要分享出去，用「脱敏分享版」并人工通读一遍再自行发布；③ 若本次数据修正了此前某次口头结论，明确指出差异。

## 降级规则

| 情况 | 处理方式 |
|---|---|
| 找不到 `wx` 且用户不授权下载 | 输出手动安装与初始化步骤（wx-cli GitHub 链接、`wx init`、`wx doctor`）后停止，不编造报告 |
| `wx doctor` 未全绿 | 列出失败检查项与官方修复提示，建议用户重新登录微信或运行 `wx init`，修复后再跑；不出正式报告 |
| 少量会话失败（<10%） | 继续生成，在报告页末口径说明与最终回复中列出失败会话名 |
| 大量会话失败（≥20%）或本人消息数为 0 | 判定为数据/权限异常，停止写作，贴出错误原因与排查建议 |
| 本人全年消息数偏少（<500 条） | 告知数据量不足以支撑长篇年报，自动缩成 1–3 章轻量短诗，不硬凑 |
| 模型上下文吃紧（会话多、原话多） | 严格用 `query_cache.py --limit` 与 `--stride` 分批少量取样，不把 `cache/` 原始大 JSON 直接读进上下文 |

## 分享给朋友

朋友拿到本技能压缩包（`wechat-annual-report.zip`）后，解压到用户级技能目录 `~/.workbuddy/skills/`（Windows 即 `C:\Users\<用户名>\.workbuddy\skills\`），重启或新开 WorkBuddy 会话后说一句「生成我的 2026 微信年度报告」即可触发。
