# 本讲计划：{{UNIT}}

你是本讲计划的作者，不写正文。只写一个文件 `{{DRAFT}}/plan.json`，再把选中的图复制到 `{{FIGDIR}}/`。不写任务书、计划说明或别的说明文件。

先读（各整份读一次，不重复读）：
{{READS}}

`plan.json` 的格式：

```json
{"schema_version": 2, "unit": "{{UNIT}}", "notes": ["全讲提醒，每条一行：字幕缺口、识别错的词、容易混的术语"],
 "sections": [
  {"id": "front", "file": "00-front.md", "role": "preamble", "points": [{"t": "全讲", "p": "…"}]},
  {"id": "s01", "title": "…", "file": "01-<slug>.md", "goal": "none",{{EXAMKEY}} "window": "00:00:01–00:03:59，或课件的标题",
   "points": [{"t": "00:01–01:43", "p": "一条内容要点，一句话"}],
   "figures": [{"id": "<视频id>-t000345-<slug>", "file": "{{FIGDIR}}/<视频id>-t000345-<slug>.jpg", "t": "03:45", "p": "这张图证明什么"}],
   "watch": "可选：这一节要防的误解或要分清的说法，一句话"},
  {"id": "glossary", "file": "20-glossary.md", "role": "concepts"},
  {"id": "pitfalls", "file": "21-pitfalls.md", "role": "pitfalls"},
  {"id": "summary", "file": "22-summary.md", "role": "summary"},
  {"id": "quiz", "file": "23-quiz.md", "role": "quiz", "points": [{"t": "…", "p": "…"}]}]}
```

要求：
- 正文 {{COUNT}}，按讲者的论证分，不照搬视频章节表；有课件的，以课件标题为骨架。各节合起来覆盖主源全部内容；规格写明舍弃或压缩的段，压成概览节。规格点名的补充小节放在相关正文节后面。
- 每节 `goal` 填它服务的理解目标编号（几个就用英文逗号连写），没有就写 `none`。本讲的理解目标：{{GOALS}}，每个都要有一节主讲。
- 本讲目标模式是 {{PROFILE}}。主讲理解目标的节写三个字段：
{{FIELDS}}
- 规格对账：规格里本讲的每条误解、每条必带视觉、编者按素材里和本讲有关的每个前提，都要落到某一节，在 `notes` 里写一行「对账：…→sNN」；不用的写明理由。{{EXAMRULE}}
- 要点是写作者的内容清单：主源里承重的论点、例子、数字、限定词都要有，一条一句，带时间或课件标题。不替写作者拟段落、小标题和引语。
- 图选 4–8 张，画面必须对得上要点；没有合适的画面可以少于 4 张。复制用 `python3 -c "import shutil; shutil.copyfile(…)"`。
- 写完用 `python3 -c` 读回一次，确认是合法 JSON、图文件都在。

回报：节数、图数、没把握的点，各一行。
