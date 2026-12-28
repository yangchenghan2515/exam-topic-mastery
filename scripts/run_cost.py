#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""从 Claude Code / Codex 会话 transcript(JSONL)算成本,供每次跑批完出「当量/页」。

逻辑照搬早期的统计脚本:同一个 requestId 的 `usage` 会随每个 content block 重复出现一行,
dedup 时取**最后一条**(dict 赋值覆盖,不是累加):直接逐行累加会把用量算成约 2 倍(实测 166 行 usage / 81 个唯一
requestId,累加会虚高)。

**比较成本看美元,不看当量**:美元按模型牌价分项计(input / 缓存写 5m·1h / 缓存读 / output),
见 `PRICES`。2026-10-06 对账:课程 E 135 个 headless judge 会话,按 requestId 去重取最后一条后
用本表算出的美元与 CLI 自报的 total_cost_usd 逐会话相等(比值 1.000),output_tokens 也逐个相等
——08-31 记的「JSONL output_tokens 偏小」在 2.1.x 的去重口径下不成立。

当量 = 非缓存 input + cache_creation_input_tokens + 0.1 × cache_read_input_tokens,只为与历次
Phase 报告可比而保留;它不含 output、缓存写按 1× 算,而实测美元账里 output 与缓存写是大头,
拿当量排优化项会排错。

Codex 的 `token_count.total_token_usage.input_tokens` 已包含 `cached_input_tokens`；读取每个
transcript 最后一条累计值后先相减，避免把缓存输入同时按原价与折扣价重复计算。

分类:transcript 相对 `--session-dir` 的路径**不含目录分隔符**(即直接落在 --session-dir
下,而不是嵌套在某个子目录里)→ kind=main(早期统计脚本里的同一
概念,这里直接并入 kind,不再拆成 main:/sub: 前缀);其余一律视为子代理 transcript,按其
首条 user 消息文本的关键词分类,规则抄早期统计脚本并新增 judge / runner 两类,
一条都不中归 other。

用法:
  run_cost.py --session-dir <目录> [--pages N] [--json out.json]
输出:一张表(kind / transcripts / requests / new(input+cache_creation) / cache_read /
当量 / 占比 / 美元 / 美元占比 / 均上下文每轮)+ 合计行 + 美元分项 + 三个比例(缓存读占输入侧
token、output 占美元、平均每轮上下文);给了 --pages 则额外打印「当量/页」「美元/页」;
--json 落盘同构的机器可读版本(含逐 transcript 明细 `rows`)。
退出码:0 正常;2 参数错误(如 --session-dir 不是目录)。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
from pathlib import Path

# 子代理分类规则,抄自早期统计脚本(writer-verifier/extraction-worker/critic/codex
# 四类原样保留),新增 judge / runner 两类。main 不在这里判——由调用方按路径是否嵌套决定
# (见 scan_file),因为「是不是主会话」是结构事实,不该靠首条 prompt 的措辞猜。
CLASSIFY_RULES = [
    ("judge", r"\bjudge\b|postwrite.*judge|candidate\.json"),
    ("runner", r"\brunner\b|run_batch|page_audit_batch|批处理"),
    ("writer", r"写作 worker|section writer|work/jobs/"),
    ("writer-verifier", r"writer-verifier|postwrite|审计包|audit/p"),
    ("extraction-worker", r"extraction worker|extraction-worker|page card|页卡|batch2|commit_page"),
    ("critic", r"critic|冷读|忠实性|cold.?read"),
    ("codex", r"codex|审查|review"),
]


# $/百万 token:input, 缓存写 5m, 缓存写 1h, 缓存读, output。出处:官方价格页
# https://platform.claude.com/docs/en/about-claude/pricing(2026-12-28 整表核对)。表外模型不猜价。
PRICES = {
    "claude-fable-5-2": (8.0, 10.0, 16.0, 0.20, 40.0),
    "claude-fable-5-1": (10.0, 12.5, 20.0, 0.25, 50.0),
    "claude-opus-5-6": (4.0, 5.0, 8.0, 0.20, 20.0),
    "claude-opus-5-5": (4.0, 5.0, 8.0, 0.20, 20.0),
    "claude-opus-5": (5.0, 6.25, 10.0, 0.50, 25.0),
    "claude-sonnet-5-6": (2.0, 2.5, 4.0, 0.10, 10.0),
    "claude-sonnet-5-5": (2.0, 2.5, 4.0, 0.10, 10.0),
    "claude-sonnet-5": (2.0, 2.5, 4.0, 0.20, 10.0),
    "claude-haiku-5-5": (0.10, 0.125, 0.20, 0.01, 0.50),
    "claude-haiku-4-5": (1.0, 1.25, 2.0, 0.10, 5.0),
}
# 按单次请求的提示长度(input + 缓存写 + 缓存读)分档的模型:超过这么多 token 就整次按高档计
LONG_PROMPT = {"claude-haiku-5-5": (100_000, (0.50, 0.625, 1.0, 0.05, 2.50))}
USD_KEYS = ("input", "write", "read", "output")


