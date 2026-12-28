# exam-topic-mastery

**English** | [简体中文](README.zh-CN.md)

[![Skill: Claude Code | Antigravity](https://img.shields.io/badge/Skill-Claude_Code_%7C_Antigravity-6f42c1)](#quick-start)
[![Output: English or Chinese](https://img.shields.io/badge/Output-English_%7C_%E4%B8%AD%E6%96%87-d97706)](#limitations)
[![No extra API key](https://img.shields.io/badge/Extra_API_key-not_needed-2da44e)](#requirements)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

> **When you still have time before an exam, use past exams to find the key topics and learn each one together with its likely variations.**  
> In a backtest on two courses, topics that had been tested before made up **88%** and **95%** of the points on average. Topics tested in the same way as before made up only **73%** and **70%**. Drilling past questions is not enough.

`exam-topic-mastery` is a skill: a set of instructions and scripts that you add to [Claude Code](https://docs.claude.com/en/docs/claude-code) or [Antigravity](https://antigravity.google), AI assistants that work with files on your computer. Give it past exams and official solution PDFs, plus your course slides, handout PDFs, lecture recordings, or transcripts. It outputs editable Markdown notes, standalone offline HTML study pages, and one course overview page.

A regular chatbot does not know what your exam focuses on, may skip half a slide deck, and may add claims that are not in the source. This skill analyzes past exams first to set each section's depth, accounts for every slide page, cites sources, and has a separate AI check the notes against the originals. The price is time: a course takes days, not minutes.

> [!NOTE]
> The notes and the page can be in **English or Chinese**. The skill asks once, before it starts. After that the text, the questions and the page buttons all use the language you chose. One project has one language.

![One section of a study page: an explanation, a formula, and a figure from the slides with its page number](assets/screenshot-en.png)

*Demo screenshot made with self-authored sample content.*

## What you get

- **Past exams set the depth:** every past question is grouped under an exam topic with its year, question number, and official answer. Each section lists the past questions that tested it, and untested material is compressed rather than deleted.
- **Built for variant questions:** the goal is to get past question types right and still get them right when numbers or wording change. Each exam topic adds prerequisite concepts, step-by-step derivations, common mistakes, and variant problems with changed parameters or scenarios.
- **Skim or read deep:** every section has a one-line takeaway. Collapse them all to scan the main points, or expand a section for derivations and terms explained on the spot.
- **Two outputs with figures and sources:** editable Markdown notes and single-file offline HTML study pages, plus one course overview page connecting all lectures. Key slide figures sit where the text discusses them, and each section cites slide pages or recording timestamps.
- **Built-in review tools:** end-of-chapter self-test questions, a "didn't get this" marker, personal annotations, and a four-color highlighter.
- **Which repo to pick:** use this skill when your exam is two or more weeks away. If it is less than two weeks away, use [last-minute-exam-prep](https://github.com/yangchenghan2515/last-minute-exam-prep) instead.

You can also use it without past exams: give it just slides, handouts, or recordings to build regular study notes.

## How it differs from "just ask AI to summarize"

| Asking a chatbot to summarize | Using exam-topic-mastery |
|---|---|
| Does not know what is tested, so it cannot tell what matters | Analyzes past exams first to set each section's depth, marks past questions, adds prerequisites, derivations, common mistakes, and variants, and compresses untested parts. |
| May drop the second half of long slide decks | Every slide page must be accounted for—used, or marked skipped with a reason. Missing even one page blocks completion. |
| No easy way to verify where a claim came from | Every section cites slide pages or recording timestamps, so you can go back and check. |
| May add claims that are not in the source | A second AI that did not draft the notes compares them with the originals, section by section, and looks for made-up claims and changed meanings. |
| No automatic check of the finished page | Scripts check for broken links, empty quiz items, missing figures, and unrendered formulas; the run cannot be called done until checks pass. |

## Measured on real courses

I have used the exam-prep mode on 3 ETH Zurich courses: Probabilistic Artificial Intelligence (8 past exams), Dynamic Programming and Optimal Control (8 past exams), and Model Predictive Control (1 past exam, no official solutions). Together with the 4th ETH course below, that totals 32 study pages, all in Chinese.

Is it enough to drill past questions? A backtest on the first two courses: each exam is compared only with earlier exams, to see how many of its points were on familiar ground (averages; the oldest exams have nothing to compare with):

| Questions on an exam | Dynamic programming (average of 7 exams) | Probabilistic AI (average of 6 exams) |
|---|---:|---:|
| Topic had been tested before | 88.3% | 95.2% |
| Topic had been tested in the same way before | 73.0% | 70.2% |

"In the same way" means that the question asks you to do the same thing, such as decide whether a statement is true, calculate, or derive.

The source-checking numbers below come from a 4th ETH Zurich course (computer vision for autonomous driving, taught in English, December 2026). That course did not use exam-prep mode, but the step where a separate AI checks the notes against the originals is the same workflow:

| Item | Result |
|---|---:|
| Input and output | 13 PDFs (939 pages) + lecture transcripts → 13 study pages |
| First-round check against originals | 162 mismatches flagged |
| Checked item by item against originals | 129 confirmed and fixed; 33 checker errors rejected |
| Another AI reads only the notes, without the source, and reports what it cannot follow | 54 confusing spots flagged; 53 fixed |

### How far to trust these numbers

- The backtest covers **two courses** and the 129 mismatches come from **one**, all technical. Other subjects may differ.
- The backtest shows that drilling past questions is not enough. It does not show how many points this skill adds; I have not measured that.
- The 129 mismatches were in the first draft. The draft alone is not reliable; the check is not optional.
- The checker can miss errors too; how many it missed was not measured.
- Checking catches many mistakes, but does not guarantee everything is right. Follow the citations back to the originals for anything important.

## How it works

```mermaid
flowchart LR
    A["Analyze past exams<br/>by topic"] --> C["Plan sections &<br/>depth by topic"]
    B["Transcribe audio /<br/>read every PDF page"] --> C
    C --> D["Draft notes &<br/>variant problems"]
    D --> E["Separate check<br/>and fixes"]
    E --> F["Build HTML &<br/>course overview"]
```

1. **Analyze past exams.** Group every past question under an exam topic, recording the year, question number, and official answer.
2. **Read the course material.** Transcribe recordings locally, or read through every page of the PDF slides and handouts.
3. **Plan sections and depth.** Use the exam topics to decide how deep each section goes, and compress untested parts instead of deleting them.
4. **Draft notes.** Write Markdown notes section by section with prerequisites, derivations, common mistakes, variant problems, figures, citations, and self-test questions.
5. **Verify and fix.** A second AI checks each section against the source, and scripts check links, quiz items, figures, and math rendering.
6. **Build the pages.** Generate the offline HTML study pages and the course overview page.

## Quick start

Run these commands in the macOS Terminal; Windows and Linux are untested. You need three things first:

- [Claude Code](https://docs.claude.com/en/docs/claude-code) or [Antigravity](https://antigravity.google) (Antigravity needs a paid plan).
- [Homebrew](https://brew.sh).
- Python 3.10 to 3.13. Check with `python3 --version`. If yours is outside this range (the one that comes with macOS can be 3.9), install 3.13 from [python.org](https://www.python.org/downloads/macos/), reopen the Terminal and check again. If it is still outside the range, use `/usr/local/bin/python3.13` instead of `python3` in all commands below.

**With Claude Code**, run these three commands. The setup script installs `faster-whisper`, the speech-to-text tool:

```bash
git clone https://github.com/yangchenghan2515/exam-topic-mastery ~/.claude/skills/exam-topic-mastery
cd ~/.claude/skills/exam-topic-mastery
python3 scripts/bootstrap.py
```

**With Antigravity**, first run `python3 -c 'import sys; print(sys.base_prefix)'`. If the result contains `anaconda` or `miniconda`, install Python 3.13 from python.org and use `/usr/local/bin/python3.13` instead of `python3` in all commands below, including the PDF step. Antigravity runs commands in an isolated sandbox, which cannot read Anaconda. Then run:

```bash
git clone https://github.com/yangchenghan2515/exam-topic-mastery ~/.gemini/config/skills/exam-topic-mastery
cd ~/.gemini/config/skills/exam-topic-mastery
python3 scripts/bootstrap.py
```

To process PDFs, add these two (if you only have PDFs, still run the commands above first):

```bash
brew install poppler
python3 scripts/bootstrap.py --pdf-semantic
```

If your notes will contain formulas (most science and engineering courses do), run one more command. With Claude Code:

```bash
python3 -m pip install --user latex2mathml
```

If it reports `externally-managed-environment`, add `--break-system-packages` at the end and run it again. With Antigravity:

```bash
.venv/bin/python -m pip install latex2mathml
```

Then put your course files in a folder of their own, open Claude Code or Antigravity there, and ask in plain language, for example:

- "Use the past exams and slides in this folder to build exam-prep study pages."
- "Here are past exams with official solutions and lecture transcripts—build topic-by-topic review pages."
- "Turn the recordings in this folder into study notes."

## Requirements

- An account that can use Claude Code or Antigravity. Antigravity needs a paid plan, because the main chat uses its Neon model.
- Python 3.10 to 3.13.
- `poppler`, if you want to process PDFs.
- `latex2mathml`, if your notes contain formulas.
- `yt-dlp` and `pandoc`, only for courses made of web pages plus YouTube videos.
- No API keys beyond your assistant's own account.

## Limitations

- **English and Chinese output only.** One project has one language, and you cannot switch halfway. The skill's own instructions and terminal messages are in Chinese; they are written for the AI.
- **Slow, and it uses a lot of your plan's quota.** A course with hundreds of slides keeps many AI sessions busy for days, not minutes. Usage depends on your material; I have no fixed number. For scale: in Antigravity, one 5-page slide deck took about 25 minutes and 15 separate AI runs. It used about 12% of a weekly Gemini quota, a few small test calls included.
- **Real courses have only been run on Claude Code.** On Antigravity, one complete run on a self-made 5-page slide deck passed the final checks (no errors, 1 warning). OpenAI's Codex has not been tested.
- **Not guaranteed error-free.** Checking catches many mistakes, not all of them. Check important points against the cited page or timestamp.
- **No video downloads from platforms.** Given a YouTube link, it fetches only the captions. For videos without captions, or on other platforms, provide a file, direct link, or transcript that you have permission to use.
- **Slide copyright.** The notes contain screenshots from your slides, so mind the copyright of your course materials.

## Privacy

- Audio transcription runs locally on your machine (`faster-whisper`; it downloads the model on first run).
- Transcripts, slides, handouts, and past exam PDFs are sent to the model provider of your AI assistant.
- **PDFs with many formulas may be uploaded to mineru.net (a cloud PDF parser).** This happens only if you set up a MinerU token yourself; without one, the AI asks you what to do first. If you have a token but do not want uploads, tell the AI at the start that your materials must not be uploaded.
- **Optional: a second reading by another vendor's AI.** Off by default. If you agree, the note text of key sections is sent to the vendor you choose (for example, Gemini).
- The generated HTML pages work offline. Your highlights, notes, and markers stay locally in your browser.

## License

Copyright 2026 yangchenghan2515. Licensed under the Apache License, Version 2.0: see [LICENSE](LICENSE) and [NOTICE](NOTICE). If you redistribute this work or a modified version, keep the `NOTICE` file and the copyright and license headers in each file.

Repository: <https://github.com/yangchenghan2515/exam-topic-mastery>
