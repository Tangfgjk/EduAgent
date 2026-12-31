"""Exercise package contents and safe, repeatable local installation."""

import json
from zipfile import ZipFile

import pytest
import yaml

from integrations.build_skills import build, install
from integrations.check_clients import flatten_namespace_request, restore_namespace_event
from integrations.export_plugin_repo import (
    OPENAI_PLUGIN_SCHEMA,
    PublisherMetadata,
    validate_store_packages,
)
from integrations.export_plugin_repo import export as export_plugin_repo
from integrations.export_plugin_repo import export_all as export_plugin_packages


def unpack(skill):
    prefix, header, body = skill.decode().split("---\n", 2)
    assert not prefix
    return yaml.safe_load(header), body


def test_distributions(tmp_path):
    first = build(tmp_path / "one")
    second = build(tmp_path / "two")
    bodies = []
    for platform, path in first.items():
        assert path.read_bytes() == second[platform].read_bytes()
        with ZipFile(path) as package:
            assert package.testzip() is None
            names = {"jinjin/SKILL.md"}
            meta, body = unpack(package.read("jinjin/SKILL.md"))
            assert meta["name"] == "jinjin"
            bodies.append(body)
            if platform == "codex":
                names.add("jinjin/agents/openai.yaml")
                assert set(meta) == {"name", "description"}
                ui = yaml.safe_load(package.read("jinjin/agents/openai.yaml"))["interface"]
                assert "$jinjin" in ui["default_prompt"]
            else:
                for field in (
                    "display_name",
                    "display_name_en",
                    "description",
                    "description_zh",
                    "description_en",
                    "version",
                    "author",
                ):
                    assert meta[field]
                assert meta["version"] in path.name
            assert set(package.namelist()) == names
            root = tmp_path / platform / "skills"
            target = install(platform, root)
            assert install(platform, root) == target
            for name in names:
                assert (root / name).read_bytes() == package.read(name)
    assert len(bodies) == 2 and bodies[0] and bodies[0] == bodies[1]
    assert "get_learning_dashboard" in bodies[0]
    assert 'intent="resume"' in bodies[0] and "resume_session" in bodies[0]
    assert "get_mistakes" in bodies[0]
    assert "update_learning_profile" in bodies[0]
    assert "get_learning_session" in bodies[0]
    assert "save_learning_session" in bodies[0]
    assert "clear_learning_session" in bodies[0]
    assert "list_mcp_resources" in bodies[0]
    assert "不要要求学习者说出 MCP" in bodies[0]
    assert "0 项目冷启动引导" in bodies[0]
    assert "新建项目可合并确认" in bodies[0]
    assert "我做完了" in bodies[0]


def test_codex_namespace_adapter_roundtrip():
    req = {
        "tools": [
            {"type": "function", "name": "list_mcp_resources"},
            {
                "type": "namespace",
                "name": "mcp__wenjin",
                "tools": [
                    {"type": "function", "name": "list_projects", "parameters": {}},
                    {"type": "function", "name": "get_learning_dashboard", "parameters": {}},
                ],
            },
        ],
        "input": [
            {
                "type": "function_call",
                "namespace": "mcp__wenjin",
                "name": "list_projects",
                "arguments": "{}",
            }
        ],
    }
    flat, mapping = flatten_namespace_request(req)
    assert [t["name"] for t in flat["tools"]] == [
        "list_mcp_resources",
        "mcp__wenjin__list_projects",
        "mcp__wenjin__get_learning_dashboard",
    ]
    assert flat["input"][0]["name"] == "mcp__wenjin__list_projects"
    assert "namespace" not in flat["input"][0]

    streamed = "data: " + json.dumps(
        {
            "type": "response.output_item.done",
            "item": {
                "type": "function_call",
                "name": "mcp__wenjin__list_projects",
                "arguments": "{}",
            },
        }
    )
    restored = json.loads(restore_namespace_event(streamed, mapping)[6:])
    assert restored["item"]["namespace"] == "mcp__wenjin"
    assert restored["item"]["name"] == "list_projects"


