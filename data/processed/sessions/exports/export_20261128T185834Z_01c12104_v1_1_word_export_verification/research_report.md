# v1.1 Word Export Verification

## Document & Cryptographic Provenance

- **Author:** Research Analyst
- **Generated (UTC):** 2026-11-28T18:58:34.365936+00:00
- **Exporter Version:** `B5.0.0`
- **Session ID:** `sess_20261128T185834Z_e2396d15`
- **Dataset Title:** b5_docx (`local_upload`)
- **Active Immutable Version:** `sess_20261128T185834Z_e2396d15_v0002` (2 lineage version(s) verified)
- **Active Table Path:** `data\processed\sessions\sess_20261128T185834Z_e2396d15_v0002.csv`
- **Dataset SHA-256:** `86397fe817706bcb4e0aa727fc79647168ba9f2c845b9068ef0ee0075a8d4d27` (Verified: `True`)
- **Dimensions:** 8 rows × 3 columns
- **Selected Variables:** `Region`, `Spend`, `Revenue`

## 1. Research Question

Does native Word export include formatted schema, descriptive, and statistical tables?

## Executive Synthesis

Automated v1.1 verification test.

## Audit & Diagnostic Warnings

- Scope alignment note: 1 active selected variable(s) (Spend) were not included in the attached descriptive run.

## 2. Dataset Schema & Variable Profiles (Phase B1)

| Variable | Semantic_Role | Dtype | Non_Null | Missing | Unique |
| --- | --- | --- | --- | --- | --- |
| Region | categorical | unknown | 8 | 0 | 2 |
| Spend | numeric_continuous | unknown | 8 | 0 | 8 |
| Revenue | numeric_continuous | unknown | 8 | 0 | 8 |

## 3. Data Preparation & Immutable Version Lineage (Phase B2)

| Version_ID | Active | Created_UTC | Rows | Cols | Operation_Summary | SHA256_Checksum |
| --- | --- | --- | --- | --- | --- | --- |
| sess_20261128T185834Z_e2396d15_v0001_baseline | No | 2026-11-28T18:58:34.295967+00:00 | 8 | 3 | Immutable post-selection baseline version. | be180acc0215c098475b1bc4c61ec5dfc5f193cb6b2e1766429263a5053a3f78 |
| sess_20261128T185834Z_e2396d15_v0002 | Yes | 2026-11-28T18:58:34.318092+00:00 | 8 | 3 | [Revenue] Imputed 1 cell(s) with mean=167.8571. | 86397fe817706bcb4e0aa727fc79647168ba9f2c845b9068ef0ee0075a8d4d27 |

## 4. Exploratory & Descriptive Statistics (Phase B3) — `2026-11-26T20:00:00+00:00`

### 4.1 Numeric Variable Summaries

| variable | count | mean | std | median |
| --- | --- | --- | --- | --- |
| Revenue | 8 | 150.0 | 45.2 | 148.0 |

### 4.2.1 Frequency Distribution: `Region`

| Category | Count | Pct |
| --- | --- | --- |
| North | 4 | 50.0 |
| South | 4 | 50.0 |

### 4.5 Descriptive Figures Included

- **Revenue by Observation** (`bar_frequency`): Descriptive baseline distribution — Variables: Region, Revenue

## 5. Inferential & Econometric Analysis (Phase B4, α = 0.05) — `2026-11-28T18:58:34.360989+00:00`

### 5.1 Bivariate Correlation Analysis (Pearson r & Spearman rho) (`correlation_analysis`)

- **Headline Finding:** Strongest linear correlation: Spend vs Revenue (r=+0.910, p=0.0017).
- **Sample Size Used:** 8
- **Significance Level (α):** 0.05
- **User-Selected Parameters:** `{"variables": ["Spend", "Revenue"]}`

Evaluated 1 variable pair(s) (1 defined). Comparing Pearson r and Spearman rho verifies whether associations are linear or monotonic.

#### Summary Diagnostics

| Diagnostic_Metric | Value |
| --- | --- |
| pairs_evaluated | 1 |
| pairs_defined | 1 |
| coerced_non_numeric_by_col | {} |

#### Parameter / Group Estimates

| Variable_1 | Variable_2 | n | Pearson_r | Pearson_p | Spearman_rho | Spearman_p | Significant_at_alpha |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Spend | Revenue | 8 | 0.9096 | 0.0017 | 0.9286 | 0.0009 | True |
