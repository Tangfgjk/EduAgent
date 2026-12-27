"""Export a standalone lightweight (<50 KB) plugin repository for Codex and WorkBuddy.

Without --mcp-url, exports a preview distribution (pure skills + configuration templates)
suitable for pushing to a dedicated lightweight GitHub repository.
With --mcp-url https://..., binds the remote Streamable HTTP MCP endpoint into the Codex
plugin manifest and WorkBuddy connector config for production/store submission.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
from urllib.parse import urlsplit
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from integrations.build_skills import PLUGIN, packages

ROOT = Path(__file__).resolve().parent
DEFAULT_OUT = ROOT.parent / "artifacts"


def _validate_mcp_url(url: str) -> str:
    parsed = urlsplit(url.strip())
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or not parsed.path
        or parsed.path == "/"
    ):
        raise ValueError("正式 MCP 地址必须是带路径的公网 HTTPS URL，例如 https://learn.example.org/mcp")
    return url.strip().rstrip("/")


def _privacy_markdown(mcp_url: str | None) -> str:
    endpoint = mcp_url or "管理员自行部署的桂子问津 HTTPS 服务（纯技能体验模式不连接任何外部服务）"
    return f"""# 桂子问津（Wenjin）插件隐私与数据说明

## 1. 数据用途与最小权限原则
- **纯技能模式**：仅在当前宿主客户端对话中运行，不向桂子问津服务器发送任何数据；对话数据遵循用户所选宿主平台（Codex / WorkBuddy）的隐私条款。
- **远程 MCP 模式**（服务地址：`{endpoint}`）：仅在用户通过浏览器显式完成 OAuth 授权后，访问该账号授权范围内的学习项目元数据、学习目标、学习自述、错题摘要与 BKT/核查统计，用于延续个性化学习。

## 2. 我们不收集与不做的事
- 不收集宿主客户端密码、API 密钥或无关本地文件。
- 不将聊天记录、模型自评或自述笔记自动写入正式成绩或独立掌握训练集；所有写入操作均需用户在对话中明确确认。
- 本插件面向 13 岁及以上一般学习者（如中学生、高校学生及自学者），不针对 13 岁以下儿童进行独立数据收集。

## 3. 数据留存与自助撤销/删除
- 服务端仅持久化加密后的会话映射与哈希后的 OAuth 令牌（默认最长有效 8 小时）。
- 用户可随时访问桂子问津 `/connections` 页面一键撤销单个或全部外部客户端授权，撤销后原有令牌立即失效。
- 如需删除学习项目或注销账号数据，可直接在桂子问津 Web 端操作或联系管理员处理。
"""


def _readme_markdown(version: str, plugin_name: str, mcp_url: str | None) -> str:
    mcp_display = mcp_url or "https://YOUR-WENJIN-HOST/mcp"
    mode_note = (
        f"当前发行包已绑定远程 MCP 地址 `{mcp_url}`，安装后可直接在客户端登录桂子问津账号同步学习进度。"
        if mcp_url
        else "当前发行包为轻量体验源（不含内置公网后端）；直接安装即可体验津津陪学、我教 AI 与接续卡，部署桂子问津服务后可按下方模板接入远程 MCP。"
    )
    return f"""# 桂子问津（Wenjin）轻量插件发行仓 · v{version}

无需克隆完整的桂子问津主仓库，也无需在本地安装 Python、Node.js 或数据库。通过本轻量仓库（<50 KB）即可在 **OpenAI Codex** 或 **腾讯 WorkBuddy** 中快速安装「津津」学习伙伴。

> {mode_note}

## 一、在 Codex 中安装

### 方式 1：从本轻量 GitHub 仓库添加插件源（推荐）
```bash
codex plugin marketplace add <owner>/<repo>
codex plugin add {plugin_name}@wenjin-hub
```
重启 Codex 桌面端后，也可在「Plugins → 桂子问津」中搜索安装。

### 方式 2：仅接入远程 MCP（不装插件壳）
```bash
codex mcp add wenjin --url {mcp_display}
codex mcp login wenjin --oauth-client-registration dcr --scopes wenjin.read,wenjin.write
```

## 二、在 WorkBuddy 中安装

### 1. 安装津津 Skill（二选一，零命令行）
- **GitHub 导入**：打开 WorkBuddy → `专家·技能·连接器` → `技能` → `添加技能` → 选择从 GitHub 导入，指向本仓库下的 `workbuddy/jinjin`。
- **ZIP 导入**：将 `workbuddy/jinjin` 目录压缩为 ZIP（确保一级目录直接包含 `SKILL.md`）后点击「上传技能」。

### 2. 接入桂子问津远程 MCP 连接器（同步项目、错题与 BKT 诊断）
打开 WorkBuddy → `连接器` → `自定义连接器`，参考 `workbuddy/connector-oauth.template.json` 填入你们的 HTTPS MCP 地址 `{mcp_display}` 并完成 OAuth 登录授权。

## 三、马上试一句自然语言
安装完成后，新开对话直接发送（无需提及 MCP 或工具名）：
> 我想系统学习二元一次方程组，先帮我看看有没有已有进度或制定一个学习计划。

