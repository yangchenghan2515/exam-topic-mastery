# 长材料摄取编排：模块 → chunk → section 的三级上下文隔离

**本文件管的是「谁读原始 PDF、读多少、读完往哪写」，不管「笔记怎么写」**（那在
[`slides-mode.md`](slides-mode.md) 与 [`md-note-spec.md`](md-note-spec.md)）。长材料一旦上量，
写得好不好就不再是瓶颈——**装不装得下**才是。

## 导航

- §0–2：事故、触发条件、角色与锁定源集合
- §3–4：PDF 三层表示、四项读取合同、分块
- §5：page card / formula review / evidence schema、子代理的最终消息
- §6：源摄取与视觉两本台账
- §7–11：写作、验收、critic、恢复与上下文隔离

## 0. 这份规格要解决的具体事故

一门课 5 个模块，单模块课件可达 119 页，另有官方讲义、可能的转录稿、
逐条回溯与忠实性复核。「一个新会话生成一个模块」会撑爆主上下文：

| 症状 | 真实根因 |
|---|---|
| 做到第三个模块就撑爆 | 主 agent 直接用 vision 读了整份 PDF |
| 「每模块一个 subagent」还是爆 | 这个粒度对 80–119 页材料**仍然不够**——119 页本身就装不进一次调用 |
| 完成的模块还在挤后面的模块 | 完整正文回流了课程级上下文 |
| 复核阶段二次爆炸 | 忠实性 critic 拿到「完整笔记 + 全部源」 |
| 台账全绿但内容缺页 | 「内容页 N + 弃页 M = P」由 agent 自报，与真实页集合没有绑定 |
| 台账全绿但图缺失 | 视觉台账只管承重视觉进没进成品，不证明每页被读过 |
| worker 跑十几分钟后被额度墙掐断且 page card 为零 | 判断成果积在上下文，最后才生成多页写入脚本；业务单元是 page，事务却被扩大成 chunk |

两条不可妥协的目标：

1. **一个课程级协调任务可以完成 5 个完整模块，而课程级上下文永远不读取任何模块的
   原始 PDF、完整 page cards 或完整最终正文。**
2. **一次模型调用不处理完整长单元**——任何一次调用都不需要装下一个完整的 80–119 页模块。

> **「模型自动 compact 了上下文」不算解决方案。** compact 是有损的，压掉的正是逐页出处这类
> 细节；而且它连「这一页留下了受约束的读取记录」都证明不了。解决方案只能靠：干净 subagent 上下文 ·
> 确定性 PDF 预处理 · 文件化中间产物 · 分层编排 · 消息只回路径与统计 ·
> 定点证据检索 · 分块复核。**总 token 允许适度增加，单次上下文峰值必须显著下降。**

## 1. 什么时候分块、用多个子代理

成文 PDF 不论长短都走摄取链（锁源、摄取、判读、页卡、验收）：漏页和漏图只有这条链查得出。
下面任一条成立，再分块并用多个子代理（**默认启发式，可按材料覆盖，别当成不可变常数**）：

- 单份 PDF **超过 25 页**
- 抽取文本**超过约 10,000 词**
- **图密页比例较高**（`prepare_slides.py` 报的「图密页」占比 ≳ 1/3）
- 同一模块**同时有官方课件与官方讲义**（两份都要独立摄取）
- 预估单次源输入**超过可用上下文约 20–25%**

都不成立的短材料走同一条链，只是不分模块、不并行子代理。

官方讲义若本身也是大型 PDF，**同样独立摄取、独立分块**；不要把完整讲义复制给每个读 slides 的子代理
——那等于把「一次装不下」的问题乘以子代理数量。

## 2. 三级隔离与角色表

```
课程 coordinator          只见 course.json / course_spec / glossary / style / 各模块的产物路径与验收状态
   └─ 模块 coordinator    只见 source manifest / 目录 / unresolved / 路径
        ├─ postwrite judge     只见 1 批页的证据包 + 整页 detail 图
        ├─ section writer      只见 本节相关 page cards + 讲义片段 + evidence index 命中项
        ├─ fidelity critic     只见 本节正文 + 本节声明的源页 + 相邻页小窗口
        └─ cold-read critic    只见 本节正文 + 读者声明(无源)
```

| 角色 | 能看什么 | **禁止**看什么 |
|---|---|---|
| 课程 coordinator | `course.json` · `course_spec.md` · `shared_glossary.md` · `style_contract.md` · 各模块的产物路径 · gists · 跨模块依赖 · 验证摘要 | 任一模块的完整 Markdown / 原始 PDF / 全部 page cards / 上一模块正文 |
| 模块 coordinator | source manifest · 学习规格 · glossary · unresolved 汇总 · 模块目录 · 文件路径 | 直接 vision 读整份 PDF · 一次读全部 page cards · 别的模块正文 · 让子代理把完整输出返回对话 · 靠会话记忆存页面内容 |
| postwrite judge | 一批页的证据包与整页 detail 图（[`page-audit.md`](page-audit.md)） | 整份模块 PDF · 其他模块材料 · 主会话历史 · 全套 HTML 规范 · 已完成模块的正文 |
| section writer | 模块全局目录 · 本节相关 page cards · 本节相关讲义片段 · evidence index 命中项 · glossary · style contract · 前面各节的**一句话** gist · 本节输出路径 | 重新通读完整 PDF · 其他节的完整正文 |
| fidelity critic | 本节正文 · 本节声明的**精确源页** · 对应讲义章节 · evidence index 条目 · 必要的相邻页小窗口 | 完整笔记 + 全部源 |
| cold-read critic | 本节正文 · 读者声明 · 冷读协议 | 任何源材料（[`critic-protocol.md`](critic-protocol.md) 的硬规则） |

**模块顺序执行、模块内部按 SKILL.md 的滚动池并行 chunks（未完成子代理 ≤ 6）。** 不要一次启动五个完整模块去抢并发槽与上下文：
并行的收益在 chunk 层已经拿到了，模块层并行只会让失败面同时炸开、还让各模块的消息挤在一起回流。

**id 命名：模块 `U<n>`（U1/U2…），小节 `s<nn>`（s01/s02…）。别拿 `S<n>` 当模块前缀** —— 它与小节 id
只差一个大小写，`S3-writer-s07` 这种派发串里两个命名空间同时出现，抄错了不报错只跑偏；且 macOS
默认文件系统大小写不敏感，`modules/S3/` 与 `s3/` 是同一个路径。**一门课定了前缀就用到底，别中途换** ——
已完成模块的正文里通常有指向未做模块的前向引用（"这部分留给 U5 展开"），换前缀会让它们指向不存在的册名，
比从头到尾用同一个"不理想的"前缀更糟。所以已经用了 `S<n>` 的存量课程整门保持 `S`，只有新课程按 `U<n>` 起名。

### 2.1 先锁源集合，不从已生成目录猜输入

3⓪ 的源角色表是判断产物；把它转成 hash 锁定的机器清单后才开始摄取：

```bash
python3 scripts/lock_source_set.py U3_source_roles.json -o U3_source_set.json
```

可复制 [`../examples/source-roles.json`](../examples/source-roles.json) 起步。

`U3_source_roles.json` 每项至少写 `source_id / path / form / role / official`；**切片源（`scripts/slice_by_toc.py` 从成书讲义裁出来的）另写
`anchor`，格式「原书 p.A-B（切片 p.1-N）」** —— 切片脚本跑完会直接把这串打出来照抄即可；配方只留在
开工散文或聊天记录里，等于源不可复现；**用户点名不许上传、只用本机 MinerU 的源**另写 `"parser": "mineru-local"`（见 `setup.md`「本机版 MinerU」）。
写了不认识的键会停。`lock_source_set.py`
补 `kind / SHA-256 / PDF 页数或 transcript 字符数 / required`。新生成与 `source-reaudit` 迁移都把
`U3_source_set.json` 当输入集合真值：必需 PDF 必须与 manifests **双向一一对应**，旧项目在角色表锁了词表
（`keyword_file`）时，必需 transcript 还要带 `scan_keywords.py` 的全文扫描收据。不得从
`study-pages/`、旧台账或当前目录里“看到什么算什么”。

