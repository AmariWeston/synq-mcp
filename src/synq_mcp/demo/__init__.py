"""Bundled 100% synthetic demo dataset for synq-mcp."""

from pathlib import Path

DEMO_CSV_PATH = Path(__file__).parent / "demo_studio.csv"
DEMO_AS_OF_ISO = "2026-10-15T12:00:00Z"

__all__ = ["DEMO_CSV_PATH", "DEMO_AS_OF_ISO"]
