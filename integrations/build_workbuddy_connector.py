"""Build and validate the official Tencent WorkBuddy Connector package for Wenjin.

Single converged distribution target (WorkBuddy Path B: Full Connector = MCP + Skill):
- Production mode (--mcp-url https://<domain>/mcp):
  Builds a flat-root WorkBuddy Connector archive (`wenjin-workbuddy-connector-<ver>.zip`)
  ready for WorkBuddy Open Platform submission, plus unpacked connector directory and
  hosted compliance docs (`PRIVACY.md`, `TERMS.md`, `SUPPORT.md`).
- Template mode (no --mcp-url):
  Builds a local template archive (`wenjin-workbuddy-connector-<ver>-template.zip`) and
  `connector-oauth.template.json` for pre-deployment review only (never for store upload).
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

import yaml

ROOT = Path(__file__).resolve().parent
WORKBUDDY_DIR = ROOT / "workbuddy"
META_FILE = WORKBUDDY_DIR / "meta.json"
SKILL_FILE = WORKBUDDY_DIR / "skills/jinjin/SKILL.md"
ICON_FILE = WORKBUDDY_DIR / "assets/icon.svg"
DEFAULT_OUT = ROOT.parent / "artifacts"

PLACEHOLDER_HOST = "YOUR-WENJIN-HOST"
PLACEHOLDER_MCP_URL = f"https://{PLACEHOLDER_HOST}/mcp"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@dataclass(frozen=True)
class PublisherMetadata:
    """Publisher identity and support/compliance links for WorkBuddy connector docs."""

    author_name: str = "桂子问津"
    support_email: str | None = None
    website_url: str | None = None
    support_url: str | None = None


@dataclass(frozen=True)
class ConnectorBuildResult:
    """Artifacts and advisory warnings returned by build_connector()."""

    version: str
    mode: str
    connector_dir: Path
    connector_zip: Path
    docs_dir: Path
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


def load_base_meta() -> dict:
    meta = json.loads(META_FILE.read_text("utf-8"))
    if not re.fullmatch(r"\d+\.\d+\.\d+", str(meta.get("version", ""))):
        raise ValueError("workbuddy/meta.json version 必须符合 semver 格式")
    return meta


def render_workbuddy_skill() -> tuple[str, str]:
    """Return (version, rendered_skill_md) with complete WorkBuddy YAML frontmatter."""
    meta = load_base_meta()
    source = SKILL_FILE.read_text("utf-8")
    start, header, body = source.split("---\n", 2)
    parsed = yaml.safe_load(header)
    skill_cfg = meta["skill"]
    if start or parsed.get("name") != skill_cfg["name"] or not body.strip():
        raise ValueError("Invalid WorkBuddy Jinjin SKILL.md source")
    wb_frontmatter = {
        **parsed,
        "display_name": skill_cfg["display_name"],
        "display_name_en": skill_cfg["display_name_en"],
        "description_zh": meta["description_zh"],
        "description_en": meta["description_en"],
        "version": meta["version"],
        "author": meta["author"],
        "examples_zh": meta["examples_zh"],
        "examples_en": meta["examples_en"],
    }
    rendered_header = yaml.safe_dump(
        wb_frontmatter, allow_unicode=True, sort_keys=False, width=200
    )
    return meta["version"], f"---\n{rendered_header}---\n{body}"


def _resolve_publisher(
    mcp_url: str | None,
    metadata: PublisherMetadata | None,
    *,
    site_url: str | None = None,
) -> tuple[PublisherMetadata, list[str]]:
    base = load_base_meta()
    meta = metadata or PublisherMetadata(author_name=base["author"])
    warnings: list[str] = []

    author_name = meta.author_name.strip()
    if not author_name:
        raise ValueError("author_name 不能为空")

    support_email = meta.support_email.strip() if meta.support_email else None
    if support_email and not EMAIL_RE.fullmatch(support_email):
        raise ValueError(f"support_email 格式无效：{support_email}")

    origin: str | None = None
    if site_url:
        origin = _validate_https_url(site_url, label="站点地址").rstrip("/")
    elif mcp_url:
        parsed = urlsplit(mcp_url)
        origin = f"https://{parsed.netloc}"
        if parsed.hostname and _is_ip_literal(parsed.hostname):
            warnings.append(
                "MCP 地址当前使用公网 IP；技术上可配合 IP HTTPS 证书联调，但提交 WorkBuddy 开放平台前建议切换为正式 HTTPS 域名。"
            )

    website = (
        _validate_https_url(meta.website_url, label="website_url")
        if meta.website_url
        else origin
    )
    support = (
        _validate_https_url(meta.support_url, label="support_url")
        if meta.support_url
        else (f"{origin}/support" if origin else None)
    )
    return (
        PublisherMetadata(
            author_name=author_name,
            support_email=support_email,
            website_url=website,
            support_url=support,
        ),
        warnings,
    )


def _connector_readme(version: str, mcp_url: str, *, is_prod: bool) -> str:
    mode_note = (
        f"当前连接器已绑定桂子问津远程服务 `{mcp_url}`，在 WorkBuddy 中添加并完成 OAuth 登录授权后即可直接使用。"
        if is_prod
        else "当前为本地模板包（未绑定真实公网地址，禁止直接上传 WorkBuddy 商店）。公网部署完成后请带 `--mcp-url https://<域名>/mcp` 重新构建。"
    )
    return f"""# 桂子问津（Wenjin）WorkBuddy 连接器 · v{version}

