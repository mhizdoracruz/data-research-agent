"""
DATA RESEARCH AND ANALYSIS AGENT
Dual-Audience Interactive Research Studio (interface/app.py)

Designed for both non-technical decision-makers and technical econometricians:
- Step-by-step workspace with an explicit "Configure Analysis" tab
- Default Autonomous Online Discovery mode (enter a research question -> agent retrieves data, analyzes, and exports)
- One-click downloads for BOTH the verified cleaned dataset (.csv) AND the executive reports (.docx & .md)
- Plain-English executive cards alongside full econometric diagnostic tables
"""

import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pandas as pd
import streamlit as st

from agent.orchestrator import PipelineResult, ResearchOrchestrator
from agent.tools.export_tools import build_docx_bytes

RAW_DIR = PROJECT_ROOT / "data" / "raw"
UPLOAD_DIR = RAW_DIR / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

st.set_page_config(
    page_title="Research & Data Analysis Studio",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Subtle clean styling for cards and metric readability
st.markdown(
    """
    <style>
    .block-container { padding-top: 1.5rem; padding-bottom: 2rem; }
    div[data-testid="stMetric"] {
        background-color: #f8fafc;
        border: 1px solid #e2e8f0;
        padding: 0.75rem 1rem;
        border-radius: 0.5rem;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

if "run_history" not in st.session_state:
    st.session_state["run_history"] = []
if "active_run_idx" not in st.session_state:
    st.session_state["active_run_idx"] = None


def _load_preview_df(file_path: Path) -> pd.DataFrame:
    ext = file_path.suffix.lower()
    if ext == ".csv":
        return pd.read_csv(file_path)
    if ext == ".tsv":
        return pd.read_csv(file_path, sep="\t")
    if ext in (".xlsx", ".xls"):
        return pd.read_excel(file_path)
    if ext == ".json":
        return pd.read_json(file_path)
    raise ValueError(f"Unsupported file format: {ext}")


def _resolve_cleaned_csv(result: PipelineResult) -> tuple[bytes | None, str]:
    """Load the verified cleaned dataset CSV bytes for direct user download."""
    if not result.quality_report or not result.quality_report.cleaned_file_path:
        return None, "verified_dataset.csv"
    clean_path = Path(result.quality_report.cleaned_file_path)
    if not clean_path.is_absolute():
        clean_path = PROJECT_ROOT / clean_path
    if clean_path.is_file():
        return clean_path.read_bytes(), clean_path.name
    return None, clean_path.name


def _plain_english_trend(t) -> str:
    """Translate statistical trend metrics into clear non-technical language."""
    if t.trend_direction == "upward":
        direction_phrase = "showed a statistically meaningful **upward trend**"
    elif t.trend_direction == "downward":
        direction_phrase = "showed a statistically meaningful **downward trend**"
    elif t.trend_direction == "inconclusive_small_sample":
        direction_phrase = "changed over the window, though the **sample size is too small for firm statistical conclusions**"
    elif t.trend_direction == "caution_assumption_violation":
        direction_phrase = "moved over time, though **time-series volatility/autocorrelation requires cautious interpretation**"
    else:
        direction_phrase = "remained **statistically flat** without a consistent directional trend"

    pct_part = f" ({t.relative_pct_change:+.2f}% relative change)" if t.relative_pct_change is not None else ""
    return (
        f"**{t.variable}** {direction_phrase} from **{t.start_value:,.2f}** ({t.start_timestamp}) "
        f"to **{t.end_value:,.2f}** ({t.end_timestamp}), a net shift of **{t.net_change:+,.2f} {t.net_change_unit}**{pct_part}."
    )


# ============================================================
# SIDEBAR: DATA SOURCE & SESSION HISTORY
# ============================================================

with st.sidebar:
    st.title("📊 Research Studio")
    st.caption("Automated Data Discovery, Auditing & Analysis")

    st.subheader("Data Source")
    data_mode = st.radio(
        "How should the agent get data?",
        options=[
            "Find Data Online Automatically",
            "Upload My Own File (CSV / Excel / JSON)",
            "Use Built-in Sample Dataset",
        ],
        index=0,
        help="Choose 'Find Data Online Automatically' to let the agent search, download, and verify public datasets for your question.",
    )

    candidate_local_path: Path | None = None

    if data_mode == "Upload My Own File (CSV / Excel / JSON)":
        uploaded_file = st.file_uploader(
            "Upload Dataset",
            type=["csv", "xlsx", "xls", "tsv", "json"],
            help="Include a column with dates, months, quarters, or years.",
        )
        if uploaded_file is not None:
            saved_upload = UPLOAD_DIR / uploaded_file.name
            saved_upload.write_bytes(uploaded_file.getbuffer())
            candidate_local_path = saved_upload

    elif data_mode == "Use Built-in Sample Dataset":
        available_files = sorted(
            [
                p
                for p in RAW_DIR.glob("*")
                if p.is_file() and p.suffix.lower() in {".csv", ".xlsx", ".xls", ".tsv", ".json"}
            ]
        )
        if available_files:
            selected_name = st.selectbox("Select Sample File", options=[p.name for p in available_files])
            candidate_local_path = RAW_DIR / selected_name
        else:
            st.info("No sample files found in `data/raw/`.")

    st.divider()
    st.subheader("Past Runs in This Session")
    if st.session_state["run_history"]:
        labels = [item["label"] for item in st.session_state["run_history"]]
        chosen_idx = st.selectbox(
            "View Previous Result",
            options=list(range(len(labels))),
            index=st.session_state["active_run_idx"] or 0,
            format_func=lambda i: labels[i],
        )
        st.session_state["active_run_idx"] = chosen_idx
    else:
        st.caption("Your completed analyses will appear here.")


# ============================================================
# MAIN HEADER & RESEARCH QUESTION BAR
# ============================================================

st.header("Autonomous Data Research & Analysis Agent")
st.write(
    "Ask a research question below. The agent can **find relevant datasets online**, verify data quality, "
    "run your chosen statistical analyses, and package **both the cleaned dataset and the executive report** for download."
)

col_q, col_example = st.columns([3, 1])
with col_example:
    preset = st.selectbox(
        "Quick Example Prompts",
        options=[
            "Custom Question",
            "Analyze annual GDP growth rate in Nigeria from 2015 to 2024",
            "Analyze monthly headline and food inflation trends in Nigeria",
            "Examine global crude oil price trends and volatility from 2018 to 2025",
        ],
    )

default_prompt = (
    "Analyze annual GDP growth rate in Nigeria from 2015 to 2024"
    if preset == "Custom Question"
    else preset
)

with col_q:
    research_query = st.text_input(
        "Research Question",
        value=default_prompt,
        placeholder="e.g., Analyze annual GDP growth rate in Nigeria from 2015 to 2024",
    )


# ============================================================
# WORKSPACE TABS: CONFIGURE ANALYSIS vs. RESULTS
# ============================================================

tab_config, tab_summary, tab_data, tab_tech, tab_audit = st.tabs(
    [
        "⚙️ 1. Configure Analysis",
        "📋 2. Executive Brief & Downloads",
        "🗂️ 3. Retrieved Data & Charts",
        "📐 4. Technical & Econometric Details",
        "🛡️ 5. Data Audit & Execution Log",
    ]
)

# ------------------------------------------------------------
# TAB 1: CONFIGURE ANALYSIS (FOR BOTH NON-TECH & TECH USERS)
# ------------------------------------------------------------
with tab_config:
    st.subheader("Choose What Analysis You Want to Carry Out")
    st.caption("Select the analytical modules and options tailored to your needs.")

    cfg_col1, cfg_col2 = st.columns(2)

    with cfg_col1:
        st.markdown("**Core Analytical Modules**")
        run_trends = st.checkbox(
            "📈 Trend & Rate-of-Change Analysis",
            value=True,
            help="Measures overall direction, net change, average period change, and Year-over-Year shifts.",
        )
        run_correlations = st.checkbox(
            "🔗 Cross-Variable Relationship & Correlation",
            value=True,
            help="Tests whether two variables move together (and checks whether shared time trends distort the link).",
        )
        run_panel = st.checkbox(
            "🌍 Regional / Entity-Level Comparison (if panel data)",
            value=True,
            help="Compares performance across states, countries, or categories when multiple entities exist.",
        )

    with cfg_col2:
        st.markdown("**Advanced Diagnostics & Outputs**")
        run_econometrics = st.checkbox(
            "🧪 Econometric Validity & Stability Diagnostics",
            value=True,
            help="Checks autocorrelation, volatility shifts, seasonality, stationarity, and structural regime breaks.",
        )
        run_charts = st.checkbox(
            "📊 High-Resolution Diagnostic Charts",
            value=True,
            help="Generates time-series trajectory, period-change, and relationship scatter charts.",
        )
        run_narrative = st.checkbox(
            "📝 Plain-English Executive Report (.md & .docx)",
            value=True,
            help="Synthesizes findings into a downloadable Word brief and Markdown report.",
        )

    st.divider()

    adv_col1, adv_col2 = st.columns(2)
    with adv_col1:
        max_search_results = st.slider(
            "Online Search Breadth (candidates per search query)",
            min_value=2,
            max_value=8,
            value=4,
            disabled=(data_mode != "Find Data Online Automatically"),
        )
    with adv_col2:
        confidence_choice = st.selectbox(
            "Statistical Confidence Level",
            options=["95% Confidence (alpha = 0.05 — Standard)", "99% Confidence (alpha = 0.01 — Strict)", "90% Confidence (alpha = 0.10 — Exploratory)"],
            index=0,
        )

    # Optional Local Dataset Preview & Variable/Entity Selection
    prepared_local_path: Path | None = candidate_local_path
    selected_variables_note = ""

    if data_mode != "Find Data Online Automatically" and candidate_local_path is not None and candidate_local_path.is_file():
        st.divider()
        st.subheader(f"Dataset Preview & Variable Selection (`{candidate_local_path.name}`)")
        try:
            raw_df = _load_preview_df(candidate_local_path)
            m1, m2, m3 = st.columns(3)
            m1.metric("Rows", f"{len(raw_df):,}")
            m2.metric("Columns", f"{len(raw_df.columns)}")
            m3.metric("Missing Values", f"{int(raw_df.isna().sum().sum()):,}")

            st.dataframe(raw_df.head(10), use_container_width=True)

            all_cols = list(raw_df.columns)
            chosen_cols = st.multiselect(
                "Select columns to include in analysis (keep your Date/Year/Month column selected)",
                options=all_cols,
                default=all_cols,
            )
            filtered_df = raw_df[chosen_cols].copy() if chosen_cols else raw_df.copy()

            cat_cols = [
                col
                for col in filtered_df.select_dtypes(include=["object", "string", "category"]).columns
                if 2 <= filtered_df[col].nunique(dropna=True) <= 50
                and not any(k in col.lower() for k in ("date", "month", "quarter", "time", "period"))
            ]
            if cat_cols:
                filter_col = st.selectbox(
                    "Filter by Entity / Group (Optional)",
                    options=["All Entities"] + cat_cols,
                )
                if filter_col != "All Entities":
                    unique_vals = sorted(filtered_df[filter_col].dropna().astype(str).unique().tolist())
                    chosen_vals = st.multiselect(
                        f"Choose `{filter_col}` values",
                        options=unique_vals,
                        default=unique_vals,
                    )
                    if chosen_vals:
                        filtered_df = filtered_df[filtered_df[filter_col].astype(str).isin(chosen_vals)]

            if len(filtered_df) != len(raw_df) or list(filtered_df.columns) != all_cols:
                slice_path = UPLOAD_DIR / f"filtered_{candidate_local_path.stem}.csv"
                filtered_df.to_csv(slice_path, index=False)
                prepared_local_path = slice_path
                st.info(f"Filtered dataset ready: {len(filtered_df):,} rows × {len(filtered_df.columns)} columns.")

            if chosen_cols and len(chosen_cols) < len(all_cols):
                selected_variables_note = f" Focus specifically on these variables: {', '.join(chosen_cols)}."
        except Exception as exc:
            st.warning(f"Preview unavailable: {exc}")

    # Build user analysis preference instruction appended cleanly to query context
    chosen_modules = []
    if run_trends:
        chosen_modules.append("trend and rate-of-change analysis")
    if run_correlations:
        chosen_modules.append("cross-variable correlation analysis")
    if run_econometrics:
        chosen_modules.append("econometric residual and stability diagnostics")
    if run_panel:
        chosen_modules.append("entity-level panel comparison")

    st.divider()
    run_btn = st.button(
        "🚀 Run Research & Analysis",
        type="primary",
        use_container_width=True,
    )

    if run_btn:
        if not research_query.strip():
            st.error("Please enter a research question first.")
            st.stop()

        if data_mode != "Find Data Online Automatically" and prepared_local_path is None:
            st.warning("Please upload or select a local file, or switch Data Source to 'Find Data Online Automatically'.")
            st.stop()

        effective_query = research_query.strip() + selected_variables_note
        if chosen_modules:
            effective_query += f" [Requested analyses: {', '.join(chosen_modules)}]"

        status_msg = (
            "Searching online sources, downloading dataset, auditing quality, and running analysis..."
            if data_mode == "Find Data Online Automatically"
            else "Auditing local dataset, running statistical analysis, and compiling report..."
        )
        with st.spinner(status_msg):
            orchestrator = ResearchOrchestrator()
            result = orchestrator.run(
                research_question=effective_query,
                local_file_path=None if data_mode == "Find Data Online Automatically" else prepared_local_path,
                max_results_per_query=max_search_results,
            )

        ts_label = datetime.now().strftime("%H:%M:%S")
        short_q = research_query.strip()[:45] + ("..." if len(research_query.strip()) > 45 else "")
        st.session_state["run_history"].insert(
            0,
            {
                "label": f"[{ts_label}] ({result.status}) {short_q}",
                "result": result,
                "prefs": {
                    "trends": run_trends,
                    "correlations": run_correlations,
                    "econometrics": run_econometrics,
                    "panel": run_panel,
                    "charts": run_charts,
                    "narrative": run_narrative,
                },
            },
        )
        st.session_state["active_run_idx"] = 0
        st.success("Analysis complete! Switch to **2. Executive Brief & Downloads** or **3. Retrieved Data & Charts** above.")


# ============================================================
# RENDER ACTIVE RUN ACROSS RESULTS TABS
# ============================================================

active_item = (
    st.session_state["run_history"][st.session_state["active_run_idx"]]
    if st.session_state["active_run_idx"] is not None and st.session_state["run_history"]
    else None
)

# ------------------------------------------------------------
# TAB 2: EXECUTIVE BRIEF & DOWNLOADS (DATASET + REPORT)
# ------------------------------------------------------------
with tab_summary:
    if active_item is None:
        st.info("Configure your question in **1. Configure Analysis** and click **Run Research & Analysis** to view results here.")
    else:
        result: PipelineResult = active_item["result"]
        prefs = active_item["prefs"]

        if result.status == "failed":
            st.error(f"Analysis could not be completed: {result.error_message}")
            if result.warnings:
                for w in result.warnings:
                    st.warning(w)
        else:
            if result.status == "partial_success":
                st.warning(f"Completed with partial warnings: {result.error_message}")

            # 1. Prominent Download Bar: BOTH Dataset & Reports
            st.subheader("Download Deliverables (Dataset & Reports)")
            dl1, dl2, dl3 = st.columns(3)

            csv_bytes, csv_filename = _resolve_cleaned_csv(result)
            with dl1:
                if csv_bytes is not None:
                    st.download_button(
                        label="📥 Download Verified Dataset (.csv)",
                        data=csv_bytes,
                        file_name=csv_filename,
                        mime="text/csv",
                        use_container_width=True,
                    )
                else:
                    st.button("Dataset Unavailable", disabled=True, use_container_width=True)

            with dl2:
                if result.final_report:
                    docx_bytes = build_docx_bytes(result)
                    docx_name = Path(result.final_report.report_file_path).stem + ".docx"
                    st.download_button(
                        label="📥 Download Word Report (.docx)",
                        data=docx_bytes,
                        file_name=docx_name,
                        mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        use_container_width=True,
                    )
                else:
                    st.button("Word Report Unavailable", disabled=True, use_container_width=True)

            with dl3:
                if result.final_report:
                    md_name = Path(result.final_report.report_file_path).name
                    st.download_button(
                        label="📥 Download Markdown Report (.md)",
                        data=result.final_report.markdown_content,
                        file_name=md_name,
                        mime="text/markdown",
                        use_container_width=True,
                    )
                else:
                    st.button("Markdown Report Unavailable", disabled=True, use_container_width=True)

            st.divider()

            # 2. At-a-Glance Overview Metrics
            if result.quality_report and result.stats_report:
                o1, o2, o3, o4 = st.columns(4)
                o1.metric("Time Frequency", result.quality_report.verified_granularity.capitalize())
                o2.metric(
                    "Date Coverage",
                    f"{result.quality_report.verified_start_date} → {result.quality_report.verified_end_date}",
                )
                o3.metric("Verified Observations", f"{result.quality_report.verified_row_count:,}")
                o4.metric("Indicators Analyzed", len(result.stats_report.analyzed_variables))

            # 3. Plain-English Key Takeaways (Accessible to Non-Technical Readers)
            if result.stats_report and prefs.get("trends", True):
                st.subheader("Plain-English Key Findings")
                for t in result.stats_report.trend_analyses:
                    st.markdown(f"- {_plain_english_trend(t)}")

                if prefs.get("correlations", True) and result.stats_report.correlations:
                    for c in result.stats_report.correlations:
                        rel_note = (
                            "appear to move together primarily because both follow a time trend (caution: possible spurious link)"
                            if c.spurious_trend_risk
                            else f"show a **{c.raw_strength_label}** statistical association"
                        )
                        st.markdown(f"- **{c.variable_x}** and **{c.variable_y}** {rel_note}.")

            # 4. Data Reliability & Caveat Box
            if result.warnings:
                with st.expander(f"Important Data & Statistical Caveats ({len(result.warnings)})", expanded=False):
                    for w in result.warnings:
                        st.info(w)

            # 5. Full Synthesized Narrative Report
            if prefs.get("narrative", True) and result.final_report:
                st.divider()
                st.markdown(result.final_report.markdown_content)


# ------------------------------------------------------------
# TAB 3: RETRIEVED DATA & VISUAL CHARTS
# ------------------------------------------------------------
with tab_data:
    if active_item is None:
        st.info("Run an analysis first to inspect the retrieved dataset and visual charts.")
    else:
        result: PipelineResult = active_item["result"]
        prefs = active_item["prefs"]

        # Show Online Source Provenance if discovered online
        if result.download_report and result.download_report.downloaded_file_path:
            st.subheader("Online Data Source Provenance")
            st.success(f"Retrieved dataset from: **{result.download_report.source_url}**")
            st.caption(f"Source Title: {result.download_report.source_title}")

        # Show Verified Cleaned Dataset Table + Direct CSV Download
        csv_bytes, csv_filename = _resolve_cleaned_csv(result)
        if csv_bytes is not None and result.quality_report:
            st.subheader(f"Verified Cleaned Dataset (`{csv_filename}`)")
            clean_path = Path(result.quality_report.cleaned_file_path)
            if not clean_path.is_absolute():
                clean_path = PROJECT_ROOT / clean_path
            clean_df = pd.read_csv(clean_path)

            st.download_button(
                label="📥 Download This Cleaned Dataset (.csv)",
                data=csv_bytes,
                file_name=csv_filename,
                mime="text/csv",
            )
            st.dataframe(clean_df, use_container_width=True, height=320)

        st.divider()

        # Visual Charts
        if prefs.get("charts", True) and result.viz_report and result.viz_report.charts_generated:
            st.subheader("Visual Diagnostic Charts")
            for chart in result.viz_report.charts_generated:
                img_path = Path(chart.file_path)
                if not img_path.is_absolute():
                    img_path = PROJECT_ROOT / img_path
                if img_path.is_file():
                    st.markdown(f"**{chart.chart_id}: {chart.title}**")
                    st.image(str(img_path), caption=chart.caption, use_container_width=True)
        else:
            st.info("No charts were generated or chart output was unchecked.")


# ------------------------------------------------------------
# TAB 4: TECHNICAL & ECONOMETRIC DETAILS
# ------------------------------------------------------------
with tab_tech:
    if active_item is None or active_item["result"].stats_report is None:
        st.info("Technical statistical tables will appear here after running an analysis.")
    else:
        sr = active_item["result"].stats_report
        prefs = active_item["prefs"]

        st.subheader("1. Descriptive Summary Table")
        st.dataframe(
            pd.DataFrame([s.model_dump() for s in sr.descriptive_summaries]),
            use_container_width=True,
        )

        if prefs.get("trends", True):
            st.subheader("2. Calendar-Elapsed OLS Trend Estimates")
            ols_rows = [
                {
                    "Variable": t.variable,
                    "Periods (Missing Gaps)": f"{t.periods_analyzed} ({t.missing_interior_periods})",
                    "Net Change": f"{t.net_change:+.4f} ({t.net_change_unit})",
                    "Relative % Change": f"{t.relative_pct_change:+.2f}%" if t.relative_pct_change is not None else "N/A",
                    "OLS Slope": f"{t.ols_slope_per_period:+.4f} ({t.slope_unit})",
                    "Std. Error": t.ols_std_error,
                    "R²": t.r_squared,
                    "p-value": t.p_value,
                    "YoY Change": f"{t.latest_yoy_diff:+.4f}" if t.latest_yoy_diff is not None else t.yoy_status,
                    "Inference Status": t.trend_direction,
                }
                for t in sr.trend_analyses
            ]
            st.dataframe(pd.DataFrame(ols_rows), use_container_width=True)

        if prefs.get("econometrics", True):
            st.subheader("3. Econometric Residual & Stability Diagnostics")
            diag_rows = [
                {
                    "Variable": t.variable,
                    "Durbin-Watson": t.ols_diagnostics.durbin_watson,
                    "Lag-1 Autocorrelation": t.ols_diagnostics.lag1_residual_autocorr,
                    "Breusch-Pagan p": t.ols_diagnostics.breusch_pagan_p_value,
                    "Jarque-Bera p": t.ols_diagnostics.jarque_bera_p_value,
                    "Assumptions Passed": t.ols_diagnostics.all_assumptions_passed,
                    "Stationarity": t.stationarity.status,
                    "ADF tau": t.stationarity.adf_tau_statistic,
                    "Seasonality Detected": t.seasonality.seasonality_detected,
                    "Structural Break": t.structural_break.candidate_break_timestamp
                    if t.structural_break.break_detected
                    else "None",
                }
                for t in sr.trend_analyses
            ]
            st.dataframe(pd.DataFrame(diag_rows), use_container_width=True)

        if prefs.get("correlations", True) and sr.correlations:
            st.subheader("4. Raw vs. Detrended Pairwise Correlations")
            st.dataframe(
                pd.DataFrame([c.model_dump() for c in sr.correlations]),
                use_container_width=True,
            )

        if prefs.get("panel", True) and sr.is_panel_data and sr.panel_entity_summaries:
            st.subheader("5. Entity-Level Panel Breakdown")
            for var_name, ent_list in sr.panel_entity_summaries.items():
                st.markdown(f"**{var_name}**")
                st.dataframe(
                    pd.DataFrame([e.model_dump() for e in ent_list]),
                    use_container_width=True,
                )


# ------------------------------------------------------------
# TAB 5: DATA AUDIT & EXECUTION LOG
# ------------------------------------------------------------
with tab_audit:
    if active_item is None:
        st.info("Audit logs and pipeline timing will appear here after running an analysis.")
    else:
        result: PipelineResult = active_item["result"]
        st.subheader("Pipeline Stage Execution Log")
        st.dataframe(
            pd.DataFrame([e.model_dump() for e in result.execution_log]),
            use_container_width=True,
        )

        if result.search_report and result.search_report.candidates:
            st.subheader("Online Search Candidates Evaluated")
            st.dataframe(
                pd.DataFrame([c.model_dump() for c in result.search_report.candidates]),
                use_container_width=True,
            )

        if result.quality_report:
            st.subheader("Data Quality Audit Summary")
            qr = result.quality_report
            q1, q2, q3, q4 = st.columns(4)
            q1.metric("Audit Status", qr.status)
            q2.metric("Granularity", qr.verified_granularity)
            q3.metric("Missingness", f"{qr.overall_missing_pct:.2f}%")
            q4.metric("Panel Dataset", "Yes" if qr.is_panel_data else "No")
            if qr.column_audits:
                st.dataframe(
                    pd.DataFrame([ca.model_dump() for ca in qr.column_audits]),
                    use_container_width=True,
                )