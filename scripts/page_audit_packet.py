#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""postwrite v2 · 确定性组装「证据包」:一个 judge 子代理开工前需要的全部文本,合成单个 packet.md。

从早期试验脚本
搬进来,并固化 SPIKE_REPORT(2026-08-30 定稿)结论 4 点名要做但 spike 脚本本身还没做的两处加固:

  1. **裁基线**:customnotation 复测(第四轮②)发现整份塞《讲义覆盖摘要》是 v2 成本的主变量
     ——U2《讲义覆盖摘要》42k 字符,占包体量一半以上,拉高到 67k/页(v1 的 1.7×,而不是别的
     试验里的 5–10×)。改法:按 `##`/`###` 与空行切完整段落，按本批标识符相关性排序，
     在 12k 硬上限内整段取舍；单个相关段都装不下就 fail closed，绝不静默截断证据。
  2. **基线 glob 排除待测源**:同一轮实测证据包把 `U2-slides-S5` 自己的页卡也拉进了
     `U2-slides-S5` 的基线相关条目——等于把答案泄给了正在判它的 judge。改法:`baseline_related`
     默认排除 `source_id == 本源 source_id` 或 `source_id` 含 `-slides-`(同类课件全部排除,
     不止自身);另开 `--exclude-source-glob`(fnmatch,可重复)供调用方按需追加规则。

2026-08-30 Codex 执行型审查(serial --intent test)在这两处加固上又命中 2 处缺陷,已修复:

  - **高#3 裁基线会删掉相关证据**:预算只能在完整段落之间取舍；当前实现按相关性优先装箱，
    明示收录比例，单段超限则要求缩批，不再用字符截断或超预算放行。
  - **高#4 `--baseline` 指向不存在的文件仍放行**:`read()` 把"文件不存在"和"文件存在但为空"
    都静默转成空字符串,prepare 会成功生成一份声称"原文 0 字符 → 0 字符"的假基线包。改法:
    路径不存在时 rc=2 报错退出;路径存在但内容为空时包里明确写"基线文件为空"并继续(rc=0,
    这不是错误,是这份基线材料本来就没内容)。

设计目标(对应 2026-08-29 架构讨论):有界相关状态(unit_state)+
短证据输入(本批页的 semantic；解析异常页才补 raw)+ 按需文本前瞻(0–2 页 semantic,不给图)+ 单次模型往返(judge 读包、
读图、写一份 candidate.json 就停)。

用法:
  page_audit_packet.py --project <项目根> --ingest work/ingest/<sid> --unit U5 \
      --baseline work/U5_讲义覆盖摘要.md --pages 18-19 [--lookahead 1|2] \
      --state <run>/unit_state.json --candidate <run>/candidate.json --out <run>/packet.md \
      [--baseline-cards <glob>] [--baseline-max-chars 8000] [--exclude-source-glob <pattern>]...
      [--max-packet-chars 45000] [--max-total-packet-chars 90000]
输出:packet.md(文本;普通页不发 raw，semantic 缺失/manifest 明示解析异常页发送水平空白归一化视图;
超过 `--max-packet-chars` 或 550 行时按 `\n## ` 二级标题边界拆成 packet.md、packet-2.md……,
每份都不超限,单节本身超限或整批仍超限就阻断,不启动 judge;首份开头会多一行提示
「本包共 N 份」)+ packet.json(机器可读:页、图片绝对路径、crop 义务、解析层公式、
基线裁剪与排除的计数、输入预算/组件字符数/raw hash、`parts`——本包全部分片的绝对路径列表,
未拆分时只有一个元素)。
退出码:0 正常;2 参数错误(如 --baseline 指向不存在的文件)。

2026-08-30 补充(包体量守卫):Read 工具约 590 行/50k 字符会截断,大包(尤其带大基线的
paired_notes 源)必须拆开让 judge 在第 1 轮里逐份 Read,而不是读到一半被截断却不自知。
`split_packet()` 只在 `\n## ` 精确边界切(不含 `### `/`# `),保证每份都是完整的语义节;
切分**永不丢字符**——所有分片按序拼接必须逐字节等于拆分前的整篇文本。
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import re
from pathlib import Path

