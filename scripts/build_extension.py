"""Builds the Claude desktop extension: dist/resonance.mcpb (YAS-32).

    python scripts/build_extension.py

The file is a zip with the manifest and only the code the server needs. The Claude app installs Python and
the packages below the first time it starts. No data, keys or profiles go in.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULES = ("__init__", "assistant", "checker", "config", "deadlines", "mcp_server", "models", "pricing", "socialfetch", "store")
FILES = [f"resonance/{m}.py" for m in MODULES] + ["resonance/prompts/assistant_rules.txt", "resonance/prompts/assistant_brief.txt", "LICENSE"]
# Exact versions, so an install months from now gets what was tested.
PACKAGES = ("mcp==2.4.1", "httpx==0.28.1", "pydantic==2.14.3")


def build(out: Path) -> Path:
    manifest = json.loads((ROOT / "extension/manifest.json").read_text(encoding="utf-8"))
    project = (f'[project]\nname = "resonance-extension"\nversion = "{manifest["version"]}"\n'
               f'requires-python = ">=3.11"\ndependencies = {json.dumps(list(PACKAGES))}\n')
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, indent=2))
        z.writestr("pyproject.toml", project)
        z.writestr("server.py", "from resonance.mcp_server import main\n\nmain()\n")
        for name in FILES:
            z.write(ROOT / name, name)
    return out


if __name__ == "__main__":
    made = build(ROOT / "dist/resonance.mcpb")
    print(f"{made} ({made.stat().st_size // 1024} KB)")
