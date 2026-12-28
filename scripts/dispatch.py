#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""派发台账:脚本只生成任务(emit)、验收交回的结果(settle),任务由当前会话派子代理做。这里不起任何模型进程。

台账是一个 JSON 文件,路径由调用方给(核对类 work/critic/<run>/dispatch.json,写作类 <收据名>.dispatch.json)。键是任务名,值:
  id(8 位十六进制) · state(in-flight / failed / done) · stamp(派的是哪一版正文,没有就 null) · prompt · result(交回路径)
  · bundle(证据包目录) · seals({分片文件名: 口令},按清单顺序) · issued(派出时刻) · fails(同一版正文失败几次) · why(上次失败的原因)
- 交回路径和证据包目录都带任务号:上一次派发迟到的结果落在旧路径上,不会被当成这一次的;重派也不碰还在跑的子代理正在读的文件。
- result 写空字符串 = 没有交回文件(写作类:子代理直接写节文件)。emit 不代收,只有点名 settle 才验收:还在写的不会被当成交回了。
- 读改写都在 flock 里做,写用「临时文件再 replace」。台账坏了报错,不当空的:当空的会把在飞的任务再派一遍。
- 不按时间判过期:在飞的任务只有点名 --reissue 才重派。
"""
from __future__ import annotations

import collections
import contextlib
import fcntl
import json
import re
import secrets
import shutil
from datetime import datetime
from pathlib import Path

STATES = ("in-flight", "failed", "done")
MAX_FAILS = 3
SEAL = "<!-- 结束标记 口令={} -->"


class UsageError(Exception):
    """参数、范围表、项目布局、规格切片或台账出错:rc=2,一个任务都不发。"""


class Rejected(Exception):
    """交回的这一份不收,记一次失败。"""


class Stale(Rejected):
    """派发以后项目变了,这一份作废。不是子代理的错,不记失败。"""


def load(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path: Path, obj) -> None:
    """先写临时文件再 replace:中途被杀不会留下半个结果(断点靠「存在且可解析」)。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def sound(e) -> bool:
    """台账里的一条结构对不对。"""
    try:
        datetime.fromisoformat(e["issued"])
        return (re.fullmatch(r"[0-9a-f]{8}", e["id"]) is not None and e["state"] in STATES and type(e["fails"]) is int
                and isinstance(e["seals"], dict) and (e["stamp"] is None or isinstance(e["stamp"]["version"], str))
                and all(isinstance(e[k], str) for k in ("prompt", "result", "bundle")))
    except (KeyError, TypeError, ValueError):
        return False


