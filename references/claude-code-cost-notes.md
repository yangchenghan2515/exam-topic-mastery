# Claude Code harness 成本事实：headless 裁上下文与 JSONL usage 口径

> `scripts/run_cost.py` 在本 skill。0.47.0 起本 skill 不再起 headless `claude -p`，下面讲 headless 的几节是历史实测，留给别的项目查。
> 「headless 裁上下文」「JSONL usage 口径」两节只留规则摘要；其余各节是本 skill 的实测，全文在此。

## headless `claude -p` 派轻量任务必须裁上下文（2026-09-01 实测）

带 `--safe-mode --strict-mcp-config --tools <最小工具集> --exclude-dynamic-system-prompt-sections`：不裁时同一空转任务 75.2k 当量，裁后 3.2k。`--safe-mode` 连 hooks 一起关。`--output-format json` 自带 usage 与 `total_cost_usd`。
逐页核对、写作和核对由当前会话派子代理，用不上这组旗：写作首轮上下文以前裁剪后 5.4k，通用子代理是 67k–74k（2026-12-28 那台会话是 96k）；换成专用代理定义可以降到 1 万以内，花费对比见下文「压 Agent 子代理的开局上下文」一条。

## headless `claude -p` 可能被账号侧整体禁用（2026-10-18 实测，Claude Code 2.1.292）

课程 E v4 重跑时，同一台机器、同一个 claude.ai 账号的 headless `claude -p` 一律返回
HTTP 403 `oauth_not_allowed_for_organization`（「Your organization has disabled Claude subscription access for
Claude Code」）。09-29/30 同机同账号跑 135 个 headless judge 时还正常，说明是服务端策略在两次之间变了。
文档（code.claude.com/docs/en/errors）说这是服务端组织设置，**重新登录、本地配置、环境变量、CLI 旗都改不了**。
同一时刻 Claude 桌面 app 的 Code 标签会话和其中的 Agent 子代理照常可用（走宿主侧认证）。

- **在驱动器里的表现**（`pw2_drive.py`，0.47.0 已删）：judge 约 3 秒返回、`cost_usd=0`、`judge_ok=False`，commit 报
  `COMMIT-WAIT … candidate 尚未落盘`，sonnet 和 opus 各试一次后 `WINDOW-FAIL`。收据的 `judge_note` 里才有真因。
  24 个源会在几秒内全部空跑完，日志看起来像「批次没过」而不是「认证失败」。
- **整源开跑前先做一次登录预检**：用 judge 同一套裁剪旗跑 `claude -p "只回复 OK" --output-format json …`，
  `is_error=true` 就停，别进批循环。课程 E v4 的 `tools/judge_all.sh` 是这个写法。
- **出路**：① 自己在 shell 里配 `ANTHROPIC_API_KEY`（`-p` 模式下有 key 就优先用，费用记 Console 账户）；
  ② 改走 runner 子代理路线（`page-audit.md`「runner 协议」），judge 由 Agent 子代理担任。
- **2026-10-19 复测仍不通（CLI 2.1.303，以及桌面 app 内置的 2.1.299）**：`claude auth status` 正常，
  keychain 令牌当天刷新过；`env -i HOME PATH` 干净环境、改用 app 内置二进制，结果都一样。文档现名错误码 `oauth_org_not_allowed`，
  与早先的 `oauth_not_allowed_for_organization` 是同一类。文档没写 Pro 个人组织在哪关这个开关；GitHub issue
  anthropics/claude-code#82700 报告同症状（个人 Pro、重登无效），唯一确认的出路是 Console API key。
  **不要尝试借桌面 app 的宿主认证通道（SDK host auth refresh / messaging socket）给 headless 进程供令牌**——那是在绕服务端访问策略。
