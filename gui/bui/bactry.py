"""Prepare the genomes of a finished Bactopia project for Bactry (beta).

Bactry (https://allthebacteria.org/bactry) stores and queries bacterial genomes. It reads one
FASTA and one GFF3 file per genome (Prokka or Bakta) and an optional sample table with metadata.
This module copies those files out of the Bactopia output folder into `<project>/bactry/` and
writes the sample table next to them. Nothing is computed here: the sequence and annotation files
are the annotator's own, decompressed and otherwise unchanged, and every value in the table is
read from a Bactopia output file (listed in COLUMNS).

The layout Bactry expects for import is not published yet. The column names follow the metadata
fields Bactry's public interface shows (mlst_st, n50, gc_percent, amr_genes, ...); the layout of
this folder may change once Bactry reads Bactopia output directly.

Usage: python -m bui.bactry /path/to/project
"""
from __future__ import annotations

import csv
import gzip
import json
import shutil
import sys
import time
from pathlib import Path

from .report import read_table, sample_dirs

BUNDLE_DIR = "bactry"
MANIFEST = "manifest.json"
MARK = "bactopia-ui/bactry-bundle"      # written to the manifest; a folder without it is not touched

# column -> the Bactopia output file it is read from ({s} is the sample name)
COLUMNS = [
    ("sample", "sample folder name in the Bactopia output"),
    ("fasta", "{s}/main/annotator/<prokka|bakta>/{s}.fna.gz (decompressed copy)"),
    ("gff3", "{s}/main/annotator/<prokka|bakta>/{s}.gff.gz or {s}.gff3.gz (decompressed copy)"),
    ("annotator", "name of the annotator folder"),
    ("species", "{s}/main/gather/{s}-meta.tsv, column species (the name given at input; empty if none)"),
    ("mlst_scheme", "{s}/tools/mlst/{s}.tsv, column SCHEME (empty when mlst wrote '-')"),
    ("mlst_st", "{s}/tools/mlst/{s}.tsv, column ST (empty when mlst wrote '-')"),
    ("mlst_status", "{s}/tools/mlst/{s}.tsv, column STATUS"),
    ("genome_size", "{s}/main/assembler/{s}.tsv, column total_contig_length"),
    ("replicon_count", "{s}/main/assembler/{s}.tsv, column total_contig"),
    ("n50", "{s}/main/assembler/{s}.tsv, column n50_contig_length"),
    ("longest_contig", "{s}/main/assembler/{s}.tsv, column max_contig_length"),
    ("gc_percent", "{s}/main/assembler/{s}.tsv, contig_percent_g + contig_percent_c"),
    ("completeness", "{s}/tools/checkm2/{s}.tsv, column Completeness (only if CheckM2 was run)"),
    ("contamination", "{s}/tools/checkm2/{s}.tsv, column Contamination (only if CheckM2 was run)"),
    ("amr_gene_count", "{s}/tools/amrfinderplus/{s}.tsv, rows with Type AMR and Subtype other than POINT"),
    ("amr_genes", "the same rows, column Element symbol, separated by ';'"),
    ("amr_point_mutation_count", "{s}/tools/amrfinderplus/{s}.tsv, rows with Type AMR and Subtype POINT"),
    ("amr_point_mutations", "the same rows, column Element symbol, separated by ';'"),
    ("amr_class_count", "{s}/tools/amrfinderplus/{s}.tsv, distinct Class values of the Type AMR rows"),
    ("amr_classes", "the same values, separated by ';'"),
    ("stress_genes", "{s}/tools/amrfinderplus/{s}.tsv, rows with Type STRESS, column Element symbol"),
    ("vf_gene_count", "{s}/tools/amrfinderplus/{s}.tsv, rows with Type VIRULENCE"),
    ("vf_genes", "the same rows, column Element symbol, separated by ';'"),
]
HEADER = [c for c, _ in COLUMNS]


def find_annotation(sample_dir: Path) -> dict | None:
    """The annotator's FASTA and GFF3 of one sample, or None if either is missing.

    The annotator's FASTA is used, not the assembler's: its contig names are the ones in the GFF3.
    """
    name = sample_dir.name
    root = sample_dir / "main" / "annotator"
    for tool in ("bakta", "prokka"):
        d = root / tool
        fasta = _first(d, [f"{name}.fna.gz", f"{name}.fna"])
        gff = _first(d, [f"{name}.gff3.gz", f"{name}.gff3", f"{name}.gff.gz", f"{name}.gff"])
        if fasta and gff:
            return {"annotator": tool, "fasta": fasta, "gff": gff}
    return None


def _first(folder: Path, names: list[str]) -> Path | None:
    for n in names:
        if (folder / n).is_file():
            return folder / n
    return None


def _copy_plain(src: Path, dest: Path) -> None:
    """Copy a file, decompressing it if it is gzip; the content is not changed."""
    opener = gzip.open if src.suffix == ".gz" else open
    with opener(src, "rb") as fin, open(dest, "wb") as fout:
        shutil.copyfileobj(fin, fout, 1 << 20)


def _one_row(path: Path) -> dict:
    _, rows = read_table(path, "\t")
    return rows[0] if rows else {}


def _uniq(values) -> list[str]:
    out = []
    for v in values:
        v = (v or "").strip()
        if v and v.upper() != "NA" and v not in out:
            out.append(v)
    return out


