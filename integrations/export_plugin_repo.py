"""Export standalone lightweight (<50 KB) plugin distributions and store-ready packages.

Two product editions are generated from the same single-source teaching skill:

1. Lite / Preview edition (default, no --mcp-url):
   Pure-skill distribution for Codex and WorkBuddy plus remote MCP configuration
   templates, suitable for publishing to a dedicated lightweight GitHub repository.
2. Full / Store-ready production edition (--mcp-url https://...):
   Binds the hosted Streamable HTTP MCP + OAuth endpoint and emits:
   - Standalone lightweight GitHub repository + ZIP (<50 KB)
   - OpenAI Codex / ChatGPT Plugin Directory flat submission ZIP
   - Tencent WorkBuddy Connector flat submission ZIP (connector-meta.json at ZIP root)
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import ipaddress
import json
from pathlib import Path
import re
import shutil
from urllib.parse import urlsplit
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from integrations.build_skills import PLUGIN, packages

ROOT = Path(__file__).resolve().parent
DEFAULT_OUT = ROOT.parent / "artifacts"

OPENAI_PLUGIN_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
OPENAI_MCP_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json"
PLACEHOLDER_HOST = "YOUR-WENJIN-HOST"
PLACEHOLDER_MCP_URL = f"https://{PLACEHOLDER_HOST}/mcp"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@dataclass(frozen=True)
class PublisherMetadata:
    """Publisher identity and compliance URLs for store submission manifests."""

    author_name: str = "桂子问津"
    developer_name: str = "桂子问津"
    support_email: str | None = None
    website_url: str | None = None
    support_url: str | None = None
    privacy_policy_url: str | None = None
    terms_of_service_url: str | None = None


@dataclass(frozen=True)
class ExportResult:
    """Artifacts and advisory warnings returned by export_all()."""

    version: str
    mode: str
    repo_dir: Path
    repo_zip: Path
    openai_plugin_zip: Path | None = None
    workbuddy_connector_zip: Path | None = None
    warnings: list[str] = field(default_factory=list)


def _is_ip_literal(hostname: str) -> bool:
    try:
        ipaddress.ip_address(hostname.strip("[]"))
        return True
    except ValueError:
        return False


def _validate_https_url(
    url: str,
    *,
    label: str,
    require_path: bool = False,
    max_length: int = 1024,
) -> str:
    cleaned = url.strip()
    if len(cleaned) > max_length:
        raise ValueError(f"{label} 长度不能超过 {max_length} 个字符")
    parsed = urlsplit(cleaned)
    hostname = (parsed.hostname or "").lower()
    if (
        parsed.scheme != "https"
        or not hostname
        or hostname in LOCAL_HOSTS
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise ValueError(f"{label} 必须是公网 HTTPS 地址且不含本地回环、凭证或锚点：{url}")
    if require_path and (parsed.query or not parsed.path or parsed.path == "/"):
        raise ValueError(
            f"{label} 必须是带路径的公网 HTTPS URL，例如 https://learn.example.org/mcp"
        )
    return cleaned.rstrip("/") if require_path else cleaned


def _validate_mcp_url(url: str) -> str:
    return _validate_https_url(url, label="正式 MCP 地址", require_path=True)


def _openai_oauth(url: str) -> dict:
    # mcp_http publishes OAuth discovery and all endpoints at the issuer root.
    origin = "https://" + urlsplit(url).netloc
    return {
        "type": "oauth",
        "authorizationUrl": origin + "/oauth/authorize",
        "tokenUrl": origin + "/oauth/token",
        "registrationUrl": origin + "/oauth/register",
        "client": {"mode": "dcr"},
        "resource": url,
        "baseScopes": ["wenjin.read", "wenjin.write"],
    }


def _resolve_publisher_metadata(
    mcp_url: str | None,
    metadata: PublisherMetadata | None,
    *,
    site_url: str | None = None,
) -> tuple[PublisherMetadata, list[str]]:
    meta = metadata or PublisherMetadata()
    warnings: list[str] = []

    author_name = meta.author_name.strip()
    developer_name = meta.developer_name.strip()
    if not author_name:
        raise ValueError("author_name 不能为空")
    if not developer_name or len(developer_name) > 80:
        raise ValueError("developer_name 必须为 1-80 个字符（符合 OpenAI 插件目录限制）")

    support_email = meta.support_email.strip() if meta.support_email else None
    if support_email and not EMAIL_RE.fullmatch(support_email):
        raise ValueError(f"support_email 格式无效：{support_email}")

    origin: str | None = None
    if site_url:
        validated_site = _validate_https_url(site_url, label="站点地址")
        origin = validated_site.rstrip("/")
    elif mcp_url:
        parsed = urlsplit(mcp_url)
        host = parsed.netloc
        origin = f"https://{host}"
        if parsed.hostname and _is_ip_literal(parsed.hostname):
            warnings.append(
                "MCP 地址当前使用公网 IP；技术上可配合 IP HTTPS 证书联调，但提交 OpenAI / WorkBuddy 官方商店前建议切换为已备案/已验证的 HTTPS 域名。"
            )

    def _pick_url(explicit: str | None, suffix: str, label: str) -> str | None:
        raw = explicit or (f"{origin}{suffix}" if origin else None)
        if raw is None:
            return None
        return _validate_https_url(raw, label=label)

    resolved = PublisherMetadata(
        author_name=author_name,
        developer_name=developer_name,
        support_email=support_email,
        website_url=_pick_url(meta.website_url, "", "websiteURL"),
        support_url=_pick_url(meta.support_url, "/support", "supportURL"),
        privacy_policy_url=_pick_url(meta.privacy_policy_url, "/privacy", "privacyPolicyURL"),
        terms_of_service_url=_pick_url(meta.terms_of_service_url, "/terms", "termsOfServiceURL"),
    )
    return resolved, warnings


def _privacy_markdown(mcp_url: str | None, meta: PublisherMetadata) -> str:
    endpoint = mcp_url or "管理员自行部署的桂子问津 HTTPS 服务（津津轻量版不连接任何外部服务）"
    contact = meta.support_email or meta.support_url or "对应桂子问津部署管理员"
    return f"""# 桂子问津（Wenjin）插件隐私与数据说明

