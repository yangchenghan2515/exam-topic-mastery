# Course mode：课程/系列 → 中文学习包

当输入是**一门课 / 一个讲座系列**、且每讲都有「**网页课件 + 视频（YouTube 等）**」时，用这一模式产出一整套中文学习包：每讲两份（MD 源 + 自包含 HTML 学习页）+ 一个课程总览 `index.html`。每讲只有视频、同样要学习包的系列也用这一模式，改动见下面「只有视频、没有网页课件」一节。用户选了英文输出（`course.json` 的 `language` 是 `en`）时照 [`english-output.md`](english-output.md) 写，本文件里的中文写法以它为准换掉。

与基础模式（音频→ASR→单篇笔记）的区别：
- **来源是「网页课件（骨架）+ 视频字幕（血肉）」**，不是纯录音转写。字幕优先用 yt-dlp 抓平台字幕（人工轨优先），无字幕才退回 whisper。
- **中文为主**：术语照 [`md-note-spec.md`](md-note-spec.md)「术语写法」，读者遇到英文术语能对上中文。
- **整套有结构**：上下讲导航、课程地图、学习路径卡、跨讲引用互链。

## 目录布局

```
<course>/                      # 课程根
├── course.json                # ← 课程清单 manifest（见下）
├── index.html                 # 课程总览（build_index.py 生成）
├── notes/                     # 成品
│   ├── <stem>_学习笔记.md      # MD 源
│   └── <stem>_学习版.html      # 自包含 HTML 学习页
└── raw/                       # 中间物（可留可删）
    ├── web/<LNN>-<slug>.md     # 网页课件转 MD（pandoc）
    ├── captions/<LNN>.clean.txt# 字幕清洗稿
    ├── drafts/<LNN>/           # 判断性 writer 逐节落盘；含 plan.json，每节一个文件即断点
    └── fragments/<LNN>/        # 每讲 HTML 片段：title.txt tbtitle.txt toc.html main.html
```

## 课程清单 manifest（`course.json`）

一个 JSON 描述整门课，驱动 `add_course_nav.py`（导航/交叉引用）与 `build_index.py`（总览页）。完整示例见 **`examples/demo-course.json`**。要点字段：

- `course`：`title` / `subtitle` / `eyebrow` / `intro` / `instructors` / `site` / `video_channel` / `path_note` / `footer`；`notes_dir`（默认 `notes`）；`index_href`（讲页回总览的相对链接，默认 `../index.html`）；`lecture_url_prefix`（官方各讲页 URL 前缀，用于把「见第 N 讲」从官网链改写成本地页）。
- `language`（可选）：输出语言，`"zh"` 或 `"en"`，没写就是中文；开工时问一次（`SKILL.md` 第 0 步）。`both` 的两份清单都写，值要相同。
- `groups`：课程地图分组，`[{name, sub, lectures:[num,…]}]`。
- `lectures`：每讲 `{num, stem, cn, en, date, slug, video_id, short, competency}`。`stem` 是相对 `notes_dir` 的文件主干（如 `L05-示例讲次`；嵌套目录可写 `S1/S1`），`short` 用于导航按钮，`competency` 是「学完能」一句话。嵌套路径时可额外给 `page` 一个稳定的标记身份（如 `S1`），供总览卡与讲页共用。可选 `md`：「源 .md」的相对路径（默认在 `notes_dir` 下）。
- `reader`（必填）：这门课已由用户最终确认的读者合同，**整门课一份**，来自 [`planning-spec.md`](planning-spec.md) 的 3A 与读者画像确认门。字段 `{line, known, unknown, gotchas, baseline_version, confirmed, confirmation_basis}`，其中 `confirmed` 必须为 `true`；`line` **逐字复制**进每讲页首的 `> 读者:` 行（不逐讲改写润色——没有脚本消费这个字段，一致性全靠逐字），后三个内容字段写进可选的 `## 🙋 读前须知` 节。兜底值也必须先回显并确认，不能靠缺字段静默生效。
- `objective_profile` / `profile_reason` / `exam_evidence`（可选）：这门课的**目标模式**，**整门课一份**，由 `scripts/resolve_objective.py` 解析后落盘。字段语义与锁定规则见 [`objective-profiles.md`](objective-profiles.md) §4——**恢复项目时以已锁定的值为准，不重复询问**；中途发现新增真题只报告、不自动覆盖已有产物。不写等同 `mastery`。

