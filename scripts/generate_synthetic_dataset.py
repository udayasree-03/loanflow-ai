"""Standalone Synthetic Indian Mortgage Document Dataset Generator.

Generates 10 fictional Indian borrower mortgage applications with realistic
ReportLab PDFs (Payslips, Bank Statements, Form 16) and an independent
ground-truth `expected_results.json`.

Usage:
    python scripts/generate_synthetic_dataset.py
"""

from __future__ import annotations

import io
import json
import random
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import pymupdf
from PIL import Image, ImageEnhance, ImageFilter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
APPLICATIONS_DIR = REPO_ROOT / "data" / "synthetic" / "applications"
EXPECTED_RESULTS_PATH = (
    REPO_ROOT / "data" / "synthetic" / "expected_results" / "expected_results.json"
)

NAVY = colors.HexColor("#1B365D")
SLATE = colors.HexColor("#475569")
LIGHT_BG = colors.HexColor("#F1F5F9")
BORDER = colors.HexColor("#CBD5E1")
ACCENT = colors.HexColor("#0F766E")


def fmt_inr(amount: float | int) -> str:
    """Format a number in Indian numbering style (e.g., Rs. 1,25,000.00)."""
    neg = amount < 0
    val = abs(float(amount))
    whole, dec = f"{val:.2f}".split(".")
    if len(whole) <= 3:
        grouped = whole
    else:
        last3 = whole[-3:]
        rest = whole[:-3]
        parts: List[str] = []
        while len(rest) > 2:
            parts.append(rest[-2:])
            rest = rest[:-2]
        if rest:
            parts.append(rest)
        grouped = ",".join(reversed(parts)) + "," + last3
    prefix = "-Rs. " if neg else "Rs. "
    return f"{prefix}{grouped}.{dec}"


@dataclass
class PayslipSpec:
    month_label: str
    pay_period: str
    pay_date: str
    paid_days: int
    total_days: int
    basic: int
    hra: int
    special_allowance: int
    conveyance: int
    pf_deduction: int
    prof_tax: int
    tds: int

    @property
    def gross(self) -> int:
        return self.basic + self.hra + self.special_allowance + self.conveyance

    @property
    def total_deductions(self) -> int:
        return self.pf_deduction + self.prof_tax + self.tds

    @property
    def net_pay(self) -> int:
        return self.gross - self.total_deductions


@dataclass
class BankTxn:
    date: str
    particulars: str
    ref_no: str
    debit: float = 0.0
    credit: float = 0.0


@dataclass
class BankStatementSpec:
    bank_name: str
    branch: str
    ifsc: str
    account_number_masked: str
    account_type: str
    statement_period: str
    opening_balance: float
    transactions: List[BankTxn]


@dataclass
class Form16Spec:
    financial_year: str
    assessment_year: str
    employer_tan: str
    employee_pan: str
    gross_salary: int
    standard_deduction: int
    taxable_income: int
    tax_payable: int
    tds_q1: int
    tds_q2: int
    tds_q3: int
    tds_q4: int

    @property
    def total_tds(self) -> int:
        return self.tds_q1 + self.tds_q2 + self.tds_q3 + self.tds_q4


@dataclass
class ApplicantScenario:
    application_id: str
    folder_slug: str
    scenario_key: str
    scenario_description: str
    borrower_name: str
    pan: str
    city: str
    employment_type: str
    employer_name: str
    employer_address: str
    designation: str
    employee_id: str
    uan: Optional[str]
    proposed_loan_amount_inr: int
    property_value_inr: int
    payslips: List[PayslipSpec] = field(default_factory=list)
    bank_statement: Optional[BankStatementSpec] = None
    form16: Optional[Form16Spec] = None
    requires_ocr: bool = False
    expected_discrepancies: List[Dict[str, Any]] = field(default_factory=list)
    expected_monthly_income_inr: Optional[float] = 0.0
    expected_monthly_gross_receipts_inr: Optional[float] = None
    expected_monthly_business_expenses_inr: Optional[float] = None
    expected_monthly_net_business_income_inr: Optional[float] = None
    expected_existing_monthly_emi_inr: float = 0.0
    notes: str = ""


def _build_styles() -> Dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "DocTitle",
            parent=base["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=14,
            textColor=NAVY,
            spaceAfter=2,
        ),
        "subtitle": ParagraphStyle(
            "DocSubtitle",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8.5,
            textColor=SLATE,
            spaceAfter=6,
        ),
        "section": ParagraphStyle(
            "SectionHdr",
            parent=base["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=10,
            textColor=NAVY,
            spaceBefore=8,
            spaceAfter=4,
        ),
        "normal": ParagraphStyle(
            "BodyTextSmall",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8.5,
            leading=11,
        ),
        "bold": ParagraphStyle(
            "BodyTextBold",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8.5,
            leading=11,
        ),
    }


def _render_payslip_pdf_bytes(app: ApplicantScenario, ps: PayslipSpec) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
    )
    styles = _build_styles()
    story: List[Any] = []

    story.append(Paragraph(app.employer_name, styles["title"]))
    story.append(Paragraph(app.employer_address, styles["subtitle"]))
    story.append(
        Paragraph(f"PAYSLIP FOR THE MONTH OF {ps.month_label.upper()}", styles["section"])
    )

    meta_rows = [
        ["Employee Name", app.borrower_name, "Employee ID", app.employee_id],
        ["Designation", app.designation, "PAN", app.pan],
        ["Pay Period", ps.pay_period, "UAN", app.uan or "N/A"],
        ["Pay Date", ps.pay_date, "Paid Days", f"{ps.paid_days} / {ps.total_days}"],
    ]
    meta_tbl = Table(meta_rows, colWidths=[34 * mm, 55 * mm, 32 * mm, 55 * mm])
    meta_tbl.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("BACKGROUND", (0, 0), (-1, -1), LIGHT_BG),
                ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(meta_tbl)
    story.append(Spacer(1, 8))

    ed_rows = [
        ["EARNINGS", "AMOUNT (INR)", "DEDUCTIONS", "AMOUNT (INR)"],
        ["Basic Salary", fmt_inr(ps.basic), "Provident Fund (EPF)", fmt_inr(ps.pf_deduction)],
        ["House Rent Allowance (HRA)", fmt_inr(ps.hra), "Professional Tax", fmt_inr(ps.prof_tax)],
        ["Special Allowance", fmt_inr(ps.special_allowance), "Income Tax (TDS)", fmt_inr(ps.tds)],
        ["Conveyance & Medical", fmt_inr(ps.conveyance), "", ""],
        ["Gross Earnings", fmt_inr(ps.gross), "Total Deductions", fmt_inr(ps.total_deductions)],
    ]
    ed_tbl = Table(ed_rows, colWidths=[54 * mm, 34 * mm, 54 * mm, 34 * mm])
    ed_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                ("BACKGROUND", (0, -1), (-1, -1), LIGHT_BG),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                ("ALIGN", (3, 0), (3, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.append(ed_tbl)
    story.append(Spacer(1, 10))

    net_tbl = Table(
        [["NET PAY (TAKE HOME)", fmt_inr(ps.net_pay)]],
        colWidths=[122 * mm, 54 * mm],
    )
    net_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), ACCENT),
                ("TEXTCOLOR", (0, 0), (-1, -1), colors.white),
                ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 10),
                ("ALIGN", (1, 0), (1, 0), "RIGHT"),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(net_tbl)
    story.append(Spacer(1, 8))
    story.append(
        Paragraph(
            "Note: This is a system-generated synthetic payslip for testing purposes.",
            styles["subtitle"],
        )
    )

    doc.build(story)
    return buf.getvalue()


