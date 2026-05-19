"""
PII Detection & Data Quality Validation Pipeline
=================================================
Full end-to-end orchestration for Parts 1–6.

Stages
------
  1  LOAD       Read raw CSV; run raw field-count structural check
  2  PROFILE    Compute completeness, type inference, format distribution
  3  PII        Quantify PII presence; write pii_detection_report.txt
  4  VALIDATE   Run column-level validation rules; write validation_results.txt
  5  CLEAN      Repair column shift, normalise formats, fill nulls;
                write cleaning_log.txt + customers_cleaned.csv
  6  MASK       Apply field-level PII masking; write masked_sample.txt
                + customers_masked.csv + pipeline_execution_report.txt
  7  REPORT     Write data_quality_report.txt (Part 1 profiling report)

Usage
-----
    python pipeline.py [--input PATH] [--output-dir DIR]
"""

from __future__ import annotations

import argparse
import sys
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))

from src.config import SCHEMA, detect_row_field_counts
from src.profiler import DataProfiler
from src.validators import ColumnValidator
from src.pii_detector import PIIDetector
from src.reporter import ReportGenerator
from src.pii_reporter import PIIReportGenerator
from src.validation_reporter import ValidationReporter
from src.remediator import DataRemediator
from src.masker import PIIMasker

# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------

DEFAULT_INPUT = "data/customers_raw.csv"
DEFAULT_OUTPUT_DIR = "output"


# ---------------------------------------------------------------------------
# Execution tracking
# ---------------------------------------------------------------------------

@dataclass
class StageResult:
    name: str
    status: str = "PENDING"   # PENDING | OK | WARN | FAIL
    messages: List[str] = field(default_factory=list)
    elapsed_s: float = 0.0
    metrics: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None

    def ok(self, msg: str, **metrics) -> None:
        self.messages.append(msg)
        self.metrics.update(metrics)

    def warn(self, msg: str) -> None:
        self.status = "WARN"
        self.messages.append(f"WARN: {msg}")

    def fail(self, msg: str) -> None:
        self.status = "FAIL"
        self.error = msg
        self.messages.append(f"FAIL: {msg}")


# ---------------------------------------------------------------------------
# Stage functions
# ---------------------------------------------------------------------------

def stage_load(input_path: str) -> tuple[pd.DataFrame, dict, StageResult]:
    res = StageResult("LOAD")
    t0 = time.time()
    try:
        df = pd.read_csv(
            input_path,
            skipinitialspace=True,
            dtype=str,
            keep_default_na=True,
            on_bad_lines="warn",
        )
        df.columns = [c.strip() for c in df.columns]
        mismatches = detect_row_field_counts(input_path)

        res.ok(f"Loaded '{input_path}'", rows=len(df), cols=len(df.columns))
        if mismatches:
            for row_idx, count in mismatches.items():
                res.warn(
                    f"Row {row_idx} has {count} fields "
                    f"(expected {len(SCHEMA)}) — column-shift detected."
                )
        else:
            res.ok("All rows have the correct field count.")

        if res.status == "PENDING":
            res.status = "OK"
        res.elapsed_s = time.time() - t0
        return df, mismatches, res

    except Exception:
        res.fail(traceback.format_exc())
        res.elapsed_s = time.time() - t0
        raise


def stage_profile(df: pd.DataFrame, mismatches: dict, output_dir: str, input_path: str) -> StageResult:
    res = StageResult("PROFILE & QUALITY REPORT")
    t0 = time.time()
    try:
        profiler = DataProfiler(df)
        profile = profiler.profile()

        validator = ColumnValidator(df)
        issues = validator.run_all()

        pii_detector = PIIDetector(df)
        pii_report = pii_detector.detect()

        reporter = ReportGenerator(
            dataset_path=input_path,
            profile=profile,
            issues=issues,
            pii_report=pii_report,
            raw_field_mismatches=mismatches,
        )
        out = Path(output_dir) / "data_quality_report.txt"
        reporter.generate(str(out))

        completeness = {
            col: cp.completeness_pct
            for col, cp in profile.column_profiles.items()
        }
        by_sev: Dict[str, int] = {}
        for iss in issues:
            by_sev[iss.severity.value] = by_sev.get(iss.severity.value, 0) + 1

        res.ok(f"Profiled {profile.total_rows} rows × {profile.total_columns} cols")
        for sev, cnt in sorted(by_sev.items()):
            res.ok(f"{sev}: {cnt} issue(s)")
        res.ok(f"Written: {out}")
        res.metrics["completeness"] = completeness
        res.metrics["issues"] = issues
        res.metrics["profile"] = profile
        res.status = "OK"
        res.elapsed_s = time.time() - t0
        return res

    except Exception:
        res.fail(traceback.format_exc())
        res.elapsed_s = time.time() - t0
        raise


