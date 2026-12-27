"""
DATA RESEARCH AND ANALYSIS AGENT
Executive Deliverable Exporter (agent/tools/export_tools.py)

Converts a completed PipelineResult into a publication-grade Microsoft Word (.docx)
research brief with styled headings, econometric tables, callout boxes, and embedded
high-resolution charts.
"""

import io
import re
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt, RGBColor

from agent.orchestrator import PipelineResult

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
EXPORTS_DIR = PROJECT_ROOT / "outputs" / "exports"
EXPORTS_DIR.mkdir(parents=True, exist_ok=True)


def _clean_md_inline(text: str) -> str:
    """Strip Markdown bold, code, and italic markers for clean Word paragraph text."""
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"`(.+?)`", r"\1", text)
    text = re.sub(r"\*(.+?)\*", r"\1", text)
    return text.strip()


def build_docx_bytes(result: PipelineResult) -> bytes:
    """Render a PipelineResult into an in-memory styled .docx byte buffer."""
    doc = Document()

    # Base typography
    normal_style = doc.styles["Normal"]
    normal_style.font.name = "Calibri"
    normal_style.font.size = Pt(10.5)
    normal_style.font.color.rgb = RGBColor(33, 37, 41)

    # Title Banner
    title_text = (
        result.final_report.title
        if result.final_report
        else f"Empirical Research Brief: {result.plan.research_question if result.plan else 'Analysis'}"
    )
    title_para = doc.add_heading(title_text, level=0)
    title_para.alignment = WD_ALIGN_PARAGRAPH.LEFT

    meta_parts = [f"Termination Status: {result.status.upper()}"]
    if result.final_report:
        meta_parts.append(f"Generated: {result.final_report.generated_at_utc}")
    if result.quality_report:
        meta_parts.append(
            f"Verified Window: {result.quality_report.verified_start_date} to "
            f"{result.quality_report.verified_end_date} ({result.quality_report.verified_granularity})"
        )
    meta_p = doc.add_paragraph(" | ".join(meta_parts))
    meta_p.runs[0].font.size = Pt(9.5)
    meta_p.runs[0].font.color.rgb = RGBColor(100, 110, 120)

    doc.add_paragraph("_" * 85)

    # Parse Markdown sections cleanly into Word headings, bullets, and tables
    if result.final_report and result.final_report.markdown_content:
        lines = result.final_report.markdown_content.splitlines()
        idx = 0
        while idx < len(lines):
            raw = lines[idx].strip()

            # Skip top H1 title (already rendered) and horizontal rules
            if not raw or raw.startswith("# ") or raw == "---" or raw.startswith("**Generated:**"):
                idx += 1
                continue

            # Headings
            if raw.startswith("#### "):
                doc.add_heading(_clean_md_inline(raw[5:]), level=3)
                idx += 1
                continue
            if raw.startswith("### "):
                doc.add_heading(_clean_md_inline(raw[4:]), level=2)
                idx += 1
                continue
            if raw.startswith("## "):
                doc.add_heading(_clean_md_inline(raw[3:]), level=1)
                idx += 1
                continue

            # Image links -> skip raw markdown syntax (actual charts embedded cleanly below)
            if raw.startswith("!["):
                idx += 1
                continue

            # Markdown Table Block
            if raw.startswith("|") and idx + 1 < len(lines) and lines[idx + 1].strip().startswith("|"):
                table_rows: list[list[str]] = []
                while idx < len(lines) and lines[idx].strip().startswith("|"):
                    row_str = lines[idx].strip().strip("|")
                    cells = [_clean_md_inline(c) for c in row_str.split("|")]
                    # Skip alignment separator row (e.g. :--- | :---:)
                    if not all(set(c.replace(" ", "")) <= {":", "-"} for c in cells if c):
                        table_rows.append(cells)
                    idx += 1

                if len(table_rows) >= 2:
                    n_cols = max(len(r) for r in table_rows)
                    tbl = doc.add_table(rows=len(table_rows), cols=n_cols)
                    tbl.style = "Light Grid Accent 1"
                    for r_i, r_data in enumerate(table_rows):
                        for c_i in range(n_cols):
                            cell_val = r_data[c_i] if c_i < len(r_data) else ""
                            cell = tbl.cell(r_i, c_i)
                            cell.text = cell_val
                            for p in cell.paragraphs:
                                for run in p.runs:
                                    run.font.size = Pt(8.5)
                                    if r_i == 0:
                                        run.bold = True
                    doc.add_paragraph("")
                continue

            # Blockquote
            if raw.startswith("> "):
                p = doc.add_paragraph(_clean_md_inline(raw[2:]))
                p.runs[0].italic = True
                p.runs[0].font.color.rgb = RGBColor(70, 80, 95)
                idx += 1
                continue

            # Bullet item
            if raw.startswith("- ") or raw.startswith("* "):
                doc.add_paragraph(_clean_md_inline(raw[2:]), style="List Bullet")
                idx += 1
                continue

            # Standard paragraph
            doc.add_paragraph(_clean_md_inline(raw))
            idx += 1

    # Embed High-Resolution Chart Images
    if result.viz_report and result.viz_report.charts_generated:
        doc.add_page_break()
        doc.add_heading("Appendix: High-Resolution Visual Diagnostics", level=1)
        for chart in result.viz_report.charts_generated:
            img_path = Path(chart.file_path)
            if not img_path.is_absolute():
                img_path = PROJECT_ROOT / img_path
            if img_path.is_file():
                doc.add_heading(f"{chart.chart_id}: {chart.title}", level=2)
                doc.add_picture(str(img_path), width=Inches(6.3))
                cap = doc.add_paragraph(chart.caption)
                cap.runs[0].italic = True
                cap.runs[0].font.size = Pt(9.0)

    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)
    return buf.getvalue()