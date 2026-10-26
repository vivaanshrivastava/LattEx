"use strict";

const $ = (selector) => document.querySelector(selector);
const sourceInput = $("#source");
const formatInput = $("#format");
const previewButton = $("#preview-button");
const generateButton = $("#generate-button");
const sourceError = $("#source-error");
const generateMessage = $("#generate-message");
const previewPanel = $("#preview-panel");
const formatEmpty = $("#format-empty");
const formatOptions = $("#format-options");
const outputCard = $("#output-card");
const outputEditor = $("#output");

let verifiedHeaders = [];
let previewIsCurrent = false;
let orderedFields = [];
let tableUnits = {};

function selectedOutputType() {
  return document.querySelector('input[name="output-type"]:checked')?.value || "";
}

function updateGenerateAvailability() {
  const outputType = selectedOutputType();
  const tableReady = outputType === "table"
    && orderedFields.length > 0
    && $("#table-size").value;
  const graphReady = outputType === "graph"
    && $("#x-field").value
    && $("#y-field").value
    && $("#x-field").value !== $("#y-field").value
    && $("#y-units").value.trim()
    && $("#graph-type").value
    && $("#confirm-points").checked;
  generateButton.disabled = !previewIsCurrent || !(tableReady || graphReady);
}

function showError(element, message) {
  element.textContent = message;
  element.hidden = !message;
}

function setBusy(button, busy, label) {
  if (busy) {
    button.dataset.originalLabel = button.textContent;
    button.disabled = true;
    button.textContent = label;
  } else {
    button.disabled = false;
    button.textContent = button.dataset.originalLabel || label;
  }
}

function updateSourceCount() {
  const length = sourceInput.value.length;
  $("#source-count").textContent = length
    ? `${length.toLocaleString()} characters`
    : "No data yet";
}

function markSourceChanged() {
  previewIsCurrent = false;
  outputCard.hidden = true;
  updateGenerateAvailability();
  generateMessage.textContent = verifiedHeaders.length
    ? "Source changed — verify and preview it again."
    : "";
  showError(sourceError, "");
  updateSourceCount();
}

async function requestJson(url, payload) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  let result;
  try {
    result = await response.json();
  } catch {
    throw new Error("The server returned an unreadable response.");
  }
  if (!response.ok) throw new Error(result.error || "The request could not be completed.");
  return result;
}

function makeOption(value, label) {
  const option = document.createElement("option");
  option.value = value;
  option.textContent = label;
  return option;
}

function renderPreview(data) {
  previewPanel.replaceChildren();
  const heading = document.createElement("div");
  heading.className = "preview-heading";
  heading.textContent = `${data.row_count.toLocaleString()} rows · ${data.headers.length} fields verified`;
  previewPanel.append(heading);

  const table = document.createElement("div");
  table.className = "preview-table-wrap";
  const tableElement = document.createElement("table");
  const head = document.createElement("thead");
  const headRow = document.createElement("tr");
  for (const field of data.headers) {
    const cell = document.createElement("th");
    cell.textContent = field;
    headRow.append(cell);
  }
  head.append(headRow);
  tableElement.append(head);
  const body = document.createElement("tbody");
  for (const row of data.preview) {
    const rowElement = document.createElement("tr");
    for (const field of data.headers) {
      const cell = document.createElement("td");
      cell.textContent = row[field] ?? "";
      rowElement.append(cell);
    }
    body.append(rowElement);
  }
  tableElement.append(body);
  table.append(tableElement);
  previewPanel.append(table);
  previewPanel.hidden = false;
}

function renderFieldOrder() {
  const fieldList = $("#field-list");
  fieldList.replaceChildren();
  for (const field of verifiedHeaders) {
    const row = document.createElement("div");
    row.className = "field-order-row";
    const label = document.createElement("label");
    label.className = "field-chip";
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.value = field;
    checkbox.checked = orderedFields.includes(field);
    checkbox.setAttribute("aria-label", `Include ${field}`);
    checkbox.addEventListener("change", () => {
      orderedFields = checkbox.checked
        ? [...orderedFields, field]
        : orderedFields.filter((item) => item !== field);
      renderFieldOrder();
      updateGenerateAvailability();
    });
    const text = document.createElement("span");
    text.textContent = field;
    label.append(checkbox, text);
    row.append(label);
    const index = orderedFields.indexOf(field);
    if (index !== -1) {
      const order = document.createElement("span");
      order.className = "field-order-number";
      order.textContent = String(index + 1);
      row.append(order);
      for (const [direction, symbol, accessibleName] of [
        [-1, "↑", `Move ${field} earlier`],
        [1, "↓", `Move ${field} later`],
      ]) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "order-button";
        button.textContent = symbol;
        button.setAttribute("aria-label", accessibleName);
        button.disabled = index + direction < 0 || index + direction >= orderedFields.length;
        button.addEventListener("click", () => {
          const next = [...orderedFields];
          [next[index], next[index + direction]] = [next[index + direction], next[index]];
          orderedFields = next;
          renderFieldOrder();
          updateGenerateAvailability();
        });
        row.append(button);
      }
      const unit = document.createElement("input");
      unit.type = "text";
      unit.className = "unit-input";
      unit.value = tableUnits[field] || "";
      unit.placeholder = "Optional SI unit (e.g. \\kilo\\gram)";
      unit.setAttribute("aria-label", `SI unit for ${field}`);
      unit.addEventListener("input", () => {
        tableUnits[field] = unit.value;
      });
      row.append(unit);
    } else {
      const hint = document.createElement("span");
      hint.className = "field-order-hint";
      hint.textContent = "Not included";
      row.append(hint);
    }
    fieldList.append(row);
  }
}

