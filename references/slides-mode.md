# slides 模式：成文压缩材料（课件 / 讲义）→ 学习笔记

**本规格的管辖判据是「覆盖基准是什么」，不是「输入叫什么名字」**：只要覆盖基准是**成文压缩材料**（课件、讲义——相对逐字稿的"冗余但完整"，它们"精简但残缺"），就走这一套，跳过转写、从工作流第 3 步开始。slides only 只是特例；官方讲义与官方课件同在时**两者一起构成权威覆盖集，不二选一**（§3）。**输入分诊表在 SKILL.md 输入节**——先分诊定角色，再进本文件。

> **先分清手上有几种文档**——后面的角色判定与闭包能力全看这个：
>
> | 说法 | 指什么 | 特征 |
> |---|---|---|
> | **课件**（slides / deck） | 上课投影的那份 PDF | 短条目、图多、论证在讲者嘴里 |
> | **讲义**（lecture notes / handout） | 与课件配套的**成文**文档，另一份文件 | 完整句子、有推导、能独立读 |
> | **转录稿** | 录音/录像的文字稿 | 有口头论证 |
> | **派生整理** | 复习稿 / review-closed / 学生笔记 / AI 汇编 | 二手，可能已丢失或改写原意 |
>
> **很多课只有课件、没有讲义。** 本文档里凡说「课件」都指第一种；只有明写「讲义」时才是第二种。
> 手上有哪几种，决定的是**开集能清到什么程度**（不是"谁当主源"）：只有课件 → 开集清不空，目标是 100% 标注 + 批处理；
> 有官方讲义 → 它与课件一起进权威覆盖集，开集显著变小；再有转录稿 → 开集可清空（口头论证在里面）。
> 派生整理**任何时候都不进覆盖集**，只当检索入口。

**重编码 / 压缩不改变源角色。** 同一份官方 PDF 只做降采样或重编码、且实测内容未变时，
仍保留原 `official` / `form` / `role` / `required`，不得改标 `derived` / `retrieval`；换件只重锁
当前文件的 sha256 / bytes。换件前必须比较文字层、页数与页面尺寸、`pdfimages -list` 的图片张数与
分辨率，并逐块渲染复核差异页；原件 sha256、换件原因与实测证据写进 `authority_notes`，证不了就不换。

## 先读这一条：方向是反的

`granularity-spec.md` 的颗粒度规格按**逐字稿**标定——输入**冗余但完整**，所有机制都在防删（保留率地板、单节字数下界）。

幻灯片相反：**已压缩但不完整**。论证在讲者嘴里，幻灯片上只剩结论。

| | 逐字稿 | 幻灯片 |
|---|---|---|
| 输入形态 | 冗余但完整 | 精简但残缺 |
| 主要危险 | 删多了 | **编多了** |
| 转换动作 | 减法 | 加法 |
| 主闸 | 保留率地板 | **忠实性核对** |

照搬逐字稿的规格会**系统性逼出编造**：低词密度的课件去凑 400 字的单节下界，多出来的那些全是编的。所以 slides 档：

- **废除** 400 字单节下界、65% 保留率地板（`verify_html.py --genre slides` 已跳过这两闸）
- **替换** 时间戳锚 `[00:12:34]` → 标题源锚 `[<源 id> p.8–10]`（写法见下文 §5）
- **替换** 小节数按时长定 → 按课件自带的 agenda / 分节页定
- **新增** 视觉台账闸（下文 §4）

一条铁律，其余都是它的展开：**不许对着空 bullet 写。**

## 1. 先测密度，定展开预算

动笔前先量，别凭感觉：

```bash
pdftotext -layout <deck.pdf> - | wc -w     # 总词数
pdfinfo <deck.pdf> | grep Pages            # 页数
pdfimages -list <deck.pdf> | wc -l         # 图数
```

词/页决定这份课件能自足到什么程度，也就是**开集有多大**：

