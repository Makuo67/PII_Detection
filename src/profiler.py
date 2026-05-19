from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Tuple, Any

import pandas as pd

from .config import SCHEMA, SchemaField


# ---------------------------------------------------------------------------
# Recognised date and phone formats
# ---------------------------------------------------------------------------

DATE_FORMATS: List[Tuple[str, str]] = [
    ("%Y-%m-%d", "YYYY-MM-DD"),
    ("%Y/%m/%d", "YYYY/MM/DD"),
    ("%m/%d/%Y", "MM/DD/YYYY"),
    ("%d-%m-%Y", "DD-MM-YYYY"),
    ("%d/%m/%Y", "DD/MM/YYYY"),
]

PHONE_PATTERNS: List[Tuple[str, str]] = [
    (r"^\d{3}-\d{3}-\d{4}$",        "NNN-NNN-NNNN"),
    (r"^\(\d{3}\)\s?\d{3}-\d{4}$",  "(NNN) NNN-NNNN"),
    (r"^\d{3}\.\d{3}\.\d{4}$",      "NNN.NNN.NNNN"),
    (r"^\d{10}$",                    "NNNNNNNNNN (no separator)"),
    (r"^\+1\d{10}$",                 "+1NNNNNNNNNN"),
]


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------

@dataclass
class ColumnProfile:
    name: str
    total_count: int
    non_null_count: int
    null_count: int
    completeness_pct: float
    inferred_type: str           # what pandas/we detect
    expected_type: str           # from schema
    type_match: bool
    unique_count: int
    is_unique: bool              # passes uniqueness constraint if required
    sample_values: List[Any]
    detected_formats: List[str] = field(default_factory=list)
    format_distribution: Dict[str, int] = field(default_factory=dict)


@dataclass
class DataProfile:
    total_rows: int
    total_columns: int
    column_profiles: Dict[str, ColumnProfile]


# ---------------------------------------------------------------------------
# DataProfiler
# ---------------------------------------------------------------------------

class DataProfiler:
    """
    Pure descriptive profiler — no pass/fail, only measurements.

    Computes for each column:
      - completeness
      - inferred vs expected type agreement
      - format distribution (dates, phones)
      - uniqueness
    """

    def __init__(self, df: pd.DataFrame) -> None:
        self._df = df
        self._n = len(df)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def profile(self) -> DataProfile:
        profiles = {
            col: self._profile_column(col)
            for col in self._df.columns
        }
        return DataProfile(
            total_rows=self._n,
            total_columns=len(self._df.columns),
            column_profiles=profiles,
        )

    # ------------------------------------------------------------------
    # Column-level profiling
    # ------------------------------------------------------------------

    def _profile_column(self, col: str) -> ColumnProfile:
        series = self._df[col]
        schema_field: SchemaField | None = SCHEMA.get(col)

        null_mask = series.isna() | (series.astype(str).str.strip() == "")
        null_count = int(null_mask.sum())
        non_null_count = self._n - null_count
        completeness = round((non_null_count / self._n) * 100, 1) if self._n else 0.0

        inferred_type, type_match = self._assess_type(series, schema_field)
        expected_type = schema_field.expected_type if schema_field else "UNKNOWN"

        unique_count = int(series.nunique(dropna=True))
        required_unique = schema_field.unique if schema_field else False
        is_unique = unique_count == non_null_count if required_unique else True

        sample_values = series.dropna().head(3).tolist()

        detected_formats: List[str] = []
        format_distribution: Dict[str, int] = {}

        if schema_field and schema_field.expected_type == "DATE":
            detected_formats, format_distribution = self._profile_dates(series)
        elif col == "phone":
            detected_formats, format_distribution = self._profile_phones(series)

        return ColumnProfile(
            name=col,
            total_count=self._n,
            non_null_count=non_null_count,
            null_count=null_count,
            completeness_pct=completeness,
            inferred_type=inferred_type,
            expected_type=expected_type,
            type_match=type_match,
            unique_count=unique_count,
            is_unique=is_unique,
            sample_values=sample_values,
            detected_formats=detected_formats,
            format_distribution=format_distribution,
        )

    # ------------------------------------------------------------------
    # Type inference
    # ------------------------------------------------------------------

    def _assess_type(
        self, series: pd.Series, schema_field: SchemaField | None
    ) -> Tuple[str, bool]:
        if schema_field is None:
            return "UNKNOWN", False

        non_null = series[~(series.isna() | (series.astype(str).str.strip() == ""))]

        expected = schema_field.expected_type

        if expected == "INTEGER":
            numeric = pd.to_numeric(non_null, errors="coerce")
            all_int = numeric.notna().all() and (numeric % 1 == 0).all()
            return ("INTEGER" if all_int else "STRING (expected INTEGER)"), all_int

        if expected == "FLOAT":
            numeric = pd.to_numeric(non_null, errors="coerce")
            all_numeric = numeric.notna().all()
            return ("FLOAT" if all_numeric else "STRING (expected FLOAT — mixed types)"), all_numeric

        if expected == "DATE":
            parseable = non_null.apply(self._is_any_date)
            all_ok = bool(parseable.all())
            return "STRING (should be DATE)", all_ok

        # STRING — always inferred as STRING; type matches
        return "STRING", True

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

    # ------------------------------------------------------------------
    # Format distribution helpers
    # ------------------------------------------------------------------

    def _profile_dates(self, series: pd.Series) -> Tuple[List[str], Dict[str, int]]:
        counts: Dict[str, int] = {}
        for val in series.dropna():
            s = str(val).strip()
            if not s:
                continue
            label = self._classify_date(s)
            counts[label] = counts.get(label, 0) + 1
        return sorted(counts.keys()), dict(sorted(counts.items()))

    @staticmethod
    def _classify_date(s: str) -> str:
        for fmt, label in DATE_FORMATS:
            try:
                datetime.strptime(s, fmt)
                return label
            except ValueError:
                pass
        return f"INVALID/UNKNOWN ('{s}')"

    def _profile_phones(self, series: pd.Series) -> Tuple[List[str], Dict[str, int]]:
        counts: Dict[str, int] = {}
        for val in series.dropna():
            s = str(val).strip()
            if not s:
                continue
            label = self._classify_phone(s)
            counts[label] = counts.get(label, 0) + 1
        return sorted(counts.keys()), dict(sorted(counts.items()))

    @staticmethod
    def _classify_phone(s: str) -> str:
        for pattern, label in PHONE_PATTERNS:
            if re.match(pattern, s):
                return label
        return f"UNRECOGNISED ('{s}')"