- **2026-10-19 已解决：重新登录即恢复**。CLI keychain 里的登录还记着换套餐以前的 `subscriptionType`；
  `claude auth logout` → `claude auth login`（选 Claude 订阅账号）后 `auth status` 变成现在的套餐，headless `-p` 立即恢复。
  裁剪旗探针首轮上下文 3.4k（Agent 子代理 74k）。**所以「重新登录改不了」对本例不成立**：报这个错先看 `claude auth status`
  的 `subscriptionType` 是否与当前套餐一致，不一致就重登一次再下结论。`total_cost_usd` 是牌价折算，订阅登录下实际扣的是套餐额度。
- **退而求其次：压 Agent 子代理的开局上下文**。实测首轮：deep-reasoner / general-purpose（全工具）约 74k；
  claude-code-guide（只有 Bash、Read、WebFetch、WebSearch）约 53.5k → 工具 schema（含 MCP）约占 20k。
  其余约 54k 是系统提示 + 全局与项目 CLAUDE.md（课程 E 两份合计约 4.5 万字符）+ 技能清单。
  给 writer/critic 定义专用 agent：`tools:` 收窄到用得上的几个，再写 `omitClaudeMd: true`，CLAUDE.md、记忆索引、技能清单和延迟工具清单都不带。
  （早先写的「CLAUDE.md 这块 Agent 子代理去不掉」已作废。）2026-12-28 在桌面 App 会话里实测一讲课程笔记（计划、写作两份、整篇核对）：
  首轮约 96k → 写作代理 9.9k、核对代理 8.2k；一讲 $5.00 → $3.08，headless 那次 $3.51。产物没看到明显变差，只有一讲。
  定义写成 `~/.claude/agents/note-writer.md`、`note-checker.md`（刚放进去的当回合认不到，下个回合就有了；还没有就新开会话）；本 skill 的课程模式在用（`models.md`「专用代理」），别的任务没试过。
- **runner 子代理路线的实测成本**（课程 E v4，437 页，judge 用 Sonnet 5.5）：judge 140 个会话 $38.67
  （$0.088/页，缓存写占 64%、output 只占 20%），runner 24 个 $11.66（$0.027/页），合计 $0.115/页；
  v3 headless 路线（Sonnet 5）是 $0.142/页、output 占 57%。两边模型版本不同，差价不能全算在路线头上。

## 后台派的孙代理不唤起子代理（2026-10-18 课程 E v4 实测，Claude 桌面 app Code 标签 · CLI 2.1.292）

- 首批 3 个 runner 照旧协议后台派 judge、结束回合，**都没有被唤起**：runner 当场交出「中途报告」，被 harness 记为完成；judge 的 `DONE` 回报直接送到**顶层 coordinator**。coordinator 只能逐批 SendMessage 转回去，每批多一轮编排。
- 改成前台同步派 judge（Agent 调用传 `run_in_background: false`）后，runner 在同一回合拿到 judge 的 `DONE` 行。（2026-10-20 CLI 2.1.304 复测：结论仍成立；但 Agent 返回值只是一句「报告已作为消息送达」的指引，`DONE` 行作为单独一条 agent-message 送达 runner。）后续 21 个 runner 都自己跑完整个源直到收源，中转 0 次、Monitor 0 次。
- 早先 课程 F 实测「后台派、结束回合、自动唤起」是成立的（190 次 Monitor 那条；原在 `page-audit.md`「runner 协议」，0.39.5 起移到 `CHANGELOG.md` 0.39.5 节），所以这是**环境依赖**，不是旧结论写错了。

## runner 在 zsh 下的两个坑（2026-10-18 课程 E v4 实测，macOS · Claude 桌面 app · CLI 2.1.292）