| 档 | 词/页 | 课件状态 | 展开预算 |
|---|---|---|---|
| **A** | ≥70 | 自足 | 重组织为主，膨胀 ~1–1.5×。主要风险是漏页 |
| **B** | 35–70 | 骨架可用 | 骨架照抄 + 缺口定点去闭包源找，膨胀 2–3×，扩写只用登记过的源 |
| **C** | ~35 且多为裸断言 | 需补 | **仅有课件时**外部闭包源承担解释、课件降为大纲；有官方讲义时按 §3 的并集规则办 |
| **D** | <20 | 提词器 | 只做原文摘录 + 指向闭包源。有官方 repo 的讲改做代码导读 |

**分档是预算先验，不是正确性规则。** 定档失误由忠实性核对与冷读兜底，退化成返工而不是错产物。按形态微调：页数多、带 agenda 或对比表的低词页课件可升档（结构本身承载信息）；纯课务页 / 残片不写。

> ⚠️ **图密页必须目检。** `pdftotext` 量不到图里的内容，正文全在图里的课件词数会测得接近 0——不能只对着 txt 干活。PDF→Markdown/JSON 也只能告诉你图片在什么位置；曲线、颜色、箭头、几何关系和仿真结论仍要高清 Vision 读。

### PDF 摄取先选文档级主读取器

`auto` 本身仍是 pymupdf4llm；下面是按源类型的路由，与 SKILL.md 底线 2 一致。**不要人工逐源判**：`scripts/route_parser.py` 全课跑一次就按下列规则给每份 PDF 定好（信号与标定见脚本头注释），`prepare_slides.py --route` 照收据执行。路由默认允许把判成 MinerU 的源上传 mineru.net（用户 2026-11-02 定）；材料不允许外传时加 `--no-cloud`，这些源退回本地并标 `cloud_blocked`。表格多但无公式的源它判不出来（`find_tables` 噪声太大，不作判据），要手动给 `--semantic-parser mineru`。

- 纯文字源：`primary_reader=pymupdf4llm`，结构化层主读，视觉按触发核验；
- 公式密集 / 表格多：首选 `--semantic-parser mineru`，仍是结构化主读、走 v2 链；选入即强制闸组 + Gate C（裁决见 [`pdf-parser-evaluation.md`](pdf-parser-evaluation.md)「有条件晋升」）；
- 图多：另加 `--visual-policy figure-crop-trigger`（要结构化后端给的图块 bbox）；
- 必读 PDF 文字层坏、又不许上传：`route_parser.py --no-cloud` 停机，出路有三条——去掉 `--no-cloud`；在源角色表里写 `required: false`，写作时直接看页图；或用本机版 MinerU（源角色表里写 `"parser": "mineru-local"`，见 `setup.md`）（判例 #11）；
- 不要把 PyMuPDF4LLM、MinerU、Vision 串成三次全文读取。

### PDF 摄取的证据表示

每份成文 PDF 使用三层表示：

1. **源真值层**：原 PDF + SHA-256 + `pdfinfo` 页数；`pdftotext -layout` 的逐页 raw 文本用于确定性证据与故障对照。
2. **语义/检索层**：结构化主读产出的逐页 Markdown + layout JSON。
3. **视觉层**：preview 全页分诊 + 命中页高清 Vision。preview PNG 存在不等于 reviewed；高清 PNG 存在也不等于理解完成，page card 还必须留观察记录。

三层表示之外再锁 `formula_review_policy`：notes/scan 默认逐公式页逐块核验，slides 默认核验解析不确定
公式。layout 里的 `parsed` 保持不可变，视觉核验值另存为 `verified`；修正不得覆盖原始证据。

`pdftotext` 只作 raw evidence / fallback，不作“LLM 的主要内容表示”。`structured-all` 找不到语义后端时必须硬失败，不能静默拿 raw 文本冒充 PDF→Markdown 成功。

## 2. 页覆盖台账：每页都要被裁决过

动笔前先确认**你真的看见了全部页**：让自己输出看到的分块清单与页数，与 `pdfinfo` 数出的真值对一遍——