def test_export_standalone_plugin_repo(tmp_path):
    preview_res = export_plugin_packages(tmp_path / "preview")
    preview_dir, preview_zip = preview_res.repo_dir, preview_res.repo_zip
    assert preview_res.mode == "preview"
    assert preview_res.openai_plugin_zip is None and preview_res.workbuddy_connector_zip is None
    assert preview_zip.stat().st_size < 50_000
    for doc in ("README.md", "PRIVACY.md", "TERMS.md", "SUPPORT.md"):
        assert (preview_dir / doc).is_file()
    assert (preview_dir / "workbuddy/jinjin/SKILL.md").is_file()
    assert (preview_dir / "workbuddy/connector/connector-meta.json").is_file()
    assert (preview_dir / "workbuddy/connector/mcp.json").is_file()
    assert (preview_dir / "workbuddy/connector/icon.svg").is_file()
    preview_manifest = json.loads(
        (preview_dir / "plugins/wenjin-preview/.codex-plugin/plugin.json").read_text("utf-8")
    )
    assert "mcpServers" not in preview_manifest
    assert preview_manifest["author"]["name"] == "桂子问津"
    assert preview_manifest["interface"]["developerName"] == "桂子问津"
    assert preview_manifest["interface"]["capabilities"] == ["Read", "Write", "Interactive"]

    prod_res = export_plugin_packages(
        tmp_path / "prod",
        mcp_url="https://learn.example.org/mcp",
        metadata=PublisherMetadata(
            author_name="桂子问津团队",
            developer_name="桂子问津",
            support_email="support@example.org",
        ),
    )
    prod_dir, prod_zip = prod_res.repo_dir, prod_res.repo_zip
    assert prod_res.mode == "production" and not prod_res.warnings
    assert prod_zip.stat().st_size < 50_000
    assert prod_res.openai_plugin_zip is not None and prod_res.workbuddy_connector_zip is not None
    assert prod_res.openai_plugin_zip.stat().st_size < 50_000
    assert prod_res.workbuddy_connector_zip.stat().st_size < 50_000

    # Verify flat-root OpenAI Plugin Directory package
    with ZipFile(prod_res.openai_plugin_zip) as zf:
        portable = json.loads(zf.read("plugin.json").decode("utf-8"))
        codex_m = json.loads(zf.read(".codex-plugin/plugin.json").decode("utf-8"))
        prod_mcp = json.loads(zf.read("mcp.json").decode("utf-8"))
    assert portable["$schema"] == OPENAI_PLUGIN_SCHEMA
    assert portable["name"] == "wenjin" and portable["mcpServers"] == "./mcp.json"
    assert portable["author"] == {
        "name": "桂子问津团队",
        "email": "support@example.org",
        "url": "https://learn.example.org",
    }
    iface = portable["extensions"]["com.openai"]["interface"]
    assert iface["developerName"] == "桂子问津"
    assert iface["websiteURL"] == "https://learn.example.org"
    assert iface["supportURL"] == "https://learn.example.org/support"
    assert iface["privacyPolicyURL"] == "https://learn.example.org/privacy"
    assert iface["termsOfServiceURL"] == "https://learn.example.org/terms"
    assert codex_m["interface"]["privacyPolicyURL"] == "https://learn.example.org/privacy"
    assert prod_mcp["mcpServers"]["wenjin"]["url"] == "https://learn.example.org/mcp"
    auth = prod_mcp["mcpServers"]["wenjin"]["extensions"]["com.openai"]["auth"]
    assert auth["client"] == {"mode": "dcr"}
    assert auth["registrationUrl"] == "https://learn.example.org/oauth/register"
    assert auth["authorizationUrl"] == "https://learn.example.org/oauth/authorize"
    assert auth["tokenUrl"] == "https://learn.example.org/oauth/token"
    assert auth["baseScopes"] == ["wenjin.read", "wenjin.write"]

    # Verify flat-root WorkBuddy Connector package
    with ZipFile(prod_res.workbuddy_connector_zip) as zf:
        assert "connector-meta.json" in zf.namelist()
        assert "mcp.json" in zf.namelist()
        assert "icon.svg" in zf.namelist()
        assert "skills/jinjin/SKILL.md" in zf.namelist()
        wb_meta = json.loads(zf.read("connector-meta.json").decode("utf-8"))
        wb_mcp = json.loads(zf.read("mcp.json").decode("utf-8"))
    assert wb_meta["type"] == "mcp" and wb_meta["auth_mode"] == "server-side"
    assert wb_meta["minWorkbuddyVersion"] == "4.24.0"
    assert wb_meta["description_zh"] and wb_meta["examples_zh"] and wb_meta["examples_en"]
    for archive, entry, key in [
        (prod_res.workbuddy_connector_zip, "connector-meta.json", "examples_zh"),
        (prod_res.workbuddy_connector_zip, "connector-meta.json", "examples_en"),
        (prod_res.workbuddy_connector_zip, "connector-meta.json", "minWorkbuddyVersion"),
        (prod_res.workbuddy_connector_zip, "connector-meta.json", "description_zh"),
        (prod_res.openai_plugin_zip, ".codex-plugin/plugin.json", "version"),
        (prod_res.openai_plugin_zip, "mcp.json", "registrationUrl"),
    ]:
        bad = tmp_path / f"missing-{key}.zip"
        with ZipFile(archive) as src, ZipFile(bad, "w") as dst:
            for name in src.namelist():
                data = src.read(name)
                if name == entry:
                    fields = json.loads(data)
                    if entry == "mcp.json":
                        del fields["mcpServers"]["wenjin"]["extensions"]["com.openai"]["auth"][key]
                    else:
                        del fields[key]
                    data = json.dumps(fields).encode()
                dst.writestr(name, data)
        with pytest.raises(ValueError, match="WorkBuddy|OpenAI"):
            validate_store_packages(
                openai_zip=bad
                if archive == prod_res.openai_plugin_zip
                else prod_res.openai_plugin_zip,
                workbuddy_zip=bad
                if archive == prod_res.workbuddy_connector_zip
                else prod_res.workbuddy_connector_zip,
                mcp_url="https://learn.example.org/mcp",
            )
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

    # Backwards-compatible tuple return & template check
    compat_dir, compat_zip = export_plugin_repo(
        tmp_path / "compat", mcp_url="https://learn.example.org/mcp"
    )
    assert compat_dir.is_dir() and compat_zip.is_file()
    wb_cfg = json.loads((prod_dir / "workbuddy/connector-oauth.template.json").read_text("utf-8"))
    assert wb_cfg["data"]["mcp_oauth"]["server_url"] == "https://learn.example.org/mcp"

    # Explicit IP URL warns about store domain preference without blocking staging export
    ip_res = export_plugin_packages(tmp_path / "ip", mcp_url="https://47.111.38.174/mcp")
    assert any("公网 IP" in w for w in ip_res.warnings)
    assert ip_res.openai_plugin_zip and ip_res.workbuddy_connector_zip

    # Validation guards reject insecure or non-compliant inputs
    with pytest.raises(ValueError):
        export_plugin_repo(tmp_path / "bad-http", mcp_url="http://learn.example.org/mcp")
    with pytest.raises(ValueError):
        export_plugin_repo(tmp_path / "bad-local", mcp_url="https://localhost/mcp")
    with pytest.raises(ValueError):
        export_plugin_packages(
            tmp_path / "bad-dev",
            mcp_url="https://learn.example.org/mcp",
            metadata=PublisherMetadata(developer_name="x" * 81),
        )
    with pytest.raises(ValueError):
        export_plugin_packages(
            tmp_path / "bad-email",
            mcp_url="https://learn.example.org/mcp",
            metadata=PublisherMetadata(support_email="not-an-email"),
        )
    with pytest.raises(ValueError):
        validate_store_packages(
            openai_zip=prod_res.openai_plugin_zip,
            workbuddy_zip=prod_res.workbuddy_connector_zip,
            mcp_url="https://other.example.org/mcp",
        )


@pytest.mark.parametrize("platform", ["codex", "workbuddy"])
def test_preserve_existing_skill(tmp_path, platform):
    custom = tmp_path / "jinjin/SKILL.md"
    custom.parent.mkdir()
    custom.write_bytes(b"custom")
    with pytest.raises(FileExistsError):
        install(platform, tmp_path)
    assert custom.read_bytes() == b"custom"
    assert list(custom.parent.iterdir()) == [custom]
