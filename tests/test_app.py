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
        self.assertTrue(table.startswith("% requires: booktabs"))
        self.assertIn(r"\begin{table}", table)
        self.assertTrue(table.rstrip().endswith(r"\end{table}"))
        self.assertIn(r"\caption{R\&D\_50\%}", table)
        self.assertIn(r"A\&B \#1", table)
        self.assertIn(r"\begin{tabular}{l}", table)
        self.assertIn(r"\toprule", table)
        self.assertIn(r"\midrule", table)
        self.assertIn(r"\bottomrule", table)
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
            r"\hline",
            "|",
            "```",
        ):
            self.assertNotIn(forbidden, table)

    def test_numeric_table_uses_plain_tabular_and_s_columns(self):
        table = render_latex(
            "Measurements",
            ["Mass", "Temperature"],
            [{"Mass": "1.20", "Temperature": "-10.5"}, {"Mass": "12.34", "Temperature": "2.0"}],
        )
        self.assertIn(r"\small", table)
        self.assertIn(r"\setlength{\tabcolsep}{5pt}", table)
        self.assertIn(r"\renewcommand{\arraystretch}{1.1}", table)
        self.assertIn(r"\vspace{6pt}", table)
        self.assertIn(
            r"\begin{tabular}{{S[table-format=2.2]}{S[table-format=+2.1]}}",
            table,
        )
        self.assertNotIn("tabularx", table)
        self.assertIn("% requires: booktabs, siunitx", table)
        self.assertIn("-10.5", table)
        self.assertNotIn("|", table)
        self.assertNotIn(r"\hline", table)

    def test_table_size_metrics_and_tabularx_widths(self):
        expected = {
            "small": (r"\footnotesize", "3pt", "1.0", r"\begin{tabularx}{0.8\textwidth}"),
            "medium": (r"\small", "5pt", "1.1", r"\begin{tabularx}{0.9\textwidth}"),
            "large": (r"\normalsize", "8pt", "1.2", r"\begin{tabularx}{\textwidth}"),
        }
        rows = [{"Notes": "A long description that is deliberately wide enough to wrap."}]
        for table_size, (font, colsep, stretch, width) in expected.items():
            with self.subTest(table_size=table_size):
                table = render_latex("Notes", ["Notes"], rows, table_size=table_size)
                self.assertIn(font, table)
                self.assertIn(rf"\setlength{{\tabcolsep}}{{{colsep}}}", table)
                self.assertIn(rf"\renewcommand{{\arraystretch}}{{{stretch}}}", table)
                self.assertIn(width, table)
                self.assertLess(table.index(font), table.index(r"\caption"))
                self.assertLess(table.index(r"\centering"), table.index(font))
                self.assertLess(table.index(r"\caption"), table.index(r"\vspace{6pt}"))
                self.assertLess(table.index(r"\vspace{6pt}"), table.index(r"\begin{tabularx}"))
        medium = render_latex("Title", ["value"], [{"value": "1"}], table_size="any")
        self.assertIn(r"\small", medium)

    def test_table_size_required_by_generation_and_any_maps_to_medium(self):
        base = {
            "source": "value\n1\n",
            "format": "csv",
            "output_type": "table",
            "options": {"fields": ["value"]},
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            with self.assertRaisesRegex(InputError, "Choose a table size"):
                generate_document(base, Path(temp_dir) / "missing-size.sqlite3")
            any_result = generate_document(
                {**base, "options": {**base["options"], "table_size": "any"}},
                Path(temp_dir) / "any.sqlite3",
            )
            medium_result = generate_document(
                {**base, "options": {**base["options"], "table_size": "medium"}},
                Path(temp_dir) / "medium.sqlite3",
            )
        self.assertEqual(any_result["tex"], medium_result["tex"])

    def test_invalid_table_size_is_rejected(self):
        with self.assertRaisesRegex(InputError, "Choose a table size"):
            render_latex("Title", ["value"], [{"value": "1"}], table_size="extra-large")

    def test_wide_numeric_table_uses_resizebox_only_as_last_resort(self):
        headers = [f"measurement {index}" for index in range(8)]
        rows = [{header: "123456789.123456" for header in headers}]
        table = render_latex("Wide measurements", headers, rows, table_size="small")
        self.assertIn("% requires: booktabs, siunitx, graphicx", table)
        self.assertIn(r"\resizebox{\textwidth}{!}{%", table)
        self.assertIn(r"\end{tabular}", table)
        self.assertLess(table.index(r"\end{tabular}"), table.index("\n}\n\\end{table}"))

    def test_unfittable_short_text_table_is_rejected_instead_of_overflowing(self):
        headers = [f"record {index}" for index in range(8)]
        rows = [{header: "a very long unwrapped identifier" for header in headers}]
        with self.assertRaisesRegex(InputError, "do not fit at Small size"):
            render_latex("Wide labels", headers, rows, table_size="small")

    def test_uncertainties_use_two_decimal_aligned_s_columns_and_explicit_units(self):
        table = render_latex(
            "Mass",
            ["Mass"],
            [{"Mass": "12.34 ± 0.56"}, {"Mass": "9.10 +/- 0.20"}],
            {"Mass": r"\kilo\gram"},
        )
        self.assertIn(
            r"\begin{tabular}{{S[table-format=2.2]}@{\,\(\pm\)\,}{S[table-format=1.2]}}",
            table,
        )
        self.assertIn(r"\si{\kilo\gram}", table)
        self.assertIn(r"\multicolumn{2}{c}", table)
        self.assertIn(r"\shortstack{Mass\\(\si{\kilo\gram})}", table)
        self.assertIn("12.34 & 0.56", table)
        self.assertIn("9.10 & 0.20", table)
        self.assertNotIn(r"\si{", render_latex("Mass", ["Mass"], [{"Mass": "2.0"}]))

    def test_short_long_text_uses_tabularx_and_wrapped_columns(self):
        table = render_latex(
            "Notes",
            ["ID", "Description", "Score"],
            [{"ID": "A1", "Description": "A sufficiently long description that needs a wrapped flexible width.",
              "Score": "12.5"}],
        )
        self.assertIn(r"\begin{tabularx}{0.9\textwidth}", table)
        self.assertIn(r"l>{\raggedright\arraybackslash}X{S[table-format=2.1]}", table)
        self.assertIn(r"{S[table-format=2.1]}", table)
        self.assertIn("% requires: booktabs, siunitx, array, tabularx", table)
        self.assertNotIn("|", table)
        self.assertNotIn(r"\hline", table)

    def test_long_numeric_table_uses_longtable_without_float_and_repeated_headers(self):
        rows = [{"value": str(index)} for index in range(50)]
        table = render_latex("Long numeric table", ["value"], rows, table_size="large")
        self.assertTrue(table.startswith("% requires: booktabs, siunitx, longtable"))
        self.assertIn(r"\begin{longtable}", table)
        self.assertIn(r"\normalsize", table)
        self.assertIn(r"\setlength{\tabcolsep}{8pt}", table)
        self.assertIn(r"\renewcommand{\arraystretch}{1.2}", table)
        self.assertIn("% requires: booktabs, siunitx, longtable", table)
        self.assertIn(r"\endfirsthead", table)
        self.assertIn(r"\endhead", table)
        self.assertIn(r"\toprule", table)
        self.assertIn(r"\midrule", table)
        self.assertIn(r"\bottomrule", table)
        self.assertNotIn(r"\begin{table}", table)
        self.assertNotIn(r"\end{table}", table)

    def test_long_text_table_uses_xltabular_not_longtable_inside_float(self):
        rows = [
            {"description": f"Row {index} with enough long explanatory text that wraps across the page."}
            for index in range(50)
        ]
        table = render_latex("Long notes", ["description"], rows)
        self.assertTrue(table.startswith("% requires: booktabs, siunitx, array, xltabular"))
        self.assertIn(r"\begin{xltabular}{0.9\textwidth}", table)
        self.assertIn("% requires: booktabs, siunitx, array, xltabular", table)
        self.assertIn(r">{\raggedright\arraybackslash}X", table)
        self.assertIn(r"\endfirsthead", table)
        self.assertIn(r"\endhead", table)
        self.assertNotIn(r"\begin{table}", table)
        self.assertNotIn(r"\begin{longtable}", table)

    def test_rejects_invalid_or_invented_unit_macros(self):
        with self.assertRaisesRegex(InputError, "recognized siunitx"):
            render_latex("Data", ["Mass"], [{"Mass": "2.0"}], {"Mass": r"\unknownunit"})
        with self.assertRaisesRegex(InputError, "valid siunitx"):
            render_latex(
                "Data", ["Mass"], [{"Mass": "2.0"}], {"Mass": r"\kilo}{\input"}
            )

    def test_explicit_units_flow_through_table_generation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            result = generate_document(
                {
                    "source": "Mass\n2.5\n",
                    "format": "csv",
                    "output_type": "table",
                    "options": {
                        "fields": ["Mass"],
                        "units": {"Mass": r"\kilo\gram"},
                        "table_size": "small",
                    },
                },
                Path(temp_dir) / "units.sqlite3",
            )
        self.assertIn(r"Mass\\(\si{\kilo\gram})", result["tex"])

    def test_export_database_stores_only_generated_document_metadata(self):
        source = "name,secret\nAda,never-store-this-source"
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Path(temp_dir) / "exports.sqlite3"
            result = generate_document(
                {
                    "source": source,
                    "format": "csv",
                    "output_type": "table",
                    "options": {"fields": ["secret", "name"], "table_size": "medium"},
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
                result["tex"].index("secret"),
                result["tex"].index("name"),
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
