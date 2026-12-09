# -*- coding: utf-8 -*-
"""通用 MCP 安装器 —— 一条命令给本机所有 agent 配同一个 MCP server

各家的 MCP 配置格式并不一致，这里用「适配器表」统一处理：

  · 根键不同      mcpServers / servers / mcp_servers
  · 文件格式不同  JSON / TOML
  · stdio 写法不同  type:"stdio" / transport:"stdio" / type:"local" / 不写 type
  · 附加字段不同  enabled / tools:["*"] / trust

用法：
    # 看本机装了哪些 agent，各自配置文件在哪
    python mcp_install.py list

    # 给所有探测到的 agent 安装（已存在则更新）
    python mcp_install.py add --name audio-downloader ^
        --command "C:/Users/gjh66/.workbuddy/binaries/python/envs/default/Scripts/python.exe" ^
        --args "C:/Users/gjh66/.workbuddy/skills/audio-downloader/scripts/audio_downloader_mcp.py"

    # 只装某几个；已存在的跳过
    python mcp_install.py add ... --only claude,cursor --skip-existing

设计原则：
    · 只改自己那一个 key，不碰别人的 server
    · 改前备份 <文件>.bak-<时间戳>
    · 幂等：重复执行不会重复插入
    · 找不到的 agent 直接跳过，不猜路径
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

HOME = Path.home()

# ============================================================
# 适配器表：本机 agent 的 MCP 配置位置与格式
# ============================================================
# 字段说明：
#   path      配置文件路径
#   fmt       json / toml
#   root      JSON 的根键（TOML 用 mcp_servers 段）
#   stdio     写 stdio server 时的字段模板；{command}/{args} 会被替换
#   note      给用户看的备注
PROFILES = [
    {
        "id": "workbuddy",
        "label": "WorkBuddy",
        "path": HOME / ".workbuddy" / "mcp.json",
        "fmt": "json",
        "root": "mcpServers",
        "stdio": {"type": "stdio", "command": "{command}", "args": "{args}", "env": {}},
    },
    {
        "id": "claude",
        "label": "Claude Code",
        "path": HOME / ".claude.json",
        "fmt": "json",
        "root": "mcpServers",
        "stdio": {"type": "stdio", "command": "{command}", "args": "{args}", "env": {}},
    },
    {
        "id": "cursor",
        "label": "Cursor",
        "path": HOME / ".cursor" / "mcp.json",
        "fmt": "json",
        "root": "mcpServers",
        # Cursor 老格式不写 type，只给 command/args；写了 type 也不报错，但保守起见不写
        "stdio": {"command": "{command}", "args": "{args}"},
    },
    {
        "id": "windsurf",
        "label": "Windsurf",
        "path": HOME / ".codeium" / "windsurf" / "mcp_config.json",
        "fmt": "json",
        "root": "mcpServers",
        "stdio": {"command": "{command}", "args": "{args}"},
    },
    {
        "id": "gemini",
        "label": "Gemini CLI",
        "path": HOME / ".gemini" / "settings.json",
        "fmt": "json",
        "root": "mcpServers",
        "stdio": {"command": "{command}", "args": "{args}", "trust": True},
    },
    {
        "id": "commandcode",
        "label": "CommandCode",
        "path": HOME / ".commandcode" / "mcp.json",
        "fmt": "json",
        "root": "mcpServers",
        # 这家用 transport 而不是 type，还要 enabled
        "stdio": {"transport": "stdio", "enabled": True,
                  "command": "{command}", "args": "{args}"},
    },
    {
        "id": "copilot",
        "label": "GitHub Copilot (CLI)",
        "path": HOME / ".copilot" / "mcp-config.json",
        "fmt": "json",
        "root": "mcpServers",
        # 这家把 stdio 叫 "local"，还要求 tools
        "stdio": {"type": "local", "command": "{command}", "args": "{args}",
                  "tools": ["*"]},
    },
    {
        "id": "factory",
        "label": "Factory Droid",
        "path": HOME / ".factory" / "mcp.json",
        "fmt": "json",
        "root": "mcpServers",
        "stdio": {"type": "stdio", "command": "{command}", "args": "{args}"},
    },
    {
        "id": "codex",
        "label": "Codex CLI",
        "path": HOME / ".codex" / "config.toml",
        "fmt": "toml",
        "root": "mcp_servers",       # TOML: [mcp_servers.<name>]
        "stdio": None,               # TOML 单独拼，不走 JSON 模板
    },
    {
        "id": "vscode",
        "label": "VS Code (项目级)",
        "path": None,                # 项目级，需显式指定 --vscode-dir
        "fmt": "json",
        "root": "servers",           # VS Code 用 servers，不是 mcpServers
        "stdio": {"type": "stdio", "command": "{command}", "args": "{args}"},
    },
]


def detect() -> list[dict]:
    """返回本机实际存在的 agent（配置文件在就算存在）"""
    found = []
    for p in PROFILES:
        if p["path"] and Path(p["path"]).is_file():
            found.append(p)
    return found


def backup(path: Path) -> Path | None:
    if not path.is_file():
        return None
    bak = path.with_suffix(path.suffix + f".bak-{time.strftime('%Y%m%d-%H%M%S')}")
    try:
        shutil.copy2(path, bak)
        return bak
    except Exception:
        return None


def load_json(path: Path) -> dict:
    try:
        s = path.read_text(encoding="utf-8")
        d = json.loads(s) if s.strip() else {}
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def build_stdio(profile: dict, command: str, args: list[str], env: dict | None) -> dict:
    """按该 agent 的字段模板拼出 stdio server 条目"""
    tpl = profile.get("stdio") or {}
    out = {}
    for k, v in tpl.items():
        if k == "command":
            out[k] = command
        elif k == "args":
            out[k] = args
        elif k == "env":
            out[k] = env or {}
        else:
            out[k] = v
    return out


def write_json(profile: dict, name: str, entry: dict, skip_existing: bool) -> tuple[str, str]:
    path = Path(profile["path"])
    existed = path.is_file()
    data = load_json(path) if existed else {}
    root = profile["root"]
    servers = data.setdefault(root, {})
    if not isinstance(servers, dict):
        return "fail", f"根键 {root} 不是对象，跳过（怕破坏原配置）"
    if skip_existing and name in servers:
        return "skip", "已存在，按 --skip-existing 跳过"
    was_there = name in servers
    servers[name] = entry
    bak = backup(path) if existed else None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    action = "更新" if was_there else "新增"
    msg = f"{action} {root}.{name}"
    if bak:
        msg += f"（备份 {bak.name}）"
    return "ok", msg


def write_toml(profile: dict, name: str, command: str, args: list[str],
               env: dict | None, skip_existing: bool) -> tuple[str, str]:
    """Codex 用 TOML：追加 [mcp_servers.<name>] 段"""
    path = Path(profile["path"])
    if not path.is_file():
        return "skip", "配置文件不存在"
    text = path.read_text(encoding="utf-8")
    header = f"[mcp_servers.{name}]"
    if header in text:
        if skip_existing:
            return "skip", "已存在，按 --skip-existing 跳过"
        return "skip", f"{header} 已存在，TOML 不自动改写（请手动编辑）"

    def q(s: str) -> str:
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'

    lines = ["", header, f"command = {q(command)}",
             "args = [" + ", ".join(q(a) for a in args) + "]"]
    if env:
        lines.append("")
        lines.append(f"[mcp_servers.{name}.env]")
        for k, v in env.items():
            lines.append(f"{k} = {q(str(v))}")

    bak = backup(path)
    path.write_text(text.rstrip() + "\n" + "\n".join(lines) + "\n", encoding="utf-8")
    msg = f"追加 {header}"
    if bak:
        msg += f"（备份 {bak.name}）"
    return "ok", msg


def cmd_list(_a) -> int:
    print(f"本机探测到 {len(detect())} 个 agent 的 MCP 配置：\n")
    for p in PROFILES:
        path = p["path"]
        if not path:
            print(f"  {p['label']:22} —（{p['id']}，项目级，需手动指定）")
            continue
        if Path(path).is_file():
            root = p["root"]
            fmt = "TOML" if p["fmt"] == "toml" else f"JSON 根键 {root}"
            print(f"  ✓ {p['label']:20} {str(path).replace(str(HOME), '~')}")
            print(f"    {'':20} {fmt}")
        else:
            print(f"  – {p['label']:20} 未安装")
    print("\n用 add 子命令安装：python mcp_install.py add --name X --command ... --args ...")
    return 0


def cmd_add(a) -> int:
    targets = detect()
    if a.only:
        ids = {x.strip().lower() for x in a.only.split(",") if x.strip()}
        targets = [p for p in targets if p["id"] in ids]
        if not targets:
            print(f"  ✗ --only 指定的 {a.only} 里没有可用的 agent")
            return 1
    if not targets:
        print("  ✗ 没探测到任何 agent 配置")
        return 1

    args = a.args if isinstance(a.args, list) else [a.args]
    env = {}
    for kv in (a.env or []):
        if "=" in kv:
            k, _, v = kv.partition("=")
            env[k.strip()] = v.strip()

    print(f"安装 MCP server 「{a.name}」到 {len(targets)} 个 agent：\n")
    ok = skip = fail = 0
    for p in targets:
        if p["fmt"] == "toml":
            state, msg = write_toml(p, a.name, a.command, args, env, a.skip_existing)
        elif p.get("stdio"):
            state, msg = write_json(p, a.name,
                                    build_stdio(p, a.command, args, env),
                                    a.skip_existing)
        else:
            state, msg = "fail", "该 agent 的格式未适配"
        icon = {"ok": "✓", "skip": "–", "fail": "✗"}[state]
        print(f"  {icon} {p['label']:20} {msg}")
        if state == "ok":
            ok += 1
        elif state == "skip":
            skip += 1
        else:
            fail += 1

    print(f"\n完成：成功 {ok}，跳过 {skip}，失败 {fail}")
    if ok:
        print("注意：需要重启对应 agent 才会加载新 server。")
    return 0 if ok else 1


def cmd_remove(a) -> int:
    """从各 agent 移除指定 server（只删自己的 key）"""
    removed = 0
    for p in detect():
        if p["fmt"] != "json" or not p.get("stdio"):
            continue
        path = Path(p["path"])
        data = load_json(path)
        servers = data.get(p["root"])
        if not isinstance(servers, dict) or a.name not in servers:
            continue
        bak = backup(path)
        del servers[a.name]
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"  ✓ {p['label']:20} 已移除" + (f"（备份 {bak.name}）" if bak else ""))
        removed += 1
    print(f"\n共移除 {removed} 处。TOML（Codex）需手动编辑。")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="mcp_install",
                                 description="通用 MCP 安装器：一次配置本机所有 agent")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="列出本机 agent 与配置路径").set_defaults(fn=cmd_list)

    p = sub.add_parser("add", help="安装（或更新）一个 MCP server")
    p.add_argument("--name", required=True, help="server 名，如 audio-downloader")
    p.add_argument("--command", required=True, help="可执行文件绝对路径")
    p.add_argument("--args", nargs="+", default=[], help="参数（可多个）")
    p.add_argument("--env", action="append", help="环境变量 K=V，可重复")
    p.add_argument("--only", help="只装这些 agent（逗号分隔 id）")
    p.add_argument("--skip-existing", action="store_true", help="已存在就跳过")
    p.set_defaults(fn=cmd_add)

    p = sub.add_parser("remove", help="移除一个 MCP server")
    p.add_argument("--name", required=True)
    p.set_defaults(fn=cmd_remove)

    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
