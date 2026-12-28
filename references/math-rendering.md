# HTML 公式渲染规约与 latex2mathml 静默坑

> 第 1–10 条是通用事实，每条只留一行规则，编号不变（第 11–12 条引用它们）。第 11–12 条是本 skill 专属，全文在此。

1. 复杂公式不手拼冷僻 Unicode 上下标（实例：`᙭` U+1663 冒充 `ᵀ`）；σ=0.25、x ≤ y 这类简单单行式可用 Unicode。
2. 复杂公式（分式/矩阵/求和/上下标堆叠）源码一律写 LaTeX：块级 `$$...$$`、行内 `\(...\)`。
3. 渲染默认走构建期 `latex2mathml` 转 MathML：惰性导入、缺依赖 fail-loud 带安装命令、`--check` 冒烟断言；产物无 JS、离线可读。
3bis. `convert(tex, display=…)` 的 `display` 是字符串 `"inline"`/`"block"`，传 bool 报 `TypeError: cannot serialize False`。不认识的命令原样泄漏：`\arg\max` 写 `\argmax`（`\operatorname{arg\,max}` 渲成斜体单字母，`\operatorname*` 的 `*` 会漏出），`\Big\lfloor` 写 `\left\lfloor…\right\rfloor`，`\Bigl\{` 写 `\left\{`，`\text{}` 里的 `\%` 移到外面；生成器要有泄漏闸：0.39.17 起 `md_to_fragments.math_html` 逐个文本节点查，节点里有 `\`（`\backslash` 渲出的单个 `\` 除外）就停机，按源码给等价写法；`\\[4pt]` 行距、`\\*` 与 `\operatorname*` 的星号直接删掉。
4. 例外路线：页面允许 JS 且在线 → MathJax/KaTeX CDN；要 KaTeX 级排版且接受 Node 构建链 → 构建期 KaTeX。
5. 公式约定写进项目协议文档，不能只活在代码里。
6. markdown 表格单元格里 `\|` 静默降级成 `|`（范数变绝对值，探针不响）：表格内范数写 `\\|` 或 `\Vert`，竖线写 `\mid`；检测正则 `(?<!\\)\\\|`。
7. 「无字母数字的独立行内数学」探针不锚定行首行尾：逐个 `\(...\)` 查是否含 `[A-Za-z0-9]`。
8. 新增数学写法约定时用真 converter 渲一遍、比对输出的 Unicode 码位，不只看报错和泄漏。
9. `\Bigl\lvert` / `\big\lvert` / `\big\lVert` 会漏出 `\lvert` / `\lVert`（3.81.0 实测带反斜杠）：放大的绝对值写 `\Bigl| … \Bigr|`，放大的范数写 `\left\lVert … \right\rVert`，不放大写 `\lvert … \rvert`。
10. 行内公式里的裸 `>` 会先变成 `&gt;`：写 `\gt`（`\ge` 正常）。
11. **`verify_html.py` 的「未渲染 LaTeX 残留」闸（`latex_residue`，slot_check 逐节共用）扫定界符、表格分隔行与裸露的反斜杠**（`\(` `\)` `\[` `\]` `\begin{`、`$$`、单 `$…$`、`|---`、`\` 后跟两个以上字母或 `| { } % _ $ & # , ;` 之一）。
   反斜杠这一类是 0.39.17 加的：第 3 条的 `\arg` 类、第 9 条的 `\lvert` 类、`\Bigl\{` 漏出的 `\{`、`\text{}` 里的 `\%`，以及没写定界符的公式，以前机检全绿也会漏（课程 E U2 第一版 15 处、U4 2 处；0.39.17 回归时本机还有 23 页 163 处）。
   可见文本跳过 `<annotation>`（KaTeX 一类渲染器存的 TeX 源码，浏览器不显示）；单个字母（`\n`）不报。新页由 converter 的泄漏闸在构建期拦下（第 3bis 条），这一条兜住存量页和散文。
12. **批注框的阅览态用 Temml 运行时渲染，默认 `fences:"all"` 会把任意两个 `$` 之间的文字当公式**（2026-10-20 实测）：
   「API 成本 $5 比 $10 低」「echo $HOME and $PATH」「`"$HOME" "$PATH"`」都会渲染出错位的公式。这是读者在浏览器里粘贴的内容，
   构建期的第 1–11 条管不到它。现行做法（`templates/base.html` 的 `memoMathSource` + `MEMO_MATH_DELIMS`）：渲染器只认
   `$$`、`\[ \]`、`\( \)` 和 `equation/align/…` 环境；单个 `$…$` 先按 Pandoc 规则筛——`$` 内侧不贴空白、右 `$` 后不是数字、
   内容含 `\ ^ _ { } = + < >` 之一或只是一个字母——通过的才转成 `\(…\)`。只作用于派生显示串，批注原文不改。
   已知取舍：`$x^2$3`（右 `$` 后紧跟数字）不再渲染，要写成 `$x^2$ 3`。
   映射对照（分隔符、筛选规则、新旧用例、其余粘贴行为）在 `templates/memo-math-mapping.md`；回归在 `tests/test_media_skill_gates.py::test_memo_single_dollar_should_follow_pandoc_rule`。
   存量页用 `upgrade_study_interactions.py` 升级；它遇到进度标签不在 `#progress` 之后的页面（标签在 topbar 内）会拒绝并报错，
   不要强行合并——那类页面手工并入批注 JS 段。
