# PII Detection & Data Quality Validation Pipeline

A Python pipeline that profiles raw customer data, detects and quantifies PII, validates schema compliance, cleans and normalises records, and masks sensitive fields before analytics hand-off.

Built as a data engineering lab for a fintech context.

---

## What it does

```
Raw CSV  ──►  Profile  ──►  Detect PII  ──►  Validate
                                                  │
                                              Clean & Fix
                                                  │
                                            Mask PII  ──►  Analytics-safe CSV
                                                  │
                                            Reports & Logs
```

| Stage               | What happens                                                                                 |
| ------------------- | -------------------------------------------------------------------------------------------- |
| **1 Load**          | Read CSV; pre-flight raw field-count check catches column-shift bugs before pandas parses    |
| **2 Profile**       | Completeness %, type inference, format distributions, uniqueness — `data_quality_report.txt` |
| **3 PII Detection** | Regex-based quantification per column; breach risk narrative — `pii_detection_report.txt`    |
| **4 Validate**      | Column-level rules (format, range, categorical, business rules) — `validation_results.txt`   |
| **5 Clean**         | Column-shift repair, date/phone normalisation, case fixing, null fills — `cleaning_log.txt`  |
| **6 Mask**          | Field-level PII masking; analytics-safe CSV produced — `masked_sample.txt`                   |

---

## Project Structure

```
PII_Detection/
├── data/
│   ├── customers_raw.csv          # Original messy input
│   ├── customers_cleaned.csv      # After Stage 5 cleaning
│   └── customers_masked.csv       # After Stage 6 masking (analytics-safe)
│
├── src/
│   ├── config.py                  # Schema definition, Severity/Category enums, QualityIssue dataclass
│   ├── profiler.py                # DataProfiler — completeness, type inference, format distributions
│   ├── validators.py              # ColumnValidator — all validation rules
│   ├── pii_detector.py            # PIIDetector — schema-level PII classification + pattern scanning
│   ├── pii_reporter.py            # PIIReportGenerator — Part 2 report
│   ├── validation_reporter.py     # ValidationReporter — Part 3 report
│   ├── remediator.py              # DataRemediator — cleaning transformations + audit log
│   ├── masker.py                  # PIIMasker — field-level masking
│   └── reporter.py                # ReportGenerator — Part 1 quality report
│
├── output/
│   ├── data_quality_report.txt    # Part 1 — profiling report
│   ├── pii_detection_report.txt   # Part 2 — PII quantification & risk
│   ├── validation_results.txt     # Part 3 — failures by column and row
│   ├── cleaning_log.txt           # Part 4 — every transformation with before/after values
│   ├── masked_sample.txt          # Part 5 — before/after masking comparison
│   └── pipeline_execution_report.txt  # Part 6 — full run summary
│
├── pipeline.py                    # Entry point — orchestrates all 6 stages
├── reflection.md                  # Part 7 — governance reflection
└── README.md                      # This file
```

---

## Setup

**Python requirement:** 3.12 (via pyenv)

```bash
# Clone / navigate to the project
cd PII_Detection

# Install dependency
~/.pyenv/versions/3.12.3/bin/pip install pandas

# Run the full pipeline
~/.pyenv/versions/3.12.3/bin/python3 pipeline.py
```

Optional arguments:

```bash
python3 pipeline.py --input data/customers_raw.csv --output-dir output
```

> **Note on the virtual environment:** the `pii/` venv's Python 3.12 build is linked against the system `libpython`, which has a broken `_ctypes` on this WSL2 installation. Use the pyenv interpreter directly instead.

---

## Dataset Schema

| Column           | Type    | Rules                                     |
| ---------------- | ------- | ----------------------------------------- |
| `customer_id`    | INTEGER | Unique, positive                          |
| `first_name`     | STRING  | Non-empty, 2–50 chars, alphabetic         |
| `last_name`      | STRING  | Non-empty, 2–50 chars, alphabetic         |
| `email`          | STRING  | Valid RFC-5322 format, lowercase          |
| `phone`          | STRING  | Canonical format `NNN-NNN-NNNN`           |
| `date_of_birth`  | DATE    | `YYYY-MM-DD`, age 18–120 years            |
| `address`        | STRING  | Non-empty, 10–200 chars                   |
| `income`         | FLOAT   | Non-negative, ≤ $10M                      |
| `account_status` | STRING  | One of: `active`, `inactive`, `suspended` |
| `created_date`   | DATE    | `YYYY-MM-DD`                              |

---

## What the Pipeline Found

Running on `customers_raw.csv` (10 records):

### Data quality summary

| Metric                             | Value                       |
| ---------------------------------- | --------------------------- |
| Issues found in raw data           | **14** across **8/10 rows** |
| Issues resolved by cleaning        | **9**                       |
| Issues requiring manual correction | **5**                       |
| Transformations applied            | **16**                      |
| Records deleted                    | **0**                       |

### Issues by severity (raw data)

