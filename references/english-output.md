# 输出语言是英文时：和中文版不同的地方

> 只在 `course.json` 顶层写了 `"language": "en"`、或单篇笔记第一行是 `<!-- lang: en -->` 时读。没写到的条款照原来的规则文件；**和别的规则冲突时以本文件为准**。
> 标记词、文件名和固定说法与 `scripts/lang.py` 的英文表相同，由 `tests/test_writer_spec_digest.py` 对账；改这里要两边一起改。

## 1. 哪些写英文，哪些照旧写中文

| 写英文 | 照旧写中文 |
|---|---|
| 正文、标题、图注、表格、自测和练习的题面与答案 | 判官笔记（`claims`、`inspection_note`）、视觉台账的图说明、页卡 |
| 自绘图里的字、`aria-label` | plan 里的 `why`、`T1 判据` 这类内部字段 |
| 学习规格（请用户确认的那一份） | 核对结果里的枚举值（`无源断言`、`一致`……）、`slot-skip` 的成分名 |
| 考点图谱的 `topic`、`prerequisites`、`common_traps` | 给用户的汇报（用用户的语言） |

- 判官笔记必须是中文：视觉去重和引语核对都靠它和英文原文分得开。整条英文的说明，`page_audit_commit.py` 会退回。
- 英文页里不许有汉字，两种写法例外：西文引号里的逐字原句；半角括号里的原文名，如 `Kalman gain (卡尔曼增益)`。出处括号 `〔〕` 照用，里面写英文。
- 自己整篇写的单篇笔记，第一行写 `<!-- lang: en -->`，第二行才是 `# 标题`。分节写、用 `assemble_note.py` 合并的（含课程模式），节文件和页首文件里都不写，由脚本加。
- 单篇笔记要走逐页核对时，先建 `course.json` 写上 `"language": "en"`：没有它，判官笔记写成英文不会被退回。
- plan 的困难信号照旧写「T1 判据：」；写英文的话只认 `T1 reason:`、`Signal:`，要带冒号。
- 成品的文件名也用英文，别的文件里的命令示例照这张表换；过程文件（学习规格、台账、考点图谱、验证报告）不改名：验证报告改了名，总览页会说没找到。`course-bilingual-mode.md` 里查读者行的 `grep` 换成 `grep -h '^> Reader:' notes/*.md | sort -u`，照样要求恰好一行。一份成品只留一种名字，两种都在，脚本会停。

| 中文版 | 英文版 |
|---|---|
| `<name>_学习笔记.md`、`<name>_学习版.html` | `<name>_notes.md`、`<name>_study.html` |
| `<name>_备考版.md`、`<name>_备考版.html` | `<name>_exam_prep.md`、`<name>_exam_prep.html` |
| `<name>_学习理解版.md`、`<name>_学习理解版.html` | `<name>_mastery.md`、`<name>_mastery.html` |

## 2. 笔记骨架

```markdown
<!-- lang: en -->
# <Title>

> Source: <where it comes from, length>
> Genre: <lecture | conversation | demo | talk>
> Coverage: <full · or "first 1h30m of 2h10m; the rest is not covered"；幻灯片只写页数那一句，见下>
> Reader: <the confirmed reader line, word for word>
> Goal: <exam-prep edition (based on the 2021–2025 finals)；学习版可省>
> Overview: <one sentence>

## 🙋 Before you read
**You already know**: …
**Explained from scratch here**: …
**Easy to get wrong at first**: …

## 📌 Key Takeaways
- …

## Detailed Notes
### 1. <Section title> [<source id> p.8–10]
> **Key point**: <what this section establishes, at most 25 words>

…
You should now be able to: <calculate / derive / judge / choose / explain + object>

## 🔑 Glossary
- **<Term>**: <definition>

## 🧭 Summary

## 🧪 Self-check
<!-- q: tests:G1 -->
1. **<Question>**
   <details><summary>Answer</summary>
   <answer + one sentence of why>
   </details>
```

- 别的二级标题：`Learning path`、`Cheat sheet`、`Pitfalls`、`Exercises`、`Open questions`。
- 幻灯片的覆盖行只写 `Content pages N + dropped pages M = total pages P`，不再写 full；只做一部分时在句尾加 `; this page covers <哪一部分>`。
- 分节写时，`## Detailed Notes` 这一行放在第一个正文节之前那份文件的末尾（没有就放页首文件末尾）。漏了，要到 `verify_html.py` 才报「正文小节数 = 0」。
- `course.json` 的 `cn` 是大标题、`en` 是小字：英文课程两个都用英文，`cn` 填标题，`en` 填副标题或讲次范围。`short`、`competency`、`intro`、`footer` 也写英文。`competency` 前面的标签是 `Goal`，写成动词开头的短语：`Derive the update and compute α`。

## 3. 固定说法

