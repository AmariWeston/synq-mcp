"""Data ingestion and default-on PII pseudonymisation boundary for synq-mcp."""

from .privacy import PIIPseudonymiser, DuplicateCandidate, detect_duplicate_identities
from .dataset import (
    BookingDataset,
    COLUMN_ALIASES,
    PRESET_COLUMN_MAPS,
    inspect_csv_schema,
)

__all__ = [
    "PIIPseudonymiser",
    "DuplicateCandidate",
    "detect_duplicate_identities",
    "BookingDataset",
    "COLUMN_ALIASES",
    "PRESET_COLUMN_MAPS",
    "inspect_csv_schema",
]