### 目标模式同样适用于课程模式

课程模式是**输入模式**，与 `mastery` / `exam` / `both` 正交：源角色分诊、权威覆盖集（`B = B_web ∪ B_captions`）、术语写法、导航与总览页全部照旧，目标模式只改**三处**——`exam` / `both` 在 3⓪ 之后插一段 Step 0E（一门课一份考点图谱）、3A 的目标从考点反推、3B 多一本考试覆盖台账。逐讲流水线（下面 1–9 步）**一步都不变**，只是第 4 步合成 MD 时多落一个 `exam:` 键、第 8 步自检多两个参数。

`both` 的多讲布局（避免两套产物互相覆盖）：

```
<course>/
├── course.json          # objective_profile: "mastery"，notes_dir: "notes"
├── course-备考.json      # objective_profile: "exam"，notes_dir: "notes-备考"，slug 换成 <slug>-exam，learning_records_file: "learning-records-备考.json"，index_href: "../index-备考.html"
├── notes/               # 学习理解版：<stem>_学习版.html
└── notes-备考/          # 备考版：<stem>_学习版.html
```

两个 manifest **共享** `lectures` 结构、原始材料（`raw/`）、源覆盖台账与视觉台账；各自跑 `add_course_nav.py` / `build_index.py`（脚本不用改，但 `course-备考.json` 要多写 `learning_records_file` 和 `index_href` 这两个字段；备考版要显式写输出路径：`build_index.py course-备考.json index-备考.html`（写成 `index.html` 会盖掉主版总览）；命名沿用 `_学习版.html`）。**`course.slug` 必须不同**——`data-project` 相同会让两套页面的「没搞懂 / 批注 / 荧光重点」标记数据串在一起。

> **禁止先做完 `notes/` 再对它摘要出 `notes-备考/`。** 两版从**同一份知识底稿**分别生成；二次摘要会把第一次删掉的内容再丢一层。

### 课程级 coordinator 存什么

**只存**：`course.json` · 学习规格 · 共用术语表 / 风格合同 · 各讲（各模块）的产物路径与验收状态 ·
一句话 gist · 跨讲依赖 · 验证摘要。**不读**：任一讲的完整 Markdown、原始 PDF、全部 page cards。

课程总览与导航由 `build_index.py` 从 manifest **确定性生成** —— 为了出一个 index 去通读各讲正文，
是最容易被忽略的一处上下文回流。用户要一份合并的大文件时，也**由脚本拼接磁盘文件**，
模型不得重新通读并输出各讲正文。长材料（讲义 / 课件 PDF 上量）的三级隔离见
[`pdf-ingestion.md`](pdf-ingestion.md)。

### 源角色：网页课件与字幕**都是**官方源

课程模式的两类源都出自本课官方站点/官方视频，所以**两者一起构成权威覆盖集**（`B = B_web ∪ B_captions`），不存在"谁是主源"的问题——网页课件出结构与成文表达，字幕出口头论证、现场演示与学生问答。逐讲开写前照 [`planning-spec.md`](planning-spec.md) 的 **3⓪** 落一张源角色表（哪份官方、什么形态、独有什么、锚点是什么）。

推论有两条：

- **`--transcript` 必须两份都给**（下面第 8 步）——中文源的课分母少一份，保留率虚高。
- **两类源的内容都是源核**。复习稿、AI 汇编等派生整理任何时候都不是权威证据，**引语要对回字幕原文**。

### 读者画像与课程设计在课程级确认一次

一门课**只过一次合并确认门**（3A 完成后、开写第一讲之前），不是每讲一次。该屏必须包含最终读者画像；即使画像来自弹窗、Prompt 或旧项目字段，也要在这里再次回显并等用户明确确认。过门内容见 `planning-spec.md`；`reader` 字段就是那次确认的落盘结果，此后各讲直接引用，不再逐讲追问。

## 流水线（每讲）

> **先决条件：3A→读者画像确认门→课程确认门已过**（两门可合并为课程级一次；照 [`planning-spec.md`](planning-spec.md)，产出 `<course>_学习规格.md`、已确认的 `reader` 落进 `course.json`）。**规格未锁定或 `reader.confirmed != true`，下面每一步都不开跑** —— Stage A 锁定前不产出任何目录或正文。
>
> 取数确定性 → 脚本；合成判断性 → 你（agent）。可断点续传：产物已存在就跳过。

