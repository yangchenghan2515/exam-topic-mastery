#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""Fetch English captions for a video via yt-dlp — human track first, then the
original-speech auto track (<lang>-orig), then any auto track.

IMPORTANT: always passes --ignore-config. Some machines have a yt-dlp config with
--cookies-from-browser, which makes yt-dlp read the browser cookie store; under a
sandboxed shell that path is blocked and yt-dlp fails with "Operation not permitted".
Public videos need no cookies, so --ignore-config sidesteps it.

When YouTube blocks this machine (HTTP 429, "Sign in to confirm you're not a bot"),
the script stops asking YouTube. With --tikhub it gets the captions from the TikHub
captions API instead: one paid request per video (about 0.008 USD by the TikHub docs,
charged even when the video has no captions). TikHub returns the author track when the
video has one, else the auto track; the response does not say which. Without --tikhub
it exits 3, so a pipeline does not fall through to whisper (the audio download is
blocked too).

Usage:  fetch_captions.py <video_url_or_id> <out_dir> [basename] [lang] [--tikhub]
  lang defaults to "en". Output: <out_dir>/<basename>.<lang>.srt, <basename>.<lang>-orig.srt
  when the original-speech auto track was used, or <basename>.<lang>-tikhub.srt from TikHub
  (no video downloaded). The path is printed.
Exit codes: 0 captions written; 1 no captions; 3 YouTube blocked and no TikHub captions.
"""
import sys, os, subprocess, glob, json, time, urllib.parse, urllib.request

BLOCK = ("HTTP Error 429", "not a bot")  # yt-dlp's wording for both forms of the block
TIKHUB = "https://api.tikhub.io/api/v1/youtube/web_v2/"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不跟随重定向:urllib 跟随时会把 Authorization 头原样带到新主机。"""
    def redirect_request(self, *args, **kwargs):
        return None


class Blocked(Exception):
    """YouTube blocked this machine and no TikHub captions were fetched."""


def is_url(s):
    """只有 http:// 或 https:// 开头才算链接:裸 id 也可能以 http 开头(Codex 执行审 6)。"""
    return s.startswith(("http://", "https://"))


def nonempty_srts(out_dir, base):
    """<base>.<lang>.srt 里非空的普通文件:0 字节不算字幕、不算续传命中(Codex 执行审 14);
    只认 <base>. 开头,L1 不会接到 L10.en.srt(r2-7)。"""
    return sorted(f for f in glob.glob(os.path.join(glob.escape(out_dir), glob.escape(base) + ".*.srt"))
                  if os.path.isfile(f) and os.path.getsize(f) > 0)


def tikhub(url, lang):
    """Return SRT text from TikHub, or None when TikHub has no captions in `lang`. Raises on errors.
    报错和响应都先把 key 换成 ***(Codex 执行审 5、11);异步任务没给 job_id 或等不完都算失败(9、10)。"""
    key = subprocess.run(["security", "find-generic-password", "-a", os.environ["USER"], "-s", "tikhub-api", "-w"],
                         capture_output=True, text=True, check=True).stdout.strip()

    def get(path, **q):
        req = urllib.request.Request(TIKHUB + path + "?" + urllib.parse.urlencode(q),
                                     headers={"Authorization": "Bearer " + key, "User-Agent": "exam-topic-mastery/1"})
        try:
            with urllib.request.build_opener(_NoRedirect).open(req, timeout=120) as r:
                body = json.loads(r.read().decode("utf-8", "replace"))
            # 解码后再脱敏:JSON 转义写法(\u0041)在原文里对不上 key(r2-3)
            body = json.loads(json.dumps(body, ensure_ascii=False).replace(key, "***"))
        except Exception as e:
            raise RuntimeError(("%s: %s" % (type(e).__name__, e)).replace(key, "***")[:300]) from None
        if not isinstance(body, dict) or body.get("code") != 200 or not isinstance(body.get("data"), dict):
            raise ValueError("TikHub 返回的不是正常结果: code=%r" % (body.get("code") if isinstance(body, dict) else None))
        return body["data"]

    vid = {"video_url": url} if is_url(url) else {"video_id": url}
    print("[fetch_captions] TikHub: 1 paid request (~0.008 USD)", file=sys.stderr)  # 发出前就记:请求失败也可能已扣费(7)
    data = get("get_video_captions", language_code=lang, format="srt", **vid)
    pending, jid = ("processing", "queued", "active"), data.get("job_id")
    for _ in range(60):  # large videos become an async job; the result endpoint is free. Wait up to ~4 min.
        if data.get("status") not in pending:
            break
        if isinstance(jid, bool) or not isinstance(jid, (str, int)) or jid == "":  # 数字 id 也收(r2-8)
            raise ValueError("TikHub 转了异步任务却没给 job_id")
        time.sleep(4)
        data = get("get_video_captions_result", job_id=str(jid), format="srt")
        jid = data.get("job_id") or jid
    if data.get("status") in pending:
        raise ValueError("TikHub 异步任务约 4 分钟还没完成")
    if data.get("status") in ("failed", "error"):  # 明说失败的,带了正文也不当字幕(r2-9)
        raise ValueError("TikHub 异步任务失败")
    content = data.get("content")
    return content if isinstance(content, str) and content.strip() else None


