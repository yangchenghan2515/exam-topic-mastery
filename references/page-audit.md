# postwrite-page-audit-v2(**默认 slides 合同**:长语义状态 + 短证据输入 + 细粒度落盘 + 单次模型事务)

> 窗口产物是 `notes.md` / `formula_index.json` / `audit/pNNNN.json`,之后走 `merge_audits.py` → 桥 → `verify_source_manifest.py`。

## 它解决什么

成本病理是**每个 agent 的回合数 × 越来越长的上下文**。本合同把「读证据 → 判断 → 写候选」压成**每批一个全新 judge 子代理、3 次请求**,
一切确定性工作(组包、校验、拆分、原子写、merge、状态更新)交给脚本。

## 七条 invariant

1. **judge 只做一次事务**:读证据包 + 本批图片(同一轮并行 Read)→ Write 一份 `candidate.json` → 停。不跑脚本、不读别的文件、不重渲。
2. **长语义靠 `unit_state.json`,不靠对话历史**:术语表、记号决策、上一批摘要由 judge 在候选里回传增量,脚本合并;下一批的包带它。
3. **证据输入只有本批 + 按需文本前瞻**:本批(≤6 页,由下文 `plan` 预算切)的 semantic/layout/解析层公式/裁剪义务 + 图；普通页不重复发送 raw，只有 semantic 缺失或 manifest 明示解析异常页补归一化 raw；前瞻默认 0，按需显式取后 1–2 页 semantic。基线只给预算内最相关的完整段落。
4. **持久化单元 = 批**:`page_audit_commit.py` 校验 → 拆分 → 原子写 → `merge_audits.py` PASS → 更新状态指针;失败整批回滚到 `.rejected/`,arm 不留半成品。中断最多损失正在生成的一批。
5. **闸一个不少**:merge 仍是权威验证器,桥与 verify 照旧;脚本只把产物摆成它们要的样子,不复制闸逻辑。
6. **编排每源一次派发**:主会话不进批循环(它每次请求都回读整段长上下文)。循环由精简 runner 子代理跑;runner 只看命令短输出与收据,绝不读候选正文。平台不许子代理再往下派时,主会话照 runner 派发件自己跑循环,一次只做一个源。
7. **全局并发**:全局子代理树硬上限 = 6(含等待/嵌套,不含 coordinator);runner 占 2 槽,最多同时 3 个 runner;收窗 PASS 后才补 1 个。超额/不清不派。

## 角色与循环

```
编排(主会话,每源 1 次)
  └─ runner(每源 1 个,源内逐窗串行;Sonnet 即可)          ← 上下文只有 state/receipt 尾行
       └─ 每批:  page_audit_batch.py prepare  → Agent(judge, 3 轮)  → page_audit_batch.py commit
                 ┌ 证据包 packet.md         ┌ candidate.json      ┌ audit/pNNNN.json(evidence sha 本地算)
                 │ + judge 提示(绝对路径)   │ notes_md            │ notes.md(按页节替换/追加)
                 └ + unit_state 摘要        │ formula_decisions[] │ formula_index.json(由 commit 生成)
                                           │ audits[]            │ merge_audits(范围 = arm 已有审计包整段)
                                           └ state_delta         └ unit_state.json(done_pages/next_page/glossary/decisions/last_summary)
  收窗:close_postwrite_window.py(merge → 桥 → verify 一条命令)
```

批大小由 `page_audit_batch.py plan` 按页数、公式、图片与 semantic 字符四个预算确定(边界多半是图片数定的,派发前别按页数估批数)；续跑时给 `--run <RUN>`,已提交的页不再切进批里；默认上限为 **6 页 / 12 条公式 / 8 张图 / 30k 字符**。页窗照抄 `manifest.chunks[].pages`,批是窗内切分；packet 仍以 45k/90k 字符硬闸二次兜底。12 条公式是可靠性上限，不是吞吐目标：公式更多时 judge 易漏 packet 尾部的义务。