def _render_bank_statement_pdf_bytes(app: ApplicantScenario, bs: BankStatementSpec) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
    )
    styles = _build_styles()
    story: List[Any] = []

    story.append(Paragraph(f"{bs.bank_name} — ACCOUNT STATEMENT", styles["title"]))
    story.append(Paragraph(f"Branch: {bs.branch} | IFSC: {bs.ifsc}", styles["subtitle"]))

    total_credits = sum(t.credit for t in bs.transactions)
    total_debits = sum(t.debit for t in bs.transactions)
    closing_balance = bs.opening_balance + total_credits - total_debits

    info_rows = [
        ["Account Holder", app.borrower_name, "Account Number", bs.account_number_masked],
        ["Account Type", bs.account_type, "Statement Period", bs.statement_period],
        ["Opening Balance", fmt_inr(bs.opening_balance), "Closing Balance", fmt_inr(closing_balance)],
        ["Total Credits", fmt_inr(total_credits), "Total Debits", fmt_inr(total_debits)],
    ]
    info_tbl = Table(info_rows, colWidths=[34 * mm, 56 * mm, 34 * mm, 56 * mm])
    info_tbl.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("BACKGROUND", (0, 0), (-1, -1), LIGHT_BG),
                ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(info_tbl)
    story.append(Spacer(1, 8))
    story.append(Paragraph("TRANSACTION LEDGER", styles["section"]))

    ledger_rows: List[List[Any]] = [
        ["Date", "Particulars / Narration", "Ref No.", "Debit (INR)", "Credit (INR)", "Balance (INR)"]
    ]
    running = bs.opening_balance
    for txn in bs.transactions:
        running = running + txn.credit - txn.debit
        ledger_rows.append(
            [
                txn.date,
                Paragraph(txn.particulars, styles["normal"]),
                txn.ref_no,
                fmt_inr(txn.debit) if txn.debit > 0 else "-",
                fmt_inr(txn.credit) if txn.credit > 0 else "-",
                fmt_inr(running),
            ]
        )

    ledger_tbl = Table(
        ledger_rows,
        colWidths=[22 * mm, 64 * mm, 22 * mm, 24 * mm, 24 * mm, 26 * mm],
        repeatRows=1,
    )
    ledger_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.5),
                ("ALIGN", (3, 1), (5, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.4, BORDER),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
            ]
        )
    )
    story.append(ledger_tbl)
    doc.build(story)
    return buf.getvalue()


def _render_form16_pdf_bytes(app: ApplicantScenario, f16: Form16Spec) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
    )
    styles = _build_styles()
    story: List[Any] = []

    story.append(Paragraph("FORM 16 — CERTIFICATE UNDER SECTION 203 OF THE INCOME-TAX ACT, 1961", styles["title"]))
    story.append(
        Paragraph(
            f"Financial Year: {f16.financial_year} | Assessment Year: {f16.assessment_year}",
            styles["subtitle"],
        )
    )

    hdr_rows = [
        ["Name & Address of Employer", app.employer_name, "Employer TAN", f16.employer_tan],
        ["Name of Employee", app.borrower_name, "Employee PAN", f16.employee_pan],
    ]
    hdr_tbl = Table(hdr_rows, colWidths=[44 * mm, 52 * mm, 32 * mm, 48 * mm])
    hdr_tbl.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("BACKGROUND", (0, 0), (-1, -1), LIGHT_BG),
                ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(hdr_tbl)
    story.append(Spacer(1, 8))

    story.append(Paragraph("PART A — SUMMARY OF TAX DEDUCTED AT SOURCE (QUARTERLY)", styles["section"]))
    part_a_rows = [
        ["Quarter", "Receipt Number", "Amount of Tax Deducted (INR)"],
        ["Q1 (Apr - Jun)", "TRACES-Q1-88412", fmt_inr(f16.tds_q1)],
        ["Q2 (Jul - Sep)", "TRACES-Q2-88413", fmt_inr(f16.tds_q2)],
        ["Q3 (Oct - Dec)", "TRACES-Q3-88414", fmt_inr(f16.tds_q3)],
        ["Q4 (Jan - Mar)", "TRACES-Q4-88415", fmt_inr(f16.tds_q4)],
        ["Total TDS Deposited", "", fmt_inr(f16.total_tds)],
    ]
    pa_tbl = Table(part_a_rows, colWidths=[56 * mm, 62 * mm, 58 * mm])
    pa_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                ("BACKGROUND", (0, -1), (-1, -1), LIGHT_BG),
                ("ALIGN", (2, 0), (2, -1), "RIGHT"),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(pa_tbl)
    story.append(Spacer(1, 10))

    story.append(Paragraph("PART B — DETAILS OF SALARY PAID AND INCOME TAX COMPUTATION", styles["section"]))
    part_b_rows = [
        ["Particulars", "Amount (INR)"],
        ["1. Gross Salary as per provisions u/s 17(1)", fmt_inr(f16.gross_salary)],
        ["2. Less: Standard Deduction u/s 16(ia)", fmt_inr(f16.standard_deduction)],
        ["3. Income Chargeable under the head 'Salaries'", fmt_inr(f16.gross_salary - f16.standard_deduction)],
        ["4. Total Taxable Income", fmt_inr(f16.taxable_income)],
        ["5. Tax on Total Income (incl. 4% Health & Education Cess)", fmt_inr(f16.tax_payable)],
        ["6. Net Tax Deducted / Deposited", fmt_inr(f16.total_tds)],
    ]
    pb_tbl = Table(part_b_rows, colWidths=[118 * mm, 58 * mm])
    pb_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                ("BACKGROUND", (0, -1), (-1, -1), LIGHT_BG),
                ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 4.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
            ]
        )
    )
    story.append(pb_tbl)
    doc.build(story)
    return buf.getvalue()


