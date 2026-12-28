# 判例索引：规格已裁决的问题

**用途**：向用户提出任何选择题 / 权衡题之前，先查这张表，再 grep 相关规格文件。
命中的问题**不许重开**——直接执行裁决，并在汇报里引条款。两处都查不到（规格真正沉默）
才允许提问，且提问必须自带一句「已查 closed-questions 与 `<相关规格文件>`，规格沉默」。

**为什么有这张表**：把规格已关闭的问题重新包装成「两个好东西之间的权衡」交给用户选，
不是尊重决定权，而是把编排者该做的检查外包给用户——用户一选，编排者的疏漏就变成了
"用户决定的"，比单纯答错更糟。规格散在十几份 references 里：查一次成本高、提问成本为零，
激励天然指向提问。这张表把查证降到一次 grep，让"先查"成为最省力路径。

**识别特征**：措辞里出现「X vs Y」「保 A 还是保 B」且两边都像好东西时，先停下查规格——
真权衡在规格里通常已有优先级排序（如「完整性 > 单节体量 > 小节数」就是一条现成的排序裁决）。

**收录标准**：只收「规格已有裁决、却被当成开放权衡重新提出过」的问题——实际发生过的
误开才收，不预填想象中的。每条出处 = 文件名 + 可 grep 的原文引文（不用行号，行号会漂移）。
判例只增不删；裁决本身变更时改规格原文，这里跟着更新出处。

| # | 问题形状（你想问用户的那句话） | 裁决 | 出处（文件 + 可 grep 引文） |
|---|---|---|---|
| 1 | "篇幅要不要按分值/时长配平？装不下是压缩还是超预算？" | 完整性 > 单节体量 > 小节数；数量区间是**切分与拆页的信号，不是删减的许可**——装不下就拆节，不是压 | `granularity-spec.md`「完整性 > 单节体量 > 小节数」「数字服从完整性，不是反过来」 |
| 2 | "拆不拆这个单元，会不会影响完整度？" | 完整度差别为零——完整性不是变量，任何切法下都是底线；拆分真正改变的是**小节数上限**（正文小节数 = 时长区间） | `granularity-spec.md`「完整性 > 单节体量 > 小节数」「正文小节数 = 时长区间」 |
| 3 | "exam 版保考点还是保前置/质量底线？" | 不存在此权衡：Exam 继承 Mastery **全部**质量底线一条不打折，只改**深度分配**（`expanded` / `compressed` / `appendix` / `dropped`） | `objective-profiles.md`「继承 Mastery 的**全部**质量底线」「Exam 只改变一件事：深度分配」 |
| 4 | "MinerU 能不能替代 pymupdf4llm 做主读？公式召回高 vs 错误率高，选哪个？" | **有条件晋升，不是二选一**：MinerU 经 `route_parser.py` 收据按文档选入（路由默认允许上传、`--no-cloud` 关，用户 2026-11-02 定），或给 `--semantic-parser mineru` 指定（`auto` 本身不变），选入即**强制配闸组 + Gate C**——`semantic_backend=mineru` 缺闸收据是验证**硬失败**。不许「因为公式召回好就无闸直接用」，也不许「因为 57% 页含 fatal 就整体否决」 | `pdf-parser-evaluation.md`「**不能无闸作为唯一 parsed 来源**」「晋升条件（缺一不可，均已落地）」；上传默认值：`SKILL.md` 底线 2「默认允许把判成 MinerU 的源上传 mineru.net」（用户 2026-11-02 定，CHANGELOG 0.39.22） |
| 5 | "公式核验要逐页 Vision 全查，还是抽检就够？" | 不存在「抽检」这个选项：frame 轴是**不稳定偏差**（同页同构造一对一错），整体正确率高**不能**推断某页安全 —— 逐页闸是必需品。要省的是**Vision 仲裁**而非闸，省法是 `gate-and-dense`（闸响 ∪ 密度达阈），不是降低扫描覆盖 | `pdf-parser-evaluation.md`「逐页闸是必需品，抽检不成立」 |