## 1. 数据用途与最小权限原则
- **津津轻量版（纯技能模式）**：仅在当前宿主客户端对话中运行，不向桂子问津服务器发送任何数据；对话数据遵循用户所选宿主平台（Codex / WorkBuddy）的隐私条款。
- **桂子问津完整版（远程 MCP 模式）**（服务地址：`{endpoint}`）：仅在用户通过浏览器显式完成 OAuth 授权后，访问该账号授权范围内的学习项目元数据、学习目标、学习画像、教学接续点、错题摘要与 BKT/核查统计，用于延续个性化学习。

## 2. 我们不收集与不做的事
- **不自动回收宿主聊天原文**：你在 Codex / WorkBuddy 对话窗口中的逐轮闲聊与讲解不会自动发送给桂子问津服务器；服务端仅保存经你确认调用写入工具的学习记录与网页端正式核查作答。
- 不收集宿主客户端密码、API 密钥或无关本地文件。
- 不将聊天记录、模型自评、教学接续点或自述笔记自动写入正式成绩或独立掌握训练集；所有写入操作均需用户在对话中明确确认。
- 本插件面向 **13 岁及以上一般学习者**（如中学生、高校学生及自学者），不以 13 岁以下儿童作为目标受众，也不针对 13 岁以下儿童进行独立数据收集。

## 3. 匿名统计、数据留存与自助撤销/删除
- 服务端仅持久化加密后的会话映射、哈希后的 OAuth 令牌（默认最长有效 8 小时），以及**不含任何对话/题干/参数正文的匿名接口使用统计**（如工具调用次数、耗时、单向哈希后的日活与留存，保留 90 天），用于保障服务稳定与改进教学体验。
- 用户可随时访问桂子问津 `/connections` 页面一键撤销单个或全部外部客户端授权，撤销后原有令牌立即失效。
- 用户可使用配套导出工具随时导出个人学习档案（JSON / Markdown），或直接在桂子问津 Web 端删除学习项目。
- 若后续开展教学科研实验分析，将另行提供明确的匿名化知情同意与可选退出机制。
- 隐私与数据咨询联系：{contact}。
"""


def _terms_markdown(meta: PublisherMetadata) -> str:
    support = meta.support_url or meta.support_email or "项目支持渠道"
    return f"""# 桂子问津（Wenjin）插件服务条款

