# 产物 JSON 字段通例与源角色（踩坑事实）

> 读任何产物 JSON、填源角色表之前先读这份。

## 产物 JSON 的字段通例（2026-08-12；已踩四次）

读该 skill 任何产物 JSON 前，**先 `print(list(obj))` dump 顶层 keys，别按名字猜结构**。它的通例与直觉相反：

> **裸名（`pages` / `warnings` / `hard_failures`）一律是 int 计数，明细在配套的另一个键（`page_index` / `per_page` / `*_messages`）。遇到没见过的产物 JSON，先假设它也这样。**

- `source_manifest.json`：`pages` 是**页数(int)**；逐页记录在 **`page_index`**（每行含 `page / text_status / semantic_status / semantic_flags / detail_candidates / formula_blocks / layout_json / preview`）。摄取合同锁在顶层 `config`（`source_form / visual_policy / keyword_policy / formula_review_policy / commit_granularity / formula_locator_policy`）。
- `keyword_receipt.json`：逐页命中在 **`per_page`**，没有 `pages` 键。
- `verify_html.py --json-report` 的验证报告：`warnings` / `hard_failures` 是**计数(int)**，文案在 **`warning_messages`** / **`error_messages`**；`status` 有三种：`"passed"`、`"passed_unreviewed"`（脚本检查过了，忠实性没查够，不算完成）、`"failed"`；**没有** `passed` 布尔键。`faithfulness` 记查过几节：`total` / `checked` 是计数，`changed`（核对之后又改过）/ `unchecked`（没查够）是节标题。`text_sha256` 是验收那一刻的正文文字版本，`build_index.py` 出总览时拿它看验收后又改过没有。
- `page-cards/pNNNN.json` **存在 ≠ 这一页做过**：旧项目的摄取前置给每页铺过**骨架卡**，那里「文件数 = 总页数」是常态。
  判据是 `decision in {appendix, compressed, dropped, expanded}`；骨架卡的 `decision` 与 `coverage_relation` 都是
  `"pending"`。按文件数统计进度会得出「全部完工」这种荒谬结论（2026-08-29 课程 F 实测踩过，
  1089/1089 全绿其实只做了 487）。同理，`generated_by == "audit_to_pagecards.py"` 只区分**新链派生卡 vs legacy 卡**，
  与「做没做完」无关——一个源里两者混存是合法状态（混合源已验证可一起过闸）。
- `modules/<册>/plan.json`：`sections` 是**混装数组**——`front` / `takeaways` / `concepts` / `pitfalls` / `exercises` / `summary` / `quiz` / `todo` 只有 `{id, file, role}`，**只有正文节（s01…）才有** `title` / `tier` / `goal` / `difficulty_ledger` / `compress` / `visuals`。直接 `s['title']` 遍历必 `KeyError`（2026-08-12 S6 实测）；要正文节就按 `tier` 或 `id` 前缀过滤。同文件的 `page_mapping` 是**汇总字典**（`total_content_pages` / `placed_in_sections` / `reference_pages` / `waived` / `method`），**不是逐页归属表**——查某页归哪节只能扫各节的 `anchors`。

**anchors 解析只有一个函数**：`section_packet.anchor_pages(text)` 返回 `[(源 id, 页)]`，证据包、`check_plan_structure`、`check_plan_coverage` 都调它（0.39.29 起）。源 id 要写全，不认别名；以前 `check_plan_coverage` 的别名表与 `resolve_source*` 已删，别再按旧签名调。

这是跨项目的 schema 事实，所以写在 skill 里。

权威定义在本 skill 的 `scripts/verify_source_manifest.py`（`check_card` 读的就是这些字段）。

## 源角色：`role` 是标签，`required` 才是开关（2026-08-24，课程 F 实测）

**`required` 布尔是进闭包的唯一开关；`role` 只是给人看的语义标签。** 全链只有
`lock_source_set.py:89`（`"required": item.get("required", role == "source-core")`）读 role，
用途仅是给 required 设默认值（例外：`slot_check.py` 的页码上界只取 `role=source-core` 的 PDF）；`closure` / `retrieval` 这两个值在验证器里**零消费**。两层解耦：
`role=exam` 显式写 `required:true` 照样进闭包，`role=source-core` 写 `required:false` 照样排除。

填表问两次，答案**不能互相推导**：① 这份材料定不定义课程正式覆盖范围 → `role`
（`source-core` 进权威覆盖集 B=B_notes∪B_slides；`closure` 补闭包不定范围；`retrieval` **仅指派生产物**；`exam` 考试材料）；
② 要不要逐份机器验收 → `required`。

**最容易犯的错：拿表里现存的 `role` 值当分类依据。** 旧标签是上一次判断的**输出**，不是这一次的**输入**。
课程 F 一轮里栽两次：㈠ 看到 22 份转录稿标 `closure` 就以为"按设计不该进闭包"，其实那标签是上一轮自己随手写的，
后果是全部转录稿在任何机器闸外、还被汇报成"按需取"（把损失说成了功能）；㈡ 按 `role == 'exam'` 批量撤源，
把 8 份随堂 quiz 和 8 份真题一起撤了——标签相同、性质完全不同。**每次回到材料本身重判**：是不是本课官方、
什么信息形态、这门课实际拥有什么组合。判真题看**有没有年份/题号/分值**（`objective-profiles.md §5`，
可跑 `resolve_objective.py` 定夺）：满足的走 E 层考点图谱、不进源表；随堂测不满足，留源表作 `closure+required`。
`retrieval` 的"内容必须回溯原始源"挂在**派生产物**那一行，**原始官方课件不适用**——别拿它当"太长/没考过所以不摄取"的理由
（`planning-spec.md:84`：「历年没考过」不得作为舍弃的唯一理由；体量只进 3B 压缩台账）。

三条连带约束：`required` 只能给 PDF 或 transcript（其他类型拒锁）；合同强度按形态分档——required PDF 买到
**逐页裁决台账**，required transcript 只锁 hash 与规模（旧项目锁了词表的，另查全文关键词扫描收据），同一个 `required=true` 不是一个量级。

权威定义在 `scripts/lock_source_set.py`、`scripts/verify_source_manifest.py` 的 `check_source_set_bijection`
与 `references/slides-mode.md §3`。