1. **抓网页课件**：`curl -fsSL <讲页URL> -o raw/web/<LNN>-<slug>.html` → `pandoc -f html -t gfm --wrap=none -o raw/web/<LNN>-<slug>.md <...>.html`。
2. **抓字幕**：`python3 scripts/fetch_captions.py <video_id> raw/captions <LNN> [原声语言，缺省 en]`（非英文课程必须给第 4 个参数：脚本不探测主语言，按这里给的语言取字幕，yt-dlp 和 TikHub 两条路都是；人工轨优先；没有人工轨时先取原声识别轨 `<lang>-orig`，再退到其余自动轨；**内部强制 `--ignore-config`**，避开沙箱读浏览器 cookie 的坑）。无字幕（退出码 1）才用 `scripts/transcribe.py` 跑 whisper。YouTube 拦了本机（429、人机验证）时脚本不再试下一条轨，退出码 3，不要接着下音频（同样被拦）：加 `--tikhub` 重跑这一讲，改从 TikHub 取字幕，写 `<LNN>.<lang>-tikhub.srt`。每讲 1 次请求，约 0.008 美元（TikHub 文档价，没字幕也扣）；有作者字幕时给作者字幕，没有就给自动字幕，文件里分不出是哪种；它和 yt-dlp 的 `-orig` 轨不一定逐词相同（实测一条 96.6%，差在口头词；用户 2026-11-30 定：逐词一致率 90% 以上即可用，不必另核），同一讲只用一份字幕（脚本已有字幕就续传跳过，不会两份并存）。被拦后同一批剩下的讲次直接加 `--tikhub`，交付时报 TikHub 请求次数（stderr 每次打一行「1 paid request」）。加了 `--tikhub` 也先请求 YouTube 一次，被拦才走 TikHub。TikHub 也没有字幕的讲次仍退 3，等解封后重跑才转写。
3. **清洗字幕**：`python3 scripts/clean_srt.py raw/captions/<LNN>.en.srt raw/captions/<LNN>.clean.txt`（去时间轴/去相邻重复/合段）。用了原声识别轨时文件名是 `<LNN>.en-orig.srt`，以第 2 步打印的路径为准。
4. **合成 MD（判断性 · 你来做）**：以**网页课件标题为骨架**，把字幕里的现场演示/案例/学生问答/动机补进对应小节；术语照 [`md-note-spec.md`](md-note-spec.md)「术语写法」；命令/代码以课件校正；**照 `<course>_学习规格.md` 落对齐标注**（服务某目标的小节写 `<!-- unit: … goal:Gx -->`，自测节写 `<!-- q: tests:… -->`，见 spec-first 3C）。

   **不要在上下文中合成完整一讲后才第一次写盘。** 先把确定的节序写进
   `raw/drafts/<LNN>/plan.json`，然后一次只写一节到 `raw/drafts/<LNN>/<NN>-<section-id>.md`。
   plan 中的 section 路径相对该目录填写。下面是合并要用的最少字段；用 `writing_tasks.py` 派时，完整格式见计划任务书：

   ```json
   {"schema_version":1,"unit":"L05",
    "sections":[{"id":"front","file":"00-front.md","role":"preamble"},
                {"id":"s01","title":"第一节标题","file":"01-first.md"}]}
   ```

   - 一节写完整再存盘，一次写完；超过约 2 万字符的节分 2–3 次写：第一次带 `<!-- draft -->`，最后一次删掉；
   - 重派时跳过已存在、可读且不含 `TODO / TBD / FIXME / <!-- draft -->` 的节；有 draft 的，末尾有缺失清单就照清单改好整节再存，没有清单就接着写完；
   - 最终 section 文件是断点事实源，不另建 `checkpoint.md`；同一讲同一时刻只允许一个活跃 writer；
   - 禁止把多节正文塞进上下文或待执行脚本，或直接反复 append 成品 MD（恢复时会重复追加或留下半段成品）。

   全部节完成后确定性合并，不让模型重读并重新生成整讲：

   ```bash
   python3 scripts/assemble_note.py raw/drafts/<LNN>/plan.json -o notes/<stem>_学习笔记.md
   ```

   `assemble_note.py` 会拒绝缺节、重复节、空节和仍含 draft 标记的文件，合并时原样搬运、不改写一个字。课程计划的节没有 tier 字段，它的 slot_check 必备成分闸在这里不跑（打印一行「slot_check 未跑」），那是 3C 写作计划的闸。（用 `writing_tasks.py` 派的，`settle` 仍对每节查可见文本与 converter，见本节末段。）
