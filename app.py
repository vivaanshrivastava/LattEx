#!/usr/bin/env python3
"""Small, dependency-free web app for creating editable LaTeX from raw data."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
DATABASE_PATH = Path(os.environ.get("LATTEX_DATABASE", ROOT / "lattex.sqlite3"))
MAX_REQUEST_BYTES = 12 * 1024 * 1024


class InputError(ValueError):
    """A validation error safe to return to the browser."""


def parse_source(source: str, data_format: str) -> tuple[list[str], list[dict[str, str]]]:
    if not isinstance(source, str) or not source.strip():
        raise InputError("Provide some data before continuing.")

    if data_format == "csv":
        try:
            reader = csv.DictReader(io.StringIO(source, newline=""))
            if not reader.fieldnames:
                raise InputError("The CSV needs a header row.")
            headers = [name.strip() if name else "" for name in reader.fieldnames]
            if any(not name for name in headers):
                raise InputError("CSV headers must not be empty.")
            if len(set(headers)) != len(headers):
                raise InputError("CSV headers must be unique.")
            rows = []
            for row_number, row in enumerate(reader, start=2):
                if None in row:
                    raise InputError(f"CSV row {row_number} has more values than its header.")
                rows.append({header: row.get(original) or ""
                             for header, original in zip(headers, reader.fieldnames)})
        except csv.Error as error:
            raise InputError(f"Could not read CSV: {error}") from error
        if not rows:
            raise InputError("The CSV needs at least one data row.")
        return headers, rows

    if data_format == "json":
        try:
            values = json.loads(source)
        except json.JSONDecodeError as error:
            raise InputError(f"Invalid JSON on line {error.lineno}: {error.msg}.") from error
        if not isinstance(values, list) or not values:
            raise InputError("JSON input must be a non-empty array of objects.")
        if any(not isinstance(row, dict) for row in values):
            raise InputError("Every item in the JSON array must be an object.")
        headers = list(dict.fromkeys(str(key) for row in values for key in row))
        if not headers or any(not header.strip() for header in headers):
            raise InputError("JSON objects must contain non-empty field names.")
        rows = []
        for row in values:
            normalized = {}
            for header in headers:
                value = row.get(header)
                normalized[header] = "" if value is None else (
                    json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list))
                    else str(value)
                )
            rows.append(normalized)
        return headers, rows

    if data_format == "text":
        lines = source.splitlines()
        if not lines:
            raise InputError("Provide at least one line of text.")
        return ["Text"], [{"Text": line} for line in lines]

    raise InputError("Choose CSV, JSON, or plain text as the input format.")


def _quote_identifier(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def query_rows(
    headers: list[str],
    rows: list[dict[str, str]],
    selected_fields: list[str],
    pattern_field: str = "",
    pattern: str = "",
    sort_field: str = "",
    sort_direction: str = "asc",
    limit: int = 5000,
) -> list[dict[str, str]]:
    if not selected_fields:
        raise InputError("Choose one or more fields in the order you want them.")
    if len(set(selected_fields)) != len(selected_fields):
        raise InputError("A field cannot be included more than once.")
    if any(field not in headers for field in selected_fields):
        raise InputError("A selected field is not present in the input.")
    if pattern and pattern_field not in headers:
        raise InputError("Choose a valid field to search.")
    if sort_field and sort_field not in headers:
        raise InputError("Choose a valid field to sort by.")
    if not isinstance(sort_direction, str) or sort_direction not in {"asc", "desc"}:
        raise InputError("Sort direction must be ascending or descending.")
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 5000:
        raise InputError("Row limit must be between 1 and 5,000.")

    connection = sqlite3.connect(":memory:")
    try:
        columns = ", ".join(f"{_quote_identifier(header)} TEXT" for header in headers)
        connection.execute(f"CREATE TABLE source_data ({columns})")
        placeholders = ", ".join("?" for _ in headers)
        connection.executemany(
            f"INSERT INTO source_data VALUES ({placeholders})",
            [[row.get(header, "") for header in headers] for row in rows],
        )
        sql = "SELECT " + ", ".join(_quote_identifier(field) for field in selected_fields)
        sql += " FROM source_data"
        parameters: list[Any] = []
        if pattern:
            escaped = pattern.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            sql += (
                f" WHERE CAST({_quote_identifier(pattern_field)} AS TEXT) "
                "LIKE ? ESCAPE '\\' COLLATE NOCASE"
            )
            parameters.append(f"%{escaped}%")
        if sort_field:
            sql += f" ORDER BY {_quote_identifier(sort_field)} {sort_direction.upper()}"
        sql += " LIMIT ?"
        parameters.append(limit)
        result = connection.execute(sql, parameters).fetchall()
        return [dict(zip(selected_fields, row)) for row in result]
    except sqlite3.Error as error:
        raise InputError(f"Could not query the input data: {error}") from error
    finally:
        connection.close()


def apply_instructions(
    instruction_text: str, headers: list[str], options: dict[str, Any]
) -> tuple[dict[str, Any], list[str]]:
    resolved = dict(options)
    applied = []
    for raw_line in instruction_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = re.fullmatch(r"(?:set\s+)?title\s*(?:to|[:=])\s*(.+)", line, re.I)
        if match:
            resolved["title"] = match.group(1).strip()
            applied.append("Updated the document title.")
            continue
        match = re.fullmatch(
            r"(?:sort\s+by)\s+(.+?)(?:\s+(asc|ascending|desc|descending))?", line, re.I
        )
        if match:
            field = match.group(1).strip()
            if field not in headers:
                raise InputError(f"Cannot sort: “{field}” is not an input field.")
            resolved["sort_field"] = field
            resolved["sort_direction"] = (
                "desc" if (match.group(2) or "").lower().startswith("desc") else "asc"
            )
            applied.append(f"Sorted by {field} ({resolved['sort_direction']}).")
            continue
        match = re.fullmatch(r"(?:limit\s+to|limit)\s+(\d+)(?:\s+rows?)?", line, re.I)
        if match:
            resolved["limit"] = int(match.group(1))
            if not 1 <= resolved["limit"] <= 5000:
                raise InputError("Instruction row limit must be between 1 and 5,000.")
            applied.append(f"Limited output to {resolved['limit']} rows.")
            continue
        match = re.fullmatch(r"(?:include\s+only\s+columns?|columns?)\s*:\s*(.+)", line, re.I)
        if match:
            fields = [field.strip() for field in match.group(1).split(",") if field.strip()]
            if not fields or any(field not in headers for field in fields):
                raise InputError("The columns instruction must name existing fields.")
            resolved["fields"] = fields
            applied.append("Changed the included fields.")
            continue
        match = re.fullmatch(r"(?:exclude\s+columns?)\s*:\s*(.+)", line, re.I)
        if match:
            excluded = {field.strip() for field in match.group(1).split(",")}
            if not excluded.issubset(headers):
                raise InputError("The exclude instruction must name existing fields.")
            resolved["fields"] = [
                field for field in resolved.get("fields", headers) if field not in excluded
            ]
            if not resolved["fields"]:
                raise InputError("The exclude instruction cannot remove every field.")
            applied.append("Removed the requested fields.")
            continue
        raise InputError(
            f"Could not apply instruction “{line}”. Use one of the supported instructions shown below."
        )
    return resolved, applied


def _latex_escape(value: Any) -> str:
    value = str(value).replace("\r\n", "\n")
    replacements = {
        "\\": r"\textbackslash{}",
        "\n": r"\newline{}",
        "\r": r"\newline{}",
        "&": r"\&",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "_": r"\_",
        "{": r"\{",
        "}": r"\}",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
    }
    return "".join(replacements.get(character, character) for character in value)


_NUMBER_PATTERN = re.compile(
    r"[+-]?(?:(?:\d+(?:\.\d*)?)|(?:\.\d+))(?:[eE][+-]?\d+)?\Z"
)
_UNCERTAINTY_PATTERN = re.compile(
    r"([+-]?(?:(?:\d+(?:\.\d*)?)|(?:\.\d+))(?:[eE][+-]?\d+)?)"
    r"\s*(?:±|\+/-)\s*"
    r"([+-]?(?:(?:\d+(?:\.\d*)?)|(?:\.\d+))(?:[eE][+-]?\d+)?)\Z"
)
_SI_COMMANDS = {
    "ampere", "arcminute", "arcsecond", "astronomicalunit", "atto", "bar",
    "becquerel", "candela", "celsius", "centi", "coulomb", "cubed", "cubic",
    "day", "deca", "deci", "degree", "degreeCelsius", "degreeFahrenheit",
    "delta", "exa", "farad", "femto", "giga", "gram", "gray",
    "hecto", "henry", "hertz", "hour", "joule", "katal", "kelvin", "kilo",
    "kilogram", "kilometre", "liter", "litre", "lumen", "lux", "mega",
    "metre", "micro", "milli", "minute", "mole", "nano", "neper", "newton",
    "ohm", "pascal", "percent", "per", "peta", "pico", "planckbar",
    "radian", "second", "siemens", "sievert", "square", "steradian", "tera",
    "tesla", "tonne", "volt", "watt", "weber", "yocto", "yotta", "zepto",
    "zetta", "meter", "kilometer", "liter", "litre", "squared",
}
_UNIT_PATTERN = re.compile(r"(?:\\[A-Za-z]+|[*/.^0-9+-]|\s)+\Z")


def _parse_decimal_parts(value: str) -> tuple[str, int, int, int] | None:
    stripped = value.strip()
    if not _NUMBER_PATTERN.fullmatch(stripped):
        return None
    mantissa, marker, exponent = stripped.lower().partition("e")
    unsigned_mantissa = mantissa.lstrip("+-")
    integer_part, dot, fractional_part = unsigned_mantissa.partition(".")
    exponent_digits = len(exponent.lstrip("+-")) if marker else 0
    return stripped, max(1, len(integer_part)), len(fractional_part) if dot else 0, exponent_digits


def _column_kinds(headers: list[str], rows: list[dict[str, str]]) -> dict[str, str]:
    kinds = {}
    for header in headers:
        values = [row.get(header, "") for row in rows]
        present = [value for value in values if value.strip()]
        if not present:
            kinds[header] = "text"
            continue
        parsed = [_parse_decimal_parts(value) for value in present]
        uncertainties = [_UNCERTAINTY_PATTERN.fullmatch(value.strip()) for value in present]
        if all(part is not None for part in parsed):
            kinds[header] = "numeric"
        elif all(part is not None or uncertainty for part, uncertainty in zip(parsed, uncertainties)):
            kinds[header] = "uncertainty"
        else:
            kinds[header] = "text"
    return kinds


def _number_format(values: list[str]) -> str:
    parsed = [_parse_decimal_parts(value) for value in values if value.strip()]
    if not parsed:
        return "1"
    integer_digits = max(part[1] for part in parsed if part)
    decimals = max(part[2] for part in parsed if part)
    exponents = max(part[3] for part in parsed if part)
    signed = any(value.strip().startswith(("-", "+")) for value in values if value.strip())
    spec = ("+" if signed else "") + str(integer_digits)
    if decimals:
        spec += f".{decimals}"
    if exponents:
        spec += f"e{exponents}"
    return spec


TABLE_SIZES = {
    "small": {
        "font": r"\footnotesize",
        "tabcolsep": "3pt",
        "arraystretch": "1.0",
        "width": r"0.8\textwidth",
    },
    "medium": {
        "font": r"\small",
        "tabcolsep": "5pt",
        "arraystretch": "1.1",
        "width": r"0.9\textwidth",
    },
    "large": {
        "font": r"\normalsize",
        "tabcolsep": "8pt",
        "arraystretch": "1.2",
        "width": r"\textwidth",
    },
}


def _validate_unit(unit: str, field: str) -> str:
    unit = unit.strip()
    if not unit:
        return ""
    unit = {"Ω": r"\ohm", "°C": r"\celsius", "%": r"\%"}.get(unit, unit)
    if unit == r"\%":
        return unit
    if not _UNIT_PATTERN.fullmatch(unit):
        raise InputError(f"Use a valid siunitx unit expression for “{field}”.")
    commands = re.findall(r"\\([A-Za-z]+)", unit)
    if not commands or any(command not in _SI_COMMANDS for command in commands):
        raise InputError(f"Use recognized siunitx unit commands for “{field}”, such as \\kilo\\gram.")
    return unit


def render_latex(
    title: str,
    headers: list[str],
    rows: list[dict[str, str]],
    units: dict[str, str] | None = None,
    multipage: bool | None = None,
    table_size: str = "medium",
) -> str:
    if not isinstance(table_size, str):
        raise InputError("Choose a table size: Small, Medium, Large, or Any.")
    if table_size == "any":
        table_size = "medium"
    if table_size not in TABLE_SIZES:
        raise InputError("Choose a table size: Small, Medium, Large, or Any.")
    selected_size = table_size
    if not headers:
        raise InputError("Choose at least one table column.")
    units = units or {}
    if not isinstance(units, dict):
        raise InputError("Table units must be provided as a field-to-unit mapping.")
    unknown_units = set(units) - set(headers)
    if unknown_units:
        raise InputError("Units can only be set for selected table columns.")

    kinds = _column_kinds(headers, rows)
    column_units = {field: _validate_unit(str(units.get(field, "")), field) for field in headers}
    for field, unit in column_units.items():
        if unit and kinds[field] == "text":
            raise InputError(f"A unit was provided for “{field}”, but its values are not numeric.")

    long_text_columns = {
        field
        for field in headers
        if kinds[field] == "text"
        and any(len(row.get(field, "")) >= 45 or "\n" in row.get(field, "") for row in rows)
    }
    long_text = bool(long_text_columns)
    estimated_lines = sum(
        max(
            1,
            max(
                (len(row.get(field, "")) + 59) // 60
                for field in headers
                if kinds[field] == "text"
            ) if long_text else 1,
        )
        for row in rows
    )
    is_multipage = multipage if multipage is not None else (len(rows) >= 40 or estimated_lines >= 48)
    use_xltabular = is_multipage and long_text
    use_tabularx = long_text and not is_multipage
    environment = "xltabular" if use_xltabular else "longtable" if is_multipage else (
        "tabularx" if use_tabularx else "tabular"
    )

    column_specs = []
    expanded_columns = 0
    for field in headers:
        if kinds[field] == "numeric":
            spec = f"S[table-format={_number_format([row.get(field, '') for row in rows])}]"
            column_specs.append("{" + spec + "}")
            expanded_columns += 1
        elif kinds[field] == "uncertainty":
            values = [row.get(field, "") for row in rows]
            base_values = []
            uncertainty_values = []
            for value in values:
                match = _UNCERTAINTY_PATTERN.fullmatch(value.strip()) if value.strip() else None
                if match:
                    base_values.append(match.group(1))
                    uncertainty_values.append(match.group(2))
                elif value.strip():
                    base_values.append(value.strip())
                    uncertainty_values.append("")
                else:
                    base_values.append("")
                    uncertainty_values.append("")
            first = f"S[table-format={_number_format(base_values)}]"
            second = f"S[table-format={_number_format(uncertainty_values)}]"
            first, second = "{" + first + "}", "{" + second + "}"
            column_specs.extend([first + r"@{\,\(\pm\)\,}" + second])
            expanded_columns += 2
        elif field in long_text_columns:
            column_specs.append(r">{\raggedright\arraybackslash}X")
            expanded_columns += 1
        else:
            column_specs.append("l")
            expanded_columns += 1

    size_order = ["large", "medium", "small"]

    def estimated_table_width(size_name: str) -> float:
        font_points = {"large": 10.0, "medium": 9.0, "small": 8.0}[size_name]
        fixed_width = len(headers) * float(TABLE_SIZES[size_name]["tabcolsep"][:-2]) * 2
        for field in headers:
            if field in long_text_columns:
                continue
            if kinds[field] in {"numeric", "uncertainty"}:
                values = [row.get(field, "") for row in rows]
                if kinds[field] == "numeric":
                    char_count = max(
                        len(_number_format(values)),
                        max((len(value) for value in values), default=0),
                    )
                else:
                    char_count = max(
                        len(_number_format([value.strip().split("±")[0].split("+/-")[0] for value in values])),
                        len(_number_format([value.strip().split("±")[-1].split("+/-")[-1] for value in values])),
                        max((len(value) for value in values), default=0),
                    ) + 4
                if column_units[field]:
                    unit_text = re.sub(r"\\[A-Za-z]+", "x", column_units[field])
                    char_count = max(char_count, len(unit_text) + 2)
            else:
                header_lines = []
                current_line = []
                for word in field.split():
                    candidate = " ".join([*current_line, word])
                    if current_line and len(candidate) > 14:
                        header_lines.append(" ".join(current_line))
                        current_line = [word]
                    else:
                        current_line.append(word)
                if current_line:
                    header_lines.append(" ".join(current_line))
                char_count = max(
                    max(map(len, header_lines), default=len(field)),
                    *(len(_latex_escape(row.get(field, ""))) for row in rows),
                )
            fixed_width += char_count * font_points * 0.5
        available_width = 345 * {"large": 1.0, "medium": 0.9, "small": 0.8}[size_name]
        return fixed_width - available_width

    chosen_index = size_order.index(selected_size)
    while chosen_index < len(size_order) - 1 and estimated_table_width(size_order[chosen_index]) > 0:
        chosen_index += 1
    table_size = size_order[chosen_index]
    size = TABLE_SIZES[table_size]
    needs_resizebox = False
    if estimated_table_width(table_size) > 0:
        if all(kind in {"numeric", "uncertainty"} for kind in kinds.values()) and not is_multipage:
            needs_resizebox = True
        else:
            raise InputError(
                "These columns do not fit at Small size. Remove columns or shorten text values and try again."
            )

    package_names = ["booktabs", "siunitx"]
    if use_tabularx:
        package_names.extend(["array", "tabularx"])
    elif use_xltabular:
        package_names.extend(["array", "xltabular"])
    elif is_multipage:
        package_names.append("longtable")
    if needs_resizebox:
        package_names.append("graphicx")

    def header_cell(field: str) -> str:
        header_lines = []
        current_line = []
        for word in field.split():
            candidate = " ".join([*current_line, word])
            if current_line and len(candidate) > 14:
                header_lines.append(" ".join(current_line))
                current_line = [word]
            else:
                current_line.append(word)
        if current_line:
            header_lines.append(" ".join(current_line))
        content = r"\\".join(_latex_escape(line) for line in header_lines) or _latex_escape(field)
        unit = column_units[field]
        if unit:
            unit_content = r"\%" if unit == r"\%" else rf"(\si{{{unit}}})"
            content += r"\\" + unit_content
        content = rf"\shortstack{{{content}}}"
        content = r"\textbf{" + content + "}"
        if kinds[field] == "uncertainty":
            return rf"\multicolumn{{2}}{{c}}{{{{{content}}}}}"
        if kinds[field] in {"numeric", "uncertainty"}:
            return rf"\multicolumn{{1}}{{c}}{{{{{content}}}}}"
        return content

    package_comment = f"% requires: {', '.join(package_names)}"
    if is_multipage:
        width = size["width"] if use_xltabular else ""
        lines = [
            package_comment,
            size["font"],
            rf"\setlength{{\tabcolsep}}{{{size['tabcolsep']}}}",
            rf"\renewcommand{{\arraystretch}}{{{size['arraystretch']}}}",
            f"\\begin{{{environment}}}{{{width}}}{{{''.join(column_specs)}}}"
            if width else f"\\begin{{{environment}}}{{{''.join(column_specs)}}}"
        ]
        caption_line = (
            f"\\caption{{{_latex_escape(title or 'Formatted Data')}}}"
            "\\label{tab:formatted-data}\\\\[6pt]"
        )
        lines.extend([caption_line, "\\toprule"])
        lines.append(" & ".join(header_cell(field) for field in headers) + r" \\")
        lines.extend(["\\midrule", "\\endfirsthead"])
        lines.extend([
            "\\multicolumn{" + str(expanded_columns) + "}{c}{\\tablename\\ \\thetable{} -- continued from previous page}\\\\",
            "\\toprule",
            " & ".join(header_cell(field) for field in headers) + r" \\",
            "\\midrule",
            "\\endhead",
        ])
        for row in rows:
            cells = []
            for field in headers:
                value = row.get(field, "")
                if kinds[field] == "numeric":
                    cells.append(value)
                elif kinds[field] == "uncertainty":
                    match = _UNCERTAINTY_PATTERN.fullmatch(value.strip()) if value.strip() else None
                    if match:
                        cells.extend([match.group(1), match.group(2)])
                    elif value.strip():
                        cells.extend([value.strip(), ""])
                    else:
                        cells.extend(["", ""])
                else:
                    cells.append(_latex_escape(value))
            lines.append(" & ".join(cells) + r" \\")
        lines.extend(["\\bottomrule", f"\\end{{{environment}}}"])
    else:
        lines = [package_comment]
        if environment == "tabularx":
            lines.extend([
                "\\begin{table}",
                "\\centering",
                size["font"],
                rf"\setlength{{\tabcolsep}}{{{size['tabcolsep']}}}",
                rf"\renewcommand{{\arraystretch}}{{{size['arraystretch']}}}",
                f"\\caption{{{_latex_escape(title or 'Formatted Data')}}}",
                "\\label{tab:formatted-data}",
                r"\vspace{6pt}",
                f"\\begin{{tabularx}}{{{size['width']}}}{{{''.join(column_specs)}}}",
            ])
        else:
            lines.extend([
                "\\begin{table}",
                "\\centering",
                size["font"],
                rf"\setlength{{\tabcolsep}}{{{size['tabcolsep']}}}",
                rf"\renewcommand{{\arraystretch}}{{{size['arraystretch']}}}",
                f"\\caption{{{_latex_escape(title or 'Formatted Data')}}}",
                "\\label{tab:formatted-data}",
                r"\vspace{6pt}",
                (
                    r"\resizebox{\textwidth}{!}{%"
                    + "\n"
                    + f"\\begin{{tabular}}{{{''.join(column_specs)}}}"
                    if needs_resizebox
                    else f"\\begin{{tabular}}{{{''.join(column_specs)}}}"
                ),
            ])
        lines.append("\\toprule")
        lines.append(" & ".join(header_cell(field) for field in headers) + r" \\")
        lines.append("\\midrule")
        for row in rows:
            cells = []
            for field in headers:
                value = row.get(field, "")
                if kinds[field] == "numeric":
                    cells.append(value)
                elif kinds[field] == "uncertainty":
                    match = _UNCERTAINTY_PATTERN.fullmatch(value.strip()) if value.strip() else None
                    if match:
                        cells.extend([match.group(1), match.group(2)])
                    elif value.strip():
                        cells.extend([value.strip(), ""])
                    else:
                        cells.extend(["", ""])
                else:
                    cells.append(_latex_escape(value))
            lines.append(" & ".join(cells) + r" \\")
        lines.extend(["\\bottomrule", f"\\end{{{environment}}}"])
        if needs_resizebox:
            lines.append("}")
        lines.append("\\end{table}")
    return "\n".join(lines) + "\n"


def _graph_number(value: str, axis: str, field: str) -> str:
    try:
        number = Decimal(value.strip())
    except (InvalidOperation, AttributeError):
        raise InputError(f"The {axis}-axis field “{field}” must contain numeric values.")
    if not number.is_finite() or abs(number.adjusted()) > 100:
        raise InputError(f"The {axis}-axis field “{field}” contains an unsupported numeric value.")
    return value


def render_graph_latex(
    title: str,
    x_field: str,
    y_field: str,
    y_units: str,
    graph_type: str,
    rows: list[dict[str, str]],
) -> str:
    if not isinstance(graph_type, str) or graph_type not in {"line", "scatter", "bar"}:
        raise InputError("Choose line, scatter, or bar as the graph type.")
    if not isinstance(y_units, str) or not y_units.strip():
        raise InputError("Enter the exact y-axis units (or write “unitless”).")
    if not rows:
        raise InputError("No data points are available for this graph.")
    coordinates = []
    ticklabels = []
    for index, row in enumerate(rows, start=1):
        y_value = _graph_number(row.get(y_field, ""), "y", y_field)
        if graph_type == "bar":
            x_value = str(index)
            ticklabels.append("{" + _latex_escape(row.get(x_field, "")) + "}")
        else:
            x_value = _graph_number(row.get(x_field, ""), "x", x_field)
        coordinates.append(f"({x_value},{y_value})")

    plot_options = {
        "line": "thick,mark=*",
        "scatter": "only marks,mark=*",
        "bar": "ybar,bar width=0.7",
    }[graph_type]
    axis_options = [
        f"xlabel={{{_latex_escape(x_field)}}}",
        f"ylabel={{{_latex_escape(y_field)} ({_latex_escape(y_units)})}}",
        "grid=major",
        "width=0.9\\linewidth",
        "height=0.65\\textheight",
    ]
    if graph_type == "bar":
        axis_options.extend([
            "xtick=data",
            "xticklabels={" + ",".join(ticklabels) + "}",
            "x tick label style={rotate=30,anchor=east}",
        ])
    lines = [
        "\\begin{figure}",
        "% requires: pgfplots",
        "\\centering",
        "\\begin{tikzpicture}",
        "\\begin{axis}[",
        "  " + ",\n  ".join(axis_options),
        "]",
        f"\\addplot+[{plot_options}] coordinates {{{' '.join(coordinates)}}};",
        "\\end{axis}",
        "\\end{tikzpicture}",
        f"\\caption{{{_latex_escape(title or 'Formatted Data')}}}",
        "\\label{fig:formatted-data}",
        "\\end{figure}",
    ]
    return "\n".join(lines) + "\n"


def initialize_database(path: Path | str = DATABASE_PATH) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS exports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                filename TEXT NOT NULL,
                character_count INTEGER NOT NULL,
                content_sha256 TEXT NOT NULL
            )"""
        )
        connection.commit()
    finally:
        connection.close()


