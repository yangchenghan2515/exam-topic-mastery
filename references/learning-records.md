# 课程级学习记录合同

本文是多页 Study Pages 的「没搞懂 / 批注 / 荧光重点」持久化事实源。目标是保留纯静态、`file://` 可离线的 HTML,同时把学习过程写进可备份、可统计的普通 JSON。

## 课程级边界

- 一个总览 / 一门课只用**一份**记录文件。不得按模块、讲次或 HTML 页分库。
- 总览与所有子页使用同一 `data-project`;每页 `data-page` 唯一。文件句柄以 `data-project` 作 IndexedDB 键,因此任一页授权一次后,同课程其他页自动恢复。
- 不同课程使用不同 `data-project` 与不同 JSON,禁止串库。

## 目录与初始化

课程总览位于 `<course-root>/studypages/index.html` 时,记录库位于:

```text
<course-root>/
├── studypages/
│   ├── index.html
│   └── notes/*.html
└── learning-data/
    └── learning-records.json
```

`build_index.py` 负责初始化。规则:

1. `learning-data/` 不存在就创建。
2. 无记录文件就创建 `learning-records.json`;可用 `course.learning_records_file` 改文件名,但只允许单个文件名,不接受路径穿越。嵌套输出目录若课程根不在 `index.html` 同级，可用相对 `course.learning_records_dir` 显式指定唯一记录目录（例如 `../../learning-data`），避免同一课程被误拆成两份库。
3. 目录中若已有唯一一份 `*learning-records.json`,复用它;这兼容早期的 `<course>-learning-records.json` 命名。
4. 已有文件只校验 `project/schema/pages/events`,**绝不覆盖、清空或重建**。`project` 与课程不符时必须停机。

初始结构:

```json
{
  "schema": 1,
  "project": "course-slug",
  "created_at": "ISO-8601 UTC",
  "updated_at": "ISO-8601 UTC",
  "pages": {},
  "events": []
}
```

## 浏览器权限与交互

- HTML 不得凭已知路径静默取得本地文件写权;首次必须由用户点击「连接学习记录文件」并选中课程 JSON。这是浏览器安全边界,不得伪装成全自动。
- 已授权句柄存入 IndexedDB;同 `data-project` 的页面恢复它。浏览器重新要求权限时,在任意一页恢复一次即可。
- 标记在浏览器里每页存一份:`mtsn-marks-page:<project>:<page>`。页面重建后对不上位置的标记移到 `mtsn-marks-lost:<project>`(按页分),列在右侧「📦 旧标记」面板,可导出、可删,原文改回来就自动归位。旧版页面把全课的标记存在公共键 `mtsn-marks:<project>` 里;新版页面打开时把其中本页的部分合并过来,存好以后才从公共键里拿掉。
- localStorage 始终是即时 UI 缓存和失败兜底。文件未连接、权限被收回或 JSON 异常时,批注仍必须可用,且页面必须明示「未写入文件」。
- 未连接 / 错误时展开记录面板;成功后自动缩成不遮挡阅读的小按钮;悬停 / 聚焦时展开,保存中给低调状态,错误自动重新展开。
- 正常「没搞懂」与荧光新增 / 替换 / 删除立即排队写入;批注输入合并防抖,停止输入或失焦时落盘。不得每个按键追加一条事件。

## 数据语义

- `pages[page].blocks` 是当前状态快照,供「现在哪里薄弱」统计。页面稳定键不得随文件名/导航改动而变化；确有改名时，在 manifest 该 lecture 中写 `page_restore_aliases`。用户重新连接记录 JSON 后，运行时只把旧键中能按 `quote` 精确定位的正文荧光**合并**到新键，保留现有标记、不迁移无法安全定位的内容；恢复事件记为 `page_snapshot_restored`。
- 对不上位置的旧标记不在 `blocks` 里,原样写在 `pages[page].lost_marks`(键的形状同 localStorage,`t` = 当时标在哪一段)。统计薄弱点只读 `blocks`。
- `events` 是变更历史,至少区分 `page_snapshot_synced` / `confusion_marked` / `confusion_resolved` / `note_created` / `note_updated` / `note_deleted` / `highlight_added` / `highlight_removed`。颜色替换表现为旧区间删除 + 新区间新增；荧光事件用 `surface: content|note` 区分正文与批注阅览卡。
- 每个块至少记录 `block_key / section_id / section_title / block_type / snippet / source_refs`;快照再记 `confused / note / highlights / note_highlights / first_seen_at / updated_at`。两类 highlight 均至少含 `id / color / quote / start / end / created_at`；各自区间不得重叠。`highlights` 锚定正文，`note_highlights` 锚定批注阅览态可见文本。
- **分析口径（真实学习者遥测,用户 2026-07-30 裁定）**:三类标记**都属于"理解难度信号"**——没搞懂 = 显式卡点;批注 = 需要加工才能消化的位置;荧光重点 = 有理解成本、须回读的位置。与模型冷读(B1–B6)对比"真人卡点 vs 模型卡点是否同分布"时**分层取阈,不合并成一个桶**:严格层 = 仅 confusion;中间层 = confusion + note;宽层 = 全部三类。荧光保留 `color/surface` 维度单独可切——它混入"考点重要性"成分,分层保留才能事后把「难」与「重要」拆开检验,合并了就拆不开了。
- `note` 始终保存用户输入的原始纯文本（可含 LaTeX delimiters）；阅览模式派生的 MathML / HTML 不进快照、不进事件。页面不得为了让公式渲染成功而自动修正并回写 `note`。
- 写入前必须重读文件并按 `pages[PAGE]` 合并;同源多页有 Web Locks 时必须串行化,降低并发覆盖。

