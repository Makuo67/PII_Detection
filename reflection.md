# Part 7 — Governance Reflection & Lessons Learned

**Project:** PII Detection & Data Quality Validation Pipeline  
**Dataset:** `data/customers_raw.csv` — 10 customer records, 10 columns  
**Pipeline result:** 14 issues found → 9 resolved automatically → 5 require manual correction

---

## 1. Biggest Data Quality Issues

Five problems stood out, ranked by impact on downstream reliability:

### Issue 1 — Silent column-shift (customer_id = 2) — *CRITICAL*

| | |
|---|---|
| **Root cause** | Jane Smith's row had 9 fields instead of 10. The `address` was omitted entirely, causing pandas to slide every subsequent value one column to the right. |
| **Effect** | Four columns silently corrupted: `address="95000"`, `income="active"`, `account_status="2024-01-11"`, `created_date=NaN`. |
| **Fix** | Pre-flight raw field-count check (using the `csv` module before pandas parses) detected the mismatch. Values re-assigned to correct columns; address set to null. |
| **Why it matters** | Pandas fills missing columns with `NaN` at the **end** of the row — not at the position of the gap. Without the raw check, all four columns would silently carry wrong values with no warning raised anywhere in pandas. |

### Issue 2 — Unparseable date literals ("invalid_date") — *CRITICAL*

| | |
|---|---|
| **Root cause** | Freeform text stored in date fields for customers 6 and 10. Likely a failed upstream ETL transformation leaving a default error string. |
| **Fix** | Set to `NULL`; logged for manual source correction. Sentinel dates (e.g. `1900-01-01`) were considered and rejected — they silently corrupt age calculations. |
| **Impact** | 2 records cannot participate in any temporal query (`ORDER BY`, `DATEDIFF`, cohort analysis) until corrected at source. |

### Issue 3 — Three coexisting date formats — *HIGH*

Three distinct formats were found across just 20 date values: `YYYY-MM-DD` (canonical), `YYYY/MM/DD` (ISO variant), and `MM/DD/YYYY` (US locale). A naive `pd.to_datetime()` call without an explicit `format=` parameter would silently misparse `01/15/2024` as 1 January 2015 on certain locales, producing wrong data with no error.

**Fix:** Multi-format parser tried formats in order; all parseable dates normalised to `YYYY-MM-DD`.

### Issue 4 — Missing required fields — *CRITICAL*

`first_name` (customer 3), `last_name` (customer 5), and `address` (customers 2 and 9) were null where the schema requires a value. Deleting these rows would lose valid email and phone data that can be used for enrichment outreach.

**Fix:** Filled with explicit placeholders (`[UNKNOWN]`, `[ADDRESS UNKNOWN]`) and flagged for enrichment.

### Issue 5 — Four phone number formats — *MEDIUM*

```
555-123-4567      ← canonical (7/10 records)
(555) 234-5678    ← with parentheses
555.789.0123      ← dot-separated
5557890123        ← raw digits, no separator
```

Without normalisation, any `JOIN` or deduplication on phone would miss matches between `(555) 234-5678` and `555-234-5678`, silently creating duplicate customer records.

**Fix:** Stripped to digits, reformatted to `NNN-NNN-NNNN`.

---

## 2. PII Risk Assessment

### What PII was detected?

| Column | Category | Records Present | Risk |
|---|---|---|---|
| `first_name` | Direct identifier | 9/10 (90%) | High |
| `last_name` | Direct identifier | 9/10 (90%) | High |
| `email` | Direct identifier | 10/10 (100%) | High |
| `phone` | Direct identifier | 10/10 (100%) | High |
| `address` | Direct identifier | 8/10 (80%) | High |
| `date_of_birth` | Quasi-identifier | 9/10 (90%) | Medium |
| `customer_id` | Quasi-identifier | 10/10 (100%) | Medium |
| `income` | Sensitive attribute | 8/10 (80%) | Medium |

### Why is it sensitive?

This dataset provides a **complete identity package**. An attacker holding all five direct identifiers plus date of birth can:

- Pass Know-Your-Customer (KYC) checks at financial institutions
- Apply for credit cards, loans, or mortgages in the customer's name
- File fraudulent tax returns
- Execute SIM-swap fraud using the phone number to bypass SMS MFA
- Conduct personalised phishing with name, employer, and income context

Income data adds a **targeting layer** — high-income customers can be prioritised for premium fraud schemes.

### What damage could a breach cause?

| Impact type | Consequence |
|---|---|
| **Legal / regulatory** | GDPR Art. 83: fines up to €20M or 4% of global annual turnover. 72-hour breach notification obligation (Art. 33). |
| **Reputational** | Customer trust collapse, media coverage, accelerated churn. |
| **Operational** | Incident response and forensic investigation typically costs €1–3M for a breach of this sensitivity level. |
| **Customer harm** | Identity theft recovery takes 6–18 months and significant personal financial cost per affected individual. |

**Severity: CRITICAL** — this 10-record sample contains sufficient data for full identity theft for up to 7 customers.

---

## 3. Masking Trade-offs

### What we gained

- Dataset is safe to share with analytics teams and third-party vendors.
- GDPR Art. 25 "data protection by design" obligation partially satisfied.
- Blast radius of a breach reduced — masked data has no PII utility.
- Meets CCPA de-identification requirements.

### What we lost

