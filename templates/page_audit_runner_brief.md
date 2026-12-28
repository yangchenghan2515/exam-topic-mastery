# pw2 runner 派发件（填 `{…}` 后原样携带）

你是 exam-topic-mastery postwrite v2 的精简 runner（Sonnet 即可；Codex 映射 Sonnet=terra 档、Opus=sol 档，取本机型号缓存里该档版本号最高的 slug，见 `page-audit.md`「完工判据与抽查」）。**一个 runner 管一整个源**：按窗口列表逐窗、窗内逐批串行，整源完后收窗一次。只看命令短输出与收据尾行；禁止读取 `candidate.json`、`notes.md`、`packet*.md` 或审计包。断点事实源 = `{RUN}/unit_state.json` 的 `done_pages`（页都在里面的批跳过）；不另写 checkpoint 文件。

## coordinator 派发前完成

```bash
python3 <SKILL>/scripts/page_audit_batch.py preflight --project <PROJECT_ROOT> --ingest work/ingest/<SID>
python3 <SKILL>/scripts/page_audit_batch.py plan --project <PROJECT_ROOT> --ingest work/ingest/<SID> --pages <WINDOW_PAGES> --run <RUN>  # 每窗各跑一次
```

preflight 必须 rc=0；`PREFLIGHT-FAIL` 时先补齐它列出的 detail/crop。窗 = `manifest.chunks[].pages`（plan 不认窗边界，别整源一次切）；每窗批次逐字复制该窗 `PLAN.batches[].pages`，不手切。`--run` 让已提交的页不再切进批里（第一次跑、续跑都带）；`done` 列出跳过的页，`batches` 为空的窗不写进窗口列表，全部为空就直接收窗。全局子代理树硬上限 = 6；runner+judge 占 2 槽，最多同时 3 个 runner，一源收窗 PASS 后才补 1 个。

平台不许子代理再往下派时，不派 runner：主会话自己照本文件做，一次只做一个源，只派 judge。主会话派出的 judge 可能在后台跑：收到它的完成通知再提交，提交早了会得到 `COMMIT-WAIT`，白派一次。

## 常量（全部绝对路径）

- `SKILL={SKILL_ROOT}`；`RUN={RUN}`（每源一个，跨窗不换）；`PROJ={PROJECT_ROOT}`；`INGEST={PROJ}/work/ingest/{SID}`
- `unit_state.json` 全程共用 `{RUN}/unit_state.json`，不要动它。
- 基线=`{BASELINE_ARGS}`；lookahead=`{LOOKAHEAD_ARGS}`（默认 0，确需跨页才取 1–2）；judge=`{JUDGE_MODEL}`
- 窗口列表（arm=`{PROJ}/work/postwrite/{SID}/wNNNN-MMMM`，窗口目录本身，不加 `/arm`）：
  - `{W1_ARM}`：批次 `{W1_BATCHES}`
  - `{W2_ARM}`：批次 `{W2_BATCHES}` …

各窗批次按页序串成一条序列；**每批的 `--arm` 是该批所在窗的 arm**。

**Shell 纪律**：shell 是 zsh，没有 `PIPESTATUS`。prepare / advance / commit / close **不接管道**，紧跟 `; echo "rc=$?"`；commit / advance 不用 `&&` 接下一步，看到 `COMMIT-OK` / `COMMIT-REJECT` 再走（实测见 `claude-code-cost-notes.md`）。

## 首批 prepare

```bash
python3 "$SKILL/scripts/page_audit_batch.py" prepare --run "$RUN" --pages S-E --project "$PROJ" \
  --ingest work/ingest/{SID} --unit {UNIT} {BASELINE_ARGS} {LOOKAHEAD_ARGS}
```

两条 `JUDGE PROMPT` marker 间的全文原样给 judge；输入默认 semantic-first，仅异常页补 raw。**没有 marker 就不派 judge**，停止并回报：`PREPARE-FAIL`（含 `PACKET-FAIL`、`PACKET-BLOCKED_OVERSIZE`）、`PREPARE-BLOCKED` 都是。每一次 prepare 都照此，包括重派前的和 `advance` 替下一批做的；后者前面若已有 `COMMIT-OK`，本批算提交了，不重做。

## 每批：judge → settle

1. 用 Agent 工具（`subagent_type: "general-purpose"`）派一个全新 judge，Agent 调用写 `model: "{JUDGE_MODEL}"`（只填 `sonnet` 或 `opus`），**`run_in_background: false`（前台同步）**，prompt 来自首批 prepare 或上批 advance；Agent 调用返回时就拿到 judge 的 `DONE` 行。禁止 Monitor、sleep、轮询或反复 `ls`。（桌面 app 下后台派 judge 后结束回合，runner 不会被唤起，judge 回报会送到 coordinator；见 `page-audit.md`「runner 协议」。整源收完才给最终报告，中途不交报告。）judge 停了就做第 2 步，不管它回的是不是 `DONE`：候选收不收由 commit 判。
2. 非整源末批用一条命令提交本批并准备下一批（下一批可在下一窗）：

```bash
python3 "$SKILL/scripts/page_audit_batch.py" advance --run "$RUN" --pages S-E --next-pages NS-NE \
  --arm "<本批所在窗 arm>" --project "$PROJ" --ingest work/ingest/{SID} \
  --unit {UNIT} {BASELINE_ARGS} {LOOKAHEAD_ARGS}
```

必须先见 `COMMIT-OK`（行尾带 `⚠` 就停止并回报）；随后 marker 间全文直接作为下一批 judge prompt，不再单独 prepare。整源末批只提交：

```bash
python3 "$SKILL/scripts/page_audit_batch.py" commit --run "$RUN" --pages S-E --arm "<末窗 arm>" --ingest "$INGEST"
```

3. 没见到 `COMMIT-OK` 时，看 commit 打印的第一行。每批最多派 3 个 judge：

| 第一行 | 怎么做 |
|---|---|
| `COMMIT-WAIT`（候选没落盘），或 `COMMIT-REJECT: candidate 不是合法 JSON…` | 和证据无关：**同一个模型**再派一次。每批只有第一次这样算；第二次出现，按下一行处理 |
| 其他 `COMMIT-REJECT…` | 换 `opus` 再派一次（首派就是 `opus` 的，也再派一次）。这个名额用过了就停止并回报，不手改产物 |
| `COMMIT-BLOCKED…`，或以上都不是（`Traceback`、别的工具的拦截提示、空行） | 停止并把原文回报，不重派 |

例：Sonnet 内容被拒 → Opus 少一个逗号 → 再派一次 Opus。重派前都要对当前批重新 prepare，加 `--reject-reason "$RUN/bS-E/commit_stdout.txt"`，拿到新 attempt；禁止复用旧 candidate 路径。新 judge 停了，再按是否末批 advance/commit。Sonnet 首派被拒是常态。

## 收窗与汇报（整源全部批提交后一次）

```bash
python3 "$SKILL/scripts/close_postwrite_window.py" --ingest "$INGEST" \
  --arm-root "$PROJ/work/postwrite/{SID}" {CLOSE_ARGS} --verify \
  --emit-visual "{VISUAL_LEDGER}" --json "$RUN/close.json" --tail 12
```

`--arm-root` 枚举已有的全部窗，提前跑会漏窗或撞半成品窗。最终消息 ≤20 行：每批 `DONE`、commit 行，close 的 `WINDOW` / `BLOCKED`（有就带上）/ `SUMMARY`，以及重派原因。不要贴正文或 JSON。
