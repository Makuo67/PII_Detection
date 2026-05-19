from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, List, Tuple

import pandas as pd

from .config import (
    SCHEMA,
    IssueCategory,
    QualityIssue,
    Severity,
)
from .profiler import DATE_FORMATS, PHONE_PATTERNS

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
NAME_RE = re.compile(r"^[A-Za-z\-' ]+$")

MIN_CUSTOMER_AGE_YEARS = 18
MAX_CUSTOMER_AGE_YEARS = 120


# ---------------------------------------------------------------------------
# ColumnValidator
# ---------------------------------------------------------------------------

class ColumnValidator:
    """
    Runs declarative + domain-specific validation rules against a DataFrame.

    Each public validate_* method returns a list of QualityIssue.
    run_all() aggregates every check and deduplicates.
    """

    def __init__(self, df: pd.DataFrame) -> None:
        self._df = df
        self._n = len(df)
        self._ids = self._df["customer_id"].tolist()

    # ------------------------------------------------------------------
    # Public aggregate
    # ------------------------------------------------------------------

    def run_all(self) -> List[QualityIssue]:
        issues: List[QualityIssue] = []
        issues += self.validate_missing_required()
        issues += self.validate_customer_id()
        issues += self.validate_names()
        issues += self.validate_email()
        issues += self.validate_phone()
        issues += self.validate_dates()
        issues += self.validate_income()
        issues += self.validate_account_status()
        issues += self.validate_address()
        return issues

    # ------------------------------------------------------------------
    # 1. Missing required fields
    # ------------------------------------------------------------------

    def validate_missing_required(self) -> List[QualityIssue]:
        issues: List[QualityIssue] = []
        for col, schema_field in SCHEMA.items():
            if schema_field.nullable or col not in self._df.columns:
                continue
            mask = self._df[col].isna() | (self._df[col].astype(str).str.strip() == "")
            bad_rows = self._df[mask]
            if bad_rows.empty:
                continue
            row_ids = self._safe_ids(bad_rows)
            issues.append(QualityIssue(
                column=col,
                category=IssueCategory.MISSING_VALUE,
                severity=Severity.CRITICAL,
                description=f"Required field '{col}' is NULL or empty.",
                affected_row_ids=row_ids,
                examples=[None] * len(row_ids),
                impact=(
                    f"{len(row_ids)} record(s) ({self._pct(len(row_ids))}) "
                    f"missing '{col}' — blocks identity resolution and downstream joins."
                ),
            ))
        return issues

    # ------------------------------------------------------------------
    # 2. customer_id
    # ------------------------------------------------------------------

    def validate_customer_id(self) -> List[QualityIssue]:
        issues: List[QualityIssue] = []
        series = self._df["customer_id"]

        # Not a positive integer
        numeric = pd.to_numeric(series, errors="coerce")
        bad_mask = numeric.isna() | (numeric < 1) | (numeric % 1 != 0)
        bad_rows = self._df[bad_mask]
        if not bad_rows.empty:
            ids = self._safe_ids(bad_rows)
            issues.append(QualityIssue(
                column="customer_id",
                category=IssueCategory.INVALID_VALUE,
                severity=Severity.CRITICAL,
                description="customer_id must be a positive integer.",
                affected_row_ids=ids,
                examples=bad_rows["customer_id"].tolist(),
                impact=f"{len(ids)} record(s) have invalid primary keys.",
            ))

        # Duplicate IDs
        dupes = series[series.duplicated(keep=False) & series.notna()]
        if not dupes.empty:
            dup_ids = dupes.tolist()
            issues.append(QualityIssue(
                column="customer_id",
                category=IssueCategory.UNIQUENESS_VIOLATION,
                severity=Severity.CRITICAL,
                description="Duplicate customer_id values detected.",
                affected_row_ids=dup_ids,
                examples=dup_ids,
                impact=(
                    f"{len(dup_ids)} row(s) share a customer_id — "
                    "violates PK constraint and will break aggregations."
                ),
            ))
        return issues

    # ------------------------------------------------------------------
    # 3. Names
    # ------------------------------------------------------------------

    def validate_names(self) -> List[QualityIssue]:
        issues: List[QualityIssue] = []
        for col in ("first_name", "last_name"):
            schema = SCHEMA[col]
            series = self._df[col]
            non_null = self._df[series.notna() & (series.astype(str).str.strip() != "")]

            # Length constraints
            too_short = non_null[non_null[col].astype(str).str.strip().str.len() < schema.min_length]
            too_long = non_null[non_null[col].astype(str).str.strip().str.len() > schema.max_length]
            for bad_rows, label, constraint in [
                (too_short, "too short", f"< {schema.min_length} chars"),
                (too_long, "too long", f"> {schema.max_length} chars"),
            ]:
                if not bad_rows.empty:
                    ids = self._safe_ids(bad_rows)
                    issues.append(QualityIssue(
                        column=col,
                        category=IssueCategory.INVALID_VALUE,
                        severity=Severity.HIGH,
                        description=f"'{col}' value {label} ({constraint}).",
                        affected_row_ids=ids,
                        examples=bad_rows[col].tolist(),
                        impact=f"{len(ids)} record(s) have {label} {col}.",
                    ))

            # Non-alphabetic characters (allow hyphens, apostrophes, spaces)
            bad_chars = non_null[
                ~non_null[col].astype(str).str.strip().apply(
                    lambda v: bool(NAME_RE.match(v))
                )
            ]
            if not bad_chars.empty:
                ids = self._safe_ids(bad_chars)
                issues.append(QualityIssue(
                    column=col,
                    category=IssueCategory.INVALID_VALUE,
                    severity=Severity.MEDIUM,
                    description=f"'{col}' contains non-alphabetic characters.",
                    affected_row_ids=ids,
                    examples=bad_chars[col].tolist(),
                    impact=f"{len(ids)} record(s) have suspicious characters in {col}.",
                ))

        return issues

    # ------------------------------------------------------------------
    # 4. Email
    # ------------------------------------------------------------------

    def validate_email(self) -> List[QualityIssue]:
        issues: List[QualityIssue] = []
        series = self._df["email"]
        non_null = self._df[series.notna() & (series.astype(str).str.strip() != "")]

        # Invalid format
        bad_format = non_null[
            ~non_null["email"].astype(str).str.strip().apply(
                lambda v: bool(EMAIL_RE.match(v))
            )
        ]
        if not bad_format.empty:
            ids = self._safe_ids(bad_format)
            issues.append(QualityIssue(
                column="email",
                category=IssueCategory.INVALID_FORMAT,
                severity=Severity.HIGH,
                description="Email does not match standard RFC-5322 format.",
                affected_row_ids=ids,
                examples=bad_format["email"].tolist(),
                impact=f"{len(ids)} record(s) have unparseable email addresses.",
            ))

        # Non-lowercase (normalisation issue, not a hard error)
        not_lower = non_null[
            non_null["email"].astype(str) != non_null["email"].astype(str).str.lower()
        ]
        if not not_lower.empty:
            ids = self._safe_ids(not_lower)
            issues.append(QualityIssue(
                column="email",
                category=IssueCategory.INVALID_FORMAT,
                severity=Severity.MEDIUM,
                description="Email address contains uppercase characters (should be lowercase).",
                affected_row_ids=ids,
                examples=not_lower["email"].tolist(),
                impact=(
                    f"{len(ids)} record(s) have mixed-case emails — "
                    "case-sensitive lookups will fail."
                ),
            ))
        return issues

    # ------------------------------------------------------------------
    # 5. Phone
    # ------------------------------------------------------------------

    def validate_phone(self) -> List[QualityIssue]:
        issues: List[QualityIssue] = []
        series = self._df["phone"]
        non_null = self._df[series.notna() & (series.astype(str).str.strip() != "")]

        canonical_pattern = PHONE_PATTERNS[0][0]  # NNN-NNN-NNNN
        non_canonical_rows = non_null[
            ~non_null["phone"].astype(str).str.strip().apply(
                lambda v: bool(re.match(canonical_pattern, v))
            )
        ]

        if not non_canonical_rows.empty:
            ids = self._safe_ids(non_canonical_rows)
            issues.append(QualityIssue(
                column="phone",
                category=IssueCategory.INVALID_FORMAT,
                severity=Severity.MEDIUM,
                description=(
                    "Phone number is not in canonical format NNN-NNN-NNNN. "
                    "Multiple formats detected: (NNN) NNN-NNNN, NNN.NNN.NNNN, NNNNNNNNNN."
                ),
                affected_row_ids=ids,
                examples=non_canonical_rows["phone"].tolist(),
                impact=(
                    f"{len(ids)} record(s) have non-standard phone formats — "
                    "normalisation required before lookup or de-duplication."
                ),
            ))

        # Completely unparseable phones
        unrecognised = non_null[
            ~non_null["phone"].astype(str).str.strip().apply(
                lambda v: any(re.match(p, v) for p, _ in PHONE_PATTERNS)
            )
        ]
        if not unrecognised.empty:
            ids = self._safe_ids(unrecognised)
            issues.append(QualityIssue(
                column="phone",
                category=IssueCategory.INVALID_VALUE,
                severity=Severity.HIGH,
                description="Phone number does not match any recognised format.",
                affected_row_ids=ids,
                examples=unrecognised["phone"].tolist(),
                impact=f"{len(ids)} record(s) have unrecognisable phone numbers.",
            ))
        return issues

    # ------------------------------------------------------------------
    # 6. Dates (date_of_birth & created_date)
    # ------------------------------------------------------------------

    def validate_dates(self) -> List[QualityIssue]:
        issues: List[QualityIssue] = []
        for col in ("date_of_birth", "created_date"):
            series = self._df[col]
            non_null = self._df[series.notna() & (series.astype(str).str.strip() != "")]

            # Completely unparseable
            unparseable = non_null[
                ~non_null[col].astype(str).str.strip().apply(self._is_any_date)
            ]
            if not unparseable.empty:
                ids = self._safe_ids(unparseable)
                issues.append(QualityIssue(
                    column=col,
                    category=IssueCategory.INVALID_VALUE,
                    severity=Severity.CRITICAL,
                    description=f"'{col}' contains values that cannot be parsed as any date.",
                    affected_row_ids=ids,
                    examples=unparseable[col].tolist(),
                    impact=(
                        f"{len(ids)} record(s) have corrupt date values in '{col}' — "
                        "blocks temporal filtering and age calculation."
                    ),
                ))

            # Non-canonical format (parseable but not YYYY-MM-DD)
            canonical_fmt = "%Y-%m-%d"
            parseable_non_canonical = non_null[
                non_null[col].astype(str).str.strip().apply(
                    lambda v: self._is_any_date(v)
                    and not self._matches_format(v, canonical_fmt)
                )
            ]
            if not parseable_non_canonical.empty:
                ids = self._safe_ids(parseable_non_canonical)
                issues.append(QualityIssue(
                    column=col,
                    category=IssueCategory.INVALID_FORMAT,
                    severity=Severity.HIGH,
                    description=(
                        f"'{col}' uses a non-canonical date format. "
                        f"Expected: YYYY-MM-DD."
                    ),
                    affected_row_ids=ids,
                    examples=parseable_non_canonical[col].tolist(),
                    impact=(
                        f"{len(ids)} record(s) in '{col}' will cause parse errors "
                        "if strptime('%Y-%m-%d', ...) is applied directly."
                    ),
                ))

            # Business rule: date_of_birth age range
            if col == "date_of_birth":
                issues += self._validate_age(non_null)

        return issues

    def _validate_age(self, df_non_null: pd.DataFrame) -> List[QualityIssue]:
        issues: List[QualityIssue] = []
        today = date.today()
        too_young, too_old = [], []

        for _, row in df_non_null.iterrows():
            dob = self._parse_any_date(str(row["date_of_birth"]).strip())
            if dob is None:
                continue
            age = (today - dob).days / 365.25
            cid = row.get("customer_id")
            if age < MIN_CUSTOMER_AGE_YEARS:
                too_young.append((cid, row["date_of_birth"], round(age, 1)))
            elif age > MAX_CUSTOMER_AGE_YEARS:
                too_old.append((cid, row["date_of_birth"], round(age, 1)))

        if too_young:
            ids = [t[0] for t in too_young]
            issues.append(QualityIssue(
                column="date_of_birth",
                category=IssueCategory.BUSINESS_RULE,
                severity=Severity.HIGH,
                description=(
                    f"Customer age < {MIN_CUSTOMER_AGE_YEARS} years — "
                    "likely data entry error or a minor account."
                ),
                affected_row_ids=ids,
                examples=[f"customer_id={t[0]}, DOB={t[1]}, age≈{t[2]}y" for t in too_young],
                impact=(
                    f"{len(ids)} record(s) may represent minors — "
                    "requires compliance review before account activation."
                ),
            ))
        if too_old:
            ids = [t[0] for t in too_old]
            issues.append(QualityIssue(
                column="date_of_birth",
                category=IssueCategory.BUSINESS_RULE,
                severity=Severity.HIGH,
                description=f"Customer age > {MAX_CUSTOMER_AGE_YEARS} years — implausible value.",
                affected_row_ids=ids,
                examples=[f"customer_id={t[0]}, DOB={t[1]}, age≈{t[2]}y" for t in too_old],
                impact=f"{len(ids)} record(s) have implausible dates of birth.",
            ))
        return issues

    # ------------------------------------------------------------------
    # 7. Income
    # ------------------------------------------------------------------

    def validate_income(self) -> List[QualityIssue]:
        issues: List[QualityIssue] = []
        schema = SCHEMA["income"]
        series = self._df["income"]
        non_null = self._df[series.notna() & (series.astype(str).str.strip() != "")]

        # Not numeric
        numeric = pd.to_numeric(non_null["income"], errors="coerce")
        non_numeric_rows = non_null[numeric.isna()]
        if not non_numeric_rows.empty:
            ids = self._safe_ids(non_numeric_rows)
            issues.append(QualityIssue(
                column="income",
                category=IssueCategory.TYPE_MISMATCH,
                severity=Severity.CRITICAL,
                description="Income column contains non-numeric values (likely column-shift artefact).",
                affected_row_ids=ids,
                examples=non_numeric_rows["income"].tolist(),
                impact=(
                    f"{len(ids)} record(s) will raise errors in any numeric operation on income. "
                    "Root cause: possible missing field in a prior column causing column shift."
                ),
            ))

        # Out of range (on numeric rows only)
        valid_numeric = non_null[numeric.notna()].copy()
        valid_numeric["_income_num"] = pd.to_numeric(valid_numeric["income"])
        out_of_range = valid_numeric[
            (valid_numeric["_income_num"] < schema.min_value)
            | (valid_numeric["_income_num"] > schema.max_value)
        ]
        if not out_of_range.empty:
            ids = self._safe_ids(out_of_range)
            issues.append(QualityIssue(
                column="income",
                category=IssueCategory.INVALID_VALUE,
                severity=Severity.HIGH,
                description=(
                    f"Income outside allowed range "
                    f"[${schema.min_value:,.0f} – ${schema.max_value:,.0f}]."
                ),
                affected_row_ids=ids,
                examples=out_of_range["income"].tolist(),
                impact=f"{len(ids)} record(s) have out-of-range income values.",
            ))
        return issues

    # ------------------------------------------------------------------
    # 8. account_status
    # ------------------------------------------------------------------

    def validate_account_status(self) -> List[QualityIssue]:
        issues: List[QualityIssue] = []
        valid_set = set(SCHEMA["account_status"].valid_values)
        series = self._df["account_status"]
        non_null = self._df[series.notna() & (series.astype(str).str.strip() != "")]

        invalid = non_null[
            ~non_null["account_status"].astype(str).str.strip().str.lower().isin(valid_set)
        ]
        if not invalid.empty:
            ids = self._safe_ids(invalid)
            issues.append(QualityIssue(
                column="account_status",
                category=IssueCategory.INVALID_VALUE,
                severity=Severity.HIGH,
                description=(
                    f"account_status contains values outside allowed set: "
                    f"{sorted(valid_set)}."
                ),
                affected_row_ids=ids,
                examples=invalid["account_status"].tolist(),
                impact=(
                    f"{len(ids)} record(s) have unrecognised account_status values — "
                    "status-based filtering will exclude or misroute these records."
                ),
            ))
        return issues

    # ------------------------------------------------------------------
    # 9. Address
    # ------------------------------------------------------------------

    def validate_address(self) -> List[QualityIssue]:
        issues: List[QualityIssue] = []
        schema = SCHEMA["address"]
        series = self._df["address"]
        non_null = self._df[series.notna() & (series.astype(str).str.strip() != "")]

        # Length violations
        lengths = non_null["address"].astype(str).str.strip().str.len()
        too_short = non_null[lengths < schema.min_length]
        too_long = non_null[lengths > schema.max_length]

        if not too_short.empty:
            ids = self._safe_ids(too_short)
            issues.append(QualityIssue(
                column="address",
                category=IssueCategory.INVALID_VALUE,
                severity=Severity.HIGH,
                description=(
                    f"Address is shorter than minimum {schema.min_length} characters — "
                    "likely a column-shift artefact (numeric value in address field)."
                ),
                affected_row_ids=ids,
                examples=too_short["address"].tolist(),
                impact=(
                    f"{len(ids)} record(s) have implausibly short addresses. "
                    "Investigate for upstream column-shift."
                ),
            ))
        if not too_long.empty:
            ids = self._safe_ids(too_long)
            issues.append(QualityIssue(
                column="address",
                category=IssueCategory.INVALID_VALUE,
                severity=Severity.MEDIUM,
                description=f"Address exceeds maximum {schema.max_length} characters.",
                affected_row_ids=ids,
                examples=too_long["address"].tolist(),
                impact=f"{len(ids)} record(s) have addresses that may be truncated.",
            ))
        return issues

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _safe_ids(rows: pd.DataFrame) -> List[int]:
        """Extract customer_id list; fall back to DataFrame index if column missing."""
        if "customer_id" in rows.columns:
            return rows["customer_id"].tolist()
        return rows.index.tolist()

    def _pct(self, count: int) -> str:
        return f"{round(count / self._n * 100, 1)}%"

    @staticmethod
    def _is_any_date(value: Any) -> bool:
        s = str(value).strip()
        for fmt, _ in DATE_FORMATS:
            try:
                datetime.strptime(s, fmt)
                return True
            except ValueError:
                pass
        return False

    @staticmethod
    def _matches_format(value: Any, fmt: str) -> bool:
        try:
            datetime.strptime(str(value).strip(), fmt)
            return True
        except ValueError:
            return False

    @staticmethod
    def _parse_any_date(s: str) -> date | None:
        for fmt, _ in DATE_FORMATS:
            try:
                return datetime.strptime(s, fmt).date()
            except ValueError:
                pass
        return None
