# -*- coding: utf-8 -*-
"""BPM / 调式分析：基于 librosa（工业界标准音频分析库）

流程：
- BPM：onset strength → beat_track 动态规划追踪 → 候选值从 tempogram 峰值取
- 调式：谐波分离（去掉鼓）→ chroma_cqt + chroma_cens 混合 → Krumhansl 轮廓相关

为什么要谐波分离：鼓和贝斯的瞬态会把色度图搅乱，去掉打击乐后调性信号干净很多。
实测 Never Gonna Give You Up：分离前 F minor（错），分离后 G# major（对，相关系数 0.83）。

性能：librosa 首次调用要走 numba JIT，约 8 秒。启动时 warmup() 预热一次，
之后单曲分析约 2-3 秒（60 秒采样）。
"""
from __future__ import annotations

import math
import subprocess
import sys
import threading
from pathlib import Path

import numpy as np

SR = 22050          # 分析采样率
HOP = 512
ANALYZE_SECONDS = 60.0   # BPM 用前 60 秒，拍点够多、回归才稳
KEY_SECONDS = 60.0       # 调式用前 60 秒：实测比 40 秒置信度更高（0.80 → 0.85）

# Windows 上把子进程丢进"无窗口"模式。
# 打包成 windowed exe 后父进程没有控制台，Windows 会给 ffmpeg 新建一个黑框
# 闪一下 —— 这就是用户说的"怎么还调用终端"。
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
# 分析是纯 CPU 活，下载是 I/O 为主。把分析子进程降到「低于正常」优先级，
# 让 Windows 调度器优先保证下载线程/网络，分析变慢一点没关系，
# 但不至于和下载抢 CPU 抢到卡顿。
_BELOW_NORMAL = 0x00004000 if sys.platform == "win32" else 0
_LOW_PRIO = _NO_WINDOW | _BELOW_NORMAL

# Krumhansl-Kessler 调性轮廓（1982 年实验数据，每个音级在调内的稳定感）
KK_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09,
                     2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
KK_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53,
                     2.54, 4.75, 3.98, 2.69, 3.34, 3.17])

NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

# Camelot 轮（DJ 和声混音编号），索引 = 音级
CAMELOT_MAJOR = ["8B", "3B", "10B", "5B", "12B", "7B",
                 "2B", "9B", "4B", "11B", "6B", "1B"]
CAMELOT_MINOR = ["5A", "12A", "7A", "2A", "9A", "4A",
                 "11A", "6A", "1A", "8A", "3A", "10A"]


# ============ Essentia 后端（官方预编译二进制，最准）============
# Essentia 是 MTG（巴塞罗那庞培法布拉大学音乐技术组）的开源 MIR 库。
# 这里用的是他们官方发布的 Windows 静态二进制 streaming_extractor_music，
# 内部走 RhythmExtractor2013(multifeature) 算 BPM、KeyExtractor(edma) 算调式。
#
# 为什么值得引入：
#   librosa 的 beat_track 内置一个以 120 BPM 为中心的先验，速度离 120 越远
#   越容易跳到半速/2:3 的错层级（实测 150 → 报 100.5、160 → 107、85 → 170）。
#   Essentia 的 multifeature 方法有独立的 BPM 直方图投票，实测这四种全对
#   （150 → 150.95、160 → 161.73、85 → 84.87、174 → 172.27），平均误差 0.86；
#   判调在 12 个移调样本上 12/12 全对。
#   代价是慢（20 秒音频约 2-3 秒），但准确率优先。
#
# 为什么走 exe 子进程而不是 Python 绑定：
#   essentia 的 PyPI wheel 只发 Linux/macOS，Windows 得自己编译（要 Windows SDK），
#   官方预编译 exe 是唯一"原封不动"的用法。
ESSENTIA_EXE_NAME = "streaming_extractor_music.exe"
ESSENTIA_PROFILE = "essentia_profile.yaml"
ESSENTIA_SECONDS = 40.0     # 40 秒判调比 20 秒稳（20 秒容易被局部和声带偏）
ESSENTIA_SR = 44100