> {mode_note}

## 核心能力（22 个共享学习工具 + 6 个快捷引导模板）
- **只读感知（9）**：`list_projects`、`get_next_step`、`get_learning_dashboard`、`get_learning_session`、`get_check_summary`、`get_diagnosis`、`get_mistakes`、`get_strategy_report`、`get_roundtables`
- **受控写入（13）**：`create_project`、`confirm_goal`、`save_learning_note`、`update_learning_profile`、`save_learning_session`、`clear_learning_session`、`start_check`、`submit_check`、`abandon_check`、`record_strategy_exposure`、`save_roundtable`、`save_classroom_plan`、`update_classroom_progress`
- **快捷引导模板（6）**：`start-learning`、`resume-learning`、`review-mistakes`、`teach-ai`、`roundtable`、`micro-classroom`

## 授权与撤销
采用 WorkBuddy 服务端 OAuth（`auth_mode: "server-side"` / `mcp_oauth`，权限范围 `wenjin.read wenjin.write`）。可随时访问桂子问津 `/connections` 页面一键撤销外部连接授权。
"""


def _privacy_markdown(mcp_url: str | None, meta: PublisherMetadata) -> str:
    endpoint = mcp_url or PLACEHOLDER_MCP_URL
    contact = meta.support_email or meta.support_url or "桂子问津项目管理员"
    return f"""# 桂子问津（Wenjin）WorkBuddy 连接器隐私与数据说明

## 1. 数据用途与最小权限原则
- 桂子问津连接器（服务地址：`{endpoint}`）仅在用户通过浏览器完成 OAuth 授权后，访问该账号授权范围内的学习项目、目标契约、学习画像、教学接续断点、学习自述、错题摘要与 BKT/核查记录，用于持续提供个性化学习陪伴。

## 2. 数据边界与我们不做的事
- **不自动回收 WorkBuddy 聊天原文**：你在 WorkBuddy 对话窗口中的逐轮闲聊与讲解不会自动上传至桂子问津服务器；服务端仅保存经你明确确认调用写入工具的学习记录与网页端正式核查作答。
- 不收集 WorkBuddy 密码、第三方模型 API 密钥或无关本地文件。
- 不将聊天记录、模型自评、教学接续点或自述笔记自动写入正式成绩或独立掌握证据；所有写入操作均需用户在对话中明确确认。
- 本连接器面向 **13 岁及以上一般学习者**（如中学生、高校学生及自学者），不以 13 岁以下儿童作为目标受众。