1. **产品定位**：桂子问津插件（开发者：{meta.developer_name}）提供交互式学习陪伴、知识追踪与进度接续辅助，不构成官方考试成绩、学位认定或专业医疗/法律建议。
2. **宿主模型与费用**：日常对话陪伴、讲解与追问由用户所使用的宿主平台（Codex / WorkBuddy）及其账户额度承担；桂子问津远程服务仅负责学习项目、画像、接续点、错题与独立核查调度。
3. **适用年龄与合理使用**：本插件面向 13 岁及以上学习者。用户不得利用插件接口进行自动化刷题攻击、越权访问他人账号或提交违法违规内容。
4. **授权控制与数据责任**：远程模式下的所有写入操作需用户明确确认。用户可随时通过 `/connections` 撤销授权；如对服务或数据有疑问，请联系 {support}。
"""


def _support_markdown(mcp_url: str | None, meta: PublisherMetadata) -> str:
    connections = (
        f"{urlsplit(mcp_url).scheme}://{urlsplit(mcp_url).netloc}/connections"
        if mcp_url
        else "https://YOUR-WENJIN-HOST/connections"
    )
    contact_lines = []
    if meta.website_url:
        contact_lines.append(f"- 官网：{meta.website_url}")
    if meta.support_url:
        contact_lines.append(f"- 支持页：{meta.support_url}")
    if meta.support_email:
        contact_lines.append(f"- 支持邮箱：{meta.support_email}")
    if not contact_lines:
        contact_lines.append("- 支持渠道：请联系部署桂子问津服务的项目维护者。")
    contacts = "\n".join(contact_lines)
    return f"""# 桂子问津（Wenjin）用户支持与故障排查

## 联系与支持
{contacts}

## 常见问题
1. **无法查看已有学习项目或提示 401**：请重新在客户端触发 OAuth 登录授权，或打开 `{connections}` 检查授权是否已被撤销/过期。
2. **提示存在未完成核查，无法查看错题或修改画像**：为防止泄题并保证独立核查可信度，请先完成或结束当前网页端核查题，再继续更新。
3. **跨设备或跨客户端接续**：确认 Codex 与 WorkBuddy 均已连接同一个桂子问津远程账号（查看返回中的 `space_label` 标识），直接发送自然语言“继续我上次的学习项目”即可。
4. **撤销授权**：访问 `{connections}` 一键撤销单个或全部外部客户端连接。
"""


def _readme_markdown(version: str, plugin_name: str, mcp_url: str | None) -> str:
    mcp_display = mcp_url or PLACEHOLDER_MCP_URL
    mode_note = (
        f"当前发行仓为 **桂子问津完整版（已绑定远程 MCP `{mcp_url}`）**，安装后授权登录即可同步学习项目、画像、跨端接续点、错题与 BKT 诊断。"
        if mcp_url
        else "当前发行仓为 **津津轻量版（纯技能体验源，无需服务器）**；安装后即可体验苏格拉底陪学、我教 AI 与接续卡。部署公网服务后，使用 `--mcp-url` 重新导出即可生成正式上架包。"
    )
    return f"""# 桂子问津（Wenjin）轻量插件发行仓 · v{version}

无需克隆完整的桂子问津主仓库，也无需在本地安装 Python、Node.js 或数据库。通过本轻量仓库（<50 KB）即可在 **OpenAI Codex** 或 **腾讯 WorkBuddy** 中快速安装「津津」学习伙伴。

> {mode_note}

## 版本对比：津津轻量版 vs 桂子问津完整版

| 能力 | 津津轻量版（无需账号） | 桂子问津完整版（远程 MCP + OAuth） |
| --- | --- | --- |
| 苏格拉底陪学 / 我教 AI / 动态练习 | ✅ | ✅ |
| 手动接续卡跨会话学习 | ✅ | ✅ |
| 长期学习画像与自适应路径 | — | ✅ |
| 跨设备 / 跨客户端教学接续点 | — | ✅ |
| 错题回顾、延迟复习与 BKT 诊断 | — | ✅ |
| 受控独立正式核查与网页联动 | — | ✅ |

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

### 1. 安装津津 Skill（轻量版，零命令行）
- **GitHub 导入**：打开 WorkBuddy → `专家·技能·连接器` → `技能` → `添加技能` → 选择从 GitHub 导入，指向本仓库下的 `workbuddy/jinjin`。
- **ZIP 导入**：将 `workbuddy/jinjin` 打包为 ZIP（确保一级目录直接包含 `SKILL.md`）后点击「上传技能」。

