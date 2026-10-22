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
  generateButton.disabled = true;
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

function populateFieldControls(headers) {
  const fieldList = $("#field-list");
  const patternField = $("#pattern-field");
  const sortField = $("#sort-field");
  fieldList.replaceChildren();
  patternField.replaceChildren();
  sortField.replaceChildren(makeOption("", "Keep input order"));
  for (const field of headers) {
    const label = document.createElement("label");
    label.className = "field-chip";
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.value = field;
    checkbox.checked = true;
    checkbox.setAttribute("aria-label", `Include ${field}`);
    const text = document.createElement("span");
    text.textContent = field;
    label.append(checkbox, text);
    fieldList.append(label);
    patternField.append(makeOption(field, field));
    sortField.append(makeOption(field, field));
  }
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
    previewIsCurrent = true;
    generateButton.disabled = false;
    generateMessage.textContent = "Input verified. Choose your format, then generate.";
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
  return [...$("#field-list").querySelectorAll("input:checked")].map((input) => input.value);
}

async function generate() {
  showError(sourceError, "");
  generateMessage.textContent = "";
  if (!previewIsCurrent) {
    generateMessage.textContent = "Verify and preview the current source before generating.";
    return;
  }
  const fields = selectedFields();
  if (!fields.length) {
    generateMessage.textContent = "Select at least one field to include.";
    return;
  }
  setBusy(generateButton, true, "Generating…");
  try {
    const result = await requestJson("/api/generate", {
      source: sourceInput.value,
      format: formatInput.value,
      options: {
        fields,
        pattern: $("#pattern").value,
        pattern_field: $("#pattern-field").value,
        title: $("#title").value,
        layout: $("#layout").value,
        orientation: $("#orientation").value,
        font_size: Number($("#font-size").value),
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
    generateButton.disabled = !previewIsCurrent;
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
$("#file-input").addEventListener("change", (event) => loadFile(event.target.files[0]));
formatInput.addEventListener("change", () => {
  previewIsCurrent = false;
  generateButton.disabled = true;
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