| 中文版 | 英文版 |
|---|---|
| 一行要点 | `**Key point**:` |
| 你现在应该能： | `You should now be able to:` |
| 这一步课程材料未给出 | `The course material does not cover this point.` |
| 见「标题」一节 / 见「标题」一节的图 | `see the "Title" section` / `see the figure in the "Title" section` |
| 〔图源：…〕 | `〔Source: <source id> p.N〕` |
| 〔补充源：名字 p.N〕 | `〔Supplementary source: name p.N〕` |
| 编者按（这是编者的话，不是讲者的话） | `Editor's note (the editor's words, not the lecturer's)` |
| 补充：…（小节标题） | `Supplement: …` |
| ❌ 常见误解 → ✅ 正解（误解卡） | 分两行，各自带内容：`**❌ Common misconception:** the same α means the same filter.` 换行 `**✅ What is true:** the same α gives a different τ when Δt changes.`。不把误解写在 ✅ 后面 |
| 先想 30 秒：…（停想的折叠块） | `Pause and think for 30 seconds: …` |
| 假定你已经会 / 这里会从头讲 / 容易先入为主（读前须知） | `**You already know**` / `**Explained from scratch here**` / `**Easy to get wrong at first**` |
| 多数学习者在这里卡住（T2 节首的预告框） | `Most readers get stuck here the first time.` |
| 题型族索引 | `Question families` |
| 题组 N；沿用上面的设定 | `Question set N`; `Same setting as above` |
| 没考过 | `has never been tested` |

学习规格的句干：`The reader will understand:`、`The reader may wrongly believe:`、`Question group`。规格里「迁移目标、基线、读者画像」三节的标题写 `Transfer goals`、`Baseline`、`Reader profile`，过程记录写 `Review log`。

## 4. 必备成分的标记词（替换 `writer_spec_digest.md` G 节那张表的词，「谁要」一栏不变）

| 成分 | 正文里要出现的标记词（任一，不分大小写） |
|---|---|
| 例题 | worked example / work through |
| 真题型变体 | variant / exam-style variation |
| 常见错误 | common mistake / common error / lose marks |
| 停想 | pause and think / stop and think |
| 边界条件 | when it fails / fails when / holds only / valid only / breaks down / does not hold |
| 误解卡 | misconception / you might think / tempting to think |
| 日常义 | everyday meaning |
| 分步 | step 1 / step by step |
| 怎么想 | how to approach / how to think |
| 结果合理吗 | sanity check / does the result make sense |
| fading | your turn / fill in |

不许出现的词：
- 把卡住归因为读者笨（T2 节）：`is obviously`、`are obviously`、`it is obvious that`、`it is easy to see`、`just remember`。
- 内部术语：`closure source`、`load-bearing gap`、`terminal gap`、`source_core`、`editorial_bridge`、`blocked_gap`、`coverage baseline`。
- 本体断言：`the threshold concept of …`、`is a threshold concept`。
- 让读者去问 AI：`ask ChatGPT`、`paste it into Claude` 这类。

## 5. 术语、引号、句子

- 术语第一次出现时加粗并就地定义：`**Separation principle**: …`。不写「中文（English）」。源是中文时，第一次写成 `**Kalman gain** (卡尔曼增益)`，之后只写英文。
- 术语最长 60 个字符。先定义后使用照旧，查的时候不分大小写、按整词比。节标题也算出现：标题里不能加粗，术语在标题里先点名会被报，换个说法。
- **西文引号只有两种用法**：逐字原句；本页小节标题（写在 `see the "…" section` 里，转换器会把它变成链接）。转述、概括、强调都不加引号，可以用斜体。别的写法 `body_quote_check.py` 会报「找不到」。常见说法、错误说法也不加引号：写 `Common mistake: a long sampling time must blow up`。
- 按 ASD-STE100 写到约八成：一句只讲一件事；步骤句不超过 20 个词，描述句不超过 25 个词；用主动语态；同一个概念从头到尾用同一个词；段落不超过 6 句。拆句时不改因果，不丢 `only if`、`at most`、`at least` 这类限定词。
- 直接写英文。不先写中文再翻译。

## 6. 长度（英文一律数词，不数公式、注释和代码）

| 项 | 起点（估，还没有真实英文笔记标定过） |
|---|---|
| 单节 | 250–800 词；课程模式里主讲理解目标的节 400–1200 词 |
| 一行要点 | 25 词 |

源也是英文时，保留率按词算，低于 65% 只给警告；源是中文时不算保留率，漏没漏内容看忠实性核对。

## 7. 原卷或源材料是中文

- 逐题 JSON 照抄中文原卷，不翻。页面上的题干写成英文，意思和条件一个不少。
- 中文人名、书名、文件名第一次出现时放进半角括号：`the 2023 final (《信号与系统》期末卷)`。
- 考点图谱里会印上页面的字段（`topic`、`prerequisites`、`common_traps`）用英文。拿到的是中文图谱时，译好这几个字段，另存成项目根的 `<course>_考点图谱.json`，中文原件移到 `work/exam/`。

## 8. 核对和处置

`fix` 用英文写，`quote` 照抄原文，枚举值照提示词里的中文写。处置时不把中文固定句抄进正文，用第 3 节的英文说法。