5. **生成 HTML 片段（确定性 · 脚本)**：
   ```bash
   python3 scripts/md_to_fragments.py notes/<stem>_学习笔记.md raw/fragments/<LNN>
   ```
   它按 [`md-note-spec.md`](md-note-spec.md) 的体例把 MD 机械转换成 `title.txt` / `tbtitle.txt` / `toc.html` / `main.html`（`.sec-head` + `.ts` 时间戳 + `.sec-gist` 一行要点、代码块、表格、附录小节的 emoji 徽标、自测 `.qn` —— 全部自动）。

   > **不要手写这 4 个片段。** 手写就会顺手再总结一遍。走脚本，`MD→HTML 保真度` 直接是 ~100%。
   >
   > **推论：质量全在第 4 步的 MD 上。** 切分、数量、`一行要点`、时间戳、覆盖诚实性都在写 MD 时定死（照 [`granularity-spec.md`](granularity-spec.md)，体裁多为 `lecture`，含现场演示的段落用 `demo` 单位组织）。**图也要写进 MD**——概念图直接嵌 `<figure class="diagram"><svg …>`，脚本原样透传（SVG 内**不要用 `<![CDATA[…]]>`**，HTML 内联 SVG 不可靠，`<` `>` 直接写实体）；网页课件上的**承重原图**（数据图、几何图、截图证据）走 [`md-note-spec.md`](md-note-spec.md)「视觉合同」的两行写法，并落一份 `<stem>_视觉台账.json`。**MD 里没有，HTML 里就不会有。**
6. **构建页**：`python3 scripts/build_html.py raw/fragments/<LNN> notes/<stem>_学习版.html`（把片段拼进 `templates/base.html`，去模板注释；样式都在模板里）。
7. **增强**：`python3 scripts/add_course_nav.py notes/<stem>_学习版.html course.json`（加上下讲+总览导航、左右固定循环箭头、代码一键复制、把跨讲官网链改写成本地页；**并自动填 `<body data-project data-page>` 与常驻「← 总览」的 href**——标记层靠这两个属性存数据，别手写）。若历史页面的 `data-page` 曾改名，在该 lecture 加 `page_restore_aliases: ["旧页键"]`；用户重新连接记录 JSON 时会按已保存的荧光原文安全合并旧键，不会覆盖新键标记。
   > `data-project` 取 `course.slug`（没有就退到 `course.title`），必须与总览页一致，否则总览读不到各讲的标记。建议在 `course.json` 里显式写 `"slug"`。
8. **自检**：
   ```bash
   python3 scripts/verify_html.py notes/<stem>_学习版.html --minutes <本讲时长> \
     --transcript raw/captions/<LNN>.clean.txt \
     --transcript raw/web/<LNN>-<slug>.md \
     --visual-manifest notes/<stem>_视觉台账.json \
     --spec-level 1 --json-report notes/<stem>_验证报告.json
   # 备考版这一档再加两个参数(其余完全一样):
   #   --objective exam --exam-map <course>_考点图谱.json
   ```
   > 课程级的考点图谱逐讲跑时，用 `targets[].assigned_pages` 指派本讲负责哪些考点（值对 `<body data-page>`，即 `stem`）。**要么全部 target 都写 `assigned_pages`，要么全都不写**——一半写一半不写，没写的那些没有任何一讲认领，课程级覆盖就是虚的（verify 判硬失败）。
   → TOC 全命中、外部依赖=0、零小节/重复 id/中文源保留率低于严重线（硬失败必修）；小节数 / 单节体量 / 自测数 / gist 齐全按 [`granularity-spec.md`](granularity-spec.md) 断言（警告，能说清理由可放行）。**新材料一律带 `--spec-level 1`**——目标↔题对齐、术语拓扑序、题面 lint 都只在这一档跑；只有重跑旧产物才降回 0。逐讲跑对齐时「某目标本讲无题」若由别的讲覆盖，属合法放行理由。

   > **课程模式必须给两个 `--transcript`**：本模式的笔记同时合成了**字幕 + 网页课件**。中文源只给字幕会让分母偏小、保留率虚高，65% 的闸门就失去参照；英文源不查保留率，脚本只用这两份判语种。口径细节见 `granularity-spec.md` §3.5。

