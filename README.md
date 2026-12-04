<h1 align="center">arXir</h1>

<h3 align="center">From Raw LaTeX to Reference Matching</h3>

<p align="center">Build a version-aware arXiv corpus, parse scientific documents, and rank the papers behind BibTeX citations.</p>

<p align="center">
  <a href="README.md"><img src="https://img.shields.io/badge/Language-English-2563EB?style=for-the-badge" alt="Language English"></a>
  <a href="README.vi.md"><img src="https://img.shields.io/badge/Ngôn_ngữ-Tiếng_Việt-29695B?style=for-the-badge" alt="Ngôn ngữ Tiếng Việt"></a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/pandas-150458?logo=pandas&logoColor=white" alt="pandas">
  <img src="https://img.shields.io/badge/NumPy-013243?logo=numpy&logoColor=white" alt="NumPy">
  <img src="https://img.shields.io/badge/scikit--learn-F7931E?logo=scikitlearn&logoColor=white" alt="scikit-learn">
  <img src="https://img.shields.io/badge/LightGBM-298755" alt="LightGBM">
  <img src="https://img.shields.io/badge/Hugging_Face-FFD21E?logo=huggingface&logoColor=black" alt="Hugging Face">
</p>

<p align="center"><b>Introduction to Data Science · Group 06 · FIT, HCMUS</b></p>

<p align="center">
  <a href="https://hdduong160506.github.io/introds-team06-report/">Project report</a> ·
  <a href="figures/poster.pdf">Research poster</a> ·
  <a href="notebooks/README.md">Notebooks</a> ·
  <a href="#quick-start">Quick start</a>
</p>

---

## Overview

**arXir** connects **M1 acquisition**, **M2 hierarchical LaTeX parsing**, and **M3 reference matching**. It preserves paper revisions, reuses identical content across versions, and matches each BibTeX entry to candidate references from the same citing publication.

The [poster](figures/poster.pdf) reports results on **25,000 publications**, **907,856 references**, and **23,513,336 entry–reference pairs**. Matching experiments compare interpretable baselines, Logistic Regression, and LightGBM using 14 engineered features.

## Features

- 📥 **Recoverable acquisition** with version tracking, checkpoints, selective recovery, and Semantic Scholar reference caching.
- 🧩 **Structured parsing** of headings, sentences, formulas, figures, tables, and bibliography entries.
- ♻️ **Cross-version deduplication** with shared content IDs and separate hierarchy edges per version.
- 🔎 **Reference matching** from normalized titles, authors, years, DOI, and citation frequency.
- 📊 **Controlled evaluation** with publication-disjoint splits, metadata masking, and expanded candidate pools.
- 🤗 **Dataset delivery** through six Parquet tables: papers, references, elements, hierarchy, bibtex, and predictions.

## Architecture

### Data and matching pipeline

```mermaid
%%{init: {"theme": "base", "themeVariables": {"primaryColor": "#EEE9FF", "primaryBorderColor": "#A78BFA", "primaryTextColor": "#172033", "lineColor": "#555555", "fontFamily": "Arial", "fontSize": "14px"}}}%%
flowchart LR
    A["Assigned<br/>arXiv IDs"] --> B["M1 · Acquire<br/>metadata + versions<br/>+ S2 references"]
    B --> C["M2 · Parse LaTeX<br/>hierarchy + BibTeX<br/>+ deduplication"]
    B --> D["M3 · Clean + label<br/>same-paper<br/>candidate pairs"]
    C --> D
    D --> E["14 features<br/>score candidates<br/>+ rank Top-5"]
    E --> F["MRR@5<br/>six Parquet tables<br/>+ report"]
```

Candidates are generated within each citing publication. The reported experiments split by publication so that no paper crosses Train, Validation, and Test. Unknown labels are audited and excluded rather than treated as negatives.

### M1 · Recoverable crawling and reference acquisition