JUDGE_CONTRACT = """\
## 你的任务(judge · 单次事务)

你是 exam-topic-mastery 的 **postwrite judge**。本包给了你本批 **{pages_label}** 的全部文本证据与图片路径,
以及本单元的紧凑状态。请**一次性**完成:读包 → 读图(本包列出的每一张,同一轮并行 Read)→ 写 `candidate.json` → 停。
**除了 Read 列出的文件与 Write 一次 candidate.json,不要调用任何其他工具**;不要跑脚本、不要读别的文件、
不要重渲图片——看不清就按看不清写(`unresolved` / `read: "crop"`),存疑不弃。

### candidate.json(写到 `{candidate_path}` · candidate.v3)

```json
{{"schema": "candidate.v3",
 "attempt_id": "<judge prompt 指定值>",
 "packet_sha256": "<judge prompt 指定值>",
 "batch": {{"pages": {pages_json}}},
 "notes_md": "<本批页面的笔记正文 markdown,见写法>",
 "audits": [
   {{"page": N,
    "formula_decisions": [{{"formula_id": "<本包列出的稳定公式 ID>",
              "latex_final": "<对图之后的式子;必须逐字符出现在本页 $$ 块>",
              "unresolved": false,
              "diff": "<**每条都必填**:confirmed 写 ≤30 字核对声明,corrected 写改了什么,unresolved 写看不清什么>"}},
             {{"formula_id": "<被 MinerU 误分类的 ID>", "not_a_formula": "figure|table|caption|text|decoration",
              "diff": "<它实际是什么;此形态不写 latex_final、不配 $$ 块>"}}],
    "additions": [{{"kind": "formula|figure|claim", "formula_id": "<kind=formula 时必填;不重复 latex>",
                   "visual": "<kind=figure 时必填:embedded|redrawn|dropped>",
                   "desc": "<图上有、文本层没有的内容与依据>"}}],
    "crop_reads": [{{"block_id": "pNNNN-bNNN", "read": "crop|page-detail",
                    "visual": "embedded|redrawn|dropped", "desc": "<这张图承载什么论证>"}}],
    "page_role": {{"coverage_relation": "content-delta|visual-evidence|redundant|admin-decorative",
                  "notes_delta": ["<相对基线的增量,逐条>"], "reason": "<redundant/admin-decorative 时必写>"}}}}
 ],
 "state_delta": {{"glossary": ["<术语: 记号/定义,供后续批次沿用>"],
                 "decisions": ["<本批做出的、后续页要遵守的记号/口径决定>"],
                 "summary": "<≤80 字:本批讲了什么,给下一批当上文>"}}
}}
```

### 规则(与 postwrite 合同同级,机器闸会逐条查)

- **formula_decisions**:本页每一个 `$$…$$` 块恰好一条;`formula_id` 只能从本页「公式证据 ID」中选,
  **按 parser_latex 内容与 bbox 对应,不得按序号猜、不得发明 ID**(layout 与 semantic-inline 会交错)。
  本页列出的**每个 ID 至少消费一次**;若一个 layout ID 的 parser_latex/bbox 内并列多个独立公式,
  把它们拆成多个 `$$` 块并在多条 decision 中**复用同一个 formula_id**，不要合成一个不可单独检索的大块;
  被复用的 ID 不能再挂 `kind=formula` 的 addition(回填不唯一,commit 拒)。
  `latex_final` 与对应 `$$` 块去空白后逐字符相同;它与该 ID 的 parser_latex 去空白后不同时就是 corrected,`diff` 必填。
  **`unresolved` 的门槛(2026-09-04 图证收紧)**:只给**在该符号可用的最高清图上仍读不出**的三种——被遮挡、模糊、分辨率不足
  (可用图 = 有裁剪义务的用 200 DPI 裁剪图,其余用 150 DPI 整页图);`diff` 必须点名是哪一种
  (合理的一例:公式行被同页叠放的另一张截图挡住了下半截)。
  **读得出来就不许写 `unresolved`**(反例:某页的 `a_1 = a_2 = a_2` 在原图上就清晰,首判仍写了)。
  只有字重/记号细节存疑而公式读得出时,按②的兜底照 parser 原样写并在 `diff` 注明,**不要**顶成 `unresolved`。
  其余情况省略 `unresolved`。`parser_latex` / draft / verdict / repair trigger / formula index / suspect 由 commit 从 packet metadata
  和 notes 确定性回填,候选里**不要写**。多行 `aligned`/`cases` 是一个 `$$` 块,不拆。
- **LaTeX 必须能被 `latex2mathml` 渲染**(commit 会用同一个 converter 跑一遍并拒掉):**不认识的命令它不报错**,
  原样写进文本节点 → 页面上漏出可见的裸 `\\framebox`(2026-09-01 实测)。等价写法:
  `\\framebox{{X}}`→`\\boxed{{X}}`;`\\arg\\max`→`\\argmax`(`\\argmin` 同理);
  `\\Big\\lfloor…`→`\\left\\lfloor…\\right\\rfloor`(`\\big`/`\\Big` 前缀会吞掉后面那条命令)。别为绕渲染改动数学含义。
- **沿用 parser 原文之前必须对图核这三项**(MinerU 三型已知解析错;2026-09-01 异源抽检:
  新链 10 条公式错里 **8 条**是"照抄 parser 就判了 confirmed"):
  ① **矩阵下标吞掉向量的坐标左标**:`R_{{Wb}}\\,{{}}_b\\mathbf v` 被写成 `R_{{Wbb}}`。
     **下标里出现两个及以上字母(`_{{Wbb}}`、`_{{WCC}}`)先按这型怀疑**:回图看那字母贴在矩阵符号右下角,
     还是贴在后一个向量的左侧。
     **左标必须编码成 `{{}}_{{\\mathcal A}}\\vec r`**;写成 `\\mathcal A\\vec r` 渲染出来是正常大小的 𝒜 摆在向量前,
     commit 会拒(2026-09-05 实测:看图对了、写法错了,整批 23 行一起错)。
  ② **字重与图不符(双向都是错)**:parser 常丢粗体(`\\mathbf q`→`q`、`\\boldsymbol\\chi`→`\\chi`),
     但**凭空加粗同样是错**——2026-09-04 图证:有一页的符号在图上全是细体,首判却
     写成了 `\\boldsymbol`。图上粗才写 `\\mathbf`/`\\boldsymbol`,图上细就不许加;
     逐个符号看,别只核第一个(实测一页连丢 5 处)。
     **字重按这个协议判,不凭印象**(它是整条链最弱的一环:无参照时两个人对同一字形给过相反结论):
     ①有裁剪图就在裁剪图上判(200 DPI,比整页 150 DPI 清楚),没有就用整页图——**你不能重渲或放大,就用手上这两种**;
     ②在**同一页**上找一个已知细体和一个已知粗体做**双参照**,比竖笔宽度;
     ③参照必须同字号、同大小写——拿小写标量 `a` 去比大写矩阵 `M`,判据无效。
     **同页凑不出双参照时:照 parser 的字重原样写**,`diff` 注明「同页无字重参照,未核字重」。
     不许猜着加粗,也**不许因为字重存疑就写 `unresolved`**——`unresolved` 是"这条公式读不出来",
     字重存疑读得出公式,写 unresolved 会让整条公式掉出索引,损失远大于一个字重。
  ③ **左上标 ↔ 左下标方位**:图上 `{{}}^{{\\mathcal W}}\\mathbf v` 被写成 `{{}}_{{\\mathcal W}}\\mathbf v`。
     参考系标记的上下方位与左右位置都照图抄,别按教科书惯例"顺手改正"。
  三项都与图一致才判 confirmed;任一不符就改 `latex_final` 并写 `diff`。**只改与图不符的地方**——
  图上确实是细体标量就保持标量,过度改写与漏改同样是错(旧链 3 条错正是"主动改写却改错")。
  **图面看起来像笔误也照图如实写**:图面重复写着 `a_1 = a_2 = a_2`,产物却静默"订正"成 `a_3`
  ——静默订正比保留原样危险(没人知道你改过)。如实转录,并在 `diff` 里注明「图面原样,非推断」。
- **`diff` 每条 decision 都必填,confirmed 不再豁免**:写一句 ≤30 字、**点名符号**的核对声明,如
  `图核: q 与 \\dot q 均粗体, 下标 I 单字符, 无左上标`。空串 commit 会拒;
  「已核对」「无误」这类不点名任何符号的套话骗得过机器、骗不过抽检,别写。
- **误分类块的处置(`not_a_formula`)**:MinerU 会把线图/表格/图注切成 formula 块(实测:机构线图被切成公式块)。
  **确认整块里没有任何公式**时写 `{{"formula_id": "<该 ID>", "not_a_formula": "figure|table|caption|text|decoration",
  "diff": "<它实际是什么,点名图上内容>"}}`:不写 `latex_final`、不为它编 `$$` 块、也不拿 `unresolved` 顶替
  (`unresolved` = 看不清,`not_a_formula` = 看清了、它不是公式)。commit 记该 ID 已消费、不产 `formula_index` 条目,
  并把 parser 原文抄进收据备查。**块里只要有一条等式/不等式/赋值就照常判**;
  整块无公式但含承重图示时,那张图另按 `additions` / `crop_reads` 照常交代。
- **additions**:图上有、文本层没有、且笔记需要的内容(承重图示、图中公式、图中断言)。`kind=figure` 的 `desc` 是**图注级**,不是解读:
  一两句写清图上标了哪些符号/量(如「虚线标出 a 与 b」)、它是哪个结论的证据;**裁剪图本身会作为图片嵌进学习页,读者自己看**,
  不要推断图外含义(坐标系归属、姿态差说明什么之类)——推断易错且无人能裁,写了反而要返工。图上直接读得出、正文又需要的符号定义(如 a/b 的几何意义)才写进 `notes_md`。
  `kind=formula` 用 `formula_id` 指向本页的一条 `formula_decisions`;LaTeX 只在该 decision 与 `notes_md` 中出现。
- **图上独有公式(软义务,无机器闸门)**:本批页面**图上出现、但本包「公式证据 ID」清单里没有**的公式
  (一页上解析层只捕获 1 条、图上却并排写着 2–3 条,是常见情形),**必须转写,不得默默丢掉**——
  公式索引是备考台账,漏一条就是覆盖缺口。写法:照常写成 `notes_md` 的 `$$` 块(带页锚),
  并为它写一条 `formula_decisions`,`formula_id` 用 **`pNNNN-vision-NNN`**(`pNNNN` = 本页页号,
  `NNN` 从 001 起本页内自增),`diff` 写清它在图上的位置与「解析层/文本层没有」。
  **一个解析层 ID 只能用于一条 decision**:一个解析块里并排 2 条式子时,第一条用该 ID、其余按 vision ID 补录;
  同一 ID 写两条 commit 必拒(「指向已拆分的 formula_id」)。
  commit 认这一种 ID 形态并把它记成 `provenance: vision-only` 进 `formula_index`;
  **别的自造 ID 一律拒**,页号对不上也拒。每个 `$$` 块仍必须恰好对应一条 decision(vision 的也算)。
  **这条义务没有任何脚本能验**:packet 的 ID 覆盖闸只管清单里那些,漏抄图上独有公式**照样 merge PASS**,
  只能靠你自己在读整页图时主动扫一遍。
- **视觉裁决 `visual`**(每条 `kind=figure` addition 与每条 crop_read,缺则拒):`embedded` 承重要回嵌
  (几何/受力/数据曲线/考试读图题);`redrawn` 普通结构图可重绘(流程/层次/对照);`dropped` 装饰或与前页重复(desc 写理由)。
- **crop_reads**:本包「裁剪义务」列出的每一个 `block_id` **都要有一条,不多不少**;不要重复 crop 路径。`read=crop` = 整页 150 DPI 图上看不清、
  你单独读了裁剪图;`read=page-detail` = 整页图上清晰可辨。`desc` 不能空。
- **page_role**(`paired_notes` 源):`coverage_relation ∈ {{content-delta, visual-evidence}}` 的页**必须**写非空
  `notes_delta`——逐条说明本页相对**基线**(本包「基线覆盖摘要」)多给了什么,指向基线的具体条目/术语;
  禁止「补充说明」「更直观」这类空话。`redundant`(基线已完整覆盖)/ `admin-decorative`(标题/装饰/议程)必须写 `reason`。
  **`admin-decorative` = 舍弃**(`slides-mode.md §2` 页台账定义:「舍弃,写理由」)。判据是**这一页写没写进 notes**,
  不是内容像不像行政信息:凡内容保留进了 `notes_md` 的页一律**不得**判 `admin-decorative`——
  课程行政页(考试安排、学习目标清单、材料链接)只要你把它写进了 notes,它就是 `content-delta`。
  只有真正不写进 notes、并写明理由的页才是 `admin-decorative`。
  **本页与基线的记号/符号/约定冲突**(同一量正负号不同、下标顺序不同、编号方式不同…)必须单独成一条 `notes_delta`,
  写明两边各自的写法与出处,并在 `notes_md` 里以引用块记「跨源记号差」——本包「基线相关条目」是按本批标识符拉出来的,先扫它。
- **notes_md 写法**:每页一个 `## p.N — <标题>` 节(封面/舍弃页也要,节内一句说明即可);忠实完整、不是摘要;**claims 用中文、技术术语保留英文原词**;
  公式用 `$$…$$` 块并**每条带页锚 (p.N)**;行内 `$x$` 只作记号;图示内容写成正文(不是"见图");
  本批之外的页(前瞻)**不写**。
- 本包里的「公式证据 ID」可能对应损坏或空的解析层公式;仍用该 ID 回传图上转写的 `latex_final`,
  commit 会从 packet metadata 保留解析层 provenance。
- `coverage_relation` 取值按源形态:`slides` 源用 `content-delta|visual-evidence|redundant|admin-decorative`;
  `notes`/教材源只用 `source-content|admin-decorative`(正文页一律 `source-content`)。
- semantic 里的**行内**式子若是本页承重公式,可升为 `$$` 块;用本包为它列出的
  `pNNNN-semantic-inline-NNN` ID,commit 会把该 semantic 原文回填为 parser provenance。
"""