| Severity     | Count | Examples                                                                          |
| ------------ | ----- | --------------------------------------------------------------------------------- |
| **CRITICAL** | 8     | Column-shift (row 2), unparseable dates (`invalid_date`), type mismatch in income |
| **HIGH**     | 4     | Non-canonical date formats, invalid account_status, implausibly short address     |
| **MEDIUM**   | 2     | Uppercase email, non-canonical phone formats                                      |

### Most significant finding

Customer 2 (Jane Smith) had **9 fields instead of 10**. Pandas silently padded the row with `NaN` at the end, shifting four column values rightward:

| Column           | Raw (wrong)    | After repair        |
| ---------------- | -------------- | ------------------- |
| `address`        | `"95000"`      | `[ADDRESS UNKNOWN]` |
| `income`         | `"active"`     | `95000.0`           |
| `account_status` | `"2024-01-11"` | `active`            |
| `created_date`   | `NaN`          | `2024-01-11`        |

Detection required reading the raw bytes with the `csv` module **before** pandas parsed the file.

### Cleaning transformations applied

| Action                                                 | Rows affected |
| ------------------------------------------------------ | ------------- |
| Column-shift repair                                    | 1             |
| Date normalisation (`YYYY/MM/DD` → `YYYY-MM-DD`, etc.) | 4             |
| Phone normalisation (all formats → `NNN-NNN-NNNN`)     | 3             |
| Email lowercase                                        | 1             |
| Name Title Case                                        | 2             |
| Missing-value fills                                    | 5             |

### PII inventory

| Column          | PII Category        | Records with PII |
| --------------- | ------------------- | ---------------- |
| `first_name`    | Direct identifier   | 9/10             |
| `last_name`     | Direct identifier   | 9/10             |
| `email`         | Direct identifier   | 10/10            |
| `phone`         | Direct identifier   | 10/10            |
| `address`       | Direct identifier   | 8/10             |
| `date_of_birth` | Quasi-identifier    | 9/10             |
| `customer_id`   | Quasi-identifier    | 10/10            |
| `income`        | Sensitive attribute | 8/10             |

### Masking rules applied

| Column                     | Before               | After              |
| -------------------------- | -------------------- | ------------------ |
| `first_name` / `last_name` | `John`               | `J***`             |
| `email`                    | `john.doe@gmail.com` | `j***@gmail.com`   |
| `phone`                    | `555-123-4567`       | `***-***-4567`     |
| `address`                  | `123 Main St …`      | `[MASKED ADDRESS]` |
| `date_of_birth`            | `1985-03-15`         | `1985-**-**`       |

`income`, `account_status`, `created_date`, and `customer_id` are **not masked** — these are retained for analytics use.

---

## Architecture Decisions

**Custom validators over a library (Pandera/Great Expectations)**  
Each column rule is a first-class Python function with explicit severity, affected row IDs, and a business-impact statement. This produces richer, more actionable output than a schema assertion failure. A library integration would be a natural next step for CI/CD enforcement.

**Raw CSV pre-check before pandas**  
Pandas fills short rows with `NaN` at the tail — not at the position of the missing field. Column-shift bugs are invisible to any pandas-based check. The `csv` module field-count check runs before `read_csv` and is the only reliable way to detect structural row defects.

**Snapshot before DataFrame mutation**  
In pandas ≥ 2.0, `iloc[int]` returns a Copy-on-Write view. Any `.at[]` write to the DataFrame reflects immediately back through the view. Values that need to be moved must be extracted as plain Python scalars before the first write.

**No row deletion**  
The dataset is small and every record has at least some valid fields (email, phone). Deletion would permanently discard contact data that can be used for enrichment outreach. All missing values are filled with documented placeholders and flagged for manual review.

**Sentinel dates rejected**  
`1900-01-01` as a placeholder for unparseable dates was considered and rejected. It passes date-format validation silently and would produce an age of ~126 years, corrupting analytics without any error signal. Invalid dates are set to `NULL` instead and logged for manual correction.

---

## Remaining Issues (post-cleaning)

These 5 issues cannot be resolved programmatically — they require correction at the data source:

| customer_id | Column           | Issue                                                                        |
| ----------- | ---------------- | ---------------------------------------------------------------------------- |
| 6           | `date_of_birth`  | Was `"invalid_date"` — set to NULL, source correction needed                 |
| 10          | `created_date`   | Was `"invalid_date"` — set to NULL, source correction needed                 |
| 4           | `account_status` | No status available — filled `"unknown"`, manual classification needed       |
| 3           | `first_name`     | Filled `[UNKNOWN]` — triggers alphabetic check (expected sentinel behaviour) |
| 5           | `last_name`      | Filled `[UNKNOWN]` — triggers alphabetic check (expected sentinel behaviour) |

---

## Governance

See [reflection.md](reflection.md) for a full analysis covering:

- Top 5 data quality issues and their root causes
- PII risk assessment and breach impact modelling
- Masking trade-off analysis (what analytics teams gain and lose)
- Validator coverage gaps and improvement roadmap
- Production deployment model (scheduling, alerting, SLAs)
- Lessons learned and what we would do differently
