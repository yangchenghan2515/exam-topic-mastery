#!/usr/bin/env python3
# Copyright 2026 yangchenghan2515
# SPDX-License-Identifier: Apache-2.0
"""Transcribe an audio OR video file with faster-whisper (auto-detects which).

Video inputs automatically use only their audio track; no manual extraction is needed.

Emits <prefix>.txt / .srt / .json, plus a transcription-quality summary so the
caller can decide whether to re-run with a more accurate model. Quality is
judged from faster-whisper's own per-segment signals (avg_logprob,
compression_ratio), not a second model.
"""
import argparse
import json
import statistics
from pathlib import Path

from faster_whisper import WhisperModel

# Quality thresholds (tunable). faster-whisper's own signals:
#   avg_logprob       per-segment mean token log-prob; higher = more confident.
#                     whisper treats a segment with avg_logprob < -1.0 as failed.
#   compression_ratio gzip ratio of the text; > 2.4 usually means repetition/hallucination.
LOW_LOGPROB = -1.0          # a segment below this is "low confidence"
HIGH_COMPRESSION = 2.4      # a segment above this is likely repetitive/hallucinated
MEAN_LOGPROB_FLOOR = -0.9   # mean below this -> overall quality suspect
LOW_CONF_FRACTION = 0.25    # >25% low-confidence segments -> suspect
HIGH_COMP_FRACTION = 0.10   # >10% repetitive segments -> suspect


