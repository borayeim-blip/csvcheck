"""Bounded, read-only CSV validation that never prints raw cells or headers."""
from __future__ import annotations

import argparse
import csv
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
import io
import json
from pathlib import Path
import re
import sys

MAX_BYTES = 16 * 1024 * 1024
MAX_ROWS = 100_000
MAX_COLUMNS = 1_024
MAX_FIELD = 65_536
MAX_ISSUES = 100
DELIMITERS = {"comma": ",", "tab": "\t", "semicolon": ";", "pipe": "|"}
TYPES = ("text", "integer", "number", "boolean", "date")


class InputError(ValueError):
    """File or configuration cannot be processed."""


@dataclass(frozen=True)
class Issue:
    record: int | None
    line: int
    column: int | None
    code: str
    expected_type: str | None = None


def _valid_type(value: str, kind: str, allow_empty: bool) -> bool:
    if value == "" and allow_empty:
        return True
    if kind == "text":
        return True
    if kind == "integer":
        return bool(re.fullmatch(r"[+-]?[0-9]+", value))
    if kind == "number":
        # Reject whitespace, NaN, infinity and implementation-specific syntax.
        if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value):
            return False
        try:
            return Decimal(value).is_finite()
        except InvalidOperation:
            return False
    if kind == "boolean":
        return value.lower() in ("true", "false")
    if kind == "date":
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            return False
        try:
            date.fromisoformat(value)
            return True
        except ValueError:
            return False
    raise InputError("unsupported type")


def read_local_file(path: Path) -> str:
    try:
        if not path.is_file():
            raise InputError("input must be a regular local file")
        with path.open("rb") as source:
            raw = source.read(MAX_BYTES + 1)
    except OSError as exc:
        raise InputError("could not read the input file") from exc
    if len(raw) > MAX_BYTES:
        raise InputError("input exceeds the 16 MiB size limit")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError("input is not valid UTF-8") from exc


def validate_csv(text: str, *, delimiter: str = ",",
                 required: tuple[str, ...] = (), schema: dict[str, str] | None = None,
                 allow_empty: bool = False) -> dict:
    """Validate one headed CSV document; all issues use only positions and codes."""
    if delimiter not in DELIMITERS.values():
        raise InputError("unsupported delimiter")
    schema = schema or {}
    if any(kind not in TYPES for kind in schema.values()):
        raise InputError("unsupported type")
    issues: list[Issue] = []
    total = 0
    complete = True
    records = 0
    columns = 0

    def add(record: int | None, line: int, column: int | None, code: str, expected_type: str | None = None) -> None:
        nonlocal total
        total += 1
        if len(issues) < MAX_ISSUES:
            issues.append(Issue(record, line, column, code, expected_type))

    def report() -> dict:
        return {"valid": complete and total == 0, "complete": complete,
                "header_columns": columns, "data_records": records,
                "issue_count": total, "issues_truncated": total > len(issues),
                "issues": [asdict(issue) for issue in issues]}

    # Python 3.10's CSV reader rejects NUL before delivering a record; newer
    # versions accept it. Reject the first NUL before parsing on every version.
    # Its physical line is well-defined, but logical record/column are unknown.
    nul = text.find("\x00")
    if nul != -1:
        line = 1 + sum(1 for _ in re.finditer(r"\r\n|\r|\n", text[:nul]))
        add(None, line, None, "nul_character")
        complete = False
        return report()

    previous_limit = csv.field_size_limit(MAX_FIELD)
    try:
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
        try:
            header = next(reader)
        except StopIteration:
            add(1, 1, None, "missing_header")
            return report()
        except csv.Error:
            add(1, 1, None, "malformed_csv_or_field_limit")
            complete = False
            return report()
        columns = len(header)
        if not columns:
            add(1, 1, None, "missing_header")
        if columns > MAX_COLUMNS:
            add(1, 1, None, "column_limit")
            complete = False
            return report()
        positions: dict[str, int] = {}
        duplicates: set[str] = set()
        for i, name in enumerate(header, 1):
            if not name.strip():
                add(1, 1, i, "empty_header")
            if name in positions:
                duplicates.add(name)
                add(1, 1, i, "duplicate_header")
            else:
                positions[name] = i
        for name in dict.fromkeys((*required, *schema)):
            if name not in positions:
                add(1, 1, None, "required_column_missing")
        typed = [(positions[name], kind) for name, kind in schema.items()
                 if name in positions and name not in duplicates]
        while True:
            line = reader.line_num + 1
            record = records + 2
            try:
                row = next(reader)
            except StopIteration:
                break
            except csv.Error:
                add(record, line, None, "malformed_csv_or_field_limit")
                complete = False
                break
            if records >= MAX_ROWS:
                add(record, line, None, "row_limit")
                complete = False
                break
            records += 1
            if len(row) > MAX_COLUMNS:
                add(record, line, None, "column_limit")
                complete = False
                break
            if len(row) != columns:
                add(record, line, None, "wrong_column_count")
            for i, kind in typed:
                if i <= len(row) and not _valid_type(row[i-1], kind, allow_empty):
                    add(record, line, i, "invalid_type", kind)
        return report()
    finally:
        csv.field_size_limit(previous_limit)