## 3. 第 1 步：文档级路由与 PDF 预处理

```bash
.venv/bin/python scripts/prepare_slides.py <pdf> \
  --out-dir <work>/ingest/<source-id> \
  --source-id <source-id> \
  --source-form slides \
  --source-set <unit>_source_set.json \
  --primary-reader pymupdf4llm \
  --semantic-policy structured-all \
  --visual-policy preview-all-trigger-detail \
  --formula-review-policy uncertain-only \
  --keyword-policy none \
  --chunk-pages 8
```

产物（路径与命名全部确定，resume 同时核对存在性与 SHA-256）：

```text
<out-dir>/
├── source_manifest.json      # 源身份、真实页数、多轴合同、逐页状态、chunk 归属
├── semantic_manifest.json    # 派生语义解析清单；不是原 PDF 真值
├── chunks.json               # 同一份 chunk 计划的独立视图（两者不一致即硬失败）
├── pages/pNNNN.txt           # pdftotext 逐页 raw 证据
├── semantic/pNNNN.md         # 给 agent 阅读的逐页语义视图
├── layout/pNNNN.json         # 块类别 / reading order / bbox / 公式 / 表格 / 图片位置
├── layout_lite/pNNNN.json    # 精简投影:同一 semantic_blocks + box 清单,不含整页正文
├── figures/                  # 语义解析器抽出的图片（如有）
├── previews/pNNNN.png        # 全页低清 preview（默认 50 dpi）
├── contact-sheets/chunk-NNN.png   # 每块一张拼图，一次视觉调用看完整块
├── detail/pNNNN.png          # 定点高清图（默认 150 DPI）
├── detail/pNNNN.json         # 高清图的源 hash / 页码 / DPI / 图片 hash 收据
├── keyword_receipt.json      # scan_keywords.py 的扫描收据（只有锁了词表的旧项目有）
└── page-cards/               # prepare 建空目录；页卡由 audit_to_pagecards.py 派生，没有文字的页手写
```

它做什么、不做什么：

- **源真值层**：原 PDF + SHA-256；页数来自 `pdfinfo`，逐页 raw 文本来自
  `pdftotext -layout`（`\f` 分页）。它确定、可复核，不因 PDF→Markdown 的重排而改变。
- **语义解析层**：`parse_pdf.py` 的可替换适配器输出逐页 Markdown + layout JSON。当前默认
  PyMuPDF4LLM；运行 `python3 scripts/bootstrap.py --pdf-semantic` 安装。JSON 是派生解析的机器事实源，
  Markdown 是阅读视图，**两者都不能覆盖原 PDF/hash 的源真值地位**。
- **视觉层**：所有页都渲染 preview 供分诊，只有触发页渲染 detail 供高清 Vision。
- **所有页都出低清 preview**，并按 chunk 拼成 contact sheet；高清图按触发生成。
- **detail vision 是定点动作**：判定某页需要细看，才跑
  `prepare_slides.py <pdf> --out-dir … --source-id … --detail 27,34-36`。
- 不联网、不调外部 LLM API；Poppler 负责真值/raw/渲染，语义后端只负责派生结构。
- 更换结构化后端前必须过 [`pdf-parser-evaluation.md`](pdf-parser-evaluation.md) 的代表页评估门。

### 3.1 先锁文档级主读取器，再锁附加轴

同一份 PDF 的默认链只走一次主读取，不做“PyMuPDF4LLM 全跑 → MinerU 全跑 → Vision 再跑”的
串联返工。下表的「文档判定」由 `scripts/route_parser.py` 自动做：它只读文字层与字体表，不算主读取，
产出的路由收据经 `prepare_slides.py --route` 执行，身份按 sha256 核对，审计副本落在 `<out>/parser_route.json`：

| 文档判定 | `primary_reader` | 实际主链 | 高风险公式 |
|---|---|---|---|
| 普通文本、版面稳定、公式少 | `pymupdf4llm` | `structured-all`，PyMuPDF4LLM 逐页 Markdown/layout；preview/detail 按触发 | parser 的 `parsed` 用 detail Vision 核验 |
| 公式密集、表格多（首选；路由收据判定，或给 `--semantic-parser mineru`） | `mineru` | `structured-all`，MinerU 云端 API 逐页 Markdown/layout；**闸组强制**、Gate C 定点仲裁 | 闸响页与公式密集页做 Vision 仲裁，其余信 parsed |
| 用户点名只用本机 MinerU（源角色表里写 `"parser": "mineru-local"`） | `mineru-local` | 同上一行，只是读 `mineru_client.py --import-local` 导入的本机结果，永远不上传 | 同上一行；公式要多抽查 |
| 显式兼容/故障诊断 | `raw` | `raw-only`，不宣称结构化覆盖 | 按人工缺口处理 |

路由是**文档级二选一**，不做未经评估的逐页自动混合。

**`mineru` 主读（有条件可用）**：它**不能无闸作为唯一 parsed 来源**；但除「矩阵行堆叠」「符号粘连」
两轴外全部 fatal 轴都有机械信号，配齐闸组后可用。详见 `pdf-parser-evaluation.md` 的评估登记。
适用判据与代价：

- **适用**：公式密集页（pymupdf4llm 在这类页上会**整页静默丢公式**）；
  云端调用要 token、要联网、内容会离开本机，并带来闸组的额外 detail 义务。
- **不适用**：普通文本课件（`pymupdf4llm` 更快更省且没有云端依赖）；内容不能外发的材料（`route_parser.py --no-cloud`）。
- **上云默认开启**：`route_parser.py` 不带开关时允许上传（收据 `allow_cloud: true`，用户 2026-11-02 定），判成 mineru 的源经 `--route` 上传 mineru.net；`--no-cloud` 关掉，这些源退回本地并标 `cloud_blocked`；必读源的文字层坏了没有本地退路，它停机并给三条出路（判例 #11；第三条是本机版 MinerU）。`auto` 本身仍不解析成 mineru。
- **强制项（验证器硬失败）**：`semantic_backend=mineru` 或 `mineru-local` 时 manifest 必须带闸收据
  （`semantic_gates` + `semantic_gates_sha256`），闸命中页必须进 `detail_candidates`，
  且 `formula_review_policy` 不得为 `none`。**收据本身不是真值**：验证器会 import
  `semantic_gates` 把四闸**原地重跑一遍**逐页对账（hash 只挡手改，挡不住「伪造零命中收据
  再重算 SHA-256」），对不上即硬失败；核验义务按「收据 ∪ 重算」取并集。
- token 从环境变量 `MINERU_API_TOKEN` 或 macOS 钥匙串读，配法见 [`setup.md`](setup.md)「MinerU 云端后端」。
  `route_parser.py` 打印 `⚠ MINERU-TOKEN` 时，先告诉用户，等他选；解析时缺 token 直接 fail-loud，不重试，不静默换后端。
- 云端连续失败、超时、额度用完或被拒时，报错会推荐本机版 MinerU，只推荐，不自动装、不自动换。先把代价告诉用户，
  再照 `setup.md`「本机版 MinerU」做。
- 解析结果缓存在 `<out>/mineru/`，存在即跳过（断点续跑，重跑零费用）。

