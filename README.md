# LattEx

LattEx turns CSV, JSON, and plain-text data into editable LaTeX table or graph snippets. It runs locally with Python's standard library and a browser-based JavaScript interface—no account, paid API, or third-party service is required.

## Run locally

Requirements: Python 3.10 or newer.

```sh
python3 app.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). The server binds to localhost by default. To choose another local port or database file:

```sh
LATTEX_PORT=8080 LATTEX_DATABASE=./lattex.sqlite3 python3 app.py
```

## Use

1. First choose whether you want a **graph** or a **table**.
2. Choose CSV (with headers), a JSON array of objects, or plain text (one item per line). Paste data or select/drop a local file, then select **Verify & preview**.
3. For a **table**, choose **Small**, **Medium**, **Large**, or **Any** (Any uses Medium), then select the columns and arrange their exact order. Optional SI units can be specified explicitly for numeric columns. For a **graph**, explicitly select the x-axis field, y-axis field, y-axis units (enter `unitless` if appropriate), and line/scatter/bar type. Confirm that the rows from the verified input are the data points. Line and scatter graphs require numeric values on both axes; bar graphs accept text category values on the x-axis and numeric values on the y-axis.
4. Optionally filter rows with a literal case-insensitive search pattern, set the document title, sort order, or row limit. Changes to graph filters require confirming the data points again.
5. Optionally add one supported instruction per line:
   - `title: Research summary`
   - `sort by year descending`
   - `limit to 20 rows`
   - `include only columns: name, year` or `exclude columns: score` (table output)
6. Select **Generate LaTeX**. Edit the generated `.tex` snippet directly in the browser, then paste it into an existing Overleaf document with the required package in its preamble.

The generated `.tex` is a snippet only: it contains a `table` or `figure` environment (or a non-floating `longtable`/`xltabular` for multi-page data), with no document preamble or explanatory text. Tables always use `booktabs` rules, never vertical rules or `\hline`. Small, Medium, and Large apply `\footnotesize`/3pt/1.0/0.8 text width, `\small`/5pt/1.1/0.9 text width, and `\normalsize`/8pt/1.2/full text width respectively. “Any” explicitly chooses Medium. A width estimate can reduce the selected size to the next smaller size; numeric-only single-page tables use `\resizebox{\textwidth}{!}{...}` only if needed after Small, while other tables that still cannot fit are rejected with guidance to remove columns or shorten text. LattEx infers numeric columns from the verified values and uses `siunitx` `S` columns for decimal alignment. If a column contains `±` or `+/-` uncertainties, it uses a pair of aligned `S` columns. Long text uses `tabularx` with wrapped `X` columns; multi-page text tables use `xltabular`, while other multi-page tables use `longtable`. Multi-page layout is selected for 40 or more output rows or when the estimated wrapped table height is at least 48 lines. The table units field is optional and accepts explicit `siunitx` commands (for example, `\kilo\gram`); units are never inferred. Each snippet comments the packages needed in your Overleaf preamble.

## Data handling

Source files are read by the browser and their text is sent to the local Python process for validation and formatting. The application never writes to uploaded files or stores raw input. Filtering is performed with parameterized SQLite queries in a temporary in-memory database. The local SQLite database (`lattex.sqlite3` by default) stores only export metadata: creation time, output filename, output character count, and a hash of the generated LaTeX. Generated document content remains in the browser until downloaded.

## Tests

Run the focused standard-library test suite:

```sh
python3 -m unittest discover -s tests -v
```