def _essentia_dir() -> Path:
    """exe 与 profile 的位置

    打包后可能在两处：
      _MEIPASS/tools/essentia     （onefile 模式）
      <exe目录>/_internal/tools/essentia（onedir 模式，PyInstaller 6.x 不再设 _MEIPASS）
    开发时就是项目根的 tools/essentia。
    """
    cands = []
    mp = getattr(sys, "_MEIPASS", None)
    if mp:
        cands.append(Path(mp) / "tools" / "essentia")
    try:
        exe_dir = Path(sys.executable).resolve().parent
        cands.append(exe_dir / "_internal" / "tools" / "essentia")
        cands.append(exe_dir / "tools" / "essentia")
    except Exception:
        pass
    cands.append(Path(__file__).resolve().parent / "tools" / "essentia")
    for c in cands:
        if (c / ESSENTIA_EXE_NAME).exists():
            return c
    return cands[-1]


def _essentia_available() -> bool:
    return (_essentia_dir() / ESSENTIA_EXE_NAME).exists()


def _essentia_run(path: Path, ffmpeg: str, start: float, seg: float) -> dict | None:
    """截一段音频喂给 Essentia，返回原始 JSON

    -ss 放在 -i 之后（精确 seek）。放前面虽然快 0.5 秒，但实测切点会落在
    不同的帧边界上，同一首歌两次跑出过不同调性 —— 不稳，不用。
    """
    global _ESSENTIA_ERR
    import json
    import shutil
    import tempfile

    d = _essentia_dir()
    exe = d / ESSENTIA_EXE_NAME
    prof = d / ESSENTIA_PROFILE
    if not exe.exists():
        _ESSENTIA_ERR = f"exe 不存在: {exe}"
        return None

    tmpdir = tempfile.mkdtemp(prefix="ess_")
    wav = Path(tmpdir) / "in.wav"
    out_json = Path(tmpdir) / "out.json"
    # profile 必须放在纯 ASCII 路径下再传给 exe。
    # Essentia 的 C++ main 用的是 ANSI argv，含中文的参数会乱码 →
    # 打不开 profile → 直接 rc=1 退出且不打印任何错误（踩过这个坑）。
    prof_local = Path(tmpdir) / "essentia_profile.yaml"
    have_prof = False
    if prof.exists():
        try:
            shutil.copyfile(str(prof), str(prof_local))
            have_prof = True
        except Exception:
            have_prof = False
    try:
        cmd = [ffmpeg, "-v", "error", "-y", "-nostdin", "-i", str(path)]
        if start > 0:
            cmd += ["-ss", f"{start:.2f}"]
        cmd += ["-t", f"{seg:.2f}", "-acodec", "pcm_s16le", "-ac", "1",
                "-ar", str(ESSENTIA_SR), str(wav)]
        r = subprocess.run(cmd, capture_output=True, creationflags=_LOW_PRIO)
        if r.returncode != 0 or not wav.exists():
            _ESSENTIA_ERR = "ffmpeg 截取失败: " + \
                (r.stderr or b"").decode("utf-8", "ignore")[:150]
            return None

        args = [str(exe), str(wav), str(out_json)]
        if have_prof:
            args.append(str(prof_local))
        r2 = subprocess.run(args, capture_output=True, creationflags=_LOW_PRIO,
                            timeout=180)
        if not out_json.exists():
            _ESSENTIA_ERR = (f"exe 未产出 json  returncode={r2.returncode} "
                             f"stderr=" + (r2.stderr or b"").decode("utf-8", "ignore")[:150])
            return None
        with open(out_json, "r", encoding="utf-8") as f:
            j = json.load(f)
        _ESSENTIA_ERR = ""
        return j
    except Exception as e:
        _ESSENTIA_ERR = f"{type(e).__name__}: {str(e)[:150]}"
        return None
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# key_strength 低于这个值就补跑第二段交叉验证
_KEY_CONF_OK = 0.60


