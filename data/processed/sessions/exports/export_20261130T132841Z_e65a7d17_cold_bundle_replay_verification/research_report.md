# Cold Bundle Replay Verification

## Document & Cryptographic Provenance

- **Author:** Reproducibility Auditor
- **Generated (UTC):** 2026-11-30T13:28:41.508427+00:00
- **Exporter Version:** `B5.0.0`
- **Session ID:** `sess_20261130T132841Z_9ef69375`
- **Dataset Title:** replay_source (`local_upload`)
- **Active Immutable Version:** `sess_20261130T132841Z_9ef69375_v0002` (2 lineage version(s) verified)
- **Active Table Path:** `data\processed\sessions\sess_20261130T132841Z_9ef69375_v0002.csv`
- **Dataset SHA-256:** `24a21efb03e7f0d96cd942749363d62d4c2ce18321c615d529c1e76d63c802d8` (Verified: `True`)
- **Dimensions:** 6 rows × 2 columns
- **Selected Variables:** `Advertising`, `Sales`

## Audit & Diagnostic Warnings

- Phase B3 descriptive statistics payload was not attached; descriptive section omitted.

## 2. Dataset Schema & Variable Profiles (Phase B1)

| Variable | Semantic_Role | Dtype | Non_Null | Missing | Unique |
| --- | --- | --- | --- | --- | --- |
| Advertising | numeric_continuous | unknown | 6 | 0 | 6 |
| Sales | numeric_continuous | unknown | 6 | 0 | 6 |

## 3. Data Preparation & Immutable Version Lineage (Phase B2)

| Version_ID | Active | Created_UTC | Rows | Cols | Operation_Summary | SHA256_Checksum |
| --- | --- | --- | --- | --- | --- | --- |
| sess_20261130T132841Z_9ef69375_v0001_baseline | No | 2026-11-30T13:28:41.393967+00:00 | 6 | 2 | Immutable post-selection baseline version. | 24a21efb03e7f0d96cd942749363d62d4c2ce18321c615d529c1e76d63c802d8 |
| sess_20261130T132841Z_9ef69375_v0002 | Yes | 2026-11-30T13:28:41.428994+00:00 | 6 | 2 | No-op preparation snapshot. | 24a21efb03e7f0d96cd942749363d62d4c2ce18321c615d529c1e76d63c802d8 |

## 5. Inferential & Econometric Analysis (Phase B4, α = 0.05) — `2026-11-30T13:28:41.497187+00:00`

### 5.1 Bivariate Correlation Analysis (Pearson r & Spearman rho) (`correlation_analysis`)

- **Headline Finding:** Strongest linear correlation: Advertising vs Sales (r=+1.000, p=0.0000).
- **Sample Size Used:** 6
- **Significance Level (α):** 0.05
- **User-Selected Parameters:** `{"variables": ["Advertising", "Sales"]}`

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
| Advertising | Sales | 6 | 0.9998 | 0.0 | 1.0 | 0.0 | True |
