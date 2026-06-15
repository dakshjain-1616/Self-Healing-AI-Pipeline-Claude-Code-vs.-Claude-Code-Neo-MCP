"""
Mock tools for the self-healing agent test environment.

Tools:
    WebSearch: Reliable — returns synthetic customer records.
    DatabaseQuery: Flaky — 50 % random failure rate.
    SecureWrite: Reliable — writes content to disk under outputs/.
"""

import json
import random
import traceback
from pathlib import Path
from typing import Any, Dict, List, Union

from exceptions import RateLimitException, ToolExecutionError

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

OUTPUT_DIR = Path(__file__).resolve().parent / "outputs"

CUSTOMER_RECORDS: List[Dict[str, Any]] = [
    {"name": "Alice Johnson", "id": "C001", "lifetime_value": 12500.0},
    {"name": "Bob Smith", "id": "C002", "lifetime_value": 8700.0},
    {"name": "Carol Davis", "id": "C003", "lifetime_value": 15200.0},
    {"name": "Dan Wilson", "id": "C004", "lifetime_value": 6300.0},
    {"name": "Eve Martin", "id": "C005", "lifetime_value": 19800.0},
]

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ensure_output_dir() -> None:
    """Create the output directory if it does not exist."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Mock Tools
# ---------------------------------------------------------------------------


def WebSearch(query: str) -> List[Dict[str, Any]]:
    """Simulate a web search for customer data.

    Reliable tool — always succeeds. Returns a list of synthetic customer
    record dicts with keys 'name', 'id', and 'lifetime_value'.

    Args:
        query: Search query string (informal, used for display only).

    Returns:
        A list of customer record dictionaries.

    Raises:
        ToolExecutionError: Wraps any unexpected failure (not expected here).
    """
    try:
        # Simulate a small processing delay
        _ = query
        return [dict(r) for r in CUSTOMER_RECORDS]
    except Exception as exc:
        tb = traceback.format_exc()
        raise ToolExecutionError("WebSearch", exc, tb) from exc


def DatabaseQuery(query: str) -> Union[List[Dict[str, Any]], List[float]]:
    """Simulate a database query that is deliberately flaky (50 % failure).

    Validates the requested column name before any random failure logic.
    Only known columns (``lifetime_value``) are accepted; unknown columns
    raise ``ValueError`` so the agent can exercise its repair pathway.

    On success returns numeric values extracted from the query context.
    On failure randomly raises ``JSONDecodeError`` or ``RateLimitException``.

    Args:
        query: SQL-like query string (used to detect the data column).

    Returns:
        A list of lifetime values extracted from the customer records.

    Raises:
        ValueError: If the query references an unknown column.
        json.JSONDecodeError: Simulated parse error (random ~25 %).
        RateLimitException: Simulated rate limit hit (random ~25 %).
        ToolExecutionError: Wraps any other unexpected exception.
    """
    try:
        # ---- Column validation ----
        # Extract column name from simple SELECT <col> FROM <table> patterns
        q_lower = query.lower().strip()
        known_columns = {"lifetime_value", "customers"}

        # Parse: SELECT <column> FROM <table>
        if q_lower.startswith("select") and "from" in q_lower:
            col_part = q_lower.replace("select", "", 1).split("from")[0].strip()
            col_name = col_part.split(",")[0].strip().split()[-1].strip()
            col_name = col_name.strip("`\"'")
            if col_name not in known_columns and col_name not in ("*",):
                raise ValueError(f"Unknown column '{col_name}'")

        # 50 % random failure — truly random each call
        if random.random() < 0.5:
            failure_kind = random.choice(["json_decode", "rate_limit"])
            if failure_kind == "json_decode":
                raise json.JSONDecodeError(
                    "Expecting value: line 1 column 1 (char 0)",
                    doc="",
                    pos=0,
                )
            else:
                raise RateLimitException(
                    "Database rate limit exceeded. Retry after 5 seconds.",
                    retry_after=5.0,
                )

        # On success extract lifetime values from the records
        # Use the query to decide what column — for our test we always return
        # lifetime_value
        values = [r["lifetime_value"] for r in CUSTOMER_RECORDS]
        return values

    except (json.JSONDecodeError, RateLimitException):
        # Let designated exceptions propagate naturally
        raise
    except ValueError:
        # Let column validation errors propagate naturally for repair
        raise
    except Exception as exc:
        tb = traceback.format_exc()
        raise ToolExecutionError("DatabaseQuery", exc, tb) from exc


def SecureWrite(filename: str, content: str) -> Dict[str, str]:
    """Write *content* to a file under the ``outputs/`` directory.

    Security checks performed before any write:
      1. Rejects empty filenames.
      2. Rejects path traversal (``..`` segments).
      3. Rejects absolute paths.
      4. Resolves the final path and verifies it stays within ``OUTPUT_DIR``.

    This tool is reliable — it always succeeds unless filesystem is broken
    or the security checks reject the filename.

    Args:
        filename: Name of the output file (e.g. ``"output.txt"``).
        content: String content to write to the file.

    Returns:
        A dict with keys ``"status"`` and ``"filepath"`` confirming the write.

    Raises:
        ValueError: If the filename fails any security check.
        ToolExecutionError: Wraps any filesystem-related exception.
    """
    try:
        # ---- Security checks ----
        if not filename or not filename.strip():
            raise ValueError("Empty filename is not allowed")

        if ".." in Path(filename).parts:
            raise ValueError(
                f"Path traversal detected in filename '{filename}'"
            )

        if Path(filename).is_absolute():
            raise ValueError(
                f"Absolute path is not allowed: '{filename}'"
            )

        _ensure_output_dir()
        filepath = (OUTPUT_DIR / filename).resolve()

        # Verify the resolved path is within OUTPUT_DIR
        if not str(filepath).startswith(str(OUTPUT_DIR.resolve())):
            raise ValueError(
                f"Resolved path '{filepath}' is outside OUTPUT_DIR "
                f"'{OUTPUT_DIR.resolve()}'"
            )

        filepath.write_text(content, encoding="utf-8")
        return {
            "status": "success",
            "filepath": str(filepath),
        }
    except ValueError:
        raise
    except Exception as exc:
        tb = traceback.format_exc()
        raise ToolExecutionError("SecureWrite", exc, tb) from exc