def _convert_pdf_to_scanned_pdf_bytes(raw_pdf_bytes: bytes, seed: int) -> bytes:
    """Rasterize a text PDF to images with subtle scanner tilt/noise and wrap
    into an image-only ReportLab PDF with zero extractable text layer."""
    rng = random.Random(seed)
    src = pymupdf.open(stream=raw_pdf_bytes, filetype="pdf")
    out_buf = io.BytesIO()
    c = canvas.Canvas(out_buf, pagesize=A4)
    page_w, page_h = A4

    for page in src:
        pix = page.get_pixmap(dpi=180, alpha=False)
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples).convert("L")
        # Subtle scanner tilt and contrast reduction
        angle = rng.uniform(-0.7, 0.7)
        img = img.rotate(angle, expand=False, fillcolor=248)
        img = img.filter(ImageFilter.GaussianBlur(radius=0.35))
        img = ImageEnhance.Contrast(img).enhance(0.92)

        img_buf = io.BytesIO()
        img.save(img_buf, format="JPEG", quality=82)
        img_buf.seek(0)
        c.drawImage(ImageReader(img_buf), 0, 0, width=page_w, height=page_h)
        c.showPage()

    c.save()
    src.close()
    return out_buf.getvalue()


def _std_payslips(
    basic: int, hra: int, special: int, conv: int, pf: int, pt: int, tds: int,
    months: Optional[List[tuple]] = None,
) -> List[PayslipSpec]:
    default_months = [
        ("October 2025", "01-Oct-2025 to 31-Oct-2025", "31-Oct-2025", 31),
        ("November 2025", "01-Nov-2025 to 30-Nov-2025", "29-Nov-2025", 30),
        ("December 2025", "01-Dec-2025 to 31-Dec-2025", "31-Dec-2025", 31),
    ]
    selected = months or default_months
    return [
        PayslipSpec(
            month_label=m,
            pay_period=p,
            pay_date=d,
            paid_days=days,
            total_days=days,
            basic=basic,
            hra=hra,
            special_allowance=special,
            conveyance=conv,
            pf_deduction=pf,
            prof_tax=pt,
            tds=tds,
        )
        for m, p, d, days in selected
    ]