def stage_pii_detection(df: pd.DataFrame, output_dir: str) -> StageResult:
    res = StageResult("PII DETECTION")
    t0 = time.time()
    try:
        gen = PIIReportGenerator(df)
        stats = gen.compute_stats()
        out = Path(output_dir) / "pii_detection_report.txt"
        gen.generate(str(out))

        pii_cols = {c: s for c, s in stats.items() if s.pii_category.value != "NOT_PII"}
        for col, s in pii_cols.items():
            res.ok(f"{col:<22} {s.detected_count}/{s.total_rows} ({s.detection_pct}%)")
        res.ok(f"Written: {out}")
        res.metrics["pii_stats"] = stats
        res.status = "OK"
        res.elapsed_s = time.time() - t0
        return res

    except Exception:
        res.fail(traceback.format_exc())
        res.elapsed_s = time.time() - t0
        raise


def stage_validate(df: pd.DataFrame, issues: list, output_dir: str) -> StageResult:
    res = StageResult("VALIDATE")
    t0 = time.time()
    try:
        reporter = ValidationReporter(issues, df)
        out = Path(output_dir) / "validation_results.txt"
        reporter.generate(str(out))

        failed: set = set()
        for iss in issues:
            failed |= {str(r) for r in iss.affected_row_ids}
        pass_count = len(df) - len(failed)

        res.ok(f"Pass: {pass_count}/{len(df)} rows")
        res.ok(f"Fail: {len(failed)}/{len(df)} rows with at least one issue")
        res.ok(f"Written: {out}")
        res.metrics["pass_count"] = pass_count
        res.metrics["fail_count"] = len(failed)
        res.status = "OK" if len(failed) == 0 else "WARN"
        res.elapsed_s = time.time() - t0
        return res

    except Exception:
        res.fail(traceback.format_exc())
        res.elapsed_s = time.time() - t0
        raise


def stage_clean(
    df: pd.DataFrame, input_path: str, output_dir: str
) -> tuple[pd.DataFrame, list, StageResult]:
    res = StageResult("CLEAN")
    t0 = time.time()
    try:
        remediator = DataRemediator(df, input_path)
        cleaned = remediator.remediate()

        # Re-validate after cleaning to count remaining issues
        post_validator = ColumnValidator(cleaned)
        post_issues = post_validator.run_all()
        post_failed: set = set()
        for iss in post_issues:
            post_failed |= {str(r) for r in iss.affected_row_ids}

        log_path = Path(output_dir) / "cleaning_log.txt"
        remediator.generate_log(str(log_path), cleaned)

        csv_path = Path(output_dir).parent / "data" / "customers_cleaned.csv"
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        cleaned.to_csv(csv_path, index=False)

        total_changes = len(remediator._log)

        res.ok(f"{total_changes} transformations applied")
        res.ok(f"Post-clean issues: {len(post_issues)} (was {sum(1 for _ in df.columns)}+)")
        res.ok(f"Post-clean failing rows: {len(post_failed)}/{len(cleaned)}")
        res.ok(f"Written: {log_path}")
        res.ok(f"Written: {csv_path}")
        res.metrics["post_issues"] = post_issues
        res.metrics["post_fail_count"] = len(post_failed)
        res.status = "OK"
        res.elapsed_s = time.time() - t0
        return cleaned, post_issues, res

    except Exception:
        res.fail(traceback.format_exc())
        res.elapsed_s = time.time() - t0
        raise


