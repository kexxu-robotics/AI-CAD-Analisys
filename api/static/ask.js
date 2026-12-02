const byId = (id) => document.getElementById(id);
let selectedFile = null;
let previewUrl = null;
let markedUrl = null;
let evidenceUrl = null;
let modelAvailable = false;
let maxFileSizeMb = 20;
let busy = false;
let liveImageJobId = null;

function setStatus(message, kind = "idle") {
  byId("ask-status").textContent = message;
  byId("ask-status-line").className = `status-line ${kind}`;
}

function updateButton() {
  byId("ask-submit").disabled = busy || !modelAvailable || !selectedFile || !byId("question").value.trim();
  byId("ask-submit-label").textContent = busy ? "Analyzing..." : "Ask drawing";
  byId("ask-file").disabled = busy;
  byId("ask-select").disabled = busy;
  byId("question").disabled = busy;
}

function clearResult() {
  byId("ask-result").hidden = true;
  byId("ask-live").hidden = true;
  byId("ask-live-image").hidden = true;
  byId("ask-live-image").removeAttribute("src");
  byId("ask-live-image-note").hidden = false;
  liveImageJobId = null;
  byId("ask-result-pdf").removeAttribute("src");
  byId("answer-image").removeAttribute("src");
  if (markedUrl) URL.revokeObjectURL(markedUrl);
  if (evidenceUrl) URL.revokeObjectURL(evidenceUrl);
  markedUrl = null;
  evidenceUrl = null;
}

function showLive(jobId) {
  byId("ask-live-answer").textContent = "Waiting for model output...";
  byId("ask-live-evidence").textContent = "Waiting for model output...";
  byId("ask-live-tokens").textContent = "";
  byId("ask-live-reasoning").hidden = true;
  byId("ask-live-reasoning-text").textContent = "";
  byId("ask-live").hidden = false;
  byId("ask-live").scrollIntoView({ behavior: "smooth", block: "start" });
}

function updateLive(jobId, status) {
  const live = status.live || {};
  if (live.page_ready && liveImageJobId !== jobId) {
    byId("ask-live-image").src = `/ask/file/${encodeURIComponent(jobId)}/page.png`;
    byId("ask-live-image").hidden = false;
    byId("ask-live-image-note").hidden = true;
    liveImageJobId = jobId;
  }
  const pendingText = live.reasoning_characters
    ? "Model reasoning is arriving; preparing the structured answer..."
    : "Waiting for model output...";
  byId("ask-live-answer").textContent = live.answer || pendingText;
  byId("ask-live-evidence").textContent = live.evidence || pendingText;
  byId("ask-live-reasoning-text").textContent = live.reasoning_preview || "";
  byId("ask-live-reasoning").hidden = !live.reasoning_preview;
  const elapsed = live.elapsed_seconds ? ` · ${live.elapsed_seconds}s elapsed` : "";
  byId("ask-live-tokens").textContent = live.streamed_characters
    ? `${live.streamed_characters} answer characters received${elapsed}`
    : live.reasoning_characters
      ? `${live.reasoning_characters} model reasoning characters received${elapsed}`
    : live.stream_events
      ? `Model active · ${live.stream_events} stream updates received${elapsed}. Preparing the answer...`
      : `Waiting for the first model update${elapsed}...`;
}

function chooseFile(file) {
  if (busy || !file) return;
  if (!file.name.toLowerCase().endsWith(".pdf")) {
    setStatus("Choose a file with a .pdf extension.", "error");
    return;
  }
  if (file.size > maxFileSizeMb * 1024 * 1024) {
    setStatus(`This file exceeds the ${maxFileSizeMb} MB limit.`, "error");
    return;
  }
  clearResult();
  selectedFile = file;
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  previewUrl = URL.createObjectURL(file);
  byId("ask-preview").src = `${previewUrl}#toolbar=0&navpanes=0`;
  byId("ask-preview").hidden = false;
  byId("ask-empty").hidden = true;
  byId("ask-card").classList.add("has-file");
  byId("ask-name").textContent = file.name;
  byId("ask-size").textContent = `${(file.size / (1024 * 1024)).toLocaleString("en-US", { maximumFractionDigits: 1 })} MB`;
  updateButton();
  setStatus(modelAvailable ? "Drawing loaded. Enter a question." : "Drawing loaded. The vision model is not configured on this server.");
}

async function jsonResponse(response) {
  if (response.ok) return response.json();
  let message = `HTTP ${response.status}`;
  try {
    const body = await response.json();
    if (typeof body.detail === "string") message = body.detail;
  } catch { /* Keep the HTTP status. */ }
  throw new Error(message);
}

function showView(view) {
  const url = view === "marked" ? markedUrl : previewUrl;
  if (!url) return;
  byId("ask-result-pdf").src = `${url}#toolbar=1&navpanes=0`;
  byId("ask-result-pdf").title = view === "marked" ? "PDF with evidence area marked" : "Original PDF";
  byId("ask-open-pdf").href = url;
  for (const tab of document.querySelectorAll("[data-ask-view]")) {
    const active = tab.dataset.askView === view;
    tab.classList.toggle("active", active);
    tab.setAttribute("aria-pressed", String(active));
  }
}

