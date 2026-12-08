"""First-time setup: conda, the Bactopia environment and the QualiBact thresholds.

The same steps run from the interface (a background job) and from install.sh
(`python3 -m bui.setup`, in the foreground).
"""
from __future__ import annotations

import os
import platform
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from . import env, jobs, qualibact

ENV_NAME = os.environ.get("BACTOPIA_UI_ENV_NAME", "bactopia")
# conda installed by this interface when the machine has none
MANAGED = env.HOME / ".local" / "share" / "bactopia-gui" / "miniforge3"
MINIFORGE_URL = "https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-{os}-{arch}.sh"
CONDA_HOMES = ["miniforge3", "mambaforge", "miniconda3", "anaconda3"]


def find_conda() -> Path | None:
    cands = [os.environ.get("CONDA_EXE"), shutil.which("conda"), shutil.which("mamba")]
    cands += [str(env.HOME / d / "bin" / "conda") for d in CONDA_HOMES] + [str(MANAGED / "bin" / "conda")]
    for c in cands:
        if c and Path(c).is_file() and os.access(c, os.X_OK):
            return Path(c)
    return None


def refresh() -> None:
    """Forget cached lookups so a finished install is seen without restarting the server."""
    from . import runs
    for f in (env.bactopia_env, env.bactopia_share, env.versions, runs._catalog):
        f.cache_clear()


def status() -> dict:
    from . import runs
    if not env.bactopia_env() or not env.versions().get("bactopia") or not runs._catalog():
        refresh()
    conda, prefix = find_conda(), env.bactopia_env()
    qb = qualibact.meta() if qualibact.THRESHOLDS.exists() else {}
    running = [j for j in jobs.running_jobs("setup")]
    last = jobs.list_jobs("setup")[:1]
    items = [
        {"id": "conda", "name": "Conda", "ok": bool(conda or prefix),
         "detail": str(conda) if conda else ("not needed: Bactopia was found" if prefix else "not found"),
         "action": "Miniforge is downloaded from conda-forge and installed in " + str(MANAGED)},
        {"id": "bactopia", "name": "Bactopia environment", "ok": bool(prefix),
         "detail": (f"{prefix} (Bactopia {env.versions().get('bactopia') or '?'})" if prefix else "not found"),
         "action": f"conda create -n {ENV_NAME} -c conda-forge -c bioconda bactopia"},
        {"id": "qualibact", "name": "QualiBact thresholds", "ok": bool(qb),
         "detail": (f"{qb.get('species_count')} species, downloaded {qb.get('downloaded')}" if qb else "not found"),
         "action": "downloaded from " + qualibact.BASE_URL},
    ]
    profile = env.load_config().get("profile") or "docker"
    if profile == "docker":
        # needs administrator rights, so the interface only reports it
        items.append({"id": "docker", "name": "Docker", "ok": env.docker_ok(), "manual": True,
                      "detail": "running", "action": "not running or not installed. Install Docker yourself "
                      "(https://docs.docker.com/engine/install/) or choose another execution profile under Settings."})
    return {"items": items, "ready": all(i["ok"] for i in items if not i.get("manual")),
            "job": running[0]["id"] if running else None,
            "last_job": last[0]["id"] if last else None,
            "last_status": last[0]["status"] if last else None}


def plan() -> list[dict]:
    """Steps for whatever is missing."""
    steps, conda, prefix = [], find_conda(), env.bactopia_env()
    if not prefix:
        if not conda:
            if platform.system() != "Linux":
                raise RuntimeError("Automatic conda installation is supported on Linux only; install Miniforge "
                                   "(https://conda-forge.org/download/) and try again")
            url = MINIFORGE_URL.format(os="Linux", arch=platform.machine())
            MANAGED.parent.mkdir(parents=True, exist_ok=True)
            inst = MANAGED.parent / "Miniforge3.sh"
            fetch = (["curl", "-fL", "--retry", "3", "-o", str(inst), url] if shutil.which("curl")
                     else ["wget", "-O", str(inst), url])
            steps.append({"name": "Download Miniforge (conda)", "cmd": fetch})
            # the release publishes a .sha256 next to each installer
            sums = (f"curl -fsSL {shlex.quote(url + '.sha256')}" if shutil.which("curl")
                    else f"wget -qO- {shlex.quote(url + '.sha256')}")
            steps.append({"name": "Check the installer's SHA-256", "cmd": ["bash", "-c",
                          f"want=$({sums} | cut -d' ' -f1); got=$(sha256sum {shlex.quote(str(inst))} | cut -d' ' -f1); "
                          'echo "expected $want"; echo "got      $got"; [ -n "$want" ] && [ "$want" = "$got" ]']})
            # -b: no questions, does not edit shell start-up files
            steps.append({"name": "Install Miniforge", "cmd": ["bash", str(inst), "-b", "-p", str(MANAGED)]})
            conda = MANAGED / "bin" / "conda"
        steps.append({"name": f"Create the '{ENV_NAME}' conda environment with Bactopia",
                      "cmd": [str(conda), "create", "-y", "-n", ENV_NAME, "-c", "conda-forge", "-c", "bioconda",
                              "bactopia"]})
    if not qualibact.THRESHOLDS.exists():
        steps.append({"name": "Download the QualiBact thresholds", "cwd": str(env.APP_DIR),
                      "cmd": [sys.executable, "-c", "from bui import qualibact; print(qualibact.update())"]})
    return steps


def install() -> dict:
    if jobs.running_jobs("setup"):
        raise ValueError("Setup is already running")
    steps = plan()
    if not steps:
        raise ValueError("Everything is installed already")
    return jobs.create_job("setup", "Setup", steps, {})


def main() -> int:
    steps = plan()
    if not steps:
        print("Everything is installed already.")
    for i, st in enumerate(steps, 1):
        print(f"\n[{i}/{len(steps)}] {st['name']}\n$ {shlex.join(st['cmd'])}", flush=True)
        rc = subprocess.run(st["cmd"], cwd=st.get("cwd")).returncode
        if rc:
            print(f"ERROR: step failed (exit code {rc})", file=sys.stderr)
            return rc
    refresh()
    for it in status()["items"]:
        print(f"{'ok     ' if it['ok'] else 'MISSING'} {it['name']}: {it['detail']}")
    return 0 if status()["ready"] else 1


if __name__ == "__main__":
    sys.exit(main())
