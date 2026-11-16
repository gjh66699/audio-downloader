# -*- coding: utf-8 -*-
"""音频标签读写（mutagen）：MP3/ID3 与 WAV/RIFF INFO

只处理本工具自己产出的两种格式，字段映射保持简单：
- title / artist / album / albumartist / date / genre / track / comment
- 封面（MP3 用 APIC，WAV 不支持）
"""
from __future__ import annotations

from pathlib import Path

TEXT_FIELDS = ("title", "artist", "album", "albumartist",
               "date", "genre", "track", "comment")


def read_tags(path: str | Path) -> dict:
    path = Path(path)
    ext = path.suffix.lower()
    if ext == ".mp3":
        return _read_mp3(path)
    if ext == ".wav":
        return _read_wav(path)
    if ext in (".m4a", ".mp4", ".aac"):
        return _read_m4a(path)
    return {"error": f"不支持的格式 {ext}"}


def write_tags(path: str | Path, data: dict) -> None:
    path = Path(path)
    ext = path.suffix.lower()
    if ext == ".mp3":
        _write_mp3(path, data)
    elif ext == ".wav":
        _write_wav(path, data)
    elif ext in (".m4a", ".mp4", ".aac"):
        _write_m4a(path, data)
    else:
        raise ValueError(f"不支持的格式 {ext}")


# ---------------- M4A / MP4 ----------------
def _read_m4a(path: Path) -> dict:
    from mutagen.mp4 import MP4

    out = {}
    try:
        m = MP4(path)
        out["duration"] = round(m.info.length, 1)
        out["bitrate"] = round((m.info.bitrate or 0) / 1000)
        out["sample_rate"] = m.info.sample_rate
        out["channels"] = m.info.channels
    except Exception:
        return {"error": "无法解析该 M4A 文件"}

    tags = m.tags or {}
    mapping = (("title", "\xa9nam"), ("artist", "\xa9ART"), ("album", "\xa9alb"),
               ("albumartist", "aART"), ("date", "\xa9day"),
               ("genre", "\xa9gen"), ("comment", "\xa9cmt"))
    for field, key in mapping:
        v = tags.get(key)
        try:
            out[field] = str(v[0]) if v else ""
        except Exception:
            out[field] = ""
    trkn = tags.get("trkn")
    out["track"] = str(trkn[0][0]) if trkn else ""
    covr = tags.get("covr")
    out["has_cover"] = bool(covr)
    if covr:
        try:
            out["cover_size"] = len(bytes(covr[0]))
        except Exception:
            pass
    return out


def _write_m4a(path: Path, data: dict) -> None:
    from mutagen.mp4 import MP4, MP4Cover

    m = MP4(path)
    if m.tags is None:
        m.add_tags()
    tags = m.tags

    mapping = {"title": "\xa9nam", "artist": "\xa9ART", "album": "\xa9alb",
               "albumartist": "aART", "date": "\xa9day",
               "genre": "\xa9gen", "comment": "\xa9cmt"}
    for field, key in mapping.items():
        if field not in data:
            continue
        val = str(data.get(field) or "").strip()
        if val:
            tags[key] = [val]
        elif key in tags:
            del tags[key]

    if "track" in data:
        val = str(data.get("track") or "").strip()
        if val.isdigit():
            tags["trkn"] = [(int(val), 0)]
        elif "trkn" in tags:
            del tags["trkn"]

    if data.get("cover_base64") is not None:
        import base64
        b64 = data["cover_base64"]
        if b64:
            raw = base64.b64decode(b64.split(",")[-1])
            fmt = MP4Cover.FORMAT_JPEG
            if raw[:8] == b"\x89PNG\r\n\x1a\n":
                fmt = MP4Cover.FORMAT_PNG
            tags["covr"] = [MP4Cover(raw, imageformat=fmt)]
        elif "covr" in tags:
            del tags["covr"]
    m.save()