## 3. 匿名统计、留存与自助撤销
- 服务端仅持久化加密后的会话映射、哈希后的 OAuth 令牌（默认最长有效 8 小时），以及**不含任何对话/题干/参数正文的匿名接口统计**（工具调用次数、耗时、单向密钥哈希后的去重活跃与留存，保留 90 天），用于保障服务稳定与产品迭代。
- 用户可随时访问桂子问津 `/connections` 页面一键撤销单个或全部 WorkBuddy 授权，撤销后原有令牌立即失效。
- 用户可随时在桂子问津 Web 端删除学习项目，或联系 {contact} 处理数据咨询。
"""


def _terms_markdown(meta: PublisherMetadata) -> str:
    support = meta.support_url or meta.support_email or "桂子问津项目支持渠道"
    return f"""# 桂子问津（Wenjin）WorkBuddy 连接器服务条款

1. **产品定位**：桂子问津连接器（开发者：{meta.author_name}）提供交互式学习陪伴、知识追踪与进度接续辅助，不构成官方考试成绩或学位认定。
2. **宿主模型额度**：日常对话陪伴、讲解与追问由用户所使用的 WorkBuddy 宿主平台及其账户额度承担；桂子问津服务端负责学习项目、画像、接续点、错题与独立核查调度。
3. **适用年龄与合理使用**：面向 13 岁及以上学习者。禁止利用接口进行自动化攻击、越权访问他人账号或提交违法违规内容。
4. **授权与支持**：用户可随时在 `/connections` 撤销授权；如有疑问请联系 {support}。
"""


def _support_markdown(mcp_url: str | None, meta: PublisherMetadata) -> str:
    connections = (
        f"{urlsplit(mcp_url).scheme}://{urlsplit(mcp_url).netloc}/connections"
        if mcp_url
        else f"https://{PLACEHOLDER_HOST}/connections"
    )
    lines = []
    if meta.website_url:
        lines.append(f"- 官网：{meta.website_url}")
    if meta.support_url:
        lines.append(f"- 支持页：{meta.support_url}")
    if meta.support_email:
        lines.append(f"- 支持邮箱：{meta.support_email}")
    if not lines:
        lines.append("- 支持渠道：请联系部署桂子问津服务的项目维护者。")
    contacts = "\n".join(lines)
    return f"""# 桂子问津（Wenjin）WorkBuddy 连接器支持与排查

## 联系与支持
{contacts}

