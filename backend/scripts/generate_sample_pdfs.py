"""Generate 5 realistic multi-modal corporate annual report PDFs (SEC 10-K style).

Each PDF includes:
- Page 1: Executive Summary in two-column layout + supply chain & cybersecurity risks
- Page 2: Consolidated Financial Results table (bordered grid for pdfplumber)
- Page 3: Operating Cost & Risk Factors Breakdown table (multi-page table continuation)
- Page 4: Embedded Revenue Chart image (figure) with caption + operating margin commentary
- Page 5 (on 1 document): Scanned image-only page to exercise OCR detection & fallback warning
"""

import io
from pathlib import Path
from typing import Dict, List

import fitz  # PyMuPDF
from PIL import Image, ImageDraw

OUT_DIR = Path(__file__).resolve().parents[2] / "sample_docs"

COMPANIES: List[Dict] = [
    {
        "filename": "Apex_Technologies_10K_2024.pdf",
        "company": "Apex Technologies",
        "year": 2024,
        "rev_2022": 10200, "rev_2023": 12400, "rev_2024": 15500,
        "rd_2022": 1650, "rd_2023": 2100, "rd_2024": 2635,
        "cogs_2022": 4800, "cogs_2023": 5700, "cogs_2024": 6975,
        "opex_2022": 3200, "opex_2023": 3900, "opex_2024": 4805,
        "opinc_2022": 2200, "opinc_2023": 2800, "opinc_2024": 3720,
        "netinc_2022": 1760, "netinc_2023": 2240, "netinc_2024": 2976,
        "margin_2024": "24.0%",
        "supply_risk": "Apex Technologies faces supply chain risks including single-source semiconductor wafer fabrication in East Asia, elevated freight rates, and lead-time volatility affecting server hardware deliveries.",
        "cyber_risk": "Apex Technologies manages cybersecurity risks such as ransomware attacks, zero-day vulnerabilities in cloud APIs, phishing campaigns targeting engineers, and evolving global data-privacy compliance mandates.",
        "cost_factors": "Operating cost factors include cloud infrastructure compute expenses, R&D engineering compensation, semiconductor component pricing, and global data center energy rates.",
        "include_scanned_page": True,
    },
    {
        "filename": "NovaSoft_Systems_10K_2024.pdf",
        "company": "NovaSoft Systems",
        "year": 2024,
        "rev_2022": 6400, "rev_2023": 7800, "rev_2024": 9360,
        "rd_2022": 1280, "rd_2023": 1560, "rd_2024": 1966,
        "cogs_2022": 1920, "cogs_2023": 2262, "cogs_2024": 2621,
        "opex_2022": 2750, "opex_2023": 3300, "opex_2024": 3931,
        "opinc_2022": 1730, "opinc_2023": 2238, "opinc_2024": 2808,
        "netinc_2022": 1384, "netinc_2023": 1790, "netinc_2024": 2246,
        "margin_2024": "30.0%",
        "supply_risk": "NovaSoft Systems experiences indirect supply chain risks tied to third-party cloud hosting availability, GPU procurement delays, and regional power grid disruptions.",
        "cyber_risk": "Cybersecurity risks for NovaSoft Systems encompass unauthorized tenant data access, software supply-chain compromise, DDoS attacks on SaaS endpoints, and third-party vendor breaches.",
        "cost_factors": "Primary operating cost factors are AI model inference GPU costs, sales commissions, enterprise customer support scaling, and software licensing.",
        "include_scanned_page": False,
    },
    {
        "filename": "GreenGrid_Energy_10K_2024.pdf",
        "company": "GreenGrid Energy",
        "year": 2024,
        "rev_2022": 8100, "rev_2023": 9200, "rev_2024": 10580,
        "rd_2022": 480, "rd_2023": 590, "rd_2024": 740,
        "cogs_2022": 5100, "cogs_2023": 5612, "cogs_2024": 6348,
        "opex_2022": 1620, "opex_2023": 1840, "opex_2024": 2116,
        "opinc_2022": 1380, "opinc_2023": 1748, "opinc_2024": 2116,
        "netinc_2022": 1035, "netinc_2023": 1311, "netinc_2024": 1587,
        "margin_2024": "20.0%",
        "supply_risk": "GreenGrid Energy confronts supply chain risks from lithium-ion battery cell shortages, tariff fluctuations on solar inverters, and maritime shipping bottlenecks.",
        "cyber_risk": "GreenGrid Energy faces operational technology cybersecurity risks including attacks against smart-grid telemetry, SCADA intrusion attempts, and ransomware targeting billing systems.",
        "cost_factors": "Operating cost factors include raw silicon and copper prices, grid interconnection fees, field maintenance labor, and equipment depreciation.",
        "include_scanned_page": False,
    },
    {
        "filename": "MedCore_Devices_10K_2024.pdf",
        "company": "MedCore Devices",
        "year": 2024,
        "rev_2022": 4300, "rev_2023": 4950, "rev_2024": 5693,
        "rd_2022": 645, "rd_2023": 742, "rd_2024": 882,
        "cogs_2022": 1634, "cogs_2023": 1831, "cogs_2024": 2049,
        "opex_2022": 1720, "opex_2023": 1980, "opex_2024": 2277,
        "opinc_2022": 946, "opinc_2023": 1139, "opinc_2024": 1367,
        "netinc_2022": 756, "netinc_2023": 911, "netinc_2024": 1094,
        "margin_2024": "24.0%",
        "supply_risk": "MedCore Devices notes supply chain risks around medical-grade polymer availability, sterile packaging sterilization capacity, and single-source micro-sensor suppliers.",
        "cyber_risk": "Cybersecurity risks include potential compromise of connected diagnostic devices, HIPAA patient-data exposure, and unauthorized firmware tampering.",
        "cost_factors": "Operating cost factors consist of FDA clinical trial compliance, precision manufacturing quality assurance, field clinical specialists, and raw materials.",
        "include_scanned_page": False,
    },
    {
        "filename": "Helios_Logistics_10K_2024.pdf",
        "company": "Helios Logistics",
        "year": 2024,
        "rev_2022": 11800, "rev_2023": 12600, "rev_2024": 13860,
        "rd_2022": 295, "rd_2023": 378, "rd_2024": 485,
        "cogs_2022": 8260, "cogs_2023": 8694, "cogs_2024": 9425,
        "opex_2022": 2124, "opex_2023": 2268, "opex_2024": 2495,
        "opinc_2022": 1416, "opinc_2023": 1638, "opinc_2024": 1940,
        "netinc_2022": 1062, "netinc_2023": 1228, "netinc_2024": 1455,
        "margin_2024": "14.0%",
        "supply_risk": "Helios Logistics experiences supply chain risks from port congestion, geopolitical canal closures, warehouse automation lead times, and regional driver shortages.",
        "cyber_risk": "Cybersecurity risks include EDI network outages, ransomware disrupting fleet dispatch platforms, and credential stuffing against customer tracking portals.",
        "cost_factors": "Operating cost factors include aviation and diesel fuel volatility, warehouse lease escalations, labor wage inflation, and vehicle fleet maintenance.",
        "include_scanned_page": False,
    },
]