```
PAGE_COUNT=<pdfinfo 数出来的>  INDEX_COUNT=<你实际看到的>  MATCH=true/false
```

不符就重做切分；读不到源就明说 `BLOCKED: 读不可靠`，**别硬编内容继续**。这不是形式主义：模型没看见 p.40–60 却照样产出完整台账，那份台账是虚构的，而下面所有判断都建在它上面。「上传成功 ≠ 全文进入视野」是最隐蔽的漏料根因。

> 🧱 **别靠自报,不论页数。** 上面那个 `MATCH=true/false` 是**自报**——模型宣称自己看见了多少页，
> 与 PDF 真实页集合之间没有任何绑定。成文 PDF 一律先 `prepare_slides.py` 摄取、再 `audit_to_pagecards.py --route` 判路由：
> 判读合同是 [`page-audit.md`](page-audit.md)；页卡字段与摄取合同见 [`pdf-ingestion.md`](pdf-ingestion.md)：
> `prepare_slides.py` 把 PDF 拆成逐页 raw 文本 + Markdown + layout JSON + preview + chunk，每页留一张 page card，
> 并把 `primary_reader / semantic_policy / visual_policy / keyword_policy / formula_review_policy` 锁进 manifest；
> `verify_source_manifest.py` 把页集合、chunk 并集、逐页裁决、多轴合同与 `pdfinfo` 真值逐条对账，
> 产出 `<unit>_源摄取台账.json`；`verify_html.py --source-manifest` 再拿它核对页里自报的那一行。
> 分块与多子代理的触发条件在 SKILL.md「长材料」；三级隔离（模块 → chunk → section）的展开见 orchestration——**一次模型调用不处理完整长单元，
> 「每模块一个 subagent」对 80–119 页材料仍然不够。**

**页卡怎么产出**（合同细节只在 v2 文件里，这里不重复）：每源一个精简 runner；每批 `page_audit_batch.py prepare` → 一个**全新 judge 子代理做一次事务**（读证据包+图 → Write `candidate.json` → 停）→ `page_audit_batch.py commit` 本地原子落盘。`merge_audits.py` 是权威验证器，`audit_to_pagecards.py` 是把审计包翻译成页卡的桥。

`figure-crop-trigger` 源也走这条链：审计包按页带 `crops[]`，每张 qualifying 裁剪图一条 `{crop, read, desc}`，`read=page-detail` 经 `covers_crop` 由整页图抵扣闭合义务。**整窗没有文字**（semantic 与 raw 双空）的页窗不进 postwrite，写作时直接看页图；页卡逐页看图手写：`text_status` / `semantic_status` 照抄 manifest，`inspection_note` 写明没有文字和图上有什么，用 `commit_page_card.py` 提交。派发前用 `audit_to_pagecards.py --ingest <…> --pages <start>-<end> --route` 让机器判（rc=3）。

裁决本身不是"保证每页都在"，是**保证每页都被裁决过**。逐页四选一：

| 裁决 | 含义 |
|---|---|
| `expanded` | 展开写进正文 |
| `compressed` | 压成一两句 |
| `appendix` | 收进查阅层 / 附录小节 |
| `dropped` | 不写，**必须写理由**（课务页、重复页、纯装饰页） |

**禁止默认全 `expanded`**——所有页都同等展开，等于没有优先级，那正是"逐页翻译课件"的签名。健康形态是：核心页显著展开、外围页显著压缩。

台账写进笔记的「覆盖」行，**机器可读格式钉死**：`内容页 N + 弃页 M = 总页数 P`（行内后接弃页理由等自由文本随意）。**N + M 必须等于 P** —— `verify_html.py --genre slides` 解析这一行，不平记**硬失败**；整行缺失记警告（= 漏页闸没跑）。另外：每个正文节标题都要有源锚（页码、章节号或录像时间，见 §5）。

### 官方讲义 + 官方课件 = 双台账

