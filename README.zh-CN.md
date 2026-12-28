# exam-topic-mastery（考点吃透）

[English](README.md) | **简体中文**

[![Skill: Claude Code | Antigravity](https://img.shields.io/badge/Skill-Claude_Code_%7C_Antigravity-6f42c1)](#快速上手)
[![输出：中文或英文](https://img.shields.io/badge/Output-English_%7C_%E4%B8%AD%E6%96%87-d97706)](#局限)
[![无需额外 API key](https://img.shields.io/badge/%E9%A2%9D%E5%A4%96_API_key-%E4%B8%8D%E9%9C%80%E8%A6%81-2da44e)](#需要什么)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

> **离考试还有些时间，用历年真题找出重点，把每个考点连同相近考法一起吃透。**  
> 用两门课的历年卷回测：考点以前考过的题，平均占 **88%** 和 **95%** 的分；连问法也考过的，只占 **73%** 和 **70%**。光刷原题不够。

`exam-topic-mastery` 是一个 skill：装进 [Claude Code](https://docs.claude.com/en/docs/claude-code) 或 [Antigravity](https://antigravity.google)（能直接读写你电脑上文件的 AI 助手）以后，AI 就会照这套流程做事。把历年考卷和官方答案 PDF，加上这门课的课件、讲义 PDF、讲课录音或逐字稿交给它，它会输出可编辑的 Markdown 笔记、单文件离线 HTML 学习页，以及一门课一个的总览页。

直接让聊天机器人总结，它不知道哪些是重点，长课件可能漏掉后半部分，也可能编出原文没有的话。用这个 skill 时，它先拿历年真题定每节讲多深，每页课件都要有交代，每节标出处，写完后还另派一个 AI 对照原文挑错。代价是慢：一门课要跑几天，不是几分钟。

> [!NOTE]
> 笔记和页面可以出**中文或英文**。开工时它会问一次，之后正文、题目、页面按钮都用你选的语言。一个项目只出一种语言。

![学习页里的一节：一步步推导、公式、标到课件页码和录音时间的出处、常见错误](assets/screenshot.png)

*演示用的自编示例内容。*

## 你会得到什么

- **按历年真题定深度：** 先分析历年考卷，每道题归到考点，记下哪年、第几题和官方答案，再决定每节讲多深。每节标出考过它的真题；没考过的内容不删，只压缩。
- **不只练原题，还防换问法：** 目标是考场上做得对历年题型，换个数、换个问法也做得对。每个考点都会补上先要会的知识、每一步推导、常见错误，以及换了参数或情境的变体题。
- **可略读也可精读：** 每节都有一句话要点，可以全部收起只看要点，也可以展开看概念推导和当场解释的术语。
- **两份输出，配图和出处跟着走：** 可编辑的 Markdown 笔记和单文件离线 HTML 学习页，加上整门课的总览页。课件关键图放在讲到它的位置，每节标明课件页码或录音时间。
- **方便复习的交互：** 自带章末自测题；阅读时可以标「没搞懂」、写批注，还有四色荧光笔。
- **和另一个仓库怎么选：** 离考试两周以上用这个；不到两周直接用姊妹仓库 [last-minute-exam-prep（极限备考）](https://github.com/yangchenghan2515/last-minute-exam-prep)。

没有历年考卷也能用：只给课件、讲义或录音，照样能用来做普通学习笔记。

## 和「让 AI 总结一下」有什么不同

| 直接让聊天机器人总结 | 用 exam-topic-mastery |
|---|---|
| 不知道考什么，分不出轻重 | 先分析历年考卷定每节深度，标出真题，每个考点补上前置知识、推导、常见错误和变体题；没考过的不删，只压缩。 |
| 课件一长，后半部分可能被漏掉 | 每一页课件都要有交代：用了，或者写明为什么不用。漏一页就不算完成。 |
| 写得很通顺，但不知道哪句出自原文 | 每节都标明出处（课件第几页、录音几分几秒），随时能回去查。 |
| 可能写出原材料里没有的话，你看不出来 | 写和查分开：另派一个没参与写作的 AI，拿笔记逐节对照原材料，找编造和意思走样的地方。 |
| 成品没有自动检查 | 脚本检查失效链接、空题、漏图、没显示出来的公式。没通过，AI 就不能报告「完成」。 |

## 实测

作者用它的备考模式做过 3 门 ETH（苏黎世联邦理工）课：概率人工智能（8 份历年卷）、动态规划与最优控制（8 份历年卷）、模型预测控制（只有 1 份历年卷，没有官方答案）。连同下面第 4 门课在内，合计做出 32 个中文学习页。

只刷原题够不够？用前两门课的历年卷回测，每份卷只拿更早的卷当参考，看它有多少分是见过的（取平均；最早的卷没有可比的，不算）：

| 这份卷里的题 | 动态规划（7 份卷平均） | 概率人工智能（6 份卷平均） |
|---|---:|---:|
| 考点以前考过 | 88.3% | 95.2% |
| 考点和问法都考过 | 73.0% | 70.2% |

「问法」指题目要你做什么，比如判断、计算、推导。

下面这组对照原文挑错的数据，来自第 4 门 ETH 课（自动驾驶视觉，英文授课，2026 年 12 月测）。那门课没有用备考模式，但「写完后另派 AI 对照原文」这一步是同一套流程：

| 项目 | 结果 |
|---|---:|
| 输入与产出 | 13 份课件 PDF（共 939 页）+ 讲课录音稿 → 13 个学习页 |
| 第一轮对照原文核对 | 报出 162 处和原材料对不上的地方 |
| 逐条回原文核实 | 129 处属实，已改；33 处是核对的 AI 看错，没改 |
| 再派一个 AI 光看笔记、不给它原文，找看不懂的地方 | 报出 54 处，改了 53 处 |

### 这些数字能信到什么程度

- 回测只有**两门课**，129 处核对只有**一门课**，都是理工科，不能直接代表所有学科。
- 回测说明只刷原题不够，不能说明用了这个 skill 就能多拿多少分，这一点没有测过。
- 129 处是初稿的错，说明初稿并不可靠，核对这一步不能省。
- 核对的 AI 自己也会漏；漏了多少没有测过。
- 核对能抓到很多错，不保证全对。遇到重要内容，还是按标出的页码或时间回去看原文。

## 怎么工作

```mermaid
flowchart LR
    A["分析历年考卷<br/>归类考点"] --> C["按考点定结构<br/>与深浅"]
    B["录音转文字 /<br/>读 PDF 每一页"] --> C
    C --> D["逐节写笔记<br/>与变体题"]
    D --> E["另派核对、<br/>修改"]
    E --> F["出 HTML 与<br/>课程总览"]
```

1. **分析历年考卷。** 把每道真题归到考点，记下哪年、第几题和官方答案。
2. **读课程材料。** 录音在本机转成文字，或逐页读完 PDF 课件和讲义。
3. **按考点定深浅。** 决定每节讲多深，没考过的内容不删，只压缩。
4. **逐节写。** 写出 Markdown 笔记，补上前置知识、推导、常见错误、变体题、关键配图、出处和章末自测。
5. **核对并修改。** 另派一个 AI 对照原材料逐节检查编造和走样，再用脚本检查断链、空题、漏图和公式渲染。
6. **出页面。** 生成单文件离线 HTML 学习页和整门课的总览页。

## 快速上手

下面的命令在 macOS 的「终端」里跑；Windows 和 Linux 没有测过。先装好这三样：

- [Claude Code](https://docs.claude.com/en/docs/claude-code) 或 [Antigravity](https://antigravity.google)（Antigravity 要付费档）。
- [Homebrew](https://brew.sh)。
- Python 3.10 到 3.13。用 `python3 --version` 看版本。不在这个范围（macOS 自带的可能是 3.9），就从 [python.org](https://www.python.org/downloads/macos/) 装 3.13，重新打开终端再看一次；还是不对，就把下面命令里的 `python3` 都换成 `/usr/local/bin/python3.13`。

**用 Claude Code 的**，运行这三条（会装上语音转文字工具 `faster-whisper`）：

```bash
git clone https://github.com/yangchenghan2515/exam-topic-mastery ~/.claude/skills/exam-topic-mastery
cd ~/.claude/skills/exam-topic-mastery
python3 scripts/bootstrap.py
```

**用 Antigravity 的**，先运行 `python3 -c 'import sys; print(sys.base_prefix)'`。结果里有 `anaconda` 或 `miniconda`，就从 python.org 装 Python 3.13，并把下面命令里的 `python3` 都换成 `/usr/local/bin/python3.13`（处理 PDF 那步也要换）：Antigravity 在隔离的环境（沙箱）里跑命令，读不到 Anaconda。再运行这三条：

```bash
git clone https://github.com/yangchenghan2515/exam-topic-mastery ~/.gemini/config/skills/exam-topic-mastery
cd ~/.gemini/config/skills/exam-topic-mastery
python3 scripts/bootstrap.py
```

要处理 PDF，再加这两条（只有 PDF、没有录音，也要先跑上面那段）：

```bash
brew install poppler
python3 scripts/bootstrap.py --pdf-semantic
```

笔记里会有公式的（理工科基本都有），再加一条。用 Claude Code 的：

```bash
python3 -m pip install --user latex2mathml
```

如果提示 `externally-managed-environment`，在末尾加上 `--break-system-packages` 再跑一次。用 Antigravity 的：

```bash
.venv/bin/python -m pip install latex2mathml
```

装好后，把课程材料放进一个单独的文件夹，在里面打开 Claude Code 或 Antigravity，直接用自然语言说就行，例如：

- 「用这个文件夹里的历年卷和课件，按考点做备考学习页」
- 「这里有历年真题、官方答案和讲课逐字稿，帮我按考点做复习页」
- 「把这个文件夹里的几个录音整理成学习笔记」

## 需要什么

- 能用 Claude Code 或 Antigravity 的账号。Antigravity 要付费档，因为主对话要用它的 Neon 模型。
- Python 3.10 到 3.13。
- `poppler`（处理 PDF 时需要）。
- `latex2mathml`（笔记里有公式时需要）。
- `yt-dlp` 和 `pandoc`（只有整理「网页课件 + YouTube 视频」的课时才需要）。
- 除了 AI 助手自己的账号，不需要别的 API key。

## 局限

- **输出只有中文和英文。** 一个项目只出一种，做到一半不能换。skill 自己的说明和终端提示都是中文，它们是写给 AI 看的。
- **慢，也很费订阅额度。** 一门几百页的课要派很多 AI 分头做，跑几天，不是几分钟。用量随材料变，没有统一数字。一个参照：在 Antigravity 里做一份 5 页的课件，用了约 25 分钟，另派了 15 个 AI，用掉一周 Gemini 额度的约 12%（含几次小测试）。
- **真实课程只在 Claude Code 上跑过。** Antigravity 用一份自造的 5 页课件完整跑过一遍，最后的检查通过（没有错误，1 条警告）。OpenAI 的 Codex 没有测过。
- **不保证全对。** 核对能抓到很多错，但不是零错误；重要内容请按出处回原文看。
- **不下载平台上的视频。** 给它 YouTube 链接，它只抓字幕；没有字幕的，或其他平台的，要你自己提供有权使用的本地文件、直链或逐字稿。
- **注意课件版权。** 生成的笔记里会放课件截图，使用时请注意原课件的版权。

## 隐私

- 语音转文字在本机完成（用 `faster-whisper`，首次运行会下载模型）。
- 逐字稿、课件、讲义和历年考卷 PDF 内容会发给你所用 AI 助手的模型服务商。
- **公式多的 PDF 可能上传到 mineru.net（云端 PDF 解析服务）。** 只有你自己配了 MinerU 的 token 才会上传；没配时，AI 会先问你怎么办。配了又不想上传，开工时就跟 AI 说「材料不许外传」。
- **可选：再请另一家的 AI 读一遍。** 默认不开。你同意以后，重点小节的笔记正文会发给你选的那一家（比如 Gemini）。
- 生成的 HTML 页面离线打开就能看，你的荧光笔、批注和标记存在浏览器本地。

## 许可证

Copyright 2026 yangchenghan2515。按 Apache License 2.0 授权，见 [LICENSE](LICENSE) 和 [NOTICE](NOTICE)。再分发本项目或修改版时，请保留每个文件里的文件头，并附上 NOTICE 文件。

原始仓库：<https://github.com/yangchenghan2515/exam-topic-mastery>