### 闸组（`semantic_gates.py`）

prepare 内、parse 之后跑，拿 raw 文本层当**独立证人**逐页给 parsed 挑毛病。输出
`semantic_gates.json` 收据（hash 入 manifest），命中理由追加进该页 `detail_candidates`。
收据的定位是**缓存 / 审计留痕**，不是判据来源——判据单源在 `semantic_gates.py`，验证器现算。
**闸只增加核验义务，从不删除任何东西**——与页卡的「只能加不能删」同一条原则。

**raw 侧先净化再当证人**（`semantic_gates.strip_text_layer_noise()`，闸组与
`parse_pdf._quality_signals` 的 `semantic-size-disagreement` **共用同一份**）：
LaTeX-in-SVG 工作流（Inkscape / latexit）会把 `<latexit sha1_base64="AAAC…">…</latexit>`
塞进 PDF 文本层——**页面上看不见它，但它全是 `\w` 字符**。不剥离有两个后果：
base64 的 `=` 填充冒充数学等号，`AAAC…` 的大写连跑被 frame 正则读成 frame 前缀 `AA`；
raw 字符数被成倍灌大，直接触发 size-disagreement。两项叠加让这类源 **每一页都假报**、真信号被淹没。
**新增任何 raw 侧判据都必须走这个净化入口**——raw 是证人，证人得先说人话。

| 闸 | detail 理由 | 判据 |
|---|---|---|
| frame 交叉闸 | `frame-gap` | raw 有 frame 左下标签名（frame 字母 + 符号 + 该符号下标以同字母开头）而 parsed 没保住同样多。**扫描面含 text 块内联数学** |
| 字符集闸 | `charset-anomaly` | parsed 出现 U+FFFD，或非拉丁/希腊/CJK/数学字母的异文字（异文字冒充数学符号） |
| 复读闸 | `repetition-loop` | 同一 token 连续重复 ≥8，或字面递增枚举 ≥10（幻觉的典型形态） |
| 质量守恒闸 | `mass-deficit` | raw 与 parsed 的高信号数学字符（`=`、`±`、希腊、大算符）逐页对账，parsed 欠账 |

**阈值只在一份小 gold 集上标定，样本外行为未知**：新课程首次用 MinerU 应人工抽查前两个 chunk。
**数字不参与质量守恒**：raw 里的数字噪声太大（页码/坐标/代码行号），会在完全正确的页上假报。

**闸不是全覆盖，这是设计而不是缺陷**：矩阵行堆叠与符号粘连两轴**没有独立机械信号**，
靠下面的 Gate C 兜；「公式只活在图片通道」轴连 raw 层都看不见（矢量图），靠 preview 逐页分诊
与页卡追加触发兜。诚实边界见 `pdf-parser-evaluation.md`。

把三个正交摄取轴与一个公式核验策略写进
`source_manifest.json`：

| 轴 | 枚举 | 写作前的硬条件 |
|---|---|---|
| `semantic_policy` | `structured-all` · `raw-only` | structured-all 每页必须有 Markdown + layout JSON；raw-only 只能显式选择 |
| `visual_policy` | `none` · `anomaly-trigger-detail` · `preview-all-trigger-detail` · `figure-crop-trigger` · `detail-all` | preview-all 每页 preview reviewed；detail-all 每页 detail reviewed；**figure-crop-trigger 每页 preview reviewed + 每张 qualifying 裁剪图被页卡闭合**；触发器命中页必须 detail reviewed |
| `keyword_policy` | `none` · `scan-all` · `scan-index` | 新项目用 `none`；旧项目锁了词表（`scan-all` / `scan-index`）时，收窗与 verify 要带 `scan_keywords.py` 收据 |
| `formula_review_policy` | `none` · `uncertain-only` · `key-formulas` · `all-formula-pages` · `gate-and-dense` | 命中的公式块必须逐块用当前页 detail 图核验；原始 parsed 与视觉 verified 分开保存 |

默认画像：

| 源形态/复杂度 | 主读取器 | 语义轴 | 视觉轴 | 公式策略 |
|---|---|---|---|---|
| 普通 `slides` | `pymupdf4llm` | `structured-all` | `preview-all-trigger-detail` | `uncertain-only` |
| 普通 `notes` | `pymupdf4llm` | `structured-all` | `anomaly-trigger-detail` | `all-formula-pages` |
| 公式密集 / 表格多（首选；路由收据判定，或给 `--semantic-parser mineru`） | `mineru` | `structured-all` | 按 source_form | `gate-and-dense`（闸组强制） |

### 图轴降价：`visual_policy=figure-crop-trigger`

**职责重分**：结构化后端只**定位**（layout 的图块 bbox），prepare 渲**裁剪**，Vision 只**解读**裁剪图。
整页 detail 从「图页的默认通道」降级成**兜底通道**。

**产物**：`crops/pNNNN-bNNN.png` + 同名 `.json` provenance 收据（源身份、页、bbox、DPI、图 hash、caption），
形制对齐 `detail/pNNNN.json`；manifest 记 `crop_artifacts`（**不复用 `figure_artifacts`**——那是
PyMuPDF 的栅格提取物，语义不同，合并会让「Vision 看的是哪张」无从对账）。
三个参数锁进 config：`crop_dpi`（默认 200）、`crop_min_area`（图块占页面积下限，默认 1%）、
`crop_pad`（外扩比例，默认 3%）。只有这条策略写这三个键，其他策略不许残留。

**qualifying 规则**：layout 里 class ∈ picture/figure/image/chart 且面积占页 ≥ `crop_min_area` 的块**必裁**。
判据由 `prepare_slides.qualifying_figure_boxes()` 单源定义，验证器 import 同一份函数按 layout **重算**——
prepare 少裁一块就是静默丢图，验证时硬失败。

**闭合合同**（与公式逐块核验同形制）：
- 每张 qualifying crop 必须被本页 page card 的 `figures[]` 闭合，条目带
  `evidence: {kind: crop|page-detail, path, sha256}`；
- 页卡引用不存在的 crop、引用别页的 crop、hash 与收据不符 → **硬失败**；
- 本页 crop 零闭合（裁了没人看）→ **硬失败**；
- crop 不足以判断时，页卡追加 `visual-evidence` 要整页 detail（`kind=page-detail`）——**只能加不能删**原样适用。

**安全三层**（图轴降价不能靠"相信解析器把图都找到了"）：
1. **覆盖闸 `figure-coverage-suspect`**：`pdftohtml -xml` 枚举该页嵌入栅格图的位置（同一个 poppler，
   但 `pdfimages -list` 不报位置），有显著栅格图与**所有** layout 块**零相交** → 整页 detail。
   判据是零相交而非覆盖率/中心点：解析器 bbox 贴墨迹收紧、栅格 XObject 自带留白，
   被正确识别的图覆盖率也很低，任何阈值化判据在课件上都会天天假报。
2. **preview 逐页分诊保留**：约 10% 的成本买**矢量图证人**——矢量不是栅格，`pdftohtml` 同样看不见。
3. **页卡只能加触发、不能删**。

**诚实边界**（写下来是因为它们查不出来，不是因为它们不重要）：
- **矢量图漏块页**三层机器闸全部到不了（整张矢量图被当成散字母时没有 image 块，
  pdfimages/pdftohtml 也看不见矢量），只能靠兜底通道送回整页 detail——
  闸组、preview 分诊、页卡追加这三条兜底通道缺一不可，不能因为有了 crop 就关掉任何一条。
- **块内错位**（框裁对了、框里的内容被解析器读错）不归覆盖闸管，靠 Gate C 与页卡核验。
- **部分漏读**（图被认了一角、主体没读）在零相交判据下不报。