覆盖集是并集（§3），台账就得记两本，**别把两份源压成一份台账**——压成一份必然是"按其中一份记账、另一份的独有内容悄悄漏掉"：

| 台账 | 逐项裁决 |
|---|---|
| **Notes 台账**（逐段 / 逐节） | `expanded` / `compressed` / `appendix` / `dropped` + 理由 |
| **Slides 页台账**（逐页） | `visual-evidence`（承重视觉内容）/ `content-delta`（notes 没有的正式内容）/ `redundant`（notes 已完整覆盖）/ `admin-decorative`（舍弃，**写理由**） |

**去重规则**：正文里重合的内容**只写一次**，但可以同时挂 notes 与 slides 两个锚（`[<讲义源 id> p.8 · <课件源 id> p.12]`）。官方讲义和官方课件**都是源核**，不分主次。

机器可读的那一行「覆盖」对本次 `source_set` 中**全部纳入摄取的 PDF 页**记全局总数；不是只数课件，
也不是把 notes 隐藏在台账文字里。各源/各合同轴分项数只引用 `--emit-report`，不手填。

## 3. 源角色分诊，不要选"主源"

有课件 + 有别的材料时，别问"哪个是主源"，问**各自扮演什么角色**。角色由三件事共同定——**是不是本课官方 · 信息形态 · 这门课实际拥有的组合**，不由文件类型定死。动笔前（Stage 3⓪，见 [`planning-spec.md`](planning-spec.md)）先落一张**源角色表**，字段固定八列：

> **先分清 `role` 与 `required`：`role` 是语义标签，`required` 才是进闭包的开关。** 除了给
> `required` 设默认值（`lock_source_set.py`），没有任何脚本读 `role` 做分支（例外：slot_check 的页码上界只取 `role=source-core` 的 PDF）——`closure` /
> `retrieval` 在验证链里零消费。两者独立填：`role` 答「这份材料定不定义课程的正式覆盖范围」，
> `required` 答「要不要逐份机器验收」。所以 `role=exam` 显式写 `required:true` 照样进闭包，
> `role=source-core` 写 `required:false` 照样排除在外。
>
> **别拿表里现存的 `role` 值当下一次的分类依据**——旧标签是上一次判断的**输出**，不是这一次的
> **输入**。每次回到材料本身重判那三件事。判历年真题看**有没有年份 / 题号 / 分值**（见
> [`objective-profiles.md`](objective-profiles.md) §5，可跑 `resolve_objective.py` 定夺）：满足的走 E 层
> 考点图谱、不进这张表；随堂测不满足，是教学材料，留在表里按 `closure` + `required` 办。

| 字段 | 含义 |
|---|---|
| `source_id` | 稳定、唯一的机器 ID，至少带一个连字符；page card / receipt / anchor 都用它 |
| `source` | 材料名称 / 路径 |
| `official` | 是否本课官方材料 |
| `form` | `notes` / `slides` / `transcript` / `derived` / `external` |
| `role` | 本次角色（源核 / 闭包源 / 检索入口） |
| `unique_content` | 它独有、别处没有的内容 |
| `anchor` | 页码、章节或时间戳 |
| `authority_notes` | 权威性与版本说明（哪一年、哪一版、谁写的） |

再把判断表转成 hash 锁定的集合，不让执行阶段从目录猜输入：

```bash
python3 scripts/lock_source_set.py <unit>_source_roles.json -o <unit>_source_set.json
```

源角色 JSON 中 `role=source-core` 默认 `required=true`；验证时 `--source-set` 对必需 PDF manifests 与 transcript 全文扫描收据做双向闭包；缺一份、额外塞一份、
重复 source ID/hash/path、或源 hash 变化都失败。

### 权威覆盖集：B = B_notes ∪ B_slides

**讲义与课件都是本课官方材料时，不许二选一。** 覆盖基准是两者的并集——但**不是机械逐页相加**，各自承担自己那一半：