9. **忠实性核对（必做）**：
   ```bash
   python3 scripts/review_tasks.py note --md notes/<stem>_学习笔记.md \
     --source raw/captions/<LNN>.en.srt --source raw/web/<LNN>-<slug>.md
   python3 scripts/review_tasks.py settle --md notes/<stem>_学习笔记.md "<任务名>"
   ```
   第一条打印一行 `TASK`，照它派一个子代理（派法见 `SKILL.md` 第 5 步「派发循环」；Claude Code 里派 `note-checker`，见 [`models.md`](models.md)「专用代理」）。子代理交回后跑第二条验收，再重跑第一条，它逐条打印编出来的、走样的和漏掉的内容。子代理没参与写作，从头到尾对照整讲笔记和原文。一批几讲可以一起派，它们共用一份台账。`--source` 照本讲实际用到的源给全，补充源和真题文字也要给（Opus：用户 2026-12-24 定）。你直接改 MD，再重跑第 5–8 步。第 8 步的报告 `status` 是 `passed`，这一讲才算完成。细则见 [`critic-protocol.md`](critic-protocol.md)「整篇核对」。

**课程总览**：每完成一讲都运行 `python3 scripts/build_index.py course.json index.html`，不要等到全课结束。该命令会重建 Index，并在所有**已存在**的讲页间同步导航：只有一讲时保留总览入口、不显示无意义的左右箭头；第二讲完成后两页互跳；后续每讲完成后，旧页与新页都会按 manifest 顺序重写为最新的循环前后导航。尚未生成的讲仍保留在 Index 卡片中并标为“未生成”。总览页与讲页**同一套墨绿视觉**——调色板在构建时从 `templates/base.html` 切出注入。总览页不放标注按钮，而是读各讲写进 localStorage 的同一份数据，在每张卡片上显示 `🔴 N 处没搞懂` / `✎ N 条批注` / `🖍 N 处重点`，页首给全课总计并可一键清除。