### Gate C：`formula_review_policy=gate-and-dense`

**语义**：公式核验义务 = **闸响页 ∪ 公式密度达阈页**。这是 prepare / 验证器一侧的**最低义务**，不是 judge 的范围上限。
**postwrite v2 不因它缩小 judge 范围**（「其余公式页信 parsed，不再逐块 Vision」对 v2 不成立）：
- 证据包对本批**每页**都要 detail 整页图（`page_audit_packet.py` 注释「每页都要」）；
- packet 列出的**每个公式块**都要有 decision，漏了 `page_audit_commit.py` 报「packet 公式证据 ID 未覆盖」，`confirmed` 也要图核声明（判例 #9）；
- 页卡派生时凡有公式块的页，`detail_required_by` 一律补记 `formula-review`（`audit_to_pagecards.py`）。

非 due 页同样会有 MinerU 实质错误，要靠 judge 读原图改对，所以别指望 `gate-and-dense` 在 v2 里省 judge 成本（判例 #12）。

阈值 `formula_density_threshold` 锁进 manifest config（默认 5 式/页，`--formula-density-threshold` 可调）；
gate-and-dense 必须锁合法阈值，其他策略不许残留该键（合同不能自相矛盾）。

**为什么是这两条的并集，而不是只取其一**：
- 只靠闸不行——矩阵行堆叠与符号粘连**没有独立机械信号**，公式密集页的 Vision 仲裁是唯一兜底；
- 只靠密度不行——frame 类错误是**不稳定偏差**（同页同构造一对一错），低密度页照样出 fatal，逐页闸是必需品；
- 抽检不成立——「整体正确率高」推不出「这一页安全」。

判据由 `prepare_slides.formula_review_due()` 单源定义，验证器直接 import 同一份函数
（与 `mojibake_triage` 同一套做法），两侧不可能漂移。

**slides 不允许 `visual_policy=none` 或只做 anomaly**（合法值：`preview-all-trigger-detail`、
`figure-crop-trigger`、`detail-all`）。**`figure-crop-trigger` 需要结构化主读**——没有逐页 layout
就没有图块 bbox，静默退化成「没有 qualifying 块」等于把图轴整个关掉，所以直接拒。
公式页、纯 bullet 页可以主要读 Markdown/JSON；
流程图、几何图、数据曲线、仿真、截图、复杂颜色表、纯图片页必须进入 detail。

`primary_reader=pymupdf4llm` 固定使用 PyMuPDF4LLM。没有依赖时硬失败；不会把 `pdftotext`
静默包装成 Markdown 后宣称结构化覆盖。只有明确使用
`--semantic-policy raw-only --semantic-parser raw` 才是合法降级，而且报告必须写成 raw-only。

用户明确选了某档后，恢复与迁移都继承 manifest 里的值；要改档必须重新运行 `prepare_slides.py`
使 config 失效并重新验证。

**合同字段的继承规则（成文一条，适用于每一个新增的 config 字段）**：
**显式 CLI 参数 > 旧 manifest 已锁值 > 新摄取默认**；旧 manifest 缺该字段时**不写入**——
否则 config 变化会把 `skip ✅` 恢复打成整层重建，还顺手改掉旧项目的既有协议。
`commit_granularity` / `worker_input` / `formula_locator_policy` / `mojibake_*` 都按这一条。

**但「不写入」有一个必须一起写的例外**：当**别的显式参数隐含了这个字段的新值**时，必须落盘。
`primary_reader` 就是这样——它由 `--semantic-parser mineru` 隐含推导，不需要显式
`--primary-reader`。判据是**解析出的值是否等于旧合同的隐含值**（`pymupdf4llm`）：相同才可省略，
不同就必须写。否则落盘成 `semantic_backend=mineru` 却没有 `primary_reader`，验证器按缺省推成
`pymupdf4llm`，合同自相矛盾直接硬失败。这条由 `prepare_slides.selftest()` 的断言守着。
`--inspection-policy` 只保留为迁移入口，会展开成三轴并警告，
新任务不得继续写这个旧字段。

**乱码分诊（新摄取自动跑，只升不降）**：`prepare_slides.py` 对每页 raw 文本算
「短 ASCII 标点 token 占比」，在含数学符号（Sm 类/希腊字母）的页上取源级中位数。超阈
（默认 0.15，是**单个坏样本的标定点，不是定论**，`--mojibake-threshold` 可调）则该源文本层判为不可信：

- 默认档（uncertain-only 等）**自动升 all-formula-pages**，manifest 记录
  `formula_review_policy_requested` 与 `formula_policy_escalated_by=mojibake-triage`；
- **显式弱档（`--formula-review-policy none` 等）不静默覆盖，prepare 硬失败**让用户选；
- 升档源内乱码率 ≥ 页级阈值（默认 0.10）的数学页派生 `mojibake-suspect` detail 触发
  （下界，页卡只能加）——它兜住「乱码页连一个公式块都没被认出」的形态（这种页任何
  公式策略都够不着）；