IDENT = re.compile(r"\\\\[A-Za-z]+|[A-Za-z]_\{[^}]{1,12}\}|[A-Za-z]_[A-Za-z0-9]|\b[a-z]{5,}\b")
STOP = {"which", "their", "there", "these", "those", "where", "about", "other", "after", "first", "between", "generated",
        "details", "later", "section", "considered", "example", "condition", "modelling", "furthermore", "approximation"}


GREEK = {"ω": "\\omega", "φ": "\\phi", "θ": "\\theta", "ψ": "\\psi", "τ": "\\tau", "Ω": "\\Omega", "α": "\\alpha", "β": "\\beta"}


def _norm(text: str) -> str:
    text = text or ""
    for k, v in GREEK.items():
        text = text.replace(k, v)
    # 数学段(单/双美元)内去空格:MinerU 把 `T _ { i }` 打散,基线写 `T_i`
    text = re.sub(r"\$+[^$]+\$+", lambda m: re.sub(r"\s+", "", m.group(0)), text)
    # 单字符上下标去花括号:`T_{i}` ≡ `T_i`,`^{2}` ≡ `^2`
    return re.sub(r"([_^])\{([A-Za-z0-9])\}", r"\1\2", text)


def idents(text: str) -> set[str]:
    norm = _norm(text)
    squashed = re.sub(r"\s+", "", norm)
    found = {m.group(0) for m in IDENT.finditer(norm)} | {m.group(0) for m in IDENT.finditer(squashed) if "_" in m.group(0) or m.group(0).startswith("\\")}
    return found - STOP


def split_sections(text: str) -> list[tuple[str, list[str]]]:
    """按 `##`/`###` 标题切段:每段 = (标题行或空串, 正文行列表)。文档开头到第一个标题前的
    内容单独成一段(标题为空串)。裁基线(`trim_baseline`)按段处理,不按整篇处理。"""
    heading_re = re.compile(r"^#{2,3}\s")
    sections: list[tuple[str, list[str]]] = []
    heading = ""
    body: list[str] = []
    for line in text.splitlines():
        if heading_re.match(line):
            sections.append((heading, body))
            heading = line
            body = []
        else:
            body.append(line)
    sections.append((heading, body))
    return sections


class BaselineBudgetError(ValueError):
    pass


def _paragraphs(lines: list[str]) -> list[str]:
    """按空行切段，保留段内换行；baseline 永不按字符截断证据。"""
    out: list[str] = []
    current: list[str] = []
    for line in lines:
        if line.strip():
            current.append(line)
        elif current:
            out.append("\n".join(current))
            current = []
    if current:
        out.append("\n".join(current))
    return out


