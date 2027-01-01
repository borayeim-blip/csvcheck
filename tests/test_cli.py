from contextlib import redirect_stdout, redirect_stderr
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from csvcheck.cli import InputError, main, read_local_file, validate_csv


class ValidationTests(unittest.TestCase):
    def test_valid_quoted_multiline_crlf(self):
        data = 'id,name,active\r\n1,"Alice, Jr.",TRUE\r\n2,"escaped ""quote""\r\nline",false\r\n'
        result = validate_csv(data, schema={"id": "integer", "active": "boolean"})
        self.assertTrue(result["valid"])
        self.assertEqual(result["data_records"], 2)

    def test_line_and_record_numbers(self):
        result = validate_csv('id,name\n1,"two\nlines"\nsecret,bob\n', schema={"id": "integer"})
        self.assertEqual(result["issues"][0], {"record": 3, "line": 4, "column": 1, "code": "invalid_type", "expected_type": "integer"})
        self.assertNotIn("secret", json.dumps(result))

    def test_headers_and_missing_schema(self):
        result = validate_csv('id,id, ,x\n1,2,3,4\n', required=("absent",), schema={"id": "date"})
        self.assertEqual([x["code"] for x in result["issues"]], ["duplicate_header", "empty_header", "required_column_missing"])
        self.assertNotIn("absent", json.dumps(result))

    def test_empty_and_header_only(self):
        self.assertEqual(validate_csv("")["issues"][0]["code"], "missing_header")
        self.assertTrue(validate_csv("id,name\n")["valid"])

    def test_width_and_blank_records(self):
        result = validate_csv("a,b\n1\n\n1,2,3\n")
        self.assertEqual(result["data_records"], 3)
        self.assertEqual(result["issue_count"], 3)
        self.assertTrue(result["complete"])

    def test_types(self):
        schema = {"i": "integer", "n": "number", "b": "boolean", "d": "date", "t": "text"}
        good = validate_csv("i,n,b,d,t\n-1,+.5e-3,False,2028-02-29,\n", schema=schema)
        self.assertTrue(good["valid"])
        bad = validate_csv("i,n,b,d,t\n1.0,NaN,yes,2027-02-29,private\n", schema=schema)
        self.assertEqual(bad["issue_count"], 4)
        self.assertNotIn("private", json.dumps(bad))

    def test_empty_typed(self):
        self.assertFalse(validate_csv("a,b\n,\n", schema={"a": "integer"})["valid"])
        self.assertTrue(validate_csv("a,b\n,\n", schema={"a": "integer"}, allow_empty=True)["valid"])

    def test_no_trim(self):
        self.assertFalse(validate_csv("a\n 42\n", schema={"a": "integer"})["valid"])

    def test_alternate_delimiter(self):
        self.assertTrue(validate_csv('a\tb\n"test\tquoted"\t42\n', delimiter="\t", schema={"b": "integer"})["valid"])

    def test_malformed_csv(self):
        result = validate_csv('name\n"secret\n')
        self.assertFalse(result["complete"])
        self.assertEqual(result["issues"][0]["code"], "malformed_csv_or_field_limit")
        self.assertNotIn("secret", json.dumps(result))

    def test_nul(self):
        cases = [
            ("secret\x00header\n1", 1),
            ("a\nsecret\x00cell\n", 2),
            ('a,b\r\n1,"secret\r\ncell\x00"\r\n', 3),
            ('a\r"secret\rnext\x00"\n', 3),
            ("a\nsecret\x00cell\nnext\x00", 2),
        ]
        for data, line in cases:
            with self.subTest(line=line), patch("csvcheck.cli.csv.reader", side_effect=AssertionError("NUL input must not reach the reader")):
                result = validate_csv(data)
                self.assertFalse(result["valid"])
                self.assertFalse(result["complete"])
                self.assertEqual(result["data_records"], 0)
                self.assertEqual(result["header_columns"], 0)
                self.assertEqual(result["issue_count"], 1)
                self.assertEqual(result["issues"], [{
                    "record": None, "line": line, "column": None,
                    "code": "nul_character", "expected_type": None,
                }])
                self.assertNotIn("secret", json.dumps(result))

    def test_limits(self):
        old = csv.field_size_limit()
        with patch("csvcheck.cli.MAX_FIELD", 4):
            result = validate_csv("a\n12345\n")
            self.assertFalse(result["complete"])
        self.assertEqual(csv.field_size_limit(), old)
        with patch("csvcheck.cli.MAX_ROWS", 2):
            self.assertEqual(validate_csv("a\n1\n2\n")["data_records"], 2)
            report = validate_csv("a\n1\n2\n3\n")
            self.assertFalse(report["complete"])
            self.assertEqual(report["issues"][-1]["code"], "row_limit")
        with patch("csvcheck.cli.MAX_COLUMNS", 2):
            self.assertFalse(validate_csv("a,b,c\n")["complete"])

    def test_issue_truncation(self):
        with patch("csvcheck.cli.MAX_ISSUES", 2):
            report = validate_csv("a,b\n1\n2\n3\n")
        self.assertEqual(report["issue_count"], 3)
        self.assertEqual(len(report["issues"]), 2)
        self.assertTrue(report["issues_truncated"])


class FileAndCLITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "fixture.csv"

    def run_cli(self, args, code):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main([str(self.path), *args, "--json"]), code)
        return json.loads(out.getvalue())

    def test_bom_and_json(self):
        self.path.write_bytes(b"\xef\xbb\xbfid,name\r\n1,secret\r\n")
        result = self.run_cli(["--type", "id=integer"], 0)
        self.assertTrue(result["valid"])
        self.assertNotIn("secret", json.dumps(result))

    def test_invalid_and_malformed_exits(self):
        self.path.write_text("id\nprivate\n", encoding="utf-8")
        self.assertEqual(self.run_cli(["--type", "id=integer"], 1)["issue_count"], 1)
        self.path.write_text('id\n"private\n', encoding="utf-8")
        self.assertFalse(self.run_cli([], 2)["complete"])

    def test_nul_cli_incomplete_and_position(self):
        self.path.write_bytes(b"secret\r\n\x00cell\r\n")
        result = self.run_cli([], 2)
        self.assertFalse(result["complete"])
        self.assertEqual(result["issues"][0]["line"], 2)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main([str(self.path)]), 2)
        output = out.getvalue()
        self.assertIn("INCOMPLETE", output)
        self.assertIn("line 2: nul_character", output)
        self.assertNotIn("record None", output)
        self.assertNotIn("secret", output)

    def test_schema_configuration(self):
        self.path.write_text("id\n1\n", encoding="utf-8")
        self.assertFalse(self.run_cli(["--type", "id=wrong"], 2)["complete"])
        self.assertFalse(self.run_cli(["--type", "id=text", "--type", "id=integer"], 2)["complete"])

    def test_invalid_file_and_encoding(self):
        self.assertFalse(self.run_cli([], 2)["complete"])
        self.path.write_bytes(b"\xff")
        self.assertFalse(self.run_cli([], 2)["complete"])

    def test_size_bound(self):
        self.path.write_bytes(b"a\n123456789\n")
        with patch("csvcheck.cli.MAX_BYTES", 4), self.assertRaises(InputError):
            read_local_file(self.path)


if __name__ == "__main__":
    unittest.main()