# ---------------- MP3 / ID3 ----------------
def _read_mp3(path: Path) -> dict:
    from mutagen.id3 import ID3, ID3NoHeaderError
    from mutagen.mp3 import MP3

    out = {}
    try:
        m = MP3(path)
        out["duration"] = round(m.info.length, 1)
        out["bitrate"] = round((m.info.bitrate or 0) / 1000)
        out["sample_rate"] = m.info.sample_rate
        out["channels"] = m.info.channels
    except Exception:
        pass

    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        out["has_cover"] = False
        return out

    def first(fid):
        f = tags.get(fid)
        if not f:
            return ""
        try:
            return str(f.text[0])
        except Exception:
            return str(f)

    out["title"] = first("TIT2")
    out["artist"] = first("TPE1")
    out["album"] = first("TALB")
    out["albumartist"] = first("TPE2")
    out["date"] = first("TDRC")
    out["genre"] = first("TCON")
    out["comment"] = first("COMM::eng") or first("COMM")
    trck = first("TRCK")
    out["track"] = trck
    apic = tags.getall("APIC")
    out["has_cover"] = bool(apic)
    if apic:
        out["cover_mime"] = apic[0].mime
        out["cover_size"] = len(apic[0].data or b"")
    return out


def _write_mp3(path: Path, data: dict) -> None:
    from mutagen.id3 import (ID3, TIT2, TPE1, TALB, TPE2, TDRC, TCON,
                             TRCK, COMM, APIC, ID3NoHeaderError)

    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        tags = ID3()

    mapping = {
        "title": (TIT2, "TIT2"),
        "artist": (TPE1, "TPE1"),
        "album": (TALB, "TALB"),
        "albumartist": (TPE2, "TPE2"),
        "date": (TDRC, "TDRC"),
        "genre": (TCON, "TCON"),
        "track": (TRCK, "TRCK"),
    }
    for field, (cls, key) in mapping.items():
        if field not in data:
            continue
        val = str(data.get(field) or "").strip()
        if val:
            tags.setall(key, [cls(encoding=3, text=[val])])
        else:
            tags.delall(key)

    if "comment" in data:
        val = str(data.get("comment") or "").strip()
        tags.delall("COMM")
        if val:
            tags.add(COMM(encoding=3, lang="eng", desc="", text=[val]))

    # 封面：传 base64 或本地路径
    if data.get("cover_base64") is not None:
        import base64
        b64 = data["cover_base64"]
        tags.delall("APIC")
        if b64:
            raw = base64.b64decode(b64.split(",")[-1])
            mime = "image/jpeg"
            if raw[:8] == b"\x89PNG\r\n\x1a\n":
                mime = "image/png"
            elif raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
                mime = "image/webp"
            tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=raw))

    tags.save(path, v2_version=3)


# ---------------- WAV / RIFF INFO ----------------
def _read_wav(path: Path) -> dict:
    from mutagen.wave import WAVE

    out = {}
    try:
        m = WAVE(path)
        out["duration"] = round(m.info.length, 1)
        out["sample_rate"] = m.info.sample_rate
        out["channels"] = m.info.channels
        out["bitrate"] = round((m.info.sample_rate * m.info.channels * 16) / 1000)
    except Exception:
        pass

    try:
        tags = WAVE(path).tags
    except Exception:
        tags = None
    if not tags:
        out["has_cover"] = False
        return out

    for field, key in (("title", "TIT2"), ("artist", "TPE1"), ("album", "TALB"),
                       ("albumartist", "TPE2"), ("date", "TDRC"),
                       ("genre", "TCON"), ("comment", "COMM")):
        try:
            v = tags.get(key)
            out[field] = str(v.text[0]) if v else ""
        except Exception:
            out[field] = ""
    out["track"] = ""
    out["has_cover"] = False
    return out


def _write_wav(path: Path, data: dict) -> None:
    from mutagen.wave import WAVE
    from mutagen.id3 import TIT2, TPE1, TALB, TPE2, TDRC, TCON, COMM

    m = WAVE(path)
    if m.tags is None:
        m.add_tags()
    tags = m.tags
    mapping = {
        "title": (TIT2, "TIT2"), "artist": (TPE1, "TPE1"),
        "album": (TALB, "TALB"), "albumartist": (TPE2, "TPE2"),
        "date": (TDRC, "TDRC"), "genre": (TCON, "TCON"),
    }
    for field, (cls, key) in mapping.items():
        if field not in data:
            continue
        val = str(data.get(field) or "").strip()
        if val:
            tags.setall(key, [cls(encoding=3, text=[val])])
        else:
            tags.delall(key)
    if "comment" in data:
        val = str(data.get("comment") or "").strip()
        tags.delall("COMM")
        if val:
            tags.add(COMM(encoding=3, lang="eng", desc="", text=[val]))
    m.save()