def trim_baseline(text: str, keys: set[str], max_chars: int) -> tuple[str, int, int]:
    """按相关性选取完整段落，并把结果严格限制在 ``max_chars`` 内。

    段落按共享标识符数排序，``PENDING`` 段优先；选择后按原文顺序输出。任何一个相关段
    连同所属标题若单独都装不下，就 fail closed，让调用方缩小页批，而不是静默截断证据。
    """
    orig_len = len(text)
    candidates: list[tuple[int, int, str]] = []
    order = 0
    for heading, body in split_sections(text):
        paragraphs = _paragraphs(body)
        if not paragraphs and heading and idents(heading) & keys:
            paragraphs = [""]
        for paragraph in paragraphs:
            shared = idents("\n".join((heading, paragraph))) & keys
            pending = "PENDING" in paragraph
            if not shared and not pending:
                continue
            unit = "\n".join(x for x in (heading, paragraph) if x).strip()
            score = len(shared) + (1000 if pending else 0)
            candidates.append((score, order, unit))
            order += 1

    if not candidates:
        return "", orig_len, 0
    oversized = [len(unit) for _, _, unit in candidates if len(unit) > max_chars]
    if oversized:
        raise BaselineBudgetError(
            f"单个相关 baseline 段落 {oversized[0]} 字符超过硬上限 {max_chars}"
        )

    ranked = sorted(candidates, key=lambda row: (-row[0], row[1]))
    chosen: list[tuple[int, str]] = []
    for _, order_, unit in ranked:
        trial = chosen + [(order_, unit)]
        omitted = len(candidates) - len(trial)
        marker = (f"(预算内收录 {len(trial)}/{len(candidates)} 个相关段；其余留在磁盘；"
                  "需要更多证据请缩小 --pages)" if omitted else "")
        rendered = "\n\n".join([u for _, u in sorted(trial)] + ([marker] if marker else []))
        if len(rendered) <= max_chars:
            chosen = trial

    if not chosen:
        raise BaselineBudgetError(f"baseline 硬上限 {max_chars} 过小，连一个完整相关段都放不下")
    omitted = len(candidates) - len(chosen)
    marker = (f"(预算内收录 {len(chosen)}/{len(candidates)} 个相关段；其余留在磁盘；"
              "需要更多证据请缩小 --pages)" if omitted else "")
    out = "\n\n".join([u for _, u in sorted(chosen)] + ([marker] if marker else []))
    return out, orig_len, len(out)


def baseline_related(cards_glob: str, batch_text: str, this_source_id: str,
                      exclude_globs: list[str] | None = None,
                      limit_lines: int = 30, limit_chars: int = 4500) -> tuple[list[str], int]:
    """从基线页卡的 claims / notes_delta / gaps 里按标识符重叠拉相关条目(确定性)。

    SPIKE_REPORT 第四轮②实测:customnotation 复测时基线 glob 把 `U2-slides-S5` 自己的页卡也
    拉了进来,等于把待判源自己的答案喂给了 judge。默认排除:`source_id == this_source_id`(待测
    源自身)或 `source_id` 含 `-slides-`(同类课件,不止自身——基线本就该来自配对的讲义/教材,
    不该来自另一份课件);`exclude_globs`(fnmatch,可重复)供调用方追加规则。

    返回 (相关条目文本行列表, 被排除的页卡张数)。
    """
    import fnmatch
    import glob as _glob
    keys = idents(batch_text)
    scored = []
    excluded = 0
    for f in sorted(_glob.glob(cards_glob)):
        try:
            card = json.loads(Path(f).read_text(encoding="utf-8"))
        except Exception:
            continue
        sid, page = card.get("source_id", "?"), card.get("page")
        if sid == this_source_id or "-slides-" in sid or any(fnmatch.fnmatch(sid, pat) for pat in (exclude_globs or [])):
            excluded += 1
            continue
        for field in ("claims", "notes_delta", "gaps"):
            for line in card.get(field, []) or []:
                if not isinstance(line, str):
                    continue
                shared = idents(line) & keys
                if len(shared) >= 2:
                    scored.append((len(shared) + (1 if field == "notes_delta" else 0), f"- [{sid} p.{page} · {field}] {line.strip()}"))
    scored.sort(key=lambda x: (-x[0], x[1]))
    out, used = [], 0
    for _, line in scored:
        if len(out) >= limit_lines or used + len(line) > limit_chars:
            break
        out.append(line); used += len(line)
    return out, excluded


def _section_heading(sec: str) -> str:
    """取一个切分片段的标题行(去掉前导空行/`## ` 前缀),取不到就退回第一行非空文本。"""
    for line in sec.splitlines():
        line = line.strip()
        if not line:
            continue
        return line[3:].strip() if line.startswith("## ") else line
    return "(无标题)"


MAX_PACKET_LINES = 550  # Read 工具约 590 行截断;留余量给首份的清单提示行


def _lines(s: str) -> int:
    return s.count("\n") + 1


def split_packet(text: str, max_chars: int,
                 max_lines: int = MAX_PACKET_LINES) -> tuple[list[str], list[tuple[str, int]]]:
    """包体量守卫:Read 工具约 590 行/50k 字符会截断,大包(尤其带大基线的 paired_notes 源)
    必须按语义边界拆开,让 judge 在第 1 轮里逐份 Read,而不是读到一半被截断却不自知。

    **两个维度都要卡**:字符数少于 `max_chars` 的包照样可能超过 590 行(短行多的 slides 源
    实测 39,669 字符 / 1,084 行),只卡字符会漏掉这一类静默截断。

    只在 `\\n## `(二级标题)精确边界切,不含 `### `/`# `:每个切出来的片段都是完整的语义节
    (「你的任务」「源与合同事实」「单元状态」「基线覆盖摘要」「本批证据 · p.N」……),
    再按 `max_chars` 贪心装箱——单节本身就超过 `max_chars` 的不能再拆,单独成一份并记入告警；
    CLI 主流程会把该告警升级为 fail-closed 阻断，函数仍返回告警供单元测试与诊断。

    不改动一个字符:所有返回片段按序拼接(`"".join(parts)`)逐字节等于 `text`。
    未超限时原样返回 `([text], [])`,保持与拆分前完全一致的单文件行为。
    """
    if len(text) <= max_chars and _lines(text) <= max_lines:
        return [text], []
    sections = re.split(r"(?=\n## )", text)
    parts: list[str] = []
    warns: list[tuple[str, int]] = []
    current = ""
    for sec in sections:
        if len(sec) > max_chars or _lines(sec) > max_lines:
            if current:
                parts.append(current)
                current = ""
            parts.append(sec)
            warns.append((_section_heading(sec), len(sec)))
            continue
        if current and (len(current) + len(sec) > max_chars
                        or _lines(current) + _lines(sec) > max_lines):
            parts.append(current)
            current = sec
        else:
            current += sec
    if current:
        parts.append(current)
    return parts, warns


def read(p: Path) -> str:
    return p.read_text(encoding="utf-8") if p.exists() else ""


HORIZONTAL_WS = re.compile(r"[ \t\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000]+")


