"""Build two offline Jinjin skill archives from the same teaching instructions."""

import argparse
import json
import os
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import yaml

ROOT = Path(__file__).resolve().parent
PLUGIN = ROOT / "codex/plugins/wenjin-preview"
SKILL = PLUGIN / "skills/jinjin"
OUTPUT = ROOT.parent / "artifacts"
PLATFORMS = ("codex", "workbuddy")


def packages():
    manifest = json.loads((PLUGIN / ".codex-plugin/plugin.json").read_text("utf-8"))
    source = (SKILL / "SKILL.md").read_text("utf-8")
    start, header, body = source.split("---\n", 2)
    meta = yaml.safe_load(header)
    if start or meta["name"] != SKILL.name or not body.strip():
        raise ValueError("Invalid Jinjin source")
    ui = (SKILL / "agents/openai.yaml").read_text("utf-8")
    interface = yaml.safe_load(ui)["interface"]
    wb = {
        **meta,
        "display_name": interface["display_name"],
        "display_name_en": "Wenjin Tutor",
        "description_zh": interface["short_description"],
        "description_en": "Learn one concept, teach it back and try a fresh problem with Jinjin.",
        "version": manifest["version"],
        "author": "桂子问津",
        "examples_zh": manifest["interface"]["defaultPrompt"],
        "examples_en": [
            "Help me learn linear equations. Wait for my attempt.",
            "Let me teach you recursion. Ask one question at a time.",
            "Give me a fresh problem based on my notes.",
        ],
    }
    wb_header = yaml.safe_dump(wb, allow_unicode=True, sort_keys=False, width=200)
    return manifest["version"], {
        "codex": {"SKILL.md": source, "agents/openai.yaml": ui},
        "workbuddy": {"SKILL.md": f"---\n{wb_header}---\n{body}"},
    }


def build(output=OUTPUT):
    version, files = packages()
    output.mkdir(exist_ok=True, parents=True)
    archives = {}
    for platform, contents in files.items():
        path = output / f"wenjin-{platform}-skill-{version}.zip"
        with ZipFile(path, "w") as archive:
            for name, text in contents.items():
                archive.writestr(ZipInfo(f"jinjin/{name}"), text.encode(), ZIP_DEFLATED)
        archives[platform] = path
    return archives


def install(platform, skills_root):
    # Install the exact built files. Never merge into an unrelated local skill.
    target = skills_root / SKILL.name
    _, files = packages()
    expected = files[platform]
    if target.exists():
        if all(
            (target / name).is_file() and (target / name).read_bytes() == text.encode()
            for name, text in expected.items()
        ):
            return target
        raise FileExistsError(f"Refusing to change existing skill at {target}")
    target.mkdir(parents=True)
    for name, text in expected.items():
        path = target / name
        path.parent.mkdir(exist_ok=True)
        with path.open("xb") as stream:
            stream.write(text.encode())
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", choices=PLATFORMS)
    args = parser.parse_args()
    if args.install:
        home = (
            Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
            if args.install == "codex"
            else Path.home() / ".workbuddy"
        )
        print(install(args.install, home / "skills"))
    else:
        for archive in build().values():
            print(archive, archive.stat().st_size)