def _essentia_analyze(path: Path, ffmpeg: str) -> dict | None:
    """跑 Essentia：先取 40 秒中段，不够可信再补一段

    为什么是 40 秒而不是 20 秒：
      20 秒太短，容易被局部和声带偏。实测同一首歌从 0 秒取 20 秒判成 C# major
      （前奏只有 C# 和弦），25% 位置取 20 秒也飘到过 C#；改成 40 秒后就稳定判对
      G# major（strength 0.84）。代价是慢（6.5 秒 vs 3 秒），但准确率优先。

    为什么从 20% 位置开始：
      真实歌曲前 20 秒常是纯鼓前奏或单和弦，判调会被带偏。
    """
    dur = 0.0
    try:
        import soundfile as sf
        info = sf.info(str(path))
        dur = info.frames / float(info.samplerate)
    except Exception:
        return None

    if dur <= ESSENTIA_SECONDS + 2.0:
        spots = [(0.0, dur)]
    else:
        seg = ESSENTIA_SECONDS
        p1 = min(max(dur * 0.20, 10.0), max(dur - seg - 1.0, 0.0))
        p2 = min(max(dur * 0.60, 10.0), max(dur - seg - 1.0, 0.0))
        spots = [(p1, seg)]
        if abs(p2 - p1) > 5.0:
            spots.append((p2, seg))

    best = None
    best_score = -1.0
    for start, seg in spots:
        j = _essentia_run(path, ffmpeg, start, seg)
        if not j:
            continue
        tonal = j.get("tonal") or {}
        strength = float(tonal.get("key_strength") or 0.0)
        agree = (tonal.get("chords_key") == tonal.get("key_key")
                 and tonal.get("chords_scale") == tonal.get("key_scale"))
        score = strength + (0.05 if agree else 0.0)
        if score > best_score:
            best, best_score = j, score
        if best_score >= _KEY_CONF_OK:
            break       # 已经够可信，不用补第二段
    return best


def _essentia_to_result(j: dict) -> dict | None:
    """把 Essentia 的 JSON 转成本项目字段"""
    if not isinstance(j, dict):
        return None
    root_map = {"C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4,
                "F": 5, "F#": 6, "Gb": 6, "G": 7, "G#": 8, "Ab": 8,
                "A": 9, "A#": 10, "Bb": 10, "B": 11}

    rhythm = j.get("rhythm") or {}
    tonal = j.get("tonal") or {}

    bpm = rhythm.get("bpm")
    bpm = float(bpm) if isinstance(bpm, (int, float)) and bpm > 0 else None

    k = tonal.get("key_key")
    sc = tonal.get("key_scale")
    root = root_map.get(str(k)) if k else None
    if root is None or sc not in ("major", "minor"):
        return None

    key = f"{NOTES[root]} {sc}"
    camelot = (CAMELOT_MAJOR if sc == "major" else CAMELOT_MINOR)[root]
    strength = float(tonal.get("key_strength") or 0.0)

    # 用和弦判定的调性做交叉验证：两个独立算法一致时可信度更高
    agree = (tonal.get("chords_key") == k and tonal.get("chords_scale") == sc)
    conf = min(1.0, strength + (0.05 if agree else 0.0))

    return {
        "bpm": round(bpm, 1) if bpm else None,
        "key": key,
        "camelot": camelot,
        "confidence": round(max(0.0, min(1.0, conf)), 2),
        "bpm_candidates": [],
    }


# soundfile（libsndfile）原生支持的容器，走直读路径
# 不支持的（m4a/aac/opus/wma）退回 ffmpeg 子进程
_SF_EXTS = {".wav", ".flac", ".mp3", ".ogg", ".aiff", ".aif", ".au", ".caf",
            ".w64", ".rf64", ".mpc", ".voc", ".xi", ".sds"}

