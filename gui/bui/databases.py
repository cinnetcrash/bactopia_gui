"""Database registry: status, install, link to an existing copy, delete.

Install commands mirror the download processes shipped with Bactopia
(modules/<tool>/download/main.nf) and run in the same containers, so a database
installed here is the one the matching Bactopia Tool expects.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import jobs
from .env import HOME, bactopia_share, disk_free, load_config, save_config

MARKER = ".bactopia_ui_installed.json"
REGISTRY_HOST = "quay.io"

# kind: "managed" = installable from the UI, "link" = user points to an existing copy,
#       "cache"   = fetched automatically by Bactopia on first run.
DATABASES = [
    {
        "id": "core", "kind": "cache", "name": "Core datasets",
        "what": "AMRFinderPlus and PubMLST databases, Mash (RefSeq) sketches and Sourmash (GTDB) signatures.",
        "used_by": "Main analysis (AMR, MLST, species guess)", "param": None,
        "size_hint": "Downloaded automatically by the first analysis",
    },
    {
        "id": "bakta-light", "kind": "managed", "name": "Bakta (light)",
        "what": "The small version of the Bakta annotation database.",
        "used_by": "Annotation with Bakta", "param": "bakta_db", "module": "bakta/download",
        "size_hint": "about 2 GB",
    },
    {
        "id": "bakta-full", "kind": "managed", "name": "Bakta (full)",
        "what": "The full Bakta annotation database; more detailed functional annotation.",
        "used_by": "Annotation with Bakta", "param": "bakta_db", "module": "bakta/download",
        "size_hint": "about 30 GB",
    },
    {
        "id": "checkm2", "kind": "managed", "name": "CheckM2",
        "what": "DIAMOND database for genome completeness and contamination estimates.",
        "used_by": "checkm2", "param": "checkm2_db", "module": "checkm2/download",
        "size_hint": "a few GB",
    },
    {
        "id": "gtdb", "kind": "managed", "name": "GTDB-Tk",
        "what": "GTDB reference data for genome-based species assignment.",
        "used_by": "gtdb", "param": "gtdb", "module": "gtdbtk/download",
        "size_hint": "very large; check free disk space before downloading",
    },
    {
        "id": "eggnog", "kind": "managed", "name": "eggNOG",
        "what": "eggNOG-mapper orthology and functional annotation data.",
        "used_by": "eggnog", "param": "eggnog_db", "module": "eggnog/download",
        "size_hint": "large; check free disk space before downloading",
    },
    {
        "id": "kraken2", "kind": "link", "name": "Kraken2",
        "what": "Taxonomic classification of reads. Bactopia does not download this database; point to an existing copy.",
        "used_by": "kraken2, bracken", "param": "kraken2_db",
        "size_hint": "folder or .tar.gz",
    },
    {
        "id": "sylph", "kind": "link", "name": "Sylph",
        "what": "Fast ANI-based profiling with Sylph. Point to an existing .syldb file.",
        "used_by": "sylph", "param": "sylph_db",
        "size_hint": "file",
    },
]
BY_ID = {d["id"]: d for d in DATABASES}

_size_cache: dict[str, tuple[float, int]] = {}


def _size(path: Path) -> int | None:
    key = str(path)
    now = time.time()
    if key in _size_cache and now - _size_cache[key][0] < 120:
        return _size_cache[key][1]
    try:
        out = subprocess.run(["du", "-sb", key], capture_output=True, text=True, timeout=45)
        size = int(out.stdout.split()[0])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None
    _size_cache[key] = (now, size)
    return size


def cache_dir() -> Path:
    base = os.environ.get("BACTOPIA_CACHEDIR") or str(HOME / ".bactopia")
    return Path(base) / "datasets"


def db_root() -> Path:
    return Path(load_config()["db_root"]).expanduser()


def managed_path(db_id: str) -> Path:
    return db_root() / db_id


def _module_file(module: str, name: str) -> str:
    share = bactopia_share()
    if not share:
        raise RuntimeError("Bactopia installation not found")
    return (share / "modules" / module / name).read_text()


def module_container(module: str) -> str:
    m = re.search(r'ext\.docker\s*=\s*"([^"]+)"', _module_file(module, "module.config"))
    if not m:
        raise RuntimeError(f"No container information found for {module}")
    return f"{REGISTRY_HOST}/{m.group(1)}"


def _install_script(db_id: str) -> str:
    """Shell commands run inside the container, with the destination mounted at /db."""
    if db_id in ("bakta-light", "bakta-full"):
        # Same database as "bakta_db download" (Bactopia's module), fetched with wget so that a
        # dropped connection resumes instead of failing; md5 is checked against the Zenodo record.
        tarball = "db-light.tar.xz" if db_id == "bakta-light" else "db.tar.xz"
        return (
            "set -e; rec=$(bakta_db list | grep zenodo | sort -V | tail -1 | sed 's/.*zenodo\\.//'); "
            'test -n "$rec"; echo "Zenodo record $rec"; '
            f'wget -c --tries=0 --retry-connrefused --waitretry=15 --read-timeout=90 --progress=dot:giga '
            f'"https://zenodo.org/records/$rec/files/{tarball}"; '
            f"want=$(curl -fsSL https://zenodo.org/api/records/$rec | python3 -c \"import sys,json; "
            f"print([f['checksum'] for f in json.load(sys.stdin)['files'] if f['key']=='{tarball}'][0].split(':')[1])\"); "
            f'have=$(md5sum {tarball} | cut -d" " -f1); echo "md5 expected $want, found $have"; test "$want" = "$have"; '
            f"bakta_db install --db-file {tarball} --output /db; rm -f {tarball}"
        )
    if db_id == "checkm2":
        src = _module_file("checkm2/download", "main.nf")
        zid = re.search(r"zenodo_id\s*=\s*(\d+)", src)
        md5 = re.search(r'checksum\s*=\s*"([0-9a-f]+)"', src)
        ver = re.search(r"db_version\s*=\s*(\d+)", src)
        if not (zid and md5 and ver):
            raise RuntimeError("Could not read the CheckM2 download details from the Bactopia module")
        url = f"https://zenodo.org/records/{zid.group(1)}/files/checkm2_database.tar.gz"
        v = ver.group(1)
        return (
            f"aria2c -c --checksum=md5={md5.group(1)} {url} && tar -xzf checkm2_database.tar.gz && "
            f'mv "$(find . -name "*.dmnd" | head -1)" checkm2_db_v{v}.dmnd && '
            f"rm -rf CheckM2_database checkm2_database.tar.gz && "
            f"if [ -f CONTENTS.json ]; then mv CONTENTS.json checkm2_db_v{v}.json; fi"
        )
    if db_id == "gtdb":
        return "export GTDBTK_DATA_PATH=/db && download-db.sh /db && gtdbtk check_install"
    if db_id == "eggnog":
        return "download_eggnog_data.py -y --data_dir /db"
    raise ValueError(f"'{db_id}' cannot be installed from the interface")


def _active_install(db_id: str) -> dict | None:
    for j in jobs.running_jobs("db-install"):
        if j["meta"].get("db_id") == db_id:
            return j
    return None


def status(db: dict, with_size: bool = True) -> dict:
    cfg = load_config()
    d = dict(db)
    d.pop("module", None)
    link = cfg.get("links", {}).get(db["id"])
    job = _active_install(db["id"])
    d.update({"state": "missing", "path": None, "size": None, "linked": False,
              "job_id": job["id"] if job else None, "deletable": False, "version": None})
    if db["kind"] == "cache":
        p = cache_dir()
        d["path"] = str(p)
        if p.exists() and any(p.iterdir()):
            d["state"] = "installed"
            d["deletable"] = True
    elif link:
        d["path"], d["linked"] = link, True
        d["state"] = "installed" if Path(link).exists() else "broken-link"
    elif db["kind"] == "managed":
        p = managed_path(db["id"])
        d["path"] = str(p)
        if job:
            d["state"] = "installing"
        elif (p / MARKER).exists():
            d["state"], d["deletable"] = "installed", True
            try:
                d["version"] = json.loads((p / MARKER).read_text()).get("container")
            except (OSError, ValueError):
                pass
        elif p.exists() and any(p.iterdir()):
            d["state"], d["deletable"] = "partial", True
    if with_size and d["path"] and d["state"] in ("installed", "partial", "installing") and Path(d["path"]).exists():
        d["size"] = _size(Path(d["path"]))
    return d


def list_databases() -> dict:
    root = db_root()
    return {"db_root": str(root), "disk": disk_free(root), "databases": [status(d) for d in DATABASES]}


def usable_path(db_id: str) -> str | None:
    s = status(BY_ID[db_id], with_size=False)
    if s["state"] != "installed":
        return None
    if db_id.startswith("bakta") and not s["linked"]:
        # bakta_db unpacks into a subfolder (db-light/ or db/); --bakta_db needs the folder with version.json
        root = Path(s["path"])
        for cand in [root, *sorted(d for d in root.iterdir() if d.is_dir())]:
            if (cand / "version.json").is_file():
                return str(cand)
    return s["path"]


def install(db_id: str, retry: bool = False) -> dict:
    db = BY_ID.get(db_id)
    if not db or db["kind"] != "managed":
        raise ValueError("This database cannot be installed from the interface")
    st = status(db, with_size=False)
    if st["state"] == "installing":
        raise ValueError("The install is already running")
    if st["state"] == "installed":
        raise ValueError("Already installed")
    if st["state"] == "partial":
        if not retry:
            raise ValueError("An incomplete install exists; delete it first")
        # Keep what is on disk: the download commands resume a partial file.
        _size_cache.pop(str(managed_path(db_id)), None)
    dest = managed_path(db_id)
    dest.mkdir(parents=True, exist_ok=True)
    image = module_container(db["module"])
    inner = _install_script(db_id)
    docker = ["docker", "run", "--rm", "-u", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp",
              "-v", f"{dest}:/db", "-w", "/db", image, "bash", "-c", inner]
    marker = json.dumps({"db_id": db_id, "container": image, "command": inner,
                         "installed": time.strftime("%Y-%m-%d %H:%M:%S")}, ensure_ascii=False)
    steps = [
        {"name": f"Downloading {db['name']}", "cmd": docker},
        {"name": "Writing the install record", "cmd": ["bash", "-c", f"printf '%s' \"$1\" > \"$2\"", "_", marker, str(dest / MARKER)]},
    ]
    return jobs.create_job("db-install", f"{db['name']} install", steps, {"db_id": db_id, "dest": str(dest)})


def link(db_id: str, path: str) -> dict:
    if db_id not in BY_ID or BY_ID[db_id]["kind"] == "cache":
        raise ValueError("An existing copy cannot be linked for this database")
    p = Path(path).expanduser()
    if not p.exists():
        raise ValueError(f"Path not found: {p}")
    cfg = load_config()
    cfg.setdefault("links", {})[db_id] = str(p.resolve())
    save_config(cfg)
    return status(BY_ID[db_id])


def unlink(db_id: str) -> dict:
    cfg = load_config()
    cfg.get("links", {}).pop(db_id, None)
    save_config(cfg)
    return status(BY_ID[db_id])


def _delete_target(db_id: str) -> Path:
    """Resolve the only directory the UI is allowed to remove for this database."""
    db = BY_ID.get(db_id)
    if not db:
        raise ValueError("Unknown database")
    if load_config().get("links", {}).get(db_id):
        raise ValueError("Linked (external) databases are never deleted; only the link is removed")
    if db["kind"] == "cache":
        target, parent = cache_dir(), cache_dir().parent
    elif db["kind"] == "managed":
        target, parent = managed_path(db_id), db_root()
    else:
        raise ValueError("This database cannot be deleted from the interface")
    if target.is_symlink():
        raise ValueError("The target is a symbolic link; nothing was deleted")
    if not target.is_dir():
        raise ValueError("There is no folder to delete")
    rt, rp = target.resolve(), parent.resolve()
    forbidden = {Path("/"), HOME.resolve(), HOME.resolve().parent}
    if rp in forbidden and db["kind"] == "managed":
        raise ValueError("The database folder is unsafe (home directory or /); delete refused")
    if rt.parent != rp or rt in forbidden or len(rt.parts) < 4:
        raise ValueError("The target is outside the expected folder; delete refused")
    return rt


def delete(db_id: str, confirm: str) -> dict:
    db = BY_ID.get(db_id)
    if not db:
        raise ValueError("Unknown database")
    if confirm != db["name"]:
        raise ValueError("The confirmation text does not match the database name")
    if _active_install(db_id):
        raise ValueError("Cannot delete while the install is running; stop the install first")
    if jobs.running_jobs("run"):
        raise ValueError("Cannot delete a database while an analysis is running")
    target = _delete_target(db_id)
    shutil.rmtree(target)
    _size_cache.pop(str(target), None)
    return status(db)


def set_db_root(path: str) -> dict:
    p = Path(path).expanduser()
    if not p.is_absolute():
        raise ValueError("Enter an absolute path")
    if jobs.running_jobs("db-install"):
        raise ValueError("Cannot change the database folder while an install is running")
    p.mkdir(parents=True, exist_ok=True)
    cfg = load_config()
    cfg["db_root"] = str(p.resolve())
    save_config(cfg)
    return list_databases()