- Bash 工具的 shell 是 **zsh**，没有 `PIPESTATUS`。24 个 runner 几乎都写了 `close … | tail; echo ${PIPESTATUS[0]}`，结果拿不到收源命令的 rc，只能从 `WINDOW … rc=0` 和 `SUMMARY … verify=PASS` 两行推断。
- **管道加 `&&` 会把 REJECT 当成功往下走**：`commit … | tail && <下一步>` 里，rc 是 `tail` 的（恒为 0）。有 3 个 runner 在 `COMMIT-REJECT` 后照样写了「完成」记录、提前 prepare 了下一批，事后才删掉假记录、重做被拒批。模板现在以 `commit_receipt.json` 为断点事实源，所以假记录不再有害；但下一步仍必须看到 `COMMIT-OK` 才走。
- 规则（`templates/page_audit_runner_brief.md`「Shell 纪律」）：这几个命令不接管道（输出本来就短，`close` 自带 `--tail`），紧跟 `; echo "rc=$?"`。

## Sonnet judge 首派被拒的频率与形态（2026-10-18 课程 E v4，Agent 子代理 judge，Sonnet 5.5）

- **pymupdf4llm 源**：7/≈133 批（≈5%）。5 次是候选里的 `$$` 公式块与 `formula_decisions` 不一一对应（拒因形如 `notes=4, decisions=5`，或数目相等但对不上号），2 次是候选 JSON 非法（`Extra data`、缺逗号）。
- **MinerU 源**：5/≈31 批（≈16%），全部是公式对应类。被拒更多，是因为 MinerU 的公式块更多、更碎（L08 p5 一页 24 个），要对号的条目随之变多。
- **换 Opus 重派后 12/12 一次通过。**
- 一个 Opus 重派 judge 自报的修法：每个 `$$` 块写成单行，内容与对应 decision 的 `latex_final` 字节一致，页锚放到块前的正文里，别放进 `$$` 块。这只是单个 judge 的自述，没有做过对照验证，不能当成已证实的根因。

## 图片 token 实测（2026-11-16 统计；数据是 课程 A / 课程 B v1 与 v2 在 10-26 至 11-08 的运行，CLI 版本未记）

- **每张图的 token ≈ 宽 × 高 ÷ 750，另加约 50–120 token 的固定开销。** 2026-11-16 复核：课程 A / 课程 B 写作会话里只读一张图的 113 个回合，读图前后的上下文增量减去上一轮输出，除以按实际发送尺寸算的公式值，中位 1.10；按图大小分桶是 1.03–1.27，小裁剪图因固定开销占比大而偏高。token 审核 11-14 用 1280×720 视频帧 3 013 张（中位 1 226，公式 1 229）、1414×2000 页图 474 张（中位 3 752，公式 3 771）得到同样结论。同日先写进这里的「约为公式的 4 倍」（40 张样本）不成立，已改正；p90 达 4.3 的回合里另有别的内容进上下文，不能当单张图的成本。
- **图片不是花费主因。** 下面的占比是按「4 倍」换算算出来的，按 1 倍换算约为它的四分之一（估，未重算）；token 审核按 1 倍算，本 skill 相关会话里图片占 2.3%。原数：写作阶段（330 个 headless 会话）图片占花费 2–6%，判读阶段（1635 个 judge 会话）占 7.5–9.5%。计入了图进上下文后每轮的缓存读。同项目同模型里，读过图的写作会话不比没读图的贵。
- **HTML 内嵌图不花模型 token。** `md_to_fragments.py` 在构建时把图转成 data URI；10-24 后 课程 A/课程 B 相关的 4861 个会话里，只有 8 个把内嵌 base64 读进过上下文，最多一次约 2.9 万字符。
- v1→v2 写作每任务花费上升，原因是 0.39.15 把写作模型换回 Opus；每任务的 token 量和读图数 v2 反而更少。统计脚本没留存；做法是按收据的 session_id 找 transcript，数 tool_result 里的 image 块。

## Claude Code JSONL usage 统计口径（2026-08-27 实测）