_last_decoder = ""       # 调试用：记录上次走的哪条解码路径
_ESSENTIA_ERR = ""       # 调试用：记录 Essentia 路径失败在哪一步


def _decode(path: str | Path, ffmpeg: str, seconds: float | None = ANALYZE_SECONDS):
    """把音频解成 22050Hz 单声道 float32

    优先 soundfile 直读：实测 96 ms，而 ffmpeg 子进程要 690 ms ——
    其中 600 ms 纯粹是进程启动开销，读两分钟音频也就多几十毫秒。
    波形相关性 1.0000，判出来的 BPM / 调式和 ffmpeg 完全一致。
    格式不支持（m4a / aac / opus / wma）才退回 ffmpeg。
    """
    global _last_decoder
    p_ = Path(path)
    if p_.suffix.lower() in _SF_EXTS:
        try:
            y = _decode_soundfile(p_, seconds)
            _last_decoder = "soundfile"
            return y
        except Exception as e:
            _last_decoder = f"ffmpeg(直读失败:{type(e).__name__})"
    else:
        _last_decoder = "ffmpeg(格式不支持直读)"
    return _decode_ffmpeg(p_, ffmpeg, seconds)


def _decode_soundfile(path: Path, seconds: float | None) -> np.ndarray:
    """libsndfile 直读 + scipy 重采样（librosa.resample 实测要 1.2s，这个 17ms）

    打包后的坑：soundfile 靠 `os.path.dirname(_soundfile_data.__file__)` 找
    libsndfile_x64.dll，而 PyInstaller 把 _soundfile_data 塞进 PYZ，`__file__`
    变成 None → TypeError → 它以为没有内置库 → ImportError。
    所以这里先把 `__file__` 指到真实数据目录（我们自己 collect_data_files 打进去的）。
    """
    import os
    import sys

    try:
        import _soundfile_data
        d = getattr(_soundfile_data, "__file__", None)
        need = True
        if d:
            cand = Path(d).parent / "libsndfile_x64.dll"
            need = not cand.exists()
        if need:
            meipass = getattr(sys, "_MEIPASS", None) or str(Path(sys.argv[0]).parent)
            for base in (Path(meipass), Path(meipass) / "_internal"):
                hit = base / "_soundfile_data" / "libsndfile_x64.dll"
                if hit.exists():
                    _soundfile_data.__file__ = str(hit.parent / "__init__.py")
                    # 顺手把目录加进 DLL 搜索路径，cffi dlopen 也能找到
                    try:
                        os.add_dll_directory(str(hit.parent))
                    except Exception:
                        pass
                    break
    except Exception:
        pass

    import soundfile as sf
    from scipy.signal import resample_poly

    info = sf.info(str(path))
    frames = int(seconds * info.samplerate) if seconds else -1
    data, sr = sf.read(str(path), frames=frames, dtype="float32",
                       always_2d=True)
    mono = data.mean(axis=1) if data.shape[1] > 1 else data[:, 0]
    if sr != SR:
        g = math.gcd(SR, int(sr))
        mono = resample_poly(mono, SR // g, int(sr) // g)
    y = np.ascontiguousarray(mono, dtype=np.float32)
    if y.size < SR:                   # 不足 1 秒
        raise RuntimeError("音频太短，无法分析")
    return y


def _decode_ffmpeg(path: Path, ffmpeg: str, seconds: float | None) -> np.ndarray:
    """兜底：用自带 ffmpeg 解成 f32le 单声道"""
    cmd = [ffmpeg, "-v", "error", "-nostdin"]
    if seconds:
        cmd += ["-t", str(seconds)]
    cmd += ["-i", str(path), "-f", "f32le", "-acodec", "pcm_f32le",
            "-ac", "1", "-ar", str(SR), "-"]
    p = subprocess.run(cmd, capture_output=True, creationflags=_LOW_PRIO)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or b"").decode("utf-8", "ignore")[:300]
                           or "ffmpeg 解码失败")
    y = np.frombuffer(p.stdout, dtype=np.float32)
    if y.size < SR:
        raise RuntimeError("音频太短，无法分析")
    return np.ascontiguousarray(y, dtype=np.float32)


