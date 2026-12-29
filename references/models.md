# 各步用什么模型、工具叫什么

只写档位，不写版本号：版本号过几个月就过时。实际能选到哪一档，以你手上的工具当天列出来的为准。

| 步骤 | 档位 | Claude Code | Antigravity | Codex（按文档，未实测） |
|---|---|---|---|---|
| 主会话、规划（3A、3B） | 强 | Opus | Neon（要付费档） | sol 档 |
| 写作、逐页核对首派 | 快 | Sonnet | `flash` 档 | terra 档 |
| 忠实性核对、冷读、被拒后重派 | 强 | Opus | `pro` 档 | sol 档 |
| 跨厂商冷读 | 强，换一家 | 见 [`cross-vendor.md`](cross-vendor.md) | 同左 | 同左 |

- 派子代理时每次都写明档位。不写就继承主会话，快的活会用贵的模型做。
- 脚本打印的 `TASK` 行里，`model` 写的是 Claude 的名字：`opus` 是强档，`sonnet` 是快档。在别的工具里照上表换成那一家的档位。
- 核对和冷读不换成快档。一次对照里，Opus 一个读者找回 15 条里的 12 条，Sonnet 找回 6 条，见 [`critic-protocol.md`](critic-protocol.md)「每节几个读者」。
- 选不到表里的强档，先告诉用户，让他定用哪一档，再开工。
- 跨厂商冷读开不开、用哪一家，开工时问用户一次，结果写进 `course.json`。续做时不重问，只比一次：主会话和 `cross_vendor.vendor` 是同一家，这一轮就不跑，告诉用户换一家。

## 专用代理（只有 Claude Code 有，可选）

`note-writer`、`note-checker` 两份定义在 `templates/agents/`，复制到 `~/.claude/agents/` 才生效。它们不带 CLAUDE.md、记忆索引和 skill 清单，工具也收窄了。理由：通用子代理每个开局多带约 8.7 万 token；同一讲课程笔记（计划、写作两份、整篇核对）5.00 美元，换成这两份 3.08 美元（2026-12-28 各跑一次，官方价折算）。

| 任务 | `subagent_type` | 工具 |
|---|---|---|
| 课程模式的本讲计划和写作（`writing_tasks.py` 的 `TASK`） | `note-writer` | Read、Write、Edit、Bash |
| 整篇核对（`review_tasks.py note` 的 `TASK`） | `note-checker` | Read、Write |
| 其他任务 | `general-purpose` | 全部 |

- 会话认不到这两个类型时，照旧派 `general-purpose`，提示词和验收不变，告诉用户这次会贵一些。定义是本回合才放进去的，下个回合就认得到；还没有就新开会话。
- 定义里没写模型，`model` 照 `TASK` 传；漏了会跟着主会话用强档，不报错。
- 其他任务没试过。逐节核对、冷读和备考检查里，有的要在文件里按关键词搜，`note-checker` 没有搜索工具，不要直接套。

## 工具名对照

skill 里照 Claude Code 的叫法写。在别的工具里照这张表换。

| skill 里的写法 | Claude Code | Antigravity（2026-12-28 实测） | Codex（未实测） |
|---|---|---|---|
| `<skill>`、`scripts/` | `~/.claude/skills/` 下本 skill 的目录 | `SKILL.md` 所在的目录，写绝对路径 | 同左 |
| 用 Agent 工具派子代理 | Agent 工具，`subagent_type: "general-purpose"`；课程模式和整篇核对见上文「专用代理」 | `invoke_subagent`，`TypeName: "self"`，`Role`（几个词的职位名）和 `Prompt` 必填。不用 `research`，它不能写文件 | 派 subagent，要求从空白上下文开始 |
| `model: "opus"` / `"sonnet"` | 照写 | `Model: "pro"` / `"flash"` | 名字以 `-sol` / `-terra` 结尾的型号 |
| `effort` | 照传 | 没有这个参数，不传 | 推理强度 |
| `run_in_background: false`（前台等结果） | 照写 | 没有前台派法，一律后台。派完就结束这一回合，完成时系统会唤醒；不轮询，不 `sleep`。子代理也能这样再派子代理，完成消息会回到派它的那个 | 等 subagent 交回再往下做 |
| `Read` / `Write` | 照用 | `read_file` / `write_file`、`edit_file`；分段读用 `StartLine`、`EndLine`，PDF 用 `DocumentOptions` 写起止页。覆盖已有文件要写 `Overwrite: true`，不写会失败 | 平台自己的读写工具 |
| Bash 跑命令 | 照用 | `run_command` | 平台自己的命令工具 |
| 停掉还在跑的子代理 | 停止任务的工具 | `manage_subagents`，`Action: "kill"` | 平台自己的办法 |
| 弹窗选择 | `AskUserQuestion` | `ask_question` | 在对话里问 |
| 看图 | `Read` 打开 PNG | `read_file` 打开 PNG | 用看图工具打开 PNG |
| 命令里的 `python3` | 照写（系统的 `python3`） | 改用 `<skill>/.venv/bin/python`。笔记有公式时先确认它装了 `latex2mathml`：`bootstrap.py` 不装这个包 | 同左 |
| `wrap_up` 交接按钮、`/clear`、`handover` | 有就用 | 都没有。做完一段就说明进度，请用户开新会话接着做 | 同左 |
| `.claude/settings.json` 放行规则 | 照 [`setup.md`](setup.md) 加 | 不适用，用 Antigravity 自己的权限设置 | 不适用，用 Codex 自己的权限设置 |

- 派子代理的消息里，先把工具名和 `python3` 换成本平台的写法再发。子代理看不到这张表。
- 脚本打印的 `TASK` 行照 Claude Code 的名字写，派发时照表换。
- 上表 Antigravity 一栏里，停子代理、弹窗、PDF 分页和 `Overwrite` 是它在实测里自报的，没有逐条复核。
- 平台不许子代理再派子代理时，逐页核对由主会话自己派，做法见 `templates/page_audit_runner_brief.md` 开头。
