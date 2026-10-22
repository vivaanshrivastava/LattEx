# LattEx

LattEx turns CSV, JSON, and plain-text data into editable, Overleaf-ready LaTeX. It runs locally with Python's standard library and a browser-based JavaScript interface—no account, paid API, or third-party service is required.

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

1. Choose CSV (with headers), a JSON array of objects, or plain text (one item per line). Paste data or select/drop a local file.
2. Select **Verify & preview**. LattEx validates the input and shows a preview before formatting.
3. Choose fields, a literal case-insensitive search pattern, document title, layout, orientation, sort order, and row limit.
4. Optionally add one supported instruction per line:
   - `title: Research summary`
   - `sort by year descending`
   - `limit to 20 rows`
   - `include only columns: name, year` or `exclude columns: score`
   - `landscape` or `portrait`
   - `font size 10pt` (10, 11, or 12 pt)
   - `bullet list` or `table`
5. Select **Generate LaTeX**. Edit the generated `.tex` directly in the browser, then download it to open in Overleaf or another LaTeX editor.

The output is standard LaTeX using `article`, `geometry`, `fontenc`, and `longtable`. Values are escaped for LaTeX special characters.

## Data handling

Source files are read by the browser and their text is sent to the local Python process for validation and formatting. The application never writes to uploaded files or stores raw input. Filtering is performed with parameterized SQLite queries in a temporary in-memory database. The local SQLite database (`lattex.sqlite3` by default) stores only export metadata: creation time, output filename, output character count, and a hash of the generated LaTeX. Generated document content remains in the browser until downloaded.

## Tests

Run the focused standard-library test suite:

```sh
python3 -m unittest discover -s tests -v
```