聚合 JSONL usage 必须按 `requestId` 去重（同 id 取最后一条），逐行累加虚高约 2×；缺 `requestId` 的行跳过，不回退 uuid。子代理 transcript 在 `<sid>/subagents/agent-*.jsonl`，`~/.claude` 与 `~/.claude-account*` 都要扫。缓存写计费：主会话与 headless 按 1h（2×），Agent 子代理按 5m（1.25×）。
本 skill 的实现：`scripts/run_cost.py`。

## 写作层降本 A/B（2026-10-19 课程 E v4，CLI 2.1.303，同一份任务书重写 U5 s07–s09）

| 组 | 驱动 · 模型 · 规格输入 | CLI total_cost_usd | 轮数 | 均上下文/轮 | 输出(含思考) |
|---|---|---|---|---|---|
| A | headless · Opus xhigh · references 全文 | $4.39 | 35 | 105k | 103k |
| B | headless · Sonnet xhigh · 全文 | $2.34 | 45 | 89k | 114k |
| C | headless · Sonnet xhigh · 项目内规格摘要（约 5k 字） | $1.76 | 30 | 59k | 92k |
| D | 同 C，effort=medium | $0.64 | 17 | 35k | 27k |
| E | 同 C，effort=high | $1.19 | 28 | 60k | 54k |
| F | 同 C，effort=medium + slot_check 门禁 | $0.66 | 22 | — | 25k |

- 质量代理（真 converter 0 残留 + 每节一次 headless 冷读）三组同档，承重卡点 1/2/1 且类型相同。
- **Agent 子代理 transcript 的 output_tokens 疑似少计**：同任务原 Agent 版 JSONL 去重后只有 4.8k 输出，headless 结果 9–11 万。拿 `run_cost.py` 比 Agent 与 headless 时，output 一侧不可信（judge 那次「CLI 与 JSONL 逐会话相等」只对 headless 成立）。
- headless 剩下的大头：输出（effort=xhigh 时思考约占输出 2/3）与 1h 缓存写（单价是 5m 档的 1.6 倍）。几轮就结束的小任务（如冷读 critic）headless 不比 Agent 便宜（$0.26 vs $0.21）。
- D 组的代价：篇幅更薄（s09 995 字 vs 1900）、python 验算 3 次 vs 7、converter 自检没逐节跑、整节一次 Write 不分批落盘；数值抽查无误，冷读同档。课程 E 定的默认：T0/T1 用 medium，T2 和疑难节用 xhigh，单元收尾的 build/verify 与 critic 照跑兜底。
- E 组（high）：验算 9 次、s09 回到 1417 字、停想补回；但 s08、s09 仍缺真题型变体与常见错误（D 同），说明 effort 不保证 exam 闭环槽位齐全。于是 T1 维持 medium，改加 `slot_check.py` 机械检查（0.38.5）：F 组一遍通过、成分写齐、成本与 D 持平。

## 5 小时用量上限全账号共用；headless 超时按任务类型设（2026-11-10 课程 A v2 critic 实测，CLI 版本未记）

- **5 小时用量上限是整个账号共用的**，同时在跑的别的会话也算在里面。课程 A v2 critic 阶段撞线两次，其中一次名义花费约 $36 就撞上（当时有别的会话同时在跑）；P6 r2 一次续跑名义 $67 加 7 路处置却没有撞线。所以撞线前能花多少不固定，大批 headless 任务要按额度分批派（来源原话「写计划时要按额度分批」）。做法建议（不是实测）：每批结束都落盘收据，被掐断后从收据续跑。
- **headless 进程偶尔挂住**：U5a s12 的一个进程挂了 30 分钟，同一时刻 API 探针正常。课程 A 驱动原先的 3600 秒超时太长。超时按任务类型设：冷读 900 秒，忠实性 1500 秒，辅助节忠实性（`faith_aux`）1800 秒（冷读、忠实性的正常耗时分别约 1–2 分钟、3–5 分钟；数值出处是当时的驱动脚本）。超时按普通错误重试一次。