```mermaid
%%{init: {"theme": "base", "themeVariables": {"primaryColor": "#EEE9FF", "primaryBorderColor": "#A78BFA", "primaryTextColor": "#172033", "lineColor": "#555555", "fontFamily": "Arial", "fontSize": "14px"}}}%%
flowchart LR
    A["Discover<br/>metadata batches<br/>up to 80 IDs"] --> B["Retrieve<br/>every revision<br/>v1 to vN"]
    B --> C["Filter source<br/>keep .tex + .bib<br/>64 MiB stream cap"]
    C --> D["Checkpoint<br/>50-ID batches<br/>+ status manifests"]
    D --> E["References<br/>Semantic Scholar<br/>cache + raw metadata"]
    D --> F["Selective recovery<br/>retry failed versions"]
    F --> B
```

Unavailable LaTeX remains an explicit empty record, separate from a technical error. Recovery keeps successful revisions and retries failed work. Raw reference metadata, including DOI, is retained for matching.

### M2 · Hierarchical parsing and shared content

```mermaid
%%{init: {"theme": "base", "themeVariables": {"primaryColor": "#EEE9FF", "primaryBorderColor": "#A78BFA", "primaryTextColor": "#172033", "lineColor": "#555555", "fontFamily": "Arial", "fontSize": "14px"}}}%%
flowchart LR
    A["Version 1<br/>document root"] --> B["Heading A<br/>Introduction"]
    C["Version 2<br/>document root"] --> D["Heading B<br/>Background"]
    B --> E["Shared sentence ID<br/>identical cleaned text"]
    D --> E
    E --> F["Store content once<br/>preserve per-version<br/>parent edges"]
```

The parser locates the root document and follows active input/include dependencies. It protects math, abbreviations, URLs, and decimals when splitting sentences. Bibliography is handled separately, while acknowledgements and appendices remain in the hierarchy. Shared content IDs preserve each version's structure.

### M3 · Automatic labeling cascade

```mermaid
%%{init: {"theme": "base", "themeVariables": {"primaryColor": "#EEE9FF", "primaryBorderColor": "#A78BFA", "primaryTextColor": "#172033", "lineColor": "#555555", "fontFamily": "Arial", "fontSize": "14px"}}}%%
flowchart LR
    A["Unique arXiv ID<br/>exact identifier"] -->|"unresolved"| B["DOI<br/>normalized<br/>exact match"]
    B -->|"unresolved"| C["Exact title<br/>normalized<br/>at least 8 characters"]
    C -->|"unresolved"| D["Fuzzy title<br/>author overlap<br/>+ year checks"]
    D --> E["First valid match<br/>or unresolved<br/>label status"]
```

The reported fuzzy rule requires title similarity ≥0.88 with author overlap, or ≥0.95, together with a year gap ≤1 or missing year. Score gaps below 0.05 are rejected. Candidate arXiv IDs are deduplicated, with at most one positive per entry. The cascade tries the next rule only when the current rule cannot resolve a match.

### Engineered features

| Group | Count | Signals and purpose in the poster experiments |
| --- | ---: | --- |
| Title | 6 | Levenshtein, token sort, token set, Jaccard, exact equality, relative length gap capture spelling, order, overlap, and mismatch |
| Authors | 3 | Surname Jaccard, first-author match, any-author match handle partial author lists |
| Year | 3 | Absolute gap, exact match, missing flag handle publication timing and absent metadata |
| DOI | 1 | Same `+1`, different `−1`, missing `0` supplies an identifier signal |
| Context | 1 | Citation frequency describes the document, but is constant within a query |

These are **reported experiment encodings**. The poster encodes missing year gap as `99` and exact-year match as `−1`. Check the selected implementation before reusing its feature matrix, as preparation code on `main` handles missing years differently.

## Results

All figures and numbers below come from the [research poster](figures/poster.pdf). They describe reported runs rather than a fresh execution of this checkout. Click any chart to view it at full size.

### M1 · Coverage and storage