> 9 讲这种规模，第 4 步（合成）最重。计划和写作都走 `writing_tasks.py`，任务书由 `course_jobs.py` 生成。`emit` 打印 `TASK` 行，你派子代理做，再点名 `settle`；派法和要注意的四处见 `SKILL.md` 第 3 步「3C 派写作 worker」一段：
>
> 1. **本讲计划**（Opus，只写 `plan.json` 和选好的图，不写别的说明）：
>    ```bash
>    python3 scripts/course_jobs.py plan --project <课程根> --unit L05 --spec <课程规格.md> \
>      --source raw/captions/L05.en.srt [--source raw/web/L05-x.md] [--extra <补充源>] [--frames raw/frames/L05]
>    python3 scripts/writing_tasks.py emit --project <课程根> --jobs work/jobs/L05-plan.md --model opus --no-slot-check \
>      --receipt work/jobs/receipt_plan.json
>    python3 scripts/writing_tasks.py settle --project <课程根> --receipt work/jobs/receipt_plan.json work/jobs/L05-plan.md
>    ```
>    第一条把字幕并成带时间的 `.timed.txt`，从学习规格切出本讲的段，写好计划任务书；第一次跑还会建 `work/course-rules.md`（全课通用规则），照这门课改一遍再派。规格里的全课写法规则也搬进去。字幕文件名以源编号开头（如 `V024.en.srt`），规格里点名这个编号的行也会进摘录。脚本会列出一行都没进摘录的段，看一眼有没有本讲要用的。抽帧要先做好（文件名写取帧时间，如 `t000345.jpg`；有拼图 `sheet_*.jpg` 和 `index.tsv` 就先看它们；写作者不抽帧）。没有画面就不给 `--frames`。几讲的计划可以一起派。计划任务没有 `outputs` 声明，回报是唯一的凭据：没写回报的不收，写了就记 ok，所以要读一眼回报。
>    计划的格式照任务书；三个必填字段 `mechanism`、`terms`、`apply` 的写法只在 [`templates/plan_fields.md`](../templates/plan_fields.md) 定义，两种模式共用。备考版把考点和真题原文做成一份文字，用 `--extra` 给；读图真题连原卷的图一起放进课程根，在这份文字里写明图的路径；拿不到图的，正文改成不看图也读得懂的文字。
> 2. **写作任务书**：`python3 scripts/course_jobs.py write --project <课程根> --unit L05`。它先核 `plan.json`（每个理解目标都有一节主讲、三个字段填全、图都在），不合格逐条打印、rc=1，把缺的补进 `plan.json` 再跑；合格就切成 2 份 `work/jobs/L05-1.md`、`L05-2.md`。不手写任务书，也不把要点改写成散文。重跑会重写任务书，所以要改内容就改 `plan.json` 或 `work/course-rules.md`，疑难讲加 `--effort xhigh`。`both` 的备考版两条命令都加 `--manifest course-备考.json`，草稿、任务书和图的名字带后缀 `-exam`（`raw/drafts/L05-exam/`），不盖掉学习版。
> 3. **跑写作**：按批、按轮派。一批 2–3 讲；每轮每讲只放一份任务书：先 `python3 scripts/writing_tasks.py emit --project <课程根> --jobs work/jobs/L01-1.md work/jobs/L02-1.md …` 派本批各讲的第 1 份，第 1 份 ok 的讲再进第 2 轮。这样不同讲并行，同一讲同一时刻只有一个 writer，后面的节能读到前面已写好的节。某讲 GIVEUP 时单独排障，改好 `plan.json` 或规则、重新 `write` 再补跑，不挡别的讲；`write` 出来的任务书和原来一字不差时，给没过的那份加 `--reissue <它的任务名>` 才会再派；只点没过的，点到已经验收的任务，`emit` 会报错停下。
>    - 任务书要写作者读的项目外材料（库源码、外部讲义），在任务书里写绝对路径。对这些目录只读，只靠提示词约束。
>    - `settle` 对每节跑 slot_check。课程 plan 的节没有 tier 和 unit_type，所以只拦内部术语外泄、converter 停机或渲染残留，不查节 id 外泄、标题源锚和视觉台账；页码上界要在 `raw/<LNN>_source_set.json` 存在时才查，课程项目一般没有这个文件。课程讲次的实际验收门是第 8 步 `verify_html.py`。
>    - 课程 plan 没有 tier，`writing_tasks.py` 把正文节（没有 `role` 的节）按 T0/T1 定 `medium`；同一份任务书里带 `role` 的辅助节不参与定档，整份只有辅助节时不传 effort；疑难讲用 `course_jobs.py write --effort xhigh`。
>    - 撞到订阅额度时，写作子代理会停在半路。额度恢复后，先确认它们已经停了，再用 `emit --reissue <任务名>…` 重派；已写完的节，写作者会跳过。
> 4. **出页**：一讲的节都 ok 后，跑第 4 步的 `assemble_note.py` 与第 5–9 步的脚本，最后 `build_index.py`。这些脚本由你跑。漏内容由第 9 步的整篇核对查，不另做要点对照表。一批讲出完页，停下来按 `SKILL.md`「批量与并行」建议交接一次（用户回「接着做」就在本会话继续下一批）。
>
> 派计划和写作子代理时，Claude Code 里派 `note-writer`（见 [`models.md`](models.md)「专用代理」），`model` 照 `TASK` 写（写作默认 Sonnet，用户 2026-11-16 定），同一讲同一时刻只派一个。

## 只有视频、没有网页课件（字幕 + 画面）

有的系列每讲只有视频（公开课录像、会议教程）。这时照下面几条改流水线，其余不变。

- **源**：权威覆盖集只有字幕（`B = B_captions`）。画面按 [`video-figures-and-handout.md`](video-figures-and-handout.md) 选帧。跳过第 1 步；第 8 步的 `--transcript` 只给一份。
- **骨架**：没有课件标题可用。小节按讲者的论证结构分，不照搬视频的章节表。
- **漏内容怎么查**：英文视频不查保留率（[`granularity-spec.md`](granularity-spec.md) §3.5），漏掉的内容靠下面三件事：
  1. 开写前，本讲计划给每节列出带时间的内容要点，任务书要求每条都写进正文。
  2. 正文里的西文引号引语都要在本讲 `.srt` 里逐字找到（内容政策第 6 条）；引语里用［］改正识别错的词是允许的。本 skill 还没有现成脚本，项目里写一个十几行的核对脚本。
  3. 流水线第 9 步的整篇核对照做，`--source` 只给字幕。它同时查走样的、编出来的和漏了会误导读者的内容；旁支细节漏了不报。