def record_export(tex: str, path: Path | str = DATABASE_PATH) -> int:
    initialize_database(path)
    filename = "formatted-data.tex"
    digest = hashlib.sha256(tex.encode("utf-8")).hexdigest()
    connection = sqlite3.connect(path)
    try:
        cursor = connection.execute(
            "INSERT INTO exports(created_at, filename, character_count, content_sha256) "
            "VALUES (?, ?, ?, ?)",
            (datetime.now(timezone.utc).isoformat(), filename, len(tex), digest),
        )
        connection.commit()
        return int(cursor.lastrowid)
    finally:
        connection.close()


def generate_document(payload: dict[str, Any], database_path: Path | str = DATABASE_PATH) -> dict[str, Any]:
    source = payload.get("source")
    data_format = payload.get("format", "")
    output_type = payload.get("output_type")
    if not isinstance(output_type, str) or output_type not in {"table", "graph"}:
        raise InputError("Choose whether the output should be a graph or a table first.")
    headers, rows = parse_source(source, data_format)
    options = payload.get("options", {})
    if not isinstance(options, dict):
        raise InputError("Formatting options must be an object.")
    instructions = payload.get("instructions", "")
    if not isinstance(instructions, str):
        raise InputError("Instructions must be text.")
    resolved, applied = apply_instructions(instructions, headers, options)
    pattern = resolved.get("pattern", "")
    pattern_field = resolved.get("pattern_field", "")
    if not isinstance(pattern, str) or not isinstance(pattern_field, str):
        raise InputError("Search pattern and field must be text.")
    if output_type == "table":
        fields = resolved.get("fields", [])
        if not isinstance(fields, list) or any(not isinstance(field, str) for field in fields):
            raise InputError("Choose one or more columns in the order you want them.")
        if not fields:
            raise InputError("Choose one or more columns in the order you want them.")
        table_size = resolved.get("table_size", "")
        if not isinstance(table_size, str) or table_size not in {*TABLE_SIZES, "any"}:
            raise InputError("Choose a table size: Small, Medium, Large, or Any.")
    else:
        x_field = resolved.get("x_field", "")
        y_field = resolved.get("y_field", "")
        if not isinstance(x_field, str) or not isinstance(y_field, str):
            raise InputError("Choose exact x- and y-axis variables from the verified fields.")
        if not x_field or x_field not in headers or not y_field or y_field not in headers:
            raise InputError("Choose exact x- and y-axis variables from the verified fields.")
        if x_field == y_field:
            raise InputError("Choose a different field for each graph axis.")
        if any(instruction in applied for instruction in (
            "Changed the included fields.", "Removed the requested fields."
        )):
            raise InputError("Column include/exclude instructions apply only to table output.")
        if payload.get("confirm_points") is not True:
            raise InputError("Confirm that the verified input rows are the graph data points.")
        fields = [x_field, y_field]

    filtered = query_rows(
        headers,
        rows,
        fields,
        pattern_field,
        pattern,
        resolved.get("sort_field", ""),
        resolved.get("sort_direction", "asc"),
        resolved.get("limit", 5000),
    )
    title = str(resolved.get("title", "Formatted Data"))
    if output_type == "table":
        tex = render_latex(
            title,
            fields,
            filtered,
            resolved.get("units", {}),
            table_size=table_size,
        )
    else:
        y_units = resolved.get("y_units", "")
        graph_type = resolved.get("graph_type", "")
        if not isinstance(y_units, str) or not y_units.strip():
            raise InputError("Enter the exact y-axis units (or write “unitless”).")
        if not isinstance(graph_type, str) or graph_type not in {"line", "scatter", "bar"}:
            raise InputError("Choose line, scatter, or bar as the graph type.")
        if not filtered:
            raise InputError("No data points are available for this graph.")
        tex = render_graph_latex(
            title,
            x_field,
            y_field,
            y_units,
            graph_type,
            filtered,
        )
    export_id = record_export(tex, database_path)
    return {
        "tex": tex,
        "headers": headers,
        "preview": rows[:10],
        "row_count": len(rows),
        "output_count": len(filtered),
        "applied_instructions": applied,
        "export_id": export_id,
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "LattEx/1.0"

    def _send_json(self, value: dict[str, Any], status: int = 200) -> None:
        content = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/health":
            self._send_json({"ok": True})
            return
        relative = "index.html" if path == "/" else path.removeprefix("/").replace("/", "")
        if relative not in {"index.html", "app.js", "styles.css"}:
            self._send_json({"error": "Not found."}, 404)
            return
        try:
            content = (STATIC_DIR / relative).read_bytes()
        except OSError as error:
            self._send_json({"error": f"Could not load the app: {error}."}, 500)
            return
        content_type = "text/html; charset=utf-8" if relative.endswith(".html") else (
            "text/javascript; charset=utf-8" if relative.endswith(".js") else "text/css; charset=utf-8"
        )
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_POST(self) -> None:
        if urlparse(self.path).path not in {"/api/preview", "/api/generate", "/api/edit"}:
            self._send_json({"error": "Not found."}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_REQUEST_BYTES:
                raise InputError("Request must be between 1 byte and 12 MB.")
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise InputError("Request body must be a JSON object.")
            if urlparse(self.path).path == "/api/preview":
                headers, rows = parse_source(payload.get("source"), payload.get("format", ""))
                self._send_json({"headers": headers, "preview": rows[:10], "row_count": len(rows)})
                return
            result = generate_document(payload)
            self._send_json(result)
        except (InputError, json.JSONDecodeError, UnicodeDecodeError) as error:
            self._send_json({"error": str(error)}, 400)
        except (OSError, sqlite3.Error) as error:
            self._send_json({"error": f"Could not generate the document: {error}."}, 500)

    def log_message(self, format: str, *args: Any) -> None:
        print(f"{self.address_string()} - {format % args}")


def main() -> None:
    initialize_database()
    address = os.environ.get("LATTEX_HOST", "127.0.0.1")
    port = int(os.environ.get("LATTEX_PORT", "8000"))
    server = ThreadingHTTPServer((address, port), Handler)
    print(f"LattEx is running at http://{address}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping LattEx.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
