"""Exercise package contents and safe, repeatable local installation."""

import json
from zipfile import ZipFile

import pytest
import yaml

from integrations.build_skills import build, install
from integrations.check_clients import flatten_namespace_request, restore_namespace_event
from integrations.export_plugin_repo import export as export_plugin_repo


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
    assert "get_mistakes" in bodies[0]
    assert "update_learning_profile" in bodies[0]
    assert "get_learning_session" in bodies[0]
    assert "save_learning_session" in bodies[0]
    assert "clear_learning_session" in bodies[0]
    assert "list_mcp_resources" in bodies[0]
    assert "不要要求学习者说出 MCP" in bodies[0]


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

    streamed = (
        "data: "
        + json.dumps(
            {
                "type": "response.output_item.done",
                "item": {
                    "type": "function_call",
                    "name": "mcp__wenjin__list_projects",
                    "arguments": "{}",
                },
            }
        )
    )
    restored = json.loads(restore_namespace_event(streamed, mapping)[6:])
    assert restored["item"]["namespace"] == "mcp__wenjin"
    assert restored["item"]["name"] == "list_projects"


def test_export_standalone_plugin_repo(tmp_path):
    preview_dir, preview_zip = export_plugin_repo(tmp_path / "preview")
    assert preview_zip.stat().st_size < 50_000
    assert (preview_dir / "PRIVACY.md").is_file()
    assert (preview_dir / "workbuddy/jinjin/SKILL.md").is_file()
    preview_manifest = json.loads(
        (preview_dir / "plugins/wenjin-preview/.codex-plugin/plugin.json").read_text("utf-8")
    )
    assert "mcpServers" not in preview_manifest

    prod_dir, prod_zip = export_plugin_repo(
        tmp_path / "prod", mcp_url="https://learn.example.org/mcp"
    )
    assert prod_zip.stat().st_size < 50_000
    prod_manifest = json.loads(
        (prod_dir / "plugins/wenjin/.codex-plugin/plugin.json").read_text("utf-8")
    )
    assert prod_manifest["name"] == "wenjin" and prod_manifest["mcpServers"] == "./mcp.json"
    prod_mcp = json.loads((prod_dir / "plugins/wenjin/mcp.json").read_text("utf-8"))
    assert prod_mcp["mcpServers"]["wenjin"]["url"] == "https://learn.example.org/mcp"
    wb_cfg = json.loads((prod_dir / "workbuddy/connector-oauth.template.json").read_text("utf-8"))
    assert wb_cfg["data"]["mcp_oauth"]["server_url"] == "https://learn.example.org/mcp"

    with pytest.raises(ValueError):
        export_plugin_repo(tmp_path / "bad", mcp_url="http://learn.example.org/mcp")


@pytest.mark.parametrize("platform", ["codex", "workbuddy"])
def test_preserve_existing_skill(tmp_path, platform):
    custom = tmp_path / "jinjin/SKILL.md"
    custom.parent.mkdir()
    custom.write_bytes(b"custom")
    with pytest.raises(FileExistsError):
        install(platform, tmp_path)
    assert custom.read_bytes() == b"custom"
    assert list(custom.parent.iterdir()) == [custom]