- **覆盖集之外的资料融进讲次**（官方文档、库的源码、别人的入门文章）：放在标题以「补充」开头的单独小节，不和讲者内容混在一节。标题照正文小节写，带编号，行尾写出处：`### 9. 补充：<库名> 里的 <功能> [<库名> 官方文档]`。第 9 步核对时，这份资料也要用 `--source` 给，否则整节会被报成无源断言。不带编号的 `### 补充：…` 不会成为独立小节，内容会并进上一节，脚本不报错。补充小节不来自视频，它带来的小节数警告和单节体量警告可以放行，理由照实写。
- **不替讲者说话**：编者的评论（例如这一讲和读者自己项目的关系）放进标明「编者按」的框（`> [!INFO] 编者按（这是编者的话，不是讲者的话）`）。要纠正一个说法时，给 writer 列出字幕能立住的几点，各带时间；不写「讲者没说过 X」这类否定句，writer 会把否定句写成讲者的新主张。
- **字幕轨**：多语言配音的视频上，裸 `<lang>` 自动轨是机器改写版，引语对不回原声。`fetch_captions.py` 先单独取原声识别轨 `<lang>-orig`；自己用 yt-dlp 抓时也按这个顺序。

## 术语写法

照 [`md-note-spec.md`](md-note-spec.md)「术语写法」：正文以中文为主，术语写成「中文（English）」。

## 学习路径卡（每讲顶部）

在 MD 里写 `## 🧭 学习路径` 一节，含四块内容：
**🎯 学完能**（4 条目标）、**⏱ 建议用时**、**🧗 前置**（链到前置讲的本地页）、**🔑 先看这 3 个核心概念**（锚点链到本讲对应小节）。converter（`md_to_fragments.py`）生成卡片和目录条目，不手写 HTML。样式 `.learnpath` 在 `templates/base.html` 里。

## 每讲 HTML 结构（沿用 base.html 的 class）

学习路径卡(`#path`) → 核心要点(`#core` `.callout.core`) → 控制栏 → 正文小节(`#sN` `details.sec` + chevron SVG) → 速查(`#cheatsheet`)/易错(`#pitfalls`)/练习(`#exercises`) → 关键概念(`#glossary`，由脚本从 MD 的 `- **术语**:释义` 列表生成) → 总结(`#summary`) → 自测(`#quiz`，题数照 [`granularity-spec.md`](granularity-spec.md) §6：4–10 且每条核心要点至少 1 题) → `footer.note`。概念图照 granularity §6（**0–4 张，0 张合法**——有真结构才画，颜色用 CSS 变量）。

## 架构（样式/脚本各在哪）

- **`templates/base.html`**：通用骨架 + **全部 CSS**（基础版式 + 代码块 / 学习路径卡 / 上下讲导航 / 代码复制的样式都在此，**单一来源**）+ 基础交互 JS（目录/scroll-spy/折叠/进度条）。
- **`scripts/build_html.py`**：**纯拼装**——把片段拼进模板、替换标题/TOC、去模板注释（不注入 CSS）。
- **`scripts/add_course_nav.py`**：注入**交互层 HTML/JS**——上下讲导航、左右固定循环箭头、代码复制、跨讲本地化（部分依赖 manifest，故在构建后这一层加；幂等判据 = enhancer 打在 `<body>` 上的专属属性 `data-mtsn-enhanced`——**不要**用 `lecnav`（已进 base.html 的 CSS）或正文里可能同名的 id（会撞掉判据、导致整套增强被跳过）当判据）。
- 三者输出始终**零外部资源加载**（可离线）。

## 完成前自检

- 每讲 `verify_html.py --minutes <时长> --transcript …×2 --spec-level 1` 的 `status` 是 `passed`，即无硬失败、忠实性查够（TOC 全命中、外部依赖=0、无重复 id、中文源保留率过线、目标↔题对齐可评估），颗粒度警告都能说清理由。
- 读者行全课一致：`grep -h '^> 读者[:：]' notes/*.md | sort -u` 应恰好输出**一行**（防各讲各自改写漂移；某讲整行缺失由 verify 的读者声明警告兜底——两条合起来才闭合）。
- 每讲点「全部收起」通读一遍：这份摘要视图自己读得通（gist 是结论，不是标题的改写）。
- 离线：`grep -nE 'src="https?:|@import|url\(https?:' *.html` 应为空（SVG `xmlns` 不算）。
- 导航互链、总览页卡片与课程地图可跳转。
