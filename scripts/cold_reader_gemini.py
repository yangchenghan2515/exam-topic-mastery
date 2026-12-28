#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""跨厂商冷读的调用脚本:把一份提示词和点名的几份分片交给 Gemini(经 Antigravity 的命令行 agy),只读跑一轮,回答写进文件。

只由 `review_tasks.py xcold` 和 `review_tasks.py check-caller` 启动。用户同意没有、脚本改没改,由它们核,这里不核:不要直接跑。
约定见 references/cross-vendor.md。点名别的模型时,以本文件为底另写一份。

登录:自己先在终端跑一次 `agy`,用 Google 账号登录。本脚本不读、也不要任何密钥。
发之前:只把点名的文件拷进临时目录;gitleaks 扫一遍,没装就不发;有家目录路径就不发;单份超过 46,080 字节就不发。
退出码:0 有回答;2 本机条件不满足,什么都没发;3 调用失败;4 额度用完。超时 20 分钟,不重试。
怎么认额度用完:agy 的报错里有 RESOURCE_EXHAUSTED,或 quota 后面跟 reached / exceeded / exhausted。查余量用 `agy usage`。
"""
import argparse
import json
import os
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

MAX_BYTES = 46080   # Antigravity 文档写的单次读取上限(写在读 skill 文件一节,普通文件没有出处):再大就可能只读到前半
QUOTA = re.compile(r"RESOURCE_EXHAUSTED|quota[ _]+(?:limit )?(?:reached|exceeded|exhausted)", re.I)
# 权限分两层。第一层:自定义代理只有 read_file 一个工具,没有写文件、跑命令、联网搜索(搜索没有对应的权限规则,只能这样去掉)。
AGENT = "cold-reader"
AGENT_MD = """---
name: cold-reader
description: Reads the listed files and answers. Read-only.
tools:
  - read_file
excludeDefaultComponents: true
subagent: false
---

You read the files you are given and answer. You never change anything.
Your working directory is {ws}. read_file only takes absolute paths, so read each listed file as {ws}/<name>.
"""   # 去掉了默认系统提示,工作目录要自己告诉它:不写的话它会猜 /text_01.md,被拒,整个不出回答(2026-12-27 实测)
# 第二层:agy -p 不写模式就是 auto,工作目录外的文件也能读。agentMode "" 是要批准才行的模式,没有人批准就等于拒绝(agy 会整个不出回答)。
# deny 压过用户自己设置里的 allow;禁读 /Users、/home 是怕用户的设置放行过读文件。
SETTINGS = {"agentMode": "", "toolPermission": "request-review", "allowNonWorkspaceAccess": False,
            "permissions": {"allow": [], "deny": ["command(*)", "write_file(*)", "read_url(*)", "execute_url(*)", "mcp(*)",
                                                  "read_file(/Users)", "read_file(/home)"]}}
ENV_KEEP = ("PATH", "USER", "LOGNAME", "TMPDIR", "LANG", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy")
PREFACE = """This is a read-only task. The files listed below are in your current working directory. Open each one by name with your
file reading tool. If a read stops before the end of a file, keep reading from where it stopped. Do not open anything else:
such a call is denied and discards your whole answer. Reply with the answer only.

Files:
{files}