### 2. 接入桂子问津完整版连接器（MCP + Skill）
- `workbuddy/connector/` 已按 WorkBuddy 开放平台连接器规范提供完整的 `connector-meta.json`、`mcp.json`、`icon.svg` 与 `skills/jinjin/SKILL.md`（服务端 OAuth，权限范围 `wenjin.read wenjin.write`）。
- 手动配置自定义连接器时，也可参考 `workbuddy/connector-oauth.template.json` 填入 `{mcp_display}`。

## 三、马上试一句自然语言
安装完成后，新开对话直接发送（无需提及 MCP 或工具名）：
> 我想系统学习二元一次方程组，先帮我看看有没有已有进度或制定一个学习计划。

## 四、隐私、条款与支持
- 隐私与数据说明：[PRIVACY.md](PRIVACY.md)
- 服务条款：[TERMS.md](TERMS.md)
- 支持与故障排查：[SUPPORT.md](SUPPORT.md)
"""


def _connector_readme_markdown(version: str, mcp_url: str) -> str:
    return f"""# 桂子问津（Wenjin）WorkBuddy 连接器 · v{version}

连接桂子问津远程学习服务（`{mcp_url}`），在 WorkBuddy 中直接调用 14 个核心学习工具：
- **只读（7）**：`list_projects`、`get_next_step`、`get_learning_dashboard`、`get_learning_session`、`get_check_summary`、`get_diagnosis`、`get_mistakes`
- **写入（7，均需对话中明确确认）**：`create_project`、`confirm_goal`、`save_learning_note`、`update_learning_profile`、`save_learning_session`、`clear_learning_session`、`start_check`