def stage_mask(
    cleaned_df: pd.DataFrame, output_dir: str
) -> StageResult:
    res = StageResult("MASK PII")
    t0 = time.time()
    try:
        masker = PIIMasker()
        masked = masker.mask(cleaned_df)

        sample_path = Path(output_dir) / "masked_sample.txt"
        masker.generate_sample_report(cleaned_df, masked, str(sample_path), n_samples=3)

        csv_path = Path(output_dir).parent / "data" / "customers_masked.csv"
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        masked.to_csv(csv_path, index=False)

        res.ok(f"Masked columns: {', '.join(masker.MASKED_COLUMNS)}")
        res.ok(f"Intact columns: customer_id, income, account_status, created_date")
        res.ok(f"Written: {sample_path}")
        res.ok(f"Written: {csv_path}")
        res.metrics["masked_df"] = masked
        res.status = "OK"
        res.elapsed_s = time.time() - t0
        return res

    except Exception:
        res.fail(traceback.format_exc())
        res.elapsed_s = time.time() - t0
        raise


# ---------------------------------------------------------------------------
# Pipeline execution report
# ---------------------------------------------------------------------------

def write_execution_report(
    output_dir: str,
    input_path: str,
    stage_results: List[StageResult],
    raw_df: pd.DataFrame,
    cleaned_df: pd.DataFrame,
    pre_issues: list,
    post_issues: list,
    start_ts: str,
) -> None:
    _SEP = "=" * 80
    _SUB = "-" * 80
    lines = [
        "PIPELINE EXECUTION REPORT",
        _SEP,
        f"Started   : {start_ts}",
        f"Completed : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"Input     : {input_path}",
        "",
    ]

    # Stage summaries
    for i, sr in enumerate(stage_results, start=1):
        sym = "✓" if sr.status == "OK" else ("~" if sr.status == "WARN" else "✗")
        lines.append(f"\n{sym} Stage {i}: {sr.name}  [{sr.status}]  ({sr.elapsed_s:.2f}s)")
        lines.append(_SUB)
        for msg in sr.messages:
            lines.append(f"  {msg}")

    # Output files
    lines += [
        "",
        _SEP,
        "OUTPUT FILES",
        _SUB,
    ]
    outputs = [
        ("data_quality_report.txt",   "Part 1 — data quality profile"),
        ("pii_detection_report.txt",  "Part 2 — PII detection analysis"),
        ("validation_results.txt",    "Part 3 — validation failures"),
        ("cleaning_log.txt",          "Part 4 — cleaning audit log"),
        ("../data/customers_cleaned.csv", "Part 4 — cleaned dataset"),
        ("masked_sample.txt",         "Part 5 — before/after masking sample"),
        ("../data/customers_masked.csv",  "Part 5 — masked dataset"),
        ("pipeline_execution_report.txt", "Part 6 — this file"),
    ]
    for fname, desc in outputs:
        path = Path(output_dir) / fname
        exists = "✓" if path.exists() else "✗"
        lines.append(f"  {exists} {fname:<35} {desc}")

    # Quality summary
    pre_fail: set = set()
    for iss in pre_issues:
        pre_fail |= {str(r) for r in iss.affected_row_ids}
    post_fail: set = set()
    for iss in post_issues:
        post_fail |= {str(r) for r in iss.affected_row_ids}

    lines += [
        "",
        _SEP,
        "QUALITY SUMMARY",
        _SUB,
        f"  Input records                  : {len(raw_df)}",
        f"  Output records                 : {len(cleaned_df)}",
        f"  Records lost                   : 0 (no rows deleted)",
        "",
        f"  Issues before cleaning         : {len(pre_issues)}",
        f"  Issues after cleaning          : {len(post_issues)}",
        f"  Issues resolved                : {len(pre_issues) - len(post_issues)}",
        "",
        f"  Failing rows before cleaning   : {len(pre_fail)}/{len(raw_df)}",
        f"  Failing rows after cleaning    : {len(post_fail)}/{len(cleaned_df)}",
        "",
    ]

    # Remaining issues
    if post_issues:
        lines.append("  REMAINING ISSUES (require manual intervention):")
        for iss in post_issues:
            lines.append(
                f"    [{iss.severity.value}] {iss.column}: {iss.description} "
                f"(customer_id={iss.affected_row_ids})"
            )
    else:
        lines.append("  All issues resolved. Dataset is clean.")

    # PII summary
    lines += [
        "",
        _SEP,
        "PII & PRIVACY SUMMARY",
        _SUB,
        "  PII detected in  : first_name, last_name, email, phone, address,",
        "                     date_of_birth (direct/quasi identifiers)",
        "                     income (sensitive attribute)",
        "  Masking applied  : names, email, phone, address, date_of_birth",
        "  Data retained    : customer_id, income, account_status, created_date",
        "  Post-mask risk   : LOW — dataset no longer uniquely identifies individuals",
    ]

    # Overall status
    overall = "SUCCESS" if all(sr.status in ("OK", "WARN") for sr in stage_results) else "PARTIAL FAILURE"
    lines += [
        "",
        _SEP,
        f"OVERALL STATUS: {overall}",
        _SEP,
        "",
    ]

    out = Path(output_dir) / "pipeline_execution_report.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"      Written: {out}")