## 四、隐私与授权管理
详见 [PRIVACY.md](PRIVACY.md)。连接远程服务后，可随时打开 `/connections` 页面查看并撤销外部客户端授权。
"""


def build_files(mcp_url: str | None = None) -> tuple[str, dict[str, bytes]]:
    validated_url = _validate_mcp_url(mcp_url) if mcp_url else None
    version, skill_pkgs = packages()
    base_manifest = json.loads((PLUGIN / ".codex-plugin/plugin.json").read_text("utf-8"))
    plugin_name = "wenjin" if validated_url else "wenjin-preview"

    manifest = {
        **base_manifest,
        "name": plugin_name,
        "version": version,
    }
    if validated_url:
        manifest["mcpServers"] = "./mcp.json"
        manifest["description"] = (
            "桂子问津学习伙伴：围绕学习目标进行苏格拉底陪学、我教 AI、错题回顾与独立核查，通过 OAuth 远程 MCP 持续同步个人学习项目与知识追踪。"
        )
        manifest["interface"] = {
            **manifest["interface"],
            "displayName": "桂子问津 · 津津",
        }

    marketplace = {
        "name": "wenjin-hub",
        "interface": {"displayName": "桂子问津 · 插件源"},
        "plugins": [
            {
                "name": plugin_name,
                "source": {"source": "local", "path": f"./plugins/{plugin_name}"},
                "policy": {
                    "installation": "AVAILABLE",
                    "authentication": "ON_INSTALL",
                },
                "category": "Education",
            }
        ],
    }

    placeholder_url = validated_url or "https://YOUR-WENJIN-HOST/mcp"
    mcp_json = {
        "$schema": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
        "mcpServers": {
            "wenjin": {
                "type": "streamable-http",
                "url": placeholder_url,
                "extensions": {
                    "com.openai": {
                        "auth": {
                            "type": "oauth",
                            "scopes": ["wenjin.read", "wenjin.write"],
                        }
                    }
                },
            }
        },
    }
    wb_connector = {
        "auth_type": "mcp_oauth",
        "data": {
            "mcp_oauth": {
                "server_url": placeholder_url,
                "scopes": "wenjin.read wenjin.write",
            }
        },
    }
    codex_toml = (
        "# Copy into ~/.codex/config.toml to connect Wenjin remote MCP directly.\n"
        "[mcp_servers.wenjin]\n"
        f'url = "{placeholder_url}"\n'
    )

    prefix = f"plugins/{plugin_name}"
    files: dict[str, bytes] = {
        "README.md": _readme_markdown(version, plugin_name, validated_url).encode("utf-8"),
        "PRIVACY.md": _privacy_markdown(validated_url).encode("utf-8"),
        ".agents/plugins/marketplace.json": (
            json.dumps(marketplace, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8"),
        f"{prefix}/.codex-plugin/plugin.json": (
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8"),
        f"{prefix}/assets/wenjin.png": (PLUGIN / "assets/wenjin.png").read_bytes(),
        f"{prefix}/skills/jinjin/SKILL.md": skill_pkgs["codex"]["SKILL.md"].encode("utf-8"),
        f"{prefix}/skills/jinjin/agents/openai.yaml": skill_pkgs["codex"][
            "agents/openai.yaml"
        ].encode("utf-8"),
        "workbuddy/jinjin/SKILL.md": skill_pkgs["workbuddy"]["SKILL.md"].encode("utf-8"),
        "workbuddy/connector-oauth.template.json": (
            json.dumps(wb_connector, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8"),
        "mcp/codex-remote.template.toml": codex_toml.encode("utf-8"),
        "mcp/mcp-server.template.json": (
            json.dumps(mcp_json, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8"),
    }
    if validated_url:
        files[f"{prefix}/mcp.json"] = files["mcp/mcp-server.template.json"]
    return version, files


def export(output_dir: Path = DEFAULT_OUT, *, mcp_url: str | None = None) -> tuple[Path, Path]:
    version, files = build_files(mcp_url=mcp_url)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    repo_dir = output_dir / "wenjin-plugin-repo"
    if repo_dir.exists():
        shutil.rmtree(repo_dir)
    for rel, content in files.items():
        target = repo_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    suffix = "prod" if mcp_url else "preview"
    archive = output_dir / f"wenjin-plugin-repo-{version}-{suffix}.zip"
    with ZipFile(archive, "w") as zf:
        for rel, content in sorted(files.items()):
            zf.writestr(ZipInfo(rel), content, compress_type=ZIP_DEFLATED)
    with ZipFile(archive) as zf:
        if zf.testzip() is not None or set(zf.namelist()) != set(files):
            raise ValueError("Exported plugin repository archive failed integrity check")
    return repo_dir, archive


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--mcp-url", help="Public HTTPS Streamable HTTP MCP URL for production export")
    args = parser.parse_args()
    repo_dir, archive = export(args.output, mcp_url=args.mcp_url)
    total_bytes = sum(p.stat().st_size for p in repo_dir.rglob("*") if p.is_file())
    print(f"repo: {repo_dir} ({total_bytes} bytes)")
    print(f"zip:  {archive} ({archive.stat().st_size} bytes)")