| 6 | "图页要省 token 的话，是关掉整页 detail，还是保住图的完整核验？" | 不存在此权衡：`figure-crop-trigger` 把**定位/裁剪/解读**拆开——Vision 只看按 bbox 裁出的 crop，核验义务一条不减（每张 qualifying crop 必须被页卡闭合，零闭合硬失败）。整页 detail 降级成兜底通道，**不是被删掉**：覆盖闸 / image-only / 闸响 / worker 追加四条通道照旧强制 | `pdf-ingestion.md`「图轴降价：`visual_policy=figure-crop-trigger`」「整页 detail 从「图页的默认通道」降级成**兜底通道**」 |
| 7 | "覆盖闸的阈值定多少合适？覆盖率 50% 还是中心点？" | 阈值化判据在课件上一律假报，裁决是**零相交**这一条无阈值判据。要提高灵敏度只能先在 gold 上重标，不许拍脑袋调阈值 | `pdf-ingestion.md`「判据是零相交而非覆盖率/中心点」 |

| 8 | "把源 PDF 重编码/压缩后再摄取，它算派生产物吗（`form=derived` / `role=retrieval`）？" | 不算，**不存在此权衡**：`derived` / `retrieval` 专指**派生整理**（复习稿 / 学生笔记 / AI 汇编——二手、可能丢失或改写原意）。重编码是同一份官方文档的低采样版，**内容未变**，故 `form` / `role` / `required` **一律不变**，只重锁 sha256/bytes，并把原始件的 sha256、换件原因、保真度实测证据写进 `authority_notes`。**前置义务**：换件前必须实测保真度（文字层逐字比对、页数/页面尺寸、`pdfimages -list` 的分辨率与张数、差异页逐块渲染比对），证据入 `authority_notes`；证不了就不许换 | `slides-mode.md`「派生整理…二手，可能已丢失或改写原意」「**`role=retrieval` 专指这一行**——原始官方课件…不属于此类」 |

