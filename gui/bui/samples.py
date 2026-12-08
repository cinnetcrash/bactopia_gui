"""Browse the filesystem and group sequence files into Bactopia samples."""
from __future__ import annotations

import gzip
import re
from pathlib import Path

FASTQ_EXT = (".fastq.gz", ".fq.gz")
FASTA_EXT = (".fna.gz", ".fa.gz", ".fasta.gz")
PLAIN_EXT = (".fastq", ".fq", ".fna", ".fa", ".fasta")

# sample_S1_L001_R1_001 / sample_R1 / sample_1 / sample.R2
MATE_RE = re.compile(r"^(?P<name>.+?)(?:_S\d+)?(?:_L\d{3})?[_.](?:R)?(?P<mate>[12])(?:_001)?$", re.I)
RUNTYPES = ("paired-end", "single-end", "ont", "hybrid", "short_polish", "assembly")
FOFN_HEADER = ["sample", "runtype", "genome_size", "species", "r1", "r2", "se", "ont", "assembly"]


def file_kind(name: str) -> str | None:
    """Return 'fastq', 'fasta', 'plain' (not gzipped) or None for other files."""
    low = name.lower()
    if low.endswith(FASTQ_EXT):
        return "fastq"
    if low.endswith(FASTA_EXT):
        return "fasta"
    if low.endswith(PLAIN_EXT):
        return "plain"
    return None


def strip_ext(name: str) -> str:
    low = name.lower()
    for ext in FASTQ_EXT + FASTA_EXT + PLAIN_EXT:
        if low.endswith(ext):
            return name[: -len(ext)]
    return name


def browse(path: str) -> dict:
    """List sub-directories and sequence files of a directory."""
    p = Path(path).expanduser()
    if not p.is_dir():
        raise FileNotFoundError(f"Folder not found: {p}")
    p = p.resolve()
    dirs, files = [], []
    try:
        entries = sorted(p.iterdir(), key=lambda e: e.name.lower())
    except PermissionError as exc:
        raise PermissionError(f"No permission to read this folder: {p}") from exc
    for e in entries:
        if e.name.startswith("."):
            continue
        try:
            if e.is_dir():
                dirs.append({"name": e.name, "path": str(e)})
            elif e.is_file():
                kind = file_kind(e.name)
                if kind:
                    files.append({"name": e.name, "path": str(e), "size": e.stat().st_size, "kind": kind})
        except OSError:
            continue
    return {
        "path": str(p),
        "parent": str(p.parent) if p != p.parent else None,
        "dirs": dirs,
        "files": files,
    }


def looks_like_ont(path: str, max_reads: int = 200) -> bool | None:
    """Peek at the first reads: long or Nanopore-tagged reads -> ONT. None if unreadable."""
    lengths, tagged = [], False
    try:
        with gzip.open(path, "rt", errors="replace") as fh:
            for i, line in enumerate(fh):
                if i >= max_reads * 4:
                    break
                if i % 4 == 0 and ("runid=" in line or "basecall_model" in line or " ch=" in line):
                    tagged = True
                elif i % 4 == 1:
                    lengths.append(len(line.strip()))
    except (OSError, EOFError):
        return None
    if not lengths:
        return None
    return tagged or (sum(lengths) / len(lengths)) > 500