def build_scenarios() -> List[ApplicantScenario]:
    scenarios: List[ApplicantScenario] = []

    # 1. Normal salaried applicant
    s1_ps = _std_payslips(75000, 30000, 37000, 8000, 9000, 200, 13000)  # Gross 150k, Net 127.8k
    scenarios.append(
        ApplicantScenario(
            application_id="APP01",
            folder_slug="APP01_aarav_sharma",
            scenario_key="normal_salaried",
            scenario_description="Normal salaried applicant with consistent payslips, matching bank salary credits, and matching Form 16.",
            borrower_name="Aarav Sharma",
            pan="ABCDS4102K",
            city="Bengaluru, Karnataka",
            employment_type="salaried",
            employer_name="Sahyadri Cloud Technologies Pvt Ltd",
            employer_address="Outer Ring Road, Bellandur, Bengaluru - 560103",
            designation="Senior Software Engineer",
            employee_id="SCT-4418",
            uan="100984125501",
            proposed_loan_amount_inr=4500000,
            property_value_inr=6000000,
            payslips=s1_ps,
            bank_statement=BankStatementSpec(
                bank_name="Deccan Metro Bank",
                branch="Indiranagar, Bengaluru",
                ifsc="DMBK0000412",
                account_number_masked="XXXX XXXX 4821",
                account_type="Savings",
                statement_period="01-Oct-2025 to 31-Dec-2025",
                opening_balance=415000.0,
                transactions=[
                    BankTxn("05-Oct-2025", "UPI/GROCERIES/BLINKIT", "UPI881201", debit=4850),
                    BankTxn("10-Oct-2025", "ACH-DR/AUTO LOAN EMI 18/36", "ACH109412", debit=12500),
                    BankTxn("31-Oct-2025", "NEFT-CR/SAHYADRI CLOUD TECH SALARY OCT", "NEFT99011", credit=127800),
                    BankTxn("04-Nov-2025", "IMPS/RENT TRANSFER - KORAMANGALA", "IMPS44120", debit=28000),
                    BankTxn("10-Nov-2025", "ACH-DR/AUTO LOAN EMI 19/36", "ACH109884", debit=12500),
                    BankTxn("29-Nov-2025", "NEFT-CR/SAHYADRI CLOUD TECH SALARY NOV", "NEFT99422", credit=127800),
                    BankTxn("05-Dec-2025", "IMPS/RENT TRANSFER - KORAMANGALA", "IMPS44890", debit=28000),
                    BankTxn("10-Dec-2025", "ACH-DR/AUTO LOAN EMI 20/36", "ACH110214", debit=12500),
                    BankTxn("31-Dec-2025", "NEFT-CR/SAHYADRI CLOUD TECH SALARY DEC", "NEFT99875", credit=127800),
                ],
            ),
            form16=Form16Spec(
                financial_year="2024-25",
                assessment_year="2025-26",
                employer_tan="BLRS44219D",
                employee_pan="ABCDS4102K",
                gross_salary=1800000,
                standard_deduction=75000,
                taxable_income=1725000,
                tax_payable=156000,
                tds_q1=39000,
                tds_q2=39000,
                tds_q3=39000,
                tds_q4=39000,
            ),
            expected_monthly_income_inr=150000.0,
            expected_existing_monthly_emi_inr=12500.0,
            notes="Clean baseline conforming salaried profile.",
        )
    )

    # 2. Payslip and bank salary mismatch
    s2_ps = _std_payslips(70000, 28000, 34000, 8000, 8400, 200, 12400)  # Gross 140k, Net 119k
    scenarios.append(
        ApplicantScenario(
            application_id="APP02",
            folder_slug="APP02_priya_nair",
            scenario_key="payslip_bank_mismatch",
            scenario_description="Payslip net pay is Rs. 1,19,000/month, but bank statement only receives Rs. 92,000/month salary credits.",
            borrower_name="Priya Nair",
            pan="BCDEF5219M",
            city="Mumbai, Maharashtra",
            employment_type="salaried",
            employer_name="Kaveri FinServe Pvt Ltd",
            employer_address="Bandra Kurla Complex, Mumbai - 400051",
            designation="Product Manager",
            employee_id="KFS-1190",
            uan="100772190442",
            proposed_loan_amount_inr=5200000,
            property_value_inr=7000000,
            payslips=s2_ps,
            bank_statement=BankStatementSpec(
                bank_name="Bharat National Bank",
                branch="Bandra West, Mumbai",
                ifsc="BNKB0001088",
                account_number_masked="XXXX XXXX 7310",
                account_type="Savings",
                statement_period="01-Oct-2025 to 31-Dec-2025",
                opening_balance=290000.0,
                transactions=[
                    BankTxn("06-Oct-2025", "UPI/UTILITIES/BEST", "UPI221109", debit=3200),
                    BankTxn("31-Oct-2025", "NEFT-CR/KAVERI FINSERVE SALARY OCT", "NEFT71201", credit=92000),
                    BankTxn("08-Nov-2025", "IMPS/SOCIETY MAINTENANCE", "IMPS71822", debit=7500),
                    BankTxn("29-Nov-2025", "NEFT-CR/KAVERI FINSERVE SALARY NOV", "NEFT71588", credit=92000),
                    BankTxn("08-Dec-2025", "ACH-DR/CREDIT CARD AUTOPAY", "ACH77120", debit=18500),
                    BankTxn("31-Dec-2025", "NEFT-CR/KAVERI FINSERVE SALARY DEC", "NEFT71992", credit=92000),
                ],
            ),
            form16=Form16Spec(
                financial_year="2024-25",
                assessment_year="2025-26",
                employer_tan="MUMK11294A",
                employee_pan="BCDEF5219M",
                gross_salary=1680000,
                standard_deduction=75000,
                taxable_income=1605000,
                tax_payable=148800,
                tds_q1=37200,
                tds_q2=37200,
                tds_q3=37200,
                tds_q4=37200,
            ),
            expected_monthly_income_inr=140000.0,
            expected_existing_monthly_emi_inr=0.0,
            expected_discrepancies=[
                {
                    "type": "payslip_bank_salary_mismatch",
                    "severity": "high",
                    "details": "Payslip Net Pay is Rs. 1,19,000.00/month while bank statement salary credits are Rs. 92,000.00/month (-22.69% variance).",
                }
            ],
        )
    )

    # 3. Missing payslip (Nov 2025 missing)
    s3_months = [
        ("October 2025", "01-Oct-2025 to 31-Oct-2025", "31-Oct-2025", 31),
        ("December 2025", "01-Dec-2025 to 31-Dec-2025", "31-Dec-2025", 31),
    ]
    s3_ps = _std_payslips(55000, 22000, 27000, 6000, 6600, 200, 8700, months=s3_months)  # Gross 110k, Net 94.5k
    scenarios.append(
        ApplicantScenario(
            application_id="APP03",
            folder_slug="APP03_rohan_deshmukh",
            scenario_key="missing_payslip",
            scenario_description="Only 2 of 3 required monthly payslips provided (November 2025 payslip missing).",
            borrower_name="Rohan Deshmukh",
            pan="CDEFG6341R",
            city="Pune, Maharashtra",
            employment_type="salaried",
            employer_name="Deccan Logistics Solutions Pvt Ltd",
            employer_address="Hinjewadi Phase II, Pune - 411057",
            designation="Operations Lead",
            employee_id="DLS-2084",
            uan="100881239014",
            proposed_loan_amount_inr=3600000,
            property_value_inr=4800000,
            payslips=s3_ps,
            bank_statement=BankStatementSpec(
                bank_name="Indus Metro Bank",
                branch="Shivajinagar, Pune",
                ifsc="IMBK0000219",
                account_number_masked="XXXX XXXX 9104",
                account_type="Savings",
                statement_period="01-Oct-2025 to 31-Dec-2025",
                opening_balance=195000.0,
                transactions=[
                    BankTxn("05-Oct-2025", "UPI/GROCERIES/DMART", "UPI30112", debit=5400),
                    BankTxn("31-Oct-2025", "NEFT-CR/DECCAN LOGISTICS SALARY OCT", "NEFT30199", credit=94500),
                    BankTxn("12-Nov-2025", "ACH-DR/TWO WHEELER EMI", "ACH30244", debit=5200),
                    BankTxn("29-Nov-2025", "NEFT-CR/DECCAN LOGISTICS SALARY NOV", "NEFT30512", credit=94500),
                    BankTxn("12-Dec-2025", "ACH-DR/TWO WHEELER EMI", "ACH30891", debit=5200),
                    BankTxn("31-Dec-2025", "NEFT-CR/DECCAN LOGISTICS SALARY DEC", "NEFT30998", credit=94500),
                ],
            ),
            form16=Form16Spec(
                financial_year="2024-25",
                assessment_year="2025-26",
                employer_tan="PUND88124C",
                employee_pan="CDEFG6341R",
                gross_salary=1320000,
                standard_deduction=75000,
                taxable_income=1245000,
                tax_payable=104400,
                tds_q1=26100,
                tds_q2=26100,
                tds_q3=26100,
                tds_q4=26100,
            ),
            expected_monthly_income_inr=110000.0,
            expected_existing_monthly_emi_inr=5200.0,
            expected_discrepancies=[
                {
                    "type": "missing_payslip",
                    "severity": "medium",
                    "details": "Only 2 payslips uploaded (October 2025, December 2025); November 2025 payslip is missing.",
                }
            ],
        )
    )

    # 4. Irregular salary credits
    s4_ps = _std_payslips(47500, 19000, 22500, 6000, 5700, 200, 7100)  # Gross 95k, Net 82k
    scenarios.append(
        ApplicantScenario(
            application_id="APP04",
            folder_slug="APP04_sneha_kulkarni",
            scenario_key="irregular_salary_credits",
            scenario_description="Salary credits in bank statement are delayed, split into partial tranches, and December credit is missing as of 31-Dec-2025.",
            borrower_name="Sneha Kulkarni",
            pan="DEFGH7452N",
            city="Hyderabad, Telangana",
            employment_type="salaried",
            employer_name="Narmada Consumer Brands Pvt Ltd",
            employer_address="HITEC City, Madhapur, Hyderabad - 500081",
            designation="Brand Marketing Manager",
            employee_id="NCB-774",
            uan="100665412098",
            proposed_loan_amount_inr=3000000,
            property_value_inr=4200000,
            payslips=s4_ps,
            bank_statement=BankStatementSpec(
                bank_name="Deccan Metro Bank",
                branch="Jubilee Hills, Hyderabad",
                ifsc="DMBK0000607",
                account_number_masked="XXXX XXXX 3349",
                account_type="Savings",
                statement_period="01-Oct-2025 to 31-Dec-2025",
                opening_balance=142000.0,
                transactions=[
                    BankTxn("09-Nov-2025", "NEFT-CR/NARMADA BRANDS OCT SALARY DELAYED", "NEFT44011", credit=82000),
                    BankTxn("14-Nov-2025", "UPI/RENT/HYD", "UPI44088", debit=22000),
                    BankTxn("04-Dec-2025", "IMPS-CR/NARMADA BRANDS PARTIAL SALARY", "IMPS44510", credit=45000),
                    BankTxn("18-Dec-2025", "IMPS-CR/NARMADA BRANDS BALANCE NOV SAL", "IMPS44722", credit=37000),
                    BankTxn("20-Dec-2025", "UPI/UTILITIES/TSSPDCL", "UPI44911", debit=3800),
                ],
            ),
            form16=Form16Spec(
                financial_year="2024-25",
                assessment_year="2025-26",
                employer_tan="HYDN22918B",
                employee_pan="DEFGH7452N",
                gross_salary=1140000,
                standard_deduction=75000,
                taxable_income=1065000,
                tax_payable=85200,
                tds_q1=21300,
                tds_q2=21300,
                tds_q3=21300,
                tds_q4=21300,
            ),
            expected_monthly_income_inr=95000.0,
            expected_existing_monthly_emi_inr=0.0,
            expected_discrepancies=[
                {
                    "type": "irregular_salary_credits",
                    "severity": "high",
                    "details": "October salary credited late on 09-Nov-2025; November salary split into two tranches (04-Dec and 18-Dec); December salary missing by statement end.",
                }
            ],
        )
    )

    # 5. High existing EMI
    s5_ps = _std_payslips(67500, 27000, 32500, 8000, 8100, 200, 12200)  # Gross 135k, Net 114.5k
    scenarios.append(
        ApplicantScenario(
            application_id="APP05",
            folder_slug="APP05_karthik_subramanian",
            scenario_key="high_existing_emi",
            scenario_description="High existing monthly loan EMIs (Rs. 68,500/month across 3 loans, ~59.8% of net pay).",
            borrower_name="Karthik Subramanian",
            pan="EFGHJ8563P",
            city="Chennai, Tamil Nadu",
            employment_type="salaried",
            employer_name="Coromandel Systems Pvt Ltd",
            employer_address="Tidel Park, Taramani, Chennai - 600113",
            designation="Principal Architect",
            employee_id="CSL-3092",
            uan="100554321987",
            proposed_loan_amount_inr=4800000,
            property_value_inr=6200000,
            payslips=s5_ps,
            bank_statement=BankStatementSpec(
                bank_name="Bharat National Bank",
                branch="Adyar, Chennai",
                ifsc="BNKB0001140",
                account_number_masked="XXXX XXXX 6623",
                account_type="Savings",
                statement_period="01-Oct-2025 to 31-Dec-2025",
                opening_balance=168000.0,
                transactions=[
                    BankTxn("05-Oct-2025", "ACH-DR/PERSONAL LOAN EMI 14/36", "ACH55011", debit=28500),
                    BankTxn("10-Oct-2025", "ACH-DR/CAR LOAN EMI 22/60", "ACH55012", debit=24000),
                    BankTxn("15-Oct-2025", "ACH-DR/CONSUMER LOAN EMI 08/18", "ACH55013", debit=16000),
                    BankTxn("31-Oct-2025", "NEFT-CR/COROMANDEL SYS SALARY OCT", "NEFT55100", credit=114500),
                    BankTxn("05-Nov-2025", "ACH-DR/PERSONAL LOAN EMI 15/36", "ACH55211", debit=28500),
                    BankTxn("10-Nov-2025", "ACH-DR/CAR LOAN EMI 23/60", "ACH55212", debit=24000),
                    BankTxn("15-Nov-2025", "ACH-DR/CONSUMER LOAN EMI 09/18", "ACH55213", debit=16000),
                    BankTxn("29-Nov-2025", "NEFT-CR/COROMANDEL SYS SALARY NOV", "NEFT55300", credit=114500),
                    BankTxn("05-Dec-2025", "ACH-DR/PERSONAL LOAN EMI 16/36", "ACH55411", debit=28500),
                    BankTxn("10-Dec-2025", "ACH-DR/CAR LOAN EMI 24/60", "ACH55412", debit=24000),
                    BankTxn("15-Dec-2025", "ACH-DR/CONSUMER LOAN EMI 10/18", "ACH55413", debit=16000),
                    BankTxn("31-Dec-2025", "NEFT-CR/COROMANDEL SYS SALARY DEC", "NEFT55500", credit=114500),
                ],
            ),
            form16=Form16Spec(
                financial_year="2024-25",
                assessment_year="2025-26",
                employer_tan="CHEC33109E",
                employee_pan="EFGHJ8563P",
                gross_salary=1620000,
                standard_deduction=75000,
                taxable_income=1545000,
                tax_payable=146400,
                tds_q1=36600,
                tds_q2=36600,
                tds_q3=36600,
                tds_q4=36600,
            ),
            expected_monthly_income_inr=135000.0,
            expected_existing_monthly_emi_inr=68500.0,
            expected_discrepancies=[
                {
                    "type": "high_existing_emi",
                    "severity": "high",
                    "details": "Existing recurring loan EMIs total Rs. 68,500.00/month (~59.8% of Rs. 1,14,500.00 net pay), causing FOIR/DTI breach with proposed mortgage.",
                }
            ],
        )
    )

    # 6. Self-employed applicant (Business current account only, no payslips or Form 16)
    scenarios.append(
        ApplicantScenario(
            application_id="APP06",
            folder_slug="APP06_meera_agarwal",
            scenario_key="self_employed",
            scenario_description="Self-employed proprietor with business current account credits; no employer payslips or Form 16.",
            borrower_name="Meera Agarwal",
            pan="FGHJK9124L",
            city="Jaipur, Rajasthan",
            employment_type="self_employed",
            employer_name="Agarwal Design & Architecture Studio",
            employer_address="C-Scheme, Ashok Marg, Jaipur - 302001",
            designation="Proprietor & Principal Architect",
            employee_id="SELF-EMP",
            uan=None,
            proposed_loan_amount_inr=4200000,
            property_value_inr=5800000,
            payslips=[],
            bank_statement=BankStatementSpec(
                bank_name="Indus Metro Bank",
                branch="MI Road, Jaipur",
                ifsc="IMBK0000315",
                account_number_masked="XXXX XXXX 8812",
                account_type="Current (Proprietorship)",
                statement_period="01-Oct-2025 to 31-Dec-2025",
                opening_balance=640000.0,
                transactions=[
                    BankTxn("04-Oct-2025", "NEFT-CR/INVOICE #412 AMBER HERITAGE", "NEFT66011", credit=145000),
                    BankTxn("10-Oct-2025", "IMPS/STUDIO STAFF SALARY OCT", "IMPS66022", debit=48000),
                    BankTxn("22-Oct-2025", "NEFT-CR/INVOICE #418 MARWAR RESORTS", "NEFT66045", credit=65000),
                    BankTxn("06-Nov-2025", "NEFT-CR/INVOICE #425 PINKCITY INTERIORS", "NEFT66110", credit=160000),
                    BankTxn("10-Nov-2025", "IMPS/STUDIO STAFF SALARY NOV", "IMPS66122", debit=48000),
                    BankTxn("18-Nov-2025", "UPI/CAD LICENSE & OFFICE RENT", "UPI66155", debit=32000),
                    BankTxn("09-Dec-2025", "NEFT-CR/INVOICE #431 RAJPUTANA VILLAS", "NEFT66210", credit=185000),
                    BankTxn("10-Dec-2025", "IMPS/STUDIO STAFF SALARY DEC", "IMPS66222", debit=48000),
                ],
            ),
            form16=None,
            expected_monthly_income_inr=None,
            expected_monthly_gross_receipts_inr=185000.0,
            expected_monthly_business_expenses_inr=58666.67,
            expected_monthly_net_business_income_inr=126333.33,
            expected_existing_monthly_emi_inr=0.0,
            expected_discrepancies=[
                {
                    "type": "self_employed_income_verification_required",
                    "severity": "medium",
                    "details": "Self-employed applicant has no payslips or Form 16; requires 2-3 years ITR, Computation of Income, and audited P&L.",
                }
            ],
        )
    )

    # 7. Form 16 and payslip income mismatch
    s7_ps = _std_payslips(80000, 32000, 40000, 8000, 9600, 200, 17200)  # Gross 160k (19.2L/yr), Net 133k
    scenarios.append(
        ApplicantScenario(
            application_id="APP07",
            folder_slug="APP07_siddharth_verma",
            scenario_key="form16_payslip_mismatch",
            scenario_description="Annualized payslip gross is Rs. 19,20,000, whereas Form 16 reports only Rs. 12,60,000.",
            borrower_name="Siddharth Verma",
            pan="GHJKL2034D",
            city="Gurugram, Haryana",
            employment_type="salaried",
            employer_name="Vindhya Infra Projects Ltd",
            employer_address="Cyber City, DLF Phase II, Gurugram - 122002",
            designation="Finance Controller",
            employee_id="VIP-882",
            uan="100441298765",
            proposed_loan_amount_inr=5500000,
            property_value_inr=7500000,
            payslips=s7_ps,
            bank_statement=BankStatementSpec(
                bank_name="Deccan Metro Bank",
                branch="Cyber Hub, Gurugram",
                ifsc="DMBK0000891",
                account_number_masked="XXXX XXXX 1190",
                account_type="Savings",
                statement_period="01-Oct-2025 to 31-Dec-2025",
                opening_balance=510000.0,
                transactions=[
                    BankTxn("31-Oct-2025", "NEFT-CR/VINDHYA INFRA SALARY OCT", "NEFT77011", credit=133000),
                    BankTxn("05-Nov-2025", "ACH-DR/HOME APPLIANCE EMI", "ACH77022", debit=9500),
                    BankTxn("29-Nov-2025", "NEFT-CR/VINDHYA INFRA SALARY NOV", "NEFT77111", credit=133000),
                    BankTxn("05-Dec-2025", "ACH-DR/HOME APPLIANCE EMI", "ACH77122", debit=9500),
                    BankTxn("31-Dec-2025", "NEFT-CR/VINDHYA INFRA SALARY DEC", "NEFT77211", credit=133000),
                ],
            ),
            form16=Form16Spec(
                financial_year="2024-25",
                assessment_year="2025-26",
                employer_tan="DELV55120F",
                employee_pan="GHJKL2034D",
                gross_salary=1260000,
                standard_deduction=75000,
                taxable_income=1185000,
                tax_payable=96000,
                tds_q1=24000,
                tds_q2=24000,
                tds_q3=24000,
                tds_q4=24000,
            ),
            expected_monthly_income_inr=160000.0,
            expected_existing_monthly_emi_inr=9500.0,
            expected_discrepancies=[
                {
                    "type": "form16_payslip_income_mismatch",
                    "severity": "high",
                    "details": "Annualized payslip gross is Rs. 19,20,000.00 vs Form 16 gross salary of Rs. 12,60,000.00 (34.38% variance).",
                }
            ],
        )
    )

    # 8. Multiple bank credits
    s8_ps = _std_payslips(60000, 24000, 29000, 7000, 7200, 200, 10100)  # Gross 120k, Net 102.5k
    scenarios.append(
        ApplicantScenario(
            application_id="APP08",
            folder_slug="APP08_ananya_chatterjee",
            scenario_key="multiple_bank_credits",
            scenario_description="Bank statement contains salary credits plus multiple recurring non-salary credits (rental, freelance, transfers).",
            borrower_name="Ananya Chatterjee",
            pan="HJKLM3145B",
            city="Kolkata, West Bengal",
            employment_type="salaried",
            employer_name="Hooghly Analytics Pvt Ltd",
            employer_address="Salt Lake Sector V, Kolkata - 700091",
            designation="Lead Data Scientist",
            employee_id="HAL-519",
            uan="100339812445",
            proposed_loan_amount_inr=3800000,
            property_value_inr=5000000,
            payslips=s8_ps,
            bank_statement=BankStatementSpec(
                bank_name="Bharat National Bank",
                branch="Park Street, Kolkata",
                ifsc="BNKB0001205",
                account_number_masked="XXXX XXXX 5502",
                account_type="Savings",
                statement_period="01-Oct-2025 to 31-Dec-2025",
                opening_balance=330000.0,
                transactions=[
                    BankTxn("03-Oct-2025", "UPI/GROCERIES/BIGBASKET", "UPI88000", debit=6200),
                    BankTxn("05-Oct-2025", "IMPS-CR/TENANT RENT BALLYGUNGE", "IMPS88001", credit=22000),
                    BankTxn("07-Oct-2025", "IMPS/APARTMENT RENT SALT LAKE", "IMPS88008", debit=24000),
                    BankTxn("14-Oct-2025", "NEFT-CR/CONSULTING FEE DATA AUDIT", "NEFT88015", credit=38000),
                    BankTxn("22-Oct-2025", "UPI/UTILITIES/CESC ELECTRICITY", "UPI88040", debit=3400),
                    BankTxn("31-Oct-2025", "NEFT-CR/HOOGHLY ANALYTICS SALARY OCT", "NEFT88099", credit=102500),
                    BankTxn("05-Nov-2025", "IMPS-CR/TENANT RENT BALLYGUNGE", "IMPS88101", credit=22000),
                    BankTxn("07-Nov-2025", "IMPS/APARTMENT RENT SALT LAKE", "IMPS88108", debit=24000),
                    BankTxn("12-Nov-2025", "ACH-DR/CREDIT CARD BILL AUTOPAY", "ACH88125", debit=19500),
                    BankTxn("18-Nov-2025", "UPI-CR/FREELANCE WORKSHOP", "UPI88140", credit=35000),
                    BankTxn("29-Nov-2025", "NEFT-CR/HOOGHLY ANALYTICS SALARY NOV", "NEFT88199", credit=102500),
                    BankTxn("05-Dec-2025", "IMPS-CR/TENANT RENT BALLYGUNGE", "IMPS88201", credit=22000),
                    BankTxn("07-Dec-2025", "IMPS/APARTMENT RENT SALT LAKE", "IMPS88208", debit=24000),
                    BankTxn("12-Dec-2025", "CASH DEPOSIT/SELF", "CASH88230", credit=25000),
                    BankTxn("18-Dec-2025", "UPI/GROCERIES & DINING", "UPI88260", debit=7800),
                    BankTxn("31-Dec-2025", "NEFT-CR/HOOGHLY ANALYTICS SALARY DEC", "NEFT88299", credit=102500),
                ],
            ),
            form16=Form16Spec(
                financial_year="2024-25",
                assessment_year="2025-26",
                employer_tan="CALH77210G",
                employee_pan="HJKLM3145B",
                gross_salary=1440000,
                standard_deduction=75000,
                taxable_income=1365000,
                tax_payable=121200,
                tds_q1=30300,
                tds_q2=30300,
                tds_q3=30300,
                tds_q4=30300,
            ),
            expected_monthly_income_inr=120000.0,
            expected_existing_monthly_emi_inr=0.0,
            expected_discrepancies=[
                {
                    "type": "multiple_unverified_bank_credits",
                    "severity": "medium",
                    "details": "Multiple non-salary credits (rental income Rs. 22,000/mo, freelance Rs. 35,000-38,000, cash deposit Rs. 25,000) require source verification.",
                }
            ],
        )
    )

    # 9. Missing bank statement
    s9_ps = _std_payslips(52500, 21000, 25500, 6000, 6300, 200, 8500)  # Gross 105k, Net 90k
    scenarios.append(
        ApplicantScenario(
            application_id="APP09",
            folder_slug="APP09_devansh_patel",
            scenario_key="missing_bank_statement",
            scenario_description="Payslips and Form 16 are provided, but the mandatory 3-month bank statement is missing.",
            borrower_name="Devansh Patel",
            pan="JKLMN4256T",
            city="Ahmedabad, Gujarat",
            employment_type="salaried",
            employer_name="Sabarmati Chemicals Ltd",
            employer_address="SG Highway, Bodakdev, Ahmedabad - 380054",
            designation="Regional Sales Manager",
            employee_id="SCL-1504",
            uan="100229876543",
            proposed_loan_amount_inr=3200000,
            property_value_inr=4400000,
            payslips=s9_ps,
            bank_statement=None,
            form16=Form16Spec(
                financial_year="2024-25",
                assessment_year="2025-26",
                employer_tan="AHMS99412H",
                employee_pan="JKLMN4256T",
                gross_salary=1260000,
                standard_deduction=75000,
                taxable_income=1185000,
                tax_payable=102000,
                tds_q1=25500,
                tds_q2=25500,
                tds_q3=25500,
                tds_q4=25500,
            ),
            expected_monthly_income_inr=105000.0,
            expected_existing_monthly_emi_inr=0.0,
            expected_discrepancies=[
                {
                    "type": "missing_bank_statement",
                    "severity": "high",
                    "details": "Bank statement is missing; salary credit verification and existing EMI obligations cannot be confirmed.",
                }
            ],
        )
    )

    # 10. Scanned documents requiring OCR
    s10_ps = _std_payslips(62500, 25000, 30500, 7000, 7500, 200, 10800)  # Gross 125k, Net 106.5k
    scenarios.append(
        ApplicantScenario(
            application_id="APP10",
            folder_slug="APP10_vikram_joshi",
            scenario_key="scanned_ocr_required",
            scenario_description="All submitted PDFs are image-based scanned documents with no embedded text layer, requiring OCR.",
            borrower_name="Vikram Joshi",
            pan="KLMNP5367V",
            city="Indore, Madhya Pradesh",
            employment_type="salaried",
            employer_name="Malwa Precision Engineering Pvt Ltd",
            employer_address="Pithampur Industrial Area, Indore - 454775",
            designation="Engineering Manager",
            employee_id="MPE-903",
            uan="100112233445",
            proposed_loan_amount_inr=3500000,
            property_value_inr=4600000,
            payslips=s10_ps,
            bank_statement=BankStatementSpec(
                bank_name="Indus Metro Bank",
                branch="Vijay Nagar, Indore",
                ifsc="IMBK0000511",
                account_number_masked="XXXX XXXX 2745",
                account_type="Savings",
                statement_period="01-Oct-2025 to 31-Dec-2025",
                opening_balance=260000.0,
                transactions=[
                    BankTxn("08-Oct-2025", "ACH-DR/HOME APPLIANCE EMI", "ACH99011", debit=4500),
                    BankTxn("31-Oct-2025", "NEFT-CR/MALWA PRECISION SALARY OCT", "NEFT99055", credit=106500),
                    BankTxn("08-Nov-2025", "ACH-DR/HOME APPLIANCE EMI", "ACH99111", debit=4500),
                    BankTxn("29-Nov-2025", "NEFT-CR/MALWA PRECISION SALARY NOV", "NEFT99155", credit=106500),
                    BankTxn("08-Dec-2025", "ACH-DR/HOME APPLIANCE EMI", "ACH99211", debit=4500),
                    BankTxn("31-Dec-2025", "NEFT-CR/MALWA PRECISION SALARY DEC", "NEFT99255", credit=106500),
                ],
            ),
            form16=Form16Spec(
                financial_year="2024-25",
                assessment_year="2025-26",
                employer_tan="INDM66218J",
                employee_pan="KLMNP5367V",
                gross_salary=1500000,
                standard_deduction=75000,
                taxable_income=1425000,
                tax_payable=129600,
                tds_q1=32400,
                tds_q2=32400,
                tds_q3=32400,
                tds_q4=32400,
            ),
            requires_ocr=True,
            expected_monthly_income_inr=125000.0,
            expected_existing_monthly_emi_inr=4500.0,
            expected_discrepancies=[
                {
                    "type": "scanned_document_ocr_required",
                    "severity": "low",
                    "details": "Submitted PDFs are image-only scans without a digital text layer; OCR pipeline required before extraction.",
                }
            ],
        )
    )

    return scenarios