def fmt_ts(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, rem = divmod(ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def assess(segments: list, language_probability) -> dict:
    """Summarize transcription confidence and flag low-quality results."""
    n = len(segments)
    if n == 0:
        return {
            "verdict": "low",
            "segments": 0,
            "flags": ["未产出任何语音片段"],
            "hint": "音频里可能没有语音,或解码失败。检查文件是否正确、是否纯音乐/噪声。",
        }
    logprobs = [s["avg_logprob"] for s in segments if s["avg_logprob"] is not None]
    mean_logprob = statistics.fmean(logprobs) if logprobs else None
    low_conf = (sum(1 for lp in logprobs if lp < LOW_LOGPROB) / n) if logprobs else 0.0
    high_comp = sum(1 for s in segments if (s["compression_ratio"] or 0) > HIGH_COMPRESSION) / n

    flags = []
    if mean_logprob is not None and mean_logprob < MEAN_LOGPROB_FLOOR:
        flags.append(f"平均置信度偏低(mean_avg_logprob={mean_logprob:.2f})")
    if low_conf > LOW_CONF_FRACTION:
        flags.append(f"低置信度片段占 {low_conf:.0%}")
    if high_comp > HIGH_COMP_FRACTION:
        flags.append(f"疑似重复/幻听片段占 {high_comp:.0%}")
    if language_probability is not None and language_probability < 0.5:
        flags.append(f"语种判定不确定(language_probability={language_probability:.2f})")

    summary = {
        "verdict": "low" if flags else "ok",
        "segments": n,
        "mean_avg_logprob": round(mean_logprob, 3) if mean_logprob is not None else None,
        "low_confidence_ratio": round(low_conf, 3),
        "high_compression_ratio": round(high_comp, 3),
        "language_probability": round(language_probability, 3) if language_probability is not None else None,
        "flags": flags,
    }
    if summary["verdict"] == "low":
        summary["hint"] = (
            "转写质量偏低。建议:① 换更精准的模型重转(--model medium);"
            "② 明确指定 --language;③ 检查音频是否嘈杂 / 有背景音乐。"
        )
    return summary


def probe_media(path: Path) -> dict:
    """Classify audio vs video and verify a decodable audio track exists.

    faster-whisper decodes audio stream #0 from any container, so a video file
    already works — this just adds clear feedback and a fast, friendly failure
    when there is no audio track (e.g. a silent screen recording).
    """
    import av

    try:
        with av.open(str(path), metadata_errors="ignore") as container:
            audio_streams = list(container.streams.audio)
            video_streams = list(container.streams.video)
            container_fmt = (container.format.name or "?").split(",")[0]
            audio_codec = None
            if audio_streams:
                try:
                    audio_codec = audio_streams[0].codec_context.name
                except Exception:
                    audio_codec = None
    except SystemExit:
        raise
    except Exception as e:
        raise SystemExit(
            f"[input] ✗ 无法打开媒体文件 {path.name}: {e}. "
            f"确认文件存在且是受支持的音/视频格式(mp3 m4a wav aac / mp4 mov mkv webm)。"
        )

    if not audio_streams:
        kind = "视频" if video_streams else "文件"
        raise SystemExit(
            f"[input] ✗ 该{kind}({container_fmt})没有可解码的音频轨道,无法转写。"
            f"如果这是无声录屏,请改用带声音的录制或单独的音频文件。"
        )

    return {
        "kind": "video" if video_streams else "audio",
        "container": container_fmt,
        "audio_codec": audio_codec,
    }


def load_model(name: str, model_dir: str) -> WhisperModel:
    """先只读本机缓存加载模型;缓存里没有才联网下载。

    直接联网加载时,faster-whisper 每次都先向 Hugging Face 核对版本,模型已在缓存里也一样;
    网络不通又不报错时这一步会一直挂住,不超时(2026-11-13 实测)。
    """
    kw = dict(device="cpu", compute_type="int8", download_root=model_dir)
    try:
        return WhisperModel(name, local_files_only=True, **kw)
    except Exception as e:  # 缓存里没有或不完整(后者抛 RuntimeError,所以不收窄)→ 走原来的联网加载
        print(f"[model] 只读本机缓存加载 {name} 失败({type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''});"
              f"改为联网加载(--model-dir {model_dir})…", flush=True)
        return WhisperModel(name, **kw)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("media", metavar="media", help="音频或视频文件;视频会自动只取其音频轨道")
    parser.add_argument("--model", default="small",
                        help="tiny|base|small|medium|large (default: small)")
    parser.add_argument("--language", default="auto",
                        help="zh|en|... or 'auto' to detect (default: auto)")
    parser.add_argument("--model-dir", default="models",
                        help="where whisper models are cached/downloaded (default: ./models)")
    parser.add_argument("--out-prefix", required=True)
    args = parser.parse_args()

    audio = Path(args.media).expanduser().resolve()
    out_prefix = Path(args.out_prefix).expanduser().resolve()
    out_prefix.parent.mkdir(parents=True, exist_ok=True)

    lang = None if args.language.strip().lower() in ("auto", "", "none") else args.language

    media_info = probe_media(audio)
    if media_info["kind"] == "video":
        print(f"[input] 检测到视频({media_info['container']} 容器 · 音频轨 {media_info['audio_codec'] or '?'})→ 自动抽取音频转写")
    else:
        print(f"[input] 检测到音频({media_info['container']} · {media_info['audio_codec'] or '?'})")

    model = load_model(args.model, args.model_dir)
    segments_iter, info = model.transcribe(
        str(audio),
        language=lang,
        vad_filter=True,
        beam_size=5,
        best_of=5,
        condition_on_previous_text=False,
    )

    segments = []
    for seg in segments_iter:
        text = seg.text.strip()
        if not text:
            continue
        segments.append({
            "start": seg.start,
            "end": seg.end,
            "text": text,
            "avg_logprob": getattr(seg, "avg_logprob", None),
            "compression_ratio": getattr(seg, "compression_ratio", None),
            "no_speech_prob": getattr(seg, "no_speech_prob", None),
        })

    quality = assess(segments, info.language_probability)

    json_path = Path(str(out_prefix) + ".json")
    srt_path = Path(str(out_prefix) + ".srt")
    txt_path = Path(str(out_prefix) + ".txt")

    json_path.write_text(
        json.dumps(
            {
                "language": info.language,
                "language_probability": info.language_probability,
                "duration": info.duration,
                "model": args.model,
                "quality": quality,
                "segments": segments,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    srt_lines = []
    for idx, seg in enumerate(segments, start=1):
        srt_lines.append(str(idx))
        srt_lines.append(f"{fmt_ts(seg['start'])} --> {fmt_ts(seg['end'])}")
        srt_lines.append(seg["text"])
        srt_lines.append("")
    srt_path.write_text("\n".join(srt_lines), encoding="utf-8")
    txt_path.write_text("\n".join(s["text"] for s in segments), encoding="utf-8")

    # Human-readable quality line; full detail is in <prefix>.json -> "quality".
    print(out_prefix)
    print(
        f"[quality] verdict={quality['verdict']} "
        f"segments={quality.get('segments', 0)} "
        f"mean_avg_logprob={quality.get('mean_avg_logprob')} "
        f"low_conf={quality.get('low_confidence_ratio', 0):.0%} "
        f"lang_prob={quality.get('language_probability')}"
    )
    if quality["verdict"] == "low":
        print("[quality] ⚠ " + quality.get("hint", "; ".join(quality.get("flags", []))))


if __name__ == "__main__":
    main()