def normalize_raw(text: str, max_blank_lines: int = 2) -> str:
    """生成只供 judge 阅读的 raw 视图；不改原文件，也不折叠有语义的换行。

    PDF 文本层常把一个视觉空格展开成数十/数百个水平空白。这里把连续水平空白压成一个
    ASCII 空格、去掉行尾空白，并把连续空行限制到 ``max_blank_lines``。原始文本的 hash 与
    字符数另写入 packet.json，审计 provenance 仍指向磁盘上的原文件。
    """
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n").replace("\v", "\n")
    out: list[str] = []
    blank_run = 0
    for line in text.split("\n"):
        line = HORIZONTAL_WS.sub(" ", line).rstrip()
        if line:
            blank_run = 0
            out.append(line)
        elif blank_run < max_blank_lines:
            blank_run += 1
            out.append("")
    return "\n".join(out).strip()


def render_packet_parts(parts: list[tuple[str, object]], raw_pages: dict[int, str],
                        raw_reasons: dict[int, list[str]]) -> tuple[str, dict[str, int]]:
    """渲染带组件标签的 packet，同时生成可精确加总的字符账本。"""
    rendered: list[tuple[str, str]] = []
    for tag, value in parts:
        if tag == "__raw__":
            page = int(value)
            reasons = raw_reasons.get(page, [])
            if reasons:
                rendered.append(("raw_routing", "### raw(pdftotext 文本层,归一化视图;原文件未改)\n"))
                rendered.append(("raw_routing", "发送原因:" + ", ".join(reasons)))
                rendered.append(("raw_sent", "```text\n" + raw_pages[page] + "\n```"))
            else:
                rendered.append(("raw_routing", "### raw(pdftotext 文本层,semantic-first 省略)\n"))
                rendered.append(("raw_routing", "(本页 semantic 完整且未命中机械解析异常；raw hash 与字符数见 packet.json)"))
        else:
            rendered.append((tag, str(value)))
    text = "\n".join(value for _, value in rendered) + "\n"
    counts: dict[str, int] = {}
    for tag, value in rendered:
        counts[tag] = counts.get(tag, 0) + len(value)
    counts["structure"] = len(rendered)  # N-1 个 join 换行 + 末尾换行
    counts["unattributed"] = len(text) - sum(counts.values())
    for tag in ("header", "judge_contract", "source_contract", "unit_state", "baseline",
                "baseline_cards", "semantic", "raw_routing", "raw_sent", "layout",
                "parser_formulas", "crops", "lookahead_semantic"):
        counts.setdefault(tag, 0)
    return text, counts


RAW_DETAIL_REASONS = {
    "parse-disagreement", "mojibake-suspect", "ocr-unreliable",
    "frame-gap", "charset-anomaly", "repetition-loop", "mass-deficit",
}


def raw_reasons_for_page(page: int, semantic: str, manifest_rows: dict[int, dict]) -> list[str]:
    """只根据磁盘上的解析事实决定是否补 raw；不让模型参与路由。"""
    if not semantic.strip():
        return ["semantic-missing"]
    row = manifest_rows.get(page) or {}
    reasons: list[str] = []
    status = row.get("semantic_status")
    if status and status != "ok":
        reasons.append(f"semantic-status:{status}")
    flags = set(row.get("semantic_flags") or [])
    for reason in sorted(flags & RAW_DETAIL_REASONS):
        reasons.append(f"semantic-flag:{reason}")
    for reason in sorted(set(row.get("detail_candidates") or []) & RAW_DETAIL_REASONS):
        reasons.append(f"detail-candidate:{reason}")
    return reasons


def compact_ranges(values: list[int]) -> str:
    values = sorted(set(v for v in values if isinstance(v, int)))
    if not values:
        return "(空)"
    ranges: list[str] = []
    start = prev = values[0]
    for value in values[1:]:
        if value == prev + 1:
            prev = value
            continue
        ranges.append(str(start) if start == prev else f"{start}-{prev}")
        start = prev = value
    ranges.append(str(start) if start == prev else f"{start}-{prev}")
    return ",".join(ranges)


def bounded_state_view(state: dict, keys: set[str], *, max_items: int = 12,
                       max_chars: int = 3000) -> tuple[dict, dict]:
    """选取与本批相关的有界 state 视图；完整 state 不改动。"""
    def select(items: object) -> list[str]:
        strings = [x for x in (items or []) if isinstance(x, str)]
        scored = [(len(idents(item) & keys), i, item) for i, item in enumerate(strings)]
        relevant = [row for row in scored if row[0]]
        fallback = [row for row in scored[-4:] if row not in relevant]
        chosen: list[str] = []
        used = 0
        for _, _, item in sorted(relevant, key=lambda row: (-row[0], -row[1])) + fallback:
            if len(chosen) >= max_items or used + len(item) > max_chars:
                continue
            chosen.append(item)
            used += len(item)
        return chosen

    glossary = select(state.get("glossary"))
    decisions = select(state.get("decisions"))
    summary = state.get("last_summary") if isinstance(state.get("last_summary"), str) else ""
    if len(summary) > 500:
        summary = "(上一批摘要超过 500 字符，完整值保留在 unit_state.json)"
    view = {"done_pages": compact_ranges(state.get("done_pages") or []),
            "next_page": state.get("next_page"), "glossary": glossary,
            "decisions": decisions, "last_summary": summary}
    stats = {"glossary_total": len(state.get("glossary") or []), "glossary_sent": len(glossary),
             "decisions_total": len(state.get("decisions") or []), "decisions_sent": len(decisions)}
    return view, stats


def layout_summary(lite: dict) -> str:
    lines = []
    for b in lite.get("boxes", []):
        lines.append(f"  b{b['index']:03d} {b['class']:<12} bbox={b['bbox']}")
    if not lines:  # 无 layout_lite 的旧 manifest:只列语义块
        for blk in lite.get("semantic_blocks", []):
            lines.append(f"  {blk.get('id')} {blk.get('kind'):<12} bbox={blk.get('bbox')} signals={blk.get('signals')}")
    return "\n".join(lines) or "  (无版面块)"


def load_layout(ingest: Path, p: int) -> dict:
    for sub in ("layout_lite", "layout"):
        f = ingest / sub / f"p{p:04d}.json"
        if f.exists():
            return json.loads(f.read_text(encoding="utf-8"))
    return {}


def parsed_formulas(lite: dict) -> list[dict]:
    out = []
    for blk in lite.get("semantic_blocks", []):
        if blk.get("kind") == "formula":
            tex = re.sub(r"^\s*\$\$\s*|\s*\$\$\s*$", "", blk.get("parsed_text", ""), flags=re.S).strip()
            out.append({"id": blk.get("id"), "latex": tex, "bbox": blk.get("bbox")})
    return out


ADJOINED_FORMULA_BOUNDARY = re.compile(
    r"(\\right\]|\\end\{(?:bmatrix|pmatrix)\})\s+"
    r"(?=[A-Za-z][^=]{0,60}=)"
)