| 9 | "confirmed 的图核声明要全量必填，还是只对含向量/矩阵记号的公式要求（省 output）？" | **全量必填，不存在此权衡**：窄选项实际与全量等价，却多一个「算不算向量记号」的可钻判断边界；全量的 output 增量很小。声明是 forcing function 不是证明——真正的闸只有异源抽检 | `scripts/page_audit_packet.py`「**`diff` 每条 decision 都必填,confirmed 不再豁免**」；`page-audit.md`「强制声明是 forcing function」 |
| 10 | "v2 runner 每窗派一个还是每源派一个？每窗并行更快 vs 每源串行少派发" | **每源一个 runner、源内逐窗逐批串行**，整源末批提交后 `close_postwrite_window.py --arm-root` 收窗一次；并行只在源之间（最多 3 个 runner）。每窗 runner 与 `--arm-root` 整源收窗不兼容：窗未齐时收窗会漏窗或撞半成品窗。 | `SKILL.md`「派 runner(每源一个」；`page-audit.md`「编排每源一次派发」；`slides-mode.md`「每源一个精简 runner」；`templates/page_audit_runner_brief.md`「一个 runner 管一整个源」 |
| 11 | "既然最后都靠 Vision 核对，公式密集源能不能跳过解析器、直接让模型看页图主读？文字层坏、又不许上传的 PDF 呢？" | **不能，没有 vision 主读这一档**。两条理由：①没有解析器给的公式 ID，packet 的 ID 覆盖闸就无从谈起；②`figure-crop-trigger` 要结构化后端给的图块 bbox。公式密集源首选 `--semantic-parser mineru`。必读 PDF 文字层坏、又不许上传时，`route_parser.py --no-cloud` 停机，出路有三条：去掉 `--no-cloud`；在源角色表里写 `required: false`，写作时直接看页图（用户 2026-12-23 批准，精简设计稿 2026-12-23 第 7 节第 4 条）；或用本机版 MinerU，在源角色表里写 `"parser": "mineru-local"`（用户 2026-12-27 批准，分享收尾设计稿 r4 第 1 节；写在角色表里是用户 2026-12-28 定的） | `page-audit.md`「packet 的 ID 覆盖闸只管清单里列出的」；`scripts/prepare_slides.py`「figure-crop-trigger 需要结构化主读」；`scripts/route_parser.py`「三条出路」 |
| 12 | "某页 judge 里 `confirmed` 比例高（或 MinerU 整体正确率高），这页能不能少核、跳过 Vision？" | **不能**。①frame 类错误是不稳定偏差，整体正确率推不出某页安全（#5）；②v2 的 `confirmed` 也要强制图核声明（#9）；③`confirmed` 比例要 judge 读完才知道，拿它决定「读不读」是循环。省钱只有 `--max-formulas` 合批（2026-11-16 单源对照省 11.6%，N=1，默认不改，见 `pdf-parser-evaluation.md`）；`gate-and-dense` 在 v2 里不缩 judge 范围（见 `pdf-ingestion.md` Gate C 小节）。 | `pdf-parser-evaluation.md`「逐页闸是必需品」；`scripts/page_audit_packet.py`「confirmed 不再豁免」 |
| 13 | "能不能按页类型逐页分流解析器（纯文字页 pymupdf4llm、公式页 MinerU），平衡成本与召回？" | **不做自动逐页混合，路由是文档级二选一；要做须先评估**（规格原文是「不做**未经评估的**逐页自动混合」）。现有数据不支持：①MinerU 的收益（公式召回）和成本（公式块更多更细 → pw2 `plan` 按每批 ≤12 式切 → 批碎，judge 会话与费用都上涨）落在同一批公式页，分流省不了 judge（推断：纯文字页没有公式块，不受切批影响）；②MinerU 差于 pymupdf 的页型不集中，且都被闸组或 Gate C 覆盖。**别混淆已是页级的轴**：Gate C 的仲裁义务、`figure-crop-trigger` 的裁剪触发本来就按页/块定。想省成本可调大 `--max-formulas` 合批（2026-11-16 单源对照省 11.6%，N=1，默认不改） | `pdf-ingestion.md`「路由是**文档级二选一**」 |
| 14 | "引语核验要不要容忍缩写（They're / are、can't / cannot）或公式写法（`\(y_k\)` / `yk`）的差异？" | **不容忍**：只抹平排版差异，按页、按整词比对；缩写、写法、符号的改动判找不到，含公式的引语转人工。放宽归一化每次只补一种形态（0.39.8–0.39.11 四版各漏一类误引） | `scripts/body_quote_check.py`「归一化只抹平排版差异」 |
| 15 | "源图图注里的公式写 Unicode（或 `<sub>`）还是 `\(…\)`？" | **看行首，不是二选一**：`![…](…)` 图片行的图注走 `inline()`，写 `\(…\)`，照常渲染成 MathML；写进去的 `<sub>` 等标签会被转义成字面文字。只有 `<figure>`/`<figcaption>` 这类以 `<` 开头的透传行不渲染公式，那里的简单式子才用 Unicode（课程 F U5/U6 图注 29 处单 `$`：简报按透传行规则让写 Unicode 或 `<sub>`） | `md-note-spec.md`「以 `<` 开头的行走 raw 透传通道」「`![…](…)` 图片行不在此列」 |
| 16 | "一份课件跨两章 / 只有讲义没课件的章，EU 按什么分讲？按课件文件还是按章？" | **按章，不按课件文件**：课件跨两章的按章拆开；讲义里有、课件没讲或只带过的章单算一讲。并进相邻一讲会让那一讲的 EU 超过「每讲 1–3 条」。课程 A 2026-10-25 与 课程 B 都这么裁过，10-26 流程缺口报告记为两个项目反复重提的开放问题 | `planning-spec.md`「「讲」按章划分，不按课件文件」「每讲 1–3 条」 |
| 17 | "每讲 4–6 题与备考版每个（考点, 动作）至少一题冲突，保题数还是保覆盖？" | **不存在此权衡**：4–6 是配比提示，`check_learning_spec` 超出只警告；（考点, 动作）覆盖是 FAIL 级硬规则（`check_learning_spec --exam-map`、`verify_html --exam-map` 同一口径）。超出的题用题组归并，题组算一道题号；3C 时多出的子题放进 `## 📝 练习`。排序依据是「完整性 > 单节体量」 | `planning-spec.md`「`check_learning_spec` 超出只警告」「题组算一道题号」；`scripts/check_learning_spec.py`「每讲 4–6 题按题号数(题组算一道」；`granularity-spec.md`「完整性 > 单节体量 > 小节数」 |