def usd_parts(model: str | None, usage: dict) -> dict | None:
    """单次请求的美元分项;模型不在价表且有 token 返回 None(由调用方计 unpriced)。
    缓存写按 usage.cache_creation 的 5m/1h 分项计价;缺分项时按 1h(2×)计——主会话与
    headless 实测都是 1h——并把这部分 token 记进 ttl_assumed 供告警。"""
    tokens = sum(usage.get(k, 0) for k in ("input_tokens", "cache_creation_input_tokens",
                                           "cache_read_input_tokens", "output_tokens"))
    name = re.sub(r"\[.*\]$", "", model or "")
    p = PRICES.get(name)
    if p is None:
        return None if tokens else {**dict.fromkeys(USD_KEYS, 0.0), "ttl_assumed": 0}
    if name in LONG_PROMPT and tokens - usage.get("output_tokens", 0) > LONG_PROMPT[name][0]:
        p = LONG_PROMPT[name][1]
    split = usage.get("cache_creation")
    split = split if isinstance(split, dict) else {}
    w5 = split.get("ephemeral_5m_input_tokens") or 0
    w1 = split.get("ephemeral_1h_input_tokens") or 0
    rest = max(0, usage.get("cache_creation_input_tokens", 0) - w5 - w1)   # 缺分项或分项不全:余量按 1h 计
    return {"input": usage.get("input_tokens", 0) * p[0] / 1e6,
            "write": (w5 * p[1] + (w1 + rest) * p[2]) / 1e6,
            "read": usage.get("cache_read_input_tokens", 0) * p[3] / 1e6,
            "output": usage.get("output_tokens", 0) * p[4] / 1e6,
            "ttl_assumed": rest}


def classify(prompt: str) -> str:
    p = (prompt or "").lower()
    for name, rx in CLASSIFY_RULES:
        if re.search(rx, p):
            return name
    return "other"


def classify_by_tools(tools: dict[str, int]) -> str | None:
    """工具直方图优先于首条 prompt 关键词(实跑校准):
    runner 的特征是 Bash+Agent(派 judge 的编排循环);judge 是 Read×N + Write×1、零 Bash。
    不匹配返回 None,回落关键词分类。"""
    if tools.get("Agent", 0) >= 1 and tools.get("Bash", 0) >= 1:
        return "runner"
    if tools.get("Write", 0) == 1 and tools.get("Read", 0) >= 2 and not tools.get("Bash", 0) and not tools.get("Agent", 0):
        return "judge"
    return None


def first_user_text(msg_obj: dict) -> str:
    """从一条 `type=="user"` 的 JSONL 记录里取纯文本(跳过 tool_result 块,那些不是
    人写的首条 prompt)。取不到文本(如整条只是 tool_result)返回空串。"""
    content = (msg_obj.get("message") or {}).get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(x.get("text", "") for x in content
                         if isinstance(x, dict) and x.get("type") == "text")
    return ""