| 形态 | 在覆盖集里承担 |
|---|---|
| **Lecture Notes** | 正文文字骨架；定义、公式、推导、正式结论；课程范围的成文表达 |
| **Slides** | 仿真图、数据图、几何图；视觉证据；notes 里没有的案例、强调与**正式内容增量** |
| **Transcript** | 口头论证、直觉、问答、讲者原话。**不定义课程的成文覆盖范围** |
| **派生产物**（review-closed 等） | 只作**闭包缓存 / 检索入口**：引入的内容必须回溯到原始 notes / slides / transcript，不得拿它的转述当权威证据，也不得用它的转述代替原始引语。**`role=retrieval` 专指这一行**——原始官方课件（哪怕是 case study、哪怕"历年没考过 / 页数多"）不属于此类，它自己就是原始源，该进 `source-core`；体量与历史考频只进 3B 压缩台账，不构成摄取前舍弃的理由 |
| **外校讲义、教材、学生笔记** | 只作外部闭包源，**不改变本课覆盖范围** |

**完整性 ≠ 权威性。** 别按"哪份更全"选：体量大只说明它适合当闭包源。

### 冲突裁决

| 冲突类型 | 以谁为准 |
|---|---|
| 正式定义、公式、推导 | 优先核对**官方讲义** |
| 图中现象、仿真数据、slide 独有案例 | 以**课件**为准 |
| 精确引语与说话人归属 | 必须回**转录稿**原文（闭包源的归属错会顺流而下） |

**官方材料之间出现实质冲突时不许静默选一个**：在台账里记一条冲突条目（两侧出处 + 你取了哪侧 + 为什么）。若该冲突会改变学习目标或考试结论，**进确认门**问用户。

## 4. 闭包由开集驱动去检索，不是把闭包源整段并入

这是最容易做错的一步。

**错的做法**：找到一份更全的材料，把它整段并进来。结果是系统性地「解释已知的、跳过未知的」——因为作者扩写的是他觉得该讲的，不是读者真正卡住的。

**对的顺序**：

```
先算开集（这一讲用到、但课件没定义、读者也不会的东西）
   → 拿开集里的每一项去闭包源里检索
   → 只并入命中项，逐条标来源
```

### 视觉闭包：两个触发条件，不是一个

补图的环路和补文字同构，但**触发条件有两个**：

```
① 理解触发:读者卡在"文中论断依赖这张图但图没复现"
② 证据触发:这张图**本身就是证据**(仿真结果 / 数据 / 几何 / 参数对照)
   → 回源用 vision 读该页 → 嵌命中的那张(组)图,标〔图源:p.17-20〕
```

②**即便文字能把图描述清楚也仍然成立**。"我把这张仿真图讲明白了，所以不用嵌"是错的：读者要能自己看图判断，考试也可能直接考读图。

**四类视觉，前两类默认承重**：

| 类 | 判据 | 默认动作 |
|---|---|---|
| **理解承重** | 没有图就难以理解 | 嵌 |
| **证据承重** | 图直接支撑仿真 / 数据 / 几何 / 参数对比结论 | 嵌 |
| **普通结构图** | 流程 / 层次 / 对比，信息在结构里 | 可重绘为 SVG（信息不得缩水） |
| **装饰 / 重复** | 封面、logo、与前页重复 | 舍弃，写理由 |

以下**默认属于承重视觉**，除非台账里给出明确反证：仿真结果 · 参数变化对照 · 数据曲线 / 散点 / 直方图 · 公式依赖的几何图 · 考试要求读图判断的图。

**禁止预扫全部图然后挑好看的嵌**——那是"整段并入"的图版本，会嵌进封面和示意图，跳过承重的数据图。**也禁止把图片数量当质量指标**：台账要求的是"每张承重视觉都被裁决过"，不是"图越多越好"。

### 视觉台账（机器可读，唯一事实源）