def sample_metadata(sample_dir: Path) -> tuple[dict, list[str]]:
    """Sample table values of one sample and the names of the result files that were not found."""
    n = sample_dir.name
    row, missing = {}, []

    meta = _one_row(sample_dir / "main" / "gather" / f"{n}-meta.tsv")
    species = meta.get("species", "")
    row["species"] = "" if species.upper() in ("", "UNKNOWN_SPECIES", "NULL") else species.replace("_", " ")

    f = sample_dir / "tools" / "mlst" / f"{n}.tsv"
    if f.is_file():
        lines = [ln.split("\t") for ln in f.read_text(errors="replace").splitlines() if ln.strip()]
        if lines and lines[0][0].upper() in ("FILE", "SAMPLE") and len(lines) > 1:
            rec = dict(zip([c.upper() for c in lines[0]], lines[1]))
            row.update(mlst_scheme=rec.get("SCHEME", ""), mlst_st=rec.get("ST", ""), mlst_status=rec.get("STATUS", ""))
        elif lines and len(lines[0]) >= 3:          # older mlst: no header, no status column
            row.update(mlst_scheme=lines[0][1], mlst_st=lines[0][2])
        for key in ("mlst_scheme", "mlst_st"):       # mlst writes "-" when no scheme or type was found
            if row.get(key) == "-":
                row[key] = ""
    else:
        missing.append("mlst")

    asm = _one_row(sample_dir / "main" / "assembler" / f"{n}.tsv")
    if asm:
        row.update(genome_size=asm.get("total_contig_length", ""), replicon_count=asm.get("total_contig", ""),
                   n50=asm.get("n50_contig_length", ""), longest_contig=asm.get("max_contig_length", ""))
        try:
            row["gc_percent"] = f"{float(asm['contig_percent_g']) + float(asm['contig_percent_c']):.2f}"
        except (KeyError, ValueError):
            pass
    else:
        missing.append("assembler")

    cm = _one_row(sample_dir / "tools" / "checkm2" / f"{n}.tsv")
    if cm:
        row.update(completeness=cm.get("Completeness", ""), contamination=cm.get("Contamination", ""))
    else:
        missing.append("checkm2")

    f = sample_dir / "tools" / "amrfinderplus" / f"{n}.tsv"
    if f.is_file():
        _, hits = read_table(f, "\t")
        typ = lambda h: h.get("Type", h.get("Element type", "")).upper()                 # noqa: E731
        sub = lambda h: h.get("Subtype", h.get("Element subtype", "")).upper()           # noqa: E731
        sym = lambda h: h.get("Element symbol", h.get("Gene symbol", ""))                # noqa: E731
        amr = [h for h in hits if typ(h) == "AMR"]
        genes = _uniq(sym(h) for h in amr if sub(h) != "POINT")
        points = _uniq(sym(h) for h in amr if sub(h) == "POINT")
        classes = _uniq(c for h in amr for c in h.get("Class", "").split("/"))
        vf = _uniq(sym(h) for h in hits if typ(h) == "VIRULENCE")
        row.update(amr_gene_count=len(genes), amr_genes=";".join(genes),
                   amr_point_mutation_count=len(points), amr_point_mutations=";".join(points),
                   amr_class_count=len(classes), amr_classes=";".join(classes),
                   stress_genes=";".join(_uniq(sym(h) for h in hits if typ(h) == "STRESS")),
                   vf_gene_count=len(vf), vf_genes=";".join(vf))
    else:
        missing.append("amrfinderplus")
    return row, missing


def status(project: Path) -> dict | None:
    """The manifest of an existing bundle, or None."""
    try:
        data = json.loads((project / BUNDLE_DIR / MANIFEST).read_text())
    except (OSError, ValueError):
        return None
    return data if data.get("made_by") == MARK else None


def build_bundle(project: Path) -> dict:
    """Write `<project>/bactry/`: genomes/<sample>.fna, genomes/<sample>.gff3, samples.tsv, manifest.json."""
    project = Path(project)
    outdir = project / "bactopia"
    dirs = sample_dirs(outdir)
    if not dirs:
        raise FileNotFoundError(f"No sample folders found in {outdir}")
    dest = project / BUNDLE_DIR
    if dest.is_symlink():
        raise ValueError(f"{dest} is a link; it is left untouched")
    if dest.exists() and any(dest.iterdir()) and not status(project):
        raise ValueError(f"{dest} exists and was not written by this interface; it is left untouched")
    genomes = dest / "genomes"
    if genomes.is_dir() and not genomes.is_symlink():
        shutil.rmtree(genomes)                       # a rebuild starts from an empty genomes folder
    genomes.mkdir(parents=True)

    rows, skipped, not_found = [], [], {}
    for d in dirs:
        ann = find_annotation(d)
        if not ann:
            skipped.append({"sample": d.name, "reason": "no annotation FASTA and GFF3 under main/annotator "
                                                        "(the sample did not reach annotation)"})
            continue
        fasta, gff = genomes / f"{d.name}.fna", genomes / f"{d.name}.gff3"
        _copy_plain(ann["fasta"], fasta)
        _copy_plain(ann["gff"], gff)
        meta, missing = sample_metadata(d)
        if missing:
            not_found[d.name] = missing
        rows.append({"sample": d.name, "fasta": f"genomes/{fasta.name}", "gff3": f"genomes/{gff.name}",
                     "annotator": ann["annotator"], **meta})

    with open(dest / "samples.tsv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=HEADER, delimiter="\t", restval="", extrasaction="ignore",
                           lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    manifest = {
        "made_by": MARK, "status": "beta", "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "source": str(outdir), "dir": str(dest), "sample_table": "samples.tsv",
        "genomes": len(rows), "samples": [r["sample"] for r in rows], "skipped": skipped,
        "results_not_found": not_found,
        "columns": [{"name": c, "source": s} for c, s in COLUMNS],
    }
    (dest / MANIFEST).write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    return manifest


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    m = build_bundle(Path(sys.argv[1]))
    print(f"{m['genomes']} genome(s) written to {m['dir']}; skipped: {len(m['skipped'])}")