## 证据包(`scripts/page_audit_packet.py`)

按顺序:judge 合同摘要(含 schema)→ 源与合同事实 + 图片绝对路径清单 → `unit_state` 有界相关视图 → **基线**(paired 源:《讲义覆盖摘要》按本批标识符给完整段落，默认硬顶 8k 字符;
另从基线页卡的 `claims/notes_delta/gaps` 按标识符重叠拉相关条目)→ 逐页证据(semantic 原样 / raw 的只读归一化视图 / layout 块表 / 解析层公式(`parser_latex` 来源;空 = 只在图上)/ 裁剪义务)→ 文本前瞻。

- **基线 glob 必须排除待测源与同类课件**(`source_id` 相同或含 `-slides-` 的页卡一律跳过)——否则把同类课件的读法喂给 judge。
- 标识符匹配做三件事:数学段去空格(MinerU 把 `T _ { i }` 打散)、希腊字母映射到 LaTeX 名、单字符上下标去花括号(`T_{i}` ≡ `T_i`)。
- 包体量是 v2 成本的主变量;公式密集源的剩余开销在**候选本身**(rows + notes 的输出与回显),不在包。
- **输入预算闸门在 judge 之前 fail closed**:默认 semantic-first；仅 semantic 缺失或 manifest 确定性异常页补归一化 raw。baseline 只取相关完整段，默认 8k 装不下单段就缩批或显式提高；state 只发 done ranges、摘要和有限相关项。总包 90k、分片 45k/550 行，超限报 `PACKET-BLOCKED_OVERSIZE` 并阻断。`packet.json` 记逐页 raw 理由、可加总且 `unattributed=0` 的组件账与图片数；原文件/state 不改。

## judge 输出(`candidate.json`)与硬规则

`candidate.v3` 保留 `batch / notes_md / audits / state_delta`;audit 只写
`formula_decisions[{formula_id,latex_final,unresolved?,diff,not_a_formula?}]`(**`diff` 每条必填,confirmed 也要——写图核对结论**;
误分类块用 `not_a_formula` 声明)、`additions`、
`crop_reads[{block_id,read,visual,desc}]` 与 `page_role`。精确 schema 由 packet 内的合同给出。

- **视觉裁决 `visual`(必填)**:每条 `kind=figure` 的 addition 与每条 `crop_read` 声明
  `embedded` / `redrawn` / `dropped`(四类判据见 [`slides-mode.md`](slides-mode.md) §4;`dropped` 在 desc 写理由)。
  桥原样抄进页卡 `figures[].action`;没声明则落 `unjudged`(摄取放行、写作硬失败),**绝不替判**。

- 一个 `$$` 块对应一条 decision;ID 必须来自本页 packet,final 与 notes 去空白后一致。
- packet 列出的每个公式 ID 至少消费一次；semantic 行内只把关系式升为义务，纯记号引用不重复发送；layout 把相邻独立矩阵式粘成一块时，组包侧先拆成稳定 `-partNN` ID，commit 缺任一 ID 即拒。
- commit 回填 parser provenance/index/crop 路径并推导 verdict/trigger/suspect;无法一一对应就在触碰 arm 前拒绝。
- 旧 candidate.v2 仍可提交,供在飞 judge 与断点恢复。
- paired 源:`coverage_relation ∈ {content-delta, visual-evidence}` 必须写非空 `notes_delta`,指向基线具体条目;**与基线的记号/符号/约定冲突单独成一条**,并在 notes 里以引用块记「跨源记号差」。
- `figure.desc` 只写图注级可见事实(标了什么量、证明哪个结论),不推断图外含义;正文需要的可见符号定义才进 notes。
- `coverage_relation` 枚举按 `source_form`:slides 四值;notes/教材只 `source-content|admin-decorative`。
- **不要重渲、不要 400 DPI 定点核验**——成本主要花在这里;看不清就 `unresolved`,由编排侧补渲。

