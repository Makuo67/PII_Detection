"""
Part 3 — Validation Results Reporter

Produces validation_results.txt with:
  - Pass / fail summary
  - Failures grouped by column (with row IDs and example values)
  - Failures grouped by row
  - List of fully-clean records
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Set

import pandas as pd

from .config import IssueCategory, QualityIssue, Severity

_LINE_WIDTH = 80
_SEP = "=" * _LINE_WIDTH
_SUB = "-" * _LINE_WIDTH

_SEVERITY_ORDER = {Severity.CRITICAL: 0, Severity.HIGH: 1, Severity.MEDIUM: 2}


class ValidationReporter:
    """
    Formats QualityIssue objects produced by ColumnValidator into a
    human-readable validation_results.txt report.
    """

    def __init__(
        self, issues: List[QualityIssue], df: pd.DataFrame
    ) -> None:
        self._issues = sorted(issues, key=lambda i: _SEVERITY_ORDER[i.severity])
        self._df = df
        self._n = len(df)
        self._all_ids: List = self._extract_customer_ids()

    def generate(self, output_path: str) -> None:
        text = self._format_report()
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_text(text, encoding="utf-8")

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _extract_customer_ids(self) -> List:
        if "customer_id" in self._df.columns:
            return self._df["customer_id"].tolist()
        return list(range(1, self._n + 1))

    def _failed_rows(self) -> Set:
        failed: Set = set()
        for issue in self._issues:
            failed |= {str(r) for r in issue.affected_row_ids}
        return failed

    # ------------------------------------------------------------------
    # Report
    # ------------------------------------------------------------------

    def _format_report(self) -> str:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        failed_set = self._failed_rows()
        fail_count = len(failed_set)
        pass_count = self._n - fail_count

        lines: List[str] = [
            "VALIDATION RESULTS",
            _SEP,
            f"Generated  : {ts}",
            f"Dataset    : {self._n} total rows",
            "",
            f"PASS : {pass_count} row(s) passed all checks  "
            f"({pass_count / self._n * 100:.1f}%)",
            f"FAIL : {fail_count} row(s) had at least one failure  "
            f"({fail_count / self._n * 100:.1f}%)",
            "",
            f"Total issues detected : {len(self._issues)}",
        ]

        # Severity breakdown
        for sev in Severity:
            cnt = sum(1 for i in self._issues if i.severity == sev)
            lines.append(f"  [{sev.value}] {cnt} issue(s)")

        lines += self._section_by_column()
        lines += self._section_by_row(failed_set)
        lines += self._section_clean_rows(failed_set)
        lines += ["", _SEP, "END OF VALIDATION RESULTS", _SEP, ""]
        return "\n".join(lines)

    # ---- Failures by column ----

    def _section_by_column(self) -> List[str]:
        lines = [f"\n{_SEP}", "FAILURES BY COLUMN", _SUB]

        by_col: Dict[str, List[QualityIssue]] = defaultdict(list)
        for issue in self._issues:
            by_col[issue.column].append(issue)

        if not by_col:
            lines.append("   No failures detected.")
            return lines

        for col in sorted(by_col.keys()):
            col_issues = by_col[col]
            total_affected = len({r for i in col_issues for r in i.affected_row_ids})
            lines.append(f"\n{col}  ({total_affected} affected row(s)):")
            lines.append(_SUB)

            for issue in col_issues:
                for idx, row_id in enumerate(issue.affected_row_ids):
                    example = (
                        issue.examples[idx]
                        if idx < len(issue.examples) and issue.examples[idx] is not None
                        else "—"
                    )
                    example_str = f"  value: {example!r}" if example != "—" else ""
                    lines.append(
                        f"  customer_id={row_id}"
                        f"  [{issue.severity.value}] [{issue.category.value}]"
                        f"{example_str}"
                    )
                    lines.append(f"    → {issue.description}")
        return lines

    # ---- Failures by row ----

    def _section_by_row(self, failed_set: Set) -> List[str]:
        lines = [f"\n{_SEP}", "FAILURES BY ROW", _SUB]

        by_row: Dict[str, List[QualityIssue]] = defaultdict(list)
        for issue in self._issues:
            for row_id in issue.affected_row_ids:
                by_row[str(row_id)].append(issue)

        if not by_row:
            lines.append("   No failures detected.")
            return lines

        # Sort numerically where possible
        def sort_key(k: str):
            try:
                return (0, float(k))
            except (ValueError, TypeError):
                return (1, k)

        for row_id in sorted(by_row.keys(), key=sort_key):
            row_issues = by_row[row_id]
            worst = min(row_issues, key=lambda i: _SEVERITY_ORDER[i.severity])
            affected_cols = sorted({i.column for i in row_issues})
            lines.append(
                f"\n  customer_id={row_id}  "
                f"[{worst.severity.value}]  "
                f"{len(row_issues)} issue(s)"
            )
            lines.append(f"  Columns : {', '.join(affected_cols)}")
            for issue in sorted(row_issues, key=lambda i: _SEVERITY_ORDER[i.severity]):
                lines.append(
                    f"    • [{issue.severity.value}] {issue.column}: {issue.description}"
                )
        return lines

    # ---- Clean rows ----

    def _section_clean_rows(self, failed_set: Set) -> List[str]:
        clean_ids = [
            cid for cid in self._all_ids
            if str(cid) not in failed_set
        ]
        if not clean_ids:
            return ["\nNo fully-clean rows found."]
        return [
            f"\n{_SEP}",
            "FULLY CLEAN ROWS (passed every check)",
            _SUB,
            f"  customer_id(s): {', '.join(str(c) for c in clean_ids)}",
        ]