def _clean_generated_outputs() -> None:
    """Safely remove previously generated files inside synthetic output directories only."""
    synthetic_root = (REPO_ROOT / "data" / "synthetic").resolve()
    apps_dir = APPLICATIONS_DIR.resolve()
    expected_dir = EXPECTED_RESULTS_PATH.parent.resolve()

    if not apps_dir.is_relative_to(synthetic_root) or not expected_dir.is_relative_to(synthetic_root):
        raise RuntimeError("Refusing to clean paths outside data/synthetic/")

    if apps_dir.exists():
        for entry in apps_dir.iterdir():
            resolved = entry.resolve()
            if resolved.parent != apps_dir:
                continue
            if resolved.is_dir():
                shutil.rmtree(resolved)
            elif resolved.is_file():
                resolved.unlink()

    if expected_dir.exists():
        for entry in expected_dir.iterdir():
            resolved = entry.resolve()
            if resolved.parent == expected_dir and resolved.is_file() and resolved.suffix == ".json":
                resolved.unlink()


def generate_dataset() -> None:
    _clean_generated_outputs()
    APPLICATIONS_DIR.mkdir(parents=True, exist_ok=True)
    EXPECTED_RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)

    scenarios = build_scenarios()
    expected_records: List[Dict[str, Any]] = []

    for idx, app in enumerate(scenarios, start=1):
        app_dir = APPLICATIONS_DIR / app.folder_slug
        app_dir.mkdir(parents=True, exist_ok=True)

        available_docs: Dict[str, Any] = {
            "payslips": [],
            "bank_statement": None,
            "form_16": None,
        }

        # 1. Generate Payslips
        for ps_idx, ps in enumerate(app.payslips, start=1):
            month_tag = ps.month_label.lower().replace(" ", "_")
            filename = f"payslip_{ps_idx}_{month_tag}.pdf"
            out_path = app_dir / filename
            pdf_bytes = _render_payslip_pdf_bytes(app, ps)
            if app.requires_ocr:
                pdf_bytes = _convert_pdf_to_scanned_pdf_bytes(pdf_bytes, seed=idx * 100 + ps_idx)
            out_path.write_bytes(pdf_bytes)
            available_docs["payslips"].append(str(out_path.relative_to(REPO_ROOT).as_posix()))

        # 2. Generate Bank Statement
        if app.bank_statement is not None:
            filename = "bank_statement_oct_dec_2025.pdf"
            out_path = app_dir / filename
            pdf_bytes = _render_bank_statement_pdf_bytes(app, app.bank_statement)
            if app.requires_ocr:
                pdf_bytes = _convert_pdf_to_scanned_pdf_bytes(pdf_bytes, seed=idx * 100 + 50)
            out_path.write_bytes(pdf_bytes)
            available_docs["bank_statement"] = str(out_path.relative_to(REPO_ROOT).as_posix())

        # 3. Generate Form 16
        if app.form16 is not None:
            filename = "form16_fy2024_25.pdf"
            out_path = app_dir / filename
            pdf_bytes = _render_form16_pdf_bytes(app, app.form16)
            if app.requires_ocr:
                pdf_bytes = _convert_pdf_to_scanned_pdf_bytes(pdf_bytes, seed=idx * 100 + 90)
            out_path.write_bytes(pdf_bytes)
            available_docs["form_16"] = str(out_path.relative_to(REPO_ROOT).as_posix())

        # 4. Build independent ground-truth record
        ground_truth_financials: Dict[str, Any] = {
            "monthly_gross_income_inr": app.expected_monthly_income_inr,
            "monthly_net_payslip_inr": app.payslips[0].net_pay if app.payslips else None,
            "annual_form16_gross_inr": app.form16.gross_salary if app.form16 else None,
            "existing_monthly_emi_inr": app.expected_existing_monthly_emi_inr,
        }
        if app.employment_type == "self_employed":
            total_receipts = sum(t.credit for t in app.bank_statement.transactions) if app.bank_statement else 0.0
            total_expenses = sum(t.debit for t in app.bank_statement.transactions) if app.bank_statement else 0.0
            ground_truth_financials.update(
                {
                    "three_month_gross_business_receipts_inr": total_receipts,
                    "three_month_business_expenses_inr": total_expenses,
                    "three_month_net_business_income_inr": total_receipts - total_expenses,
                    "monthly_gross_business_receipts_inr": app.expected_monthly_gross_receipts_inr,
                    "monthly_business_expenses_inr": app.expected_monthly_business_expenses_inr,
                    "estimated_monthly_net_business_income_inr": app.expected_monthly_net_business_income_inr,
                }
            )

        expected_records.append(
            {
                "application_id": app.application_id,
                "folder": app.folder_slug,
                "scenario": app.scenario_key,
                "scenario_description": app.scenario_description,
                "borrower": {
                    "name": app.borrower_name,
                    "pan": app.pan,
                    "city": app.city,
                    "employment_type": app.employment_type,
                    "employer_name": app.employer_name,
                    "designation": app.designation,
                },
                "loan_request": {
                    "currency": "INR",
                    "proposed_loan_amount_inr": app.proposed_loan_amount_inr,
                    "property_value_inr": app.property_value_inr,
                },
                "ground_truth_financials": ground_truth_financials,
                "available_documents": available_docs,
                "requires_ocr": app.requires_ocr,
                "expected_discrepancies": app.expected_discrepancies,
            }
        )

    payload = {
        "dataset_name": "LoanFlow AI Synthetic Indian Mortgage Dataset",
        "currency": "INR",
        "total_applications": len(expected_records),
        "applications": expected_records,
    }
    EXPECTED_RESULTS_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"Generated {len(expected_records)} applications under: {APPLICATIONS_DIR}")
    print(f"Saved ground truth to: {EXPECTED_RESULTS_PATH}")


if __name__ == "__main__":
    generate_dataset()
