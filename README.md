# CSVCheck

**Validate data files before importing them.** CSVCheck is a small Python 3.10+ CLI that validates local headed CSV files without displaying their contents. No runtime dependencies, uploads, edits, or network access.

## Install

After the repository is published:

```bash
python -m pip install git+https://github.com/borayeim-blip/csvcheck.git
csvcheck --version
```

From a local checkout, run `python -m pip install .` or invoke `python -m csvcheck`.

## Quick start

Example CSV (save as `example.csv`):

```csv
id,name,active,joined
1,Alice,true,2027-01-01
2,"Bob, Jr.",false,2027-02-28
```

```bash
csvcheck example.csv
csvcheck example.csv --require id --require name --type id=integer --type active=boolean --type joined=date
csvcheck example.csv --type id=integer --json
csvcheck export.tsv --delimiter tab
```

### Validation rules

- UTF-8 input, optionally with BOM; first CSV record is the header.
- Python's strict CSV reader supports standard double quoting, doubled quotes, line breaks in quoted fields, CRLF and custom delimiters: comma, tab, semicolon or pipe. This is not canonical reserialization or a strict RFC 4180 conformance checker.
- Empty/whitespace-only and duplicate headers, record width mismatches, NUL characters, malformed CSV and missing required columns are reported. Header names match exactly and case-sensitively.
- `--require COLUMN` and `--type COLUMN=TYPE` can be repeated. A type rule also requires that column to exist; duplicated header names are rejected and not ambiguously type-checked.
- Header-only files are permitted; blank physical records are validated rather than silently ignored.

| Type | Accepted values |
| --- | --- |
| text | Any string, including empty |
| integer | ASCII digits with optional + or - |
| number | Finite decimal/scientific numeric syntax; no NaN/infinity |
| boolean | true/false, case-insensitive |
| date | Calendar-valid YYYY-MM-DD |

Typed cells are not trimmed. `--allow-empty` permits exactly empty cells for all types.

### Privacy and limits

Output includes issue codes, one-based record numbers (header = 1), starting physical line numbers (multiline records may span lines), one-based column positions where applicable, and expected types. The first NUL character is rejected before CSV parsing on all Python versions: its actual physical line is reported, record and column are unknown (JSON null), no rows or headers are examined, and the report is incomplete. Raw header names, cell values, and parser exception details are not emitted. Missing named columns have no position; commands supplied by the caller already identify the schema. The tool never changes a file. This is validation, not sanitization or spreadsheet formula neutralization; avoid executing untrusted spreadsheet cells.

Limits: 16 MiB file, 100,000 data records, 1,024 columns, 65,536 characters per field, and 100 displayed issue records. The total detected issue count is retained; validation stops on fatal parsing errors or input bounds and marks the report incomplete. CSV parsing uses a bounded in-memory read rather than streaming; ordinary file arguments are intended, not device paths or pipes.

| Exit code | Meaning |
| --- | --- |
| 0 | Validation finished, no issues |
| 1 | Validation finished with structural/schema issues |
| 2 | Invalid CLI/file/configuration or incomplete validation (including NUL, malformed CSV and bounds) |

`--json` emits a structured report. Argparse errors retain normal CLI diagnostics.

## Development

```bash
python -m pip install .
python -m unittest discover -s tests -v
```

CI tests Windows, Ubuntu, and macOS on Python 3.10 and 3.13.

MIT — YEIM BORA.