| Metric | Reported result |
| --- | ---: |
| Metadata coverage | 25,000 / 25,000 publications |
| Publications with source | 23,695 / 25,000 (94.78%) |
| Versions / versions with source | 34,557 / 32,825 |
| Semantic Scholar success | 24,982 / 25,000 (99.928%) |
| References with / without arXiv IDs | 452,656 / 455,200 |
| Estimated raw → filtered source | 140.05 → 4.59 GiB |
| Source storage reduction | 96.72% |
| Compressed arXiv + S2 corpus | 2.70 GiB |

<table>
  <tr>
    <td width="50%" align="center"><a href="figures/m1_storage_efficiency.png"><img src="figures/m1_storage_efficiency.png" width="100%" alt="Estimated raw, filtered, and compressed source storage"></a><br><b>Source storage efficiency</b></td>
    <td width="50%" align="center"><a href="figures/m1_reference_coverage.png"><img src="figures/m1_reference_coverage.png" width="100%" alt="References with and without arXiv IDs across five ranges"></a><br><b>Reference coverage by range</b></td>
  </tr>
</table>

Filtering retains 3.28% of estimated uncompressed source volume. The raw estimate uses 52 sampled versions, with a 95% interval of 130.29–160.27 GiB. Roughly half the references lack arXiv IDs, motivating a separate candidate-expansion experiment.

### M2 · Parsing and deduplication

Revision 14 parsed **32,645 / 34,560 version records (94.46%)**, with 1,734 empty, 178 partial, and 3 failed records. Nonempty parsing success is **99.45%**.

| Output | Before deduplication | After deduplication | Reduction |
| --- | ---: | ---: | ---: |
| Elements | 21,134,579 | 16,080,494 | 23.91% |
| BibTeX entries | 1,297,853 | 956,831 | 26.28% |
| Hierarchy edges | — | 20,873,406 | — |

<table>
  <tr>
    <td width="50%" align="center"><a href="figures/m2_deduplication_by_range.png"><img src="figures/m2_deduplication_by_range.png" width="100%" alt="Element and BibTeX deduplication across five ranges"></a><br><b>M2 · Deduplication by range</b></td>
    <td width="50%" align="center"><a href="figures/m3_feature_distribution_range5.png"><img src="figures/m3_feature_distribution_range5.png" width="100%" alt="Title and author feature distributions for positive and negative pairs in Range 5"></a><br><b>M3 · Feature distributions, Range 5</b></td>
  </tr>
</table>

Deduplication removes **5,054,085 elements** and **341,022 BibTeX entries**. All ranges passed structural QA, while 9,336 flagged records require semantic review. M2 has three more version records than M1, so these totals remain separate.

### M3 · Ranking and controlled stress tests

P1 contains **18,642 publications**, **796,176 queries**, and **23,513,336 pairs**. Each holdout includes five manual and five automatic papers, one of each per range, using seed 42.

| Split | Publications | Queries | Pairs | Known matched queries evaluated |
| --- | ---: | ---: | ---: | ---: |
| Train | 18,622 | 795,314 | 23,431,963 | — |
| Validation | 10 | 462 | 39,134 | 315 |
| Test | 10 | 400 | 42,239 | 245 |

**MRR@5** averages reciprocal rank over known, in-pool matches. Ranks beyond five score zero. GT-null queries are excluded in the poster protocol. These values measure conditional ranking quality rather than corpus-wide accuracy or no-match detection.

| Model | P1 Valid | P1 Test | P2 Valid | P2 Test | P3 Valid | P3 Test |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| B1 · Title Levenshtein | 0.9043 | 0.9959 | 0.7953 | 0.8935 | 0.9043 | 0.9959 |
| B2 · Weighted title + author + year | 0.9151 | 1.0000 | 0.9164 | 0.9932 | 0.9149 | 0.9973 |
| LR14 · Logistic Regression | **1.0000** | **1.0000** | 0.9984 | **1.0000** | **1.0000** | **1.0000** |
| LightGBM14 | **1.0000** | **1.0000** | **1.0000** | **1.0000** | **1.0000** | **1.0000** |