- `verify_source_manifest.py` 从 pages/*.txt **独立重算**对账：统计手改、升档未落实、
  嫌疑页缺触发都判死；旧 manifest（config 无该字段）整族不强制——事后升档会让已完成源
  的 page cards 全部违约，既有项目不因升级换合同。

为什么是这个指标：`formula-uncertain` 旗标只由定界符/替换符/缺 bbox 触发，乱码块要靠
**正则在垃圾里撞上 `$` 对**才会被标上，触发靠运气；而 ToUnicode 存在性检测双向失效
（良源可以整份没有 ToUnicode，坏源可以是 identity-mapped CMap——映射在但是错的），
别走字体检测这条路。文本侧双解析器
交叉比对同样无效：两个抽取器读同一份坏 CMap，共因失效——**文本层损坏的独立核验路径
只有渲染图**，分诊的职责就是把这些页强制送进那条路径。

`inspection_note` 是页卡作者对该页「视觉上看到了什么」的一句短记录。验证器能证明的是：源身份、
逐页状态、必要图像产物和记录彼此闭合；**它不是模型注意力的密码学证明**。因此报告用语必须是
「台账记录为 reviewed」，不能把存在 PNG 夸成独立证明模型实际看过。

### 3.2 导出 formula 块台账

**哪些块是真公式块**必须机械导出，不许自己去扒 `layout/*.json` 现算：

```bash
python3 scripts/verify_source_manifest.py --formula-ledger ingest/U3-*/source_manifest.json
```

台账逐块列出 `pNNNN-fNNN`，并对账 manifest 的 `formula_blocks` 与 layout 实数。manifest 的**每一页**
都必须有对应 layout，且 `semantic_blocks` 必须存在并为数组；任一输入不完整或两路不一致时，命令非零退出且
**不打印任何可照抄的台账行**。两条纪律：

- **按源，不外推。** 某些源的 `semantic_blocks` 为空（公式被解析器栅格化成图）是常见形态，但**不是全局常态**；同一模块里 notes 全空、slides 有几十块是正常的。
- **空表 ≠ 没有公式。** 键名写错、layout 没跑，都会得到空表；这也是台账把「读不到」单独判死的原因。

### 3.3 claims × 图 抽查：摄取与写作之间的盲读闸

page card 的 claim 可能与 detail 图不符（如答案极性反转、网格行列数错），且能通过
check-only / joint verify / 全部探针。这类错误是模型先验覆盖页面事实，对一切语法机检天然免疫——
生成侧唯一有效的手段是**去相关的第二双眼睛**，且抽查在摄取阶段做比等 writer 撞见便宜
（修卡片 vs 回修正文+重出证据索引）。

chunk 全部完成、进入 writing 之前，模块 coordinator 派**盲读抽查**：

- **抽什么**：① 全部答案裁决类 claim（含「选项/正确答案/answer」）；② 每源每 chunk 至少 1 条**含数值/计数/方向**的视觉事实类 claim（「5×5」「单调
  递减」「三条曲线」这类），确定性选择——取该 chunk 内页号最小的一条，不掷随机数。
- **怎么读**：干净上下文 subagent，输入**只有** detail 图 + 待核 claim 文本（一句
  「这个 claim 与图一致吗？只答 supported/contradicted + 一句依据」）。**不给推导、不给
  卡片其余字段、不给转录稿**——去除上下文正是去除先验污染的传导路径。
- **怎么裁**：`contradicted` → 回修卡片，unresolved 留档；抽查结论写进
  摄取目录的 `claims_audit.json`（page/claim/verdict/依据），作 writing
  放行的前置产物。
- **`unresolved` 归编排者裁，不要给审计员更多上下文**：审计员只有一张图，遇到「图上没写、
  要看相邻页才知道」的 claim（例：图上几个编号是步骤还是选项）判 `unresolved`
  是**正确行为**。由编排者翻相邻页裁决并在 `claims_audit.json` 记明依据。
  给审计员补上下文等于把先验一起传染过去，那正是这道闸要去掉的东西。
- **填表 / 填空型 quiz 的答案数值要人工对原文**（[`slides-mode.md`](slides-mode.md) §8 人工视觉 QA）。
- **成本上界**：每源每 chunk 1-2 次 vision 调用，相对一次返工（重写一节）可忽略。

### 缓存与 `--force`

| 情况 | 行为 |
|---|---|
| 输入 hash 与 config 未变、产物齐全 | 打印 `skip ✅` 直接返回，**不重跑** |
| 产物缺了几个 | 只重建缺的那部分（`[resume]`） |
| **输入 hash 变了** | 旧 chunks / raw / semantic / previews 重建；**旧 page cards 按失效处理**——卡片里记着旧 `source_sha256`，验证器见到就硬失败 |
| `--force pages\|semantic\|previews\|sheets\|manifest\|all` | 只重建点名的目标 |

**`--force` 永远不删 `page-cards/`。** 那是别人的判断工作；过期由 hash 检出，不靠清空。

## 4. 分块规则

默认从 8 页起步，但**不只按固定页数机械切**——`plan_chunks()` 的规则（有 `--selftest` 对账）：

| 形态 | 判据 | 块长上限 |
|---|---|---|
| 图密块 | 块内图密页（词数 < `--dense-words`，默认 20）占半数以上 | `--dense-chunk-pages` 5 |
| 文本型讲义 | 块内每页词数都 ≥ `--text-words`（默认 150） | `--text-chunk-pages` 12 |
| 普通课件 | 其余 | `--chunk-pages` 8 |

外加两条：

- **优先服从 agenda / 分节页与明显主题边界**：`BOUNDARY_RE` 自动识别 `Outline / Agenda /
  Contents / Part N / 目录 / 本讲内容 …`（行首才算），也可 `--boundary 12,25` 手工点名，
  `--no-auto-boundary` 关掉自动识别。**不跨越明显单元边界。**
- **碎块回并**：低于 `--min-chunk-pages`（默认 3）的块，若并进前一块仍不超上限就并掉——
  两个 agenda 页挨得近时会切出 1–2 页的碎块，不值得单独成块。

**一次调用不读取完整 80–119 页单元。** 单元由多份 PDF 组成时，每份独立摄取，
每份再切成若干块，页窗照抄这些块。

`--chunk-pages` **不得低于 8**：缩块不省 token，每次模型与工具的往返都重发一遍驻留上下文。
`--dense-chunk-pages 5` 是例外，它按内容密度定。

## 5. 中间产物 schema

### 5.1 Page card（`page-cards/pNNNN.json`）

页卡由桥 `audit_to_pagecards.py` 从审计包派生；整窗没有文字的页窗看页图手写。
每页最终卡由 `scripts/commit_page_card.py` 一次调用完成校验、原子写入与回读，不手写最终卡后自行回读验证。

```json
{
  "schema_version": 3,
  "source_id": "U3-L08-slides",
  "source_sha256": "<与 manifest 一致，用于检出过期缓存>",
  "page": 9,
  "chunk": "chunk-002",
  "text_status": "ok",
  "semantic_status": "ok",
  "semantic_flags": ["has-formula", "has-picture"],
  "preview_status": "reviewed",
  "detail_vision": "reviewed",
  "detail_required_by": ["visual-evidence"],
  "keyword_scan": "not-applicable",
  "inspection_note": "页面主体是折线图；横轴是时刻，纵轴是室温",
  "page_type": "data-plot",
  "slide_role": "visual-evidence",
  "coverage_relation": "visual-evidence",
  "decision": "expanded",
  "decision_reason": "",
  "claims": ["室温在 15 时最高"],
  "terms": ["daily maximum"],
  "figures": [{"id": "U3-L08-slides-p0009-room-temp", "kind": "evidence", "action": "embedded",
               "source": "U3-L08-slides p.9", "note": "一天的室温曲线", "reason": ""}],
  "notes_delta": ["讲义 §1.2 没有这张室温曲线"],
  "gaps": [],
  "unresolved": [],
  "blocking": [],
  "key_formula_blocks": [],
  "semantic_review": {"status": "not-needed", "items": []},
  "anchors": ["U3-L08-slides:p.27"]
}
```

枚举（越界即硬失败）：

| 字段 | 取值 |
|---|---|
| `text_status` | `ok` · `empty` · `error` |
| `semantic_status` | `ok` · `empty` · `degraded` · `error` |
| `page_type` | `admin` · `text` · `formula` · `simple-table` · `complex-table` · `flow-diagram` · `geometry` · `data-plot` · `simulation` · `screenshot` · `image-only` · `mixed` · `duplicate` |
| `preview_status` | `reviewed` · `skipped` · `missing` |
| `detail_vision` | `not-needed` · `required` · `reviewed` · `blocked` |
| `keyword_scan` | `not-applicable` · `pending`（还没扫） · `scanned-no-hit` · `scanned-hit` |
| `slide_role` | `content` · `visual-evidence` · `agenda` · `admin` · `duplicate` |
| `coverage_relation` | slides: `visual-evidence` · `content-delta` · `redundant` · `admin-decorative`; notes/scan: `source-content` · `admin-decorative` |
| `decision` | `expanded` · `compressed` · `appendix` · `dropped` |
| `semantic_review.status` | `not-needed` · `confirmed` · `corrected` · `unresolved` |

`detail_required_by` 是触发器数组：`visual-evidence` · `complex-layout` · `formula-uncertain` ·
`table-uncertain` · `parse-disagreement` · `image-only` · `ocr-unreliable` · `small-labels` ·
`keyword-hit` · `formula-review` · `key-formula` · `mojibake-suspect` ·
`figure-coverage-suspect`，以及闸组派生的 `frame-gap` · `charset-anomaly` · `repetition-loop` · `mass-deficit`
（全集以 `scripts/verify_source_manifest.py` 的 `DETAIL_REASONS` 为准）。manifest 派生的触发器是下界，页卡只能增加，
不能删除。触发器取并集，不存在“关键词没命中，所以承重图/公式不用读”的覆盖关系。

八条硬规则：

1. **`decision=dropped` 与 `slide_role ∈ {admin, duplicate}` 必须写 `decision_reason`。**
2. **`detail_vision=required` 而没变成 `reviewed`，不许进入写作阶段**——它的字面意思是
   「这一页我判断需要细看但还没看」。反过来，**`reviewed` 必须有 `detail/pNNNN.png` 为证**：
   只查字面的话，把 `required` 改成 `reviewed` 就闭合了整条闸，detail vision 可以一次都没跑过。
3. **`detail_vision=blocked` 或 `blocking` 非空 → 阻断写作阶段**（`--stage writing` 判硬失败）。
   读不可靠就明说 `BLOCKED`，别硬编内容继续。
4. **page card 必须满足 manifest 锁定的摄取轴与公式策略**：`preview-all-trigger-detail` 不接受 skipped/missing；
   `detail-all` 不接受任一页 not-needed；`scan-all` / `scan-index` 都不接受未记录 hit/no-hit
   （只有 `scan-all` 的 hit 额外强制 detail）。`visual-evidence`、复杂图表页、structured 解析 degraded、
   keyword hit（scan-all）、**闸组命中**等触发页都必须把原因写进 `detail_required_by` 并完成 detail。
5. **视觉 reviewed 必须有 `inspection_note`**。批量把枚举改成 reviewed、但不写这一页看到了什么，
   仍然判硬失败。
6. **公式核验逐块闭合**：layout 中的公式有稳定 block ID。策略命中的每块都要绑定当前页 detail provenance，
   保存不可变 `parsed` 与 `verified`；`corrected` 必须说明差异，`unresolved` 必须进入 `blocking`。
7. paired notes + slides 时，slides 的 `visual-evidence/content-delta` 必须写具体 `notes_delta`；
   `figures[]` 里的动作与来源会直接汇入视觉台账，不能在 HTML 阶段另补一份手写清单。
8. `text_status`、`semantic_status`、`semantic_flags` 必须与两个 manifest 的逐页记录一致；
   不能在卡片里把 degraded 改成 ok。字段可按材料合理增补，但上表的语义必须保留。

### 5.3 Evidence index（`<unit>_证据索引.json`）

**由 page cards 确定性生成，不许手写**（手写的索引与卡片必然漂移）：

```bash
python3 scripts/verify_source_manifest.py <各源的 source_manifest.json…> \
  --unit U3 --emit-evidence U3_证据索引.json
