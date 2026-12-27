# HTTP End-to-End Empirical Report

## Document & Cryptographic Provenance

- **Author:** Dorathy Dominic
- **Generated (UTC):** 2026-12-26T10:09:56.557771+00:00
- **Exporter Version:** `B5.0.0`
- **Session ID:** `sess_20261226T100956Z_ab2dd0a9`
- **Dataset Title:** End-to-End Empirical Study (`local_upload`)
- **Active Immutable Version:** `sess_20261226T100956Z_ab2dd0a9_v0002` (2 lineage version(s) verified)
- **Active Table Path:** `data\processed\sessions\sess_20261226T100956Z_ab2dd0a9_v0002.csv`
- **Dataset SHA-256:** `86397fe817706bcb4e0aa727fc79647168ba9f2c845b9068ef0ee0075a8d4d27` (Verified: `True`)
- **Dimensions:** 8 rows × 3 columns
- **Selected Variables:** `Region`, `Spend`, `Revenue`

## 1. Research Question

Does marketing spend correlate with regional revenue?

## 2. Dataset Schema & Variable Profiles (Phase B1)

| Variable | Semantic_Role | Dtype | Non_Null | Missing | Unique |
| --- | --- | --- | --- | --- | --- |
| Region | categorical | unknown | 8 | 0 | 2 |
| Spend | numeric_continuous | unknown | 8 | 0 | 8 |
| Revenue | numeric_continuous | unknown | 8 | 0 | 8 |

## 3. Data Preparation & Immutable Version Lineage (Phase B2)

| Version_ID | Active | Created_UTC | Rows | Cols | Operation_Summary | SHA256_Checksum |
| --- | --- | --- | --- | --- | --- | --- |
| sess_20261226T100956Z_ab2dd0a9_v0001_baseline | No | 2026-12-26T10:09:56.245503+00:00 | 8 | 3 | Immutable post-selection baseline version. | be180acc0215c098475b1bc4c61ec5dfc5f193cb6b2e1766429263a5053a3f78 |
| sess_20261226T100956Z_ab2dd0a9_v0002 | Yes | 2026-12-26T10:09:56.321773+00:00 | 8 | 3 | [Revenue] Imputed 1 cell(s) with mean=167.8571. | 86397fe817706bcb4e0aa727fc79647168ba9f2c845b9068ef0ee0075a8d4d27 |

## 4. Exploratory & Descriptive Statistics (Phase B3) — `2026-12-26T10:09:56.456213+00:00`

### 4.1 Numeric Variable Summaries

| column | total_rows | count | missing | non_numeric_coerced | mean | std | variance | std_error | min_val | q25 | median | q75 | max_val | iqr | skewness | kurtosis | cv_pct |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Spend | 8 | 8 | 0 | 0 | 18.0 | 5.8554 | 34.2857 | 2.0702 | 10.0 | 13.5 | 18.0 | 22.5 | 26.0 | 9.0 | 0.0 | -1.596 | 32.53 |
| Revenue | 8 | 8 | 0 | 0 | 167.8571 | 41.6497 | 1734.6939 | 14.7254 | 100.0 | 141.25 | 171.4286 | 195.0 | 225.0 | 53.75 | -0.2794 | -0.6172 | 24.81 |

### 4.2.1 Frequency Distribution: `Region`

| Category | Count | Pct |
| --- | --- | --- |
| North | 4 | 50.0 |
| South | 4 | 50.0 |

### 4.5 Descriptive Figures Included

- **Distribution of Spend** (`histogram`): n = 8 valid observations — Variables: Spend
- **Distribution of Revenue** (`histogram`): n = 8 valid observations — Variables: Revenue
- **Category Distribution: Region** (`bar_frequency`): Top 2 categories — Variables: Region
- **Pearson Correlation Matrix** (`heatmap`): Pairwise linear correlation coefficients (r) — Variables: Spend, Revenue

## 5. Inferential & Econometric Analysis (Phase B4, α = 0.05) — `2026-12-26T10:09:56.521010+00:00`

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

### 5.2 Parametric Group Comparison (Welch's Two-Sample t-Test) (`group_comparison_parametric`)

- **Headline Finding:** Welch's Two-Sample t-Test shows statistically significant difference in Revenue across Region (stat=-3.576, p=0.0130).
- **Sample Size Used:** 8
- **Significance Level (α):** 0.05
- **User-Selected Parameters:** `{"group_variable": "Region", "outcome_variable": "Revenue"}`

Compared 2 groups of 'Region' on 'Revenue' using Welch's Two-Sample t-Test (p=0.0130).

#### Summary Diagnostics

| Diagnostic_Metric | Value |
| --- | --- |
| test_used | Welch's Two-Sample t-Test |
| test_statistic | -3.5762 |
| p_value | 0.013 |
| levene_p_value | 0.7302 |
| unequal_variance_detected | False |
| excluded_singleton_groups | [] |
| dropped_missing_or_invalid_rows | 0 |
| cohens_d | -2.5288 |

#### Parameter / Group Estimates

| Group | n | Mean | SD | SE |
| --- | --- | --- | --- | --- |
| North | 4 | 135.7143 | 28.4462 | 14.2231 |
| South | 4 | 200.0 | 21.9848 | 10.9924 |
