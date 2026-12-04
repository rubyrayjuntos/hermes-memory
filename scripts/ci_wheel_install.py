#!/usr/bin/env python3
"""Build a wheel in one venv and install it in another.

The build venv has ``build`` and nothing else from this project. The install
venv starts empty and receives only ``pip install <wheel>`` (not an editable
install). The smoke imports from that venv with the repo off ``PYTHONPATH``
and does not open a database connection.

Prints ``wheel_install_seconds=`` from this process's own clock.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SMOKE_DSN = "postgresql://127.0.0.1:1/hermes_ci_wheel"

SMOKE = r"""
import json
import os
import sys
from pathlib import Path

import hermes_memory

installed = Path(hermes_memory.__file__).resolve()
if "site-packages" not in installed.parts:
    raise SystemExit("import is not the installed wheel: " + str(installed))

providers = []

class Context:
    def register_memory_provider(self, provider):
        providers.append(provider)

hermes_memory.register(Context())
if len(providers) != 1 or type(providers[0]).__name__ != "HybridAgeMemoryProvider":
    raise SystemExit("provider registration failed")

import importlib.metadata as md

entry_points = {ep.name: ep.value for ep in md.entry_points(group="hermes_agent.memory_providers")}
if entry_points.get("hybrid-age") != "hermes_memory:register":
    raise SystemExit("provider entry point mismatch")
scripts = {ep.name for ep in md.entry_points(group="console_scripts")}
needed = {"hermes-memory-install", "hermes-memory-uninstall", "hermes-memory-verify", "hermes-memory-migrate"}
missing = needed - scripts
if missing:
    raise SystemExit("missing console scripts: " + ",".join(sorted(missing)))

info_path = installed.parent / "_bundle" / "build_info.json"
info = json.loads(info_path.read_text(encoding="utf-8"))
sha = str(info.get("sha", ""))
if sha in ("", "unknown"):
    raise SystemExit("wheel has no commit id")
if os.environ.get("CI") == "true" and info.get("dirty"):
    raise SystemExit("refusing a dirty wheel on CI")
print("PASS wheel install", hermes_memory.__version__, "sha=" + sha[:12], "dirty=" + str(bool(info.get("dirty"))))
"""


def install_env(work: Path) -> dict[str, str]:
    """Smoke environment: disposable home, no inherited Python path, no connection."""
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    home = work / "home"
    hermes_home = home / ".hermes"
    hermes_home.mkdir(parents=True, exist_ok=True)
    env["HOME"] = str(home)
    env["HERMES_HOME"] = str(hermes_home)
    env["HYBRID_AGE_DSN"] = SMOKE_DSN
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    env["PYTHONNOUSERSITE"] = "1"
    return env


def assess_build_info(info: dict, *, ci: bool) -> None:
    """Fail closed on a wheel that cannot be pinned. Dirty fails only on CI."""
    sha = str(info.get("sha", ""))
    if sha in ("", "unknown"):
        raise ValueError("wheel has no commit id")
    if ci and info.get("dirty"):
        raise ValueError("refusing a dirty wheel on CI")


def _run(argv: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None) -> None:
    print("RUN " + " ".join(argv[:6]), flush=True)
    subprocess.run(argv, cwd=cwd, env=env, check=True)


def build_and_install(root: Path = ROOT, *, runner=_run) -> Path:
    """Return the wheel copied into ``root / dist`` after the clean install smoke."""
    started = time.perf_counter()
    work = Path(tempfile.mkdtemp(prefix="hm-wheel-"))
    try:
        build_venv = work / "build"
        install_venv = work / "install"
        runner([sys.executable, "-m", "venv", str(build_venv)])
        build_py = build_venv / "bin" / "python"
        runner([str(build_py), "-m", "pip", "install", "build"])
        wheel_dir = work / "wheels"
        runner([str(build_py), "-m", "build", "--wheel", "--outdir", str(wheel_dir)], cwd=root)
        wheels = sorted(wheel_dir.glob("*.whl"))
        if len(wheels) != 1:
            raise RuntimeError(f"expected one wheel, found {len(wheels)}")
        runner([sys.executable, "-m", "venv", str(install_venv)])
        install_py = install_venv / "bin" / "python"
        runner([str(install_py), "-m", "pip", "install", str(wheels[0])])
        runner([str(install_py), "-c", SMOKE], cwd=work, env=install_env(work))
        dest_dir = root / "dist"
        dest_dir.mkdir(exist_ok=True)
        for old in dest_dir.glob("*.whl"):
            old.unlink()
        dest = dest_dir / wheels[0].name
        shutil.copy2(wheels[0], dest)
        if dest.read_bytes() != wheels[0].read_bytes():
            raise RuntimeError("copied wheel does not match the installed wheel")
        elapsed = time.perf_counter() - started
        print(f"WHEEL {dest}")
        print(f"wheel_install_seconds={elapsed:.1f}")
        return dest
    finally:
        shutil.rmtree(work, ignore_errors=True)
        for rel in ("src/hermes_memory/_bundle", "hermes_memory.egg-info", "src/hermes_memory.egg-info"):
            generated = root / rel
            if generated.is_dir():
                shutil.rmtree(generated, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    del argv
    try:
        build_and_install()
    except (subprocess.CalledProcessError, OSError, RuntimeError, ValueError) as exc:
        print(f"FAIL wheel install: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