```

```json
{
  "daily maximum": [
    {"source": "U3-L08-slides", "anchor": "p.9",
     "page_card": "U3-L08-slides/page-cards/p0009.json",
     "chunk": "chunk-007", "visuals": [], "unresolved": false}
  ],
  "room temperature": [
    {"source": "U3-L08-notes", "anchor": "§3.2",
     "page_card": "U3-L08-notes/page-cards/p0004.json",
     "chunk": "chunk-001", "visuals": [], "unresolved": false}
  ]
}
```

**写作与回溯一律经 evidence index 定点读取。** 为了核查一条论断而重新加载完整 PDF、
完整讲义或全部 page cards ——**禁止**。命中项给的是「哪一份源、哪一页、哪张卡」，
要更细的内容先读该页 `semantic/pNNNN.md` + `layout/pNNNN.json`，需要核对原始抽取时再看
`pages/pNNNN.txt`；涉及图表/空间关系则读 `detail/pNNNN.png`。一次只定点开所需页。

公式块另生成 `formula:pNNNN-fNNN` 检索键，条目携带 `verified_formulas[]`。写作必须优先使用
confirmed/corrected 的 `verified`，不得从原始 parsed 猜修正；unresolved 块不会放行 writing。

### 5.4 子代理的最终消息

**模块 subagent 的最终消息只能返回：**

```text
STATUS=passed
MD=modules/U3/U3_学习笔记.md  HTML=modules/U3/U3_学习版.html
PAGES=119  CHUNKS=17  SECTIONS=9  BLOCKING=0
NOTE=<极短异常说明>
```

单模块的消息不超过约 1,000–1,500 tokens。**完整产物写文件，消息只回路径与统计**——
**禁止在最终消息里返回**完整 Markdown、完整 page cards、大段视觉分析、完整 critic findings、
原始 PDF 页面内容。

## 6. 两本台账，两类事故，互不代替

| 台账 | 关什么 | 谁验 |
|---|---|---|
| **源摄取台账** `<unit>_源摄取台账.json` | **漏页、读取策略未闭合、重复页、过期缓存** | `verify_source_manifest.py`（台账本身）+ `verify_html.py --source-manifest`（成品页对账） |
| **视觉台账** `<unit>_视觉台账.json` | **承重视觉没进成品** | `verify_html.py --visual-manifest` |

**不要把两份台账合并。** 它们的失败模式正交：一份 42 页课件可以「每张承重图都进了成品」
（视觉台账全绿）而 p.26–33 整段没人读过；也可以「每页都被裁决过」（源摄取全绿）
而承重的仿真图一张没嵌。给一本不豁免另一本，两条闸各跑各的。

视觉台账也不手写：`--emit-visual` 只从**已验证 page cards 的 `figures[]`** 汇总；跨页重复 ID
直接失败。候选为 0 也生成 `searched_all_pages=true / visual_candidates=0` 的空收据，证明是逐页分诊后的
空集，不是忘了建台账。`detail/pNNNN.png` 默认只是核验物，**不自动进 HTML**：只有页面本身承载
学习结论/证据、或空间关系必须让读者看见时，才在 `figures[]` 裁决为 embedded/redrawn；仅用于确认
解析异常、OCR 或符号的高清截图留在审计层即可。

源摄取台账由验证器**生成**，不手写：

```bash
python3 scripts/verify_source_manifest.py \
  ingest/U3-L06-slides/source_manifest.json ingest/U3-L07-slides/source_manifest.json \
  ingest/U3-L08-slides/source_manifest.json ingest/U3-L09-slides/source_manifest.json \
  ingest/U3-notes/source_manifest.json \
  --unit U3 --stage writing \
  --source-set U3_source_set.json \
  --expect materials/slides/L06.pdf --expect materials/slides/L07.pdf \
  --expect materials/slides/L08.pdf --expect materials/slides/L09.pdf \
  --expect materials/notes/L08-notes.pdf \
  --emit U3_源摄取台账.json --emit-evidence U3_证据索引.json \
  --emit-visual U3_视觉台账.json \
  --emit-report U3_源摄取覆盖报告.md
