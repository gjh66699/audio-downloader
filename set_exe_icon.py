# -*- coding: utf-8 -*-
"""把 app.ico 写进已打包 exe 的 PE 资源（免重新打包）

为什么需要这个脚本：
  PyInstaller 只在打包那一刻把图标塞进 exe，之后换图标要么重打 4 分钟，
  要么直接改资源段。

坑（实测）：
  BeginUpdateResource/EndUpdateResource 会把文件**截断到 PE 映像末尾**，
  把 PyInstaller 追加在后面的 24.5MB 归档一并吃掉（25.9MB → 367KB）。
  所以流程必须是：改资源 → 再把原归档按字节补回去。

  PyInstaller 的引导程序是从文件**末尾**倒着找 cookie 定位归档的，
  所以只要归档还在文件尾部、相对 EOF 的位置不变，补回去就还能跑。

用法：
  python set_exe_icon.py                     # 改 release/音频下载器/音频下载器.exe
  python set_exe_icon.py 某.exe app.ico      # 指定目标
"""
import ctypes
import os
import shutil
import struct
import sys
import tempfile
from ctypes import c_void_p, c_wchar_p, wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_EXE = ROOT / "release" / "音频下载器" / "音频下载器.exe"
DEFAULT_ICO = ROOT / "app.ico"

RT_ICON, RT_GROUP_ICON = 3, 14
LANG_NEUTRAL = 0

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.BeginUpdateResourceW.restype = wintypes.HANDLE
k32.BeginUpdateResourceW.argtypes = [c_wchar_p, wintypes.BOOL]
k32.UpdateResourceW.argtypes = [wintypes.HANDLE, c_void_p, c_void_p,
                                wintypes.WORD, c_void_p, wintypes.DWORD]
k32.EndUpdateResourceW.argtypes = [wintypes.HANDLE, wintypes.BOOL]
ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMODULE,
                              c_void_p, c_void_p, c_void_p)
k32.LoadLibraryExW.restype = wintypes.HMODULE
k32.LoadLibraryExW.argtypes = [c_wchar_p, c_void_p, wintypes.DWORD]
k32.EnumResourceNamesW.argtypes = [wintypes.HMODULE, c_void_p, ENUMPROC, c_void_p]
k32.FreeLibrary.argtypes = [c_void_p]


def parse_ico(ico: Path):
    """ICO → [(w, h, colors, planes, bits, size, data), ...]"""
    raw = ico.read_bytes()
    reserved, typ, count = struct.unpack_from("<HHH", raw, 0)
    assert reserved == 0 and typ == 1, "不是合法 ICO"
    out = []
    for i in range(count):
        off = 6 + i * 16
        w, h, colors, _, planes, bits, size, offset = struct.unpack_from(
            "<BBBBHHII", raw, off)
        out.append((w or 256, h or 256, colors, planes, bits, size,
                    raw[offset:offset + size]))
    return out


def pe_image_end(data: bytes) -> int:
    """PE 映像（含节表所有节）在文件中的结束偏移 —— 之后就是追加数据"""
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    nsec = struct.unpack_from("<H", data, pe_off + 6)[0]
    opt_size = struct.unpack_from("<H", data, pe_off + 20)[0]
    sec_tab = pe_off + 24 + opt_size
    end = 0
    for i in range(nsec):
        o = sec_tab + i * 40
        raw_size, raw_ptr = struct.unpack_from("<II", data, o + 16)
        end = max(end, raw_ptr + raw_size)
    return end


def enum_icon_ids(exe: Path):
    h = k32.LoadLibraryExW(str(exe), None, 0x2)   # LOAD_LIBRARY_AS_DATAFILE
    found = {}

    def cb(mod, typ, name, lp):
        found.setdefault(typ if isinstance(typ, int) else -1, []).append(
            name if isinstance(name, int) else -1)
        return True

    fn = ENUMPROC(cb)
    for t in (RT_ICON, RT_GROUP_ICON):
        k32.EnumResourceNamesW(h, c_void_p(t), fn, None)
    k32.FreeLibrary(ctypes.cast(h, c_void_p))
    return found


def write_resources(exe: Path, images) -> None:
    """在 exe 上原地重写图标资源（会破坏 overlay，调用方负责补回）"""
    old = enum_icon_ids(exe)
    n_old_icon = len(old.get(RT_ICON, []))
    n_old_group = len(old.get(RT_GROUP_ICON, []))
    print(f"  旧资源：RT_ICON {n_old_icon} 个 / RT_GROUP_ICON {n_old_group} 个")

    upd = k32.BeginUpdateResourceW(str(exe), False)
    if not upd:
        raise OSError(f"BeginUpdateResource 失败 err={ctypes.get_last_error()}")
    try:
        for i in range(1, n_old_icon + 1):
            k32.UpdateResourceW(upd, c_void_p(RT_ICON), c_void_p(i),
                                LANG_NEUTRAL, None, 0)
        for i in range(1, n_old_group + 1):
            k32.UpdateResourceW(upd, c_void_p(RT_GROUP_ICON), c_void_p(i),
                                LANG_NEUTRAL, None, 0)

        for idx, (w, h, colors, planes, bits, size, data) in enumerate(images, 1):
            buf = ctypes.create_string_buffer(data, len(data))
            if not k32.UpdateResourceW(upd, c_void_p(RT_ICON), c_void_p(idx),
                                       LANG_NEUTRAL, buf, len(data)):
                raise OSError(f"写 RT_ICON {idx} 失败 err={ctypes.get_last_error()}")

        grp = struct.pack("<HHH", 0, 1, len(images))
        for idx, (w, h, colors, planes, bits, size, _) in enumerate(images, 1):
            grp += struct.pack("<BBBBHHIH", w % 256, h % 256, colors, 0,
                               planes or 1, bits or 32, size, idx)
        gbuf = ctypes.create_string_buffer(grp, len(grp))
        if not k32.UpdateResourceW(upd, c_void_p(RT_GROUP_ICON), c_void_p(1),
                                   LANG_NEUTRAL, gbuf, len(grp)):
            raise OSError(f"写 RT_GROUP_ICON 失败 err={ctypes.get_last_error()}")

        if not k32.EndUpdateResourceW(upd, False):
            raise OSError(f"EndUpdateResource 失败 err={ctypes.get_last_error()}")
    except Exception:
        k32.EndUpdateResourceW(upd, True)
        raise


def patch(exe: Path, ico: Path) -> None:
    images = parse_ico(ico)
    print(f"  新图标：{len(images)} 个尺寸 "
          f"({', '.join(str(i[0]) for i in images)})")

    original = exe.read_bytes()
    overlay = original[pe_image_end(original):]
    print(f"  原归档：{len(overlay)/1048576:.1f} MB（改完要补回去）")

    # 在临时副本上改，成功后再覆盖原文件（避免改一半留下坏 exe）
    tmp = Path(tempfile.mkdtemp()) / exe.name
    shutil.copy2(exe, tmp)
    write_resources(tmp, images)

    # 把 PyInstaller 归档补回文件尾
    with open(tmp, "ab") as f:
        f.write(overlay)
    new_size = tmp.stat().st_size
    print(f"  写回后大小：{new_size/1048576:.1f} MB")

    shutil.move(str(tmp), str(exe))
    shutil.rmtree(tmp.parent, ignore_errors=True)


def main() -> int:
    exe = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_EXE
    ico = Path(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_ICO
    if not exe.is_file() or not ico.is_file():
        print(f"找不到文件：{exe} / {ico}")
        return 1
    print(f"目标：{exe}")
    patch(exe, ico)
    print("完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