## 本地事务(`scripts/page_audit_commit.py`)

只接受 active candidate 的 `attempt_id + packet_sha256`;重派换路径，迟到/重复/身份不符拒绝。
v3 先根据 `packet.json` + notes 页节 materialize 出旧下游合同(v2 原样兼容)→ 校验 → 本地确定性规范化（JSON 字符串里的非法未知转义只补一层反斜杠；已给视觉终稿但漏写 corrected diff 时填显式 provenance；`unresolved` 漏原因仍拒；两者均记 receipt）→ `canonicalize_latex_escaping`(整串单层反转义后唯一命中同页 `$$` 才修复并记 receipt;provenance 不改)→ 处理 `not_a_formula` 声明(ID 记为已消费、不产 row/index 条目、留痕 `not_formulas[]` 与收据)
→ `coalesce_rows` → `canonicalize_verdicts`
→ 快照 arm → 写审计包(`evidence.sha256` 本地算;`notes_edits: []`)/ notes(按页节替换)/ index(按页替换)→ `merge_audits.py <arm> <arm 已有审计包整段> --ingest`
→ 非 0 回滚到 `.rejected/`、收据 `status=rejected`;PASS → 更新 `unit_state.json`、收据 `status=committed`。

- **闸只查一致性,不查授权**(扩展闸组前先读):merge 复验的是 `latex_final ∈ notes`、index↔notes 双向覆盖、`confirmed` 要求 `draft == final`,
  **没有一条判据问「这个改动有没有图证授权」**。定点修正脚本做全局替换时,只要 audit/notes/index
  三份副本改得前后一致,改到同窗其他未经图证的页 merge 也拦不住。**任何绕过 judge 的定点修正工具必须自己把作用域限定到目标页**(`## p.N` 页节 + `page == N` 条目)。
- **confirmed 门槛与 `not_a_formula` 同样是软的**:强制声明是 forcing function 不是证明,真正的闸只有异源抽检,合同收紧后要再抽一轮(天花板全文见 CHANGELOG 0.37.0)。

## 页窗与重开已提交批

- **页窗边界照抄 `manifest.chunks[].pages`,不另划。** 摄取时已按体量切好,重划会让页窗与 contact sheet 对不上,`close_postwrite_window.py` 会拒收切开 chunk 的页窗。每窗一个 arm 目录,`notes.md` / `formula_index.json` 只覆盖本窗:`merge_audits.py` 要求 index 每条都有同页审计证据,拿整源的 index 去 merge 一个子窗会失败。
- **后批发现前批读错了,重开前批。** 典型:多页共用同一张图,前一页把记号读错。对那一批重跑 `prepare`(`--reject-reason <写明矛盾的文件>`)→ 派 judge → `commit`;这一窗已收口的,再跑一次收窗命令。不许只在后批的页节里改、把矛盾留在前页的审计包里:审计包是页卡的换证依据,两张卡各自自洽却互相矛盾时,下游没有闸看得出来。

## runner 协议(`scripts/page_audit_batch.py`;派发件模板 `templates/page_audit_runner_brief.md`,必须原样携带)

- **前置条件:本批每页都要有 `detail/pNNNN.png`,每条裁剪义务都要有 crop 文件。** detail 默认按触发**按需**渲染,
  证据包与审计包 `evidence.sha256` 却**每页都要**,这类缺口常见。整源开跑前先补渲:
  `prepare_slides.py <pdf> --out-dir work/ingest/<sid> --source-id <sid> --detail 1-<N>`(`--detail` 只补渲、不碰其余产物)。
  `page_audit_packet.py` 在 prepare 阶段就 `PACKET-FAIL` 并打出补渲命令;缺图漏到 commit 才发现 = 白烧一个 judge。
  **但那只检本批** —— 缺口落在中段时要跑到第 N 批才炸。
  所以**整源开跑前先跑源级体检**,一次拿全补渲页号:`page_audit_batch.py preflight --project <root> --ingest work/ingest/<sid>`(rc=0 齐全 / rc=2 打印页号与命令)。