> **与源摄取台账分工不同，两本都要，互不代替。** `<unit>_源摄取台账.json` 关**漏页、
> 锁定读取策略未闭合、重复页、过期缓存**（每页都有受约束的状态与裁决记录）；本节这份 `<name>_视觉台账.json` 关
> **承重视觉没进成品**。一份课件可以「每张承重图都进了成品」而中间八页没人读过，
> 也可以「每页都被裁决过」而承重仿真图一张没嵌 —— 失败模式正交，**别把两份台账合并**。
> 前者仍是 worker attestation，不是模型注意力的密码学证明；覆盖数字只用验证器的
> `--emit-report` 生成，不在报告散文里手填。

视觉候选先逐页写入 page card 的 `figures[]`，验证后用
`verify_source_manifest.py --emit-visual <name>_视觉台账.json` 确定性汇总。严禁在 HTML 阶段手写第二份清单。
**postwrite 模式下 judge 不写 page cards;merge PASS 后由编排侧跑 `audit_to_pagecards.py` 从审计包确定性派生(`figures[]` 来自 coverage additions 里 `kind=="figure"` 的条目与审计包的 `crops[]`——判词猜图是 fail-open;`evidence` 绑本页整页 detail 或 crop),闸照常** —— 汇总链与消费方一行不改。派生卡在 `verify_source_manifest.py` 走显式 postwrite 分支:parser 检出的公式块不构成核验义务,未核验块逐条写进 `postwrite_audit.unreviewed_blocks`。

**`visual_policy=figure-crop-trigger` 下台账行带 `evidence`**（`{kind: crop|page-detail, path, sha256}`，
见 `pdf-ingestion.md` 的「图轴降价」）。附带收益：`crops/pNNNN-bNNN.png` 本身就是
按图块 bbox 渲出的、带 provenance 的图片资产，**做 HTML 时直接拿它当笔记插图，不用再截屏**——
截屏既没有 hash 也说不清截的是哪一块。

生成物形状：

```json
{"schema_version":2,
 "generated_by":"verify_source_manifest.py visual schema 2",
 "searched_all_pages":true,
 "source_hashes":{"U1-L02":"…"},
 "visual_candidates":2,
 "visuals":[
   {"id":"U1-L02-p0009-room-temp","source":"U1-L02 p.9","kind":"evidence",
    "action":"embedded","reason":"室温随时间变化的数据曲线","note":"…"},
   {"id":"U1-L02-p0012-course-admin","source":"U1-L02 p.12","kind":"decorative",
    "action":"dropped","reason":"课务页,无技术内容","note":"…"}]}
```

| action | 含义 | 页面里必须有 |
|---|---|---|
| `embedded` | 原图进 Study Page | `data-visual-id` ✔ |
| `redrawn` | 允许重绘，但**必须保留原图表达的信息** | `data-visual-id` ✔ |
| `text-replaced` | 文字完全替代，**必须写 reason** | — |
| `dropped` | 装饰 / 重复 / 无关，**必须写 reason** | — |

**这份 JSON 就是台账本身**——人读的版本和机器读的版本是同一份，别在笔记里再抄一遍视觉清单（两份必然漂移）。学习规格里加一节「**必带视觉证据**」，逐条点名哪些图是承重的，`id` 与本台账一一对应。

高清 detail 页是**审计证据，不自动成为 HTML 图片**。解析异常、OCR、小字或公式核验所需的截图，若只用来
确认文本/符号，留在 ingest/detail 即可；若异常图像本身解释课程现象、支撑数据结论或要求读者读图，才裁决
为 embedded/redrawn 并进入 HTML。避免把“做过 Vision”误解成“每张高清截图都要展示”。

### MD 里怎么写图（converter 合同）

```markdown
<!-- visual: U1-L02-p0009-room-temp source: U1-L02 p.9 -->
![一天的室温先升后降，15 时最高〔图源：U1-L02 p.9〕](figures/U1-L02-p0009-room-temp.png)
```