def _draw_bar_chart_png(company: str, values: List[int], labels: List[str]) -> bytes:
    img = Image.new("RGB", (600, 300), "white")
    draw = ImageDraw.Draw(img)
    draw.rectangle([(10, 10), (590, 290)], outline="#cbd5e1", width=2)
    draw.text((24, 20), f"{company} - Annual Revenue ($ Millions)", fill="#0f172a")
    max_val = max(values) * 1.15
    bar_w = 100
    gap = 60
    start_x = 90
    base_y = 245
    colors = ["#6366f1", "#4f46e5", "#312e81"]
    for i, (lbl, val) in enumerate(zip(labels, values)):
        x0 = start_x + i * (bar_w + gap)
        x1 = x0 + bar_w
        h = int((val / max_val) * 175)
        y0 = base_y - h
        draw.rectangle([(x0, y0), (x1, base_y)], fill=colors[i % len(colors)])
        draw.text((x0 + 22, y0 - 16), f"${val:,}", fill="#1e293b")
        draw.text((x0 + 30, base_y + 8), lbl, fill="#334155")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _draw_scanned_page_png(company: str) -> bytes:
    img = Image.new("RGB", (800, 1000), "#f8fafc")
    draw = ImageDraw.Draw(img)
    draw.text((60, 80), f"SCANNED EXHIBIT A - {company.upper()} AUDITOR ATTESTATION", fill="#1e293b")
    draw.text((60, 130), "This page is intentionally embedded as a rasterized image to test", fill="#334155")
    draw.text((60, 160), "OCR detection, Tesseract/PaddleOCR extraction, and warning flags.", fill="#334155")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _draw_table(page: fitz.Page, x0: float, y0: float, col_widths: List[float], row_height: float, rows: List[List[str]]) -> None:
    total_w = sum(col_widths)
    for r_idx, row in enumerate(rows):
        ry0 = y0 + r_idx * row_height
        ry1 = ry0 + row_height
        # Header shading
        if r_idx == 0:
            page.draw_rect(fitz.Rect(x0, ry0, x0 + total_w, ry1), color=(0.2, 0.25, 0.35), fill=(0.90, 0.93, 0.98), width=0.8)
        cx = x0
        for c_idx, val in enumerate(row):
            cw = col_widths[c_idx]
            rect = fitz.Rect(cx, ry0, cx + cw, ry1)
            page.draw_rect(rect, color=(0.35, 0.4, 0.5), width=0.7)
            page.insert_textbox(
                fitz.Rect(cx + 5, ry0 + 5, cx + cw - 5, ry1 - 3),
                str(val),
                fontsize=9 if r_idx > 0 else 9.5,
                fontname="hebo" if r_idx == 0 else "helv",
                color=(0.1, 0.12, 0.18),
            )
            cx += cw


