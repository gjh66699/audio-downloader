# MCP 配置适配说明

同一个 MCP server，各家 agent 的配置文件位置、根键、字段写法都不一样。
这里给出对照表 + 通用安装脚本，省得一个个手改。

---

## 一、一条命令搞定（推荐）

```bash
python tools/mcp_install.py list        # 看本机装了哪些 agent、配置在哪
python tools/mcp_install.py add \
    --name audio-downloader \
    --command "C:/Users/gjh66/.workbuddy/binaries/python/envs/default/Scripts/python.exe" \
    --args "C:/Users/gjh66/.workbuddy/skills/audio-downloader/scripts/audio_downloader_mcp.py"
```

脚本会：

- 自动探测本机存在的 agent（没装的跳过，不猜路径）
- 按各家的格式写入，**只增删自己那一个 key**，不碰别人的 server
- 改前备份成 `<文件名>.bak-<时间戳>`
- 幂等：重复执行不会重复插入

可选参数：

| 参数 | 作用 |
|---|---|
| `--only claude,cursor` | 只配指定的几个 |
| `--skip-existing` | 已存在就跳过（默认是更新） |
| `--env K=V` | 附加环境变量，可重复 |

移除：

```bash
python tools/mcp_install.py remove --name audio-downloader
```

> Codex 用的是 TOML，`remove` 不会自动改它（怕破坏注释和顺序），需要手动删段。

---

## 二、各家格式对照

| Agent | 配置文件 | 格式 | 根键 | stdio 的标志字段 | 额外字段 |
|---|---|---|---|---|---|
| **WorkBuddy** | `~/.workbuddy/mcp.json` | JSON | `mcpServers` | `type: "stdio"` | `env` |
| **Claude Code** | `~/.claude.json`（用户级）<br>项目级 `.mcp.json` | JSON | `mcpServers` | `type: "stdio"` | `env` |
| **Cursor** | `~/.cursor/mcp.json` | JSON | `mcpServers` | **不写 type** | — |
| **Windsurf** | `~/.codeium/windsurf/mcp_config.json` | JSON | `mcpServers` | 不写 | — |
| **Gemini CLI** | `~/.gemini/settings.json` | JSON | `mcpServers` | 不写 | `trust: true` |
| **CommandCode** | `~/.commandcode/mcp.json` | JSON | `mcpServers` | **`transport: "stdio"`** | `enabled: true` |
| **GitHub Copilot CLI** | `~/.copilot/mcp-config.json` | JSON | `mcpServers` | **`type: "local"`** | `tools: ["*"]` |
| **Factory Droid** | `~/.factory/mcp.json` | JSON | `mcpServers` | `type: "stdio"` | — |
| **Codex CLI** | `~/.codex/config.toml` | **TOML** | `[mcp_servers.<name>]` | 无（段名即类型） | `env` 单独子段 |
| **VS Code / Copilot Chat** | 项目内 `.vscode/mcp.json` | JSON | **`servers`** | `type: "stdio"` | — |
| **Cline / Roo Code** | 扩展 GUI 里填 | — | — | — | 只能手动 |

### 三个最容易踩的差异

1. **根键**：主流是 `mcpServers`，但 VS Code 用 `servers`，Codex 是 TOML 段。
2. **stdio 怎么写**：`type:"stdio"` / `transport:"stdio"` / `type:"local"` / 干脆不写。
   写错了 agent 会当成"未配置"或报格式错。
3. **TOML 的段位置**：`[mcp_servers.xxx]` 之后的键都属于这个段，
   再往下的 `[别的段]` 才会结束它。插错位置会把别的配置吞进去。

---

## 三、手动配置示例

以 `audio-downloader` 为例（换成你自己的 server 名和路径即可）。

> 路径统一用**正斜杠**（`C:/Users/...`），JSON 里不用转义，TOML 里也安全。
> 用反斜杠的话 JSON 必须写成 `C:\\Users\\...`，少一个斜杠就解析失败。

### 标准 JSON 型（WorkBuddy / Claude / Factory）

