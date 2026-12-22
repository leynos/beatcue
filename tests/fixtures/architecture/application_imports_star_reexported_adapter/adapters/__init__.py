"""Fixture adapter package barrel with a star re-export."""

from __future__ import annotations

from .outbound import *  # ruff: ignore[star-import] - intentional star re-export for public API

__all__ = ["StorageAdapter"]  # ruff: ignore[possibly-undefined-name-with-star-import] - explicit public API symbol
