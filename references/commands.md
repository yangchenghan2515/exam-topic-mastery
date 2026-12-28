# 命令全集

## 阶段 → 脚本

| 阶段 | 脚本 |
|---|---|
| 安装 | `bootstrap.py` 建 `.venv` 装依赖 |
| 目标模式 | `resolve_objective.py` 定学习版还是备考版,扫历年真题 |
| 1 获取媒体 | `fetch_media.py` 下载直链 |
| 2 转写 | `transcribe.py` 音视频 → 逐字稿 |
| 3 摄取 PDF | `slice_by_toc.py` 整本讲义裁到本单元 · `lock_source_set.py` 锁源集合 · `route_parser.py` 给每份 PDF 定解析器 · `prepare_slides.py` 拆页、解析、渲染、分块;它调用 `parse_pdf.py`(解析适配)、`mineru_client.py`(MinerU 云端)、`semantic_gates.py`(解析质量闸) · `scan_keywords.py` 关键词扫描(只有锁了词表的旧项目用) |
| 3 逐页核对 | `page_audit_batch.py` 切批、备料、提交;它调用 `page_audit_packet.py`(拼证据包)、`page_audit_commit.py`(校验并落盘) · `close_postwrite_window.py` 整源收口;它调用 `merge_audits.py`(合并核对)、`audit_to_pagecards.py`(转成页卡,也管 `--route`) · `commit_page_card.py` 手写页卡的提交 · `verify_source_manifest.py` 源摄取台账验收 |
| 3⓪E 历年考题 | `check_exam_json.py` 逐题提取对原卷 |
| 3A / 3B 规划 | `check_learning_spec.py` 学习规格的格式与考点覆盖 · `check_plan_structure.py` 计划的结构 · `check_plan_coverage.py` 每个内容页都有节用到 |
| 3C 写作 | `stage_figures.py` 备好要嵌的图 · `section_packet.py` 每份任务的证据包 · `writing_tasks.py` 派发与验收 · `slot_check.py` 每节必备成分 · `assemble_note.py` 合并各节 · `body_quote_check.py` 英文引语对原文 · `svg_sheet.py` 自绘图总览 |
| 4 出网页 | `md_to_fragments.py` MD → 片段 · `build_html.py` 片段 → 网页 · `build_index.py` 总览页 · `verify_html.py` 网页验收 |
| 5 核对与冷读 | `review_tasks.py` 忠实性、冷读、整篇核对 · `review_exam_tasks.py` 备考检查 · `review_summary.py` 汇总、处置清单、对账 · `cold_reader_gemini.py` 跨厂商冷读的调用脚本,只由 `review_tasks.py` 起 |
| 课程模式 | `fetch_captions.py` 抓字幕 · `clean_srt.py` 清洗字幕 · `course_jobs.py` 生成每讲任务书 · `add_course_nav.py` 加导航和跨讲链接 |
| 旧页面升级 | `enable_learning_records.py` 补学习记录 · `upgrade_study_interactions.py` 换成现行交互层 |
| 查花费 | `run_cost.py` 按会话记录算用量 |
| 公用,不直接跑 | `dispatch.py` 派发台账 · `note_sections.py` 切正文节 · `lang.py` 输出语言:词表、页面字样、文件名后缀 |

下面是第 3 步(①–⑤,postwrite 默认路径)和第 5 步(⑥)的命令。

> 2026-12-23 自 SKILL.md 第 3 步逐字迁入(只把重复的并发预算两行换成指针)。SKILL.md 正文只留每段一行和入口命令;逐条参数、注释、单窗手工等价命令看这里。