- **P1 · Original:** arXiv-only candidates. B1 uses title Levenshtein. B2 uses `0.7 × title + 0.2 × author Jaccard + 0.1 × exact year`. LR14 standardizes with Train statistics and uses LBFGS, up to 1,000 iterations. LightGBM uses 300 trees, learning rate 0.05, 31 leaves, minimum child samples 100, and L2=1. Both use seed 42 and no class weighting.
- **P2 · Metadata masking:** mask one field group in 50.01% of queries and retrain with fixed labels, pools, and split. On 123 affected validation matches, retraining recovers **+0.0081 LR MRR** and **+0.0163 LightGBM MRR** compared with frozen P1 models.
- **P3 · Expanded pool:** freeze P1 models and append unverified same-paper S2 candidates after alias checks. Pair counts increase **67.5% on Validation** and **57.4% on Test**. Both learned models preserve rank 1 for all **560 known arXiv matches**. Added candidates are not verified negatives. P3 is a reported poster experiment only; this checkout does not include a P3 runner.

<table>
  <tr>
    <td width="50%" align="center"><a href="figures/m3_three_pipeline_mrr.png"><img src="figures/m3_three_pipeline_mrr.png" width="100%" alt="Validation and Test MRR at five across P1, P2, and P3"></a><br><b>MRR@5 across three experiments</b></td>
    <td width="50%" align="center"><a href="figures/m3_metadata_masking_cross_inference.png"><img src="figures/m3_metadata_masking_cross_inference.png" width="100%" alt="Original, frozen, and retrained scores on 123 affected validation matches"></a><br><b>Metadata masking and retraining</b></td>
  </tr>
  <tr>
    <td width="50%" align="center"><a href="figures/m3_expanded_candidate_pool.png"><img src="figures/m3_expanded_candidate_pool.png" width="100%" alt="Expanded candidate sizes and queries with rank losses"></a><br><b>Candidate expansion and rank losses</b></td>
    <td width="50%" align="center"><a href="figures/poster.pdf"><img src="figures/poster_preview.png" width="48%" alt="Research poster overview, click to open the full PDF"></a><br><b>Full research poster · Open PDF</b></td>
  </tr>
</table>

The learned models improve P1 validation MRR by 0.0849 over B2, with a gain of 0.1783 on the manual subset. Heuristic labels share model signals, two Test papers were previously evaluated, and P2 raw DOI replay is limited. P2 and P3 test controlled shifts rather than generalization to arbitrary corpora. **Only P1 supplies official predictions.**

## Quick start

Use **Python 3.10+** and run commands from the repository root.

```bash
git clone https://github.com/tuandatedu/arXir_project.git
cd arXir_project
# M3 data + ML pipelines currently live on the M3-pipeline branch:
git checkout M3-pipeline
python -m venv .venv
```

Activate the environment for your shell.

```powershell
# Windows PowerShell
.venv\Scripts\Activate.ps1
```

```bash
# macOS / Linux
source .venv/bin/activate
```

```bash
python -m pip install -r src/requirements.txt
```

| Stage | Entry point | Guide |
| --- | --- | --- |
| M1 · Crawling | [M1 notebook](notebooks/m1/M1.ipynb), [S2 notebook](notebooks/m1/colab_s2_references.ipynb) | [Crawler guide](src/m1_crawling/README.md) |
| M2 · Parsing | [M2 notebook](notebooks/m2/M2.ipynb), set `RANGES` and checkpoint paths | [Parser guide](src/m2_parsing/README.md) |
| M3 · Data preparation | [M3 notebook](notebooks/m3/M3_matching.ipynb), `prepare_dataset` | [Matching guide](src/m3_matching/MATCHING_M3.md) |
| M3 · Pipeline 1 (Original) | `run_m3_pipeline1_original.ps1`, `python -m src.m3_matching.ml_original` | [Pipeline 1 guide](docs/m3_pipeline1_original/README.md) |
| M3 · Pipeline 2 (Masking) | `run_m3_pipeline2_masking.ps1`, `python -m src.m3_matching.ml_masking` | [Pipeline 2 guide](docs/m3_pipeline2_masking/README.md) |