- `prepare …` 过输入预算闸后生成唯一 attempt/candidate/packet sha 并打印绝对路径提示;`commit …` 只提交 active attempt。`COMMIT-WAIT` 是未落盘，不是拒绝。
- 首批 `prepare`;此后用 `advance … --next-pages …` 在一次调用里提交当前批并准备下一批，末批才单独 `commit`。`advance` 与 `prepare` 的 lookahead 默认都为 0。
- judge 一停就跑 advance / commit,不看它回了什么,收不收由 commit 判。重派前都要重跑 `prepare … --reject-reason <commit_stdout.txt>`，禁止复用旧路径。
- **两种失败分开算**:候选没落盘(`COMMIT-WAIT`)或不是合法 JSON,和证据无关,同模型再派一次,每批只给一次,不占升级名额;其他 `COMMIT-REJECT` 换 Opus 重派一次,再拒就停。一批最多 3 个 judge。起因:有一批 Sonnet 公式数对不上、Opus 又少一个逗号,整源就停了,重跑时第一次就过(课程 B s26-02)。
- Sonnet 首派被拒是常态,Opus 重派即过;频率与拒因形态见 `claude-code-cost-notes.md`。
- **runner 前台同步派 judge(`run_in_background: false`),同一回合里就收到 judge 的 `DONE` 行;禁止 Monitor/sleep/轮询。**
  前台派不是轮询。子代理里后台派等不到唤起,所以派发件模板固定前台同步(细节见 `claude-code-cost-notes.md`)。
  **runner 层空转是 v2 唯一一个能吃掉全部架构收益的失效模式**。
- 同窗第 2 批起 merge 范围自动覆盖前批(index 含前批条目,只验本批会被判「无同页证据」)。

## 完工判据与抽查

- **Codex runner 模型映射**:Sonnet 对应 terra 档、Opus 对应 sol 档,这里不写版本号(用户 2026-11-16 定,防型号更新后映射过时)。Codex 没有档位别名,派发时取 `~/.codex/models_cache.json` 里 `visibility` 为 `list`、slug 以 `-terra` / `-sol` 结尾的版本号最高的一个(版本号按数字逐段比,6.1 > 6 > 5.6)。读不到缓存或没有匹配时,先问用户用哪个型号。
- **完工判据 = page-cards 的 `decision ∈ {appendix, compressed, dropped, expanded}`,不是 `close_receipt.json`
  存在与否**——旧链源本来就没有这个文件,拿它判会把已完工源误判成未完工。骨架卡的 `decision` 恒为 `pending`,所以
  「page-cards 文件数 = 总页数」是常态,按文件数统计进度会得出荒谬结论。
- **`--keyword-receipt`**:`keyword_policy` 非 none(`scan-all` / `scan-index`;后者多见于 quiz / 转录类)的源收窗(`close_postwrite_window.py`)
  必须带,否则桥(`audit_to_pagecards.py`)拒收(`BRIDGE-STOP`)。
- **vision-only 公式义务(`page_audit_packet.py` 已写明,grep「图上独有公式(软义务」可找到)没有任何脚本能验**:packet 的 ID 覆盖闸只管清单里列出的
  公式,judge 漏抄「图上独有、解析层没有」的公式照样 merge PASS。兜底程序:收窗后统计产物 `formula_index.json`
  里 `provenance: "vision-only"` 的行数,与人工抽查图片比对。

## 实测基线

每源收窗后用 `python3 scripts/run_cost.py --session-dir <会话目录> --pages <已裁决页数>` 出分层当量/页
(Claude requestId 去重；Codex 取最后一条累计 token_count 并扣除 cached 重计；工具直方图分类)。
