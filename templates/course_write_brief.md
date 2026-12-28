# {{UNIT}} 写作任务书 {{I}}/{{N}}

<!-- outputs: {{OUTPUTS}} -->
{{EFFORT}}
写 {{IDS}} 这几节。{{SCOPE}}

先读，各读一次：
1. `work/course-rules.md`（全课规则，和下面规格冲突时以它为准）。
2. `{{DRAFT}}/plan.json`：`notes` 和你要写的各节条目。`points` 每一条都要写进正文，`watch` 要照顾到，`figures` 列的图都要用（图在 `{{FIGDIR}}/`，正文里从 `figures/` 写起）。
3. `{{EXCERPT}}`：本讲目标、误解、读者基础、自测题草案、编者按素材。
4. 源，只读你那几节 `window` 和 `points` 点到的部分，写到哪节读到哪节：
{{READS}}
5. `{{SKILL}}/templates/writer_spec_digest.md` 全文；`{{SKILL}}/references/md-note-spec.md`「内容政策」「视觉合同」两节{{AUXREAD}}；`{{SKILL}}/references/granularity-spec.md` §1.5、§2(c)(d)；有公式的节再读 `{{SKILL}}/references/math-rendering.md`。

写法：主讲理解目标的节 600–1800 字（机制要讲全，这里优先于规格的 1200 字上界；出页时的偏长提醒可以放行），其余 400–1200 字。注释写 `<!-- unit: <单元型> tier:<T0 或 T1> goal:<照 plan>{{EXAMKEY}} -->`。把要点讲成能读懂的论证，不要逐条罗列。图注写明图证明什么。
{{FIELDS}}
{{AUX}}
回报：每节字数、没落下的要点（没有就写无）、没把握的点。