授权采用服务端 OAuth（`mcp_oauth`），可随时前往桂子问津 `/connections` 页面撤销授权。
"""


def _build_openai_manifests(
    base_manifest: dict,
    *,
    version: str,
    plugin_name: str,
    validated_url: str | None,
    meta: PublisherMetadata,
) -> tuple[dict, dict]:
    author: dict[str, str] = {"name": meta.author_name}
    if meta.support_email:
        author["email"] = meta.support_email
    if meta.website_url:
        author["url"] = meta.website_url

    base_interface = dict(base_manifest.get("interface", {}))
    capabilities = list(base_interface.get("capabilities") or ["Read", "Write", "Interactive"])
    if validated_url:
        description = (
            "桂子问津学习伙伴：围绕学习目标进行苏格拉底陪学、我教 AI、跨端接续、错题回顾与独立核查，"
            "通过 OAuth 远程 MCP 持续同步个人学习项目与 BKT 知识追踪。"
        )
        interface = {
            **base_interface,
            "displayName": "桂子问津 · 津津",
            "developerName": meta.developer_name,
            "capabilities": capabilities,
            "websiteURL": meta.website_url,
            "supportURL": meta.support_url,
            "privacyPolicyURL": meta.privacy_policy_url,
            "termsOfServiceURL": meta.terms_of_service_url,
        }
    else:
        description = base_manifest["description"]
        interface = {
            **base_interface,
            "developerName": meta.developer_name,
            "capabilities": capabilities,
        }
        if meta.website_url:
            interface["websiteURL"] = meta.website_url
        if meta.support_url:
            interface["supportURL"] = meta.support_url
        if meta.privacy_policy_url:
            interface["privacyPolicyURL"] = meta.privacy_policy_url
        if meta.terms_of_service_url:
            interface["termsOfServiceURL"] = meta.terms_of_service_url

    codex_manifest: dict = {
        "name": plugin_name,
        "version": version,
        "description": description,
        "author": author,
        "skills": "./skills/",
        "interface": interface,
    }
    portable_manifest: dict = {
        "$schema": OPENAI_PLUGIN_SCHEMA,
        "name": plugin_name,
        "version": version,
        "description": description,
        "author": author,
        "skills": "./skills/",
        "extensions": {
            "com.openai": {
                "interface": interface,
            }
        },
    }
    if validated_url:
        codex_manifest["mcpServers"] = "./mcp.json"
        portable_manifest["mcpServers"] = "./mcp.json"
    return portable_manifest, codex_manifest


def _build_workbuddy_connector_files(
    *,
    version: str,
    mcp_url: str,
    meta: PublisherMetadata,
    workbuddy_skill_md: str,
    icon_svg: bytes,
) -> dict[str, bytes]:
    connector_meta = {
        "name": "桂子问津",
        "name_en": "Wenjin",
        "source": "wenjin",
        "version": version,
        "description": (
            "桂子问津智能学习伙伴：提供苏格拉底陪学、学习画像、跨端教学接续、错题回顾、"
            "BKT 知识追踪与受控独立核查（面向 13 岁及以上学习者）。"
        ),
        "description_zh": "按学习项目接续上次的提问和提示，查看薄弱知识点，安排错题练习和复习。",
        "description_en": "Resume a learning project, revisit tricky questions and plan your next practice session.",
        "examples_zh": [
            "继续上次的 Python 学习，接着我没弄懂的问题讲。",
            "今天有哪些到期复习和错题？",
        ],
        "examples_en": [
            "Resume my last Python lesson where I got stuck.",
            "What should I review today?",
        ],
        "minWorkbuddyVersion": "4.24.0",
        "author": meta.author_name,
        "category": "education",
        "type": "mcp",
        "auth_mode": "server-side",
        "server_auth": {
            "auth_type": "mcp_oauth",
            "data": {
                "mcp_oauth": {
                    "server_url": mcp_url,
                    "scopes": "wenjin.read wenjin.write",
                }
            },
        },
    }
    connector_mcp = {
        "mcpServers": {
            "wenjin": {
                "type": "streamableHttp",
                "url": mcp_url,
                "timeout": 30000,
            }
        }
    }
    return {
        "connector-meta.json": (
            json.dumps(connector_meta, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8"),
        "mcp.json": (json.dumps(connector_mcp, ensure_ascii=False, indent=2) + "\n").encode(
            "utf-8"
        ),
        "icon.svg": icon_svg,
        "skills/jinjin/SKILL.md": workbuddy_skill_md.encode("utf-8"),
        "README.md": _connector_readme_markdown(version, mcp_url).encode("utf-8"),
    }


def _dump_json_bytes(payload: dict) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _write_zip(archive: Path, files: dict[str, bytes]) -> Path:
    with ZipFile(archive, "w") as zf:
        for rel, content in sorted(files.items()):
            zf.writestr(ZipInfo(rel), content, compress_type=ZIP_DEFLATED)
    with ZipFile(archive) as zf:
        if zf.testzip() is not None or set(zf.namelist()) != set(files):
            raise ValueError(f"Exported archive failed integrity check: {archive}")
    return archive


def build_package_sets(
    mcp_url: str | None = None,
    *,
    metadata: PublisherMetadata | None = None,
    site_url: str | None = None,
) -> tuple[str, dict[str, bytes], dict[str, bytes] | None, dict[str, bytes] | None, list[str]]:
    """Build file maps for the standalone repo plus optional OpenAI and WorkBuddy store ZIPs."""
    validated_url = _validate_mcp_url(mcp_url) if mcp_url else None
    resolved_meta, warnings = _resolve_publisher_metadata(
        validated_url, metadata, site_url=site_url
    )
    version, skill_pkgs = packages()
    base_manifest = json.loads((PLUGIN / ".codex-plugin/plugin.json").read_text("utf-8"))
    plugin_name = "wenjin" if validated_url else "wenjin-preview"

    portable_manifest, codex_manifest = _build_openai_manifests(
        base_manifest,
        version=version,
        plugin_name=plugin_name,
        validated_url=validated_url,
        meta=resolved_meta,
    )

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

    placeholder_url = validated_url or PLACEHOLDER_MCP_URL
    openai_mcp_json = {
        "$schema": OPENAI_MCP_SCHEMA,
        "mcpServers": {
            "wenjin": {
                "type": "streamable-http",
                "url": placeholder_url,
                "extensions": {"com.openai": {"auth": _openai_oauth(placeholder_url)}},
            }
        },
    }
    wb_oauth_template = {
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

    icon_png = (PLUGIN / "assets/wenjin.png").read_bytes()
    icon_svg = (PLUGIN / "assets/wenjin.svg").read_bytes()

    openai_plugin_files: dict[str, bytes] = {
        "plugin.json": _dump_json_bytes(portable_manifest),
        ".codex-plugin/plugin.json": _dump_json_bytes(codex_manifest),
        "assets/wenjin.png": icon_png,
        "assets/wenjin.svg": icon_svg,
        "skills/jinjin/SKILL.md": skill_pkgs["codex"]["SKILL.md"].encode("utf-8"),
        "skills/jinjin/agents/openai.yaml": skill_pkgs["codex"]["agents/openai.yaml"].encode(
            "utf-8"
        ),
    }
    if validated_url:
        openai_plugin_files["mcp.json"] = _dump_json_bytes(openai_mcp_json)

    wb_connector_files = _build_workbuddy_connector_files(
        version=version,
        mcp_url=placeholder_url,
        meta=resolved_meta,
        workbuddy_skill_md=skill_pkgs["workbuddy"]["SKILL.md"],
        icon_svg=icon_svg,
    )

    prefix = f"plugins/{plugin_name}"
    repo_files: dict[str, bytes] = {
        "README.md": _readme_markdown(version, plugin_name, validated_url).encode("utf-8"),
        "PRIVACY.md": _privacy_markdown(validated_url, resolved_meta).encode("utf-8"),
        "TERMS.md": _terms_markdown(resolved_meta).encode("utf-8"),
        "SUPPORT.md": _support_markdown(validated_url, resolved_meta).encode("utf-8"),
        ".agents/plugins/marketplace.json": _dump_json_bytes(marketplace),
        "workbuddy/jinjin/SKILL.md": skill_pkgs["workbuddy"]["SKILL.md"].encode("utf-8"),
        "workbuddy/connector-oauth.template.json": _dump_json_bytes(wb_oauth_template),
        "mcp/codex-remote.template.toml": codex_toml.encode("utf-8"),
        "mcp/mcp-server.template.json": _dump_json_bytes(openai_mcp_json),
    }
    for rel, content in openai_plugin_files.items():
        repo_files[f"{prefix}/{rel}"] = content
    for rel, content in wb_connector_files.items():
        repo_files[f"workbuddy/connector/{rel}"] = content

    return (
        version,
        repo_files,
        openai_plugin_files if validated_url else None,
        wb_connector_files if validated_url else None,
        warnings,
    )


def build_files(
    mcp_url: str | None = None,
    *,
    metadata: PublisherMetadata | None = None,
    site_url: str | None = None,
) -> tuple[str, dict[str, bytes]]:
    """Backwards-compatible helper returning (version, repo_files)."""
    version, repo_files, _, _, _ = build_package_sets(
        mcp_url=mcp_url, metadata=metadata, site_url=site_url
    )
    return version, repo_files


def validate_store_packages(
    *,
    openai_zip: Path,
    workbuddy_zip: Path,
    mcp_url: str,
) -> None:
    """Enforce OpenAI Plugin Directory and WorkBuddy Connector submission rules on built ZIPs."""
    expected_url = _validate_mcp_url(mcp_url)

    with ZipFile(openai_zip) as zf:
        names = set(zf.namelist())
        required_openai = {
            "plugin.json",
            ".codex-plugin/plugin.json",
            "mcp.json",
            "skills/jinjin/SKILL.md",
            "skills/jinjin/agents/openai.yaml",
            "assets/wenjin.png",
            "assets/wenjin.svg",
        }
        missing = required_openai - names
        if missing:
            raise ValueError(f"OpenAI 插件包缺少必需文件：{sorted(missing)}")
        for name in names:
            if name.endswith((".json", ".md", ".yaml")):
                text = zf.read(name).decode("utf-8")
                if PLACEHOLDER_HOST in text:
                    raise ValueError(f"OpenAI 正式包包含未替换占位符：{name}")

        portable = json.loads(zf.read("plugin.json").decode("utf-8"))
        codex_m = json.loads(zf.read(".codex-plugin/plugin.json").decode("utf-8"))
        mcp_cfg = json.loads(zf.read("mcp.json").decode("utf-8"))
        if any(
            not portable.get(key) or portable[key] != codex_m.get(key)
            for key in ("name", "version", "author", "skills", "description")
        ):
            raise ValueError("OpenAI 两份插件清单不一致")
        if portable.get("extensions", {}).get("com.openai", {}).get("interface") != codex_m.get(
            "interface"
        ):
            raise ValueError("OpenAI 两份展示信息不一致")
        if set(mcp_cfg.get("mcpServers", {})) != {"wenjin"}:
            raise ValueError("OpenAI 插件只允许声明 wenjin 服务")

        if portable.get("$schema") != OPENAI_PLUGIN_SCHEMA:
            raise ValueError("OpenAI plugin.json 缺少标准 $schema")
        if portable.get("mcpServers") != "./mcp.json" or codex_m.get("mcpServers") != "./mcp.json":
            raise ValueError("OpenAI 正式包必须声明 mcpServers=./mcp.json")
        if not (portable.get("author") or {}).get("name"):
            raise ValueError("OpenAI plugin.json 缺少 author.name")

        for label, iface in (
            ("extensions.com.openai.interface", portable["extensions"]["com.openai"]["interface"]),
            (".codex-plugin/plugin.json interface", codex_m["interface"]),
        ):
            dev = iface.get("developerName", "")
            if not isinstance(dev, str) or not (1 <= len(dev) <= 80):
                raise ValueError(f"{label} 的 developerName 必须为 1-80 字符")
            caps = iface.get("capabilities")
            if (
                not isinstance(caps, list)
                or not (1 <= len(caps) <= 20)
                or any(not isinstance(c, str) or not (1 <= len(c) <= 120) for c in caps)
            ):
                raise ValueError(f"{label} 的 capabilities 必须为 1-20 项且每项 <=120 字符")
            for url_key in ("websiteURL", "supportURL", "privacyPolicyURL", "termsOfServiceURL"):
                raw_url = iface.get(url_key)
                if not isinstance(raw_url, str):
                    raise ValueError(f"{label} 缺少必填链接 {url_key}")
                _validate_https_url(raw_url, label=f"{label}.{url_key}")

        server = mcp_cfg["mcpServers"]["wenjin"]
        if server.get("url") != expected_url or server.get("type") != "streamable-http":
            raise ValueError("OpenAI mcp.json 地址或传输类型不匹配")
        oauth = server.get("extensions", {}).get("com.openai", {}).get("auth")
        if oauth != _openai_oauth(expected_url):
            raise ValueError("OpenAI mcp.json OAuth 配置不匹配")

    with ZipFile(workbuddy_zip) as zf:
        names = set(zf.namelist())
        required_wb = {
            "connector-meta.json",
            "mcp.json",
            "icon.svg",
            "skills/jinjin/SKILL.md",
            "README.md",
        }
        missing = required_wb - names
        if missing:
            raise ValueError(f"WorkBuddy 连接器包缺少根目录必需文件：{sorted(missing)}")
        for name in names:
            if name.endswith((".json", ".md", ".svg")):
                text = zf.read(name).decode("utf-8")
                if PLACEHOLDER_HOST in text:
                    raise ValueError(f"WorkBuddy 正式包包含未替换占位符：{name}")

        meta_json = json.loads(zf.read("connector-meta.json").decode("utf-8"))
        for key in ("name", "name_en", "description", "description_zh", "description_en", "source"):
            if not isinstance(meta_json.get(key), str) or not meta_json[key].strip():
                raise ValueError(f"WorkBuddy 缺少 {key}")
        for key in ("examples_zh", "examples_en"):
            examples = meta_json.get(key)
            if (
                not isinstance(examples, list)
                or not examples
                or any(not isinstance(example, str) or not example.strip() for example in examples)
            ):
                raise ValueError(f"WorkBuddy 缺少有效的 {key}")
        if meta_json.get("minWorkbuddyVersion") != "4.24.0":
            raise ValueError("WorkBuddy OAuth 连接器需声明 minWorkbuddyVersion 4.24.0")
        if meta_json["source"] != "wenjin" or meta_json.get("version") != portable["version"]:
            raise ValueError("WorkBuddy 连接器标识或版本不匹配")
        wb_mcp = json.loads(zf.read("mcp.json").decode("utf-8"))
        svg_text = zf.read("icon.svg").decode("utf-8").strip()
        if not svg_text.startswith("<svg"):
            raise ValueError("WorkBuddy icon.svg 不是有效的 SVG 图标")
        if (
            meta_json.get("type") != "mcp"
            or meta_json.get("auth_mode") != "server-side"
            or meta_json.get("server_auth", {}).get("auth_type") != "mcp_oauth"
        ):
            raise ValueError(
                "WorkBuddy connector-meta.json 认证配置不符合 server-side mcp_oauth 规范"
            )
        oauth_data = meta_json["server_auth"]["data"]["mcp_oauth"]
        if oauth_data.get("server_url") != expected_url or oauth_data.get("scopes") != (
            "wenjin.read wenjin.write"
        ):
            raise ValueError("WorkBuddy connector-meta.json mcp_oauth 参数不匹配")

        servers = wb_mcp.get("mcpServers") or {}
        if set(servers) != {"wenjin"}:
            raise ValueError("WorkBuddy mcp.json 只能声明 1 个 MCP 服务器")
        (wb_server,) = servers.values()
        if wb_server.get("type") != "streamableHttp" or wb_server.get("url") != expected_url:
            raise ValueError("WorkBuddy mcp.json 服务器类型或 HTTPS 地址不匹配")


def export_all(
    output_dir: Path = DEFAULT_OUT,
    *,
    mcp_url: str | None = None,
    metadata: PublisherMetadata | None = None,
    site_url: str | None = None,
) -> ExportResult:
    """Export standalone lightweight repo and, in production mode, validated store ZIPs."""
    version, repo_files, openai_files, wb_files, warnings = build_package_sets(
        mcp_url=mcp_url, metadata=metadata, site_url=site_url
    )
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    repo_dir = output_dir / "wenjin-plugin-repo"
    if repo_dir.exists():
        shutil.rmtree(repo_dir)
    for rel, content in repo_files.items():
        target = repo_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    mode = "production" if mcp_url else "preview"
    suffix = "prod" if mcp_url else "preview"
    repo_zip = _write_zip(output_dir / f"wenjin-plugin-repo-{version}-{suffix}.zip", repo_files)

    openai_zip: Path | None = None
    workbuddy_zip: Path | None = None
    if mcp_url and openai_files and wb_files:
        openai_zip = _write_zip(output_dir / f"wenjin-openai-plugin-{version}.zip", openai_files)
        workbuddy_zip = _write_zip(
            output_dir / f"wenjin-workbuddy-connector-{version}.zip", wb_files
        )
        validate_store_packages(openai_zip=openai_zip, workbuddy_zip=workbuddy_zip, mcp_url=mcp_url)

    return ExportResult(
        version=version,
        mode=mode,
        repo_dir=repo_dir,
        repo_zip=repo_zip,
        openai_plugin_zip=openai_zip,
        workbuddy_connector_zip=workbuddy_zip,
        warnings=warnings,
    )


def export(
    output_dir: Path = DEFAULT_OUT,
    *,
    mcp_url: str | None = None,
    metadata: PublisherMetadata | None = None,
    site_url: str | None = None,
) -> tuple[Path, Path]:
    """Backwards-compatible entrypoint returning (repo_dir, repo_zip)."""
    res = export_all(output_dir, mcp_url=mcp_url, metadata=metadata, site_url=site_url)
    return res.repo_dir, res.repo_zip


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--mcp-url", help="Public HTTPS Streamable HTTP MCP URL for production/store export"
    )
    parser.add_argument(
        "--site-url",
        help="Public HTTPS base URL for deriving website/support/privacy/terms URLs",
    )
    parser.add_argument("--author-name", default="桂子问津")
    parser.add_argument("--developer-name", default="桂子问津")
    parser.add_argument("--support-email")
    parser.add_argument("--website-url")
    parser.add_argument("--support-url")
    parser.add_argument("--privacy-url")
    parser.add_argument("--terms-url")
    args = parser.parse_args()
    pub = PublisherMetadata(
        author_name=args.author_name,
        developer_name=args.developer_name,
        support_email=args.support_email,
        website_url=args.website_url,
        support_url=args.support_url,
        privacy_policy_url=args.privacy_url,
        terms_of_service_url=args.terms_url,
    )
    result = export_all(args.output, mcp_url=args.mcp_url, metadata=pub, site_url=args.site_url)
    total_bytes = sum(p.stat().st_size for p in result.repo_dir.rglob("*") if p.is_file())
    print(f"mode:      {result.mode}")
    print(f"repo:      {result.repo_dir} ({total_bytes} bytes)")
    print(f"repo_zip:  {result.repo_zip} ({result.repo_zip.stat().st_size} bytes)")
    if result.openai_plugin_zip:
        print(
            f"openai:    {result.openai_plugin_zip} "
            f"({result.openai_plugin_zip.stat().st_size} bytes)"
        )
    if result.workbuddy_connector_zip:
        print(
            f"workbuddy: {result.workbuddy_connector_zip} "
            f"({result.workbuddy_connector_zip.stat().st_size} bytes)"
        )
    for warning in result.warnings:
        print(f"WARNING:   {warning}")
