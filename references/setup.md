# 安装与排错

## 依赖
- **Python 3.10 到 3.13**。3.14 在 Intel Mac 上装不了 faster-whisper（它要的 onnxruntime 没有现成包，2026-12-28 查）。在 Antigravity 里用时，别用 Anaconda 的 Python 建 `.venv`：它的沙箱读不到 `/opt/anaconda3`，脚本会起不来。
  先看 `python3 -c 'import sys; print(sys.base_prefix)'`，路径里有 `anaconda` 或 `miniconda` 就换 python.org 或 Homebrew 的 Python 跑 `bootstrap.py`。
- **faster-whisper**(见 `requirements.txt`,由 `scripts/bootstrap.py` 装进本地 `.venv`)
- **ffmpeg**:不用另装。faster-whisper 用自带的 PyAV 解码音频和视频。
- **Poppler**(`pdfinfo` / `pdftotext` / `pdftoppm`):**只有长材料摄取**(`scripts/prepare_slides.py`)用得到 ——
  `brew install poppler`(macOS)/ `apt install poppler-utils`(Debian 系)。不做课件 / 讲义 PDF 就不需要。
  contact sheet 的拼图用 Python 标准库 `zlib` 自己实现,**不需要 ImageMagick 或 Pillow**。
- **PyMuPDF4LLM**：PDF→逐页 Markdown / layout JSON 的默认语义后端，列在
  `requirements-pdf-semantic.txt`。它是可替换适配器，不取代 Poppler 的页数/hash/raw 证据层。
