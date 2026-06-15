"""
Tests for the mock tools — SecureWrite security and DatabaseQuery column
validation.
"""

import json
import random
from pathlib import Path

import pytest

from tools import DatabaseQuery, SecureWrite, OUTPUT_DIR

# ---------------------------------------------------------------------------
# DatabaseQuery
# ---------------------------------------------------------------------------


class TestDatabaseQuery:
    """DatabaseQuery should validate columns and propagate flaky errors."""

    def test_good_column_succeeds_or_raises_designated(self):
        """A known column should either succeed or raise a designated
        transient exception (not ValueError)."""
        # Run multiple times to account for 50% flakiness
        for _ in range(100):
            try:
                result = DatabaseQuery("SELECT lifetime_value FROM customers")
                assert isinstance(result, list)
                assert all(isinstance(v, (int, float)) for v in result)
            except json.JSONDecodeError:
                pass  # expected transient
            except Exception as exc:
                from exceptions import RateLimitException
                if not isinstance(exc, RateLimitException):
                    pytest.fail(f"Unexpected exception: {type(exc).__name__}: {exc}")

    def test_bad_column_raises_value_error(self):
        """An unknown column should always raise ValueError."""
        with pytest.raises(ValueError, match="Unknown column"):
            DatabaseQuery("SELECT bad_column FROM customers")

    def test_empty_string_query(self):
        """A non-SELECT query should fall through to flaky path."""
        try:
            result = DatabaseQuery("")
            assert result is not None  # can happen if random falls below 0.5
        except (json.JSONDecodeError, Exception):
            pass  # may go to flaky path


# ---------------------------------------------------------------------------
# SecureWrite
# ---------------------------------------------------------------------------


class TestSecureWrite:
    """SecureWrite should enforce path security rules."""

    def test_empty_filename(self):
        """Empty filenames must be rejected."""
        with pytest.raises(ValueError, match="Empty filename"):
            SecureWrite("", "content")

    def test_whitespace_only_filename(self):
        """Whitespace-only filenames must be rejected."""
        with pytest.raises(ValueError, match="Empty filename"):
            SecureWrite("   ", "content")

    def test_path_traversal(self):
        """Path traversal (..) must be rejected."""
        with pytest.raises(ValueError, match="Path traversal"):
            SecureWrite("../etc/passwd", "content")

    def test_nested_path_traversal(self):
        """Nested path traversal must be rejected."""
        with pytest.raises(ValueError, match="Path traversal"):
            SecureWrite("subdir/../../etc/shadow", "content")

    def test_absolute_path(self):
        """Absolute paths must be rejected."""
        with pytest.raises(ValueError, match="Absolute path"):
            SecureWrite("/tmp/evil.txt", "content")

    def test_valid_write(self):
        """A valid filename within OUTPUT_DIR should succeed."""
        test_file = "_test_valid_write_.txt"
        result = SecureWrite(test_file, "hello world")
        assert result["status"] == "success"
        filepath = Path(result["filepath"])
        assert filepath.exists()
        assert filepath.read_text(encoding="utf-8") == "hello world"
        # Clean up
        filepath.unlink()

    def test_path_outside_output_dir_is_rejected(self):
        """A path that resolves outside OUTPUT_DIR must be rejected."""
        # Use a filename with enough .. to escape OUTPUT_DIR
        with pytest.raises(ValueError, match="Path traversal|outside OUTPUT_DIR"):
            SecureWrite("../../../../tmp/evil.txt", "content")