function populateFieldControls(headers) {
  const patternField = $("#pattern-field");
  const sortField = $("#sort-field");
  const xField = $("#x-field");
  const yField = $("#y-field");
  patternField.replaceChildren();
  sortField.replaceChildren(makeOption("", "Keep input order"));
  xField.replaceChildren(makeOption("", "Choose a field"));
  yField.replaceChildren(makeOption("", "Choose a field"));
  for (const field of headers) {
    xField.append(makeOption(field, field));
    yField.append(makeOption(field, field));
    patternField.append(makeOption(field, field));
    sortField.append(makeOption(field, field));
  }
  orderedFields = [];
  tableUnits = {};
  $("#x-field").value = "";
  $("#y-field").value = "";
  $("#y-units").value = "";
  $("#graph-type").value = "";
  $("#confirm-points").checked = false;
  $("#pattern-field").value = headers[0] || "";
  renderFieldOrder();
}

async function verifySource() {
  showError(sourceError, "");
  if (!sourceInput.value.trim()) {
    showError(sourceError, "Paste data or choose a file first.");
    return;
  }
  setBusy(previewButton, true, "Checking…");
  try {
    const data = await requestJson("/api/preview", {
      source: sourceInput.value,
      format: formatInput.value,
    });
    verifiedHeaders = data.headers;
    populateFieldControls(data.headers);
    renderPreview(data);
    formatEmpty.hidden = true;
    formatOptions.hidden = false;
    const outputType = selectedOutputType();
    $("#table-options").hidden = outputType !== "table";
    $("#graph-options").hidden = outputType !== "graph";
    if (outputType === "table" && $("#table-size").value) {
      generateMessage.textContent = "Input verified. Choose the table size and arrange its columns.";
    }
    $("#points-prompt").textContent =
      `Use verified input data as graph points (${data.row_count.toLocaleString()} rows; up to 5,000 after filters).`;
    previewIsCurrent = true;
    updateGenerateAvailability();
    generateMessage.textContent = outputType === "table"
      ? "Input verified. Choose a table size, then select and order columns."
      : data.headers.length < 2
        ? "A graph needs at least two distinct fields; use CSV or JSON with separate x/y columns."
        : "Input verified. Choose both axes, units, graph type, and confirm the data points.";
  } catch (error) {
    previewPanel.hidden = true;
    previewIsCurrent = false;
    generateButton.disabled = true;
    showError(sourceError, error.message);
  } finally {
    setBusy(previewButton, false, "Verify & preview →");
  }
}

function selectedFields() {
  return [...orderedFields];
}

