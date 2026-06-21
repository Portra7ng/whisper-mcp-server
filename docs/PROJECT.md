# Whisper MCP Server

## 通过自然语言对话，让 AI 替你批量转录视频语音

[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/)
[![faster-whisper](https://img.shields.io/badge/model-faster--whisper%20large--v3-green.svg)](https://github.com/SYSTRAN/faster-whisper)
[![CUDA](https://img.shields.io/badge/GPU-CUDA%2012-brightgreen.svg)](https://developer.nvidia.com/cuda-toolkit)
[![MCP](https://img.shields.io/badge/protocol-MCP-orange.svg)](https://modelcontextprotocol.io/)

---

## 一句话描述

**把 OpenAI 的 Whisper 语音识别模型封装成 MCP 服务器**，让 Claude Code 能直接调用 GPU 加速的语音转文字能力。支持批量处理文件夹内所有视频，输出 TXT/SRT/VTT 字幕格式。

对话式调用：
> "帮我把 `F:\视频\教程` 里所有视频转成文字，放 `F:\笔记` 下面"

---

## 架构总览

```
┌──────────────┐     JSON-RPC over stdio      ┌───────────────────┐
│  Claude Code │ ────────────────────────────→ │ whisper_server.py │
│  (AI 助手)    │ ←──────────────────────────── │   (MCP Server)     │
└──────────────┘   stdin / stdout 双向通信       └──────┬────────────┘
                                                        │
                                          ┌─────────────┼─────────────┐
                                          │             │             │
                                     ffmpeg      faster-whisper   File I/O
                                    (音频提取)    (GPU 识别)     (TXT/SRT/VTT)
```

### 数据流

```
视频文件 (.mp4/.mkv/...)
    │
    ▼
[ffmpeg] ── 提取音频 ──→ 16kHz mono WAV (临时文件)
    │
    ▼
[faster-whisper large-v3] ── GPU (CUDA) 推理 ──→ 文本段落 + 时间戳
    │
    ▼
[格式输出] ──→ .txt (纯文本) / .srt (字幕) / .vtt (网页字幕)
```

---

## 技术栈

| 层级 | 技术 | 作用 |
|------|------|------|
| AI 模型 | faster-whisper large-v3 | 语音识别，3GB 参数量，基于 OpenAI Whisper |
| 推理引擎 | CTranslate2 + CUDA 12 | GPU 加速，比原版快 4 倍，显存占用更低 |
| 音频处理 | FFmpeg | 视频 → 音频提取、重采样 |
| 协议 | MCP (Model Context Protocol) | JSON-RPC 2.0 over stdio，AI 与工具的标准通信协议 |
| 框架 | FastMCP 3.x | Python MCP 服务端框架 |
| 平台 | Windows 11 + NVIDIA GPU | 开发与运行环境 |

---

## 核心功能

| 功能 | 说明 |
|------|------|
| 批量处理 | 自动扫描文件夹及子文件夹，一次处理所有视频 |
| GPU 加速 | CUDA 12 + cuBLAS 推理，比 CPU 快 10-20 倍 |
| 断点续跑 | 跳过已有 .txt 输出的文件，中断后可继续 |
| 多格式 | 同时输出 TXT（纯文本）、SRT（字幕）、VTT（网页字幕） |
| 容错 | 单个文件失败不影响整体；ffmpeg 超时自动跳过 |
| 多语言 | 支持 99 种语言，默认中文 |
| 时间裁剪 | 支持指定起止时间，只转录片段 |
| 多模型 | tiny/base/small/medium/large-v3 可选，精度/速度可调节 |

---

## 快速开始

### 环境要求

- Windows 10/11 + NVIDIA GPU（显存 ≥ 6GB）
- Python 3.9+
- CUDA 12 驱动
- FFmpeg（`winget install Gyan.FFmpeg`）

### 安装

```bash
# 1. 创建虚拟环境
conda create -n whisper python=3.10
conda activate whisper

# 2. 安装 faster-whisper
pip install faster-whisper

# 3. 安装 CUDA 12 运行时 DLL（Windows 需要）
pip install nvidia-cublas-cu12 nvidia-cuda-runtime-cu12 nvidia-cudnn-cu12

# 4. 安装 MCP 框架
pip install fastmcp

# 5. 安装 FFmpeg
winget install Gyan.FFmpeg
```

### 配置 Claude Code

在项目根目录下创建 `.claude.json`：

```json
{
  "mcpServers": {
    "whisper": {
      "type": "stdio",
      "command": "D:/Miniconda3/envs/whisper/python.exe",
      "args": ["D:/Whisper/whisper_server.py"],
      "env": {}
    }
  }
}
```

在 Claude Code settings 中添加权限：

```json
{
  "permissions": {
    "allow": ["mcp__whisper__transcribe"]
  }
}
```

重启 Claude Code，然后直接对话：

```
"帮我把 F:\视频\教程 转成文字，放在 F:\笔记 里"
```

---

## Claude Code 调用示例

### 批量处理文件夹

```
用户：提取 F:\视频\56ted大师火种 到 F:\Obsidian Doc

Claude Code：
  → 扫描发现 95 个视频文件
  → 逐一提取音频 → GPU 识别 → 写入 .txt
  → 返回：成功 95/95，跳过 0 个
```

### 单文件 + 指定格式

```
用户：把 ted1.mp4 转成文字，要 srt 和 txt

Claude Code：
  → 调用 transcribe(video="F:/视频/ted1.mp4", formats=["txt", "srt"])
  → 输出 ted1.txt + ted1.srt
```

### 断点续跑

```
用户：继续上次的转录

Claude Code：
  → 重新扫描发现 95 个文件
  → 检测到 10 个已有 .txt → 跳过
  → 从第 11 个继续处理
```

---

## 项目结构

```
D:/Whisper/
├── whisper_server.py      # MCP 服务器（~420 行）
├── .tool_diag.log         # 诊断日志（调试用）
├── kill_whisper.bat       # 清理残留进程
└── README.md              # 本文档
```

---

## 代码结构速览

```
 1-9:   os.dup2() 重定向 fd 2，防止 C 扩展 stderr 死锁
11-32:  CUDA DLL 注册 + ffmpeg PATH 检测（Windows 子进程隔离）
34-41:  模块级 import（fastmcp 前加载 faster-whisper）
44-55:  FastMCP 初始化、常量、诊断日志工具
57-89:  格式化：SRT/VTT 时间戳、字幕文本
91-117: 文件发现：递归扫描视频文件
120-170: ffmpeg 音频提取：视频→16kHz WAV，stdin=DEVNULL 防死锁
173-212: faster-whisper 推理：CUDA/CPU 自适应模型加载
215-243: 文件输出：TXT/SRT/VTT 写入
246-294: 单文件处理编排：提取→识别→输出
297-377: 批量调度：循环处理 + 断点续跑 + 异常容错
379-413: MCP Tool 入口：@mcp.tool() 装饰器注册
415-423: main()：启动检查 + MCP 事件循环
```

---

# 技术深度解析

*（如果你想深入理解 MCP 服务器开发的技术细节，或准备面试/简历中聊这个项目，这部分是核心。）*

---

## 问题一：MCP 子进程的 stderr 死锁

### 背景

MCP 协议使用 stdin/stdout 进行 JSON-RPC 通信。子进程的 stderr 被连接到操作系统管道（pipe），但**没有任何人读取这个管道**。

Windows 的管道缓冲区只有 **64KB**。当 stderr 输出超过 64KB 时，`write()` 系统调用会阻塞，等待管道另一端有人读取。但另一端永远不会有读者 — 进程死锁。

### 为什么 `sys.stderr = open('nul', 'w')` 不够？

Python 的 `sys.stderr` 重定向只影响 **Python 代码** 中的 `print(..., file=sys.stderr)`。但 C 扩展模块（ctranslate2、CUDA runtime）通过系统调用 `write(2, ...)` 直接写文件描述符 2，完全绕过 Python 的 `sys.stderr` 对象。

```python
# ❌ 只拦截 Python 层面
sys.stderr = open(os.devnull, 'w')

# C 扩展内部的 write(2, buf, len) 还是写入管道 → 填满 → 死锁！
```

### 解决方案：OS 层面重定向 fd 2

```python
_devnull_fd = os.open(os.devnull, os.O_WRONLY)  # 打开 NUL 设备
os.dup2(_devnull_fd, 2)                          # 把 fd 2 映射到 NUL
sys.stderr = open(os.devnull, 'w')               # Python 层面也重定向
```

`os.dup2()` 是 Unix/Windows 系统调用，直接操作进程文件描述符表。执行后，任何对 fd 2 的 `write()` — 无论来自 Python 还是 C — 都被操作系统直接丢弃。

---

## 问题二：子进程 stdin 继承导致死锁

### 背景

Python 的 `subprocess.run()` 默认行为是：子进程的 stdin 继承父进程的 stdin。在 MCP 服务器中，父进程的 stdin 是 **JSON-RPC 通信管道**（Claude Code 发送 MCP 命令的通道）。

### 触发场景

某些视频文件在 ffmpeg 解析时可能触发非标准交互提示（协议检测歧义、时间戳断裂等），ffmpeg 会尝试从 stdin 读取用户输入。正常情况下（终端中），键盘输入一个回车即可。但在 MCP 环境中：

1. ffmpeg 从 stdin 读取 → 读到了 JSON-RPC 数据（如 `{"method":"tools/call"...}`）
2. 或者阻塞等待输入 → 永远等不到（因为另一端是 Claude Code，不会发 ffmpeg 需要的输入）

两种情况下，ffmpeg 永久阻塞。

### 解决方案

```python
# ✅ 告诉 ffmpeg："你没有 stdin"
proc = subprocess.run(cmd, capture_output=True, text=True,
                      stdin=subprocess.DEVNULL, timeout=120)
```

`stdin=subprocess.DEVNULL` 将子进程的 stdin 连接到 NUL 设备，`read()` 立即返回 EOF。ffmpeg 不会意外读取到 MCP 协议数据。

---

## 问题三：Windows 子进程路径隔离

### 背景

Windows 上，通过 `conda activate` 设置的环境变量只在当前终端有效。当 Claude Code 启动 MCP 子进程时，子进程**不继承** conda 环境（它是新的 Windows 进程）。

### 影响

- CUDA DLL 路径不在 PATH 中 → ctranslate2 找不到 `cublas64_12.dll`
- ffmpeg 路径不在 PATH 中 → `check_ffmpeg()` 失败

### 解决方案

在代码中硬编码常见路径并添加到 PATH：

```python
# CUDA DLL
_nvidia_base = os.path.join(sys.prefix, "Lib", "site-packages", "nvidia")
for _pkg in ["cublas", "cuda_runtime", "cudnn"]:
    _bin = os.path.join(_nvidia_base, _pkg, "bin")
    if os.path.isdir(_bin):
        os.environ["PATH"] = _bin + os.pathsep + os.environ["PATH"]
        os.add_dll_directory(_bin)

# ffmpeg
_ffmpeg_dirs = [
    os.path.join(os.environ.get("LOCALAPPDATA", ""),
                 "Microsoft", "WinGet", "Packages",
                 "Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe",
                 "ffmpeg-8.1.1-full_build", "bin"),
    os.path.join(os.environ.get("ProgramFiles", ""), "FFmpeg", "bin"),
]
```

`os.add_dll_directory()` 是 Python 3.8+ 的 DLL 搜索 API，专门解决 Windows 上 DLL 路径问题。

---

## 设计决策

| 决策 | 选择 | 原因 |
|------|------|------|
| 推理引擎 | faster-whisper > openai-whisper | 4 倍速度，更低显存，纯 pip 安装 |
| 模型大小 | large-v3（3GB） | 中文识别精度最高 |
| GPU 后端 | CUDA float16 | 显存减半，推理速度最快 |
| MCP 框架 | FastMCP 3.x | 轻量，工具定义简单 |
| ffmpeg 集成 | subprocess 子进程 | 进程隔离，避免 C 库冲突 |
| 临时文件 | NamedTemporaryFile | 用完自动清理，不污染磁盘 |
| 模型加载 | 模块级 import | 在 asyncio 事件循环外加载，避免 GIL 冲突 |
| 容错 | 单文件 try/except + 超时 | 一个文件失败不影响其他 |
| 输出格式 | 默认 TXT | 满足用户需求（Obsidian 笔记） |

---

## 性能数据

在 NVIDIA RTX 3060 12GB 上测试：

| 指标 | 数据 |
|------|------|
| 模型加载时间 | ~3.5 秒（从缓存） |
| 单文件转录速度 | ~40 秒 / 15 分钟视频 |
| 显存占用 | ~3.5 GB (large-v3 float16) |
| ffmpeg 音频提取 | 0.2-0.5 秒（本地 SSD） |
| 批量处理 95 个文件 | 约 60-90 分钟（取决于视频长度） |

---

## 技术关键词（简历用）

> **语音识别 · Speech-to-Text · MCP 协议 · GPU 加速 · CUDA · faster-whisper · CTranslate2 · FFmpeg · 进程间通信 · Windows 系统编程 · 管道死锁调试 · Python 子进程管理 · FastMCP**

---

## License

MIT
