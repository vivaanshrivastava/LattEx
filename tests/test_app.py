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
    render_graph_latex,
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
            "title: Annual results\nsort by year descending\ninclude only columns: name, year",
            headers,
            {"fields": headers},
        )
        self.assertEqual(options["title"], "Annual results")
        self.assertEqual(options["sort_direction"], "desc")
        self.assertEqual(options["fields"], ["name", "year"])
        self.assertEqual(len(applied), 3)

    def test_unknown_instruction_is_reported(self):
        with self.assertRaisesRegex(InputError, "Could not apply instruction"):
            apply_instructions("make it sparkle", ["name"], {})

    def test_render_outputs_only_table_environment_with_booktabs(self):
        table = render_latex(
            "R&D_50%",
            ["name"],
            [{"name": "A&B #1"}],
        )
        self.assertTrue(table.startswith(r"\begin{table}"))
        self.assertTrue(table.rstrip().endswith(r"\end{table}"))
        self.assertIn(r"\caption{R\&D\_50\%}", table)
        self.assertIn(r"A\&B \#1", table)
        self.assertIn(r"\begin{tabular}{l}", table)
        self.assertIn(r"\toprule", table)
        self.assertIn(r"\midrule", table)
        self.assertIn(r"\bottomrule", table)
        self.assertIn(r"\caption{R\&D\_50\%}", table)
        self.assertIn(r"\label{tab:formatted-data}", table)
        self.assertIn("% requires: booktabs", table)
        self.assertIn(r"line one\newline{}line two", render_latex(
            "Text", ["name"], [{"name": "line one\r\nline two"}]
        ))
        for forbidden in (
            r"\documentclass",
            r"\usepackage",
            r"\begin{document}",
            r"\end{document}",
            r"\begin{longtable}",
            "```",
        ):
            self.assertNotIn(forbidden, table)

    def test_export_database_stores_only_generated_document_metadata(self):
        source = "name,secret\nAda,never-store-this-source"
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Path(temp_dir) / "exports.sqlite3"
            result = generate_document(
                {
                    "source": source,
                    "format": "csv",
                    "output_type": "table",
                    "options": {"fields": ["secret", "name"]},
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
            self.assertLess(
                result["tex"].index(r"\textbf{secret}"),
                result["tex"].index(r"\textbf{name}"),
            )
            self.assertEqual(result["output_count"], 1)

    def test_generation_requires_explicit_table_or_graph_choice(self):
        with self.assertRaisesRegex(InputError, "graph or a table first"):
            generate_document({"source": "name\nAda", "format": "csv"})

    def test_generation_requires_table_columns(self):
        with self.assertRaisesRegex(InputError, "columns in the order"):
            generate_document({
                "source": "name\nAda",
                "format": "csv",
                "output_type": "table",
                "options": {},
            })

    def test_graph_generation_uses_explicit_axes_units_type_and_input_points(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            result = generate_document(
                {
                    "source": "month,temperature\n1,18.5\n2,20\n",
                    "format": "csv",
                    "output_type": "graph",
                    "confirm_points": True,
                    "options": {
                        "x_field": "month",
                        "y_field": "temperature",
                        "y_units": "°C",
                        "graph_type": "line",
                    },
                },
                Path(temp_dir) / "graph.sqlite3",
            )
        self.assertIn("% requires: pgfplots", result["tex"])
        self.assertIn(r"xlabel={month}", result["tex"])
        self.assertIn(r"ylabel={temperature (°C)}", result["tex"])
        self.assertIn(r"\addplot+[thick,mark=*] coordinates {(1,18.5) (2,20)};", result["tex"])
        self.assertEqual(result["output_count"], 2)

    def test_graph_output_is_only_figure_environment_and_preserves_numeric_text(self):
        graph = render_graph_latex(
            "Exact values", "x", "y", "unitless", "scatter",
            [{"x": "+01.00", "y": "2.5000e+1"}],
        )
        self.assertTrue(graph.startswith(r"\begin{figure}"))
        self.assertTrue(graph.rstrip().endswith(r"\end{figure}"))
        self.assertIn(r"\addplot+[only marks,mark=*] coordinates {(+01.00,2.5000e+1)};", graph)
        self.assertIn(r"\caption{Exact values}", graph)
        self.assertIn(r"\label{fig:formatted-data}", graph)
        self.assertIn("% requires: pgfplots", graph)
        for forbidden in (
            r"\documentclass",
            r"\usepackage",
            r"\begin{document}",
            r"\end{document}",
            "```",
        ):
            self.assertNotIn(forbidden, graph)

    def test_graph_requires_axes_units_type_and_explicit_data_confirmation(self):
        base = {
            "source": "month,temperature\n1,18.5\n",
            "format": "csv",
            "output_type": "graph",
            "options": {
                "x_field": "month",
                "y_field": "temperature",
                "y_units": "°C",
                "graph_type": "scatter",
            },
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            with self.assertRaisesRegex(InputError, "Confirm"):
                generate_document(base, Path(temp_dir) / "first.sqlite3")
            confirmed = {**base, "confirm_points": True}
            confirmed["options"] = {**base["options"], "y_units": ""}
            with self.assertRaisesRegex(InputError, "y-axis units"):
                generate_document(confirmed, Path(temp_dir) / "second.sqlite3")
            confirmed["source"] = "month,temperature\n1,not-a-number\n"
            confirmed["options"] = base["options"]
            with self.assertRaisesRegex(InputError, "numeric values"):
                generate_document(confirmed, Path(temp_dir) / "third.sqlite3")

    def test_bar_graph_uses_source_values_as_tick_labels(self):
        graph = render_graph_latex(
            "Scores",
            "team",
            "score",
            "points",
            "bar",
            [{"team": "A&B", "score": "5"}, {"team": "C", "score": "8"}],
        )
        self.assertIn("ybar,bar width=0.7", graph)
        self.assertIn(r"xticklabels={{A\&B},{C}}", graph)
        self.assertIn(r"coordinates {(1,5) (2,8)}", graph)


if __name__ == "__main__":
    unittest.main()
