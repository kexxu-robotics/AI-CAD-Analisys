const byId = (id) => document.getElementById(id);

const files = { a: null, b: null };
const inputUrls = { a: null, b: null };
const resultUrls = { comparison: null, a: null, b: null };
let busy = false;
let maxFileSizeMb = 500;
let liveImageRegion = 0;

function setStatus(message, kind = "idle") {
  byId("status-text").textContent = message;
  byId("status-line").className = `status-line ${kind}`;
}

function formatSize(bytes) {
  return `${(bytes / (1024 * 1024)).toLocaleString("en-US", { maximumFractionDigits: 1 })} MB`;
}

function updateControls() {
  byId("compare").disabled = busy || !files.a || !files.b;
  byId("compare-label").textContent = busy ? "Comparing..." : "Compare PDFs";
  byId("compare-prompt").disabled = busy || byId("explain").disabled || !byId("explain").checked;
  for (const side of ["a", "b"]) {
    byId(`file-${side}`).disabled = busy;
    byId(`select-${side}`).disabled = busy;
  }
}

function clearResults() {
  byId("results").hidden = true;
  byId("compare-live").hidden = true;
  byId("compare-live-image").hidden = true;
  byId("compare-live-image").removeAttribute("src");
  byId("compare-live-image-note").hidden = false;
  liveImageRegion = 0;
  byId("result-pdf").removeAttribute("src");
  for (const key of Object.keys(resultUrls)) {
    if (resultUrls[key]) URL.revokeObjectURL(resultUrls[key]);
    resultUrls[key] = null;
  }
}

function showLive() {
  byId("compare-live-count").textContent = "Preparing the image pairs...";
  for (const field of ["before", "after", "change"]) {
    byId(`compare-live-${field}`).textContent = "Waiting for model output...";
  }
  byId("compare-live-tokens").textContent = "";
  byId("compare-live-reasoning").hidden = true;
  byId("compare-live-reasoning-text").textContent = "";
  byId("compare-live-completed").replaceChildren();
  byId("compare-live").hidden = false;
  byId("compare-live").scrollIntoView({ behavior: "smooth", block: "start" });
}

function updateLive(jobId, status) {
  const analysis = status.analysis;
  if (!analysis || byId("compare-live").hidden) return;
  const index = analysis.current_region || 0;
  const total = analysis.total_regions || 0;
  if (index) {
    byId("compare-live-count").textContent = `Change ${index} of ${total}`;
    if (index !== liveImageRegion) {
      const image = byId("compare-live-image");
      image.hidden = !analysis.image_ready;
      byId("compare-live-image-note").hidden = Boolean(analysis.image_ready);
      if (analysis.image_ready) image.src = `/analysis/${encodeURIComponent(jobId)}/region/${index}.png`;
      liveImageRegion = index;
    }
  }
  const pendingText = analysis.reasoning_characters
    ? "Model reasoning is arriving; preparing the structured answer..."
    : "Waiting for model output...";
  for (const field of ["before", "after", "change"]) {
    byId(`compare-live-${field}`).textContent = analysis.fields?.[field] || pendingText;
  }
  byId("compare-live-reasoning-text").textContent = analysis.reasoning_preview || "";
  byId("compare-live-reasoning").hidden = !analysis.reasoning_preview;
  const elapsed = analysis.elapsed_seconds ? ` · ${analysis.elapsed_seconds}s elapsed` : "";
  byId("compare-live-tokens").textContent = analysis.streamed_characters
    ? `${analysis.streamed_characters} answer characters received${elapsed}`
    : analysis.reasoning_characters
      ? `${analysis.reasoning_characters} model reasoning characters received${elapsed}`
    : analysis.stream_events
      ? `Model active · ${analysis.stream_events} stream updates received${elapsed}. Preparing the answer...`
      : `Waiting for the first model update${elapsed}...`;
  const completed = byId("compare-live-completed");
  completed.replaceChildren();
  for (const item of analysis.completed || []) {
    const entry = document.createElement("li");
    entry.textContent = `Change ${item.index}: ${item.summary}`;
    completed.appendChild(entry);
  }
}