def scan_file(path: str, session_dir: Path) -> dict:
    rel = os.path.relpath(path, session_dir)
    nested = os.sep in rel
    first = None
    req: dict[str, dict] = {}
    tools: dict[str, int] = {}
    skipped_no_rid = 0
    codex_usage = None
    codex_requests = 0
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if not isinstance(obj, dict):   # 合法 JSON 但不是记录(null/数字/数组):与坏行同样跳过,不崩
                continue
            if not isinstance(obj.get("message"), dict):
                obj["message"] = {}
            t = obj.get("type")
            if t == "user":
                if first is None:
                    txt = first_user_text(obj).strip()
                    if txt:
                        first = txt[:200].replace("\n", " ")
            elif t == "assistant":
                usage = obj.get("message", {}).get("usage")
                rid = obj.get("requestId")
                if usage and rid:
                    # 同 requestId 多行 usage,取最后一条(覆盖,不累加);模型随 usage 一起取,用于美元计价
                    req[rid] = (obj.get("message", {}).get("model"), usage)
                elif usage:
                    # 没有 requestId 就不许回退 uuid——uuid 逐行唯一,回退等于不去重、虚高约 2×
                    # (审读发现的休眠缺陷;正常 transcript 的 usage 行都带 requestId)
                    skipped_no_rid += 1
                for blk in obj.get("message", {}).get("content", []) or []:
                    if isinstance(blk, dict) and blk.get("type") == "tool_use":
                        tools[blk.get("name", "?")] = tools.get(blk.get("name", "?"), 0) + 1

            # Codex rollout JSONL:token_count 是会话累计值,每次请求后出现一条；只取最后一条。
            payload = obj.get("payload", {}) if isinstance(obj.get("payload"), dict) else {}
            if t == "event_msg" and payload.get("type") == "token_count":
                info = payload.get("info") or {}
                usage = info.get("total_token_usage")
                if isinstance(usage, dict):
                    codex_usage = usage
                    codex_requests += 1
            elif t == "response_item":
                if payload.get("type") == "message" and payload.get("role") == "user" and first is None:
                    content = payload.get("content") or []
                    texts = [x.get("text", "") for x in content
                             if isinstance(x, dict) and x.get("type") in ("input_text", "text")]
                    # Desktop 会把 recommended_plugins / AGENTS.md 与真实任务作为同一 user
                    # message 的多个 input_text；最后一块才是子代理任务，取首块会全被归 other。
                    txt = texts[-1] if texts else ""
                    if txt.strip():
                        first = txt.strip()[:200].replace("\n", " ")
                elif payload.get("type") in ("custom_tool_call", "function_call"):
                    name = payload.get("name", "?")
                    tools[name] = tools.get(name, 0) + 1

    kind = "main" if not nested else classify_by_tools(tools) or classify(first or "")
    if codex_usage is not None:
        total_input = codex_usage.get("input_tokens", 0)
        cr = codex_usage.get("cached_input_tokens", 0)
        inn = max(0, total_input - cr)
        cc = codex_usage.get("cache_write_input_tokens", 0)
        out = codex_usage.get("output_tokens", 0)
        requests = codex_requests
        transcript_format = "codex"
        usd, unpriced, ttl_assumed = None, 0, 0  # Codex 走另一家的价,不在本表
    else:
        usages = [u for _, u in req.values()]
        inn = sum(u.get("input_tokens", 0) for u in usages)
        cc = sum(u.get("cache_creation_input_tokens", 0) for u in usages)
        cr = sum(u.get("cache_read_input_tokens", 0) for u in usages)
        out = sum(u.get("output_tokens", 0) for u in usages)
        requests = len(req)
        transcript_format = "claude"
        usd, unpriced, ttl_assumed = dict.fromkeys(USD_KEYS, 0.0), 0, 0
        for model, u in req.values():
            parts = usd_parts(model, u)
            if parts is None:
                unpriced += 1
                continue
            ttl_assumed += parts["ttl_assumed"]
            for k in USD_KEYS:
                usd[k] += parts[k]
    return {
        "file": rel, "kind": kind, "format": transcript_format, "first": first or "", "requests": requests, "tools": tools,
        "skipped_no_request_id": skipped_no_rid,
        "input": inn, "cache_creation": cc, "cache_read": cr, "output": out,
        "equiv": inn + cc + 0.1 * cr,
        "usd": usd, "unpriced_requests": unpriced, "ttl_assumed_tokens": ttl_assumed,
    }


def scan_session(session_dir: Path) -> list[dict]:
    files = sorted(glob.glob(str(session_dir / "**" / "*.jsonl"), recursive=True))
    return [scan_file(f, session_dir) for f in files]


def warn_skipped(rows: list[dict]) -> int:
    n = sum(r.get("skipped_no_request_id", 0) for r in rows)
    if n:
        print(f"WARN: {n} 行 usage 缺 requestId 被跳过(未计入;若占比高,该 transcript 的口径不可信)")
    return n


def warn_pricing(rows: list[dict]) -> None:
    unpriced = sum(r.get("unpriced_requests", 0) for r in rows)
    assumed = sum(r.get("ttl_assumed_tokens", 0) for r in rows)
    if unpriced:
        print(f"WARN: {unpriced} 次请求的模型不在价表,美元未计入(补 PRICES 再跑)")
    if assumed:
        print(f"WARN: {assumed:,} 个缓存写 token 缺 5m/1h 分项,按 1h(2×)计")


def aggregate(rows: list[dict]) -> dict:
    by_kind: dict[str, dict] = {}
    for r in rows:
        agg = by_kind.setdefault(r["kind"], {
            "transcripts": 0, "requests": 0, "input": 0,
            "cache_creation": 0, "cache_read": 0, "output": 0, "equiv": 0.0,
            **{f"usd_{k}": 0.0 for k in USD_KEYS}, "usd": 0.0,
        })
        agg["transcripts"] += 1
        agg["requests"] += r["requests"]
        agg["input"] += r["input"]
        agg["cache_creation"] += r["cache_creation"]
        agg["cache_read"] += r["cache_read"]
        agg["output"] += r["output"]
        agg["equiv"] += r["equiv"]
        for k in USD_KEYS:
            agg[f"usd_{k}"] += (r.get("usd") or {}).get(k, 0.0)
        agg["usd"] = sum(agg[f"usd_{k}"] for k in USD_KEYS)
    return by_kind


