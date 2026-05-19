from __future__ import annotations

import textwrap
from datetime import datetime
from pathlib import Path
from typing import Dict, List

from .config import IssueCategory, PIICategory, QualityIssue, Severity
from .pii_detector import PIIReport
from .profiler import DataProfile

# Width of the text report
_LINE_WIDTH = 80
_SEP = "=" * _LINE_WIDTH
_SUB = "-" * _LINE_WIDTH


def _header(title: str) -> str:
    return f"\n{_SEP}\n{title.upper()}\n{_SEP}"


def _sub_header(title: str) -> str:
    return f"\n{title}\n{_SUB}"


def _wrap(text: str, indent: int = 3) -> str:
    prefix = " " * indent
    return textwrap.fill(text, width=_LINE_WIDTH, initial_indent=prefix,
                         subsequent_indent=prefix + "  ")


# ---------------------------------------------------------------------------
# ReportGenerator
# ---------------------------------------------------------------------------

class ReportGenerator:
    """
    Composes the final DATA QUALITY PROFILE REPORT from profiling, validation,
    and PII-detection results, and writes it to disk.
    """

    def __init__(
        self,
        dataset_path: str,
        profile: DataProfile,
        issues: List[QualityIssue],
        pii_report: PIIReport,
        raw_field_mismatches: Dict[int, int],
    ) -> None:
        self._path = dataset_path
        self._profile = profile
        self._issues = issues
        self._pii = pii_report
        self._mismatches = raw_field_mismatches

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def generate(self, output_path: str) -> None:
        sections = [
            self._section_header(),
            self._section_structural(),
            self._section_completeness(),
            self._section_data_types(),
            self._section_format_variations(),
            self._section_uniqueness(),
            self._section_quality_issues(),
            self._section_severity_summary(),
            self._section_pii_inventory(),
            self._section_footer(),
        ]
        report_text = "\n".join(sections)
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_text(report_text, encoding="utf-8")

    # ------------------------------------------------------------------
    # Sections
    # ------------------------------------------------------------------

    def _section_header(self) -> str:
        p = self._profile
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        lines = [
            "DATA QUALITY PROFILE REPORT",
            "=" * _LINE_WIDTH,
            f"Generated : {ts}",
            f"Dataset   : {self._path}",
            f"Records   : {p.total_rows}",
            f"Columns   : {p.total_columns}",
        ]
        return "\n".join(lines)

    # ------------------------------------------------------------------

    def _section_structural(self) -> str:
        lines = [_header("STRUCTURAL INTEGRITY")]
        if not self._mismatches:
            lines.append("   No structural issues detected — all rows have the expected field count.")
            return "\n".join(lines)

        lines.append(
            f"   WARNING: {len(self._mismatches)} data row(s) have an unexpected number of fields."
        )
        lines.append(
            f"   Expected: {self._profile.total_columns} fields per row."
        )
        lines.append("")
        for row_idx, field_count in sorted(self._mismatches.items()):
            lines.append(
                f"   Row {row_idx:>3}: {field_count} fields found  "
                f"(missing {self._profile.total_columns - field_count} field(s))"
            )
        lines.append("")
        lines.append(
            _wrap(
                "IMPACT: Pandas will pad short rows with NaN at the end, "
                "causing a right-shift of all values after the missing field. "
                "This silently corrupts address, income, account_status, and "
                "created_date for the affected row(s).",
                indent=3,
            )
        )
        return "\n".join(lines)

    # ------------------------------------------------------------------

    def _section_completeness(self) -> str:
        lines = [_header("COMPLETENESS")]
        total = self._profile.total_rows
        for col, cp in self._profile.column_profiles.items():
            pct_str = f"{cp.completeness_pct:.1f}%"
            null_note = (
                f"({cp.null_count} missing)"
                if cp.null_count > 0
                else ""
            )
            tick = "✓" if cp.completeness_pct == 100.0 else "✗"
            lines.append(
                f"   {tick} {col:<20} {pct_str:>6}  "
                f"({cp.non_null_count}/{total})  {null_note}"
            )
        return "\n".join(lines)

    # ------------------------------------------------------------------

    def _section_data_types(self) -> str:
        lines = [_header("DATA TYPES")]
        lines.append(
            f"   {'COLUMN':<22} {'DETECTED TYPE':<35} {'EXPECTED':<12} {'MATCH'}"
        )
        lines.append(f"   {'-'*22} {'-'*35} {'-'*12} {'-'*5}")
        for col, cp in self._profile.column_profiles.items():
            match_sym = "✓" if cp.type_match else "✗"
            lines.append(
                f"   {col:<22} {cp.inferred_type:<35} {cp.expected_type:<12} {match_sym}"
            )
        lines.append("")
        lines.append(
            "   NOTE: Date columns are stored as strings in CSV; "
            "'STRING (should be DATE)' is expected — columns must be cast "
            "with pd.to_datetime() at ingestion time."
        )
        return "\n".join(lines)

    # ------------------------------------------------------------------

    def _section_format_variations(self) -> str:
        lines = [_header("FORMAT VARIATIONS")]
        has_data = False
        for col, cp in self._profile.column_profiles.items():
            if not cp.format_distribution:
                continue
            has_data = True
            lines.append(_sub_header(f"  {col}"))
            for fmt, count in cp.format_distribution.items():
                pct = round(count / self._profile.total_rows * 100, 1)
                canonical_marker = " ← CANONICAL" if _is_canonical(col, fmt) else ""
                warning_marker = " ← NEEDS REMEDIATION" if "INVALID" in fmt else ""
                lines.append(
                    f"   {fmt:<45} {count:>2} row(s)  ({pct}%)"
                    f"{canonical_marker}{warning_marker}"
                )
        if not has_data:
            lines.append("   No multi-format columns detected.")
        return "\n".join(lines)

    # ------------------------------------------------------------------

    def _section_uniqueness(self) -> str:
        lines = [_header("UNIQUENESS")]
        for col, cp in self._profile.column_profiles.items():
            schema_unique = col == "customer_id"
            if not schema_unique:
                continue
            tick = "✓" if cp.is_unique else "✗"
            lines.append(
                f"   {tick} {col}: {cp.unique_count} distinct value(s) / "
                f"{cp.non_null_count} non-null row(s) — "
                f"{'UNIQUE' if cp.is_unique else 'DUPLICATES FOUND'}"
            )
        return "\n".join(lines)

    # ------------------------------------------------------------------

    def _section_quality_issues(self) -> str:
        lines = [_header("QUALITY ISSUES")]
        if not self._issues:
            lines.append("   No quality issues detected.")
            return "\n".join(lines)

        severity_order = {Severity.CRITICAL: 0, Severity.HIGH: 1, Severity.MEDIUM: 2}
        sorted_issues = sorted(self._issues, key=lambda i: severity_order[i.severity])

        for idx, issue in enumerate(sorted_issues, start=1):
            lines.append(
                f"\n{idx:>2}. [{issue.severity.value}] "
                f"[{issue.category.value}] — {issue.column.upper()}"
            )
            lines.append(f"    Description : {issue.description}")
            lines.append(
                f"    Affected    : {issue.row_count} row(s) "
                f"— customer_id(s): {_fmt_ids(issue.affected_row_ids)}"
            )
            if issue.examples:
                example_str = ", ".join(
                    f"'{e}'" for e in issue.examples[:4] if e is not None
                )
                if example_str:
                    lines.append(f"    Examples    : {example_str}")
            lines.append(_wrap(f"Impact: {issue.impact}", indent=4))

        return "\n".join(lines)

    # ------------------------------------------------------------------

    def _section_severity_summary(self) -> str:
        lines = [_header("SEVERITY SUMMARY")]
        counts = {s: 0 for s in Severity}
        for issue in self._issues:
            counts[issue.severity] += 1

        total = sum(counts.values())
        lines.append(f"   Total issues found: {total}")
        lines.append("")
        lines.append(
            f"   ✗ CRITICAL  (blocks processing)  : "
            f"{counts[Severity.CRITICAL]:>2} issue(s)"
        )
        lines.append(
            f"   ✗ HIGH      (data incorrect)      : "
            f"{counts[Severity.HIGH]:>2} issue(s)"
        )
        lines.append(
            f"   ~ MEDIUM    (needs cleaning)      : "
            f"{counts[Severity.MEDIUM]:>2} issue(s)"
        )
        lines.append("")

        # Per-record impact
        critical_rows: set = set()
        high_rows: set = set()
        medium_rows: set = set()
        for issue in self._issues:
            ids = set(issue.affected_row_ids)
            if issue.severity == Severity.CRITICAL:
                critical_rows |= ids
            elif issue.severity == Severity.HIGH:
                high_rows |= ids
            else:
                medium_rows |= ids

        n = self._profile.total_rows
        lines.append(
            f"   Records with at least 1 CRITICAL issue : "
            f"{len(critical_rows)}/{n} ({_row_pct(len(critical_rows), n)})"
        )
        lines.append(
            f"   Records with at least 1 HIGH issue     : "
            f"{len(high_rows)}/{n} ({_row_pct(len(high_rows), n)})"
        )
        lines.append(
            f"   Records with at least 1 MEDIUM issue   : "
            f"{len(medium_rows)}/{n} ({_row_pct(len(medium_rows), n)})"
        )
        lines.append(
            f"   Fully clean records (no issues)        : "
            f"{_clean_count(self._issues, n, n)}/{n}"
        )
        return "\n".join(lines)

    # ------------------------------------------------------------------

    def _section_pii_inventory(self) -> str:
        lines = [_header("PII INVENTORY")]

        # Column classification table
        lines.append(
            f"   {'COLUMN':<22} {'PII CATEGORY':<22} DESCRIPTION"
        )
        lines.append(f"   {'-'*22} {'-'*22} {'-'*30}")
        for item in self._pii.column_inventory:
            cat_label = item.pii_category.value
            lines.append(f"   {item.column:<22} {cat_label:<22} {item.description}")

        # Handling recommendations by category
        lines.append(_sub_header("  Handling Recommendations"))
        seen_cats: set = set()
        for item in self._pii.column_inventory:
            if item.pii_category in seen_cats or item.pii_category == PIICategory.NOT_PII:
                continue
            seen_cats.add(item.pii_category)
            lines.append(f"\n   [{item.pii_category.value}]")
            lines.append(_wrap(item.handling_recommendation, indent=3))

        # Unexpected PII pattern hits
        if self._pii.pattern_hits:
            lines.append(_sub_header("  Unexpected PII Patterns in Data"))
            for hit in self._pii.pattern_hits:
                lines.append(
                    f"\n   Column '{hit.column}' — pattern: {hit.pattern_name}"
                )
                lines.append(
                    f"   Rows   : customer_id(s) {_fmt_ids(hit.sample_rows)}"
                )
                lines.append(
                    f"   Samples: {', '.join(repr(v) for v in hit.sample_values[:3])}"
                )
        else:
            lines.append(
                "\n   No unexpected PII patterns detected in non-PII columns."
            )

        return "\n".join(lines)

    # ------------------------------------------------------------------

    def _section_footer(self) -> str:
        return f"\n{_SEP}\nEND OF REPORT\n{_SEP}\n"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _fmt_ids(ids: List) -> str:
    if len(ids) <= 6:
        return ", ".join(str(i) for i in ids)
    return ", ".join(str(i) for i in ids[:6]) + f" … (+{len(ids)-6} more)"


def _row_pct(count: int, total: int) -> str:
    return f"{round(count / total * 100, 1)}%" if total else "0%"


def _is_canonical(col: str, fmt: str) -> bool:
    return fmt == "YYYY-MM-DD"


def _clean_count(issues: List[QualityIssue], total_rows: int, n: int) -> int:
    all_affected: set = set()
    for issue in issues:
        all_affected |= set(issue.affected_row_ids)
    return n - len(all_affected)
