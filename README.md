# Autonomous Data Research & Econometric Analysis Agent

An autonomous quantitative research system built with **Python**, **Google Gemini**, **Tavily Search**, **SciPy/Pandas**, and **Streamlit**. Given a natural-language research question (and an optional local dataset), the agent plans a multi-stage workflow, discovers or ingests time-indexed datasets, enforces strict temporal and statistical quality audits, runs econometric diagnostics, generates high-DPI charts, and synthesizes a grounded executive report in **Markdown** and **Microsoft Word (`.docx`)**.

## Architecture & Pipeline Stages

1. **Task Planning (`agent/planner.py`)**: Decomposes research questions into structured schemas (`TaskPlan`) specifying primary variables, geography, target year range, frequency, and ordered execution steps.
2. **Online Discovery & Retrieval (`agent/tools/dataset_search.py`, `dataset_download.py`)**: Queries authoritative statistical sources, ranks candidates by domain credibility (`gov.ng`, `worldbank.org`, `imf.org`), and downloads direct tabular files (`.csv`, `.xlsx`, `.json`) or extracts HTML statistical tables.
3. **Temporal & Structural Quality Audit (`agent/tools/data_quality.py`)**: Verifies explicit time columns (`Year`, `Quarter`, `Month`, `Date`), standardizes timestamps (`timestamp_iso`), detects panel structures, sanitizes non-finite/percentage values, flags temporal gaps, and rejects undated static tables.
4. **Econometric & Statistical Engine (`agent/tools/stats_tools.py`)**:
   - **Calendar-Elapsed OLS Regressions**: Uses true elapsed calendar time rather than row indices so missing periods never distort slopes.
   - **OLS Assumption Diagnostics**: Durbin–Watson & lag-1 residual autocorrelation, Breusch–Pagan heteroscedasticity, and Jarque–Bera normality tests.
   - **Time-Series Diagnostics**: ADF-style unit-root stationarity checks, calendar month/quarter ANOVA seasonality tests, and supremum Chow structural-break tests.
   - **Spurious-Trend Protection**: Computes both raw and linearly detrended Pearson correlations with Fisher-$z$ 95% confidence intervals.
   - **Rate & YoY Precision**: Separates percentage-point (`pp`) changes from relative percentage (`%`) changes and performs exact calendar-date Year-over-Year lookups.
5. **Visual & Report Synthesis (`agent/tools/viz_tools.py`, `report_tools.py`, `export_tools.py`)**: Renders 300-DPI Matplotlib diagnostics and compiles deterministic tables with grounded narrative insights into `.md` and `.docx` deliverables.

## Quickstart

```powershell
# 1. Activate virtual environment & install dependencies
.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 2. Verify environment & API connectivity
python main.py --check

# 3. Run the 34-scenario automated verification suite
python -m agent.test_data_quality
python -m agent.test_stats_tools
python -m agent.test_orchestrator

# 4. Run via CLI on a local dataset
python main.py "Analyze monthly headline and food inflation trends in Nigeria" --file data/raw/sample_ng_inflation.csv

# 5. Launch the Interactive Streamlit Research Studio
streamlit run interface/app.py