def split_adjoined_formulas(latex: str) -> list[str]:
    """Split parser blocks that accidentally fused adjacent independent equations.

    MinerU may emit ``T_A=[…] T_B=[…] T_C=[…]`` as one layout block.  The boundary is
    deterministic: a closed matrix followed by a fresh left-hand side and ``=``.  Chained equalities
    inside one formula are untouched because they do not start after a closed matrix.
    """
    parts: list[str] = []
    start = 0
    for match in ADJOINED_FORMULA_BOUNDARY.finditer(latex or ""):
        end = match.end(1)
        part = latex[start:end].strip()
        if part:
            parts.append(part)
        start = match.end()
    tail = (latex or "")[start:].strip()
    if tail:
        parts.append(tail)
    return parts or [latex]


INLINE_MATH = re.compile(r"(?<!\$)\$(?!\$)(.+?)(?<!\$)\$(?!\$)", re.S)
DISPLAY_MATH = re.compile(r"\$\$(.+?)\$\$", re.S)
RELATIONAL_MATH = re.compile(r"=|[<>]|\\(?:leq?|geq?|approx|equiv|propto|in|to)\b")
TARGET_LINE = re.compile(r"\s*(?:fi\s*nd|find|solve|求)\s*:?\s*$", re.I)


def formula_sources(lite: dict, semantic: str, page: int) -> list[dict]:
    """Build stable, packet-local formula references used by compact candidate.v3.

    Layout formula blocks keep their ingest IDs. Semantic-only display/inline math receives an
    order-stable ID so promoted inline formulas still retain deterministic parser provenance.
    Duplicate source text is intentional: the judge chooses the evidence location it actually
    inspected, while commit requires every returned ID to exist on the same page.
    """
    out: list[dict] = []
    parsed = parsed_formulas(lite)
    for i, formula in enumerate(parsed, start=1):
        base_id = formula.get("id") or f"p{page:04d}-formula-{i:03d}"
        formula_parts = split_adjoined_formulas(formula.get("latex", ""))
        for part_n, part in enumerate(formula_parts, start=1):
            source_id = base_id if len(formula_parts) == 1 else f"{base_id}-part{part_n:02d}"
            out.append({"id": source_id, "parser_latex": part, "kind": "layout-formula",
                        "bbox": formula.get("bbox")})
    # Semantic markdown normally repeats layout formulas. Keep only display occurrences not already
    # represented by layout metadata; otherwise a judge could choose the duplicate and blur provenance.
    layout_counts = Counter(re.sub(r"\s+", "", f.get("latex", "")) for f in parsed if f.get("latex"))
    for kind, pattern in (("semantic-display", DISPLAY_MATH), ("semantic-inline", INLINE_MATH)):
        for i, match in enumerate(pattern.finditer(semantic), start=1):
            latex = match.group(1).strip()
            key = re.sub(r"\s+", "", latex)
            if kind == "semantic-display" and layout_counts[key]:
                layout_counts[key] -= 1
                continue
            # 行内记号通常只是正文引用，不能都升格成块级公式义务；只把关系式/映射式
            # 作为独立视觉核验源。这样 R_12 之类的重复引用不会逼出重复 $$，而
            # det(R)=1、T_12=... 这类关系不会被 candidate.v3 静默漏掉。
            if kind == "semantic-inline" and not RELATIONAL_MATH.search(latex):
                line_start = semantic.rfind("\n", 0, match.start()) + 1
                prefix = semantic[line_start:match.start()]
                # A bare target list ("find: $a,b$") is still a graded mathematical
                # obligation.  Keep it, but do not promote ordinary prose references or
                # mid-line step descriptions such as "Step 1: find $x_1,x_2$".
                if not TARGET_LINE.fullmatch(prefix):
                    continue
            out.append({"id": f"p{page:04d}-{kind}-{i:03d}",
                        "parser_latex": latex, "kind": kind, "bbox": None})
    return out