def _schema(items: list[str]) -> dict[str, str]:
    result = {}
    for item in items:
        name, sep, kind = item.rpartition("=")
        if not sep or not name.strip() or kind not in TYPES:
            raise InputError("type rules must be COLUMN=TYPE using a supported type")
        if name in result:
            raise InputError("duplicate type rule")
        result[name] = kind
    return result


def main(argv: list[str] | None = None) -> int:
    from . import __version__
    parser = argparse.ArgumentParser(prog="csvcheck", description="Validate a local headed CSV file without exposing data values")
    parser.add_argument("--version", action="version", version=f"csvcheck {__version__}")
    parser.add_argument("file", type=Path)
    parser.add_argument("--delimiter", choices=tuple(DELIMITERS), default="comma")
    parser.add_argument("--require", action="append", default=[], metavar="COLUMN", help="Require an exact header name (repeatable)")
    parser.add_argument("--type", action="append", default=[], metavar="COLUMN=TYPE", help="Validate values in a named column (repeatable)")
    parser.add_argument("--allow-empty", action="store_true", help="Allow blank typed cells")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if len(args.require) + len(args.type) > MAX_COLUMNS:
            raise InputError("too many schema rules")
        if any(not name.strip() or len(name) > MAX_FIELD for name in args.require):
            raise InputError("invalid required-column name")
        schema = _schema(args.type)
        if any(len(name) > MAX_FIELD for name in schema):
            raise InputError("type-rule column name exceeds field limit")
        report = validate_csv(read_local_file(args.file), delimiter=DELIMITERS[args.delimiter],
                              required=tuple(args.require), schema=schema, allow_empty=args.allow_empty)
    except InputError as exc:
        if args.json:
            print(json.dumps({"valid": False, "complete": False, "error": str(exc)}))
        else:
            print(f"Input error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print("VALID" if report["valid"] else ("INVALID" if report["complete"] else "INCOMPLETE"))
        print(f"Header columns: {report['header_columns']} | Data records examined: {report['data_records']} | Issues: {report['issue_count']}")
        for issue in report["issues"]:
            position = f"line {issue['line']}"
            if issue["record"] is not None:
                position = f"record {issue['record']}, {position}"
            if issue["column"] is not None:
                position += f", column {issue['column']}"
            detail = f" (expected {issue['expected_type']})" if issue["expected_type"] else ""
            print(f"{position}: {issue['code']}{detail}")
        if report["issues_truncated"]:
            print(f"Only the first {MAX_ISSUES} issues are displayed.")
    if not report["complete"]:
        return 2
    return 0 if report["valid"] else 1
