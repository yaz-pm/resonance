"""The installable file (YAS-32)."""

import asyncio
import importlib.util
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

from resonance.assistant import Assistant
from resonance.mcp_server import build as build_server

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("build_extension", ROOT / "scripts/build_extension.py")
build_extension = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_extension)


def test_the_file_holds_only_what_the_server_needs(tmp_path):
    with zipfile.ZipFile(build_extension.build(tmp_path / "r.mcpb")) as z:
        assert set(z.namelist()) == {"manifest.json", "pyproject.toml", "server.py", *build_extension.FILES}


def test_the_manifest_lists_the_servers_tools(tmp_path):
    from mcp import Client

    async def names():
        async with Client(build_server(Assistant(tmp_path))) as c:
            return {t.name for t in (await c.list_tools()).tools}

    manifest = json.loads((ROOT / "extension/manifest.json").read_text())
    assert {t["name"] for t in manifest["tools"]} == asyncio.run(names())
    assert manifest["user_config"]["socialfetch_key"]["sensitive"] and manifest["compatibility"]["platforms"] == ["darwin"]


def test_the_unpacked_code_starts_on_its_own(tmp_path):
    with zipfile.ZipFile(build_extension.build(tmp_path / "r.mcpb")) as z:
        z.extractall(tmp_path / "app")
    code = "import resonance.mcp_server as m; print(m.__file__)"
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    done = subprocess.run([sys.executable, "-c", code], cwd=tmp_path / "app", env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert str(tmp_path / "app") in str(Path(done.stdout.strip()).resolve()) or "app/resonance" in done.stdout