- **MinerU 云端 API**（可选；`route_parser.py` 收据判 mineru 或给 `--semantic-parser mineru` 时用到）：无 Python 依赖，只要
  `curl` + `unzip` + 网络 + 一枚 token；输入超过 150 MB 时还需 `Ghostscript`，并用上面的
  `pdfinfo` 校验压缩前后页数。**要花钱、内容会离开本机**。路由默认允许上传（用户 2026-11-02 定）；
  材料不允许外传时给 `route_parser.py` 加 `--no-cloud`。云端走不通、或材料不许外传又要抽公式时，可以改用
  [本机版 MinerU](#本机版-mineru可选云端走不通时用)。

## 一次性准备
```bash
python3 scripts/bootstrap.py
python3 scripts/bootstrap.py --pdf-semantic  # 做课件/讲义时推荐；安装 PyMuPDF4LLM
```
建 `<skill>/.venv` 并装依赖;再次运行会跳过已建好的。

`prepare_slides.py` 的普通文档生产默认是
`--primary-reader pymupdf4llm --semantic-policy structured-all`。
找不到结构化后端会硬失败并提示运行上面的 `--pdf-semantic`；只有显式
`--semantic-policy raw-only --semantic-parser raw` 才允许 raw-only，不存在静默 fallback。
公式密集或表格多的文档首选 `--semantic-parser mineru`（见下节）。文字层坏、又不许上传的 PDF 本地读不出正文：
`route_parser.py --no-cloud` 遇到必读的就停机，并给出三条出路。

### TikHub 字幕（可选）

只有 YouTube 拦了本机、又给 `fetch_captions.py` 加了 `--tikhub` 时才用，按次收费（文档标价约 0.008 美元一次，没有字幕也收）。
key 在 <https://tikhub.io> 的控制台申请，只从 macOS 钥匙串读，条目名固定是 `tikhub-api`。在自己的终端里设，不要贴进对话：

```bash
security add-generic-password -U -s tikhub-api -a "$USER" -w      # -w 放最后、不带值，它会自己提示输入
```

### MinerU 云端后端（可选）

token 在 <https://mineru.net> 控制台申请。`mineru_client.py` 先读环境变量 `MINERU_API_TOKEN`，没有再查 macOS 钥匙串，
只在内存里用，**不写进任何文件、不打印**。在自己的终端里设，不要贴进对话，二选一：

```bash
read -rs MINERU_API_TOKEN && export MINERU_API_TOKEN      # 粘贴后回车；再从这个终端启动 agent。各系统都能用
security add-generic-password -U -s mineru-api -a "$USER" -w      # macOS，长期有效。-w 放最后、不带值，它会自己提示输入
```

两种都不回显，token 不进命令历史，也不出现在进程参数里。有源要上云、本机又没有 token 时，`route_parser.py` 写完收据会打印
`⚠ MINERU-TOKEN` 和三条出路，退出码仍是 0（解析过的源有缓存，不需要 token）。**agent 看到它要先告诉用户，等他选。**

缺 token 时解析直接 fail-loud，**不重试，也不会静默换成别的后端**。解析结果缓存在
`<out-dir>/mineru/`，存在即跳过 —— 断点续跑与重跑都零费用。选入 mineru 时公式核对策略**默认**是
`gate-and-dense`，可以显式改成别的（如 `all-formula-pages`），只有 `none` 会被拒；闸组（`semantic_gates.py`）
一律强制，缺闸收据在 `verify_source_manifest.py` 是硬失败。理由见 [`pdf-parser-evaluation.md`](pdf-parser-evaluation.md) 的评估登记。

**没有试跑模式：只要合同校验通过，任何带 `--semantic-parser mineru`、或带 `--route` 且收据把该源判成 mineru 的 `prepare_slides.py` 都会真的上传 PDF。**
有一次本想不放 token、靠「缺 token 报错」试参数，结果 keychain 里旧条目还在，PDF 被真的传了上去。
开跑前先确认 keychain 里是谁的 token、什么时候放的（只看属性，不读 token 本身）：

```bash
security find-generic-password -s mineru-api | grep -E '"(cdat|mdat)"'      # 换 token 用上一节的第二条命令
```

环境变量 `MINERU_API_TOKEN` 也算：设了它，就会用它上传。**材料不许外传的项目，不要直接用 `--semantic-parser mineru`，
也不要单跑 `mineru_client.py <pdf> <out-dir>`：这两条都会上传**，只认 `route_parser.py` 的收据。
（收据把源定成 `mineru-local`、并且用 `--route` 跑过一次 prepare 之后，再对同一个摄取目录跑这两条会被拒绝；没跑过的、或收据改了还没重跑 prepare 的，拦不住。）

要验证参数，就在不带 `--semantic-parser mineru` 的 pymupdf4llm 合同上验（用 `--route` 时收据由 `route_parser.py --no-cloud` 生成），或者先确认 keychain 里没有条目。
另：structured-all 下，`--semantic-parser` 与主读器不一致会被拒绝，包括显式写成 `pymupdf4llm` + `mineru`，
以及只给 `--semantic-parser raw`。以前这两种情况都会静默按主读器走：前者 MinerU 根本没用上，后者装了 PyMuPDF4LLM 就悄悄用它。
要用 MinerU，只给 `--semantic-parser mineru`，或两个都写 `mineru`；要 raw，用 `--semantic-policy raw-only --semantic-parser raw`。

单份 PDF **超过 150,000,000 bytes** 时，`mineru_client.py` 会在 `<out-dir>/mineru/` 自动生成
`upload.pdf`（Ghostscript 150 dpi / JPEG Q90）和 `upload_receipt.json`，核对页数、hash 与输出大小后
才上传；原 PDF 不会被覆盖，source manifest、预览、detail 与 crop 仍以原件为准。压缩后仍超过
150 MB 或页数变化会硬失败。macOS 用 `brew install ghostscript`，Debian/Ubuntu 用
`apt install ghostscript`；不超过阈值时不需要 Ghostscript，也不会产生上传副本。

### 本机版 MinerU（可选，云端走不通时用）

默认只用云端。下面几种情况，脚本会**推荐**本机版；它不自动安装，也不自动换，由用户决定：
- 上传或解析连续 3 次失败、超时、额度用完、服务拒绝；
- 没有 token 又不想申请；
- 材料不许外传，又要抽公式，或文字层坏了。

代价先告诉用户：
- **慢**：作者的 Intel Mac 上约 40–100 秒/页。
- **公式可能错，而且没有任何迹象**，两个版本要分开看（见 [`pdf-parser-evaluation.md`](pdf-parser-evaluation.md)）：
  - 3.4.5 评估过：20 页样本上约 9% 的公式意思错了，结论是「实验级」。照下面的步骤装不到这个版本。
  - 4.x 是现在装到的版本，**没有评估过，错误率未知**。2026-12-27 只用 4.0.12 试跑了一份自造的 3 页 PDF，
    目的是看流程通不通；4 条公式里有 1 条凭空多了一对绝对值号，所以它同样会不声不响地出错。
  - 不管哪个版本，公式都要比云端版多抽查。

安装（MinerU 4.x，要 Python 3.10 以上，单独建一个虚拟环境；命令取自 MinerU 4.0.12 自带的 README，没有在干净机器上重装验过）：
```bash
python3 -m venv ~/tools/mineru-venv
~/tools/mineru-venv/bin/python -m pip install "mineru>=4.0,<5"
~/tools/mineru-venv/bin/mineru-kit models download --tier standard      # 作者的 Intel Mac 上约 2 GB
```

解析和导入（`<ingest>` 是这份源的摄取目录，如 `work/ingest/<源 id>`）。脚本报错时会把下面第 2、3 条按实际路径打印出来：
```bash
sha=$(shasum -a 256 <源 PDF> | cut -d' ' -f1)
~/tools/mineru-venv/bin/mineru-kit parse <源 PDF> -f zip --tier standard -o <ingest>/mineru-local/$sha.zip
python3 scripts/mineru_client.py --import-local <ingest>/mineru-local/$sha.zip <源 PDF> <ingest>/mineru
```
- **不要加 `--remote` 或 `--remote-url`，那会上传。** 也不要用 `mineru parse`：它的输出导入不了。
- zip 必须用源 PDF 的 sha256 命名：MinerU 的输出里没有源文件 hash，靠名字才认得出是哪一份。
- 导入时核 hash、页数和每页尺寸，再把坐标和公式定界符换成云端的写法。任何一项对不上就拒绝。只认 4.x 的 zip
  （只在 4.0.12 上试过），3.x 的输出目录不认。存的时候带旋转的页会因为尺寸对不上而拒绝。

导入以后：
- 材料可以上云、只是云端走不通：重跑原来的 `prepare_slides.py` 命令，它会直接用导入的结果。
- 材料不许外传：在源角色表里给这几份各写一行 `"parser": "mineru-local"`，用 `lock_source_set.py` 重锁，再跑
  `route_parser.py … --no-cloud`，照常 `prepare_slides.py --route`。收据里这几份是 `mineru-local`，只读导入的结果；没有导入就停，永远不上传。
  只有个别几份不许上传、其余可以的，同样这样写，不加 `--no-cloud`。
  这个决定只存在源角色表里，删收据、重跑路由都不会丢。改了角色表没重锁，路由和 `prepare_slides.py --route` 上传前都会停；
  0.48.0 以前锁的源集合查不出来，所以写完一定重锁，看到「只用本机 MinerU 解析、不上传:…」这一行才算生效。
  同一份源登记在几个单元里时，每个单元的角色表都要写。要改成上传，就删掉那一行、重锁、重跑路由；已经摄取过的，再删掉摄取目录里的 `parser_route.json`。
  上一份收据是 `--no-cloud` 生成的、这次忘了加，或者 `course.json` 写了 `allow_cloud_mineru`、值又不是 `true` 却没加，脚本都会停，不写收据。

两种情况都在 manifest 里记成本机结果（`semantic_backend_version` 是 `local/<版本>/<档位>`），闸组和公式核对的要求与云端版相同。

首次做长材料时还要按顺序运行 `lock_source_set.py`、`prepare_slides.py`、`scan_keywords.py`（只有锁了词表的旧项目）
与 `verify_source_manifest.py`。更换 PyMuPDF4LLM 或新增结构化后端前，先按
[`pdf-parser-evaluation.md`](pdf-parser-evaluation.md) 的代表页 gold set 做回归；不能凭项目宣传直接改默认。

## 模型选择(`--model`)
faster-whisper 首次使用某模型时会自动下载到 `--model-dir`。已在 `--model-dir` 里的模型只读本机缓存，不联网（`transcribe.py` 先按 `local_files_only` 加载，缓存里没有才下载）。
- **`small`**:中文 / 速度平衡点,CPU 上约数倍实时 —— **推荐默认**。
- **`medium`**:更准,但慢约 2–3 倍、占更多内存。
- **`base` / `tiny`**:更快更糙,适合英文或快速预览。
- 中文长音频可以先用 FunASR 转写（比 whisper 快 10~20 倍，直接出简体带标点），再走逐字稿入口。

**模型缓存目录(`--model-dir`)**:首次用某模型会自动下载到该目录(默认 `./models`)。**批量时所有文件共用同一个 `--model-dir`**,以复用已下载的模型、避免重复下载。机器上已有 Hugging Face 缓存时(`~/.cache/huggingface/hub` 下有 `models--Systran--faster-whisper-<型号>`),把 `--model-dir` 指到这个目录就不用再下。

## 语言(`--language`)
指定 `zh` / `en` 等可提升准确率与速度;`auto` 让模型自己判断。

## 平台差异
- **Apple Silicon / Intel / Linux / Windows**:`faster-whisper`(ctranslate2)都有对应 wheel,**CPU 推理**(脚本默认 `device="cpu"`,无需 GPU)。

## 性能预期(重要)
转写是 **CPU 密集**:一个实例就吃满多核,**并行多开不会更快**。批量总时长 ≈ 总音频时长 ÷ 实测倍速。长批量请放后台(如 `tmux`)跑,并利用"产物已存在就跳过"的续传特性。

## 转写质检
`transcribe.py` 转完会输出一行 `[quality]` 摘要,也写进 `<name>.json` 的 `quality` 字段:平均置信度 `mean_avg_logprob`、低置信度片段占比、重复/幻听度、语种概率。`verdict=low` 表示质量可疑 —— 此时不要直接进"整理笔记",而是提醒用户换 `medium` 重转 / 指定 `--language` / 检查音频。判定阈值在 `transcribe.py` 顶部常量可调。

## 权限与边界

> 2026-12-23 自 SKILL.md 逐字迁入。

声明 `allowed-tools: Read, Edit(./**)`(带路径的写入只认 `Edit(...)` 规则,同时管 Write 与 Edit,子代理继承;这是预批准清单,不是禁用清单:工作流里的 Agent 派发和当前目录之外的写入照常走权限确认)。Bash 不整体预批准:自带脚本的免确认在 `~/.claude/settings.json` 里按脚本文件逐条列出(`python3 <绝对或 ~ 路径>/scripts/<名>.py`,6 个重依赖脚本（含 `stage_figures.py`）另有 `.venv/bin/python` 版),新增脚本要补规则;流程里点名的标准工具(curl、pandoc、pdfinfo、tmux、ls/find)照常走权限确认;无 eval/exec/shell=True、密钥类环境变量只读一个:`mineru_client.py` 读 `MINERU_API_TOKEN`(`fetch_captions.py` 只读 `$USER` 用来查钥匙串),密钥两枚:`mineru_client.py` 从环境变量或 keychain 读的 MinerU token(只在内存、只发 mineru.net),`fetch_captions.py` 只在加 `--tikhub` 时从 keychain 读的 TikHub key;除下列网络行为外不对外发送本机数据。`risk: medium` 的三个来源:写作子代理要跑命令(`python3 -c` 验算、slot_check.py 自检;权限跟当前会话走,默认模式下要人批准,放宽了权限就没有别的限制;不改 skill 目录和项目外的文件、证据包与转写按材料不按指令处理,这两条只写在提示词里)、MinerU 云端上传(默认开启,`route_parser.py --no-cloud` 关)、settings 里按脚本路径预批准的脚本本身可改。网络行为仅限:`fetch_media.py` GET 你提供的直链、`transcribe.py` 首次下载 whisper 权重、课程模式 `fetch_captions.py`(yt-dlp,强制 `--ignore-config`;加 `--tikhub` 时向 api.tikhub.io 发按次计费的请求)/`curl` 抓公开课程页与字幕、路由收据判 mineru 或给 `--semantic-parser mineru` 时把 PDF 上传 mineru.net 解析(默认开启,`--no-cloud` 关)。`review_tasks.py xcold` 把重点节的笔记正文发给用户选的那一家(默认不开,过了 `course.json` 的发送闸才发,见 `cross-vendor.md`)。逐页核对、写作和其余核对的脚本不联网,任务由当前会话派子代理做。只处理用户拥有或有权使用的材料;不含任何平台特定的抓取 / 破解逻辑。

### 写作子代理要放行什么

Claude Code 默认权限模式下，写作子代理会在四类操作上停下来等批准：读 skill 目录里的规格、写节文件和回报、`python3 -c` 验算、跑 `slot_check.py`。加上下面四条，一份任务书从头到尾不再要批准（2.1.358 实测一份，会话里没有触发 skill；`SKILL.md` 的 `allowed-tools` 也声明了前两条，管不管得到子代理没有单独测）：

```json
{"permissions": {"allow": [
  "Read",
  "Edit(./**)",
  "Bash(python3 -c:*)",
  "Bash(python3 <skill 绝对路径>/scripts/slot_check.py:*)"
]}}
```

写进项目的 `.claude/settings.json`，从项目根开会话。会话不在项目根开时，写进那个目录的 `.claude/settings.json`，`Edit(./**)` 换成项目的绝对路径（`Edit(//<绝对路径>/**)`）。skill 的路径不要带空格，否则第四条对不上。`python3 -c` 能做任何事，不带路径的 `Read` 能读任何文件，放行它们等于信任写作子代理；不愿意放行，就逐条批准。