@contextlib.contextmanager
def ledger(path: Path):
    """锁住台账读进来,正常离开时有改动才写回;中途抛异常就不写。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            led = load(path) if path.exists() else {}
        except ValueError as e:
            raise UsageError(f"派发台账 {path} 不是合法 JSON:{e}") from None
        if not isinstance(led, dict) or not all(map(sound, led.values())):
            raise UsageError(f"派发台账 {path} 结构不对。不当空的用:那会把在飞的任务再派一遍")
        before = json.dumps(led)
        yield led
        if json.dumps(led) != before:
            write_json(path, led)


# ---------- 结束口令 ----------
def seal(files: list[Path]) -> dict[str, str]:
    """每份 Markdown 分片末尾加一行带随机口令的结束标记 → {文件名: 口令}。子代理要把口令交回来,证明读到了末尾。"""
    out: dict[str, str] = {}
    for f in files:
        while (word := secrets.token_hex(3)) in out.values():
            pass
        with f.open("a", encoding="utf-8") as h:
            h.write(f"\n{SEAL.format(word)}\n")
        out[f.name] = word
    return out


def seal_gap(want: dict[str, str], got) -> str | None:
    """交回的口令和台账逐个比,第一处不同写明是哪一份分片。原因里不写正确的口令。"""
    got = got if isinstance(got, list) else []
    for i, (name, word) in enumerate(want.items()):
        if i >= len(got):
            return f"缺 {name} 的结束口令(要 {len(want)} 个,写了 {len(got)} 个)"
        if got[i] != word:
            return f"{name} 的结束口令不对(清单第 {i + 1} 份,写的是 {got[i]!r})"
    return f"结束口令多写了(要 {len(want)} 个,写了 {len(got)} 个)" if len(got) > len(want) else None


# ---------- 验收与派发 ----------
def age(e: dict) -> str:
    return f"已派出 {(datetime.now().astimezone() - datetime.fromisoformat(e['issued'])).total_seconds() / 60:.0f} 分钟"


def fail(e: dict, why: str) -> None:
    e.update(state="failed", fails=e["fails"] + 1, why=why)


def take(led: dict, names: list[str], accept, named: bool = True) -> tuple[list[dict], int]:
    """逐个验收在飞的任务 → (通过的条目, 没过的个数)。accept(任务名, 条目) 自己写正式结果,返回一句说明;不收就抛 Rejected 或 Stale。
    named=False(emit 代收):没过的不动,还算在飞。子代理可能没写完;就算写完了,它的「DONE」也还没处理,现在换任务号重发,
    主会话随后点名 settle 会把新的那一次记成「没有交回文件」。"""
    passed = []
    for n in names:
        e = led[n]
        try:
            note = accept(n, e)
        except Rejected as x:   # Stale 也是 Rejected
            if not named:
                print(f"没收 {n} {x}。还算在飞:子代理回了 DONE(或已经回过)就点名 settle")
                continue
            if isinstance(x, Stale):
                e.update(state="failed", why=str(x))
            else:
                fail(e, str(x))
        else:
            e.update(state="done", fails=0, why=None)   # 通过了就重新数:以后删掉正式结果重做,不该一上来就 GIVEUP
            passed.append(e)
            print(f"ok {n} {note}")
            continue
        print(f"failed {n} {e['why']}")
    return passed, len(names) - len(passed)


def clean(path: Path, entries: list[dict]) -> None:
    """删验收通过的证据包和交回文件。只删台账所在目录里、名字带本任务号的。台账写回以后才删:中途被杀,下次还能重收。"""
    for e in entries:
        for p in (Path(e["bundle"]), Path(e["result"])):
            if p.is_relative_to(path.parent) and e["id"] in p.name:
                shutil.rmtree(p) if p.is_dir() else p.unlink(missing_ok=True)


def settle(path: Path, names: list[str], accept) -> int:
    """验收点名的任务。rc:0 全过;1 有没过的。名字不对(没派过、已经记过失败)rc=2,一个都不验。
    emit 代收过的(done)打印一行跳过:它的「DONE」晚到是常事,不能让同批点名的别的任务跟着不验。"""
    names = list(dict.fromkeys(names))
    if not names:
        raise UsageError("settle 至少点名一个任务")
    if not path.is_file():
        raise UsageError(f"没有派发台账 {path}")
    with ledger(path) as led:
        odd = [f"「{n}」({led[n]['state'] if n in led else '台账里没有'})" for n in names if led.get(n, {}).get("state") not in ("in-flight", "done")]
        if odd:
            raise UsageError("不是在飞的任务:" + "、".join(odd))
        for n in names:
            if led[n]["state"] == "done":
                print(f"ok {n} 之前已经收过")
        passed, bad = take(led, [n for n in names if led[n]["state"] == "in-flight"], accept)
    clean(path, passed)
    return 1 if bad else 0


def emit(path: Path, units: list[dict], accept, pool: int, reissue=()) -> int:
    """units = [{task, stamp, model, effort, done() → bool, build(任务号) → {prompt, result, bundle, seals},
    可选 fails}]。fails:台账里没有这个任务或版本变了时,失败次数从几数起(写作类从旧收据数)。
    先收已经交回而且过得了验收的,再判在飞、判完成,再把没完成的发到池子满。TASK 行在台账写好以后才打印。
    在飞的先判:子代理可能正在改产物,这时 done() 为真也不算完成。
    rc:0 全部完成;3 还有在飞或还没发的;1 有 GIVEUP 且没有别的可做。"""
    if pool < 1:
        raise UsageError("--pool 至少为 1")
    old = {u["task"]: u.get("fails", 0) for u in units}
    with ledger(path) as led:
        odd = [n for n in reissue if n not in old or led.get(n, {}).get("state") not in ("in-flight", "failed") and not old[n]]
        if odd:
            raise UsageError(f"--reissue 点名的 {odd} 没派过、已经验收,或不在这条命令的范围里")
        passed, _ = take(led, [n for n, e in led.items() if e["state"] == "in-flight" and Path(e["result"]).is_file()], accept, named=False)
    clean(path, passed)
    n, todo, fresh = collections.Counter(), [], []
    with ledger(path) as led:
        for name in reissue:
            if led.get(name, {}).get("state") == "in-flight":   # 台账里没有的:旧收据里失败过,点名再派一次
                fail(led[name], "点名重派")
        for u in sorted(units, key=lambda u: u["task"] not in reissue):
            name = u["task"]
            e = led.get(name)
            if e and e["state"] == "in-flight":
                n["fly"] += 1
                print(f"IN-FLIGHT {name} {age(e)} {e['prompt']}")   # 会话压缩或交接后,靠它找回提示词
                continue
            if u["done"]():
                n["done"] += 1
                continue
            same = e and (e["stamp"] or {}).get("version") == (u["stamp"] or {}).get("version")
            fails = e["fails"] if same else u.get("fails", 0)   # 正文改过,失败次数重新数
            if fails >= MAX_FAILS and name not in reissue:
                n["giveup"] += 1
                print(f"GIVEUP {name} {e['why'] if same else f'旧收据里失败 {fails} 次'}")
                continue
            todo.append((u, fails))
        room = max(pool - sum(e["state"] == "in-flight" for e in led.values()), 0)
        if len(todo) > room:   # 名额被别的维、--keys 范围外的任务占着:不说,主会话不知道在等谁
            mine = {u["task"] for u in units}
            for name, e in led.items():
                if e["state"] == "in-flight" and name not in mine:
                    print(f"占着池子(不在这条命令的范围里){name} {age(e)}")
        try:
            for u, fails in todo[:room]:
                id_ = secrets.token_hex(4)
                e = led[u["task"]] = dict(id=id_, state="in-flight", stamp=u["stamp"], **u["build"](id_),
                                          issued=datetime.now().astimezone().isoformat(timespec="seconds"), fails=fails, why=None)
                fresh.append((u, e))
                Path(e["result"]).parent.mkdir(parents=True, exist_ok=True)   # 有的写文件工具不建上级目录
        except BaseException:   # 有一个建不出来,这次一个都不发:前面建好的包没人会读,删掉;出错的那个留着查
            clean(path, [e for _, e in fresh])
            raise
    for u, e in fresh:
        print("TASK " + json.dumps({"task": u["task"], "id": e["id"], "prompt": e["prompt"], "model": u["model"],
                                    "effort": u["effort"]}, ensure_ascii=False))
    left = len(todo) - len(fresh)
    print(f"DONE {n['done']} · IN-FLIGHT {n['fly']} · 新发 {len(fresh)} · 还没发 {left} · GIVEUP {n['giveup']}", flush=True)
    return 3 if n["fly"] or fresh or left else 1 if n["giveup"] else 0