## 验收

- 课程根有且只有一份指定记录 JSON,已有数据在重建总览后字节不变。
- 所有子页 `data-project` 一致、`data-page` 唯一,并内联记录运行时;只有个别页有而其他页没有属于迁移失败。
- 任一页首次连接后,另一页能自动恢复同一文件;标记、解除、批注创建 / 修改 / 删除、正文或批注荧光新增 / 换色 / 擦除后 JSON 同时更新快照和事件。
- 记录面板成功后自动收起,不遮挡正文;错误不得静默。

## 既有页面迁移

迁移旧 Study Pages 时,只补运行时和必要标记,不重写学习内容。没有记录面板的页运行
`python3 scripts/enable_learning_records.py <page1.html> <page2.html> ...`;
它插入记录面板,并一起换成当前的交互层(记录运行时和标记脚本必须同一版,不然记录文件会一直记成空的)。已启用页面会安全跳过,缺少关键锚点则失败、文件不动,而不是猜测改写。

若页面已经启用记录层但交互版本较旧，再运行
`python3 scripts/upgrade_study_interactions.py <page1.html> <page2.html> ...`。该脚本从当前 `base.html` 提取学习标记 CSS / JS，内联当前批注 LaTeX 阅览运行时，并替换为当前 `learning-records-runtime.js`;可重复运行且不改正文或批注记录。

标记存在浏览器里,不在 HTML 里:升级不改 `data-project` / `data-page`,升级后的页面第一次打开时,自己把公共键里本页的标记合并过来,对不上位置的进「旧标记」。两件事要留意:

- 升级或重建讲页以后,重跑 `build_index.py`。旧总览页只读公共键,数不到新版讲页的标记,也不报错。
- 留旧版页面当备份时,先改它 `<body>` 上的 `data-page`(加个「-备份」后缀)。本机打开的页面共用一份浏览器存储:旧版页面一载入就把公共键里对不上它正文的标记删掉,在它上面做的标记会并进新版,在新版删掉的标记也可能跟着回来。

### 改 base.html 后同步存量页

1. 找还是旧存储的页：`grep -rl 'mtsn-marks:' <放学习页的目录> --include='*.html' | tr '\n' '\0' | xargs -0 grep -L 'mtsn-marks-page:'`。以后只改交互、不改存储时，比版本戳 `MTSN_STUDY_INTERACTIONS_V<n>`；直接构建出来的页没有戳。备份、worktree、`work/`、`preview/` 里的副本不要升级；冲刺页（`*_冲刺复习版.html`）由 last-minute-exam-prep 重建，也不用这个脚本；`index.html` 重跑 `build_index.py`。
2. 没有记录面板（`id="recordFileDock"`）的是更老的页：跑 `enable_learning_records.py`，它会一起升级；直接 upgrade 会报「缺学习记录面板」。
3. 运行 `python3 scripts/upgrade_study_interactions.py <页面…>`：第一次输出 `upgraded`，再跑输出 `already-current` 且文件不变；锚点不符时报错，不猜。
4. 回归测试：`python3 -m pytest tests/test_media_skill_gates.py tests/test_visual_language.py -q`（约 35 秒；其中一条在测试用页上跑 upgrade 并断言戳只出现一次）。`tests/test_dollar_parity.py` 测的是 `$$` 笔记批次闸，与页面无关，不用跑。
5. 由项目自己的脚本生成的页面不走本流程：改它的模板后重新生成，手改页面无效。

### 只改旧笔记的几处内容

不用现行版脚本重建页面。现行模板可能换过配色和结构，直接重建会让改过的单元和其余单元样式不一致，不报错。

1. 找到建页时的 skill 提交（看学习页最后一次提交的时间），用 `git archive <提交>` 把脚本取到临时目录。
2. 先不改内容，空转重建一次，和已提交的页面逐字节比对。一样了再改正文。
3. 校验也用同一份旧脚本，和旧的验证报告比有没有新警告。现行 `verify_html.py --spec-level 1` 会把旧存储的页判失败。
4. 总览页只改几个字时直接改文字，不跑 `build_index.py`：它会同步改写课程目录里所有讲页的导航，和总览页写到哪里无关。
5. 这样重建出来的还是旧版页面，没有「旧标记」面板：对不上位置的标记，页面一载入就删掉，不报错。动手前先告诉用户要改哪几段、这几段上的标记会丢，要留的先在旧页上导出（旧页有导出按钮时），等用户回了再重建（标记存在浏览器里，会话查不到有没有）。值守中这一步停下，记进判断表。

只适用于小修。内容要大改，或用户嫌旧规则的产物不好（例如重复图多），就用新 skill 另建一套，旧稿不动。