def _fold(bpm: float) -> float:
    """把 BPM 折叠进 70-180（人耳舒适区，压掉半速/倍速）"""
    while bpm < 70.0:
        bpm *= 2.0
    while bpm > 180.0:
        bpm /= 2.0
    return bpm


def _candidates(onset, top=5):
    """节拍候选：tempogram 峰值 + 它的半速/倍速/2:3/3:2 亲属

    BPM 的"层级"（半速、倍速、3:2）在算法上天然有歧义，任何自动方法都可能选错。
    beat_track 自带一个以 120 BPM 为中心的先验，速度离 120 越远越容易跳层级
    （实测 150 BPM 的曲子会被拉到 100.5，160 的会被拉到 107）。
    与其赌一个"绝对正确"，不如把常见比值全列出来，让用户一键切换 ——
    界面上的候选胶囊就是干这个的。
    """
    import librosa
    from scipy.signal import find_peaks

    tg = librosa.feature.tempogram(onset_envelope=onset, sr=SR, hop_length=HOP)
    prof = np.median(tg, axis=1)
    freqs = librosa.tempo_frequencies(tg.shape[0], sr=SR, hop_length=HOP)
    ok = (freqs >= 60) & (freqs <= 200)
    if not ok.any():
        return []
    prof, freqs = prof[ok], freqs[ok]
    idx, _ = find_peaks(prof, distance=8)
    if idx.size == 0:
        return []
    order = idx[np.argsort(prof[idx])[::-1]]

    out = []
    for i in order[:3]:                     # 只取最强 3 个峰，再展开亲属
        base = float(freqs[i])
        for ratio in (1.0, 2.0, 0.5, 1.5, 2.0 / 3.0, 4.0 / 3.0, 0.75):
            v = base * ratio
            if not (70.0 <= v <= 180.0):
                continue
            v = round(v, 1)
            if all(abs(v - o) > 0.6 for o in out):
                out.append(v)
    return out[:top]


def _tempo(y):
    """BPM：beat_track 找拍点，再用拍点位置做线性回归精修

    为什么不能直接用 beat_track 返回的 tempo：
      它那个数是从 tempogram 的**离散频率格子**里取的，格子宽 1-2 BPM。
      实测 122 BPM 的素材会被量化成 123.05，140 的会被量化成 143.55 ——
      这就是"122 测成 123"的根因。

      拍点本身只有帧号精度（每帧 23ms），但 60 秒里有 100+ 个拍点，
      对「拍序号 → 帧号」做最小二乘回归，平均误差被摊掉，
      合成信号实测误差 0.00，真实歌曲 113.7 也落在正确位置。
    """
    import librosa

    onset = librosa.onset.onset_strength(y=y, sr=SR, hop_length=HOP)
    if onset.size < 32 or float(onset.std()) < 1e-9:
        return None, []

    tempo, beats = librosa.beat.beat_track(
        onset_envelope=onset, sr=SR, hop_length=HOP, trim=False)
    coarse = float(np.atleast_1d(tempo)[0])
    if not np.isfinite(coarse) or coarse <= 0:
        return None, []

    bpm = _refine_by_beats(beats, coarse)
    bpm = round(_fold(bpm), 1)
    cands = _candidates(onset)
    # 把自身排到候选首位
    cands = [bpm] + [c for c in cands if abs(c - bpm) > 0.5]
    return bpm, cands[:4]


def _refine_by_beats(beats, coarse: float) -> float:
    """用拍点帧号回归出精确 BPM；拍点太少或跑偏就退回粗估"""
    if beats is None or len(beats) < 8:
        return coarse
    b = np.asarray(beats, dtype=float)
    slope = float(np.polyfit(np.arange(len(b), dtype=float), b, 1)[0])
    if not np.isfinite(slope) or slope <= 0:
        return coarse
    fine = 60.0 * SR / (HOP * slope)
    # 拍点跟丢时会给出半速/倍速，和粗估差太多就说明不可信
    if abs(fine - coarse) > max(6.0, coarse * 0.12):
        return coarse
    return fine


