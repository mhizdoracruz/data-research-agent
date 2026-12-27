# Census Data — Empirical Research Report

## Document & Cryptographic Provenance

- **Author:** Data & Research Agent
- **Generated (UTC):** 2026-11-28T17:13:11.803552+00:00
- **Exporter Version:** `B5.0.0`
- **Session ID:** `sess_20261128T170708Z_41c7fa95`
- **Dataset Title:** Census Data (`local_upload`)
- **Active Immutable Version:** `sess_20261128T170708Z_41c7fa95_v0003` (3 lineage version(s) verified)
- **Active Table Path:** `data\processed\sessions\sess_20261128T170708Z_41c7fa95_v0003.csv`
- **Dataset SHA-256:** `3c56a90cb0507622e78102d3a391375d5b28110e7e0486a5174e8632f9b04f2a` (Verified: `True`)
- **Dimensions:** 487 rows × 6 columns
- **Selected Variables:** `census_year`, `state_fips_code`, `age`, `sex`, `race_general`, `marital_status`

## Audit & Diagnostic Warnings

- Phase B4 inferential analysis payload was not attached; inferential section omitted.
- [B3] {'code': 'FREQUENCY_TABLE_TRUNCATED', 'severity': 'info', 'variable': 'state_fips_code', 'message': "Showing top 10 of 47 categories in 'state_fips_code' (37 omitted)."}

## 2. Dataset Schema & Variable Profiles (Phase B1)

| Variable | Semantic_Role | Dtype | Non_Null | Missing | Unique |
| --- | --- | --- | --- | --- | --- |
| census_year | temporal | unknown | 487 | 0 | 1 |
| state_fips_code | categorical | unknown | 487 | 0 | 47 |
| age | numeric_continuous | unknown | 487 | 0 | 87 |
| sex | categorical | unknown | 487 | 0 | 2 |
| race_general | categorical | unknown | 487 | 0 | 8 |
| marital_status | categorical | unknown | 487 | 0 | 6 |

## 3. Data Preparation & Immutable Version Lineage (Phase B2)

| Version_ID | Active | Created_UTC | Rows | Cols | Operation_Summary | SHA256_Checksum |
| --- | --- | --- | --- | --- | --- | --- |
| sess_20261128T170708Z_41c7fa95_v0001_baseline | No | 2026-11-28T17:08:28.638787+00:00 | 500 | 6 | Immutable post-selection baseline version. | 0d6e7f5fcbd1c9535e152a0d48d76c62ee281da07afa441826956db2d864e7e0 |
| sess_20261128T170708Z_41c7fa95_v0002 | No | 2026-11-28T17:11:46.397306+00:00 | 500 | 6 | [census_year] Trimmed whitespace (0 cell(s) converted).; [age] Capped 0 outlier value(s) to bounds [-34.0000, 102.0000]. | 0d6e7f5fcbd1c9535e152a0d48d76c62ee281da07afa441826956db2d864e7e0 |
| sess_20261128T170708Z_41c7fa95_v0003 | Yes | 2026-11-28T17:11:52.548926+00:00 | 487 | 6 | Deduplicated rows (subset=all, keep='first'): removed 13 duplicate(s). | 3c56a90cb0507622e78102d3a391375d5b28110e7e0486a5174e8632f9b04f2a |

## 4. Exploratory & Descriptive Statistics (Phase B3) — `2026-11-28T17:12:11.692018+00:00`

### 4.1 Numeric Variable Summaries

| column | total_rows | count | missing | non_numeric_coerced | mean | std | variance | std_error | min_val | q25 | median | q75 | max_val | iqr | skewness | kurtosis | cv_pct |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| age | 487 | 487 | 0 | 0 | 35.6448 | 21.7109 | 471.3653 | 0.9838 | 0 | 18 | 35 | 51 | 93 | 33 | 0.2887 | -0.7308 | 60.91 |

### 4.2.1 Frequency Distribution: `state_fips_code`

| Category | Count | Pct |
| --- | --- | --- |
| California | 57 | 11.7 |
| New York | 41 | 8.42 |
| Texas | 37 | 7.6 |
| Florida | 36 | 7.39 |
| Pennsylvania | 24 | 4.93 |
| Ohio | 23 | 4.72 |
| Illinois | 21 | 4.31 |
| Georgia | 18 | 3.7 |
| Indiana | 17 | 3.49 |
| New Jersey | 15 | 3.08 |

