"""Verify WorkBuddy Connector (MCP + Skill) packaging, metadata, and submission rules."""

import json
from zipfile import ZipFile

import pytest
import yaml

from integrations.build_workbuddy_connector import (
    PublisherMetadata,
    build_connector,
    load_base_meta,
    validate_connector_package,
)


def unpack_skill(raw: bytes) -> tuple[dict, str]:
    prefix, header, body = raw.decode("utf-8").split("---\n", 2)
    assert not prefix
    return yaml.safe_load(header), body


def test_workbuddy_connector_template_and_production_packages(tmp_path):
    base_version = load_base_meta()["version"]

    # 1. Template build (no --mcp-url): deterministic, includes compliance docs & template JSON
    first = build_connector(tmp_path / "tpl1")
    second = build_connector(tmp_path / "tpl2")
    assert first.mode == "template"
    assert first.connector_zip.name == f"wenjin-workbuddy-connector-{base_version}-template.zip"
    assert first.connector_zip.read_bytes() == second.connector_zip.read_bytes()
    assert first.connector_zip.stat().st_size < 30_000
    for doc in ("PRIVACY.md", "TERMS.md", "SUPPORT.md", "connector-oauth.template.json"):
        assert (first.docs_dir / doc).is_file()
    privacy_text = (first.docs_dir / "PRIVACY.md").read_text("utf-8")
    assert "不自动回收 WorkBuddy 聊天原文" in privacy_text

    # 2. Production store submission build (--mcp-url https://...)
    prod = build_connector(
        tmp_path / "prod",
        mcp_url="https://learn.example.org/mcp",
        metadata=PublisherMetadata(
            author_name="桂子问津团队",
            support_email="support@example.org",
        ),
    )
    assert prod.mode == "production" and not prod.warnings
    assert prod.connector_zip.name == f"wenjin-workbuddy-connector-{base_version}.zip"
    assert prod.connector_zip.stat().st_size < 30_000

    with ZipFile(prod.connector_zip) as zf:
        assert zf.testzip() is None
        assert set(zf.namelist()) == {
            "connector-meta.json",
            "mcp.json",
            "icon.svg",
            "skills/jinjin/SKILL.md",
            "README.md",
        }
        wb_meta = json.loads(zf.read("connector-meta.json").decode("utf-8"))
        wb_mcp = json.loads(zf.read("mcp.json").decode("utf-8"))
        icon_svg = zf.read("icon.svg").decode("utf-8")
        skill_meta, body = unpack_skill(zf.read("skills/jinjin/SKILL.md"))

    assert icon_svg.strip().startswith("<svg")
    assert wb_meta["type"] == "mcp" and wb_meta["auth_mode"] == "server-side"
    assert wb_meta["source"] == "wenjin" and wb_meta["version"] == base_version
    assert wb_meta["minWorkbuddyVersion"] == "4.24.0"
    assert wb_meta["author"] == "桂子问津团队"
    assert wb_meta["description_zh"] and wb_meta["examples_zh"] and wb_meta["examples_en"]
    assert wb_meta["server_auth"] == {
        "auth_type": "mcp_oauth",
        "data": {
            "mcp_oauth": {
                "server_url": "https://learn.example.org/mcp",
                "scopes": "wenjin.read wenjin.write",
            }
        },
    }
    assert list(wb_mcp["mcpServers"]) == ["wenjin"]
    assert wb_mcp["mcpServers"]["wenjin"]["type"] == "streamableHttp"
    assert wb_mcp["mcpServers"]["wenjin"]["url"] == "https://learn.example.org/mcp"

    for field in (
        "name",
        "display_name",
        "display_name_en",
        "description",
        "description_zh",
        "description_en",
        "version",
        "author",
    ):
        assert skill_meta[field]
    assert skill_meta["name"] == "jinjin" and skill_meta["version"] == base_version

    # Verify bundled teaching + MCP orchestration + onboarding rules
    for marker in (
        "get_learning_dashboard",
        'intent="resume"',
        "resume_session",
        "get_mistakes",
        "update_learning_profile",
        "get_learning_session",
        "save_learning_session",
        "clear_learning_session",
        "list_mcp_resources",
        "不要要求学习者说出 MCP",
        "0 项目冷启动引导",
        "新建项目可合并确认",
        "submit_check",
        "abandon_check",
        "record_strategy_exposure",
        "get_strategy_report",
        "save_roundtable",
        "save_classroom_plan",
        "update_classroom_progress",
    ):
        assert marker in body

    # 3. Advisory warning for raw IP staging URL without blocking build
    ip_build = build_connector(tmp_path / "ip", mcp_url="https://47.111.38.174/mcp")
    assert any("公网 IP" in w for w in ip_build.warnings)

    # 4. Negative validation guards reject non-compliant inputs and tampered archives
    for bad_key in ("examples_zh", "examples_en", "minWorkbuddyVersion", "description_zh"):
        tampered = tmp_path / f"missing-{bad_key}.zip"
        with ZipFile(prod.connector_zip) as src, ZipFile(tampered, "w") as dst:
            for name in src.namelist():
                data = src.read(name)
                if name == "connector-meta.json":
                    fields = json.loads(data)
                    del fields[bad_key]
                    data = json.dumps(fields).encode("utf-8")
                dst.writestr(name, data)
        with pytest.raises(ValueError, match="WorkBuddy"):
            validate_connector_package(tampered, mcp_url="https://learn.example.org/mcp")

    with pytest.raises(ValueError):
        build_connector(tmp_path / "bad-http", mcp_url="http://learn.example.org/mcp")
    with pytest.raises(ValueError):
        build_connector(tmp_path / "bad-local", mcp_url="https://localhost/mcp")
    with pytest.raises(ValueError):
        build_connector(
            tmp_path / "bad-email",
            mcp_url="https://learn.example.org/mcp",
            metadata=PublisherMetadata(support_email="invalid-email"),
        )
    with pytest.raises(ValueError):
        validate_connector_package(prod.connector_zip, mcp_url="https://other.example.org/mcp")
    with pytest.raises(ValueError):
        validate_connector_package(first.connector_zip, mcp_url="https://learn.example.org/mcp")