def _chroma(y):
    """色度向量：先做谐波分离（去鼓），再算 chroma_cqt + chroma_cens 平均

    为什么用时间域 HPSS 而不是在 CQT 频谱上做：
      我试过把中值滤波挪到 CQT 幅度谱上（快 8 倍，只要 200ms），
      但实测在真实录音上置信度掉了 0.10-0.25（0.68 → 0.59 这种量级）。
      置信度低 = 判别力弱 = 遇到稍微模糊的曲子就判翻。
      "准确率"比"秒出"重要，所以宁可慢一点也要用回这条链。

    为什么要 cens：
      chroma_cqt 音准好但对音量起伏敏感，chroma_cens 做了能量归一化和时间平滑，
      抗演奏差异、抗副歌/主歌动态差。两者归一化后平均，比单用任何一个稳。
    """
    import librosa

    try:
        tuning = float(librosa.estimate_tuning(y=y, sr=SR))
    except Exception:
        tuning = 0.0
    if not np.isfinite(tuning):
        tuning = 0.0

    try:
        yh = librosa.effects.harmonic(y=y, margin=3.0)
    except Exception:
        yh = y

    c1 = librosa.feature.chroma_cqt(y=yh, sr=SR, hop_length=HOP, tuning=tuning)
    c2 = librosa.feature.chroma_cens(y=yh, sr=SR, hop_length=HOP, tuning=tuning)
    # 各自归一化后平均，避免量级差主导
    v1 = c1.mean(axis=1)
    v2 = c2.mean(axis=1)
    v1 = v1 / (v1.sum() + 1e-9)
    v2 = v2 / (v2.sum() + 1e-9)
    return (v1 + v2) / 2.0


def _key(y):
    """调式：色度向量与 24 个调的 KK 轮廓做 Pearson 相关，取最大值"""
    chroma = _chroma(y)
    if chroma.sum() <= 0:
        return None, 0.0, None

    v = chroma - chroma.mean()
    vn = float(np.linalg.norm(v))
    if vn < 1e-9:
        return None, 0.0, None

    best = (None, None, -2.0)
    for root in range(12):
        rot = np.roll(v, -root)
        for scale, prof in (("major", KK_MAJOR), ("minor", KK_MINOR)):
            p = prof - prof.mean()
            r = float(np.dot(rot, p) / (vn * np.linalg.norm(p) + 1e-9))
            if r > best[2]:
                best = (root, scale, r)

    root, scale, r = best
    if root is None:
        return None, 0.0, None
    key = f"{NOTES[root]} {scale}"
    camelot = (CAMELOT_MAJOR if scale == "major" else CAMELOT_MINOR)[root]
    return key, round(max(0.0, min(1.0, r)), 2), camelot


