import os
import sys

# MCP 只通过 stdin/stdout 通信，没有人读 stderr 管道。
# 必须在任何第三方库 import 之前重定向 fd 2（不仅是 sys.stderr），
# 因为 ctranslate2/CUDA 等 C 扩展直接写文件描述符 2，绕过 Python。
# 只用 sys.stderr = ... 拦不住 C 代码的 stderr 输出。
_devnull_fd = os.open(os.devnull, os.O_WRONLY)
os.dup2(_devnull_fd, 2)           # 重定向 fd 2（真实 stderr）
sys.stderr = open(os.devnull, 'w') # 重定向 Python stderr 对象

# 注册额外 DLL/工具目录到 PATH —— 必须在所有其他 import 之前
# CUDA 12 DLL（faster-whisper / ctranslate2 需要）
_nvidia_base = os.path.join(sys.prefix, "Lib", "site-packages", "nvidia")
for _pkg in ["cublas", "cuda_runtime", "cudnn"]:
    _bin = os.path.join(_nvidia_base, _pkg, "bin")
    if os.path.isdir(_bin):
        os.environ["PATH"] = _bin + os.pathsep + os.environ["PATH"]
        os.add_dll_directory(_bin)

# ffmpeg（winget 安装路径，MCP 子进程可能不在 PATH 里）
_ffmpeg_dirs = [
    os.path.join(os.environ.get("LOCALAPPDATA", ""),
                 "Microsoft", "WinGet", "Packages",
                 "Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe",
                 "ffmpeg-8.1.1-full_build", "bin"),
    os.path.join(os.environ.get("ProgramFiles", ""), "FFmpeg", "bin"),
]
for _dir in _ffmpeg_dirs:
    if os.path.isdir(_dir) and _dir not in os.environ["PATH"]:
        os.environ["PATH"] = _dir + os.pathsep + os.environ["PATH"]
        break

import signal
import subprocess
import tempfile
from pathlib import Path

# 提前 import faster-whisper，避免在 asyncio 事件循环内加载 C++ 扩展导致死锁
from faster_whisper import WhisperModel  # noqa: E402

from fastmcp import FastMCP

mcp = FastMCP("whisper")

DEFAULT_EXTENSIONS = {".mp4", ".mkv", ".avi", ".mov", ".flv", ".wmv"}


def _diag_log(msg: str) -> None:
    """Write a diagnostic message to the log file with flush."""
    import datetime as _dt2
    _log_path = Path(__file__).parent / ".tool_diag.log"
    with open(_log_path, "a", encoding="utf-8") as _f:
        _f.write(f"  [{_dt2.datetime.now().strftime('%H:%M:%S.%f')}] {msg}\n")
        _f.flush()


# ─── 格式化 ───────────────────────────────────────────────

def fmt_time(seconds: float) -> str:
    """Convert seconds to SRT timestamp format: HH:MM:SS,mmm"""
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds % 1) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def format_srt(segments) -> str:
    """Convert faster-whisper segments to SRT string."""
    lines = []
    for i, seg in enumerate(segments, 1):
        lines.append(str(i))
        lines.append(f"{fmt_time(seg.start)} --> {fmt_time(seg.end)}")
        lines.append(seg.text.strip())
        lines.append("")
    return "\n".join(lines)


def format_vtt(segments) -> str:
    """Convert segments to WebVTT format."""
    lines = ["WEBVTT", ""]
    for seg in segments:
        start = fmt_time(seg.start).replace(",", ".")
        end = fmt_time(seg.end).replace(",", ".")
        lines.append(f"{start} --> {end}")
        lines.append(seg.text.strip())
        lines.append("")
    return "\n".join(lines)


# ─── 文件发现 ─────────────────────────────────────────────

def find_videos(path: str, recursive: bool = True,
                extensions: set | None = None) -> list[Path]:
    """Find all video files from a file or directory path."""
    if extensions is None:
        extensions = DEFAULT_EXTENSIONS

    p = Path(path)
    if not p.exists():
        return []

    if p.is_file():
        return [p] if p.suffix.lower() in extensions else []

    pattern = "**/*" if recursive else "*"
    videos = []
    for ext in extensions:
        try:
            found_lower = list(p.glob(f"{pattern}{ext}"))
            found_upper = list(p.glob(f"{pattern}{ext.upper()}"))
            videos.extend(found_lower)
            videos.extend(found_upper)
        except Exception as e:
            _diag_log(f"glob error for {ext}: {e}")
    return sorted(set(videos))


# ─── ffmpeg 音频提取 ─────────────────────────────────────

class NoAudioError(Exception):
    """Raised when video has no audio stream."""
    pass


def check_ffmpeg() -> None:
    """Verify ffmpeg is installed. Raises RuntimeError if not."""
    try:
        subprocess.run(["ffmpeg", "-version"], capture_output=True, check=True,
                       stdin=subprocess.DEVNULL)
    except (subprocess.CalledProcessError, FileNotFoundError):
        raise RuntimeError(
            "ffmpeg 未安装或不在 PATH 中。请运行: winget install Gyan.FFmpeg"
        )


