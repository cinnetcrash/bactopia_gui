# bactopia-GUI

A local web interface for running Bactopia from the browser: pick input files, install or
delete databases, start and watch an analysis, and get the results as an HTML and a PDF report.

This is an independent interface around Bactopia (https://bactopia.github.io); it is not part of
the Bactopia project. Tested with Bactopia 4.1.0 on Linux with the Docker profile.

Version 0.2.0-beta.

## Install

```bash
./install.sh
```

`install.sh` installs the Python packages (`flask`, `jinja2`, `pyyaml`) and then whatever is missing of:

1. **Conda**: when the machine has none, Miniforge is downloaded from conda-forge and installed in
   `~/.local/share/bactopia-gui/miniforge3` (no shell start-up file is changed).
2. **Bactopia**: `conda create -n bactopia -c conda-forge -c bioconda bactopia`.
3. **QualiBact thresholds**: downloaded into `reference/`.

The same three can be installed from the interface: when one is missing, the start page shows a
"Finish the setup" panel with an install button and a live log, and no analysis can be started until
they are in place. Docker is only checked, not installed (it needs administrator rights).

## Start

```bash
./run.sh          # opens http://127.0.0.1:8765
./run.sh 9000     # another port
```

The server listens on `127.0.0.1` only. Stop it with `Ctrl+C`. Running analyses and database
installs are separate processes: they keep going if the server stops and show up again when
it is restarted.

## Requirements

- A `bactopia` conda environment (`conda create -n bactopia -c conda-forge -c bioconda bactopia`).
  If it lives elsewhere: `BACTOPIA_UI_ENV=/path/to/env ./run.sh`
- Python 3.10+ with `flask`, `jinja2`, `pyyaml`
- Docker (default), Singularity/Apptainer or Conda
- Google Chrome or Chromium for the PDF (without it only the HTML report is written)

## Use

1. **New analysis**: "Add files" selects `.fastq.gz`, `.fq.gz` or `.fna.gz` files. R1/R2 mates
   (including Illumina `_S1_L001_R1_001` names) become one sample, long reads are marked as
   Nanopore, and a sample with both short and long reads is suggested as hybrid. Read type and
   sample name can be changed in the row. SRA/ENA accessions can be added as well. Every accession is first
   looked up at ENA with `bactopia-search`, which records its read type (illumina / ont), and is then
   run with `--accessions`. A bare `--accession` assembles a Nanopore record as short reads (seen with
   SRX28884236: SKESA, 2808 contigs), so it is not used.
2. **Name**: every analysis has its own name. The name becomes the results folder and cannot
   be reused.
3. **Options** (sliders icon): species, genome size, annotation (Prokka/Bakta), extra Bactopia
   Tools. Tools that need a database cannot be selected until that database is installed.
4. **Start**: the analysis appears in the left list under its name. Its window shows the
   steps, the live log and, when it finishes, the report.
5. **Settings** (gear icon): databases, CPU/memory, execution profile, results folder.

## Databases

| Database | Install | Bactopia parameter |
|---|---|---|
| Core datasets (AMRFinderPlus, MLST, Mash, Sourmash) | automatic, first analysis | - |
| Bakta light / full | from the UI (`wget -c` + `bakta_db install`) | `--bakta_db` |
| CheckM2 | from the UI (Zenodo, md5 checked) | `--checkm2_db` |
| GTDB-Tk | from the UI (`download-db.sh`) | `--gtdb` |
| eggNOG | from the UI (`download_eggnog_data.py`) | `--eggnog_db` |
| Kraken2, Sylph | point to an existing copy | `--kraken2_db`, `--sylph_db` |

Install commands are the ones in Bactopia's own download modules and run in the same
container image (the image name is read from `module.config` of the installed Bactopia).
A download that fails leaves the database "Incomplete"; "Retry install" resumes the partial file.
The Bakta databases are fetched with `wget -c` from the Zenodo record that `bakta_db list` names,
checked against the record's md5, then unpacked with `bakta_db install`.

Delete rules:
- Only the folder that the UI installed, inside the database folder, is deleted.
- External databases linked with "Use existing copy" are never deleted; only the link goes.
- Symbolic links, the home directory and `/` are refused as targets.
- The database name must be typed to confirm; nothing is deleted while an analysis or an
  install is running.

## Output

```
<results folder>/<analysis name>/
  samples.txt               Bactopia sample sheet (bactopia prepare format)
  bactopia/                 Bactopia output (sample folders, bactopia-runs/)
  work/                     Nextflow intermediate files (kept)
  report/bactopia_report.html
  report/bactopia_report.pdf
  report/bactopia-summary/  bactopia-summary output
  bactopia_ui_run.json      commands and settings that were run
```

## Report

Every value in the report is read from an output file; the report adds no interpretation.
- Sample summary: `bactopia-summary` (Bactopia's own parsers)
- MLST: `<sample>/tools/mlst/<sample>.tsv`
- AMR: `<sample>/tools/amrfinderplus/<sample>.tsv`
- Extra tools: `bactopia-runs/<tool>-<time>/merged-results/`
- Versions: the `versions.yml` files in the output folder
- References: Bactopia `data/citations.yml`; each DOI is checked against Crossref and a
  reference that cannot be verified is left out (needs internet; only the DOI is sent).
- The limitations section is written automatically: failed steps, missing outputs,
  single-source AMR and species results.

- The overview cards show each sample against the default `bactopia-summary` rank cutoffs.
  Without an expected genome size Bactopia reports 0x coverage and ranks the sample "exclude";
  the report says so on the card and under Limitations.
- If `bactopia-summary` stops on a tool's malformed `versions.yml` (seen with QUAST 5.3.0), the
  summary is rebuilt without that tool folder and the report names what was left out.

### Traffic light (QualiBact)

Each assembly is compared with the species-specific thresholds of QualiBact / QC.watch
(https://www.qc.watch; export `https://static.qualibact.org/api/v2/thresholds.csv`, stored in
`reference/`; update it under Settings > About).

- Rule, as in SpecCheck: inclusive bounds; outside the FINAL range = FAIL (red), outside the WARN
  range = WARN (amber), otherwise PASS (green); a WARN bound without a FINAL bound on the same
  side is ignored. The sample's light is its worst evaluated metric. The colours are this
  interface's presentation; QualiBact defines PASS/WARN/FAIL only.
- Scheme: the species' preferred scheme from QualiBact's `index.json`.
- Species: the name given under Options, else the Sourmash GTDB species, else a QualiBact species
  name that appears verbatim in the closest Mash RefSeq match; exact name match only.
  No match = grey (not evaluated).
- Genome size, GC, N50, contig count come from Bactopia's assembly-scan table. Completeness,
  contamination and CDS count are evaluated only when a CheckM2 result exists (`checkm2` extra
  tool), because the thresholds were calibrated on CheckM2 values.
- Long-read and hybrid assemblies: only genome size and GC content are applied.
- Output: section 2 of the report and `report/qualibact_qc.tsv`.

### Charts

Drawn as SVG by `bui/figures.py` at report time, embedded in the report and written to
`report/figures/`. Each chart reads an output file:

- QualiBact tracks (FAIL/WARN/PASS zones and the sample's value): `report/qualibact_qc.tsv` values.
- Read length and base quality before/after QC: `main/qc/supplemental/*-original.json`, `*-final.json`.
- Nx curve: `main/assembler/<sample>.fna.gz`.
- AMRFinderPlus: identity/coverage per record (one sample) or element-by-sample matrix (several).
- Samples side by side (two or more samples): the `bactopia-summary` table.

Rebuild a report: `python3 -m bui.report <project folder>` (from this directory).

## Explore genomes (Bactry, beta)

[Bactry](https://allthebacteria.org/bactry) stores and queries bacterial genomes. It reads one FASTA
and one GFF3 file per genome (Prokka or Bakta) and an optional sample table with metadata. After an
analysis has finished, "Explore genomes" collects these from the Bactopia output into
`<analysis>/bactry/`:

- `genomes/<sample>.fna` and `genomes/<sample>.gff3`: the annotator's own files
  (`<sample>/main/annotator/<prokka|bakta>/`), decompressed and otherwise unchanged. The annotator's
  FASTA is used, not the assembler's, because its contig names are the ones in the GFF3.
- `samples.tsv`: one row per genome (tab-separated). Columns: `sample`, `fasta`, `gff3`, `annotator`,
  `species`, `mlst_scheme`, `mlst_st`, `mlst_status`, `genome_size`, `replicon_count`, `n50`,
  `longest_contig`, `gc_percent`, `completeness`, `contamination`, `amr_gene_count`, `amr_genes`,
  `amr_point_mutation_count`, `amr_point_mutations`, `amr_class_count`, `amr_classes`, `stress_genes`,
  `vf_gene_count`, `vf_genes`. Lists are separated by `;`.
- `manifest.json`: the source folder, the samples that were left out and why, the result files that
  were not found per sample, and for every column the Bactopia file and column it is read from.

Every value is read from a Bactopia output file (MLST: `tools/mlst`, assembly: `main/assembler`,
CheckM2: `tools/checkm2`, AMR, stress and virulence genes: `tools/amrfinderplus`, species: the name
given at input). A value whose file is missing is left empty; nothing is estimated. A sample without
annotation files is left out and listed.

The files stay on this computer; the interface uploads nothing. If a Bactry instance that can read
local files is available, enter its address under Settings > This computer; the result box then
shows an "Open Bactry" link.

This part is beta:

- Bactry's import format is not published. The column names follow the metadata fields shown by
  Bactry's public interface; the folder layout and the table are this interface's own and may change
  when Bactry reads the Bactopia folder layout directly.
- Loading the folder into Bactry has not been tested: no installable Bactry was available.
- The same folder can be written from the command line: `python3 -m bui.bactry <analysis folder>`.

## Files

```
app.py              Flask server (API)
bui/env.py          Bactopia installation, system information, settings
bui/samples.py      file browsing, sample grouping, sample sheet
bui/databases.py    database registry, install, link, delete
bui/runs.py         tool catalog, command building, starting an analysis
bui/accfix.py       writes the chosen species / genome size into the accession lookup file
bui/jobs.py         background jobs (log, stop)
bui/report.py       HTML/PDF report
bui/figures.py      SVG charts for the report
bui/qualibact.py    traffic-light check against QualiBact thresholds
bui/bactry.py       FASTA + GFF3 per genome and a sample table for Bactry (beta)
reference/          QualiBact thresholds (downloaded by install.sh)
install.sh          one-time setup
bui/setup.py        setup steps shared by install.sh and the interface
templates/report.html
static/             interface (index.html, app.css, app.js, fonts)
tests/test_core.py  pytest
data/               settings and job records (created at run time)
```

Tests: `python3 -m pytest tests -q`

## Security

The interface has no login. It runs commands, browses folders and deletes databases as the user who
started it, so it must only be reachable by that user.

- The server listens on `127.0.0.1`. Another address is refused unless `--allow-remote` is given;
  use that only on a network where you trust every computer.
- Requests are accepted only from the interface itself: the `Host` header must be a loopback name
  (stops DNS rebinding), a foreign `Origin` or a cross-site `Sec-Fetch-Site` is refused, and every
  POST must be `application/json` (a web page on another site cannot send that without permission).
- Reports are shown in a sandbox with their own origin, so text coming from tool output cannot call
  the interface. Pages carry a Content-Security-Policy.
- Commands are built as argument lists, never by pasting text into a shell. "Extra Bactopia
  parameters" are passed to Bactopia as given: a Nextflow option such as `-c file` runs whatever that
  file says, the same as on the command line.
- The Miniforge installer is checked against the SHA-256 published with the release. The Bactopia
  environment comes from conda-forge and bioconda without a pinned version.
- Other users of the same computer can reach the port. Do not run it on a shared server.

## Third-party files

- `static/fonts/`: Bricolage Grotesque, Instrument Sans and JetBrains Mono, each under the SIL Open
  Font License 1.1.
- `reference/` is not in the repository. `install.sh` downloads the QualiBact / QC.watch threshold
  export (`https://static.qualibact.org/api/v2/thresholds.csv`) into it and records source, date and
  sha256 in `reference/qualibact_meta.json`. QualiBact is a separate project under GPL-3.0-or-later
  (https://gitlab.com/cgps/tools/qualibact); refresh the file under Settings > About or by running
  `install.sh` again.

## License

MIT, see `LICENSE`.