def analyze(path: str | Path, ffmpeg: str, seconds: float | None = ANALYZE_SECONDS) -> dict:
    """返回 {bpm, bpm_candidates, key, camelot, confidence, loudness_db, ...}

    主路径：Essentia 官方提取器（BPM 和调式都最准）
    兜底：Essentia 不可用时退回纯 librosa 链

    速度不是目标，准确率才是 —— 用户明确说过"没必要秒出"。
    Essentia 路径约 3-4 秒，librosa 兜底约 2-3 秒。
    """
    import os
    import time

    t0 = time.perf_counter()

    # ---- 主路径：Essentia ----
    res = None
    ess_ms = None
    if _essentia_available():
        t_ess = time.perf_counter()
        j = _essentia_analyze(Path(path), ffmpeg)
        ess_ms = round((time.perf_counter() - t_ess) * 1000)
        if j:
            r = _essentia_to_result(j)
            if r and r.get("bpm") and r.get("key"):
                res = r

    # ---- 兜底：librosa ----
    if res is None:
        ensure_warm()
        y = _decode(path, ffmpeg, seconds)
        peak = float(np.abs(y).max()) or 1.0
        rms = float(np.sqrt(np.mean((y / peak) ** 2)))
        loud = round(20.0 * np.log10(rms + 1e-9), 1) if rms > 0 else None
        bpm, cands = _tempo(y)
        k = y[:_key_len()] if y.size > _key_len() else y
        key, conf, camelot = _key(k)
        return {
            "bpm": bpm,
            "bpm_candidates": cands,
            "key": key,
            "camelot": camelot,
            "confidence": conf,
            "loudness_db": loud,
            "duration_analyzed": round(y.size / SR, 1),
            "_timing_ms": {"engine": "librosa", "total": round((time.perf_counter() - t0) * 1000)},
        }

    # Essentia 不给响度，需要的话用 soundfile 快速估一下
    loud = None
    try:
        y = _decode(path, ffmpeg, min(seconds or 60.0, 60.0))
        peak = float(np.abs(y).max()) or 1.0
        rms = float(np.sqrt(np.mean((y / peak) ** 2)))
        loud = round(20.0 * np.log10(rms + 1e-9), 1) if rms > 0 else None
    except Exception:
        pass

    res["loudness_db"] = loud
    res["duration_analyzed"] = ESSENTIA_SECONDS
    if os.environ.get("YT_AUDIO_TIMING"):
        res["_timing_ms"] = {
            "engine": "essentia",
            "essentia": ess_ms,
            "total": round((time.perf_counter() - t0) * 1000),
        }
    return res


def _key_len() -> int:
    return int(KEY_SECONDS * SR)


_WARMED = False
_WARM_LOCK = threading.Lock()


def warmup():
    """预热 numba JIT：不预热的话第一次分析要多等 8 秒

    必须把 analyze() 真正会走到的每一条路都过一遍 —— 只热 beat_track 和
    chroma 的话，第一次分析还会在 HPSS（去鼓）那里现场编译，白等 4 秒。

    加锁 + 幂等：以前预热线程和分析线程会同时跑 JIT，两个线程抢 CPU
    互相拖慢（实测一次预热被拖到 113 秒）。现在谁先到谁编译，后来的等锁复用。
    """
    global _WARMED
    with _WARM_LOCK:            # 整个编译过程持锁，别人进不来
        if _WARMED:
            return True
        try:
            import librosa
            rng = np.random.default_rng(0)
            y = (rng.standard_normal(SR * 4) * 0.1).astype(np.float32)

            # ① BPM 链：onset → beat_track → tempogram（_candidates 用）
            onset = librosa.onset.onset_strength(y=y, sr=SR, hop_length=HOP)
            librosa.beat.beat_track(onset_envelope=onset, sr=SR,
                                    hop_length=HOP, trim=False)
            librosa.feature.tempogram(onset_envelope=onset, sr=SR,
                                      hop_length=HOP)

            # ② 调式链：时域去鼓 → chroma_cqt + chroma_cens（最贵那步，必须预热）
            librosa.effects.harmonic(y=y, margin=3.0)
            librosa.estimate_tuning(y=y, sr=SR)
            librosa.feature.chroma_cqt(y=y, sr=SR, hop_length=HOP)
            librosa.feature.chroma_cens(y=y, sr=SR, hop_length=HOP)
            return True
        except Exception:
            return False
        finally:
            _WARMED = True      # 失败也置位，别让分析反复重试预热


def ensure_warm():
    """分析前确保 JIT 已就绪（幂等；正在预热就阻塞等它编译完）"""
    warmup()


if __name__ == "__main__":
    import sys
    import time

    ff = sys.argv[2] if len(sys.argv) > 2 else "ffmpeg"
    warmup()
    t0 = time.time()
    r = analyze(sys.argv[1], ff)
    print(f"耗时 {time.time() - t0:.2f}s")
    for k, v in r.items():
        print(f"  {k}: {v}")