def generate_all() -> List[Path]:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    paths: List[Path] = []

    for c in COMPANIES:
        doc = fitz.open()
        # --- Page 1: Multi-column Executive Summary & Risks ---
        p1 = doc.new_page(width=612, height=792)
        p1.insert_text((48, 56), f"{c['company']} — Form 10-K Annual Report (FY {c['year']})", fontsize=16, fontname="hebo", color=(0.12, 0.16, 0.32))
        p1.insert_text((48, 76), "Item 1. Business Overview & Item 1A. Risk Factors (Two-Column Layout)", fontsize=10, fontname="helv", color=(0.35, 0.4, 0.5))
        p1.draw_line((48, 86), (564, 86), color=(0.6, 0.65, 0.75), width=1)

        left_col = (
            f"EXECUTIVE SUMMARY\n\n"
            f"{c['company']} delivered strong financial performance in fiscal year {c['year']}. "
            f"Total revenue reached ${c['rev_2024']:,} million compared with ${c['rev_2023']:,} million in 2023.\n\n"
            f"SUPPLY CHAIN RISKS\n\n{c['supply_risk']}\n\n"
            f"OPERATING COST FACTORS\n\n{c['cost_factors']}"
        )
        right_col = (
            f"CYBERSECURITY RISKS\n\n{c['cyber_risk']}\n\n"
            f"RESEARCH & DEVELOPMENT\n\n"
            f"Research and development expenses totaled ${c['rd_2024']:,} million in {c['year']}, "
            f"up from ${c['rd_2023']:,} million in 2023, reflecting sustained investment in next-generation products.\n\n"
            f"PROFITABILITY OUTLOOK\n\n"
            f"Operating income was ${c['opinc_2024']:,} million in {c['year']}, yielding an operating margin of {c['margin_2024']}."
        )
        p1.insert_textbox(fitz.Rect(48, 108, 292, 720), left_col, fontsize=10, fontname="helv", lineheight=1.35)
        p1.insert_textbox(fitz.Rect(318, 108, 564, 720), right_col, fontsize=10, fontname="helv", lineheight=1.35)

        # --- Page 2: Consolidated Income Statement Table ---
        p2 = doc.new_page(width=612, height=792)
        p2.insert_text((48, 60), f"{c['company']} — Item 8. Financial Statements", fontsize=14, fontname="hebo")
        p2.insert_text((48, 92), "Table 1: Consolidated Statements of Operations ($ in millions)", fontsize=10.5, fontname="hebo")
        fin_rows = [
            ["Line Item", "FY 2022", "FY 2023", "FY 2024"],
            ["Total Revenue", f"${c['rev_2022']:,}", f"${c['rev_2023']:,}", f"${c['rev_2024']:,}"],
            ["Cost of Revenue", f"${c['cogs_2022']:,}", f"${c['cogs_2023']:,}", f"${c['cogs_2024']:,}"],
            ["Research and Development", f"${c['rd_2022']:,}", f"${c['rd_2023']:,}", f"${c['rd_2024']:,}"],
            ["Operating Expenses", f"${c['opex_2022']:,}", f"${c['opex_2023']:,}", f"${c['opex_2024']:,}"],
            ["Operating Income", f"${c['opinc_2022']:,}", f"${c['opinc_2023']:,}", f"${c['opinc_2024']:,}"],
            ["Net Income", f"${c['netinc_2022']:,}", f"${c['netinc_2023']:,}", f"${c['netinc_2024']:,}"],
            ["Operating Margin", "20.5%", "22.1%", c["margin_2024"]],
        ]
        _draw_table(p2, 48, 108, [220, 98, 98, 98], 28, fin_rows)

        # --- Page 3: Multi-Page Table Continuation ---
        p3 = doc.new_page(width=612, height=792)
        p3.insert_text((48, 60), f"{c['company']} — Supplemental Financial Schedules", fontsize=14, fontname="hebo")
        p3.insert_text((48, 92), "Table 1 (continued): Consolidated Segment Breakdown ($ in millions)", fontsize=10.5, fontname="hebo")
        cont_rows = [
            ["Line Item", "FY 2022", "FY 2023", "FY 2024"],
            ["North America Revenue", f"${int(c['rev_2022'] * 0.58):,}", f"${int(c['rev_2023'] * 0.58):,}", f"${int(c['rev_2024'] * 0.58):,}"],
            ["International Revenue", f"${int(c['rev_2022'] * 0.42):,}", f"${int(c['rev_2023'] * 0.42):,}", f"${int(c['rev_2024'] * 0.42):,}"],
            ["Capital Expenditures", f"${int(c['rev_2022'] * 0.07):,}", f"${int(c['rev_2023'] * 0.07):,}", f"${int(c['rev_2024'] * 0.07):,}"],
        ]
        _draw_table(p3, 48, 108, [220, 98, 98, 98], 28, cont_rows)
        p3.insert_textbox(
            fitz.Rect(48, 250, 564, 400),
            f"Note: Management reviews consolidated operating cost factors and risk exposures quarterly. {c['cost_factors']}",
            fontsize=10,
            fontname="helv",
        )

        # --- Page 4: Embedded Chart / Figure ---
        p4 = doc.new_page(width=612, height=792)
        p4.insert_text((48, 60), f"{c['company']} — Visual Performance Summary", fontsize=14, fontname="hebo")
        chart_bytes = _draw_bar_chart_png(c["company"], [c["rev_2022"], c["rev_2023"], c["rev_2024"]], ["2022", "2023", "2024"])
        p4.insert_image(fitz.Rect(56, 95, 556, 345), stream=chart_bytes)
        p4.insert_text((56, 368), f"Figure 1: {c['company']} Annual Revenue Growth Trajectory (FY 2022 - FY 2024)", fontsize=10, fontname="hebo")
        p4.insert_textbox(
            fitz.Rect(56, 395, 556, 520),
            f"As illustrated in Figure 1, {c['company']} increased total annual revenue from "
            f"${c['rev_2022']:,} million in 2022 to ${c['rev_2024']:,} million in 2024. "
            f"Operating margin reached {c['margin_2024']} in FY {c['year']}.",
            fontsize=10,
            fontname="helv",
        )

        # --- Page 5 (optional): Scanned Image Page for OCR testing ---
        if c.get("include_scanned_page"):
            p5 = doc.new_page(width=612, height=792)
            scan_bytes = _draw_scanned_page_png(c["company"])
            p5.insert_image(fitz.Rect(20, 20, 592, 772), stream=scan_bytes)

        out_path = OUT_DIR / c["filename"]
        doc.save(str(out_path))
        doc.close()
        paths.append(out_path)
    return paths


if __name__ == "__main__":
    generated = generate_all()
    print(f"Generated {len(generated)} realistic multi-modal PDFs in {OUT_DIR}:")
    for p in generated:
        print(f"  - {p.name} ({p.stat().st_size} bytes)")
