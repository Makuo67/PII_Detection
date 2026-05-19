"""
Part 4 — Data Remediator

Applies cleaning transformations in a fixed, documented order and
emits a structured audit log for every change made.

Order of operations (each step consumes the output of the previous):
  1. Column-shift repair     — fix rows where a missing field shifted values right
  2. Date normalisation      — all dates → YYYY-MM-DD; unparseable → None
  3. Phone normalisation     — all phones → NNN-NNN-NNNN
  4. Text-case normalisation — emails → lowercase; names → Title Case
  5. Missing-value fills     — documented strategy per column
  6. Type coercions          — income / customer_id → numeric
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from .config import detect_row_field_counts
from .profiler import DATE_FORMATS

_LINE_WIDTH = 80
_SEP = "=" * _LINE_WIDTH
_SUB = "-" * _LINE_WIDTH


@dataclass
class LogEntry:
    action: str
    customer_id: Any
    column: str
    old_value: Any
    new_value: Any
    reason: str


class DataRemediator:
    """
    Transforms raw customer DataFrame into a clean, type-consistent DataFrame.

    All transformations are non-destructive: the original DataFrame is never
    modified; each step returns a new copy.
    """

    # Placeholder constants — centralised so they can be checked downstream
    FILL_NAME = "[UNKNOWN]"
    FILL_ADDRESS = "[ADDRESS UNKNOWN]"
    FILL_INCOME = 0.0
    FILL_STATUS = "unknown"

    def __init__(self, df: pd.DataFrame, raw_path: str) -> None:
        self._raw = df.copy()
        self._raw_path = raw_path
        self._log: List[LogEntry] = []

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def remediate(self) -> pd.DataFrame:
        df = self._raw.copy()
        df = self._repair_column_shift(df)
        df = self._normalise_dates(df)
        df = self._normalise_phones(df)
        df = self._normalise_text_case(df)
        df = self._fill_missing(df)
        df = self._coerce_types(df)
        return df

    def generate_log(self, output_path: str, cleaned_df: pd.DataFrame) -> None:
        text = self._format_log(cleaned_df)
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_text(text, encoding="utf-8")

    # ------------------------------------------------------------------
    # Step 1 — Column-shift repair
    # ------------------------------------------------------------------

    def _repair_column_shift(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Detect rows whose field count is one less than expected.
        If the 'address' column holds a purely-numeric value in such a row,
        the address was omitted and subsequent values are shifted right by one.
        Corrects by sliding address,income,account_status,created_date one
        position to the left and setting address = None.
        """
        mismatches = detect_row_field_counts(self._raw_path)
        fixed = df.copy()

        for row_num, field_count in mismatches.items():
            df_idx = row_num - 1
            row = fixed.iloc[df_idx]
            cid = row.get("customer_id", f"row{row_num}")

            if field_count != len(df.columns) - 1:
                continue  # only handle single-field gaps

            addr_val = str(row.get("address", "")).strip()
            if not re.match(r"^\d+(\.\d+)?$", addr_val):
                continue  # address looks like a real address; not a shift

            # Snapshot as plain Python scalars BEFORE modifying the DataFrame.
            # row is a CoW view of fixed; any .at assignment would corrupt it.
            snap_address = row["address"]
            snap_income = row["income"]
            snap_account_status = row["account_status"]

            # Slide values left
            fixed.at[df_idx, "address"] = None
            fixed.at[df_idx, "income"] = snap_address
            fixed.at[df_idx, "account_status"] = snap_income
            fixed.at[df_idx, "created_date"] = snap_account_status

            self._log.append(LogEntry(
                action="COLUMN_SHIFT_REPAIR",
                customer_id=cid,
                column="address,income,account_status,created_date",
                old_value=(
                    f"address={snap_address!r}, income={snap_income!r}, "
                    f"account_status={snap_account_status!r}, "
                    f"created_date=NaN (was missing)"
                ),
                new_value=(
                    f"address=None, income={snap_address!r}, "
                    f"account_status={snap_income!r}, "
                    f"created_date={snap_account_status!r}"
                ),
                reason=(
                    "Row had one fewer field than expected. "
                    f"Numeric value {addr_val!r} in address column confirms "
                    "address was omitted, shifting all subsequent values right."
                ),
            ))
        return fixed

    # ------------------------------------------------------------------
    # Step 2 — Date normalisation
    # ------------------------------------------------------------------

    def _normalise_dates(self, df: pd.DataFrame) -> pd.DataFrame:
        result = df.copy()
        for col in ("date_of_birth", "created_date"):
            for df_idx in range(len(result)):
                val = result.at[df_idx, col]
                val_str = str(val).strip() if pd.notna(val) else ""
                if not val_str:
                    continue

                normalised = _parse_to_iso(val_str)
                if normalised == val_str:
                    continue

                cid = result.at[df_idx, "customer_id"]
                result.at[df_idx, col] = normalised
                self._log.append(LogEntry(
                    action="DATE_NORMALISATION",
                    customer_id=cid,
                    column=col,
                    old_value=val_str,
                    new_value=normalised,
                    reason=(
                        f"Converted {val_str!r} to ISO 8601 format."
                        if normalised
                        else f"Value {val_str!r} is unparseable — set to None for manual review."
                    ),
                ))
        return result

    # ------------------------------------------------------------------
    # Step 3 — Phone normalisation
    # ------------------------------------------------------------------

    def _normalise_phones(self, df: pd.DataFrame) -> pd.DataFrame:
        result = df.copy()
        canonical_re = re.compile(r"^\d{3}-\d{3}-\d{4}$")
        for df_idx in range(len(result)):
            val = result.at[df_idx, "phone"]
            val_str = str(val).strip() if pd.notna(val) else ""
            if not val_str or canonical_re.match(val_str):
                continue

            normalised = _digits_to_canonical(val_str)
            if normalised and normalised != val_str:
                cid = result.at[df_idx, "customer_id"]
                result.at[df_idx, "phone"] = normalised
                self._log.append(LogEntry(
                    action="PHONE_NORMALISATION",
                    customer_id=cid,
                    column="phone",
                    old_value=val_str,
                    new_value=normalised,
                    reason="Converted to canonical NNN-NNN-NNNN format.",
                ))
        return result

    # ------------------------------------------------------------------
    # Step 4 — Text-case normalisation
    # ------------------------------------------------------------------

    def _normalise_text_case(self, df: pd.DataFrame) -> pd.DataFrame:
        result = df.copy()

        # Names → Title Case
        for col in ("first_name", "last_name"):
            for df_idx in range(len(result)):
                val = result.at[df_idx, col]
                val_str = str(val).strip() if pd.notna(val) else ""
                if not val_str:
                    continue
                titled = val_str.title()
                if titled != val_str:
                    cid = result.at[df_idx, "customer_id"]
                    result.at[df_idx, col] = titled
                    self._log.append(LogEntry(
                        action="NAME_TITLE_CASE",
                        customer_id=cid,
                        column=col,
                        old_value=val_str,
                        new_value=titled,
                        reason="Applied Title Case for consistent name formatting.",
                    ))

        # Email → lowercase
        for df_idx in range(len(result)):
            val = result.at[df_idx, "email"]
            val_str = str(val).strip() if pd.notna(val) else ""
            if not val_str:
                continue
            lowered = val_str.lower()
            if lowered != val_str:
                cid = result.at[df_idx, "customer_id"]
                result.at[df_idx, "email"] = lowered
                self._log.append(LogEntry(
                    action="EMAIL_LOWERCASE",
                    customer_id=cid,
                    column="email",
                    old_value=val_str,
                    new_value=lowered,
                    reason="Lowercase normalisation for consistent email lookup.",
                ))
        return result

    # ------------------------------------------------------------------
    # Step 5 — Missing-value fills
    # ------------------------------------------------------------------

    def _fill_missing(self, df: pd.DataFrame) -> pd.DataFrame:
        result = df.copy()
        fills: Dict[str, Any] = {
            "first_name":     self.FILL_NAME,
            "last_name":      self.FILL_NAME,
            "address":        self.FILL_ADDRESS,
            "income":         str(self.FILL_INCOME),
            "account_status": self.FILL_STATUS,
        }
        for col, fill_val in fills.items():
            null_mask = result[col].isna() | (
                result[col].astype(str).str.strip() == ""
            )
            for df_idx in result[null_mask].index:
                cid = result.at[df_idx, "customer_id"]
                result.at[df_idx, col] = fill_val
                self._log.append(LogEntry(
                    action="MISSING_FILL",
                    customer_id=cid,
                    column=col,
                    old_value="NULL/EMPTY",
                    new_value=fill_val,
                    reason=_fill_reason(col),
                ))
        return result

    # ------------------------------------------------------------------
    # Step 6 — Type coercions
    # ------------------------------------------------------------------

    def _coerce_types(self, df: pd.DataFrame) -> pd.DataFrame:
        result = df.copy()
        result["income"] = pd.to_numeric(result["income"], errors="coerce").fillna(0.0)
        result["customer_id"] = pd.to_numeric(result["customer_id"], errors="coerce")
        return result

    # ------------------------------------------------------------------
    # Cleaning log formatter
    # ------------------------------------------------------------------

    def _format_log(self, cleaned_df: pd.DataFrame) -> str:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        lines: List[str] = [
            "DATA CLEANING LOG",
            _SEP,
            f"Generated : {ts}",
            f"Input     : {self._raw_path}",
            f"Records   : {len(self._raw)} (in) → {len(cleaned_df)} (out)",
            "",
        ]
        lines += self._log_strategy_section()
        lines += self._log_actions_section()
        lines += self._log_summary_section(cleaned_df)
        lines += ["", _SEP, "END OF CLEANING LOG", _SEP, ""]
        return "\n".join(lines)

    def _log_strategy_section(self) -> List[str]:
        return [
            _SEP,
            "CLEANING STRATEGY DECISIONS",
            _SEP,
            "",
            "   Column shift (row with fewer fields than expected):",
            "     Action   : REPAIR — slide shifted values back to correct columns.",
            "     Rationale: Deleting the row discards 9 valid data points.",
            "     Risk     : Heuristic detection (numeric in address field) may",
            "                misfire if a legitimate address is purely numeric.",
            "",
            "   Invalid / unparseable dates:",
            "     Action   : SET NULL — replace with None, flag for manual review.",
            "     Rationale: A sentinel date (e.g. 1900-01-01) would silently",
            "                corrupt age calculations and temporal analytics.",
            "",
            "   Missing name fields (first_name / last_name):",
            f"     Action   : FILL with '{self.FILL_NAME}'.",
            "     Rationale: Row is retained; other fields (email, phone) are valid.",
            "                Downstream joins on name will fail gracefully.",
            "",
            "   Missing address:",
            f"     Action   : FILL with '{self.FILL_ADDRESS}'.",
            "     Rationale: Record has valid contact data; address can be obtained",
            "                via customer outreach.",
            "",
            "   Missing income:",
            f"     Action   : FILL with {self.FILL_INCOME} (treated as unreported).",
            "     Rationale: Zero is the conservative floor; avoids NaN propagation",
            "                in aggregations while clearly flagging missing data.",
            "",
            "   Missing account_status:",
            f"     Action   : FILL with '{self.FILL_STATUS}' — requires manual review.",
            "     Rationale: Cannot infer correct status from available data.",
            "     Caveat   : 'unknown' is outside the allowed set and will still",
            "                be flagged by the validator — intentional by design.",
            "",
        ]

    def _log_actions_section(self) -> List[str]:
        lines: List[str] = [_SEP, "ACTIONS TAKEN", _SEP]

        action_order = [
            ("COLUMN_SHIFT_REPAIR", "1. Column-Shift Repair"),
            ("DATE_NORMALISATION",  "2. Date Normalisation"),
            ("PHONE_NORMALISATION", "3. Phone Normalisation"),
            ("NAME_TITLE_CASE",     "4. Name Title-Case Normalisation"),
            ("EMAIL_LOWERCASE",     "5. Email Lowercase Normalisation"),
            ("MISSING_FILL",        "6. Missing-Value Fills"),
        ]

        total = 0
        for action_key, label in action_order:
            entries = [e for e in self._log if e.action == action_key]
            if not entries:
                continue
            total += len(entries)
            lines.append(f"\n{label}  ({len(entries)} transformation(s))")
            lines.append(_SUB)
            for e in entries:
                lines.append(f"   customer_id={e.customer_id} | column={e.column}")
                lines.append(f"   Before : {e.old_value!r}")
                lines.append(f"   After  : {e.new_value!r}")
                lines.append(f"   Reason : {e.reason}")
                lines.append("")

        if total == 0:
            lines.append("\n   No transformations were necessary.")
        return lines

    def _log_summary_section(self, cleaned_df: pd.DataFrame) -> List[str]:
        affected = len({str(e.customer_id) for e in self._log})
        return [
            _SEP,
            "SUMMARY",
            _SEP,
            "",
            f"   Total transformations  : {len(self._log)}",
            f"   Rows affected          : {affected} / {len(self._raw)}",
            f"   Output shape           : {len(cleaned_df)} rows × {len(cleaned_df.columns)} cols",
            "",
        ]


# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------

def _parse_to_iso(s: str) -> Optional[str]:
    for fmt, _ in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return None  # unparseable


def _digits_to_canonical(phone: str) -> Optional[str]:
    digits = re.sub(r"\D", "", phone)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) == 10:
        return f"{digits[:3]}-{digits[3:6]}-{digits[6:]}"
    return None


def _fill_reason(col: str) -> str:
    reasons = {
        "first_name":     "Record retained; name filled as placeholder for downstream identity.",
        "last_name":      "Record retained; name filled as placeholder for downstream identity.",
        "address":        "Record retained; address can be corrected via customer outreach.",
        "income":         "Null income treated as 0 (unreported); conservative floor value.",
        "account_status": "Status unknown; filled with 'unknown' for manual classification.",
    }
    return reasons.get(col, "Null value replaced with placeholder.")
