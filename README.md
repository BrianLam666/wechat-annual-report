# 微信年度报告 · 年度诗篇 Skill（wechat-annual-report）

一个给 **WorkBuddy / Claude Code** 等支持 Agent Skills 的 AI 助手用的技能包：读取**本机微信本地缓存**（只读），把你这一年**自己发过的消息、和谁互动最多、语言指纹、深夜与春节时刻**统计清楚，再写成一份**小红书「年度诗篇」风格的年度报告**。

不是冷冰冰的柱状图模板，而是「原来我真的这样生活过」的诗句 + 只属于你这一年细节的定制祝福。同时一次产出**本人收藏版**和**自动脱敏分享版**（方便发朋友圈 / 小红书，不怕泄露朋友昵称）。

---

## ✨ 特点

- **真正基于你本人的发言**：自动识别你的微信 `wxid`，改群昵称前的发言也不会漏；绝不会把「群里 12 万条消息」当成「你发了 12 万条」。
- **按唯一会话 ID 取数**：不会因为两个好友同名、或好友改过备注就漏统/串数据。
- **数字与原话双重防幻觉**：
  - 诗中的精确数字用 `{{overall.my_total_msgs}}` 占位符从统计结果自动填入，字段写错直接报错；
  - 所有引用原话自动与本地本人发言缓存逐字比对，**找不到原文就拒绝生成报告**。
- **一键双版本 + 自动脱敏**：每次同时生成 `本人收藏版.html/.txt` 和 `脱敏分享版.html/.txt`。分享版自动替换会话名、指定昵称别名、引用抬头，并省略标记为敏感的章节和祝福。
- **隐私优先**：全程**只读**微信数据，不代发消息、不标已读、不改数据库；本地缓存只保存你本人发言的正文，对方消息只保留时间戳用于统计互动天数；报告只存在你自己电脑上，不上传任何云端。
- **零 pip 依赖**：纯 Python 标准库，只需要 `wx-cli` 读取本地微信（脚本可在 Windows 自动下载校验官方 SHA256 的版本），**不需要 ffmpeg**。

---

## 📥 安装方法（三选一）

### 方式 1：一句话让 WorkBuddy 自动安装（最省事，推荐给朋友）

打开你的 WorkBuddy，新建一个会话，直接发送这句话：

> 帮我从 GitHub 仓库 https://github.com/BrianLam666/wechat-annual-report 下载并安装 `wechat-annual-report` 技能到用户级技能目录（`~/.workbuddy/skills/wechat-annual-report`，确保解压或克隆后 `SKILL.md` 直接位于该目录下，不要多套一层文件夹），装好后告诉我怎么用。

### 方式 2：手动下载 zip（无需 git）

1. 点击本仓库右上角的绿色 **Code** 按钮 → **Download ZIP**。
2. 解压下载的 `wechat-annual-report-main.zip`，把解压出来的文件夹 **重命名为 `wechat-annual-report`**（里面直接能看到 `SKILL.md`）。
3. 把它整个放进 WorkBuddy 用户技能目录：
   - Windows：`C:\Users\<你的电脑用户名>\.workbuddy\skills\`
   - macOS / Linux：`~/.workbuddy/skills/`
4. **重新打开一个新的 WorkBuddy 会话**，让它扫描新技能。

### 方式 3：git clone

```bash
git clone https://github.com/BrianLam666/wechat-annual-report.git wechat-annual-report
# 然后把 wechat-annual-report 文件夹移到 ~/.workbuddy/skills/ 下
```

---

## 💬 怎么使用

在 WorkBuddy 新会话里直接说：

> **生成我的微信年度报告**

或者指定范围：

> 用 wechat-annual-report 技能，总结我 2025 年全年的微信聊天，生成年度诗篇和脱敏分享版。

**第一次运行会发生什么：**
1. 自检本机 `wx-cli`。Windows 用户如果没装，AI 会告知来源（`jackwener/wx-cli-again` GitHub 官方 Release，约 11 MB）并征得你同意后自动下载、校验官方 SHA256、运行 `wx init` 提取本机数据库密钥。
2. 自检 `wx doctor` 全绿后，按会话唯一 ID 拉取全年聊天记录（首次几百个会话约需 2–5 分钟；**之后修改文案重算只需约 10 秒**，因为有本地缓存）。
3. 输出 HTML 卡片报告（浏览器打开，右上角可导出 PDF）和纯文本版。

> **平台与版本**：Windows + 微信 4.x 已完整实测通过，需电脑本地微信已登录并有本地聊天缓存。macOS 文档包含 `sudo wx init` 与 SIP 指引，但作者未在 Mac 真机端到端实测。图片、表情包原图和语音没有画面/声音解析，报告中会如实注明。

---

## 📂 目录结构

```
SKILL.md                      # 触发词、硬边界、SOP 与失败降级规则
README.md                     # 本说明
LICENSE                       # MIT 开源协议
scripts/
├── ensure_wx.py              # 自检 / 安装 wx-cli，提取本人 wxid
├── extract_year.py           # 全量取数、本人发言识别、断点缓存、统计核验
├── query_cache.py            # 本地缓存检索原话、跨年夜/某日时间线
├── render_report.py          # 数字占位填充、原话逐字校验、脱敏、渲染 HTML/TXT
└── wx_common.py              # wx-cli 调用公共工具
references/
└── poem_style.md             # 年度诗篇写作规范（文风、选词、定制祝福、隐私红线）
assets/
└── report_template.html      # 黑胶唱片 + 楷体诗行的离线卡片模板
```

---

## 🔒 隐私与安全提醒

- `C:\Users\<用户名>\.wx-cli\all_keys.json` 是你本机微信数据库的解密密钥，**千万不要上传 GitHub、网盘或发给别人**。本仓库只包含脚本代码，不包含任何密钥或聊天记录。
- 脱敏分享版是自动辅助脱敏，公开发布到社交平台前，**请务必自己再通读一遍**。
- 本项目仅供个人整理自己的聊天记录与学习交流使用，请尊重与你聊天他人的隐私。MIT License 开源。