def sanitize(name: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_.")
    return name or "sample"


def group_files(paths: list[str]) -> dict:
    """Turn a flat list of files into samples with a guessed run type."""
    groups: dict[str, dict] = {}
    skipped = []
    for raw in sorted(set(paths)):
        p = Path(raw)
        kind = file_kind(p.name)
        if kind is None:
            skipped.append({"path": raw, "reason": "not a FASTQ/FASTA file"})
            continue
        if kind == "plain":
            skipped.append({"path": raw, "reason": "not gzip-compressed (Bactopia needs .gz)"})
            continue
        if not p.is_file():
            skipped.append({"path": raw, "reason": "file not found"})
            continue
        stem = strip_ext(p.name)
        if kind == "fasta":
            g = groups.setdefault(sanitize(stem), {"r1": [], "r2": [], "single": [], "assembly": []})
            g["assembly"].append(raw)
            continue
        m = MATE_RE.match(stem)
        if m:
            g = groups.setdefault(sanitize(m.group("name")), {"r1": [], "r2": [], "single": [], "assembly": []})
            g["r1" if m.group("mate") == "1" else "r2"].append(raw)
        else:
            g = groups.setdefault(sanitize(stem), {"r1": [], "r2": [], "single": [], "assembly": []})
            g["single"].append(raw)

    samples = []
    for name, g in sorted(groups.items()):
        s = {"sample": name, "runtype": "", "r1": "", "r2": "", "se": "", "ont": "", "assembly": "", "notes": []}
        # A lone "_1"/"_2" file without its mate is a single file, not half a pair.
        if len(g["r1"]) != len(g["r2"]):
            g["single"] += g["r1"] + g["r2"]
            g["r1"], g["r2"] = [], []
            s["notes"].append("R1/R2 file without its mate was taken as a single file")
        if len(g["r1"]) > 1 or len(g["single"]) > 1 or len(g["assembly"]) > 1:
            s["notes"].append("Several files share this sample name; only the first was used")
        paired = bool(g["r1"])
        single = g["single"][0] if g["single"] else ""
        if paired:
            s["r1"], s["r2"] = g["r1"][0], g["r2"][0]
        if paired and single:
            s["runtype"], s["ont"] = "hybrid", single
            s["notes"].append("Short and long reads found: hybrid assembly suggested")
        elif paired:
            s["runtype"] = "paired-end"
        elif single:
            is_ont = looks_like_ont(single)
            if is_ont:
                s["runtype"], s["ont"] = "ont", single
            else:
                s["runtype"], s["se"] = "single-end", single
                if is_ont is None:
                    s["notes"].append("Reads could not be inspected; check the read type by hand")
        elif g["assembly"]:
            s["runtype"], s["assembly"] = "assembly", g["assembly"][0]
        else:
            continue
        samples.append(s)
    return {"samples": samples, "skipped": skipped}


def validate_samples(samples: list[dict]) -> list[str]:
    """Return human-readable problems; empty list means the sheet is usable."""
    errors, seen = [], set()
    need = {
        "paired-end": ("r1", "r2"),
        "single-end": ("se",),
        "ont": ("ont",),
        "hybrid": ("r1", "r2", "ont"),
        "short_polish": ("r1", "r2", "ont"),
        "assembly": ("assembly",),
    }
    for s in samples:
        name = s.get("sample", "")
        if not name or sanitize(name) != name:
            errors.append(f"Invalid sample name: '{name}' (use letters, digits, . _ -)")
        if name in seen:
            errors.append(f"Sample name used twice: {name}")
        seen.add(name)
        rt = s.get("runtype")
        if rt not in need:
            errors.append(f"{name}: unknown read type '{rt}'")
            continue
        for col in need[rt]:
            f = s.get(col) or ""
            if not f:
                errors.append(f"{name}: {col} file is missing for '{rt}'")
            elif not Path(f).is_file():
                errors.append(f"{name}: file not found: {f}")
    return errors


def write_fofn(samples: list[dict], dest: Path, species: str = "", genome_size: int = 0) -> Path:
    """Write the sample sheet in the format produced by `bactopia prepare`."""
    need = {
        "paired-end": ("r1", "r2"),
        "single-end": ("se",),
        "ont": ("ont",),
        "hybrid": ("r1", "r2", "ont"),
        "short_polish": ("r1", "r2", "ont"),
        "assembly": ("assembly",),
    }
    lines = ["\t".join(FOFN_HEADER)]
    for s in samples:
        cols = need[s["runtype"]]
        row = [
            s["sample"],
            s["runtype"],
            str(int(genome_size or 0)),
            species or "UNKNOWN_SPECIES",
        ] + [(s.get(c) or "") if c in cols else "" for c in ("r1", "r2", "se", "ont", "assembly")]
        lines.append("\t".join(row))
    dest.write_text("\n".join(lines) + "\n")
    return dest