### 4.2.2 Frequency Distribution: `sex`

| Category | Count | Pct |
| --- | --- | --- |
| Male | 257 | 52.77 |
| Female | 230 | 47.23 |

### 4.2.3 Frequency Distribution: `race_general`

| Category | Count | Pct |
| --- | --- | --- |
| White | 351 | 72.07 |
| Black | 71 | 14.58 |
| Other | 25 | 5.13 |
| Two major races | 15 | 3.08 |
| Other Asian or Pacific Islander | 13 | 2.67 |
| Chinese | 8 | 1.64 |
| American Indian or Alaska Native | 3 | 0.62 |
| Japanese | 1 | 0.21 |

### 4.2.4 Frequency Distribution: `marital_status`

| Category | Count | Pct |
| --- | --- | --- |
| Never married/single | 214 | 43.94 |
| Married/spouse present | 187 | 38.4 |
| Divorced | 38 | 7.8 |
| Widowed | 31 | 6.37 |
| Married/spouse absent | 14 | 2.87 |
| Separated | 3 | 0.62 |

### 4.3.1 Cross-Tabulation: `state_fips_code` × `sex`

| state_fips_code | Female | Male | Total |
| --- | --- | --- | --- |
| Alabama | 3 | 2 | 5 |
| Arizona | 4 | 3 | 7 |
| Arkansas | 1 | 0 | 1 |
| California | 30 | 27 | 57 |
| Colorado | 1 | 3 | 4 |
| Connecticut | 2 | 2 | 4 |
| Delaware | 2 | 0 | 2 |
| District of Columbia | 1 | 1 | 2 |
| Florida | 20 | 16 | 36 |
| Georgia | 8 | 10 | 18 |
| Hawaii | 2 | 0 | 2 |
| Idaho | 0 | 1 | 1 |
| Illinois | 12 | 9 | 21 |
| Indiana | 9 | 8 | 17 |
| Iowa | 3 | 2 | 5 |
| Kansas | 1 | 2 | 3 |
| Kentucky | 2 | 4 | 6 |
| Louisiana | 2 | 10 | 12 |
| Maine | 0 | 1 | 1 |
| Maryland | 4 | 6 | 10 |
| Massachusetts | 8 | 3 | 11 |
| Michigan | 5 | 9 | 14 |
| Minnesota | 6 | 4 | 10 |
| Mississippi | 3 | 2 | 5 |
| Missouri | 4 | 6 | 10 |
| Montana | 0 | 1 | 1 |
| Nebraska | 0 | 1 | 1 |
| Nevada | 2 | 2 | 4 |
| New Hampshire | 1 | 2 | 3 |
| New Jersey | 10 | 5 | 15 |
| New Mexico | 1 | 2 | 3 |
| New York | 22 | 19 | 41 |
| North Carolina | 2 | 6 | 8 |
| Ohio | 11 | 12 | 23 |
| Oklahoma | 2 | 4 | 6 |
| Oregon | 3 | 3 | 6 |
| Pennsylvania | 11 | 13 | 24 |
| Rhode Island | 1 | 1 | 2 |
| South Carolina | 4 | 6 | 10 |
| Tennessee | 3 | 4 | 7 |
| Texas | 16 | 21 | 37 |
| Utah | 1 | 1 | 2 |
| Virginia | 1 | 6 | 7 |
| Washington | 3 | 8 | 11 |
| West Virginia | 0 | 1 | 1 |
| Wisconsin | 2 | 8 | 10 |
| Wyoming | 1 | 0 | 1 |
| Total | 230 | 257 | 487 |

### 4.5 Descriptive Figures Included

- **Temporal Trajectory Across census_year** (`time_series`): Variables: age — Variables: census_year, age
- **Distribution of age** (`histogram`): n = 487 valid observations — Variables: age
- **Category Distribution: state_fips_code** (`bar_frequency`): Top 15 categories — Variables: state_fips_code
- **Category Distribution: sex** (`bar_frequency`): Top 2 categories — Variables: sex
- **state_fips_code by sex** (`grouped_bar`): Aggregation: count | Normalize: none — Variables: state_fips_code, sex
