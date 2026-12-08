"""Put the species and genome size given in the interface into a `bactopia-search` accessions file.

The file keeps the runtype column that the ENA lookup wrote (illumina / ont), which is what makes
Bactopia assemble Nanopore accessions with a long-read assembler.

usage: python3 accfix.py <lookup-accessions.txt> [--species NAME] [--genome-size N]
"""
import argparse
import csv
import sys


def patch(path: str, species: str = "", genome_size: str = "") -> list[dict]:
    with open(path, newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if not rows:
        raise SystemExit(f"No accession was found at ENA/SRA ({path} is empty)")
    for r in rows:
        if species:
            r["species"] = species
        if genome_size and str(genome_size) != "0":
            r["genome_size"] = str(genome_size)
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]), delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    return rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--species", default="")
    ap.add_argument("--genome-size", default="")
    a = ap.parse_args()
    for r in patch(a.path, a.species, a.genome_size):
        print("\t".join(r.values()))
    sys.exit(0)