def fetch(url, out_dir, base="captions", lang="en", use_tikhub=False):
    os.makedirs(out_dir, exist_ok=True)
    # 续传:已有同名字幕就直接用,不再调 yt-dlp。这同时堵住一个坑:失败重跑时
    # glob 接到**上一轮的旧文件**却当成本次抓取成功 —— 现在旧文件只会走这条明示的续传路径。
    pre = nonempty_srts(out_dir, base)
    if pre:
        print("[fetch_captions] %s: 已有字幕,续传跳过: %s" % (base, pre[0]))
        return pre[0]
    src = url
    if not is_url(url):
        url = "https://www.youtube.com/watch?v=" + url
    outtmpl = os.path.join(out_dir, base + ".%(ext)s")
    common = ["yt-dlp", "--ignore-config", "--no-warnings", "--convert-subs", "srt",
              "--skip-download", "-o", outtmpl, url]
    # 依次试三条轨,抓到就停:
    # 1) human     人工上传的字幕(质量最好)
    # 2) auto-orig 原声识别轨 <lang>-orig。多语言配音的视频上,裸 <lang> 自动轨是机器改写版(会丢词);
    #              "<lang>.*" 又会把两条轨一起请求,其中一条被限流(429)时整次失败。所以先单独要 -orig。
    # 3) auto      没有 -orig 轨的视频(或旧版 yt-dlp)退回原来的 "<lang>.*"
    # 被拦(429 / 人机验证)就不再试下一条轨:接着请求只会加重本机 IP 的限制。
    srts, kind, blocked = [], None, False
    for kind, flag, langs in (("human", "--write-subs", lang),
                              ("auto-orig", "--write-auto-subs", lang + "-orig"),
                              ("auto", "--write-auto-subs", lang + ".*")):
        p = subprocess.run(common[:1] + [flag, "--sub-langs", langs] + common[1:], check=False,
                           stderr=subprocess.PIPE, text=True)
        sys.stderr.write(p.stderr or "")
        srts = nonempty_srts(out_dir, base)
        blocked = any(b in (p.stderr or "") for b in BLOCK)
        if srts or blocked:
            break
    if srts:
        print("[fetch_captions] %s (%s): %s" % (base, kind, srts[0]))
        return srts[0]
    if blocked:
        if not use_tikhub:
            raise Blocked("YouTube 拦了本机(429 / 人机验证)。加 --tikhub 改走 TikHub,或等几小时、换出口 IP 再跑;别加 Cookie 硬闯")
        try:
            content = tikhub(src, lang)
        except Exception as e:  # 网络或 HTTP 错误:退 3 不退 1,免得流水线当成「没字幕」去下音频
            raise Blocked("YouTube 拦了本机,TikHub 请求也失败: %s" % str(e)[:200])
        if content is None:
            raise Blocked("YouTube 拦了本机,TikHub 也没有 %s 字幕。视频原声不是 %s 时,把原声语言作为第 4 个参数重跑;"
                          "否则等解封后重跑才能下音频转写" % (lang, lang))
        path = os.path.join(out_dir, "%s.%s-tikhub.srt" % (base, lang))
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        print("[fetch_captions] %s (tikhub, author track if any, else auto): %s" % (base, path))
        return path
    print("[fetch_captions] %s: NO captions found — fall back to scripts/transcribe.py (whisper)" % base)
    return None


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--tikhub"]
    if len(args) < 2:
        raise SystemExit("usage: fetch_captions.py <video_url_or_id> <out_dir> [basename] [lang] [--tikhub]")
    try:
        got = fetch(args[0], args[1], args[2] if len(args) > 2 else "captions",
                    args[3] if len(args) > 3 else "en", use_tikhub="--tikhub" in sys.argv[1:])
    except Blocked as e:
        print("[fetch_captions] BLOCKED: %s" % e)
        sys.exit(3)
    # 没抓到字幕要退非零 —— 上游流水线靠退出码分流到 whisper,退 0 会把"没字幕"当成功
    sys.exit(0 if got else 1)