For M1, keep assigned IDs in a local UTF-8 file, one ID per line, and configure `S2_API_KEY` if available. Follow the crawler guide for checkpoints and recovery. M2 requires access to selected M1 checkpoints and records papers without LaTeX as empty.

Try the implemented M3 preparation workflow on sample data:

```bash
python -m src.m3_matching.prepare_dataset --demo
```

**Status on the merged M3 branch:** M3 cleaning, labeling, feature extraction, pair preparation, and publication-disjoint splitting are implemented, together with two ML pipelines: **Pipeline 1** (`ml_original/`, LR14 + LightGBM14 on the original pool) and **Pipeline 2** (`ml_masking/`, metadata masking with the same split). The older `ml/` (LR13 V2) and `ml_v3/` code is kept as historical reference. `src/m3_matching/run_m3` remains a legacy stub and is **not** the ML entry point; use the Pipeline 1/2 runners below.

## M3 pipelines

Both pipelines share the frozen publication split (`configs/m3_ml/`), the five Range `dataset_pairs.parquet` inputs, and the same 14 features (`doi_match`, title, author, year, citation count). Holdouts are publication-disjoint, and MRR@5 is averaged over known in-pool matches.

| Pipeline | Code and runner | Role |
| --- | --- | --- |
| Pipeline 1 · Original | `src/m3_matching/ml_original/`, `run_m3_pipeline1_original.ps1` | LR14 (primary) and LightGBM14 on the unmodified candidate pool |
| Pipeline 2 · Metadata masking | `src/m3_matching/ml_masking/`, `run_m3_pipeline2_masking.ps1` | Masks ~50% of query metadata with a seeded SHA-256 rule and retrains LR14/LightGBM14 on the same split |
| Legacy · LR13 V2 | `src/m3_matching/ml/`, `run_m3_ml.ps1` | Historical 13-feature LR13 pipeline kept only for reconciliation |
| Legacy · V3 | `src/m3_matching/ml_v3/` | Historical experiments, not an entry point |

Environment (Windows x64, CPython 3.13):

```powershell
py -3.13 -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install -r src/requirements.txt -r requirements-m3-ml.txt
& $py -m pip install rapidfuzz==3.14.6 threadpoolctl==3.8.0
```

Pipeline 1 inputs live in `data/m3/pipeline1_original_inputs_20261204/` (five `range_N` folders, `drive_sources.json`, `automatic_publications.json`, and a verified `source_audit*.json`); Pipeline 2 metadata lives in `data/m3/pipeline2_masking_metadata_20261204/`. Both runners accept `check`, `prepare`, `train`, `test`, `export`, `audit`, and `all`, and stop at the first failed gate.

```powershell
# Pipeline 1 — Original
.\run_m3_pipeline1_original.ps1 -Phase check -InputDir data/m3/pipeline1_original_inputs_20261204 -SourceAudit <source_audit.json>
.\run_m3_pipeline1_original.ps1 -Phase all -InputDir data/m3/pipeline1_original_inputs_20261204 -SourceAudit <source_audit.json> -RunDir outputs/m3_ml_original/<RunId>

# Pipeline 2 — Metadata masking (uses the frozen Pipeline 1 run as baseline)
.\run_m3_pipeline2_masking.ps1 -Phase check -InputDir data/m3/pipeline1_original_inputs_20261204 -MetadataDir data/m3/pipeline2_masking_metadata_20261204 -BaselineRun outputs/m3_ml_original/<RunId> -Policy configs/m3_pipeline2_masking/masking_policy.json -Report <preflight.json>
.\run_m3_pipeline2_masking.ps1 -Phase all -InputDir data/m3/pipeline1_original_inputs_20261204 -MetadataDir data/m3/pipeline2_masking_metadata_20261204 -BaselineRun outputs/m3_ml_original/<RunId> -Policy configs/m3_pipeline2_masking/masking_policy.json -Report <preflight.json> -RunDir outputs/m3_ml_masking/<RunId>
```

