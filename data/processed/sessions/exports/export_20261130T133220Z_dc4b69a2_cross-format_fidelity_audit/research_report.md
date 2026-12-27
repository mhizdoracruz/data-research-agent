# Cross-Format Fidelity Audit

## Document & Cryptographic Provenance

- **Author:** Empirical Quality Gate
- **Generated (UTC):** 2026-11-30T13:32:20.274073+00:00
- **Exporter Version:** `B5.0.0`
- **Session ID:** `sess_20261130T133220Z_c44dc0ec`
- **Dataset Title:** fidelity_study (`local_upload`)
- **Active Immutable Version:** `sess_20261130T133220Z_c44dc0ec_v0002` (2 lineage version(s) verified)
- **Active Table Path:** `data\processed\sessions\sess_20261130T133220Z_c44dc0ec_v0002.csv`
- **Dataset SHA-256:** `4a653fd4516fb9f6783ffdfc968d9b3108faacbe6a84a5d3f8474760c05a0fc4` (Verified: `True`)
- **Dimensions:** 6 rows × 3 columns
- **Selected Variables:** `Sector`, `RD_Spend`, `Revenue`

## Audit & Diagnostic Warnings

- Scope alignment note: 1 active selected variable(s) (Sector) were not included in the attached descriptive run.

## 2. Dataset Schema & Variable Profiles (Phase B1)

| Variable | Semantic_Role | Dtype | Non_Null | Missing | Unique |
| --- | --- | --- | --- | --- | --- |
| Sector | categorical | unknown | 6 | 0 | 2 |
| RD_Spend | numeric_continuous | unknown | 6 | 0 | 6 |
| Revenue | numeric_continuous | unknown | 6 | 0 | 6 |

## 3. Data Preparation & Immutable Version Lineage (Phase B2)

| Version_ID | Active | Created_UTC | Rows | Cols | Operation_Summary | SHA256_Checksum |
| --- | --- | --- | --- | --- | --- | --- |
| sess_20261130T133220Z_c44dc0ec_v0001_baseline | No | 2026-11-30T13:32:20.137694+00:00 | 6 | 3 | Immutable post-selection baseline version. | 4a653fd4516fb9f6783ffdfc968d9b3108faacbe6a84a5d3f8474760c05a0fc4 |
| sess_20261130T133220Z_c44dc0ec_v0002 | Yes | 2026-11-30T13:32:20.160013+00:00 | 6 | 3 | No-op preparation snapshot. | 4a653fd4516fb9f6783ffdfc968d9b3108faacbe6a84a5d3f8474760c05a0fc4 |

## 4. Exploratory & Descriptive Statistics (Phase B3) — `2026-11-30T13:32:20.229373+00:00`

### 4.1 Numeric Variable Summaries

| column | total_rows | count | missing | non_numeric_coerced | mean | std | variance | std_error | min_val | q25 | median | q75 | max_val | iqr | skewness | kurtosis | cv_pct |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| RD_Spend | 6 | 6 | 0 | 0 | 22.5 | 9.3541 | 87.5 | 3.8188 | 10.0 | 16.25 | 22.5 | 28.75 | 35.0 | 12.5 | 0.0 | -1.2 | 41.57 |
| Revenue | 6 | 6 | 0 | 0 | 225.6667 | 91.9667 | 8457.8667 | 37.5452 | 105.0 | 161.5 | 227.0 | 286.5 | 349.0 | 125.0 | 0.0131 | -1.2796 | 40.75 |

### 4.5 Descriptive Figures Included

- **Distribution of RD_Spend** (`histogram`): n = 6 valid observations — Variables: RD_Spend
- **Distribution of Revenue** (`histogram`): n = 6 valid observations — Variables: Revenue
- **Category Distribution: Sector** (`bar_frequency`): Top 2 categories — Variables: Sector
- **Pearson Correlation Matrix** (`heatmap`): Pairwise linear correlation coefficients (r) — Variables: RD_Spend, Revenue

## 5. Inferential & Econometric Analysis (Phase B4, α = 0.05) — `2026-11-30T13:32:20.259925+00:00`

### 5.1 Multivariable OLS Regression (HC3 Robust Standard Errors) (`ols_multiple_regression`)

- **Headline Finding:** OLS model explains 99.9% of variance in Revenue (Adj. R²=0.999, F p=0.0000).
- **Sample Size Used:** 6
- **Significance Level (α):** 0.05
- **User-Selected Parameters:** `{"dependent_variable": "Revenue", "independent_variables": ["RD_Spend"]}`

Estimated multivariable OLS with HC3 heteroscedasticity-robust standard errors across n=6 complete observations. Overall model fit is R²=0.999 (Adjusted R²=0.999).

#### Summary Diagnostics

| Diagnostic_Metric | Value |
| --- | --- |
| r_squared | 0.9994 |
| adjusted_r_squared | 0.9992 |
| f_statistic | 3371.5459 |
| f_p_value | 0.0 |
| aic | 29.93 |
| bic | 29.52 |
| dropped_incomplete_rows | 0 |
| coerced_non_numeric_by_col | {} |

#### Parameter / Group Estimates

| Term | Coefficient | Robust_SE_HC3 | t_stat | p_value | CI_Lower | CI_Upper | VIF |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Intercept | 4.5238 | 4.8977 | 0.9237 | 0.3557 | -5.0755 | 14.1231 | — |
| RD_Spend | 9.8286 | 0.1693 | 58.065 | 0.0 | 9.4968 | 10.1603 | — |
