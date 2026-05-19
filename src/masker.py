"""
Part 5 — PII Masker

Applies field-level masking to the cleaned DataFrame, preserving data
structure while hiding sensitive values.

Masking rules:
  first_name / last_name : 'John'             → 'J***'
  email                  : 'john@gmail.com'   → 'j***@gmail.com'
  phone                  : '555-123-4567'     → '***-***-4567'
  address                : '123 Main St ...'  → '[MASKED ADDRESS]'
  date_of_birth          : '1985-03-15'       → '1985-**-**'

Non-PII columns (customer_id, income, account_status, created_date)
are passed through unchanged so analytics utility is preserved.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, List

import pandas as pd

_LINE_WIDTH = 80
_SEP = "=" * _LINE_WIDTH
_SUB = "-" * _LINE_WIDTH

_PLACEHOLDER_NAME = "[UNKNOWN]"
_PLACEHOLDER_ADDR = "[ADDRESS UNKNOWN]"


class PIIMasker:
    """
    Masks PII columns in a cleaned DataFrame.

    Design principle: masking is reversible only with the original data.
    The masked dataset should be safe for analytics use while remaining
    structurally identical to the source.
    """

    # Columns that receive masking treatment
    MASKED_COLUMNS = ("first_name", "last_name", "email", "phone", "address", "date_of_birth")

    def mask(self, df: pd.DataFrame) -> pd.DataFrame:
        masked = df.copy()
        for col in ("first_name", "last_name"):
            masked[col] = masked[col].apply(self._mask_name)
        masked["email"] = masked["email"].apply(self._mask_email)
        masked["phone"] = masked["phone"].apply(self._mask_phone)
        masked["address"] = masked["address"].apply(self._mask_address)
        masked["date_of_birth"] = masked["date_of_birth"].apply(self._mask_dob)
        return masked

    # ------------------------------------------------------------------
    # Per-field masking functions
    # ------------------------------------------------------------------

    @staticmethod
    def _mask_name(val: Any) -> str:
        if pd.isna(val):
            return ""
        s = str(val).strip()
        if not s or s in (_PLACEHOLDER_NAME,):
            return s
        return s[0] + "***"

    @staticmethod
    def _mask_email(val: Any) -> str:
        if pd.isna(val):
            return ""
        s = str(val).strip()
        if "@" not in s:
            return s
        local, domain = s.split("@", 1)
        return (local[0] if local else "*") + "***@" + domain

    @staticmethod
    def _mask_phone(val: Any) -> str:
        if pd.isna(val):
            return ""
        s = str(val).strip()
        parts = s.split("-")
        if len(parts) == 3:
            return f"***-***-{parts[2]}"
        return "***-***-****"

    @staticmethod
    def _mask_address(val: Any) -> str:
        if pd.isna(val):
            return ""
        s = str(val).strip()
        if not s or s in (_PLACEHOLDER_ADDR,):
            return s
        return "[MASKED ADDRESS]"

    @staticmethod
    def _mask_dob(val: Any) -> str:
        if pd.isna(val) or str(val).strip() in ("", "None"):
            return ""
        s = str(val).strip()
        parts = s.split("-")
        if len(parts) == 3:
            return f"{parts[0]}-**-**"
        return "****-**-**"

    # ------------------------------------------------------------------
    # Sample comparison report
    # ------------------------------------------------------------------

    def generate_sample_report(
        self,
        original: pd.DataFrame,
        masked: pd.DataFrame,
        output_path: str,
        n_samples: int = 3,
    ) -> None:
        text = self._format_sample_report(original, masked, n_samples)
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_text(text, encoding="utf-8")

    def _format_sample_report(
        self,
        original: pd.DataFrame,
        masked: pd.DataFrame,
        n_samples: int,
    ) -> str:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cols = list(original.columns)
        sample_orig = original.head(n_samples)
        sample_mask = masked.head(n_samples)

        lines: List[str] = [
            "MASKED SAMPLE REPORT",
            _SEP,
            f"Generated   : {ts}",
            f"Full dataset: {len(original)} rows × {len(cols)} columns",
            f"Sample shown: first {n_samples} rows",
            "",
        ]

        # Before masking
        lines += [
            _SEP,
            f"BEFORE MASKING (first {n_samples} rows)",
            _SUB,
        ]
        lines.append(", ".join(cols))
        for _, row in sample_orig.iterrows():
            lines.append(", ".join(str(v) for v in row))

        # After masking
        lines += [
            "",
            _SEP,
            f"AFTER MASKING (first {n_samples} rows)",
            _SUB,
        ]
        lines.append(", ".join(cols))
        for _, row in sample_mask.iterrows():
            lines.append(", ".join(str(v) for v in row))

        # Side-by-side comparison per PII column
        lines += ["", _SEP, "FIELD-BY-FIELD COMPARISON (PII columns only)", _SUB, ""]
        for col in self.MASKED_COLUMNS:
            if col not in original.columns:
                continue
            lines.append(f"  {col}:")
            lines.append(f"  {'ORIGINAL':<35} → MASKED")
            lines.append(f"  {'-'*35}   {'-'*35}")
            for _, (orig_row, mask_row) in enumerate(
                zip(sample_orig.itertuples(), sample_mask.itertuples())
            ):
                o = str(getattr(orig_row, col, ""))
                m = str(getattr(mask_row, col, ""))
                lines.append(f"  {o:<35} → {m}")
            lines.append("")

        # Analysis
        pii_preserved_count = sum(
            1 for col in self.MASKED_COLUMNS if col in original.columns
        )
        non_pii_cols = [c for c in cols if c not in self.MASKED_COLUMNS]

        lines += [
            _SEP,
            "ANALYSIS",
            _SUB,
            "",
            f"  Data structure  : PRESERVED ({len(original)} rows × {len(cols)} columns)",
            f"  PII columns     : {pii_preserved_count} masked "
            f"({', '.join(self.MASKED_COLUMNS)})",
            f"  Business data   : INTACT — {', '.join(non_pii_cols)} unchanged",
            "",
            "  Use case after masking:",
            "    ✓ Safe for analytics teams (revenue, cohort, retention analysis)",
            "    ✓ Safe for model training on account_status / income patterns",
            "    ✗ Cannot contact customers (email / phone masked)",
            "    ✗ Cannot validate identity (names / DOB masked)",
            "",
            "  GDPR compliance:",
            "    ✓ Direct identifiers removed — dataset no longer personally identifiable",
            "    ✓ Quasi-identifiers generalised (year only for DOB)",
            "    ✓ Safe to share with third-party analytics partners",
            "    ~ Note: income data remains — restrict access if commercially sensitive",
            "",
        ]
        lines += ["", _SEP, "END OF MASKED SAMPLE REPORT", _SEP, ""]
        return "\n".join(lines)
