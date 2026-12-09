"""Locate the Bactopia installation and describe the host system."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

from . import __version__

APP_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = APP_DIR / "data"
JOBS_DIR = DATA_DIR / "jobs"
CONFIG_FILE = DATA_DIR / "config.json"
HOME = Path.home()

DEFAULT_CONFIG = {
    "db_root": str(HOME / "bactopia_databases"),
    "links": {},
    "last_browse": str(HOME),
    "results_root": str(HOME / "bactopia_results"),
    "cpus": None,
    "mem_gb": None,
    "profile": "docker",
    "bactry_url": "",
}


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_FILE.exists():
        try:
            cfg.update(json.loads(CONFIG_FILE.read_text()))
        except (OSError, ValueError):
            pass
    return cfg


def save_config(cfg: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False))
    tmp.replace(CONFIG_FILE)


@lru_cache(maxsize=1)
def bactopia_env() -> Path | None:
    """Return the conda environment prefix that holds Bactopia."""
    override = os.environ.get("BACTOPIA_UI_ENV")
    candidates = [Path(override)] if override else []
    name = os.environ.get("BACTOPIA_UI_ENV_NAME", "bactopia")
    candidates += [HOME / d / "envs" / name for d in ("miniconda3", "mambaforge", "miniforge3", "anaconda3")]
    # conda installed by the interface's own setup (bui/setup.py)
    candidates.append(HOME / ".local" / "share" / "bactopia-gui" / "miniforge3" / "envs" / name)
    for c in candidates:
        if (c / "bin" / "bactopia").exists():
            return c
    found = shutil.which("bactopia")
    if found:
        return Path(found).resolve().parent.parent
    return None


@lru_cache(maxsize=1)
def bactopia_share() -> Path | None:
    """Directory with the Bactopia Nextflow source (main.nf, modules/, catalog.json)."""
    env = bactopia_env()
    if not env:
        return None
    hits = sorted((env / "share").glob("bactopia-*"))
    hits = [h for h in hits if (h / "main.nf").exists()]
    return hits[-1] if hits else None


def tool_env() -> dict:
    """Environment for subprocesses: Bactopia's bin directory first on PATH."""
    env = dict(os.environ)
    prefix = bactopia_env()
    if prefix:
        env["PATH"] = f"{prefix / 'bin'}:{env.get('PATH', '')}"
        env["CONDA_PREFIX"] = str(prefix)
        # Nextflow honours JAVA_CMD/JAVA_HOME before PATH; an inherited value from another
        # conda environment points it at an incompatible Java.
        env.pop("JAVA_CMD", None)
        jvm = prefix / "lib" / "jvm"
        if (jvm / "bin" / "java").exists():
            env["JAVA_HOME"] = str(jvm)
        else:
            env.pop("JAVA_HOME", None)
    env["NXF_ANSI_LOG"] = "false"
    return env


def _run(cmd: list[str], timeout: int = 20) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=tool_env())
        return (out.stdout + out.stderr).strip()
    except (OSError, subprocess.SubprocessError):
        return ""


@lru_cache(maxsize=1)
def versions() -> dict:
    v = {"bactopia": None, "nextflow": None, "docker": None}
    out = _run(["bactopia", "--version"])
    m = re.search(r"bactopia\s+([\d.]+)", out)
    v["bactopia"] = m.group(1) if m else None
    out = _run(["nextflow", "-version"], timeout=90)
    m = re.search(r"version\s+([\d.]+)", out)
    v["nextflow"] = m.group(1) if m else None
    out = _run(["docker", "--version"])
    m = re.search(r"version\s+([\w.\-]+)", out)
    v["docker"] = m.group(1) if m else None
    return v


def docker_ok() -> bool:
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def mem_total_gb() -> int:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return int(int(line.split()[1]) / 1024 / 1024)
    except OSError:
        pass
    return 0


def disk_free(path: str | Path) -> dict:
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    u = shutil.disk_usage(p)
    return {"path": str(p), "free": u.free, "total": u.total}


def system_info() -> dict:
    cfg = load_config()
    return {
        "home": str(HOME),
        "cpus": os.cpu_count() or 1,
        "mem_gb": mem_total_gb(),
        "versions": versions(),
        "docker_ok": docker_ok(),
        "bactopia_env": str(bactopia_env()) if bactopia_env() else None,
        "bactopia_share": str(bactopia_share()) if bactopia_share() else None,
        "db_root": cfg["db_root"],
        "disk": disk_free(cfg["db_root"]),
        "last_browse": cfg.get("last_browse", str(HOME)),
        "results_root": cfg["results_root"],
        "settings": {
            "cpus": cfg.get("cpus") or max(1, (os.cpu_count() or 2) - 2),
            "mem_gb": cfg.get("mem_gb") or max(4, mem_total_gb() - 3),
            "profile": cfg.get("profile") or "docker",
            "bactry_url": cfg.get("bactry_url") or "",
        },
        "ui_version": __version__,
    }


def clean_url(value) -> str:
    """An http(s) address typed by the user, or "" to clear it."""
    from urllib.parse import urlsplit
    url = str(value or "").strip()
    if not url:
        return ""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or any(c in url for c in " \"'<>\\"):
        raise ValueError("Enter an address that starts with http:// or https://")
    return url


def update_settings(body: dict) -> dict:
    """Save machine-level settings (resources, profile, results folder)."""
    cfg = load_config()
    if "cpus" in body:
        cfg["cpus"] = min(max(1, int(body["cpus"])), os.cpu_count() or 1)
    if "mem_gb" in body:
        cfg["mem_gb"] = max(2, int(body["mem_gb"]))
    if "profile" in body:
        if body["profile"] not in ("docker", "singularity", "apptainer", "conda"):
            raise ValueError("Invalid execution profile")
        cfg["profile"] = body["profile"]
    if "bactry_url" in body:
        cfg["bactry_url"] = clean_url(body["bactry_url"])
    if "results_root" in body:
        p = Path(str(body["results_root"])).expanduser()
        if not p.is_absolute():
            raise ValueError("Enter an absolute path")
        p.mkdir(parents=True, exist_ok=True)
        cfg["results_root"] = str(p.resolve())
    save_config(cfg)
    return system_info()
