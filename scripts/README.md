# Synthetic Indian Mortgage Dataset Generator

Standalone ReportLab-based generator that creates 10 fictional Indian borrower mortgage applications with realistic Indian-format PDFs (monthly payslips, 3-month bank statement, Form 16) and an independent ground-truth `expected_results.json`.

## Setup

Install the standalone generator dependencies (separate from the backend):

```powershell
pip install -r scripts/requirements.txt
```

## Run

From the repository root:

```powershell
python scripts/generate_synthetic_dataset.py
```

Or using the project's `loanflow` conda environment:

```powershell
C:\Users\Sreeu\miniconda3\envs\loanflow\python.exe scripts/generate_synthetic_dataset.py
```

## Output Locations

- **Generated PDFs:** `data/synthetic/applications/<APPXX_borrower_name>/`
- **Ground-truth JSON:** `data/synthetic/expected_results/expected_results.json`

## Scenarios Included

1. `APP01_aarav_sharma` — Normal salaried applicant
2. `APP02_priya_nair` — Payslip and bank salary mismatch
3. `APP03_rohan_deshmukh` — Missing payslip (November 2025 missing)
4. `APP04_sneha_kulkarni` — Irregular salary credits (delayed, split, missing Dec)
5. `APP05_karthik_subramanian` — High existing EMI
6. `APP06_meera_agarwal` — Self-employed applicant (business current account only)
7. `APP07_siddharth_verma` — Form 16 and payslip income mismatch
8. `APP08_ananya_chatterjee` — Multiple bank credits (salary + rent + freelance + cash)
9. `APP09_devansh_patel` — Missing bank statement
10. `APP10_vikram_joshi` — Scanned image-only PDFs requiring OCR (zero embedded text layer)