`check` verifies the five input SHA-256 values against `configs/m3_ml/split_manifest.json` before any output is written; never edit a hash to accept a different file. Do not use per-Range splits for either pipeline. See the [workspace map](docs/m3_pipeline_index.md) for ownership and artifact locations.

## Repository layout

```text
arXir_project/
├── src/
│   ├── common/              Shared configuration and schemas
│   ├── m1_crawling/         Acquisition, checkpoints, recovery, references
│   ├── m2_parsing/          LaTeX parsing, hierarchy, deduplication
│   ├── m3_matching/         Cleaning, labels, features, pair datasets, audit
│   │   ├── ml_original/     Pipeline 1 · Original LR14/LightGBM14
│   │   ├── ml_masking/      Pipeline 2 · Metadata masking
│   │   ├── ml/              Legacy LR13 V2 ML and evaluation
│   │   └── ml_v3/           Legacy V3 experiments
│   └── requirements.txt
├── configs/                 Frozen splits, manifests, and masking policy
├── run_m3_pipeline1_original.ps1
├── run_m3_pipeline2_masking.ps1
├── run_m3_ml.ps1            Legacy LR13 V2 runner
├── notebooks/               M1, M2, and M3 workflows
├── docs/                    Milestone, pipeline, and dataset documentation
├── tests/                   Automated checks
├── figures/                 Charts, original diagrams, and poster
└── data/                    Local datasets and checkpoints, ignored by Git
```

M2 writes `elements.jsonl`, `hierarchy.jsonl`, `bibtex.jsonl`, and `metrics_m2.json`. M3 preparation produces Train, Validation, Test, and combined pair Parquet files. The reported final dataset contains `papers`, `references`, `elements`, `hierarchy`, `bibtex`, and `predictions`. Keep checkpoints, credentials, and local assigned-ID files out of Git.

## Validation

Install the ML extras first, then always invoke pytest through the interpreter (`python -m pytest`, not the bare `pytest` script) so `src` is importable:

```bash
python -m pip install -r requirements-m3-ml.txt
python -m pytest -q tests
```

Focused checks:

```bash
python -m pytest -q tests/test_m3_matching.py      # data prep, labels, features, recovery
python -m pytest -q tests/test_m3_ml_contract.py   # tiny synthetic end-to-end ML pipeline
python -m pytest -q tests/test_m3_original_pipeline.py tests/test_official_mrr.py  # Pipeline 1 and MRR@5 contract
```

`test_m3_ml_contract.py` builds a tiny five-Range snapshot on the fly and exercises prepare, split, streaming export, model-lock, audit, and dry-run without fitting full models or scoring the real Test set. Automated checks complement structural QA and semantic review of actual data; reported experiment metrics are documented in the poster and report.

## Team and datasets

| Member | Student ID | Hugging Face dataset |
| --- | --- | --- |
| Bùi Minh Đức | 21127596 | [MinDuc2412/21127596](https://huggingface.co/datasets/MinDuc2412/21127596) |
| Võ Tấn An | 24127318 | [torusama/24127318-group-6](https://huggingface.co/datasets/torusama/24127318-group-6) |
| Nguyễn Phạm Tuấn Đạt | 24127342 | [juanedas/24127342](https://huggingface.co/datasets/juanedas/24127342) |
| Huỳnh Đức Dương | 24127348 | [Duong-Huynh/24127348](https://huggingface.co/datasets/Duong-Huynh/24127348) |
| Trần Quốc Hiếu | 24127372 | [tranquochieu131006/24127372](https://huggingface.co/datasets/tranquochieu131006/24127372) |

Built for Introduction to Data Science at the Faculty of Information Technology, University of Science, VNU-HCM.