async function waitForJob(jobId) {
  for (;;) {
    await new Promise((resolve) => setTimeout(resolve, 1600));
    const status = await jsonResponse(await fetch(`/ask/status/${encodeURIComponent(jobId)}`, { cache: "no-store" }));
    updateLive(jobId, status);
    if (status.status === "error") throw new Error(status.error || "The question could not be answered.");
    if (status.status === "done") return status.result;
    setStatus(status.progress || "Analyzing the drawing...", "busy");
  }
}

async function showResult(jobId, result) {
  setStatus("Loading the evidence area...", "busy");
  const [markedResponse, evidenceResponse] = await Promise.all([
    fetch(`/ask/file/${encodeURIComponent(jobId)}/marked.pdf`),
    fetch(`/ask/file/${encodeURIComponent(jobId)}/evidence.png`),
  ]);
  if (!markedResponse.ok || !evidenceResponse.ok) throw new Error("Could not load the visual evidence.");
  markedUrl = URL.createObjectURL(await markedResponse.blob());
  evidenceUrl = URL.createObjectURL(await evidenceResponse.blob());
  byId("answer-text").textContent = result.answer;
  byId("answer-quote").textContent = result.evidence ? `Visible label: “${result.evidence}”` : "No readable label was confirmed.";
  byId("answer-location").textContent = result.location.replaceAll("_", " ");
  byId("answer-image").src = evidenceUrl;
  byId("answer-basis").textContent = result.evidence_basis === "searchable_text"
    ? "The box is anchored to searchable text in the PDF. Verify the visible drawing."
    : ["approximate_area", "model_bbox"].includes(result.evidence_basis)
      ? "The box covers an approximate area selected by the vision model. Verify the visible drawing."
      : "No supporting location was confirmed, so the PDF has no evidence box.";
  const contextNote = result.image_reduced_for_context
    ? "The drawing image was reduced to fit the model context. Verify small labels in the original PDF."
    : "";
  const uncertainty = [result.uncertainty, contextNote].filter(Boolean).join(" ");
  byId("answer-uncertainty").textContent = uncertainty;
  byId("answer-uncertainty").hidden = !uncertainty;
  byId("ask-download").href = markedUrl;
  showView("marked");
  byId("ask-result").hidden = false;
  byId("ask-live").hidden = true;
  byId("ask-result").scrollIntoView({ behavior: "smooth", block: "start" });
  setStatus("Answer ready. Check the marked area in the PDF.");
}

async function submitQuestion() {
  if (busy || !modelAvailable || !selectedFile || !byId("question").value.trim()) return;
  busy = true;
  updateButton();
  clearResult();
  setStatus("Uploading the drawing...", "busy");
  const form = new FormData();
  form.append("file", selectedFile, selectedFile.name);
  form.append("question", byId("question").value.trim());
  try {
    const created = await jsonResponse(await fetch("/ask", { method: "POST", body: form }));
    showLive(created.job_id);
    const result = await waitForJob(created.job_id);
    await showResult(created.job_id, result);
  } catch (error) {
    byId("ask-live").hidden = true;
    setStatus(error.message || "Could not answer this question.", "error");
    byId("ask-status-line").scrollIntoView({ behavior: "smooth", block: "center" });
  } finally {
    busy = false;
    updateButton();
  }
}

const fileInput = byId("ask-file");
const dropZone = byId("ask-drop");
byId("ask-select").addEventListener("click", () => fileInput.click());
dropZone.addEventListener("click", (event) => { if (!busy && event.target !== fileInput) fileInput.click(); });
dropZone.addEventListener("keydown", (event) => {
  if ((event.key === "Enter" || event.key === " ") && !busy) {
    event.preventDefault();
    fileInput.click();
  }
});
fileInput.addEventListener("change", () => chooseFile(fileInput.files[0]));
for (const eventName of ["dragenter", "dragover"]) {
  dropZone.addEventListener(eventName, (event) => {
    event.preventDefault();
    if (!busy) byId("ask-card").classList.add("dragging");
  });
}
for (const eventName of ["dragleave", "drop"]) {
  dropZone.addEventListener(eventName, (event) => {
    event.preventDefault();
    byId("ask-card").classList.remove("dragging");
    if (eventName === "drop") chooseFile(event.dataTransfer.files[0]);
  });
}
byId("question").addEventListener("input", () => { clearResult(); updateButton(); });
byId("ask-submit").addEventListener("click", submitQuestion);
for (const tab of document.querySelectorAll("[data-ask-view]")) tab.addEventListener("click", () => showView(tab.dataset.askView));

fetch("/ui/config")
  .then(jsonResponse)
  .then((config) => {
    maxFileSizeMb = config.ask_max_file_size_mb || 20;
    modelAvailable = Boolean(config.ask_available);
    byId("ask-size").textContent = `Up to ${maxFileSizeMb} MB`;
    if (!modelAvailable) {
      byId("ask-model-hint").textContent = "The vision model is not configured on this server. Upload preview remains available.";
      setStatus("Vision model unavailable. Configure it on the server to ask a question.");
    }
    updateButton();
  })
  .catch(() => setStatus("Could not check the model configuration.", "error"));