- 标注**紧贴**在图片行上一行；`source:` 省略时从图注的〔图源：…〕取。
- `id` 格式强制 `<source_id>-pNNNN-<slug>`（页号=图源页；slug 限 `[A-Za-z0-9._-]`、≤64）且全册唯一；`source:` 与图注〔图源：…〕同样用完整 source ID，别让一份规范示范两套身份。新 manifest 由单源闸硬失败强制（`visual_id_policy`），旧 manifest 仅 warning。
- 路径**相对 MD** 解析；只许本地相对路径（默认限于 MD 所在目录，别处的图给 `--asset-root <dir>`）；png / jpeg / webp。
- 构建期由 `md_to_fragments.py` 转成 data URI（产物仍是单文件自包含）。**别把 base64 写回 MD**——MD 留可维护的相对路径。
- 缺图、读不到、缺 visual id、id 重复、扩展名与实际内容不符，都会当场停机，不会产出少了图的页。
- 重绘的概念图仍用 `<figure class="diagram"><svg …>`；要进台账就加 `data-visual-id="…"` 属性。

## 5. 出处与内容规则

规则全文在 [`md-note-spec.md`](md-note-spec.md)「内容政策」，AV 与课件共用。课件场景另记两条：

- 每个正文节标题都写源锚：`### 3. 标题 [<源 id> p.8–10]`。没有源锚，`verify_html.py --genre slides` 判硬失败。
  - 同一个源的几处页码用逗号接：`[U3-slides-L07 p.7–8, p.11, p.24]`。换源用「·」隔开，重写源 id：`[U3-notes-L02 p.5 · U3-tr-L02 00:45:42–00:46:15]`。
  - 讲义没有页码的写章节号 `[<源 id> §3.2]`；录像、转录稿写 `时:分:秒`，不写页码。
  - 标题行里的每一处页码都要紧跟在源 id 后面，写小写 `p.N`：核对者按这个写法取那一页，别的写法取不到。取不到、源 id 没登记、页码超出该源，`slot_check.py` 都判缺。
- 课件只有断言、没有论证时，先去讲义和转录稿找论证。都没有，就照课件的断言写，不替它补论证；后文要用到论证的，写明「这一步课程材料未给出」。

## 6. 四个失败模式，四套独立的闸

| 失败模式 | 闸 | 怎么查 |
|---|---|---|
| **编造式膨胀**（对着空 bullet 写） | 忠实性核对 | `review_tasks.py faith` 逐节拿正文对照源（[`critic-protocol.md`](critic-protocol.md)）；`verify_html.py` 数查过几节，没查够不算完成。脚本自己认不出编造。膨胀率当警戒线：A 档某节 >3× → 回源逐句核 |
| **漏页 / 读浅冒充读深** | 源摄取台账 | `verify_source_manifest.py`：页集合与 `pdfinfo` 真值对账、chunk 并集恰好 `1..P`、每页有 page card 与裁决，并按 manifest 锁定策略强制 preview/detail/keyword 状态；`--emit-report` 自动计数。再由 `verify_html.py --source-manifest` 核对页里自报的「内容页 + 弃页 = 总页数」。**只有那一行的话，三个数可以内部自洽而全是编的** |
| **漏图**（页进了，但承重的图没进） | 视觉台账 | `verify_html.py --visual-manifest <台账>.json`：台账必须由已验证 page cards 生成，embedded/redrawn 的 id 在页里全命中。**候选为 0 也要生成空收据**——概念图 0 张是合法的，掩盖不了源图缺失 |
| **断言裸奔**（读者看不懂） | 冷读三问 | 见下 |

### 冷读三问

逐段问，但**必须由没看过课件的人（或干净上下文的独立代理）来问**——写的人手里有整份 PDF，知识诅咒让他必然觉得每段都通顺：

1. 删掉这段，会漏掉幻灯片上的哪个点？
2. 这段每一句都能指到出处吗？
3. **不看 PDF，能复述"它主张什么、为什么"吗？**

第 3 问不过 → 补源，或按阻断缺口处理（明写「这一步课程材料未给出」、进待查清单）。**写明缺口本身就是在防看不懂**：读者知道卡住不是自己的问题，也知道去哪补。

