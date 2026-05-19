from __future__ import annotations

import csv
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


# ---------------------------------------------------------------------------
# Severity & category enumerations
# ---------------------------------------------------------------------------

class Severity(Enum):
    CRITICAL = "CRITICAL"  # Blocks downstream processing entirely
    HIGH = "HIGH"          # Data is factually incorrect
    MEDIUM = "MEDIUM"      # Needs normalisation / cleaning


class IssueCategory(Enum):
    MISSING_VALUE = "MISSING_VALUE"
    INVALID_FORMAT = "INVALID_FORMAT"
    INVALID_VALUE = "INVALID_VALUE"
    TYPE_MISMATCH = "TYPE_MISMATCH"
    UNIQUENESS_VIOLATION = "UNIQUENESS_VIOLATION"
    STRUCTURAL = "STRUCTURAL"
    BUSINESS_RULE = "BUSINESS_RULE"


class PIICategory(Enum):
    DIRECT_IDENTIFIER = "DIRECT_IDENTIFIER"   # Uniquely identifies a person alone
    QUASI_IDENTIFIER = "QUASI_IDENTIFIER"     # Identifies when combined with others
    SENSITIVE = "SENSITIVE"                   # Sensitive attribute, not directly identifying
    NOT_PII = "NOT_PII"


# ---------------------------------------------------------------------------
# Domain models
# ---------------------------------------------------------------------------

@dataclass
class QualityIssue:
    """Represents a single, concrete data quality finding."""
    column: str
    category: IssueCategory
    severity: Severity
    description: str
    affected_row_ids: List[int]   # customer_id values where the issue occurs
    examples: List[Any]           # raw cell values that triggered the issue
    impact: str                   # human-readable business impact statement

    @property
    def row_count(self) -> int:
        return len(self.affected_row_ids)


@dataclass
class SchemaField:
    """Declarative specification of expected column properties."""
    name: str
    expected_type: str                         # INTEGER | FLOAT | STRING | DATE
    nullable: bool = False
    unique: bool = False
    valid_values: List[str] = field(default_factory=list)
    min_length: Optional[int] = None
    max_length: Optional[int] = None
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    canonical_date_format: Optional[str] = None
    pii_category: PIICategory = PIICategory.NOT_PII


# ---------------------------------------------------------------------------
# Schema definition — single source of truth for expected shape
# ---------------------------------------------------------------------------

SCHEMA: Dict[str, SchemaField] = {
    "customer_id": SchemaField(
        name="customer_id",
        expected_type="INTEGER",
        nullable=False,
        unique=True,
        min_value=1,
        pii_category=PIICategory.QUASI_IDENTIFIER,
    ),
    "first_name": SchemaField(
        name="first_name",
        expected_type="STRING",
        nullable=False,
        min_length=2,
        max_length=50,
        pii_category=PIICategory.DIRECT_IDENTIFIER,
    ),
    "last_name": SchemaField(
        name="last_name",
        expected_type="STRING",
        nullable=False,
        min_length=2,
        max_length=50,
        pii_category=PIICategory.DIRECT_IDENTIFIER,
    ),
    "email": SchemaField(
        name="email",
        expected_type="STRING",
        nullable=False,
        pii_category=PIICategory.DIRECT_IDENTIFIER,
    ),
    "phone": SchemaField(
        name="phone",
        expected_type="STRING",
        nullable=False,
        pii_category=PIICategory.DIRECT_IDENTIFIER,
    ),
    "date_of_birth": SchemaField(
        name="date_of_birth",
        expected_type="DATE",
        nullable=False,
        canonical_date_format="%Y-%m-%d",
        pii_category=PIICategory.QUASI_IDENTIFIER,
    ),
    "address": SchemaField(
        name="address",
        expected_type="STRING",
        nullable=False,
        min_length=10,
        max_length=200,
        pii_category=PIICategory.DIRECT_IDENTIFIER,
    ),
    "income": SchemaField(
        name="income",
        expected_type="FLOAT",
        nullable=True,
        min_value=0.0,
        max_value=10_000_000.0,
        pii_category=PIICategory.SENSITIVE,
    ),
    "account_status": SchemaField(
        name="account_status",
        expected_type="STRING",
        nullable=False,
        valid_values=["active", "inactive", "suspended"],
        pii_category=PIICategory.NOT_PII,
    ),
    "created_date": SchemaField(
        name="created_date",
        expected_type="DATE",
        nullable=False,
        canonical_date_format="%Y-%m-%d",
        pii_category=PIICategory.NOT_PII,
    ),
}

EXPECTED_COLUMN_COUNT = len(SCHEMA)


# ---------------------------------------------------------------------------
# Raw-level structural check (before DataFrame parsing)
# ---------------------------------------------------------------------------

def detect_row_field_counts(filepath: str) -> Dict[int, int]:
    """
    Return a mapping of {1-based data row index: actual field count} for every
    row whose field count differs from EXPECTED_COLUMN_COUNT.

    Uses the csv module so quoted commas inside fields are handled correctly.
    Row index 1 = first data row (header is row 0).
    """
    mismatched: Dict[int, int] = {}
    with open(filepath, newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        next(reader)  # skip header
        for row_idx, row in enumerate(reader, start=1):
            if len(row) != EXPECTED_COLUMN_COUNT:
                mismatched[row_idx] = len(row)
    return mismatched
