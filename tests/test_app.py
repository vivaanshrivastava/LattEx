import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from app import (
    InputError,
    apply_instructions,
    generate_document,
    parse_source,
    query_rows,
    render_latex,
)


class ParseSourceTests(unittest.TestCase):
    def test_parses_csv_with_trimmed_headers(self):
        headers, rows = parse_source(" name , score \nAda,98\n", "csv")
        self.assertEqual(headers, ["name", "score"])
        self.assertEqual(rows, [{"name": "Ada", "score": "98"}])

    def test_preserves_cell_whitespace_as_source_data(self):
        _, rows = parse_source("name\n Ada \n", "csv")
        self.assertEqual(rows, [{"name": " Ada "}])

    def test_rejects_duplicate_csv_headers(self):
        with self.assertRaisesRegex(InputError, "unique"):
            parse_source("name,name\nAda,Byron\n", "csv")

    def test_parses_json_objects_and_nested_values(self):
        headers, rows = parse_source('[{"name":"Ada","extra":{"x":1}},{"name":"Grace"}]', "json")
        self.assertEqual(headers, ["name", "extra"])
        self.assertEqual(rows[0]["extra"], '{"x": 1}')
        self.assertEqual(rows[1]["extra"], "")

    def test_rejects_invalid_shapes_and_empty_source(self):
        for source, data_format in [
            ("", "csv"),
            ("[]", "json"),
            ('["not an object"]', "json"),
            ("a,b\n1,2,3", "csv"),
        ]:
            with self.subTest(source=source, data_format=data_format):
                with self.assertRaises(InputError):
                    parse_source(source, data_format)

    def test_plain_text_becomes_one_field_per_line(self):
        self.assertEqual(
            parse_source("first\nsecond", "text"),
            (["Text"], [{"Text": "first"}, {"Text": "second"}]),
        )


class QueryTests(unittest.TestCase):
    def setUp(self):
        self.headers, self.rows = parse_source(
            "name,group\nAda,Math\nAl,Math\nBob,Arts\n", "csv"
        )

    def test_literal_filter_is_parameterized_and_case_insensitive(self):
        result = query_rows(self.headers, self.rows, self.headers, "name", "%")
        self.assertEqual(result, [])
        result = query_rows(self.headers, self.rows, self.headers, "group", "mAtH")
        self.assertEqual([row["name"] for row in result], ["Ada", "Al"])

    def test_sql_injection_like_text_is_treated_as_data(self):
        result = query_rows(
            self.headers, self.rows, self.headers, "name", "' OR 1=1 --"
        )
        self.assertEqual(result, [])

    def test_sorting_selection_and_limit(self):
        original_rows = [dict(row) for row in self.rows]
        result = query_rows(
            self.headers, self.rows, ["name"], sort_field="name", sort_direction="desc", limit=2
        )
        self.assertEqual(result, [{"name": "Bob"}, {"name": "Al"}])
        self.assertEqual(self.rows, original_rows)


class InstructionAndLatexTests(unittest.TestCase):
    def test_instructions_apply_multiple_format_changes(self):
        headers = ["name", "year", "score"]
        options, applied = apply_instructions(
            "title: Annual results\nsort by year descending\ninclude only columns: name, year\nlandscape\nfont size 10pt",
            headers,
            {"fields": headers},
        )
        self.assertEqual(options["title"], "Annual results")
        self.assertEqual(options["sort_direction"], "desc")
        self.assertEqual(options["fields"], ["name", "year"])
        self.assertEqual(options["orientation"], "landscape")
        self.assertEqual(options["font_size"], 10)
        self.assertEqual(len(applied), 5)

    def test_unknown_instruction_is_reported(self):
        with self.assertRaisesRegex(InputError, "Could not apply instruction"):
            apply_instructions("make it sparkle", ["name"], {})

    def test_render_escapes_tex_and_outputs_table_or_list(self):
        table = render_latex(
            "R&D_50%",
            ["name"],
            [{"name": "A&B #1"}],
        )
        self.assertIn(r"\title{R\&D\_50\%}", table)
        self.assertIn(r"A\&B \#1", table)
        self.assertIn(r"\begin{longtable}", table)
        listing = render_latex("Items", ["name"], [{"name": "Ada"}], layout="list")
        self.assertIn(r"\begin{itemize}", listing)

    def test_export_database_stores_only_generated_document_metadata(self):
        source = "name,secret\nAda,never-store-this-source"
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Path(temp_dir) / "exports.sqlite3"
            result = generate_document(
                {
                    "source": source,
                    "format": "csv",
                    "options": {"fields": ["name", "secret"]},
                },
                database,
            )
            connection = sqlite3.connect(database)
            try:
                columns = [row[1] for row in connection.execute("PRAGMA table_info(exports)")]
                stored_values = json.dumps(connection.execute("SELECT * FROM exports").fetchall())
            finally:
                connection.close()
            self.assertEqual(
                columns,
                ["id", "created_at", "filename", "character_count", "content_sha256"],
            )
            self.assertNotIn("never-store-this-source", stored_values)
            self.assertIn("never-store-this-source", result["tex"])
            self.assertEqual(result["output_count"], 1)


if __name__ == "__main__":
    unittest.main()