## 7. 从 AV 规格继承什么

**继承**（照 `granularity-spec.md` 与 `md-note-spec.md` 原样办）：两层契约（gist ≤40 字且必须是结论、不是标题改写 / 展开层精读）、核心要点 3–8 条看密度、覆盖诚实性、**自绘**概念图 0–4 张（0 张合法）、单节 1200 字**上界**。

**替换**：时长定小节数 → 课件 agenda 定；时间戳锚 → 标题源锚（§5）。

**新增**：源角色分诊与权威覆盖集（§3）、视觉台账（§4）。**「自绘概念图 0 张合法」只管自绘那一类**——回嵌的承重源图另有一条闸，不受这句话豁免。

**废除**：400 字单节下界、65% 保留率地板。

## 8. 验收

```bash
python3 scripts/verify_html.py <name>_学习版.html --genre slides --spec-level 1 \
  --source-manifest <name>_源摄取台账.json \
  --visual-manifest <name>_视觉台账.json
```

`--source-manifest` 加查**源摄取闭包**：页里的「内容页 N + 弃页 M = 总页数 P」必须等于
**逐页 page card 数出来的真值**、页锚不得超出真实页数、台账 `status=blocked` 判死。
page cards 还必须满足 prepare 阶段锁定的读取策略；需要对外报告覆盖数时另跑
`verify_source_manifest.py … --emit-report <name>_源摄取覆盖报告.md`，禁止手填。
**`--genre slides --spec-level 1` 的新产物不给它即硬失败**（重跑旧产物降 `--spec-level 0` 只警告）。
台账怎么生成见 [`pdf-ingestion.md`](pdf-ingestion.md) §6。

`--genre slides` 会：跳过保留率地板与单节下界（给 `--transcript` 也会忽略并提示），改查**每个正文节标题有没有源锚（没有即硬失败，见 §5）**与**页覆盖台账（不平即硬失败，见 §2 的钉死格式）**。`--visual-manifest` 加查**视觉闭包**：严格档只接受 `verify_source_manifest.py --emit-visual` 生成的 schema 2 台账；台账必须证明全页候选已汇入、source hashes 与源摄取台账一致，`embedded`/`redrawn` 的 id 在页里全命中（缺一个即硬失败）、id 不重复、源图有非空 alt / figcaption / 来源且是 data URI、`text-replaced`/`dropped` 都写了理由。**不给台账或手写台账均硬失败；0 候选也要传生成的空台账。** `--spec-level 1` 是新材料的默认验收档（题面 lint、术语拓扑序、目标↔题对齐），只有重跑旧产物才降回 0。其余检查（目录零断链、离线自包含、MD→HTML 保真度、单节上界、gist 存在、标记层）与默认档相同。

### 人工视觉 QA（机器不冒充视觉理解）

机器只负责「**在不在、身份对不对、资源是否自包含**」。下面这些只有人能查，逐图过一遍：

- [ ] 图片裁到了正确区域（没把相邻页的边角切进来、没切掉图例）？
- [ ] 字体与坐标轴刻度在成品页宽下**读得清**？
- [ ] 图注有没有读反（把"发散"写成"收敛"、把参数值抄错）？
- [ ] 多图的**顺序**对不对（参数递增序、对照组在前）？
- [ ] 图在页面底色上看得清（透明底不会糊成一片）？
- [ ] **填表 / 填空型 quiz 的答案数值，逐个对过原文了吗？** 机器闸不核对答案数值。
- [ ] 被当作「加粗」引用的，**真的是粗体**吗？ 字号更大的常规字重标题在版面上看着像粗体，引用它不构成
      「引用了官方答案标记」。

读者基线（哪些概念不用展开）**定一次、最终回显给用户确认一次，再写进笔记头部；不要逐段猜，也不要把「曾学过」推成「仍会用」**。确认门、判定规则与存量页面的基线迁移见 `planning-spec.md` §④–④B；页首写法见 `md-note-spec.md`。