def extract_audio(video_path: Path) -> Path:
    """Extract audio from video to 16kHz mono WAV temp file."""
    _diag_log(f"  extract_audio 开始: {video_path.name}")
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    tmp.close()

    cmd = [
        "ffmpeg", "-y", "-i", str(video_path),
        "-vn", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1",
        "-loglevel", "error",
        str(tmp.name)
    ]

    _diag_log(f"  ffmpeg 命令: {' '.join(cmd[:4])} ...")
    try:
        # stdin=DEVNULL 至关重要：MCP 服务器的 stdin 是 JSON-RPC 管道，
        # ffmpeg 解析异常视频时可能读取 stdin（非 -y 能覆盖的交互提示），
        # 读到 MCP 协议数据会导致协议损坏或永久阻塞。
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120,
                              stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        Path(tmp.name).unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg 超时（>2min）: {video_path.name}")
    _diag_log(f"  ffmpeg 返回: rc={proc.returncode}")
    if proc.returncode != 0:
        Path(tmp.name).unlink(missing_ok=True)
        if "does not contain any stream" in proc.stderr or \
           "Stream map" in proc.stderr:
            raise NoAudioError(f"视频无音频流: {video_path}")
        raise RuntimeError(f"ffmpeg 提取音频失败: {proc.stderr}")

    _diag_log(f"  extract_audio 完成 -> {tmp.name}")
    return Path(tmp.name)


# ─── faster-whisper 识别 ─────────────────────────────────

_model_cache: dict[str, "WhisperModel"] = {}


def get_model(model_size: str) -> "WhisperModel":
    """Get or create a WhisperModel. Cached by model size.
    Tries CUDA first, falls back to CPU."""
    if model_size not in _model_cache:
        _diag_log(f"get_model: 加载 {model_size}")
        for device, compute_type in [("cuda", "float16"), ("cpu", "int8")]:
            try:
                _diag_log(f"  trying device={device}, compute={compute_type}")
                _model_cache[model_size] = WhisperModel(
                    model_size, device=device, compute_type=compute_type
                )
                _diag_log(f"  loaded on {device}")
                break
            except RuntimeError:
                _diag_log(f"  {device} failed")
                if device == "cpu":
                    raise
        else:
            raise RuntimeError("无法加载模型：CUDA 和 CPU 都失败")
    return _model_cache[model_size]


def transcribe_audio(audio_path: Path, model_size: str = "large-v3",
                     language: str = "zh") -> tuple[str, list]:
    """Run faster-whisper on a WAV file. Returns (full_text, segments)."""
    model = get_model(model_size)
    segments, info = model.transcribe(
        str(audio_path),
        language=language if language != "auto" else None,
        beam_size=5,
        vad_filter=True,
    )
    seg_list = list(segments)
    full_text = " ".join(seg.text for seg in seg_list)
    return full_text, seg_list


# ─── 文件输出 ─────────────────────────────────────────────

def write_outputs(video_path: Path, full_text: str, segments,
                  output_dir: Path | None, formats: list[str]) -> dict:
    """Write output files. Returns dict with file paths."""
    if output_dir is None:
        output_dir = video_path.parent
    else:
        output_dir.mkdir(parents=True, exist_ok=True)

    stem = video_path.stem
    result = {}

    if "txt" in formats:
        txt_path = output_dir / f"{stem}.txt"
        txt_path.write_text(full_text, encoding="utf-8")
        result["txt_path"] = str(txt_path)

    if "srt" in formats:
        srt_path = output_dir / f"{stem}.srt"
        srt_path.write_text(format_srt(segments), encoding="utf-8")
        result["srt_path"] = str(srt_path)

    if "vtt" in formats:
        vtt_path = output_dir / f"{stem}.vtt"
        vtt_path.write_text(format_vtt(segments), encoding="utf-8")
        result["vtt_path"] = str(vtt_path)

    return result


# ─── 单文件处理 ──────────────────────────────────────────

def process_one(video_path: Path, output_dir: Path | None,
                base_dir: Path | None, model: str, language: str,
                start: float, end: float, formats: list[str]) -> dict:
    """Process a single video file. Returns result dict or error dict."""
    _diag_log(f"  process_one: {video_path.name}")

    try:
        audio_path = extract_audio(video_path)
    except NoAudioError as e:
        _diag_log(f"  NoAudioError: {e}")
        return {"error": str(e), "file": str(video_path)}

    try:
        if end > 0 and start >= end:
            return {"error": "start must be less than end", "file": str(video_path)}

        _diag_log(f"  transcribe_audio: model={model}, lang={language}")
        full_text, segments = transcribe_audio(audio_path, model, language)
        _diag_log(f"  transcribe_audio 完成, {len(segments)} segments")
    finally:
        audio_path.unlink(missing_ok=True)
        _diag_log(f"  清理临时文件: {audio_path}")

    if start > 0 or end > 0:
        segments = [
            s for s in segments
            if s.end >= start and s.start <= end
        ]
        full_text = " ".join(s.text for s in segments)

    # 保持子目录结构
    if output_dir and base_dir:
        rel = video_path.parent.relative_to(base_dir)
        out = output_dir / rel
    elif output_dir:
        out = output_dir
    else:
        out = None

    files = write_outputs(video_path, full_text, segments, out, formats)

    return {
        "video": str(video_path),
        "text": full_text,
        "language": language,
        **files,
    }