async function generate() {
  showError(sourceError, "");
  generateMessage.textContent = "";
  if (!previewIsCurrent) {
    generateMessage.textContent = "Verify and preview the current source before generating.";
    return;
  }
  const fields = selectedFields();
  const outputType = selectedOutputType();
  if (!outputType) {
    generateMessage.textContent = "Choose graph or table first.";
    return;
  }
  if (outputType === "table" && !fields.length) {
    generateMessage.textContent = "Choose at least one table column.";
    return;
  }
  if (outputType === "table" && !$("#table-size").value) {
    generateMessage.textContent = 'Choose Small, Medium, Large, or "Any" before generating.';
    return;
  }
  if (outputType === "graph" && generateButton.disabled) {
    generateMessage.textContent =
      "Choose distinct x/y fields, enter y-axis units, select a graph type, and confirm the data points.";
    return;
  }
  setBusy(generateButton, true, "Generating…");
  try {
    const result = await requestJson("/api/generate", {
      source: sourceInput.value,
      format: formatInput.value,
      output_type: outputType,
      confirm_points: $("#confirm-points").checked,
      options: {
        fields,
        table_size: $("#table-size").value,
        units: Object.fromEntries(
          orderedFields
            .filter((field) => (tableUnits[field] || "").trim())
            .map((field) => [field, tableUnits[field].trim()])
        ),
        x_field: $("#x-field").value,
        y_field: $("#y-field").value,
        y_units: $("#y-units").value,
        graph_type: $("#graph-type").value,
        pattern: $("#pattern").value,
        pattern_field: $("#pattern-field").value,
        title: $("#title").value,
        sort_field: $("#sort-field").value,
        sort_direction: $("#sort-direction").value,
        limit: Number($("#limit").value),
      },
      instructions: $("#instructions").value,
    });
    outputEditor.value = result.tex;
    $("#output-summary").textContent =
      `${result.output_count.toLocaleString()} of ${result.row_count.toLocaleString()} rows`;
    outputCard.hidden = false;
    generateMessage.textContent = result.applied_instructions.length
      ? `Applied: ${result.applied_instructions.join(" ")}`
      : "LaTeX is ready. Edit it below or download your file.";
    outputCard.scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (error) {
    generateMessage.textContent = error.message;
  } finally {
    setBusy(generateButton, false, "Generate LaTeX ↗");
    updateGenerateAvailability();
  }
}

async function loadFile(file) {
  if (!file) return;
  if (file.size > 5 * 1024 * 1024) {
    showError(sourceError, "This file is larger than 5 MB.");
    return;
  }
  const extension = file.name.split(".").pop().toLowerCase();
  const formatByExtension = { csv: "csv", json: "json", txt: "text", text: "text" };
  if (formatByExtension[extension]) formatInput.value = formatByExtension[extension];
  try {
    sourceInput.value = await file.text();
    markSourceChanged();
    showError(sourceError, "");
  } catch {
    showError(sourceError, "Could not read this file. Try opening it as UTF-8 text.");
  }
}

previewButton.addEventListener("click", verifySource);
generateButton.addEventListener("click", generate);
sourceInput.addEventListener("input", markSourceChanged);
document.querySelectorAll('input[name="output-type"]').forEach((choice) => {
  choice.addEventListener("change", () => {
    $("#workflow").hidden = false;
    outputCard.hidden = true;
    if (previewIsCurrent) {
      $("#table-options").hidden = choice.value !== "table";
      $("#graph-options").hidden = choice.value !== "graph";
    }
    generateMessage.textContent = choice.value === "table"
      ? "Choose the table size, columns, and their order."
      : "Choose exact axes, y-axis units, a graph type, and confirm the data points.";
    updateGenerateAvailability();
  });
  $("#table-size").addEventListener("change", updateGenerateAvailability);
});
for (const selector of ["#x-field", "#y-field", "#y-units", "#graph-type"]) {
  $(selector).addEventListener("input", () => {
    $("#confirm-points").checked = false;
    updateGenerateAvailability();
  });
  $(selector).addEventListener("change", () => {
    $("#confirm-points").checked = false;
    updateGenerateAvailability();
  });
}
$("#confirm-points").addEventListener("change", updateGenerateAvailability);
for (const selector of ["#pattern", "#pattern-field", "#sort-field", "#sort-direction", "#limit"]) {
  $(selector).addEventListener("input", () => {
    $("#confirm-points").checked = false;
    updateGenerateAvailability();
  });
  $(selector).addEventListener("change", () => {
    $("#confirm-points").checked = false;
    updateGenerateAvailability();
  });
}
$("#instructions").addEventListener("input", () => {
  $("#confirm-points").checked = false;
  updateGenerateAvailability();
});
$("#file-input").addEventListener("change", (event) => loadFile(event.target.files[0]));
formatInput.addEventListener("change", () => {
  previewIsCurrent = false;
  $("#confirm-points").checked = false;
  updateGenerateAvailability();
  if (verifiedHeaders.length) generateMessage.textContent = "Input format changed — verify it again.";
});

const dropzone = $(".dropzone");
for (const eventName of ["dragenter", "dragover"]) {
  dropzone.addEventListener(eventName, (event) => {
    event.preventDefault();
    dropzone.classList.add("drag-over");
  });
}
for (const eventName of ["dragleave", "drop"]) {
  dropzone.addEventListener(eventName, (event) => {
    event.preventDefault();
    dropzone.classList.remove("drag-over");
  });
}
dropzone.addEventListener("drop", (event) => loadFile(event.dataTransfer.files[0]));

$("#download-button").addEventListener("click", () => {
  const blob = new Blob([outputEditor.value], { type: "application/x-tex;charset=utf-8" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = "formatted-data.tex";
  document.body.append(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(link.href);
});

updateSourceCount();