```json
"audio-downloader": {
  "type": "stdio",
  "command": "C:/Users/gjh66/.workbuddy/binaries/python/envs/default/Scripts/python.exe",
  "args": ["C:/Users/gjh66/.workbuddy/skills/audio-downloader/scripts/audio_downloader_mcp.py"],
  "env": {}
}
```

### Cursor（不写 type）

```json
"audio-downloader": {
  "command": "C:/Users/gjh66/.workbuddy/binaries/python/envs/default/Scripts/python.exe",
  "args": ["C:/Users/gjh66/.workbuddy/skills/audio-downloader/scripts/audio_downloader_mcp.py"]
}
```

### CommandCode（`transport` + `enabled`）

```json
"audio-downloader": {
  "transport": "stdio",
  "enabled": true,
  "command": "C:/Users/gjh66/.workbuddy/binaries/python/envs/default/Scripts/python.exe",
  "args": ["C:/Users/gjh66/.workbuddy/skills/audio-downloader/scripts/audio_downloader_mcp.py"]
}
```

### GitHub Copilot CLI（`type: "local"` + `tools`）

```json
"audio-downloader": {
  "type": "local",
  "command": "C:/Users/gjh66/.workbuddy/binaries/python/envs/default/Scripts/python.exe",
  "args": ["C:/Users/gjh66/.workbuddy/skills/audio-downloader/scripts/audio_downloader_mcp.py"],
  "tools": ["*"]
}
```

### Codex CLI（TOML，追加到 `config.toml` 末尾）

```toml
[mcp_servers.audio-downloader]
command = "C:/Users/gjh66/.workbuddy/binaries/python/envs/default/Scripts/python.exe"
args = ["C:/Users/gjh66/.workbuddy/skills/audio-downloader/scripts/audio_downloader_mcp.py"]
```

要带环境变量时，**必须紧挨着**写成独立子段：

```toml
[mcp_servers.audio-downloader.env]
SOME_KEY = "value"
```

### VS Code（项目级 `.vscode/mcp.json`）

注意根键是 `servers`：

```json
{
  "servers": {
    "audio-downloader": {
      "type": "stdio",
      "command": "C:/Users/gjh66/.workbuddy/binaries/python/envs/default/Scripts/python.exe",
      "args": ["C:/Users/gjh66/.workbuddy/skills/audio-downloader/scripts/audio_downloader_mcp.py"]
    }
  }
}
```

### Cline / Roo Code

在扩展设置面板 → MCP Servers → 新增，填 command 和 args。
它的配置文件藏在 VS Code 扩展的全局存储里（`globalStorage`），不适合脚本改。

---

## 四、配完之后的检查清单

1. **重启 agent** —— 几乎所有 agent 只在启动时读配置，改完必须重开。
2. **路径是绝对路径** —— 相对路径在 agent 的工作目录下解析，八成找不到文件。
3. **命令本身能跑** —— 先用终端直接执行一遍，确认不报错：
   ```bash
   "C:/Users/gjh66/.workbuddy/binaries/python/envs/default/Scripts/python.exe" \
     "C:/Users/gjh66/.workbuddy/skills/audio-downloader/scripts/audio_downloader_mcp.py"
   ```
   stdio server 正常的表现是"卡住不输出"（在等 JSON-RPC 输入），按 Ctrl+C 退出。
4. **JSON 里不能有注释** —— 有些 agent 容忍，但不保证。
5. **验证**：问 agent「你有哪些工具」或直接让它调一个只读工具。

---

## 五、给别的 MCP server 用

这套方法跟具体 server 无关，换 `--name` / `--command` / `--args` 就行：

```bash
python tools/mcp_install.py add \
    --name my-server \
    --command "node" \
    --args "D:/code/my-mcp/index.js" \
    --env API_KEY=xxx
```

HTTP 类型（`url` 而不是 `command`）目前脚本没做，因为各家写法差异更大
（`type:"http"` / `type:"sse"` / `transport:"http"`），需要的话再扩展 `PROFILES` 表。