# ─── 批量调度 ─────────────────────────────────────────────

def transcribe_core(video: str, output_dir: str | None = None,
                    model: str = "large-v3", language: str = "zh",
                    start: float = 0.0, end: float = 0.0,
                    formats: list[str] | None = None,
                    recursive: bool = True,
                    extensions: list[str] | None = None) -> dict:
    """Core transcription logic. Returns result summary dict."""
    try:
        return _transcribe_core_impl(video, output_dir, model, language,
                                     start, end, formats, recursive, extensions)
    except Exception as e:
        import traceback
        _diag_log(f"FATAL: {traceback.format_exc()}")
        return {
            "results": [],
            "errors": [{"file": video, "error": f"致命错误: {e}\n{traceback.format_exc()}"}],
            "summary": "0/0 成功",
        }


def _transcribe_core_impl(video, output_dir, model, language,
                          start, end, formats, recursive, extensions):
    """Implementation of transcribe_core."""
    _diag_log("_transcribe_core_impl 开始")
    if formats is None:
        formats = ["txt"]

    ext_set = set(extensions) if extensions else DEFAULT_EXTENSIONS
    _diag_log(f"find_videos 调用: video={video}, recursive={recursive}, exts={ext_set}")
    videos = find_videos(video, recursive=recursive, extensions=ext_set)
    _diag_log(f"find_videos 返回: {len(videos)} 个文件")

    if not videos:
        _diag_log("无视频文件，返回错误")
        return {
            "results": [],
            "errors": [{"file": video, "error": "没有找到支持的视频文件"}],
            "summary": "0/0 成功",
        }

    output = Path(output_dir) if output_dir else None
    vpath = Path(video)
    base_dir = vpath if vpath.is_dir() else vpath.parent
    results = []
    errors = []
    skipped = 0

    for i, v in enumerate(videos, 1):
        # 跳过已有输出文件的
        if output:
            rel = v.parent.relative_to(base_dir) if base_dir != v.parent else Path(".")
            out_dir = output / rel
        else:
            out_dir = v.parent
        txt_file = out_dir / f"{v.stem}.txt"
        if txt_file.exists():
            _diag_log(f"[{i}/{len(videos)}] 跳过(已存在): {v.name}")
            skipped += 1
            continue

        _diag_log(f"[{i}/{len(videos)}] 处理: {v.name}")
        try:
            r = process_one(v, output, base_dir, model, language, start, end, formats)
        except Exception as e:
            import traceback
            _diag_log(f"  异常 {v.name}: {traceback.format_exc()}")
            errors.append({"file": str(v), "error": f"{e}\n{traceback.format_exc()}"})
        else:
            if "error" in r:
                errors.append(r)
                _diag_log(f"  错误: {r['error'][:100]}")
            else:
                results.append(r)
                _diag_log(f"  成功")

    summary = f"成功 {len(results)}/{len(videos)} 个文件, 跳过 {skipped} 个"
    _diag_log(f"完成: {summary}")
    return {"results": results, "errors": errors, "summary": summary}


# ─── MCP Tool ─────────────────────────────────────────────

@mcp.tool()
def transcribe(
    video: str,
    output_dir: str | None = None,
    model: str = "large-v3",
    language: str = "zh",
    start: float = 0.0,
    end: float = 0.0,
    formats: list[str] | None = None,
    recursive: bool = True,
    extensions: list[str] | None = None,
) -> dict:
    """从视频文件中提取语音文字。支持单文件和批量文件夹。
    """
    import datetime as _dt
    with open(Path(__file__).parent / ".tool_diag.log", "a", encoding="utf-8") as _f:
        _f.write(f"\n{_dt.datetime.now()} TOOL CALLED video={video} output_dir={output_dir}\n")
        _f.flush()
        _f.write("  check_ffmpeg...\n")
        _f.flush()
        check_ffmpeg()
        _f.write("  transcribe_core...\n")
        _f.flush()
        r = transcribe_core(
            video=video, output_dir=output_dir, model=model,
            language=language, start=start, end=end,
            formats=formats, recursive=recursive,
            extensions=extensions,
        )
        _f.write(f"  done: {r.get('summary','?')}\n")
        _f.flush()
        return r


# ─── 入口 ─────────────────────────────────────────────────

def main():
    check_ffmpeg()
    mcp.run(transport="stdio", show_banner=False)


if __name__ == "__main__":
    main()