function chooseFile(side, file) {
  if (busy || !file) return;
  if (!file.name.toLowerCase().endsWith(".pdf")) {
    setStatus("Choose a file with a .pdf extension.", "error");
    return;
  }
  if (file.size > maxFileSizeMb * 1024 * 1024) {
    setStatus(`This file exceeds the ${maxFileSizeMb} MB limit.`, "error");
    return;
  }

  clearResults();
  files[side] = file;
  if (inputUrls[side]) URL.revokeObjectURL(inputUrls[side]);
  inputUrls[side] = URL.createObjectURL(file);
  byId(`preview-${side}`).src = `${inputUrls[side]}#toolbar=0&navpanes=0`;
  byId(`preview-${side}`).hidden = false;
  byId(`empty-${side}`).hidden = true;
  byId(`card-${side}`).classList.add("has-file");
  byId(`name-${side}`).textContent = file.name;
  byId(`size-${side}`).textContent = `PDF · ${formatSize(file.size)}`;
  updateControls();
  setStatus(files.a && files.b ? "Both PDFs are ready to compare." : "Choose the other PDF to continue.");
}

function setupUpload(side) {
  const input = byId(`file-${side}`);
  const card = byId(`card-${side}`);
  const zone = byId(`drop-${side}`);
  byId(`select-${side}`).addEventListener("click", () => input.click());
  zone.addEventListener("click", (event) => { if (!busy && event.target !== input) input.click(); });
  zone.addEventListener("keydown", (event) => {
    if ((event.key === "Enter" || event.key === " ") && !busy) {
      event.preventDefault();
      input.click();
    }
  });
  input.addEventListener("change", () => chooseFile(side, input.files[0]));
  for (const eventName of ["dragenter", "dragover"]) {
    zone.addEventListener(eventName, (event) => {
      event.preventDefault();
      if (!busy) card.classList.add("dragging");
    });
  }
  for (const eventName of ["dragleave", "drop"]) {
    zone.addEventListener(eventName, (event) => {
      event.preventDefault();
      card.classList.remove("dragging");
      if (eventName === "drop") chooseFile(side, event.dataTransfer.files[0]);
    });
  }
}

async function jsonResponse(response) {
  if (response.ok) return response.json();
  let detail = `HTTP error ${response.status}`;
  try {
    const payload = await response.json();
    if (typeof payload.detail === "string") detail = payload.detail;
  } catch { /* Keep the HTTP status when the response is not JSON. */ }
  throw new Error(detail);
}

const wait = (milliseconds) => new Promise((resolve) => setTimeout(resolve, milliseconds));

async function waitForJob(jobId) {
  for (;;) {
    await wait(1600);
    const status = await jsonResponse(await fetch(`/status/${encodeURIComponent(jobId)}`, { cache: "no-store" }));
    updateLive(jobId, status);
    if (status.status === "error") throw new Error(status.error || "The comparison failed.");
    if (status.status === "done") return status;
    setStatus(status.progress || "Processing the PDFs...", "busy");
  }
}

function addReportParagraph(parent, text, className = "") {
  const paragraph = document.createElement("p");
  paragraph.textContent = text;
  if (className) paragraph.className = className;
  parent.appendChild(paragraph);
}

function renderReport(markdown) {
  const container = byId("report-content");
  container.replaceChildren();
  if (!markdown) {
    addReportParagraph(container, "The marked PDF is ready. AI explanation was not requested.", "report-empty");
    return;
  }

  let body = container;
  for (const rawLine of markdown.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith("# ")) continue;
    if (line.startsWith("## ")) {
      const card = document.createElement("section");
      card.className = "change-card";
      const title = document.createElement("h4");
      title.textContent = line.slice(3);
      card.appendChild(title);
      body = document.createElement("div");
      body.className = "change-body";
      card.appendChild(body);
      container.appendChild(card);
    } else if (line.startsWith("- ")) {
      const text = line.slice(2);
      const split = text.indexOf(":");
      if (split > 0) {
        const paragraph = document.createElement("p");
        const label = document.createElement("strong");
        label.textContent = text.slice(0, split);
        paragraph.append(label, document.createTextNode(text.slice(split + 1).trim()));
        body.appendChild(paragraph);
      } else {
        addReportParagraph(body, text);
      }
    } else {
      addReportParagraph(body, line, body === container ? "report-intro" : "");
    }
  }
}