def crop_registry(crops: list[dict]) -> list[dict]:
    """Map stable block IDs to manifest-owned crop paths without asking the judge to echo paths."""
    out = []
    for crop in crops:
        block_id = crop.get("id") or Path(crop.get("path", "")).stem
        out.append({"block_id": block_id, "path": crop.get("path")})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", type=Path, required=True)
    ap.add_argument("--ingest", required=True, help="相对 project 的摄取目录")
    ap.add_argument("--unit", required=True)
    ap.add_argument("--baseline", help="相对 project 的讲义覆盖摘要(paired_notes 源必给)")
    ap.add_argument("--pages", required=True, help="如 18-19")
    ap.add_argument("--lookahead", type=int, choices=(0, 1, 2), default=0,
                    help="按需文本前瞻页数 0-2（默认 0）")
    ap.add_argument("--state", type=Path, required=True, help="unit_state.json(不存在则视为首批)")
    ap.add_argument("--candidate", type=Path, required=True, help="judge 要写的 candidate.json 绝对路径")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--baseline-cards", help="基线页卡 glob(相对 project),如 work/ingest/U5-ex-4-*/page-cards/p*.json")
    ap.add_argument("--baseline-max-chars", type=int, default=8000,
                     help="裁剪后《讲义覆盖摘要》的字符硬上限(默认 8000;只按完整段落取舍)")
    ap.add_argument("--exclude-source-glob", action="append", default=[],
                     help="fnmatch 模式(可重复):额外从基线页卡里排除的 source_id;"
                          "默认已排除待测源自身与含 -slides- 的同类课件")
    ap.add_argument("--max-packet-chars", type=int, default=45000,
                     help="packet.md 字符拆分阈值(默认 45000;行数另有 550 行硬上限,"
                          "Read 工具约 590 行/50k 字符会截断)。"
                          "超限按 `\\n## ` 二级标题边界拆成 packet.md/packet-2.md/…,单节本身"
                          "超限则在 judge 启动前阻断")
    ap.add_argument("--max-total-packet-chars", type=int, default=90000,
                     help="本批全部 packet 分片合计的硬上限(默认 90000)；超限即阻断")
    a = ap.parse_args()

    ingest = a.project / a.ingest
    manifest = json.loads(read(ingest / "source_manifest.json"))
    cfg = manifest.get("config", {})
    s, e = map(int, a.pages.split("-"))
    pages = list(range(s, e + 1))
    total = manifest.get("pages")
    look = [p for p in range(e + 1, e + 1 + a.lookahead) if total is None or p <= total]
    state = json.loads(read(a.state)) if a.state.exists() else {}

    # 2026-08-30 Codex 执行型审查 高#4:显式传入不存在的 --baseline 不能悄悄放行——
    # 旧版 read() 把"文件不存在"与"文件存在但为空"都转成空字符串,prepare 会成功生成一份
    # 声称"原文 0 字符 → 0 字符"的假基线包。存在但为空 ≠ 参数写错了路径,前者继续(rc=0,
    # 包里写"基线文件为空"),后者是参数错误(rc=2,报路径)。
    if a.baseline:
        baseline_path = a.project / a.baseline
        if not baseline_path.exists():
            print(f"错误:--baseline 指定的文件不存在: {baseline_path}")
            return 2

    crop_obl = {p: [c for c in manifest.get("crop_artifacts", []) if c.get("page") == p] for p in pages}
    images = []
    missing_detail = []
    missing_crop = []
    for p in pages:
        det = ingest / "detail" / f"p{p:04d}.png"
        if not det.exists():
            missing_detail.append(p)
        images.append(str(det.resolve()))
        for c in crop_obl[p]:
            cp = ingest / c["path"]
            if not cp.exists():
                missing_crop.append(c["path"])
            images.append(str(cp.resolve()))

    # 2026-08-30 课程 F 实测:U3-slides-S7 少一张 detail/p0001.png(v1 按触发**按需**渲染
    # detail,v2 的证据包与审计包 evidence.sha256 却**每页都要**),旧版照样把不存在的路径写进
    # judge 提示 → judge 白读一次 → 直到 page_audit_commit 才报「缺 detail 图」,一个 judge 白烧。
    # 失败点前移到 prepare:这里就停,并给出补渲命令。全课 55 源里 32 源有同类缺口,不是孤例。
    if missing_detail or missing_crop:
        print("PACKET-FAIL:证据包要求本批每页都有 detail 整页图、每条裁剪义务都有 crop 文件,以下缺失:")
        for p_ in missing_detail:
            print(f"  p.{p_} 缺 detail/p{p_:04d}.png")
        for c_ in missing_crop:
            print(f"  缺 crop {c_}")
        if missing_detail:
            rng = ",".join(str(x) for x in missing_detail)
            print(f"  补渲:prepare_slides.py <pdf> --out-dir {ingest} "
                  f"--source-id {manifest.get('source_id')} --detail {rng}")
        return 2

    semantic_pages = {p: read(ingest / "semantic" / f"p{p:04d}.md").strip() for p in pages}
    formula_src = {p: formula_sources(load_layout(ingest, p), semantic_pages[p], p) for p in pages}
    crop_src = {p: crop_registry(crop_obl[p]) for p in pages}
    raw_paths = {p: ingest / "pages" / f"p{p:04d}.txt" for p in pages}
    raw_original = {p: read(raw_paths[p]) for p in pages}
    raw_pages = {p: normalize_raw(raw_original[p]) for p in pages}
    batch_text = "\n".join(semantic_pages[p] + raw_original[p] for p in pages)
    batch_keys = idents(batch_text)
    manifest_rows = {row.get("page"): row for row in manifest.get("page_index", [])
                     if isinstance(row, dict) and isinstance(row.get("page"), int)}
    raw_reasons = {p: raw_reasons_for_page(p, semantic_pages[p], manifest_rows) for p in pages}
    state_view, state_view_stats = bounded_state_view(state, batch_keys)

    parts: list[tuple[str, object]] = []
    def add(tag: str, value: object) -> None:
        parts.append((tag, value))

    add("header", f"# 证据包 · {manifest.get('source_id')} · p.{s}–{e}(本批)\n")
    contract_text = JUDGE_CONTRACT.format(pages_label=f"p.{s}–{e}", pages_json=json.dumps(pages),
                                          candidate_path=str(a.candidate))
    add("judge_contract", contract_text)
    add("source_contract", "\n## 源与合同事实\n")
    add("source_contract", f"- source_id: `{manifest.get('source_id')}`;总页数 {total};单元 {a.unit}")
    add("source_contract", "- manifest.config: " + ", ".join(f"{k}={v}" for k, v in cfg.items()
        if k in ("source_form", "visual_policy", "keyword_policy", "formula_review_policy",
                 "paired_notes", "primary_reader", "semantic_backend")))
    add("source_contract", "- 图片(**全部在同一轮并行 Read**;整页图 150 DPI,裁剪图 200 DPI):")
    for im in images:
        add("source_contract", f"  - `{im}`")
    add("unit_state", "\n## 单元状态(unit_state · 有界相关视图;完整状态仍在磁盘)\n")
    if state:
        add("unit_state", f"- 已完成页:{state_view['done_pages']};下一页指针:{state_view['next_page']}")
        add("unit_state", "- 相关术语表:\n" + "\n".join(f"  - {g}" for g in state_view["glossary"])
            if state_view["glossary"] else "- 相关术语表:(空)")
        add("unit_state", "- 相关已定决策:\n" + "\n".join(f"  - {d}" for d in state_view["decisions"])
            if state_view["decisions"] else "- 相关已定决策:(空)")
        add("unit_state", "- 上一批摘要:" + (state_view["last_summary"] or "(无)"))
    else:
        add("unit_state", "(首批,无先前状态)")
    baseline_trim = None
    if a.baseline:
        raw_baseline = read(a.project / a.baseline).strip()
        if not raw_baseline:
            baseline_trim = {"orig_chars": 0, "trimmed_chars": 0}
            add("baseline", f"\n## 基线覆盖摘要(判 `notes_delta` 用;文件 `{a.baseline}`)\n")
            add("baseline", "(基线文件为空)")
        else:
            try:
                trimmed, orig_len, new_len = trim_baseline(raw_baseline, batch_keys, a.baseline_max_chars)
            except BaselineBudgetError as exc:
                print(f"PACKET-BLOCKED_BASELINE: {exc}")
                print("  缩小 --pages 范围或提高显式 --baseline-max-chars 后重跑；不得启动 judge。")
                return 2
            baseline_trim = {"orig_chars": orig_len, "trimmed_chars": new_len}
            add("baseline", f"\n## 基线覆盖摘要(判 `notes_delta` 用;文件 `{a.baseline}`;"
                f"按相关性取完整段落,原文 {orig_len} 字符 → {new_len}/{a.baseline_max_chars} 字符)\n")
            add("baseline", trimmed or "(无相关段落命中)")
    else:
        add("baseline", "\n## 基线\n\n(本源无配对讲义/基线:`page_role` 只写 `coverage_relation`,`notes_delta` 可为空数组)")
    baseline_cards_excluded = None
    if a.baseline_cards:
        rel, excluded = baseline_related(str(a.project / a.baseline_cards), batch_text,
                                          manifest.get("source_id", ""), a.exclude_source_glob)
        baseline_cards_excluded = excluded
        add("baseline_cards", "\n## 基线相关条目(按本批标识符从基线页卡确定性拉取;判跨源记号差先扫这里)\n")
        add("baseline_cards", f"(已排除 {excluded} 张待测/同类课件页卡)")
        add("baseline_cards", "\n".join(rel) if rel else "(无命中)")

    for p in pages:
        lite = load_layout(ingest, p)
        add("semantic", f"\n\n## 本批证据 · p.{p}\n")
        add("semantic", "### semantic(解析层 Markdown,原样)\n")
        add("semantic", "```markdown\n" + semantic_pages[p] + "\n```")
        add("__raw__", p)
        add("layout", "### layout(块序、类别、bbox;单位 pt)\n")
        add("layout", "```\n" + layout_summary(lite) + "\n```")
        sources = formula_src[p]
        add("parser_formulas", "### 公式证据 ID(candidate.v3 只回传 ID + 视觉终稿;commit 保留 parser provenance)\n")
        if sources:
            for f in sources:
                if f["parser_latex"]:
                    add("parser_formulas", f"- `{f['id']}` kind={f['kind']} bbox={f['bbox']}\n  ```latex\n  {f['parser_latex']}\n  ```")
                else:
                    add("parser_formulas", f"- `{f['id']}` kind={f['kind']} bbox={f['bbox']} —— **解析层为空**(公式只在图上,按 bbox 在整页图上定位)")
        else:
            add("parser_formulas", "(本页无可引用的公式证据 ID;不得在 notes 新增 `$$` 块)")
        add("crops", "### 裁剪义务(crop_reads[] 按 block_id 逐条对应)\n")
        if crop_obl[p]:
            for c in crop_obl[p]:
                block_id = c.get("id") or Path(c["path"]).stem
                add("crops", f"- block_id=`{block_id}` path=`{c['path']}`(caption: {c.get('caption') or '(无)'})")
        else:
            add("crops", "(本页无 qualifying 裁剪图 → `crop_reads: []`)")

    if look:
        add("lookahead_semantic", "\n\n## 前瞻(仅供理解上下文,**不写、不审、不登记**)\n")
        for p in look:
            add("lookahead_semantic", f"### p.{p} semantic\n```markdown\n" + read(ingest / "semantic" / f"p{p:04d}.md").strip() + "\n```")

    raw_policy = "semantic-first"
    text, component_chars = render_packet_parts(parts, raw_pages, raw_reasons)
    if len(text) > a.max_total_packet_chars:
        missing_semantic = [p for p in pages if not semantic_pages[p]]
        print(f"PACKET-BLOCKED_OVERSIZE: chars={len(text)} > total_budget={a.max_total_packet_chars}; "
              f"raw_policy={raw_policy}; missing_semantic={missing_semantic}")
        print("  缩小 --pages 范围后重跑；若单页仍超限，该页不进 postwrite（看页图手写页卡、用 commit_page_card.py 提交），不得启动 judge。")
        return 2

    # 包体量守卫:超过 --max-packet-chars 就按 `\n## ` 边界拆成 packet.md、packet-2.md、……
    # (见 split_packet 文档字符串)。未超限时 packet_parts == [text],行为与拆分前完全一致。
    packet_parts, packet_warns = split_packet(text, a.max_packet_chars)
    # 多分片首份会多一行清单提示；该提示也必须计入硬上限。若刚好把首份顶过线，按扣除
    # 提示长度后的阈值重新装箱。分片数变化会让提示长度变化，因此做一个有界收敛循环。
    for _ in range(5):
        if len(packet_parts) <= 1 or packet_warns:
            break
        split_header = f"(本包共 {len(packet_parts)} 份,全部都要在第 1 轮并行 Read)\n\n"
        if (len(split_header) + len(packet_parts[0]) <= a.max_packet_chars
                and _lines(split_header) + _lines(packet_parts[0]) <= MAX_PACKET_LINES):
            break
        packet_parts, packet_warns = split_packet(text, a.max_packet_chars - len(split_header),
                                                  MAX_PACKET_LINES - _lines(split_header))
    if packet_warns:
        print(f"PACKET-BLOCKED_OVERSIZE: {len(packet_warns)} 个语义节超过单分片硬上限 "
              f"({a.max_packet_chars} 字符 / {MAX_PACKET_LINES} 行),不得启动 judge:")
        for heading, chars in packet_warns:
            print(f"  {heading}: {chars} chars")
        print("  缩小 --pages 范围；若超限节是单页证据，该页不进 postwrite（看页图手写页卡、用 commit_page_card.py 提交）。")
        return 2

    header = (f"(本包共 {len(packet_parts)} 份,全部都要在第 1 轮并行 Read)\n\n"
              if len(packet_parts) > 1 else "")
    component_chars["split_header"] = len(header)
    packet_chars = len(text) + len(header)
    if packet_chars > a.max_total_packet_chars:
        print(f"PACKET-BLOCKED_OVERSIZE: chars={packet_chars} > total_budget={a.max_total_packet_chars}; "
              f"raw_policy={raw_policy}; split_header={len(header)}")
        return 2

    a.out.parent.mkdir(parents=True, exist_ok=True)
    part_paths: list[Path] = []
    if len(packet_parts) == 1:
        a.out.write_text(packet_parts[0], encoding="utf-8")
        part_paths.append(a.out.resolve())
    else:
        for i, chunk in enumerate(packet_parts, start=1):
            part_path = a.out if i == 1 else a.out.with_name(f"{a.out.stem}-{i}{a.out.suffix}")
            part_path.write_text(header + chunk if i == 1 else chunk, encoding="utf-8")
            part_paths.append(part_path.resolve())

    raw_stats = {str(p): {"exists": raw_paths[p].exists(),
                          "original_chars": len(raw_original[p]),
                          "normalized_chars": len(raw_pages[p]),
                          "sent": bool(raw_reasons[p]), "reasons": raw_reasons[p],
                          "sent_content_chars": len(raw_pages[p]) if raw_reasons[p] else 0,
                          "sha256": hashlib.sha256(raw_paths[p].read_bytes() if raw_paths[p].exists() else b"").hexdigest()}
                 for p in pages}
    # component_chars 是唯一可加总口径；raw 原始/归一化体积只在 raw_pages 里作旁路统计。
    # 这里断言比事后报 unattributed 更可靠：新增 packet 组成却忘记打 tag 会立刻在测试/prepare 爆出。
    if component_chars.get("unattributed") != 0 or sum(component_chars.values()) != packet_chars:
        print(f"PACKET-FAIL:component telemetry 不闭合: sum={sum(component_chars.values())} total={packet_chars}")
        return 2
    image_counts = {"detail": len(pages), "crops": sum(len(v) for v in crop_obl.values()),
                    "total": len(images)}
    meta = {"source_id": manifest.get("source_id"), "pages": pages, "lookahead": look, "images": images,
            "image_counts": image_counts, "state_view": state_view_stats,
            "crop_obligations": {str(p): [c["path"] for c in crop_obl[p]] for p in pages},
            "crop_registry": {str(p): crop_src[p] for p in pages},
            "parsed_formulas": {str(p): parsed_formulas(load_layout(ingest, p)) for p in pages},
            "formula_sources": {str(p): formula_src[p] for p in pages},
            "packet_chars": packet_chars, "canonical_packet_chars": len(text),
            "parts": [str(p) for p in part_paths],
            "input_budget": {"max_part_chars": a.max_packet_chars,
                             "max_total_chars": a.max_total_packet_chars,
                             "raw_policy": raw_policy,
                             "raw_pages_sent": [p for p in pages if raw_reasons[p]]},
            "component_chars": component_chars, "raw_pages": raw_stats}
    if baseline_trim is not None:
        meta["baseline_trim"] = baseline_trim
    if baseline_cards_excluded is not None:
        meta["baseline_cards_excluded"] = baseline_cards_excluded
    a.out.with_suffix(".json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"packet: {a.out} chars={packet_chars:,} images={len(images)} pages={pages} lookahead={look} "
          f"parts={len(part_paths)} raw_policy={raw_policy}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
