"""Build the standalone local marketplace without bundling the Wenjin application."""

import json
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parent
CATALOG = ".agents/plugins/marketplace.json"
PLUGIN = "plugins/wenjin-preview"
MANIFEST = f"{PLUGIN}/.codex-plugin/plugin.json"
SKILL = f"{PLUGIN}/skills/jinjin/SKILL.md"
INTERFACE = f"{PLUGIN}/skills/jinjin/agents/openai.yaml"
LOGO = f"{PLUGIN}/assets/wenjin.png"


def build() -> Path:
    # Explicit allowlist keeps user data, local settings and caches out of the ZIP.
    files = {
        name: (ROOT / name).read_bytes() for name in (CATALOG, MANIFEST, SKILL, INTERFACE, LOGO)
    }
    for name, encoding in (("Add-Wenjin.cmd", "ascii"), ("START.txt", "utf-8-sig")):
        text = (ROOT / name).read_text(encoding="utf-8")
        files[name] = text.replace("\n", "\r\n").encode(encoding)
    catalog = json.loads(files[CATALOG])
    manifest = json.loads(files[MANIFEST])
    (entry,) = catalog["plugins"]
    if (
        catalog["name"] != "wenjin-lab"
        or entry["name"] != manifest["name"]
        or entry["source"] != {"source": "local", "path": f"./{PLUGIN}"}
        or manifest["name"] != "wenjin-preview"
        or manifest["skills"] != "./skills/"
        or not re.fullmatch(r"\d+\.\d+\.\d+", manifest["version"])
    ):
        raise ValueError("Expected one versioned local Wenjin preview plugin")
    for key in ("composerIcon", "logo"):
        if manifest["interface"][key] != "./assets/wenjin.png":
            raise ValueError(f"Unpackaged asset for {key}")
    output = ROOT.parents[1] / "artifacts" / f"wenjin-lab-{manifest['version']}.zip"
    output.parent.mkdir(exist_ok=True)
    with ZipFile(output, "w") as package:
        for name, content in files.items():
            package.writestr(ZipInfo(name), content, compress_type=ZIP_DEFLATED)
    with ZipFile(output) as package:
        if package.testzip() is not None or set(package.namelist()) != files.keys():
            raise ValueError("Unexpected or corrupt marketplace ZIP")
    return output


if __name__ == "__main__":
    target = build()
    print(f"{target} ({target.stat().st_size} bytes)")