def render_table(by_kind: dict[str, dict]) -> list[str]:
    total_equiv = sum(v["equiv"] for v in by_kind.values())
    total_usd = sum(v["usd"] for v in by_kind.values())
    lines = [f"{'kind':16} {'transcripts':>11} {'requests':>8} {'new(in+cc)':>12} "
             f"{'cache_read':>11} {'当量':>12} {'占比':>6} {'美元':>9} {'美元占比':>7} {'均上下文/轮':>10}"]

    def ctx(v):
        return (v["input"] + v["cache_creation"] + v["cache_read"]) / v["requests"] if v["requests"] else 0

    for kind, v in sorted(by_kind.items(), key=lambda kv: (-kv[1]["usd"], -kv[1]["equiv"])):
        new = v["input"] + v["cache_creation"]
        pct = (v["equiv"] / total_equiv * 100) if total_equiv else 0.0
        upct = (v["usd"] / total_usd * 100) if total_usd else 0.0
        lines.append(f"{kind:16} {v['transcripts']:11d} {v['requests']:8d} {new:12,d} "
                     f"{v['cache_read']:11,d} {v['equiv']:12,.0f} {pct:5.1f}% {v['usd']:9.2f} {upct:6.1f}% "
                     f"{ctx(v) / 1000:9.0f}k")
    tot = {k: sum(v[k] for v in by_kind.values())
           for k in ("transcripts", "requests", "input", "cache_creation", "cache_read")}
    total_pct = 100.0 if total_equiv else 0.0
    lines.append(f"{'合计':16} {tot['transcripts']:11d} {tot['requests']:8d} "
                 f"{tot['input'] + tot['cache_creation']:12,d} {tot['cache_read']:11,d} {total_equiv:12,.0f} "
                 f"{total_pct:5.1f}% {total_usd:9.2f} {100.0 if total_usd else 0.0:6.1f}% {ctx(tot) / 1000:9.0f}k")
    if total_usd:
        parts = {k: sum(v[f"usd_{k}"] for v in by_kind.values()) for k in USD_KEYS}
        names = {"input": "input", "write": "缓存写", "read": "缓存读", "output": "output"}
        lines.append("美元分项: " + " | ".join(f"{names[k]} ${parts[k]:.2f}({parts[k] / total_usd:.0%})"
                                           for k in USD_KEYS))
        side = tot["input"] + tot["cache_creation"] + tot["cache_read"]
        lines.append(f"三个比例: 缓存读占输入侧 token {tot['cache_read'] / side:.0%} · "
                     f"output 占美元 {parts['output'] / total_usd:.0%} · 平均每轮上下文 {ctx(tot) / 1000:.0f}k"
                     if side else "三个比例: 无输入侧 token")
    return lines


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--session-dir", required=True, type=Path)
    ap.add_argument("--pages", type=int)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()

    if a.pages is not None and a.pages <= 0:
        print(f"错误:--pages 须为正数: {a.pages}")
        return 2
    if not a.session_dir.is_dir():
        print(f"错误:--session-dir 不是目录: {a.session_dir}")
        return 2

    rows = scan_session(a.session_dir)
    by_kind = aggregate(rows)
    warn_skipped(rows)
    warn_pricing(rows)
    total_equiv = sum(v["equiv"] for v in by_kind.values())
    total_usd = sum(v["usd"] for v in by_kind.values())

    for line in render_table(by_kind):
        print(line)

    if a.pages:
        print(f"\n当量/页 = {total_equiv / a.pages:,.0f}(pages={a.pages})")
        print(f"美元/页 = {total_usd / a.pages:.3f}")

    if a.json:
        out = {
            "by_kind": by_kind,
            "total_equiv": total_equiv,
            "total_usd": total_usd,
            "total_transcripts": sum(v["transcripts"] for v in by_kind.values()),
            "total_requests": sum(v["requests"] for v in by_kind.values()),
            "unpriced_requests": sum(r.get("unpriced_requests", 0) for r in rows),   # 不是 0 就说明 total_usd 偏低
            "rows": rows,
        }
        if a.pages:
            out["pages"] = a.pages
            out["equiv_per_page"] = total_equiv / a.pages
            out["usd_per_page"] = total_usd / a.pages
        a.json.parent.mkdir(parents=True, exist_ok=True)
        a.json.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
