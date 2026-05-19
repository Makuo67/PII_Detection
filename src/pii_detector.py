from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List

import pandas as pd

from .config import SCHEMA, PIICategory


# ---------------------------------------------------------------------------
# Regex patterns for detecting PII-like content in free-text fields
# ---------------------------------------------------------------------------

_PII_PATTERNS = {
    "EMAIL_IN_TEXT":     re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"),
    "PHONE_IN_TEXT":     re.compile(r"\b(\(?\d{3}\)?[\s.\-]?\d{3}[\s.\-]?\d{4})\b"),
    "SSN_LIKE":          re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    "CREDIT_CARD_LIKE":  re.compile(r"\b(?:\d[ -]?){13,16}\b"),
    "DATE_IN_TEXT":      re.compile(r"\b\d{4}[-/]\d{2}[-/]\d{2}\b"),
    "US_ZIP":            re.compile(r"\b\d{5}(?:-\d{4})?\b"),
}


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------

@dataclass
class PIIColumnInfo:
    column: str
    pii_category: PIICategory
    description: str
    handling_recommendation: str


@dataclass
class PIIPatternHit:
    column: str
    pattern_name: str
    sample_rows: List[int]   # customer_id values
    sample_values: List[str]


@dataclass
class PIIReport:
    column_inventory: List[PIIColumnInfo]
    pattern_hits: List[PIIPatternHit]


# ---------------------------------------------------------------------------
# PIIDetector
# ---------------------------------------------------------------------------

class PIIDetector:
    """
    Identifies PII in two ways:

    1. Schema-level classification — every column is categorised by its
       inherent PII risk based on the declared schema.

    2. Content-level scanning — free-text columns are scanned for PII
       patterns that should not appear (e.g. an SSN embedded in an address).
    """

    _HANDLING: Dict[PIICategory, str] = {
        PIICategory.DIRECT_IDENTIFIER: (
            "Mask / pseudonymise before non-production use. "
            "Encrypt at rest and in transit. Restrict access via RBAC."
        ),
        PIICategory.QUASI_IDENTIFIER: (
            "Apply k-anonymity (k≥5) before analytical exports. "
            "Avoid publishing combinations that re-identify individuals."
        ),
        PIICategory.SENSITIVE: (
            "Restrict to authorised personnel. "
            "Redact or generalise in aggregated reports."
        ),
        PIICategory.NOT_PII: "No special handling required.",
    }

    _DESCRIPTIONS: Dict[str, str] = {
        "customer_id":    "Quasi-identifier — uniquely links records across tables.",
        "first_name":     "Direct identifier — personal name.",
        "last_name":      "Direct identifier — personal name.",
        "email":          "Direct identifier — unique contact address.",
        "phone":          "Direct identifier — unique contact number.",
        "date_of_birth":  "Quasi-identifier — used for age verification and re-identification.",
        "address":        "Direct identifier — precise physical location.",
        "income":         "Sensitive financial attribute.",
        "account_status": "Operational flag — not PII.",
        "created_date":   "System timestamp — not PII.",
    }

    def __init__(self, df: pd.DataFrame) -> None:
        self._df = df

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def detect(self) -> PIIReport:
        return PIIReport(
            column_inventory=self._build_inventory(),
            pattern_hits=self._scan_for_patterns(),
        )

    # ------------------------------------------------------------------
    # 1. Schema-based inventory
    # ------------------------------------------------------------------

    def _build_inventory(self) -> List[PIIColumnInfo]:
        inventory = []
        for col, schema_field in SCHEMA.items():
            cat = schema_field.pii_category
            inventory.append(PIIColumnInfo(
                column=col,
                pii_category=cat,
                description=self._DESCRIPTIONS.get(col, ""),
                handling_recommendation=self._HANDLING[cat],
            ))
        return inventory

    # ------------------------------------------------------------------
    # 2. Content-level pattern scan
    # ------------------------------------------------------------------

    def _scan_for_patterns(self) -> List[PIIPatternHit]:
        """
        Scan STRING columns whose schema category is NOT_PII for PII-like
        patterns (e.g. an SSN accidentally stored in a notes field).
        Also scan all columns for unexpected patterns.
        """
        hits: List[PIIPatternHit] = []

        for col in self._df.columns:
            schema_field = SCHEMA.get(col)
            if schema_field and schema_field.expected_type not in ("STRING", "DATE"):
                continue

            series = self._df[col].astype(str).str.strip()

            for pattern_name, regex in _PII_PATTERNS.items():
                matched_rows = []
                matched_vals = []
                for idx, val in enumerate(series):
                    if regex.search(val):
                        cid = self._df.iloc[idx].get("customer_id", idx)
                        matched_rows.append(cid)
                        matched_vals.append(val[:60])  # truncate long values

                if not matched_rows:
                    continue

                # Suppress obvious true-positives in their designated columns
                # (e.g. EMAIL_IN_TEXT in "email" column is expected)
                if self._is_expected(col, pattern_name):
                    continue

                hits.append(PIIPatternHit(
                    column=col,
                    pattern_name=pattern_name,
                    sample_rows=matched_rows[:5],
                    sample_values=matched_vals[:5],
                ))

        return hits

    @staticmethod
    def _is_expected(col: str, pattern_name: str) -> bool:
        """Return True when the pattern hit is the expected content for that column."""
        expected_map = {
            "email":         {"EMAIL_IN_TEXT"},
            "phone":         {"PHONE_IN_TEXT"},
            "address":       {"PHONE_IN_TEXT", "US_ZIP"},
            "date_of_birth": {"DATE_IN_TEXT"},
            "created_date":  {"DATE_IN_TEXT"},
        }
        return pattern_name in expected_map.get(col, set())