```

它逐条查（任一不过即硬失败）：manifest 的源文件 hash 与当前文件一致 · 页数等于 `pdfinfo` 真值 ·
manifest 确实由 `prepare_slides.py` 产出（`generated_by` + `config` 快照）·
页编号集合恰好 `1..P` · 无缺页 / 无重复页 / 无越界页 · chunk 页集合并集恰好 `1..P` ·
chunk 之间无非法重复 · **逐页记的 chunk 归属与 chunk 页集合一致** · 每页有 page card ·
page card 路径不逃出摄取目录 · 每页有裁决 · `dropped`/`admin`/`duplicate` 有理由 ·
`detail_vision=required` 已完成 · **`detail_vision=reviewed` 有对应的 `detail/pNNNN.png` 为证** ·
semantic manifest 的 hash/页数/后端/逐页状态与 source manifest 一致 · structured-all 不是 raw 冒充 ·
三个摄取轴与公式策略存在且逐页闭合 · preview/detail reviewed 有 `inspection_note` · keyword hit 页已 detail 回读 ·
blocked 页阻止写作 · schema version 有效 · `blocking`/`unresolved` 等字段是数组 ·
公式 block ID/parsed/verified/evidence 闭合 · paired notes/slides 的增量关系明确 ·
hash 变化后旧 page card 失效 · 每个派生产物 hash 与 manifest 一致 · detail provenance 匹配当前源/页/DPI ·
**`chunks.json` 在且与 manifest 一致**。
**验不过就不产出台账与证据索引** —— 否则残缺摄取也能出一份看起来正常的「真值」。

`--emit-report` 与台账 / 证据索引一样，**只在零硬失败时生成**。它从 page cards 确定性计算
所有纳入 PDF 源的全局总页数、raw 抽取、semantic 解析、preview reviewed、detail reviewed、
detail 触发闭合、公式块核验、关键词扫描/命中与合同交集；agent
不得在审计散文里另写一套「累计回读 N 页」，也不得把 raw / semantic / preview 页数算进高清 Vision。
报告中的 `reviewed` 仍是受约束的页卡声明，
不是对模型内部注意力的独立证明。

> **新生成/迁移以 `--source-set` 为集合绑定；PDF-only 简单任务至少给双向 `--expect`。** 不给二者时，
> 验证器只能核对「台账自己指名的那个文件」——
> 一份指向自造 `decoy.pdf` 的台账，页数是真的、hash 也是真的，只是不是你要的那份课件的。
> `--expect` 要求预期 PDF 与 manifests 双向一一对应，重复 manifest/源 ID/hash 也会失败；
> `--source-set` 再把 transcript 与角色/版本一起锁住。
> `--detail` 也会先核对源身份：拿另一份 PDF 往这个源的 `detail/` 里写高清图会被当场拒绝。

## 7. 写作、合并与验收

### 7.0 消费闭合：摄取了的内容页必须被用掉

两头的闸各自都绿也堵不住中间：joint verify 保证每页被**摄取**且裁决闭合，`verify_html`
保证考点与标记闭合，「被摄取的内容页有没有被任何正文节**消费**」两头都不管——
**验证了证据存在，不等于证据被消费**。

assemble 之前跑（plan 锁定后即可首跑，写作过程中随时重跑）：

```bash
python3 scripts/check_plan_coverage.py modules/U3/plan.json \
  --manifest ingest/U3-L06-slides/source_manifest.json --manifest … \
  --sections modules/U3/sections \
  --waive "U3-hw4:1-9:hw 类源按题号消费,Ex1-5 分别进 s07/s09/s12" \
  -o modules/U3/U3_消费闭合收据.json
```

内容页判据从 page cards 取（`decision ∈ {expanded, compressed, appendix}` 且
`coverage ∈ {source-content, content-delta}`；visual-evidence 页由视觉台账闸独立闭合）。
悬空且未豁免 → 非零退出，不进 assemble。三条使用纪律：

- **豁免必须带理由并落进收据**——「hw 类源按题号消费」是已知惯例形态（页锚只写
  `hw4 Ex5` 不写页码），豁免理由里要写明题号到节的映射，让人能抽查；
- **让位弃页的接收页是必消费页**：让位时登记的接收页，这里就是那笔账的对账处；
- anchors 的源 id 要与 manifest 完全相同，不认别名；越界页码丢弃。这是一张网，不是证明。

### 7.1 section writer

每节写入**独立文件**（`sections/s4.md`）。writer 只拿本节需要的东西（§2 的角色表），
**不重新通读完整 PDF**。前面各节只以「一句话 gist」形式带入，防跨节重复与口径漂移。

**section 文件就是 writer 的唯一正文断点。** 接到任务先检查最终路径：已存在且不含
`TODO / TBD / FIXME / <!-- draft -->` 的节直接跳过；带 draft 的，末尾有缺失清单就照清单改好整节再存，
没有清单就接着写完。

一节写完整再存盘，一次写完。超过约 2 万字符的节分 2–3 次写：第一次带 `<!-- draft -->`，最后一次删掉
（单次输出有上限，超过会报错，整节要重写）。写完不回读。不另建 checkpoint.md 或别的进度文件。
同一节同一时刻只允许一个活跃 writer。

### 7.2 确定性合并（**不许模型重新生成整份 MD**）

```bash
python3 scripts/assemble_note.py modules/U3/plan.json -o modules/U3/U3_学习笔记.md
```

让主 agent 读完全部 section 再「重新生成」完整 Markdown，等于把整份模块正文搬回主上下文，
而且每读一遍就会顺手再总结一遍。合并是纯搬运：脚本按计划里的 section 顺序拼装，
**查缺节 / 查重复 section id / 查重复标题 / 查同一文件被列两次 / 查未完成标记
（TODO·TBD·FIXME·`<!-- draft -->`，**不带 `\b`** —— 中文流水线里「这里TODO补一段推导」才是常态）**，
**原样保留 section 内容、不做二次总结**。计划里省掉 `title` 时改从正文首个 `##`/`###` 认标题，
否则「两个并行 writer 写重了」这条闸只要不写 title 就整个不跑。`file` / `output` 只许计划目录内的
相对路径。任一项不过就不产出合并结果。

### 7.3 成品验收

```bash
python3 scripts/verify_html.py U3_学习版.html --genre slides --spec-level 1 \
  --source-manifest U3_源摄取台账.json --visual-manifest U3_视觉台账.json \
  --json-report U3_验证报告.json
```

`--source-manifest` 加查：台账自身平（内容页 + 弃页 = 总页数）、页里那一行**等于逐页裁决数出来的真值**、
页锚不得超出真实页数（正文节标题行不参与：它由 `slot_check.py` 按各源自己的页数查）、
台账 `status=blocked` 判死、**空台账（`sources=0` / `pages=0`）判死**——空集不是「全部合格」。
**`--genre slides --spec-level 1` 的新产物不给 `--source-manifest` 即硬失败**；
视觉台账也必须是 `verify_source_manifest.py --emit-visual` 的 schema 2 产物；不给、手写、候选数不符、
或 source hashes 与源摄取台账不一致都硬失败。即使候选为 0 也必须传入生成的空台账。
**单元拆成多页时**（granularity §(d)），每页给一本页台账：从单元台账原样摘本页条目，顶层写
`"subset_of": "<单元>_视觉台账.json"`（同目录单元台账的**裸文件名**，解析后也必须在同一目录），各页台账放在同一目录。
verify 只认 `subset_of`，不解析 `derived_from` 之类的说明文字。verify 拿页卡重算去比**单元台账**，另核：单元台账完整
（每条是对象、id 不重复）、页台账每条与单元台账同 id 条目一字不差、两本 source hashes 相同、同目录里**合格的**同 subset_of
页台账合起来覆盖单元台账（漏分到两页之间的图会被报出来；不合格的兄弟台账不计入、记警告）。参与覆盖的页台账名写进
json 报告的 `visual_subset.pages`：陈旧的页台账也会算进去，编排要核对这份名单等于本单元实际的页。闭包闸只按页台账查本页。
不写 subset_of 的子集台账照旧按整本比，另一页的条目全报「台账里没有」。
`writing_tasks.py settle` 的必备成分检查同理：产物不在 `plan.json` 里时，取同目录里唯一登记了它、且 `unit` 等于文件名页名的
`plan_<页>.json`。slot_check 按页 plan 的 unit 找源集合 / 视觉台账，找不到页自己的那份就用所在单元（模块目录名）的。
`--spec-level 0`（重跑旧产物）降为警告。页里有台账行却没跑 `--genre slides` 时会收到一条警告
（整族闸没跑），但**不自动改档**——那会让旧产物从通过变硬失败。

**正文引语反向核验也在验收段跑**（误引会悄悄加强原文语气，后文论证可能恰好靠它站住）。
`assemble_note.py` 合并后按源集合自动跑一次；下面是单独重跑的写法：

```bash
python3 scripts/body_quote_check.py modules/U3/sections/*.md \
  --ingest ingest/U3-L06-slides --ingest ingest/U3-notes …
```

比对池 = 各源 raw 文本 + page cards 文本字段（乱码源兜底）。非零退出 = 人工裁决点清单：
过往考卷等**不在本模块摄取集的引用源要么补进 `--ingest`、要么逐条留档出处**；writer 修辞
性引号（讽刺/强调）确认后放行；真误引回修正文。裁决记录进 unresolved 或验收散文，
不许无声跳过。