```bash
# ① 锁源 + 摄取(共用前段)
python3 scripts/lock_source_set.py <unit>_source_roles.json -o <unit>_source_set.json
.venv/bin/python scripts/route_parser.py <各单元 source_set.json…> [--no-cloud] -o parser_route.json  # 全课一次;默认允许上传 MinerU;prepare 加 --route parser_route.json
.venv/bin/python scripts/prepare_slides.py <pdf> --out-dir <work>/ingest/<source-id> \
  --source-id <source-id> --source-form slides --source-set <unit>_source_set.json \
  --primary-reader pymupdf4llm --semantic-policy structured-all \
  --visual-policy preview-all-trigger-detail --formula-review-policy uncertain-only \
  --keyword-policy none --chunk-pages 8
python3 scripts/verify_source_manifest.py --formula-ledger <work>/ingest/<source-id>/source_manifest.json
# ② 路由:rc=0 走 postwrite;rc=3 = 整窗没有文字,写作时直接看页图(页卡手写,做法见输出);rc=2 = 页号不在 manifest 或摄取合同不合法,派发前就拦住
#    注:判据是 rc,不是打印字样;rc=0 后走下面的 v2 三步。
python3 scripts/audit_to_pagecards.py --ingest <work>/ingest/<source-id> --pages <start>-<end> --route
# ②bis 前置体检:v2 要求本源每页都有 detail 整页图、每条裁剪义务都有 crop 文件
python3 scripts/page_audit_batch.py preflight --project <项目根> --ingest work/ingest/<source-id>   # rc=2 时打印补渲页号与命令
.venv/bin/python scripts/prepare_slides.py <pdf> --out-dir <work>/ingest/<source-id> --source-id <source-id> --detail 1-<N>
# ③ 派 runner(每源一个;Sonnet 即可;Codex 映射见 page-audit.md「完工判据与抽查」),
#    派发件照抄 templates/page_audit_runner_brief.md 填空,每批三步:
#    并发见 SKILL.md「批量与并行」。
#    平台不许子代理再往下派时,主会话照派发件自己跑,一次一个源。judge 被拒怎么重派见派发件「每批」第 3 步。
#      先 plan 自适应切批;首批 prepare → Agent(judge, 全新子代理, 一次事务) → advance(提交并准备下批);末批 commit
python3 scripts/page_audit_batch.py plan --project <项目根> --ingest work/ingest/<source-id> --pages <S>-<E> --run <work>/pw2/<source-id>   # 已提交的页不再切进批里
python3 scripts/page_audit_batch.py prepare --run <work>/pw2/<source-id> --pages <S>-<E> \
  --project <项目根> --ingest work/ingest/<source-id> --unit <unit> \
  [--baseline work/<unit>_讲义覆盖摘要.md] [--baseline-cards "work/ingest/<unit>-[ne]*/page-cards/p*.json"] [--lookahead 0|1|2]
#      ↑ 提示原样派 judge:读包+图 → Write active attempt 的精简 candidate.v3 → 停;packet 公式 ID 必须全消费,并列多式预拆稳定 part ID
#      输入闸:semantic-first;仅缺失/解析异常页补 raw;baseline 完整段默认 8k 硬顶;lookahead 默认 0,按需 1-2。
#      整批 90k/单节 45k 超限即 PACKET-BLOCKED_OVERSIZE;packet.json 记 raw 理由、闭合组件账与图片数。
python3 scripts/page_audit_batch.py commit --run <work>/pw2/<source-id> --pages <S>-<E> \
  --arm <work>/postwrite/<source-id>/w<窗> --ingest <绝对>/work/ingest/<source-id>
#      ↑ 非末批改用 advance --next-pages <NS>-<NE>,一次完成当前 commit + 下一批 prepare,少一轮 runner 编排
#      ↑ 只接受 active attempt;v3 由 packet meta 回填旧下游合同(v2 兼容);迟到/身份不符拒绝;
#        唯一匹配的 LaTeX 过转义本地修复 → 原子写 → merge PASS → 更新 state;失败回滚
# ④ 收口(编排侧):整源一条命令 = 每窗 merge → 桥 → 源级 verify;闸一个不少,不做 git
python3 scripts/close_postwrite_window.py --ingest <work>/ingest/<source-id> --arm-root <work>/postwrite/<source-id> \
  [--keyword-receipt <ingest>/keyword_receipt.json] [--paired-notes] --verify --emit-visual <unit>_视觉台账.json
#    单窗手工等价(排障时用):
python3 scripts/merge_audits.py <arm 输出目录> <start>-<end> --ingest <work>/ingest/<source-id>  # 确定性权威验证器;PASS 才算交付;漏 --ingest 则 evidence hash 不验
python3 scripts/audit_to_pagecards.py --ingest <work>/ingest/<source-id> \
  --arm <arm 输出目录> --pages <start>-<end> \
  [--keyword-receipt <ingest>/keyword_receipt.json] [--paired-notes]              # 审计包 → 合法 page cards
# ⑤ 写作前验收 + 写作链(共用后段)
python3 scripts/verify_source_manifest.py <各源 source_manifest.json…> \
  --unit <unit> --stage writing --source-set <unit>_source_set.json \
  [--keyword-receipt <每份收据>…] --expect <每份原始 PDF>… \
  --emit <unit>_源摄取台账.json --emit-evidence <unit>_证据索引.json \
  --emit-visual <unit>_视觉台账.json --emit-report <unit>_源摄取覆盖报告.md
.venv/bin/python scripts/stage_figures.py --project <根> --unit <unit>   # 写作前:embedded 源图拷进 figures/
#   只嵌裁剪图,不嵌整页截图。rc=2 = 有 embedded 视觉缺裁剪图,按页列在 work/jobs/<unit>-figure_crops.md:
#   派一个 Sonnet 子代理照清单「写框」一节写 modules/<unit>/figure_crops.json → 重跑本条到 rc=0 → 另派一个 Sonnet 照「复看」一节逐张看
#   → 不过的改框重切再看,最多两轮,还不过的编排自己看。写框的人不复看:切掉坐标轴、把两张不同的图写成同一张,都不报错。写作者回报(`settle` 会打印,也在收据的 `report` 字段)里点名要重切的也在 figure_crops.json 写框,重跑本条
# 写作:证据包 → 发任务 → 派子代理(派法见 SKILL.md 第 5 步「派发循环」,和它不同的四处见 3C 段)→ 点名验收
python3 scripts/section_packet.py --project <根> --unit <unit> --sections s13,s14              # → work/jobs/<unit>-s13_s14.packet.md
python3 scripts/writing_tasks.py emit --project <根> --jobs work/jobs/<unit>-s13_s14.md … [--pool 6]   # 打印 TASK 行;rc 同 ⑥
python3 scripts/writing_tasks.py settle --project <根> work/jobs/<unit>-s13_s14.md …            # 子代理回了 DONE 就点名验收,看打印的回报;再重跑上一条补位
#    子代理停了或死了:先确认它已经停掉,再给 emit 加 --reissue work/jobs/<unit>-s13_s14.md;用了 --receipt 的,补位的 emit 和 settle 都要给同一个,漏写会把同一份任务书再派一遍
python3 scripts/check_plan_coverage.py modules/<unit>/plan.json \
  --manifest <各源 source_manifest.json>… --sections modules/<unit>/sections -o <unit>_消费闭合收据.json
python3 scripts/assemble_note.py modules/<unit>/plan.json -o <unit>_学习笔记.md
#   合并前对 plan 里带 tier 的正文节逐节过 slot_check(必备成分 / 视觉载体 / 可见文本),没过不合并;
#   确需放行 --allow-slot-miss "<理由>"。没写 outputs 声明的任务书也在这里被核到(审核 B-3)
#   合并后自动跑一次引语核对,找不到的英文引语逐条裁决(改正文,或留档写明出处);改完只想重核引语时单独跑:
python3 scripts/body_quote_check.py modules/<unit>/sections/*.md --source-set <unit>_source_set.json
# 交付前看一遍自绘图:每张图单独隔离,拼成一页总览(直接拼会互相改样式,好图看着像画坏)
python3 scripts/svg_sheet.py <总览.html> modules/<unit>/sections/*.md   # 打印张数和截图窗口的大小
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --disable-gpu --user-data-dir=<临时目录> \
  --virtual-time-budget=8000 --window-size=<上一条打印的> --screenshot=<总览.png 绝对路径> "file://<总览.html 绝对路径>"
# ⑥ 核对与冷读(SKILL.md 第 5 步):脚本只生成任务、验收结果,子代理由当前会话派
python3 scripts/review_tasks.py scope --project <根> --init                     # 范围表 work/critic/scope.json,只改这张表
python3 scripts/review_tasks.py faith --project <根> --run round1 [--keys U1a:s14 …] [--pool 6]   # 冷读把 faith 换成 cold;打印 TASK 行
#    → 一条消息里并行派 TASK 列的子代理,派发消息固定为「读 <prompt> 这个文件,照它做,最后只回 DONE」
python3 scripts/review_tasks.py settle --project <根> --run round1 "faith U1a:s14 r1"   # 每交回一个就验收一个,再重跑上一条补位,直到 rc=0
#    rc:0 全部完成 / 3 还有没做完的 / 1 有任务失败满 3 次 / 2 参数或材料不对,没有派
#    子代理停了或死了:上一条加 --reissue "faith U1a:s14 r1";只看证据包不派发:加 --bundle-only
python3 scripts/review_tasks.py xcold --project <根> --run round1        # 跨厂商冷读,放后台;rc:0 做完 / 1 有没做成的 / 2 没过闸,没发 / 4 额度用完
python3 scripts/review_tasks.py check-caller <调用脚本> --model <型号>    # 用自造材料核一份调用脚本
python3 scripts/review_tasks.py note --md <笔记.md> --source <字幕.srt> [--source <课件文字>]   # 单篇、课程模式;settle 用 --md 代替 --project
python3 scripts/review_exam_tasks.py build --project <根> [--run round1]            # 备考检查:建材料(渲染页图要 pdftoppm);盲做 blind-<页> 默认全部页
python3 scripts/review_exam_tasks.py emit --project <根> [任务 …]                   # 同一个循环,验收用 review_exam_tasks.py settle --project <根> <任务>
python3 scripts/review_summary.py aggregate --project <根> --run round1           # 汇总 → issues 出处置清单 → 处置 → reconcile 对账
```

课程模式不走上面这条链：每讲的计划和写作任务书由 `course_jobs.py plan` / `write` 生成，命令见 [`course-bilingual-mode.md`](course-bilingual-mode.md)「流水线」末段。