"""


def die(code, msg):
    print(f"cold_reader_gemini: {msg}", file=sys.stderr)
    sys.exit(code)


@contextmanager
def nameless_home():
    """指向真家目录的软链接,路径里没有账户名。agy 每次把 $HOME 下十来个路径写进给模型的系统提示(2026-12-26 实测);
    登录照旧从同一个家目录取。只删链接和空目录,不递归删。"""
    d = os.path.realpath(tempfile.mkdtemp(prefix="coldread-home-"))
    link = os.path.join(d, "home")
    os.symlink(Path.home(), link)
    try:
        yield link
    finally:
        try:
            os.unlink(link)
            os.rmdir(d)
        except OSError as e:   # 已经拿到的回答不能因为清理失败丢掉
            print(f"cold_reader_gemini: 临时目录没清干净(只有一个链接,不要用通配符递归删): {d}: {e.strerror}", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description="跨厂商冷读:把点名的分片交给 Gemini,只读跑一轮。由 review_tasks.py 启动")
    ap.add_argument("--prompt", required=True, type=Path)
    ap.add_argument("--files", required=True, nargs="+", type=Path)
    ap.add_argument("--out", required=True, type=Path, help="只写回答原文")
    ap.add_argument("--model", required=True, help="型号,`agy models` 列得出")
    a = ap.parse_args()

    agy = shutil.which("agy") or str(Path.home() / ".local/bin/agy")
    if not os.access(agy, os.X_OK):
        die(2, "没装 agy(Antigravity 命令行),没发")
    if not shutil.which("gitleaks"):
        die(2, "没装 gitleaks,查不了密钥,没发(macOS:brew install gitleaks)")
    try:
        prompt = a.prompt.read_text(encoding="utf-8")
        data = {f.name: f.read_bytes() for f in a.files}
    except (OSError, UnicodeError) as e:
        die(2, f"读不了要发的文件,没发:{e}")
    if len(data) != len(a.files):
        die(2, "点名的文件有重名,没发")
    for name, b in data.items():
        if len(b) > MAX_BYTES:
            die(2, f"{name} 有 {len(b)} 字节,超过一次能读的 {MAX_BYTES},没发。多半是一张图的源码太长:把那张图画简单些")

    with tempfile.TemporaryDirectory(prefix="coldread-") as tmp:
        d = Path(tmp).resolve()
        homes = {str(q).lower() for h in (Path.home(), pwd.getpwuid(os.getuid()).pw_dir) for q in (h, os.path.realpath(h))}
        for where, text in [("提示词", prompt), ("临时目录的路径(换一个 TMPDIR)", str(d)),
                            *((n, n + "\n" + b.decode("utf-8", "replace")) for n, b in data.items())]:
            if any(h in text.lower() for h in homes):
                die(2, f"{where} 里有家目录路径,没发")
        ws = d / "ws"   # 给模型的工作目录,只有点名的文件;提示词放在外面一层,只为了一起过 gitleaks
        ws.mkdir()
        (d / "prompt.md").write_text(prompt, encoding="utf-8")
        for name, b in data.items():
            (ws / name).write_bytes(b)
        (ws / ".agents/agents").mkdir(parents=True)
        (ws / f".agents/agents/{AGENT}.md").write_text(AGENT_MD.format(ws=ws), encoding="utf-8")
        env = {k: os.environ[k] for k in ENV_KEEP if k in os.environ}
        scan = subprocess.run(["gitleaks", "dir", ".", "--no-banner", "--redact", "-v", "--ignore-gitleaks-allow"],
                              cwd=d, env=env, stdin=subprocess.DEVNULL, stdout=sys.stderr)
        if scan.returncode != 0:
            die(2, "gitleaks 报告疑似密钥,或扫描失败,没发")
        # --no-server:有共享服务在跑时,系统提示里是它的家目录,软链接就白换了
        try:
            with nameless_home() as home:
                perm = SETTINGS["permissions"]   # 无名软链接指向真家目录,也要禁读
                settings = {**SETTINGS, "permissions": {**perm, "deny": [*perm["deny"], f"read_file({os.path.dirname(home)})"]}}
                cmd = [agy, "--no-server", "--sandbox", "--settings", json.dumps(settings), "--agent", AGENT, "--model", a.model,
                       "--output-format", "json", "--print-timeout", "20m",
                       "-p", PREFACE.format(files="\n".join(f"- {n}" for n in data)) + prompt]
                p = subprocess.run(cmd, cwd=ws, env={**env, "HOME": home}, stdin=subprocess.DEVNULL,
                                   capture_output=True, text=True, errors="replace", timeout=1300)
        except (OSError, subprocess.TimeoutExpired) as e:
            die(3, f"agy 没启动起来,或超时:{type(e).__name__}")
    try:
        r = json.loads(p.stdout.strip().splitlines()[-1])
        answer = r["response"] if p.returncode == 0 and r["status"] == "SUCCESS" else ""
        said = str(r.get("error") or "")
    except (IndexError, ValueError, KeyError, TypeError, AttributeError):
        r, answer, said = {}, "", p.stdout[-600:]
    if not (isinstance(answer, str) and answer.strip()):
        said = f"{said}\n{p.stderr}".strip()
        if QUOTA.search(said):
            die(4, f"额度用完(`agy usage` 看什么时候恢复):{said[:300]}")
        die(3, f"agy 没给出回答(退出码 {p.returncode},没登录就先在终端跑一次 agy):{said[:600]}")
    if r.get("denied_actions"):   # 它想读点名以外的东西(多半是被正文里的话带偏了):这份回答不收
        die(3, f"有操作被拒,回答作废:{json.dumps(r['denied_actions'], ensure_ascii=False)[:300]}")
    a.out.write_text(answer, encoding="utf-8")
    print(f"会话号:{r.get('conversation_id')}\n用量:{json.dumps(r.get('usage'))}\n请求的型号:{a.model}\n实际型号:{r.get('model') or '未返回'}")


if __name__ == "__main__":
    main()
