# -*- coding: utf-8 -*-
"""发布包 UPX 瘦身脚本

用法：python upx_pack.py [发布目录]
默认处理 release/音频下载器

做的事：
  1. 对 _internal 下所有 dll/pyd 批量 UPX --best（llvmlite.dll 用 --lzma -9）
  2. 对 imageio_ffmpeg 里的 ffmpeg.exe 做 UPX
  3. 清掉 bgutil/node_modules 里的 source map / .d.ts / .md / .so / .h
  4. 自动跳过会崩的：主 exe（GUARD_CF）、deno.exe（V8 JIT 不兼容）

注意：这些文件 UPX 后**不能重新签名的前提下仍可用**，但杀软误报率会上升。
      每次重新打包（build_exe.bat）后都要再跑一遍这个脚本。
"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UPX = ROOT / "_tools" / "upx" / "upx.exe"
TARGET = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "release" / "音频下载器"

# UPX 会压崩的文件（实测）
SKIP_NAMES = {
    "音频下载器.exe",   # GUARD_CF enabled PE，UPX 明确不支持
    "deno.exe",          # V8 需要可执行内存，UPX 压完 panic（已用 node.exe 替代）
    "node.exe",          # 同上，预先在 tools/ 里压好了，别再动
    "qjs.exe",           # 已经压过了
}


def find_upx() -> Path | None:
    if UPX.exists():
        return UPX
    p = shutil.which("upx")
    return Path(p) if p else None


def upx_one(upx: Path, f: Path, lzma: bool = False) -> tuple[bool, int, int]:
    before = f.stat().st_size
    cmd = [str(upx), "--lzma", "-9"] if lzma else [str(upx), "--best"]
    # 注意 encoding/errors：UPX 在中文 Windows 上输出 GBK，text=True 默认按
    # UTF-8 解码会抛 UnicodeDecodeError，把已经压好的文件误判成失败。
    r = subprocess.run(cmd + [str(f)], capture_output=True, timeout=900,
                       encoding="utf-8", errors="replace")
    after = f.stat().st_size
    return r.returncode == 0, before, after


def main() -> int:
    upx = find_upx()
    if not upx:
        print("找不到 upx.exe，请放到 _tools/upx/upx.exe 或加进 PATH")
        return 1
    if not TARGET.is_dir():
        print(f"找不到目录 {TARGET}")
        return 1

    total_before = sum(p.stat().st_size for p in TARGET.rglob("*") if p.is_file())
    print(f"目标：{TARGET}")
    print(f"起始：{total_before / 1024 / 1024:.0f} MB\n")

    # --- 1) _internal 里的 dll / pyd ---
    internal = TARGET / "_internal"
    targets = [p for p in internal.rglob("*")
               if p.suffix.lower() in (".dll", ".pyd") and p.name not in SKIP_NAMES]
    print(f"[1/3] 压缩 _internal 二进制 {len(targets)} 个 ...")
    ok = fail = 0
    for p in targets:
        lzma = p.name == "llvmlite.dll"
        done, b, a = upx_one(upx, p, lzma)
        if done:
            ok += 1
            if b > 3 * 1024 * 1024:
                print(f"      {p.name:45} {b/1048576:6.1f} → {a/1048576:5.1f} MB")
        else:
            fail += 1
    print(f"      成功 {ok}，跳过/失败 {fail}\n")

    # --- 2) ffmpeg ---
    ff = list(internal.rglob("ffmpeg*.exe"))
    if ff:
        print(f"[2/3] 压缩 ffmpeg {len(ff)} 个 ...")
        for p in ff:
            done, b, a = upx_one(upx, p)
            print(f"      {'✅' if done else '❌'} {p.name} {b/1048576:.1f} → {a/1048576:.1f} MB")
        print()

    # --- 3) bgutil 冗余文件 ---
    bg = TARGET / "tools" / "bgutil-ytdlp-pot-provider"
    if bg.is_dir():
        print("[3/3] 清理 bgutil 冗余文件 ...")
        pats = ["*.map", "*.d.ts", "*.md", "*.so", "*.h"]
        n = sz = 0
        for pat in pats:
            for f in bg.rglob(pat):
                if f.is_file():
                    sz += f.stat().st_size
                    f.unlink()
                    n += 1
        print(f"      删除 {n} 个文件，省 {sz/1048576:.1f} MB\n")

    after = sum(p.stat().st_size for p in TARGET.rglob("*") if p.is_file())
    print(f"完成：{total_before/1048576:.0f} MB → {after/1048576:.0f} MB"
          f"（-{(total_before-after)/1048576:.0f} MB，压缩率 {after/total_before*100:.0f}%）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