## 常见问题
1. **提示未授权或 401**：在 WorkBuddy 连接器管理中重新点击授权，按页面引导登录桂子问津后会自动跳回授权确认页。
2. **提示存在未完成核查，无法查看错题或修改画像**：为防止泄题并保证独立核查可信度，请先在网页端完成当前待答题，再回到对话说一句“我做完了”。
3. **撤销授权**：访问 `{connections}` 一键撤销单个或全部外部连接。
"""


def _dump_json(payload: dict) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _write_zip(archive: Path, files: dict[str, bytes]) -> Path:
    with ZipFile(archive, "w") as zf:
        for rel, content in sorted(files.items()):
            zf.writestr(ZipInfo(rel), content, compress_type=ZIP_DEFLATED)
    with ZipFile(archive) as zf:
        if zf.testzip() is not None or set(zf.namelist()) != set(files):
            raise ValueError(f"连接器压缩包完整性校验失败：{archive}")
    return archive


def build_connector_files(
    mcp_url: str | None = None,
    *,
    metadata: PublisherMetadata | None = None,
    site_url: str | None = None,
) -> tuple[str, dict[str, bytes], dict[str, bytes], list[str]]:
    """Build flat-root WorkBuddy connector files and accompanying compliance docs."""
    validated_url = _validate_mcp_url(mcp_url) if mcp_url else None
    resolved_meta, warnings = _resolve_publisher(validated_url, metadata, site_url=site_url)
    base = load_base_meta()
    version, skill_md = render_workbuddy_skill()
    target_url = validated_url or PLACEHOLDER_MCP_URL

    connector_meta = {
        "name": base["name"],
        "name_en": base["name_en"],
        "source": base["source"],
        "version": version,
        "description": base["description"],
        "description_zh": base["description_zh"],
        "description_en": base["description_en"],
        "examples_zh": base["examples_zh"],
        "examples_en": base["examples_en"],
        "minWorkbuddyVersion": base["minWorkbuddyVersion"],
        "author": resolved_meta.author_name,
        "category": base["category"],
        "type": "mcp",
        "auth_mode": "server-side",
        "server_auth": {
            "auth_type": "mcp_oauth",
            "data": {
                "mcp_oauth": {
                    "server_url": target_url,
                    "scopes": "wenjin.read wenjin.write",
                }
            },
        },
    }
    connector_mcp = {
        "mcpServers": {
            "wenjin": {
                "type": "streamableHttp",
                "url": target_url,
                "timeout": 30000,
            }
        }
    }
    connector_files: dict[str, bytes] = {
        "connector-meta.json": _dump_json(connector_meta),
        "mcp.json": _dump_json(connector_mcp),
        "icon.svg": ICON_FILE.read_bytes(),
        "skills/jinjin/SKILL.md": skill_md.encode("utf-8"),
        "README.md": _connector_readme(version, target_url, is_prod=bool(validated_url)).encode(
            "utf-8"
        ),
    }
    oauth_template = {
        "auth_type": "mcp_oauth",
        "data": {
            "mcp_oauth": {
                "server_url": target_url,
                "scopes": "wenjin.read wenjin.write",
            }
        },
    }
    docs_files: dict[str, bytes] = {
        "PRIVACY.md": _privacy_markdown(validated_url, resolved_meta).encode("utf-8"),
        "TERMS.md": _terms_markdown(resolved_meta).encode("utf-8"),
        "SUPPORT.md": _support_markdown(validated_url, resolved_meta).encode("utf-8"),
        "connector-oauth.template.json": _dump_json(oauth_template),
    }
    return version, connector_files, docs_files, warnings


def validate_connector_package(workbuddy_zip: Path, *, mcp_url: str) -> None:
    """Enforce official Tencent WorkBuddy Connector submission rules on a built flat ZIP."""
    expected_url = _validate_mcp_url(mcp_url)
    expected_version = load_base_meta()["version"]

    with ZipFile(workbuddy_zip) as zf:
        names = set(zf.namelist())
        required = {
            "connector-meta.json",
            "mcp.json",
            "icon.svg",
            "skills/jinjin/SKILL.md",
            "README.md",
        }
        missing = required - names
        if missing:
            raise ValueError(f"WorkBuddy 连接器包缺少根目录必需文件：{sorted(missing)}")
        if any(name.startswith("/") or ".." in Path(name).parts for name in names):
            raise ValueError("WorkBuddy 连接器包包含非法路径")
        for name in names:
            if name.endswith((".json", ".md", ".svg")):
                text = zf.read(name).decode("utf-8")
                if PLACEHOLDER_HOST in text:
                    raise ValueError(f"WorkBuddy 正式包包含未替换占位符：{name}")

        meta_json = json.loads(zf.read("connector-meta.json").decode("utf-8"))
        for key in (
            "name",
            "name_en",
            "description",
            "description_zh",
            "description_en",
            "source",
            "author",
        ):
            if not isinstance(meta_json.get(key), str) or not meta_json[key].strip():
                raise ValueError(f"WorkBuddy connector-meta.json 缺少 {key}")
        for key in ("examples_zh", "examples_en"):
            examples = meta_json.get(key)
            if (
                not isinstance(examples, list)
                or not examples
                or any(not isinstance(item, str) or not item.strip() for item in examples)
            ):
                raise ValueError(f"WorkBuddy connector-meta.json 缺少有效的 {key}")
        if meta_json.get("minWorkbuddyVersion") != "4.24.0":
            raise ValueError("WorkBuddy OAuth 连接器需声明 minWorkbuddyVersion 4.24.0")
        if meta_json["source"] != "wenjin" or meta_json.get("version") != expected_version:
            raise ValueError("WorkBuddy 连接器标识或版本不匹配")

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

        wb_mcp = json.loads(zf.read("mcp.json").decode("utf-8"))
        servers = wb_mcp.get("mcpServers") or {}
        if set(servers) != {"wenjin"}:
            raise ValueError("WorkBuddy mcp.json 只能声明 1 个 wenjin MCP 服务器")
        (wb_server,) = servers.values()
        if wb_server.get("type") != "streamableHttp" or wb_server.get("url") != expected_url:
            raise ValueError("WorkBuddy mcp.json 服务器类型或 HTTPS 地址不匹配")

        svg_text = zf.read("icon.svg").decode("utf-8").strip()
        if not svg_text.startswith("<svg"):
            raise ValueError("WorkBuddy icon.svg 不是有效的 SVG 图标")

        skill_raw = zf.read("skills/jinjin/SKILL.md").decode("utf-8")
        prefix, header, body = skill_raw.split("---\n", 2)
        if prefix or not body.strip():
            raise ValueError("WorkBuddy skills/jinjin/SKILL.md 格式无效")
        skill_meta = yaml.safe_load(header)
        for field_name in (
            "name",
            "display_name",
            "display_name_en",
            "description",
            "description_zh",
            "description_en",
            "version",
            "author",
        ):
            if not skill_meta.get(field_name):
                raise ValueError(f"WorkBuddy SKILL.md 缺少元数据字段：{field_name}")
        if skill_meta["version"] != expected_version:
            raise ValueError("WorkBuddy SKILL.md 与连接器版本不一致")


def build_connector(
    output_dir: Path = DEFAULT_OUT,
    *,
    mcp_url: str | None = None,
    metadata: PublisherMetadata | None = None,
    site_url: str | None = None,
) -> ConnectorBuildResult:
    """Build unpacked connector folder, compliance docs, and flat ZIP archive."""
    version, connector_files, docs_files, warnings = build_connector_files(
        mcp_url=mcp_url, metadata=metadata, site_url=site_url
    )
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    connector_dir = output_dir / "wenjin-workbuddy-connector"
    if connector_dir.exists():
        shutil.rmtree(connector_dir)
    for rel, content in connector_files.items():
        target = connector_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    docs_dir = output_dir / "wenjin-workbuddy-docs"
    if docs_dir.exists():
        shutil.rmtree(docs_dir)
    for rel, content in docs_files.items():
        target = docs_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    mode = "production" if mcp_url else "template"
    zip_name = (
        f"wenjin-workbuddy-connector-{version}.zip"
        if mcp_url
        else f"wenjin-workbuddy-connector-{version}-template.zip"
    )
    connector_zip = _write_zip(output_dir / zip_name, connector_files)
    if mcp_url:
        validate_connector_package(connector_zip, mcp_url=mcp_url)

    return ConnectorBuildResult(
        version=version,
        mode=mode,
        connector_dir=connector_dir,
        connector_zip=connector_zip,
        docs_dir=docs_dir,
        warnings=warnings,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--mcp-url",
        help="Public HTTPS Streamable HTTP MCP URL for WorkBuddy Connector store submission",
    )
    parser.add_argument(
        "--site-url",
        help="Public HTTPS base URL for deriving support/website URLs in compliance docs",
    )
    parser.add_argument("--author-name", default="桂子问津")
    parser.add_argument("--support-email")
    parser.add_argument("--website-url")
    parser.add_argument("--support-url")
    args = parser.parse_args()
    pub = PublisherMetadata(
        author_name=args.author_name,
        support_email=args.support_email,
        website_url=args.website_url,
        support_url=args.support_url,
    )
    result = build_connector(args.output, mcp_url=args.mcp_url, metadata=pub, site_url=args.site_url)
    print(f"mode:      {result.mode}")
    print(f"connector: {result.connector_dir}")
    print(f"zip:       {result.connector_zip} ({result.connector_zip.stat().st_size} bytes)")
    print(f"docs:      {result.docs_dir}")
    for warning in result.warnings:
        print(f"WARNING:   {warning}")
