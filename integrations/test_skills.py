"""Exercise package contents and safe, repeatable local installation."""

from zipfile import ZipFile

import pytest
import yaml

from integrations.build_skills import build, install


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
    assert "不要要求学习者说出 MCP" in bodies[0]


@pytest.mark.parametrize("platform", ["codex", "workbuddy"])
def test_preserve_existing_skill(tmp_path, platform):
    custom = tmp_path / "jinjin/SKILL.md"
    custom.parent.mkdir()
    custom.write_bytes(b"custom")
    with pytest.raises(FileExistsError):
        install(platform, tmp_path)
    assert custom.read_bytes() == b"custom"
    assert list(custom.parent.iterdir()) == [custom]