### 7.4 完成状态是验证结果，不是报告措辞

`verify_source_manifest.py --stage writing`、`verify_html.py`、必跑 critic 中任一项非零 / blocked，
这个模块就不算完成，迁移报告只能写
`partial` 或 `blocked`。**「这是项目级既有欠账」只能解释来源，不能把红灯改成绿灯。**
覆盖数字只引用 `--emit-report` 产物；手工散文可以解释差异，但不得另造一套页数。

**判成败只认落盘产物，不认终端显示。** 合同禁 `| tail` 掩码退出码；用固定手法让违规无从发生：verifier 一律按

```bash
python3 scripts/verify_source_manifest.py … > /tmp/verify.log 2>&1; echo EXIT=$?
tail -n 30 /tmp/verify.log
```

先完整落日志、独立回显退出码，之后才允许看日志末尾；判「通过」的依据只能是
`--json-report` / `--emit-report` / 台账这类**落盘产物**里的机器状态字段（`status=passed`、
`hard_failures=0`），不是滚过屏幕的字样。

## 8. 忠实性复核按 section 分块

「忠实性 critic 读取笔记 + 全部源」对 119 页模块不可扩展，所以**逐节**复核：

| 给它什么 | 不给什么 |
|---|---|
| 本 section 正文 | 完整笔记 |
| 本 section **声明的精确源页**（`pages/pNNNN.txt` + 必要时 `detail/pNNNN.png`） | 整份 PDF |
| 对应讲义章节片段 | 完整讲义 |
| evidence index 的相关条目 | 全部 page cards |
| 必要的相邻页小窗口（前后各 1–2 页） | 其他 section |

输出三类：**无源断言 · 来源冲突 · 缺失承重视觉**（各类的范围以 `critic-protocol.md` 为准）。
再由一个**不读取原始页面**的 aggregator 合并 findings（它只读各节的 findings JSON）。

证据包由 `scripts/review_tasks.py` 建：

- 证据和待审正文都按 ≤ 1.8 万字符预切成分片（读文件的工具按 token 截断），每份末尾加一行结束口令，漏读就验收不过。单块超长按空行分段；图（`<svg>` / `<figure>`）整块放，不切开。
- 转述本页正文的辅助节（易错点、要点、关键概念、术语表、总结）以本页正文为源：给本页正文节的对照表（页内序号、节 id、标题、文件），critic 按关键词定点读，不整节通读。

两条不许省：

- **每个正文节都做忠实性复核**，不因为标题带源锚就跳过：脚本只查得了锚对不对，查不了正文有没有塞进源里没有的内容
  （[`critic-protocol.md`](critic-protocol.md)「必跑范围」）。
- 冷读 critic 继续**按 section · 无源 · 干净上下文 · 只返回卡点列表**。

**禁止任何一个 critic 读取「完整 U3 笔记 + 119 页课件 + 完整讲义」。**

## 9. 宿主适配与无 subagent 时的安全退化

角色是**逻辑角色**，各宿主自己映射，**不要凭空发明宿主不支持的工具名**：

| 宿主 | 干净上下文怎么拿 |
|---|---|
| **Codex** | 派 subagent 时 `fork_turns="none"`（不继承主会话历史），输入只给本文件规定的那几样 |
| **Claude Code** | 用 Task/Agent 工具起独立 subagent（天然干净上下文）；工作目录置于项目外可避免自动注入项目 `CLAUDE.md`（冷读 critic 必须这么做） |
| **其他** | 任何「新会话 + 显式输入」的等价隔离都可以 |

**没有干净 subagent 能力时**（单会话宿主）：

1. **不得回退到主 agent 读取完整长 PDF。**
2. 仍按 chunk 顺序处理，每块结果写文件。
3. 每页最终 page card 就是断点，不另建 Markdown checkpoint 复写同一份完成状态。
4. 上下文不足就**停在明确检查点**，报告下一次从哪个 chunk 恢复——不要硬撑到被截断。
5. **每个大型模块在独立的新任务 / 新会话里跑。**
6. 最后跑 `build_index.py` 出总览；它逐页打印验收状态，不需要读正文。
7. **不得暗示未处理的页面已经完成**（台账里它们没有 page card，验证器会当场拦下）。

## 10. 恢复语义

恢复时**只看盘上的产物与收据**，从最早缺的一步继续：

- 不重新 vision 已完成且 hash 未变化的页面（`prepare_slides.py` 打印 `skip ✅`）。
- 逐页判读中途被打断时，照 [`page-audit.md`](page-audit.md) 的协议重跑同一命令。
- writer 中途被打断时，读最终 section 文件：带 `<!-- draft -->` 的照末尾缺失清单改好整节，没有清单就接着写完；
  不因为 self-check 尚未完成就从头重写整节。
- 不因为最终 HTML 缺失就重新摄取全部 PDF——缺的只是出页这一步，前面各步的产物还在。
- 不扫描并重读所有已完成模块的正文：重跑 `build_index.py`，它给每张成品页打印一行验收状态，
  没过的、没找到报告的，就是接下来要做的。
- 输入 PDF 换了版本 → 那一份源的 page cards 全部失效（hash 不符），其余源不受影响。

### 10.1 重派消息模板（必须原样携带，不靠临场手写）

重派消息固定携带，不靠临场手写。writer 模板加「先读最终 section 文件：不带 `<!-- draft -->` 的跳过,
带 draft 的照末尾缺失清单改好整节，没有清单就接着写完」；critic 的派发消息固定为「读 <prompt> 这个文件，照它做，最后只回 DONE」，
要说的都在 `scripts/review_tasks.py` 写的提示词里。续派就是重跑同一命令：做完的（节，读者）跳过，在飞的只打印，不重派；子代理确实停了，
才加 `--reissue "<任务名>"`（见 [`critic-protocol.md`](critic-protocol.md)「派发与验收」）。

## 11. 上下文隔离验收（这是最重要的一层）

做完一个模块（哪怕只是 12–20 页的 pilot）后，逐条核对：

- [ ] 课程 coordinator 的对话里**没有**该模块的原始 PDF 页面
- [ ] coordinator **没有**读取完整模块 Markdown
- [ ] postwrite judge **没有**接收完整模块 PDF
- [ ] section writers **没有**接收完整模块 PDF
- [ ] fidelity critics **没有**接收完整模块 PDF 与完整讲义
- [ ] 子代理最终消息只有路径与统计
- [ ] 页卡逐页写入并验证，任意中断时已完成页仍在最终 page-card 路径
- [ ] 每个 section writer 一节写完整后存最终 section 文件（超过约 2 万字符的节分 2–3 次写，带 draft）
- [ ] 没有两个活跃 writer 同时写同一 section
- [ ] 没有手写 checkpoint 与最终 page card / section 文件双份记账
- [ ] 开始下一个模块时不携带上一模块的页面 / page cards / 完整正文
- [ ] 最终 index 仅凭 course manifest 就能生成
- [ ] 中断后能从指定模块 / chunk 恢复
- [ ] 已完成模块不会被重新 vision
- [ ] 完整模块内容留在磁盘文件里，没有回流 coordinator
- [ ] 完成两个模块后，coordinator 新增的内容**主要是两条路径与统计消息**

> **如果仍观察到「每完成一个模块，coordinator 上下文增长接近旧版的约 40%」，判定这套编排
> 没有生效——不得宣称问题已解决。** 先查三处最常见的回流口：子代理把完整输出写进了最终消息 ·
> coordinator 为了「统一润色」读了模块正文 · critic 拿到了完整笔记加全部源。
