import {getDocument, GlobalWorkerOptions} from "./pdfjs/pdf.min.mjs";
GlobalWorkerOptions.workerSrc = "/static/pdfjs/pdf.worker.min.mjs";
const get = id => document.getElementById(id);
const pane = document.querySelector("main");
const canvas = document.querySelector("canvas");
const nav = document.querySelector("nav");
const params = new URLSearchParams(location.hash.slice(1));
const source = new URL(params.get("file"), location.origin);
let doc, index = 1, enlarged = false, pending = 0, renderTask;
async function draw() {
  if (!doc) return;
  const ticket = ++pending;
  renderTask?.cancel();
  const page = await doc.getPage(index);
  if (ticket !== pending) return;
  const base = page.getViewport({scale: 1});
  const scale = Math.min((pane.clientWidth-18)/base.width, (pane.clientHeight-18)/base.height);
  if (scale <= 0) return;
  const view = page.getViewport({scale: scale * (enlarged ? 2 : 1)});
  canvas.width = Math.ceil(view.width * 1.5);
  canvas.height = Math.ceil(view.height * 1.5);
  canvas.style.width = view.width + "px";
  canvas.style.height = view.height + "px";
  get("prev").disabled = index === 1;
  get("next").disabled = index === doc.numPages;
  get("page").textContent = "Page " + index + " of " + doc.numPages;
  renderTask = page.render({canvasContext:canvas.getContext("2d"),viewport:view,transform:[1.5,0,0,1.5,0,0]});
  try { await renderTask.promise; } catch (error) { if (error.name === "RenderingCancelledException") return; throw error; }
  canvas.hidden = false;
  get("note").hidden = true;
}
function refresh() { draw().catch(() => { get("note").hidden=false; get("note").textContent="Preview unavailable. Open the PDF to review it."; }); }
try {
  if (source.protocol !== "blob:" || source.origin !== location.origin) throw Error();
  doc = await getDocument({url:source.href,isEvalSupported:false}).promise;
  nav.hidden = !params.has("controls");
  get("prev").onclick = () => { if (index > 1) { index--; refresh(); } };
  get("next").onclick = () => { if (index < doc.numPages) { index++; refresh(); } };
  get("zoom").onclick = () => { enlarged = !enlarged; get("zoom").textContent=enlarged ? "Fit page" : "Zoom in"; refresh(); };
  new ResizeObserver(refresh).observe(pane);
} catch { get("note").textContent="Preview unavailable for this PDF."; }

// Switching PDF tabs updates the blob URL inside this frame's fragment.
window.addEventListener("hashchange", () => location.reload());