function showView(view) {
  const url = resultUrls[view];
  if (!url) return;
  byId("result-pdf").src = `${url}#toolbar=1&navpanes=0`;
  byId("result-pdf").title = view === "comparison" ? "Marked comparison PDF" : `${view === "a" ? "Earlier" : "Revised"} PDF`;
  byId("open-pdf").href = url;
  for (const tab of document.querySelectorAll(".viewer-tab")) {
    const active = tab.dataset.view === view;
    tab.classList.toggle("active", active);
    tab.setAttribute("aria-pressed", String(active));
  }
}

async function fetchFile(jobId, name) {
  const response = await fetch(`/result/${encodeURIComponent(jobId)}/file/${name}`);
  if (!response.ok) throw new Error(`Could not open ${name}.`);
  return response;
}

async function showResults(jobId, status, explanationRequested) {
  setStatus("Loading the marked PDF and change summary...", "busy");
  const names = ["comparison.pdf", "output_a.pdf", "output_b.pdf"];
  const responses = await Promise.all(names.map((name) => fetchFile(jobId, name)));
  const blobs = await Promise.all(responses.map((response) => response.blob()));
  for (let index = 0; index < names.length; index++) {
    const key = ["comparison", "a", "b"][index];
    resultUrls[key] = URL.createObjectURL(blobs[index]);
  }

  let report = "";
  if (explanationRequested) {
    const response = await fetchFile(jobId, "changes.md");
    report = await response.text();
  }
  renderReport(report);
  showView("comparison");
  byId("download").href = `/result/${encodeURIComponent(jobId)}`;
  const explanationStatus = status.explanation_status;
  const badge = byId("result-badge");
  badge.classList.toggle("partial", explanationRequested && explanationStatus !== "ready");
  badge.textContent = !explanationRequested ? "PDF ready" :
    explanationStatus === "ready" ? "Analysis ready" :
    explanationStatus === "partial" ? "Partial analysis" : "Explanation unavailable";
  byId("results").hidden = false;
  byId("compare-live").hidden = true;
  byId("results").scrollIntoView({ behavior: "smooth", block: "start" });
  setStatus(status.explanation_error
    ? `The marked PDF is ready. ${status.explanation_error}`
    : explanationRequested && explanationStatus !== "ready"
      ? "The PDF is ready. Some explanations could not be generated."
      : "Comparison complete. Review the marked PDF and summary below.",
  status.explanation_error ? "error" : "idle");
}

async function compare() {
  if (busy || !files.a || !files.b) return;
  busy = true;
  updateControls();
  clearResults();
  setStatus("Uploading both PDFs...", "busy");
  const explanationRequested = byId("explain").checked;
  const form = new FormData();
  form.append("file1", files.a, files.a.name);
  form.append("file2", files.b, files.b.name);
  form.append("explain", String(explanationRequested));
  if (explanationRequested && byId("compare-prompt").value.trim()) {
    form.append("prompt", byId("compare-prompt").value.trim());
  }
  try {
    const created = await jsonResponse(await fetch("/process", { method: "POST", body: form }));
    if (explanationRequested) showLive();
    setStatus("Comparing pages and locating changes...", "busy");
    const status = await waitForJob(created.job_id);
    await showResults(created.job_id, status, explanationRequested);
  } catch (error) {
    byId("compare-live").hidden = true;
    setStatus(error.message || "Could not complete the comparison.", "error");
    byId("status-line").scrollIntoView({ behavior: "smooth", block: "center" });
  } finally {
    busy = false;
    updateControls();
  }
}

async function loadConfiguration() {
  try {
    const config = await jsonResponse(await fetch("/ui/config"));
    maxFileSizeMb = config.max_file_size_mb || 500;
    if (!config.explanation_available) {
      byId("explain").checked = false;
      byId("explain").disabled = true;
      byId("explain-hint").textContent = "Configure a vision model on the server to enable this.";
    }
    updateControls();
    for (const side of ["a", "b"]) byId(`size-${side}`).textContent = `Up to ${maxFileSizeMb} MB`;
  } catch {
    byId("explain-hint").textContent = "Could not verify the model configuration.";
  }
}

for (const side of ["a", "b"]) setupUpload(side);
for (const tab of document.querySelectorAll(".viewer-tab")) {
  tab.addEventListener("click", () => showView(tab.dataset.view));
}
byId("compare").addEventListener("click", compare);
byId("explain").addEventListener("change", updateControls);
loadConfiguration();
