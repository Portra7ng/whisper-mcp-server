# 🎙️ Whisper MCP Server

<p align="center">
  <b>通过自然语言让 AI 帮你批量转录视频语音</b>
  <br>
  <sub>faster-whisper · CUDA GPU 加速 · MCP 协议 · 本地运行</sub>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.10+-blue">
  <img src="https://img.shields.io/badge/model-large--v3-green">
  <img src="https://img.shields.io/badge/GPU-CUDA%2012-brightgreen">
  <img src="https://img.shields.io/badge/protocol-MCP-orange">
  <img src="https://img.shields.io/badge/license-MIT-yellow">
</p>

---

## 演示

在 Claude Code 中，你只需说一句话：

```
帮我把 F:\视频\教程 里所有视频转成文字，放 F:\笔记
```

AI 会自动扫描文件夹、调用 GPU 转录、输出 TXT/SRT/VTT 字幕文件。支持断点续跑，中断后自动跳过已完成的文件。

---

## 安装

```bash
# 1. 环境
conda create -n whisper python=3.10 -y && conda activate whisper

# 2. Python 依赖
pip install faster-whisper fastmcp

# 3. CUDA 12 运行时（Windows）
pip install nvidia-cublas-cu12 nvidia-cuda-runtime-cu12 nvidia-cudnn-cu12

# 4. FFmpeg
winget install Gyan.FFmpeg
```

## 配置

在项目目录下创建 `.claude.json`（或通过 `claude mcp add` 命令）：

```json
{
  "mcpServers": {
    "whisper": {
      "type": "stdio",
      "command": "D:/Miniconda3/envs/whisper/python.exe",
      "args": ["D:/Whisper/whisper_server.py"]
    }
  }
}
```

重启 Claude Code 即可使用。

---

## 参数

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `video` | string | *必填* | 文件路径或文件夹路径 |
| `output_dir` | string | 视频同目录 | 输出目录，保持子目录结构 |
| `model` | string | `large-v3` | tiny / base / small / medium / large-v3 |
| `language` | string | `zh` | 语言代码，`auto` 自动检测 |
| `formats` | list | `["txt"]` | 可选 txt / srt / vtt |
| `recursive` | bool | `true` | 是否搜索子文件夹 |
| `start` / `end` | float | `0` | 转录时间范围（秒），0 = 不限 |
| `extensions` | list | 6 种常见格式 | 视频扩展名 |

## 模型选择

| 模型 | 大小 | 显存 | 中文精度 | 适用 |
|------|------|------|----------|------|
| tiny | 75MB | ~1GB | 一般 | 快速测试 |
| base | 145MB | ~1GB | 尚可 | 实时 |
| small | 488MB | ~2GB | 较好 | 一般使用 |
| medium | 1.5GB | ~5GB | 很好 | 大多数场景 |
| **large-v3** | 3GB | ~6GB | **最佳** | 追求精度 |

large-v3 使用 fp16 量化，显存仅需 ~4GB，RTX 3060 以上即可。

---

## 为什么用 faster-whisper？

对比 openai-whisper：

| | openai-whisper | faster-whisper |
|---|---|---|
| 引擎 | PyTorch | CTranslate2 |
| 速度 | 基准 | **快 4 倍** |
| 显存 | ~10GB (large-v3) | **~4GB** (fp16) |
| 依赖 | PyTorch + CUDA Toolkit | 纯 pip |
| VAD | 无 | **内置** |

同样 OpenAI 训练的模型权重，同样的识别准确度。

---

## 架构

```
Claude Code                   whisper_server.py
   │                               │
   │── stdin (JSON-RPC) ──────────→│  @mcp.tool() transcribe()
   │                               │    ├─ find_videos()    扫描文件
   │←─ stdout (JSON-RPC) ─────────│    ├─ extract_audio()  ffmpeg 提取
   │                               │    ├─ transcribe_audio() GPU 识别
   │  (stderr → /dev/null)         │    └─ write_outputs()  写入 txt/srt/vtt
```

纯本地运行，不走网络。一个 Python 文件，约 420 行。

---

## 技术亮点

在开发过程中解决了三个 MCP 子进程特有的系统级问题，详见 [`docs/PROJECT.md`](docs/PROJECT.md)：

1. **stderr 管道死锁** — C 扩展（CUDA/ctranslate2）直接写 fd 2 绕过 Python，需用 `os.dup2()` 在 OS 层面重定向
2. **stdin 继承死锁** — ffmpeg 子进程意外读取 MCP 的 JSON-RPC 管道，需设置 `stdin=subprocess.DEVNULL`
3. **Windows 路径隔离** — conda 环境变量不被子进程继承，需在代码中硬编码 DLL 搜索路径

---

## License

MIT
