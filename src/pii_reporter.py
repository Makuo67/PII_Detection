"""
Part 2 — PII Detection Report Generator

Produces pii_detection_report.txt with:
  - Column-level risk classification
  - Regex-based PII detection counts per column
  - Breach exposure narrative
  - Regulatory obligations
  - Mitigation recommendations
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Tuple

import pandas as pd

from .config import SCHEMA, PIICategory

_LINE_WIDTH = 80
_SEP = "=" * _LINE_WIDTH
_SUB = "-" * _LINE_WIDTH

# Detection regexes (applied to actual cell values)
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
_PHONE_RE = re.compile(r"^\(?\d{3}\)?[\s.\-]?\d{3}[\s.\-]?\d{4}$")
_DATE_RE = re.compile(r"^\d{4}[-/]\d{2}[-/]\d{2}$|^\d{2}/\d{2}/\d{4}$")
_ADDRESS_MIN_LEN = 10


@dataclass
class ColumnPIIStats:
    column: str
    pii_category: PIICategory
    total_rows: int
    detected_count: int

    @property
    def detection_pct(self) -> float:
        return round(self.detected_count / self.total_rows * 100, 1) if self.total_rows else 0.0

    @property
    def bar(self) -> str:
        filled = int(self.detection_pct / 100 * 20)
        return f"[{'█' * filled}{'░' * (20 - filled)}]"


class PIIReportGenerator:
    """
    Quantifies PII presence in a DataFrame and writes pii_detection_report.txt.

    Detection strategy:
      - email / phone: regex match on cell value
      - address: minimum-length heuristic (≥10 chars)
      - date_of_birth / created_date: date-pattern regex
      - names / income: non-null, non-placeholder count
    """

    _RISK_LABEL: Dict[PIICategory, str] = {
        PIICategory.DIRECT_IDENTIFIER: "HIGH",
        PIICategory.QUASI_IDENTIFIER:  "MEDIUM",
        PIICategory.SENSITIVE:         "MEDIUM",
        PIICategory.NOT_PII:           "NONE",
    }

    _GDPR_ARTICLE: Dict[PIICategory, str] = {
        PIICategory.DIRECT_IDENTIFIER: "Art. 4(1) — personal data",
        PIICategory.QUASI_IDENTIFIER:  "Art. 4(1) — personal data",
        PIICategory.SENSITIVE:         "Art. 9  — special category",
        PIICategory.NOT_PII:           "N/A",
    }

    def __init__(self, df: pd.DataFrame) -> None:
        self._df = df
        self._n = len(df)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def generate(self, output_path: str) -> None:
        stats = self._compute_stats()
        text = self._format_report(stats)
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_text(text, encoding="utf-8")

    def compute_stats(self) -> Dict[str, ColumnPIIStats]:
        return self._compute_stats()

    # ------------------------------------------------------------------
    # Detection
    # ------------------------------------------------------------------

    def _compute_stats(self) -> Dict[str, ColumnPIIStats]:
        result: Dict[str, ColumnPIIStats] = {}
        for col, schema_field in SCHEMA.items():
            if col not in self._df.columns:
                continue
            count = self._detect(col, schema_field.pii_category)
            result[col] = ColumnPIIStats(
                column=col,
                pii_category=schema_field.pii_category,
                total_rows=self._n,
                detected_count=count,
            )
        return result

    def _detect(self, col: str, cat: PIICategory) -> int:
        series = (
            self._df[col]
            .dropna()
            .astype(str)
            .str.strip()
            .pipe(lambda s: s[s != ""])
        )
        if col == "email":
            return int(series.apply(lambda v: bool(_EMAIL_RE.match(v.lower()))).sum())
        if col == "phone":
            return int(series.apply(lambda v: bool(_PHONE_RE.match(v))).sum())
        if col == "address":
            return int((series.str.len() >= _ADDRESS_MIN_LEN).sum())
        if col in ("date_of_birth", "created_date"):
            return int(series.apply(lambda v: bool(_DATE_RE.match(v))).sum())
        if col in ("first_name", "last_name"):
            return int((series.str.len() >= 2).sum())
        if col == "income":
            return int(pd.to_numeric(series, errors="coerce").notna().sum())
        if col == "customer_id":
            return int(pd.to_numeric(series, errors="coerce").notna().sum())
        return int(series.count())

    # ------------------------------------------------------------------
    # Report formatting
    # ------------------------------------------------------------------

    def _format_report(self, stats: Dict[str, ColumnPIIStats]) -> str:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        lines: List[str] = [
            "PII DETECTION REPORT",
            _SEP,
            f"Generated : {ts}",
            f"Dataset   : {self._n} records, {len(self._df.columns)} columns",
            "",
        ]
        lines += self._section_risk_assessment(stats)
        lines += self._section_detected_pii(stats)
        lines += self._section_column_classification(stats)
        lines += self._section_exposure_risk(stats)
        lines += self._section_regulatory()
        lines += self._section_mitigation()
        lines += ["", _SEP, "END OF PII DETECTION REPORT", _SEP, ""]
        return "\n".join(lines)

    # ---- Risk Assessment ----

    def _section_risk_assessment(self, stats: Dict[str, ColumnPIIStats]) -> List[str]:
        lines = [_header("RISK ASSESSMENT"), ""]
        for risk_level, cat in [
            ("HIGH  — direct identifiers (uniquely identify an individual alone)",
             PIICategory.DIRECT_IDENTIFIER),
            ("MEDIUM — quasi-identifiers (identify when combined with other fields)",
             PIICategory.QUASI_IDENTIFIER),
            ("MEDIUM — sensitive attributes (confidential but not directly identifying)",
             PIICategory.SENSITIVE),
            ("NONE   — operational metadata",
             PIICategory.NOT_PII),
        ]:
            cols = [c for c, s in stats.items() if s.pii_category == cat]
            if not cols:
                continue
            lines.append(f"   {risk_level}:")
            for col in cols:
                s = stats[col]
                lines.append(
                    f"     • {col:<22} {s.detected_count:>2}/{self._n} records "
                    f"({s.detection_pct:>5.1f}%)"
                )
            lines.append("")
        return lines

    # ---- Detected PII ----

    def _section_detected_pii(self, stats: Dict[str, ColumnPIIStats]) -> List[str]:
        lines = [_header("DETECTED PII"), ""]
        pii_cols = {c: s for c, s in stats.items() if s.pii_category != PIICategory.NOT_PII}
        lines.append(
            f"   {'COLUMN':<22} {'DETECTED':<10} {'COVERAGE':<8}  PRESENCE BAR"
        )
        lines.append(f"   {'-'*22} {'-'*10} {'-'*8}  {'-'*22}")
        for col, s in pii_cols.items():
            coverage = f"{s.detection_pct:.1f}%"
            lines.append(
                f"   {col:<22} {s.detected_count:>2}/{self._n:<6}  {coverage:<8}  {s.bar}"
            )
        lines.append("")

        # Highlight complete-identity rows
        email_ct = stats.get("email", ColumnPIIStats("", PIICategory.NOT_PII, self._n, 0)).detected_count
        phone_ct = stats.get("phone", ColumnPIIStats("", PIICategory.NOT_PII, self._n, 0)).detected_count
        dob_ct = stats.get("date_of_birth", ColumnPIIStats("", PIICategory.NOT_PII, self._n, 0)).detected_count
        addr_ct = stats.get("address", ColumnPIIStats("", PIICategory.NOT_PII, self._n, 0)).detected_count
        fn_ct = stats.get("first_name", ColumnPIIStats("", PIICategory.NOT_PII, self._n, 0)).detected_count
        ln_ct = stats.get("last_name", ColumnPIIStats("", PIICategory.NOT_PII, self._n, 0)).detected_count
        full_name_ct = min(fn_ct, ln_ct)

        lines += [
            f"   Rows with full name (first + last)  : {full_name_ct}/{self._n} ({full_name_ct/self._n*100:.1f}%)",
            f"   Rows with email address             : {email_ct}/{self._n} ({email_ct/self._n*100:.1f}%)",
            f"   Rows with phone number              : {phone_ct}/{self._n} ({phone_ct/self._n*100:.1f}%)",
            f"   Rows with valid address             : {addr_ct}/{self._n} ({addr_ct/self._n*100:.1f}%)",
            f"   Rows with date of birth             : {dob_ct}/{self._n} ({dob_ct/self._n*100:.1f}%)",
            "",
            f"   Rows with FULL identity package",
            f"   (name + email + phone + address + DOB) : {min(full_name_ct, email_ct, phone_ct, addr_ct, dob_ct)}/{self._n}",
        ]
        return lines

    # ---- Column classification ----

    def _section_column_classification(self, stats: Dict[str, ColumnPIIStats]) -> List[str]:
        lines = [_header("COLUMN CLASSIFICATION"), ""]
        lines.append(
            f"   {'COLUMN':<22} {'PII CATEGORY':<22} {'GDPR BASIS':<26} {'RISK':<8} RECORDS"
        )
        lines.append(f"   {'-'*22} {'-'*22} {'-'*26} {'-'*8} {'-'*8}")
        for col, schema_field in SCHEMA.items():
            cat = schema_field.pii_category
            s = stats.get(col)
            count_str = f"{s.detected_count}/{self._n}" if s else "N/A"
            lines.append(
                f"   {col:<22} {cat.value:<22} "
                f"{self._GDPR_ARTICLE[cat]:<26} "
                f"{self._RISK_LABEL[cat]:<8} {count_str}"
            )
        return lines

    # ---- Exposure risk ----

    def _section_exposure_risk(self, stats: Dict[str, ColumnPIIStats]) -> List[str]:
        s = stats
        _n = self._n

        def ct(col: str) -> int:
            return s.get(col, ColumnPIIStats("", PIICategory.NOT_PII, _n, 0)).detected_count

        full_id = min(ct("first_name"), ct("last_name"), ct("email"), ct("date_of_birth"), ct("address"))
        lines = [
            _header("EXPOSURE RISK ANALYSIS"),
            "",
            "   SCENARIO: This dataset is exfiltrated by a malicious actor.",
            "",
            f"   ► {ct('email')}/{_n} email addresses → targeted phishing, credential stuffing,",
            "     spam campaigns, account takeover via password-reset flows.",
            "",
            f"   ► {ct('phone')}/{_n} phone numbers → vishing (voice phishing), SIM-swap fraud,",
            "     SMS-based MFA bypass, account takeover.",
            "",
            f"   ► {ct('address')}/{_n} postal addresses → physical mail fraud,",
            "     account-change requests to financial institutions.",
            "",
            f"   ► {min(ct('first_name'), ct('last_name'))}/{_n} full names + "
            f"{ct('date_of_birth')}/{_n} DOBs → KYC bypass at banks,",
            "     fraudulent loan / credit-card applications, tax-return fraud.",
            "",
            f"   ► Income data for {ct('income')}/{_n} records → attacker can prioritise",
            "     high-value targets and tailor social-engineering scripts.",
            "",
            f"   COMBINED IDENTITY-THEFT EXPOSURE: {full_id}/{_n} customers have",
            "   sufficient data for a complete identity-theft attack.",
            "",
            "   SEVERITY: CRITICAL — full PII combo enables financial fraud,",
            "   regulatory fines, and irreversible reputational damage.",
        ]
        return lines

    # ---- Regulatory ----

    def _section_regulatory(self) -> List[str]:
        return [
            _header("REGULATORY OBLIGATIONS"),
            "",
            "   GDPR (EU 2016/679):",
            "     • Lawful basis required for each processing purpose (Art. 6)",
            "     • Data minimisation — only collect what is necessary (Art. 5(1)(c))",
            "     • Breach notification to supervisory authority within 72 h (Art. 33)",
            "     • Subject access requests must be fulfilled within 30 days (Art. 15)",
            "     • Right to erasure on request (Art. 17)",
            "     • Maximum fine: €20 M or 4% of global annual turnover",
            "",
            "   CCPA (California Consumer Privacy Act):",
            "     • Right to know what personal information is collected",
            "     • Right to delete personal information on request",
            "     • Right to opt-out of sale of personal information",
            "",
            "   Financial sector (PCI-DSS / SOX):",
            "     • Income is sensitive financial data — access must be logged",
            "     • Audit trail required for all PII access and modifications",
        ]

    # ---- Mitigation ----

    def _section_mitigation(self) -> List[str]:
        return [
            _header("MITIGATION RECOMMENDATIONS"),
            "",
            "   IMMEDIATE (before any data sharing or analytics hand-off):",
            "     1. Mask all direct identifiers: names, email, phone, address",
            "     2. Generalise quasi-identifiers: DOB → birth year; income → band",
            "     3. Encrypt at rest (AES-256) and in transit (TLS 1.3+)",
            "",
            "   SHORT-TERM (within 30 days):",
            "     4. Implement RBAC — analytics should receive masked dataset only",
            "     5. Apply k-anonymity (k≥5) before any aggregated exports",
            "     6. Audit all downstream consumers of this dataset",
            "     7. Add automated PII scanning to the ingestion pipeline",
            "",
            "   LONG-TERM (data governance programme):",
            "     8. Define and enforce data retention policies",
            "     9. Implement data lineage and access logging",
            "    10. Privacy Impact Assessment (PIA) before new data collection",
            "    11. Employee training on GDPR obligations and data handling",
        ]


def _header(title: str) -> str:
    return f"\n{_SEP}\n{title}\n{_SEP}"
