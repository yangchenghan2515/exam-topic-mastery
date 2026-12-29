---
name: exam-topic-mastery
description: >-
  把讲座、课程、播客、访谈的音视频或逐字稿,以及课件、讲义 PDF,整理成完整的 Markdown 学习笔记和可离线打开的 HTML 学习页,中文或英文都能出。学习笔记和备考笔记都做(标考点、按历年题安排重点);一门课或系列讲座另出课程总览页。
  Use for "整理成学习笔记/文字版/文稿"、"音频转文字并做笔记"、"视频/播客整理"、"批量录音整理"、"课程/系列笔记"、"PPT/PDF/讲义/课件整理"、"备考/应试/期末/考点/真题/历年题"、"lecture/podcast/video to notes"、"transcribe and summarize"、"lecture series to study notes"、"slides to study notes"、"exam prep notes"、"past paper analysis"。
  不用于考前几天的冲刺页或速查表(last-minute-exam-prep),也不用于只要清洗后的逐字稿。
metadata:
  author: yangchenghan2515
  source: "https://github.com/yangchenghan2515/exam-topic-mastery"
  license: Apache-2.0
  version: 0.49.0
  risk: medium
allowed-tools: Read, Edit(./**)
---

# Media → Study Notes

> 本文件只写当前怎么做。许可证是 Apache-2.0,见 `LICENSE` 和 `NOTICE`;`NAMES.md` 是文件名的新旧对照。

两层产物:Markdown 学习笔记(`*_学习笔记.md`,可编辑的"源")→ 学习优化 HTML(`*_学习版.html`,自包含离线学习页:浮动目录、可折叠小节、概念图、章末自测、「没搞懂 / 批注 / 四色荧光」标记层;交互语义只在 `references/html-learning-spec.md` 定义)。

分工:转写是确定性的 → 脚本;"清洗成笔记 / 做成学习页"是判断性的 → 由你(执行这个 skill 的 agent)照 `references/` 里的规格做。本 skill 不直连任何 LLM API;除了跨厂商冷读(`review_tasks.py xcold`),脚本也不启动模型会话:逐页核对的 `scripts/page_audit_batch.py`、写作的 `scripts/writing_tasks.py` 和第 5 步的 critic 脚本只生成任务、验收结果,任务由你派子代理做。其余步骤在任何 agent 里都能跑。读任何产物 JSON 或填源角色表之前先读 `references/artifact-conventions.md`(裸名键是计数、骨架卡存在 ≠ 做过、`role` 只是标签 `required` 才是开关;例外:slot_check 的页码上界只取 `role=source-core` 的 PDF)。

## 输入

接受其一:
- 本地媒体文件(音频或视频,脚本自动识别;视频自动取音轨,无音轨明确报错)。
- 媒体 URL 清单 → 先用 `scripts/fetch_media.py` 下载。
- 已有逐字稿(`txt/srt/json`)→ 直接从第 3 步开始。
- 成文材料(课件 / 讲义 PDF,无录音或录音只作补充)→ 跳过转写,从第 3 步开始,改照 [`references/slides-mode.md`](references/slides-mode.md)。动笔前先做第 0 步「源材料分诊」(规格见 [`references/planning-spec.md`](references/planning-spec.md) ⓪,产出源角色表)。角色不由文件类型定死,由三件事共同定:是不是本课官方材料、信息形态(成文推导 / 幻灯片视觉 / 口头论证 / 派生整理)、这门课实际拥有的材料组合。

权威覆盖集(台账与锚点对它记):只有课件 → 课件;只有官方讲义 → 讲义;官方讲义与官方课件同时在场时不许二选一——覆盖基准是两者的并集(讲义 ∪ 课件):讲义出成文骨架、定义、推导与正式结论,课件出视觉证据与讲义没有的正式增量。转录稿补口头论证与原话,不定义课程的成文覆盖范围;复习稿、review-closed 这类派生产物只能当闭包缓存,引入的内容必须回溯到原始讲义 / 课件 / 转录稿;外校讲义、教材、学生笔记同理,只作外部闭包源,不改变本课覆盖范围。无源可闭合的缺口必须标注,禁止编造。分诊细则与冲突裁决见 `planning-spec.md` ⓪ 与 `objective-profiles.md` §6。

闸门方向由覆盖基准的形态定——逐字稿基准 → AV 规格(防删),压缩成文基准 → slides 规格(防编)。别把 AV 规格照搬到成文材料:逐字稿冗余但完整,成文材料已压缩但不完整,照搬会逼出编造。「网页课件 + 视频字幕出课程学习包」走课程模式(见下)。多个文件即批量:逐个走完整条流水线,产物落在同一输出目录。

## 目标模式(与输入模式正交)

| 目标模式 | 完成标准 |
|---|---|
| `mastery` 学习理解版(默认) | 对本课**权威覆盖集**形成全面、自包含的理解 |
| `exam` 应试备考版 | 读者能在**考试条件下**独立做对历年题型及其合理变体 |
| `both` | 同一份知识底稿,出两个同源兄弟版本 |

Exam 不是 Mastery 的摘要:它继承 Mastery 的全部质量底线,只改深度分配;覆盖完整性与正文深度分开判断——精确定义见 [`references/objective-profiles.md`](references/objective-profiles.md) §2.2,3B 落地规则见 `planning-spec.md`「3B:反推目录」。

选哪个不靠猜,跑解析器(规则唯一定义位是 `objective-profiles.md` §5,别在这里凭印象复述):

```bash
python3 scripts/resolve_objective.py --dir <材料目录> \
  --intent auto|mastery|exam|both|dont-ask [--config course.json] [--course-code <课号>]
```

它按内容信号判真题,信号不全的进 `candidates`、读不出文本的进 `unreadable`,两者都要在确认里说出来,不许静默当成"没有真题"。目标模式不新增每讲弹窗:用户目标明确就不另问;不明确且检测到可追溯真题时,把一行"目标模式:建议备考版,理由:…"并进课程级确认门问一次;用户说"别问我"走确定性兜底。模式一旦解析就落成确定值写进 `course.json` / 学习规格,生成中途不因新发现一个文件而静默切换;恢复项目以已锁定值为准,新增真题只报告。

## 一次性准备

```bash
python3 scripts/bootstrap.py                  # 建本地 .venv 并装 faster-whisper(CPU)
python3 scripts/bootstrap.py --pdf-semantic   # 另装 PDF→Markdown/JSON 后端(PyMuPDF4LLM)
```

排错见 `references/setup.md`;子代理用量、等待方式与 JSONL usage 去重口径见 `references/claude-code-cost-notes.md`。

## 工作流

对每个输入按顺序执行;可断点续传——目标产物已存在就跳过那一步。

### 0. 开工先定模型和语言(新项目第一步,在材料分诊之前)

`course.json` 里已有 `cross_vendor` 的不重问,只比一次:主会话和 `vendor` 是同一家,这一轮不跑跨厂商冷读,告诉用户换一家。单篇笔记和课程双语模式没有跨厂商冷读,只说第 1、3 条。其余一次问完:

> 1. 现在的主会话是〈哪一家的哪个模型〉。规划和核对用强档,写作用快档(见 `references/models.md`)。要换现在换。
> 2. 重点节要不要再请另一家的模型读一遍?同一家的模型容易漏同样的错。以前请 Codex 读,标出的要紧卡点比同家的多得多;Gemini 没有对照数据。代价:这些节的正文会发给那一家,里面有照老师课件写的内容,真名和邮箱换不掉;要有那一家的账号,多花额度。课件要保密的,建议不开。
>    A 不开;B 用 Gemini(自带脚本);C 用别的,请说哪一家、哪个型号。要和主会话不同家。
> 3. 学习文件用哪种语言？中文 / English。只问一次，之后正文、题目、页面按钮都用它。

语言写进 `course.json` 顶层的 `language`(`"zh"` 或 `"en"`,`both` 的两份清单都写);单篇笔记没有清单,英文的在 Markdown 第一行写 `<!-- lang: en -->`。用户的话里已经说了语言,就不问。已经有笔记或页面产物、清单里没有 `language` 的是旧项目:按中文,不问;只有清单、还没有产物的照问。用户说「别问我」时,用他说话的语言。选了英文,写学习规格、计划和正文之前先读 [`english-output.md`](references/english-output.md),它和别的规则冲突时以它为准,成品文件名也照它。

第 2 条的回答写进 `course.json` 的 `cross_vendor`,`basis` 记用户原话和日期;没有明确同意就写 `none`。选 B 或 C 的,照 [`cross-vendor.md`](references/cross-vendor.md) 核过调用脚本再填 `caller_sha256`,`allow_cloud_mineru` 也一起写。

### 1.(可选)获取媒体

```bash
python3 scripts/fetch_media.py <urls.txt> --out-dir <work>/media
```

### 2. 转写(确定性 · 脚本)

```bash
.venv/bin/python scripts/transcribe.py <audio_or_video> \
  --model small --language <zh|en|auto> \
  --model-dir <work>/models --out-prefix <work>/out/<name>
```

产出 `<name>.json / .srt / .txt`;模型选择见 `references/setup.md`。🚦 质检关:脚本打印 `[quality] verdict=low` 时先别继续整理笔记——把指标告诉用户,建议换 `--model medium` / 明确 `--language` / 检查音频,得到确认后再继续。

视频画面含有承重的图表、公式、代码或演示时，写作前按 [`references/video-figures-and-handout.md`](references/video-figures-and-handout.md) 选帧并保留时间来源；仅音频 / 逐字稿不触发抽帧。用户明确要 PDF / 可打印讲义时，同文件给出按需交付规则，默认仍为 MD + HTML。

### 3. 逐字稿 / 成文材料 → Markdown 学习笔记(判断性 · 你来做)

> 🎞 输入是幻灯片 PDF 就改读 `references/slides-mode.md`,本节其余条款按那份的「继承 / 替换 / 废除」表取舍。最要紧的是别把 400 字下界与保留率地板套上去——那是按逐字稿标的,对讲义方向相反,会逼出编造。

#### 🧱 长材料触发条件(成文 PDF 不论长短都走下面的摄取链;任一成立再分块、用多个子代理)

- 单份 PDF > 25 页 · 抽取文本 > ~10,000 词 · 图密页比例较高
- 同一模块同时有官方课件与官方讲义 · 预估单次源输入 > 可用上下文的 20–25%

短 PDF 也要摄取:漏页和漏图只有这条链查得出。

先裁到本模块范围,再谈分块:源 PDF 覆盖范围 ≠ 本模块范围时(整本成书讲义、多讲合订本),`.venv/bin/python scripts/slice_by_toc.py <book> --list` 看书签、`--title <章名> -o sources/<切片>.pdf` 裁片(`-o` 必填,无默认),拿切片去锁源;每讲一份独立 PDF 时这一步是空操作。这不是省 token 的优化——页覆盖合同要求每页都被裁决过并与 `pdfinfo` 真页数对账,整本进管线就是全书每页都得出裁决。

默认路径 = postwrite v2([`references/page-audit.md`](references/page-audit.md):确定性证据包 → 每批一个全新 judge 子代理、一次事务 → 本地原子提交;循环由精简 runner 跑,编排侧每源只派一次)。

跑这条链之前先读 [`references/commands.md`](references/commands.md)(①–⑤ 的全部命令、参数注释和单窗手工等价命令);下面每段只留一行和入口命令。

```bash
# ① 锁源 + 摄取(共用前段):lock_source_set.py → route_parser.py(全课一次)→ prepare_slides.py(--source-set 与 --semantic-policy / --visual-policy / --keyword-policy / --formula-review-policy 锁摄取合同;新项目 --keyword-policy none)→ verify_source_manifest.py --formula-ledger
python3 scripts/lock_source_set.py <unit>_source_roles.json -o <unit>_source_set.json
# ② 路由:rc=0 走 postwrite;rc=3 = 整窗没有文字,写作时直接看页图(页卡手写,做法见输出);rc=2 = 页号不在 manifest 或摄取合同不合法,派发前就拦住
#    注:判据是 rc,不是打印字样;rc=0 后走下面的 v2 三步。
python3 scripts/audit_to_pagecards.py --ingest <work>/ingest/<source-id> --pages <start>-<end> --route
# ②bis 前置体检:v2 要求本源每页都有 detail 整页图、每条裁剪义务都有 crop 文件
python3 scripts/page_audit_batch.py preflight --project <项目根> --ingest work/ingest/<source-id>   # rc=2 时打印补渲页号与命令
# ③ 批循环:每源派一个 runner(派发件照抄 templates/page_audit_runner_brief.md 填空;并发见「批量与并行」;平台不许子代理再往下派时,主会话照派发件自己跑,一次一个源);先逐窗 plan 切批,续跑时已提交的页自动跳过;prepare 过输入闸(semantic-first,仅缺失/解析异常页补 raw,超限 PACKET-BLOCKED_OVERSIZE)
python3 scripts/page_audit_batch.py plan --project <项目根> --ingest work/ingest/<source-id> --pages <S>-<E> --run <work>/pw2/<source-id>
#    有讲义基线的单元,派发件的 BASELINE_ARGS 填 --baseline work/<unit>_讲义覆盖摘要.md --baseline-cards "work/ingest/<unit>-[ne]*/page-cards/p*.json"
# ④ 收口(编排侧):整源一条命令 = 每窗 merge → 桥 → 源级 verify;闸一个不少,不做 git
python3 scripts/close_postwrite_window.py --ingest <work>/ingest/<source-id> --arm-root <work>/postwrite/<source-id> \
  [--keyword-receipt <ingest>/keyword_receipt.json] [--paired-notes] --verify --emit-visual <unit>_视觉台账.json
# ⑤ 写作前验收 + 写作链(共用后段):verify_source_manifest.py --stage writing → stage_figures.py → check_plan_coverage.py → assemble_note.py(合并前逐节过 slot_check,没过不合并;合并后自动跑一次 body_quote_check.py 核英文引语)
python3 scripts/verify_source_manifest.py <各源 source_manifest.json…> \
  --unit <unit> --stage writing --source-set <unit>_source_set.json \
  [--keyword-receipt <每份收据>…] --expect <每份原始 PDF>… \
  --emit <unit>_源摄取台账.json --emit-evidence <unit>_证据索引.json \
  --emit-visual <unit>_视觉台账.json --emit-report <unit>_源摄取覆盖报告.md
```

桥的三条规则:judge 不写 page cards,PASS 后由桥把审计包确定性翻译成页卡,下游一行不改;桥不放宽任何闸——证据缺失停在桥这一步(`BRIDGE-STOP`,不写卡),被下游闸拒原样打印 `REJECT`,且绝不替判出页级 `dropped` 裁决(judge 声明的图级 `visual=dropped` 原样抄进 `figures[].action`,不是同一个词义);`figure-crop-trigger` 源可服务。换证条件全集由 `audit_to_pagecards.py` 与 `verify_source_manifest.py` 的 postwrite 分支执行,不在这里背。manifest 锁 `paired_notes` 时 ④ 带 `--paired-notes`;旧项目锁了词表时,④⑤ 带 `--keyword-receipt`。

页卡字段、摄取合同、公式台账、写作合并与恢复语义,查 [`references/pdf-ingestion.md`](references/pdf-ingestion.md) 的对应节。`--route` 返回 rc=3 的页窗不进 postwrite:写作时直接看页图,页卡逐页看图手写(字段表在该文件「Page card」)、标明没有文字,用 `commit_page_card.py` 提交;缺一页,源级 verify 就不过。

四条底线:
1. 一次模型调用不处理完整长单元;主 agent 不读取完整 PDF,课程 coordinator 不读取完整模块正文。 worker 用干净上下文,完整产物写文件,消息只回路径与统计。
2. 先锁源集合与文档级主读取器、再读。逐源判断交给 `route_parser.py`(全课一次,读文字层与字体表,本地零费用;默认允许把判成 MinerU 的源上传 mineru.net(用户 2026-11-02 定),材料不允许外传时加 `--no-cloud`,这些源退回本地并在收据标 `cloud_blocked`;必读源的文字层坏了、又不许上传,它就停机,照它给的三条出路办;它打印 `⚠ MINERU-TOKEN`、或云端解析失败推荐本机版 MinerU 时,先告诉用户,等他选,不替他选;用户点名走本机版的源,在源角色表里写 `"parser": "mineru-local"` 再重锁,只读本机导入的结果,不上传,见 `references/setup.md`「本机版 MinerU」),`prepare_slides.py --route` 照收据执行。`--semantic-parser` 的默认值不变(`auto` = pymupdf4llm),路由规则即:纯文字源 → `primary_reader=pymupdf4llm`;公式密集 / 表格多 → 首选 `--semantic-parser mineru`(闸组 + Gate C 强制在场);图多 → 另加 `--visual-policy figure-crop-trigger`。已摄取的源不换解析器。合同由 `lock_source_set.py` / `prepare_slides.py` 锁进 manifest,`verify_source_manifest.py` 对账;选型依据见 `references/pdf-parser-evaluation.md` 与 `slides-mode.md`。
3. 产物文件就是断点。writer 一节写完整再一次写盘;超过约 2 万字符的节分 2–3 次写(单次输出有上限),第一次带 `<!-- draft -->`,最后一次删掉。section 文件 / page card 不另配 Markdown checkpoint 双份记账;子代理看不到本条,派发说明里写明「不另写 .claude/checkpoints;自写脚本与中间文件放项目 `tmp/<任务名>/<单元>/`,不放会话 scratchpad」(并行代理共用一个 scratchpad,同名脚本互相覆盖,会话结束还会丢)。critic 的断点绑覆盖账而非发现账(见 `references/critic-protocol.md`)。
4. 两本台账互不代替:`<unit>_源摄取台账.json` 关漏页与摄取合同,`<unit>_视觉台账.json` 关承重视觉没进成品,后者只能由已验证 page cards 经 `--emit-visual` 生成;覆盖数字只能用 `--emit-report` 从验证结果生成。

做一门课 / 一个系列时,这一步拆成五段:3⓪ 源材料分诊 → 3⓪E 历年考题分析(只有 `exam` / `both` 跑,产出 `<course>_考点图谱.md/.json`,每条考点必须回到年份 · 题号 · 试卷页码 · 官方答案锚)→ 3A 学习规格(迁移目标 → 理解目标 → 误解清单 → 四栏基线 → 题干草案 → 舍弃清单)→ 读者画像确认门 + 课程确认门(可合并成一次)→ 3B 由目标反推目录 + 源覆盖台账(官方讲义与官方课件同在时记双台账;`exam` 再加考试覆盖台账)→ 3C 逐节写正文。 计划给每个理解目标写清机制、术语和应用(字段写法见 [`templates/plan_fields.md`](templates/plan_fields.md),两种模式共用)。规格见 [`references/planning-spec.md`](references/planning-spec.md)。Step 0E 是 `exam` 的入口,不是 Mastery 的后处理——只要备考版时不必先做一份 Mastery 成品;历年考题是独立的考试校准层,不取代官方课程覆盖集(B/P/S/E 四集合见 `objective-profiles.md` §6)。按需的复习路线标签(3⓪R)见 `objective-profiles.md` §16。

Stage A 锁定前不产出任何目录或正文。 课程确认门课程级设一次。**读者画像确认门不可跳过**:弹窗选择只是收集输入,Prompt 推理只是生成候选,兜底值也只是候选;都必须把最终画像回显并等用户明确确认,用户说"别问我"只可跳过其他设计性追问,不能越过这道门。单篇一次性笔记可跳过 3A,但开写前仍须过读者画像确认门。确认门之外向用户开任何选择题前,先查 [`references/closed-questions.md`](references/closed-questions.md)——规格已裁决的问题不重开,直接执行并引条款。 验收失败回改上游:某目标没题可考就裁掉这个目标,某节看不懂就回 3B 看分组;禁止贴补丁式的局部修补。

写笔记读 `references/md-note-spec.md`(写什么;英文项目再读 `references/english-output.md`)+ `references/granularity-spec.md`(切多细,MD 与 HTML 共用的唯一事实源:先定体裁,要点条数看密度、小节数看时长,每节一行 ≤40 字要点撑起摘要视图)。核心:忠实完整(不是摘要)、修 ASR 同音错、删口头禅、自拟小节标题、加「核心要点 / 关键概念 / 总结」、不确定处标 `[?存疑]`。中文逐字稿越长越要盯保留率:数量区间是拆节的信号,不是删减的许可,装不下就拆;逐字稿通篇读不通就回质检关,别硬整理成"像模像样"的笔记。

3C 派写作 worker 走脚本:`python3 scripts/section_packet.py --project <根> --unit <U> --sections s13,s14` 把 plan 点名的页证据、转录窗、真题与视觉一次摘进 `work/jobs/<U>-s13_s14.packet.md`(任务书指向它,摘不到的列在包首);源集合、视觉台账、考点图谱都放项目根,各脚本按项目根找;`python3 scripts/writing_tasks.py emit --project <根> --jobs work/jobs/<任务书>…` 给每份没做完的任务书打印一行 `TASK`(任务书必须写 `<!-- outputs: … -->`,没声明不派,rc=2,只有显式 `--no-slot-check` 例外,收据记 `slot_check: off`)。派法、补位和退出码照第 5 步「派发循环」,命令见 [`references/commands.md`](references/commands.md) ⑤。写作有四处不同:① 验收用 `writing_tasks.py settle --project <根> <任务名>…`,必须点名,`emit` 不会代收;② `TASK` 的 `effort` 不是 null 就照着传给子代理,平台没有这个参数就不传;③ `settle` 会打印写作者的回报,要看:点名要切的图照 `commands.md` ⑤ 切;④ 用 `--reissue` 重派前,先停掉旧的写作子代理,否则两个写作者写同一批文件。写作子代理的命令执行跟当前会话的权限走,默认模式下会停下来等人批准,派之前先照 `references/setup.md`「写作子代理要放行什么」加规则。**写作默认档**:`writing_tasks.py` 默认 `--model sonnet --effort auto`——任务书声明的产物在 plan 里含 T2 → `xhigh`,全是 T0/T1 → `medium`,辅助节不定档;疑难节在任务书写 `<!-- effort: xhigh -->`;`--model opus` 只在用户点名时用;3B 规划用 Opus。正文 writer 的任务书指向 references 全文(md-note-spec、slides-mode §5、granularity §1.5–§3、objective-profiles §10–11、math-rendering)再加 `templates/writer_spec_digest.md`(必备成分标记词只在它的 G 节);删 draft 前须过 `scripts/slot_check.py`(单元型 × tier × 考点节的必备成分 + 逐节 converter),`settle` 按 outputs 声明再核一遍,没过的节打回 draft、记一次失败,重跑 `emit` 就重派;节内 `slot-skip` 豁免汇总进收据 `slot_skips`。档位依据与实测见 `references/claude-code-cost-notes.md`。

### 4. Markdown → 学习优化 HTML(首选走脚本)

MD 按 `md-note-spec.md` 体例写好后别手写 HTML(手写会顺手再总结一遍、丢内容):

```bash
python3 scripts/md_to_fragments.py <name>_学习笔记.md <frag_dir>   # MD → 4 个片段(确定性;打印「提醒」的逐条看:题里写的「节标题」对不上;不认的 ## 标题当场停机报行号,无绕过开关)
python3 scripts/build_html.py <frag_dir> <name>_学习版.html        # 片段 → 自包含页
#   build_html 自动填 <body data-project data-page>(缺省都取 <name>);同一批多页用 --project <批名> 统一,--page 可改页名
python3 scripts/build_index.py course.json index.html             # 多单元项目(含 slides):填 data-project/data-page、导航,出总览,逐页打印验收状态(「验收后又改过」的重跑 verify_html)
```

图也写进 MD,两条通道(合同见 `md-note-spec.md`「视觉合同」):概念图直接嵌 `<figure class="diagram"><svg …>`(别用 CDATA);源图写 `<!-- visual: <唯一ID> source: <来源锚> -->` + `![图注〔图源:…〕](figures/x.png)`,PDF 源沿用 `<source_id>-pNNNN-<slug>` 与页锚，视频源用 `<source_id>-tHHMMSS-<slug>` 与时间区间(不伪造页码)。构建期转 data URI,MD 里留相对路径、别写 base64。视觉重点只在 MD 明示:核心公式前 `<!-- formula: key -->`,彩色重点段 `> [!ACCENT|INFO|EXAMPLE|SUCCESS|WARNING] 标题`;语义与密度上限见 `references/html-learning-spec.md`。

需要脱离体例自定版式时才手写,此时读 `references/html-learning-spec.md`,并必须在 `templates/base.html` 基础上填内容(它已内置标记层、「← 总览」、导出 Markdown)。填 `<body data-project data-page>`(同一课程所有页同一 `data-project`,多单元项目由上面的 `build_index.py` 自动填);多页课程再读 `references/learning-records.md`。存量页迁移用 `python3 scripts/upgrade_study_interactions.py <pages…>`(幂等,不碰正文;没有记录面板的更老页面用 `enable_learning_records.py`,它会一起升级),之后重跑 `build_index.py`,不然总览徽标数不到。用户已在页面上做过标记的,重建后告诉他:改过的段落上的标记收进右侧「旧标记」面板,不删,可导出。重建存量页又要求「其余检查结果不变」时,先用没改的 MD 按现行工具链建一份对照页,分开工具链变化与本次改动。只改旧笔记几处内容、样式要和其余单元一致时,不用现行脚本重建,照 `references/learning-records.md`「只改旧笔记的几处内容」。

公式一律源码写 LaTeX、构建期 `latex2mathml` 渲成 MathML;它的静默坑(`display` 参数是字符串、未知命令原样泄漏、表格内 `\|` 降级成 `|`)见 `references/math-rendering.md`。

做完跑自检:

```bash
python3 scripts/verify_html.py <name>_学习版.html --minutes <音频分钟数> --transcript <name>.txt \
  --spec-level 1 --json-report <name>_验证报告.json         # 音视频(讲座/播客/访谈)走这条
python3 scripts/verify_html.py <name>_学习版.html --genre slides --spec-level 1 \
  --source-manifest <name>_源摄取台账.json --visual-manifest <name>_视觉台账.json \
  --json-report <name>_验证报告.json         # 成文材料(课件/讲义)走这条
python3 scripts/verify_html.py <course>_备考版.html --objective exam \
  --exam-map <course>_考点图谱.json --visual-manifest <name>_视觉台账.json \
  --transcript <源> --spec-level 1          # 备考版加这两个参数,其余闸照跑;只要备考版时文件名仍是 <name>_学习版.html(见输出约定)
```

- **任何必跑 verifier 非零退出时,模块 / 迁移 / 课程状态只能是 `partial` 或 `blocked`,不得写「完成 / verified」**;「项目级既有欠账」不构成静默豁免。`verify_html.py` 退出 0 而状态是 `passed_unreviewed` 时同样不得写:它表示脚本检查过了,忠实性没查够。硬失败清单由脚本报,颗粒度超界是警告,能说清理由可放行。
- 新材料一律 `--spec-level 1`,只有重跑旧产物才降回 0。`--source-manifest` 是漏页与摄取合同的唯一机检闸(证明记录与产物闭包,不是模型注意力的证明),`--visual-manifest` 是承重原图遗漏的唯一机检闸(概念图 0 张合法,不代表承重源图 0 张也合法);机器只查在不在、身份对不对、资源自不自包含,裁切 / 可读性 / 图注方向 / 多图顺序仍是人工必查(清单见 `slides-mode.md` §8)。slides 档另查每个正文节标题有没有源锚(页码、章节号或录像时间,见 `slides-mode.md` §5),没有就硬失败。考试目标层自门控:页里没有 `exam:` 标注、没给 `--exam-map` 时整族跳过;`both` 的两份各验一次。
- `--transcript` 必加、可重复(合成了几份源就给几份):它给出内容保留率(源和笔记同语种才查;英文笔记按词算,低于 65% 只警告;中文笔记的下限按 `--genre` 体裁地板:lecture 65% 最严、不给即按它,其余体裁见 `granularity-spec.md`「合法保留率随体裁浮动」;唯一直接测「有没有悄悄丢内容」的指标;偏低没有合法理由,回去重做第 3 步)与 MD→HTML 保真度(≥90%)。口径见 `granularity-spec.md` §3.5:分母含全部源、>100% 正常;源和笔记不同语种时不查保留率,漏内容看第 5 步核对,`--transcript` 照样要给(脚本靠它判语种)。没有逐字稿时用 `--no-transcript-reason "<理由>"` 显式说明;`--genre slides` 不要求。

### 5. 核对与冷读 —— 脚本认不出编造,也查不了「读者看不看得懂」

**忠实性核对必做。** 备考版和学习版流程相同:全部正文节,每节一个 Opus 读者。只查编造、和来源对不上、缺图三类,不验算自己算的数,不查页码。单篇音视频和课程模式,每篇一个 Opus 读者,从头到尾对照原文,同时查「编的」和「漏的」,发现由你直接改笔记。冷读照旧抽查。

**派发循环。** 脚本不起会话,核对由你派子代理做(命令全集见 [`references/commands.md`](references/commands.md) ⑥):

1. 跑 `review_tasks.py faith|cold --project <根> --run round1`,单篇笔记和课程模式跑 `review_tasks.py note --md <笔记.md> --source <字幕.srt 或课件文字>…`。它检查材料、写好提示词,每个任务打印一行 `TASK {"task", "id", "prompt", "model", "effort"}`,同时在飞的不超过 6 个;有别的子代理在跑,就用 `--pool` 减掉。
2. 在一条消息里并行派 `TASK` 列的子代理,`model` 照 TASK 写。派发消息固定为一句:「读 <prompt> 这个文件,照它做,最后只回 DONE」。
3. 每交回一个,就跑 `review_tasks.py settle --project <根> --run round1 "<任务名>"` 验收它(note 的任务用 `--md <笔记.md>` 代替 `--project`),再重跑第 1 步补位。

第 1 步的退出码:0 全部完成;3 还有没做完的,接着循环;1 有任务失败满 3 次(`GIVEUP`),看原因;2 参数或材料不对,没有派。第 1 步打印「没收」的任务,子代理回了 DONE 就 `settle` 它。子代理停了或死了,确认以后才用 `--reissue "<任务名>"` 重派。

**按核对意见改过正文后,重新合并、转网页、验收。** 验收报告的 `status` 是 `passed`,才能写「完成」。

先 `python3 scripts/verify_html.py <page> --spec-level 1 --json-report <page>_验证报告.json`(非 slides 页还要带 `--transcript`,确实没有逐字稿就 `--no-transcript-reason "<理由>"`;slides 页带两本台账;MD 不在页面旁边时加 `--md`)把机检层打满(术语拓扑序、自测题 lint、目标↔题对齐:`<!-- q: tests:G1 -->` 必须一题一条、紧贴题干、答案非空,由 converter 绑成 `quiz-item`,写法见 `md-note-spec.md` 自测节),硬失败修完再照 [`references/critic-protocol.md`](references/critic-protocol.md) 派 critic。两个 critic 权限互补、不能同一代理兼任:冷读只喂「单节正文 + 读者声明 + 协议」(可附本页前面各节的标题),不给源,禁止主 agent 自审;忠实性只给本节正文与本节证据包。范围用脚本定,不手写计划:`review_tasks.py scope --init` 生成范围表 `work/critic/scope.json`(项目侧只改这张表;黄金范例节和 mastery 下的高密度节,冷读要手工加,见协议「必跑范围」);`review_tasks.py faith|cold` 照上面的循环派(结果文件即覆盖账,做完的跳过,正文改过的节自动重派);`review_exam_tasks.py build` 建备考检查的材料,`review_exam_tasks.py emit` / `settle` 照同一个循环派(默认每页查两样:盲做,看题面缺不缺条件;题目是否照抄真题。题面提取和口径冲突全课一次,口径冲突留到最后一批);`review_summary.py aggregate` 汇总,`issues` 出处置清单与快照,处置照 `templates/critic_fix_brief.md` 每单元派一个 Opus 子代理(只许删、收窄或照源改准,不添新结论);`reconcile` 用脚本对账,打印出来的「原句还在」逐条看一眼,通过后不再派模型复查。冷读有 fail 的节才跑第二轮:`review_tasks.py cold --run round2 --only-fail-of round1` 只重读 fail 节,到此停止迭代。判定:单读者单轮未检出未标注阻塞、文中写明的开放项全为终端缺口 → 通过,否则定点重写该单元。`course.json` 开了 `cross_vendor` 的,另在后台跑 `review_tasks.py xcold --run round1`;第二轮是 `review_tasks.py xcold --run round2 --only-fail-of round1`。它自己发、自己验收,不打印 `TASK`。笔记只能经这条命令外发:不许直接跑调用脚本,也不许派自己家的子代理代做(见 [`references/cross-vendor.md`](references/cross-vendor.md))。

## 课程模式:课程 / 讲座系列 → 学习包

输入是一门课 / 一个系列、每讲都有「网页课件 + 视频」时走这一模式,产出每讲 MD + HTML 与课程总览 `index.html`。每讲只有视频、同样要学习包的系列也走这里,改动见该规范「只有视频、没有网页课件」一节。完整规范见 [`references/course-bilingual-mode.md`](references/course-bilingual-mode.md),示例 `examples/demo-course.json`。流程:① 写 `course.json`,并按 `planning-spec.md` 走 3A → 读者画像确认门 → 课程确认门,产出 `<course>_学习规格.md`(`reader` 字段 = 已确认画像),规格未锁不开写任何一讲;② 每讲:`curl`+`pandoc` 抓课件 → `fetch_captions.py` 抓字幕 → `clean_srt.py` → 你合成 MD(语言照第 0 步;术语照 `md-note-spec.md`「术语写法」,照学习规格落 `goal:`/`tests:`)→ `md_to_fragments.py` → `build_html.py` → `add_course_nav.py … course.json` → `verify_html.py --transcript … --transcript … --spec-level 1` → `build_index.py course.json index.html`(每讲都跑,同步已有讲页导航,别等全课结束);③ 全部讲完成后在课程根 `learning-data/` 初始化课程级记录(已有文件只校验、绝不覆盖)。

按输入形态选模式,不按输出特征:单篇视频走基础流水线。规模大时每讲的计划和分节写作都走 `writing_tasks.py`,任务书由 `course_jobs.py` 生成(步骤见该规范「流水线」末段);总览由 `build_index.py` 生成,你不必通读各讲正文。

## 模型:只用 Opus 与 Sonnet

各家工具的档位和工具名对照见 [`references/models.md`](references/models.md),不在 Claude Code 里跑的先看它的「工具名对照」。在 Claude Code 里运行本 skill 时,Claude 模型只用 Opus 与 Sonnet(用户 2026-11-15 定)。
- 主会话(编排)用 Opus。开工时是 Sonnet 就提醒一句;是别的模型,先请用户切换,再继续。
- 用 Agent 工具派子代理时,每次都写 `model: "opus"` 或 `model: "sonnet"`。不写时按 agent 定义取模型,没有定义就继承主会话。
- 分档:judge 首派、runner、逐题抄题、写作(正文与课程模式)用 Sonnet(写作:用户 2026-11-16 定)。judge 被拒重派、3A/3B 规划、本讲计划、`critic-protocol.md` 的忠实性 critic(含课程模式的整篇核对,用户 2026-12-24 定)、盲判用 Opus。没列到的环节用 Opus。
- 用 Codex 的环节不在本节范围内:Codex 宿主里运行本 skill(此时不做上面的模型自检)、runner 的 Codex 映射。跨厂商冷读的调用脚本也不在本节范围内,见 `references/cross-vendor.md`。

## 批量与并行

- 转写 CPU 密集且基本串行,多开不会更快;第 3、4 步可并行,藏在后续文件的转写时间背后。长批量放 `tmux`,脚本与流程都可续传(`md_to_fragments.py` 片段已是这一版 MD 转的就跳过,`--force` 重建;`fetch_media.py` / `fetch_captions.py` 只按产物已存在跳过、没有 `--force`,重抓先删旧文件;其余步骤由你按产物存在性判断)。
- **全局子代理树硬上限 = 6**:计入所有未完成的 runner、judge、worker、critic 及其嵌套子代理,无论它们正在计算还是后台等待;coordinator 自身不计。postwrite v2 的一个 runner 在整个生命期内预留 2 槽(runner + 最多 1 个 judge),所以没有其他子代理时最多同时 3 个 runner;有其他子代理时按 `2×未完成 runner + 其他未完成子代理 ≤ 6` 减少。计数不清就当槽位已占用,先等待,不猜空位。
- 用滚动池,不叠加 waves:初始只派到上限;一个 runner 整源完成后,coordinator 先收窗 / verify 并向用户回报该源的路径与统计,只有 PASS 才补 1 个新 runner。一个完成通知最多补一个,不得把“收到第一个回报”解释为可以再派一整波;收窗失败就保留该空位排障,不扩池。长源优先只改等待队列顺序,不改上限。如果恢复时已经超过 6,停止新派发,让已开始的批次依靠断点自然收敛,每收一源立即验证与回报。
- 多模块课程按模块顺序执行、模块内部在上述滚动池内并行 chunks,别一次启动五个完整模块。恢复看盘上的产物:`build_index.py` 逐页打印验收状态,`work/jobs/` 的收据和 `work/critic/` 的结果记着写到、核到哪一节;派发脚本重跑同一条命令会跳过做完的,不重读已完成模块的正文。
- **阶段边界是停点**:摄取与 judge 收口 → 3A/3B 确认 → 派写作 → 验收与 critic;课程模式按批设停点,每批 2–3 讲走完全部轮次、出完页算一段。每做完一段,先确认这一段的状态都在盘上(`work/jobs/` 与收据、`work/critic/`),再停下来建议交接,停在这里等用户。提示里写明两种回法:回「交接」开新会话做下一段,回「接着做」在本会话继续;有 `wrap_up` 时同时给交接按钮,没有时提醒用户别先 `/clear`(交接文件这时还没写)。停下以后,用户点了交接按钮或说交接,都算用户要求交接:有交接用的 skill 就调用它,没有就写一份交接文件,请用户开新会话读它。标签用 `<项目名>-<刚做完的阶段>`(免得它先让用户选标签);交接文件的 Next step 写下一段的第一条命令(如下一批任务书的 `writing_tasks.py` 命令)。用户回「接着做」,就在本会话继续下一段;确认门上的「确认」「继续」只放行那道确认门,不算跳过后面的阶段停点。两种开工时的预设例外:用户说过「阶段之间自动交接」的,状态落盘后不等用户,直接交接,不停下来问;夜间值守或用户说「先自动跑」时不停,在本会话接着做,停点记进事件日志。理由:主会话每轮都重发整段历史,上一段的工具输出会跟着每一轮重发;2.1.355 下估算,上下文 20–40 万时交接约 10–34 个请求回本。所以默认建议交接,但不强制(用户 2026-12-25 定)。
- ⚠ 续传的前提是工作目录没被挪走。 Write 会静默创建父目录:项目文件夹一旦被移动 / 改名,写入不报错,而是在旧路径新建空壳目录并重做所有产物,悄悄分叉出半套项目。每讲开写前先确认项目根还在(`ls <project>/course.json <project>/raw >/dev/null || echo "⛔ 项目根不在了"`);中途「之前读得到的路径突然读不到」,第一反应是目录被移动,先 `find` 定位,再回头查此前的写入落到哪儿了。

## 输出约定

默认落在 `<work>/笔记/`:`<name>_学习笔记.md`(MD 源)、`<name>_学习版.html`、`<name>.txt/.srt/.json`(原始逐字稿留档)。单目标模式(含只要备考版)沿用此命名;只有 `both` 用兄弟命名 `<course>_学习理解版.md/.html` + `<course>_备考版.md/.html`,两者共享原始材料、台账与图片资产,各自独立目录、自测与验证结果;只解析一次源、从共同底稿分别生成,禁止先出 Mastery 再摘要成 Exam(见 `objective-profiles.md` §3 / §12)。

## 权限与边界

网络与密钥行为、权限声明见 [`references/setup.md`](references/setup.md)「权限与边界」。