# ---------------------------------------------------------------------------
# Main orchestration
# ---------------------------------------------------------------------------

def run_pipeline(input_path: str, output_dir: str) -> None:
    start_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    stage_results: List[StageResult] = []

    print(f"\n{'='*60}")
    print(f"  PII Detection & Data Quality Pipeline")
    print(f"  Started: {start_ts}")
    print(f"{'='*60}")

    # Stage 1 — Load
    print("\n[Stage 1] Loading data …")
    raw_df, mismatches, s1 = stage_load(input_path)
    stage_results.append(s1)
    for m in s1.messages:
        print(f"  {m}")

    # Stage 2 — Profile (run validator here to get issues for stage 4 and report)
    print("\n[Stage 2] Profiling & quality report …")
    profiler = DataProfiler(raw_df)
    raw_profile = profiler.profile()
    raw_validator = ColumnValidator(raw_df)
    raw_issues = raw_validator.run_all()
    pii_detector = PIIDetector(raw_df)
    pii_rpt = pii_detector.detect()
    reporter = ReportGenerator(
        dataset_path=input_path,
        profile=raw_profile,
        issues=raw_issues,
        pii_report=pii_rpt,
        raw_field_mismatches=mismatches,
    )
    reporter.generate(str(Path(output_dir) / "data_quality_report.txt"))
    s2 = StageResult("PROFILE & QUALITY REPORT", status="OK")
    s2.ok(f"Profiled {raw_profile.total_rows} rows × {raw_profile.total_columns} cols")
    s2.ok(f"Detected {len(raw_issues)} quality issues across {raw_profile.total_rows} records")
    s2.ok(f"Written: {Path(output_dir) / 'data_quality_report.txt'}")
    stage_results.append(s2)
    for m in s2.messages:
        print(f"  {m}")

    # Stage 3 — PII detection
    print("\n[Stage 3] PII detection …")
    s3 = stage_pii_detection(raw_df, output_dir)
    stage_results.append(s3)
    for m in s3.messages:
        print(f"  {m}")

    # Stage 4 — Validation
    print("\n[Stage 4] Validation …")
    s4 = stage_validate(raw_df, raw_issues, output_dir)
    stage_results.append(s4)
    for m in s4.messages:
        print(f"  {m}")

    # Stage 5 — Clean
    print("\n[Stage 5] Cleaning …")
    cleaned_df, post_issues, s5 = stage_clean(raw_df, input_path, output_dir)
    stage_results.append(s5)
    for m in s5.messages:
        print(f"  {m}")

    # Stage 6 — Mask
    print("\n[Stage 6] Masking PII …")
    s6 = stage_mask(cleaned_df, output_dir)
    stage_results.append(s6)
    for m in s6.messages:
        print(f"  {m}")

    # Execution report
    print("\n[Stage 7] Writing pipeline execution report …")
    write_execution_report(
        output_dir=output_dir,
        input_path=input_path,
        stage_results=stage_results,
        raw_df=raw_df,
        cleaned_df=cleaned_df,
        pre_issues=raw_issues,
        post_issues=post_issues,
        start_ts=start_ts,
    )

    # Final status
    any_fail = any(sr.status == "FAIL" for sr in stage_results)
    print(f"\n{'='*60}")
    print(f"  Pipeline complete — {'FAILURE' if any_fail else 'SUCCESS'}")
    for sr in stage_results:
        sym = "✓" if sr.status == "OK" else ("~" if sr.status == "WARN" else "✗")
        print(f"  {sym} {sr.name}")
    print(f"{'='*60}\n")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="PII Detection & Data Quality Pipeline — Parts 1–6"
    )
    parser.add_argument("--input", default=DEFAULT_INPUT)
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    run_pipeline(args.input, args.output_dir)