| Capability lost | Business impact |
|---|---|
| Contact customers (email / phone masked) | Marketing campaigns, fraud alerts, and support tickets impossible on masked data |
| Validate identity (names / DOB masked) | KYC and AML workflows must operate on raw data |
| Geo-analyse locations (address masked) | Regional targeting, branch proximity, and jurisdictional checks unavailable |
| Fine-grained demographic analysis | Birth year retained; month/day masked — cohort analysis is coarser |

### When is masking the right call?

**Mask when sharing with:** analytics teams, data scientists, external partners, lower environments (dev/staging/test), and regulatory submissions requiring anonymised data.

**Do not mask when the process requires:** customer outreach (CRM), identity verification (KYC/AML), legal holds, or customer-facing portals where users see their own data.

> **Rule of thumb:** raw PII should only be accessible in systems that have a specific, documented, lawful basis for processing it.

---

## 4. Validation Strategy

### What the validators caught

- All **14 issues** in the raw dataset were detected.
- The column-shift artefact triggered **three independent signals** — `address` too short, `income` non-numeric, `account_status` outside the allowed set — providing redundant confirmation that something was structurally wrong.
- Business-rule violations (customer age constraints) were evaluated for every date-of-birth value.
- Format issues were detected **pattern-by-pattern** rather than as generic type errors, giving actionable remediation hints per row.

### What they missed

- **Semantic plausibility:** Robert Wilson (customer 5) has DOB `2005-12-25`, making him ~20 years old — unusual for a full financial account. Technically valid, but a domain rule requiring manager review for accounts under 21 would flag it.
- **Cross-column consistency:** email domain could be checked against a known-bad-domain blocklist; income could be evaluated against the dataset median for statistical outliers.
- **Referential integrity:** orphaned `customer_id` values (customers not present in a transactions table) would not be caught by single-table validation.
- **Fuzzy duplicate detection:** no phonetic or edit-distance matching to catch the same person registered under slightly different names.

### How to improve

- Adopt **Great Expectations** for versioned, CI/CD-integrated schema contracts.
- Integrate **Pandera** for inline DataFrame schema assertions at transformation boundaries.
- Build a **per-record data quality score** (0–100) to prioritise the remediation backlog.
- Add cross-dataset validation once related tables (transactions, accounts) exist.

---

## 5. Production Operations

### How the pipeline would run in a real environment

| | |
|---|---|
| **Schedule** | Daily batch at 02:00 UTC on new customer ingestion files |
| **Trigger** | Event-driven on S3/GCS object upload from source systems |
| **Platform** | Apache Airflow DAG or AWS Step Functions |

**Infrastructure:**
- Raw data lands in an encrypted S3 bucket (AES-256, SSE-KMS).
- Pipeline runs in a containerised environment (Docker / ECS / k8s).
- Cleaned CSV written to a "clean zone" bucket; masked CSV to an "analytics zone".
- All outputs retained for 30 days per data retention policy.

### Escalation matrix on validation failure

| Severity | Response |
|---|---|
| **CRITICAL** | Pipeline halts. Raw data quarantined. On-call engineer paged within 5 minutes. Source team notified within 1 hour. |
| **HIGH** | Pipeline continues. Failing records routed to a quarantine table. JIRA ticket auto-created for the data steward. |
| **MEDIUM** | Pipeline continues with normalisation applied. Daily summary digest to data engineering Slack channel. |

### SLA targets

- Cleaned data available within **4 hours** of raw file landing
- Quality report delivered within **30 minutes** of pipeline run
- CRITICAL alerts acknowledged within **15 minutes**, 24/7

### Monitoring

- Data quality score tracked over time in Grafana; trend alerts if it drops >5% week-over-week.
- Pipeline runtime alerted if it exceeds 2× the p90 baseline.
- Completeness per column tracked; alert if any required column drops below 95%.

---

## 6. Lessons Learned

### What surprised us

**The column-shift is completely silent.** Pandas fills missing columns with `NaN` at the end of the row — not at the position of the missing field. A single omitted address caused four other columns (`income`, `account_status`, `created_date`) to receive entirely wrong values, with no pandas warning, exception, or log entry. The only way to catch it is to validate field counts against the raw bytes of the file *before* the DataFrame is constructed.

**Completeness metrics lie.** The `income` column showed 90% completeness (9 non-null values out of 10 rows) — but one of those "values" was the string `"active"` from the column-shift. A completeness check that only tests for `NULL` will miss type contamination. Type validation must run before, and separately from, null-count profiling.

### What was harder than expected

Designing the **missing-value fill strategy** is not a technical problem — it is a domain problem. Whether to delete a row, fill with a placeholder, or flag for human review depends on what downstream systems will do with the record. That decision requires the involvement of business stakeholders, not just data engineers.

### What we would do differently

1. **Enforce schema at the source.** A CSV with 9 fields should be rejected at the point of export, not discovered in the downstream pipeline. Source-system schema validation is cheaper than downstream cleanup.

2. **Attach row provenance metadata.** Store source system, batch ID, and ingest timestamp alongside every record. This makes debugging column-shift and source-system errors orders of magnitude faster.

3. **Separate detection from remediation.** Run the detection stage daily as a continuous data quality monitor. Run the remediation stage only after a human data steward has reviewed and approved the cleaning strategy for each issue category.

4. **Version the cleaning rules.** Treat `SCHEMA` and validators as code — committed to git, reviewed via pull request, tagged with semantic versions. As business rules change, historical records may need re-cleaning with the prior rule set.

5. **Do not store PII in flat files.** A production fintech system should store this data in an encrypted, access-controlled database with column-level encryption for the most sensitive fields. Flat CSV files on shared file systems are an anti-pattern for PII at any scale.
