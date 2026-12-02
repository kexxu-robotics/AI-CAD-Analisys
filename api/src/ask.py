"""One-page CAD PDF questions backed by the configured vision model."""

import asyncio
import json
import logging
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib import request

import aiofiles
import pymupdf
from fastapi import APIRouter, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ValidationError

from .config import settings
from .model_errors import ModelStreamError, is_context_limit_error, model_error_message
from .vlm import _direct_connection, _image_content, _read_stream, _request_data, partial_json_string

logger = logging.getLogger("pdf_comparator.ask")
router = APIRouter()
ASK_DIR = settings.TMP_DIR.resolve() / "ask"
MAX_BYTES = settings.ASK_MAX_FILE_SIZE_MB * 1024 * 1024
JOB_TTL_SECONDS = 3600

LOCATIONS = {
    "top_left": (0.0, 0.0, 0.58, 0.58),
    "top_center": (0.21, 0.0, 0.79, 0.58),
    "top_right": (0.42, 0.0, 1.0, 0.58),
    "center_left": (0.0, 0.21, 0.58, 0.79),
    "center": (0.21, 0.21, 0.79, 0.79),
    "center_right": (0.42, 0.21, 1.0, 0.79),
    "bottom_left": (0.0, 0.42, 0.58, 1.0),
    "bottom_center": (0.21, 0.42, 0.79, 1.0),
    "bottom_right": (0.42, 0.42, 1.0, 1.0),
    "unknown": (0.0, 0.0, 1.0, 1.0),
}


class ModelAnswer(BaseModel):
    answer: str
    evidence: str
    location: str
    uncertainty: str
    bbox: list[float] | None = None


@dataclass
class AskJob:
    job_id: str
    directory: Path
    question: str
    status: str = "pending"
    progress: str = "Waiting to start"
    result: dict | None = None
    error: str = ""
    page_ready: bool = False
    streamed_characters: int = 0
    stream_events: int = 0
    reasoning_characters: int = 0
    reasoning_preview: str = ""
    model_started_at: float = 0.0
    context_image_reduced: bool = False
    live_answer: str = ""
    live_evidence: str = ""


ask_jobs: dict[str, AskJob] = {}


def _render_for_model(source: Path, image_path: Path) -> str:
    with pymupdf.open(source) as document:
        page = document[0]
        scale = min(150 / 72, 2048 / max(page.rect.width, page.rect.height))
        page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).save(image_path)
        return page.get_text()[:2500]


def _parse_answer(payload: dict) -> ModelAnswer:
    content = payload["choices"][0]["message"]["content"]
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    if not isinstance(content, str):
        raise ValueError("Vision response is not text")
    content = content.strip()
    if content.startswith("```"):
        content = content.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    try:
        return ModelAnswer.model_validate_json(content)
    except ValidationError:
        start, end = content.find("{"), content.rfind("}")
        if start >= 0 and end > start:
            return ModelAnswer.model_validate_json(content[start:end + 1])
        raise


def _ask_model(image_path: Path, question: str, searchable_text: str,
               on_chunk: Callable[[str], None] | None = None,
               on_activity: Callable[[int], None] | None = None,
               on_context_retry: Callable[[], None] | None = None,
               on_reasoning: Callable[[str, int], None] | None = None) -> ModelAnswer:
    locations = ", ".join(LOCATIONS)
    prompt = (
        ("/no_think " if "qwen" in settings.VLM_MODEL.lower() else "")
        + "Answer the user's question about this one-page CAD drawing in English. "
        "Use only what is visible in the image. Do not invent values, units, or geometry. "
        "If you cannot confirm the answer, say so in answer and explain why in uncertainty. "
        "Quote the shortest visible label supporting the answer in evidence; use an empty string if none is legible. "
        f"Choose an approximate image area for that label from: {locations}. "
        "If you can locate the supporting label and feature, also provide bbox as "
        "[left,top,right,bottom] coordinates on a 0-1000 image grid, covering both. "
        "Use null for bbox if you cannot locate them. These are approximate visual coordinates, "
        "not CAD measurements. "
        f"Question: {question}\n"
    )
    if searchable_text.strip():
        prompt += (
            "Searchable PDF text follows. It may be incomplete or include text hidden by later edits; "
            "confirm it against the visible drawing before using it.\n"
            f"{searchable_text}\n"
        )
    prompt += (
        'Reply only with JSON: {"answer":"...","evidence":"...",'
        '"location":"top_right","uncertainty":"...","bbox":[550,150,800,400]}. '
        "Use one of the listed location values; use unknown when unsure."
    )
    body = {
        "model": settings.VLM_MODEL,
        "messages": [
            {"role": "system", "content": "You carefully answer questions about CAD drawings. Answer in English with visual evidence."},
            {"role": "user", "content": [
                {"type": "text", "text": prompt},
                _image_content(image_path),
            ]},
        ],
        "temperature": 0,
        "stream": settings.VLM_STREAM,
    }
    url = settings.VLM_BASE_URL.rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if settings.VLM_STREAM:
        headers["Accept"] = "text/event-stream"
    if settings.VLM_API_KEY:
        headers["Authorization"] = f"Bearer {settings.VLM_API_KEY}"
    opener = request.build_opener(request.ProxyHandler({})) if _direct_connection(url) else request.build_opener()
    for budget in (1200, 2400):
        body["max_tokens"] = budget
        for context_attempt in range(2):
            if on_chunk:
                on_chunk("")
            if on_activity:
                on_activity(0)
            if on_reasoning:
                on_reasoning("", 0)
            call = request.Request(
                url, data=_request_data(body, image_path, settings.VLM_MAX_BODY_MB * 1024 * 1024),
                headers=headers,
            )
            try:
                with opener.open(call, timeout=settings.VLM_TIMEOUT_SECONDS) as response:
                    payload = _read_stream(response, on_chunk, on_activity,
                                           on_reasoning) if settings.VLM_STREAM else json.load(response)
                break
            except ModelStreamError as error:
                if context_attempt or not is_context_limit_error(error):
                    raise
                target_bytes = int(len(json.dumps(body).encode("utf-8")) * 0.8)
                _request_data(body, image_path, target_bytes)
                logger.warning("Ask exceeded model context; retrying with a smaller image")
                if on_context_retry:
                    on_context_retry()
        try:
            return _parse_answer(payload)
        except (ValidationError, ValueError):
            content = payload.get("choices", [{}])[0].get("message", {}).get("content", "")
            truncated = payload.get("choices", [{}])[0].get("finish_reason") == "length"
            if budget == 1200 and (truncated or isinstance(content, str) and not content.strip().endswith("}")):
                logger.warning("Ask response truncated; retrying with a larger token budget")
                continue
            raise
    raise ValueError("Vision response remained incomplete after retry")


def _evidence_rect(page: pymupdf.Page, answer: ModelAnswer) -> tuple[pymupdf.Rect, str]:
    location = answer.location.strip().lower().replace(" ", "_")
    area = LOCATIONS.get(location, LOCATIONS["unknown"])
    page_rect = page.rect
    anchor_x = (area[0] + area[2]) / 2 * page_rect.width
    anchor_y = (area[1] + area[3]) / 2 * page_rect.height
    quote = answer.evidence.strip().strip('"\'')
    if quote and len(quote) <= 120:
        hits = page.search_for(quote)
        if hits:
            hit = min(hits, key=lambda rect: (rect.x0 + rect.x1 - 2 * anchor_x) ** 2
                      + (rect.y0 + rect.y1 - 2 * anchor_y) ** 2)
            clip = pymupdf.Rect(hit.x0 - 45, hit.y0 - 45, hit.x1 + 45, hit.y1 + 45) & page_rect
            return clip, "searchable_text"
    if answer.bbox and len(answer.bbox) == 4:
        left, top, right, bottom = answer.bbox
        if 0 <= left < right <= 1 and 0 <= top < bottom <= 1:
            left, top, right, bottom = (value * 1000 for value in answer.bbox)
        if 0 <= left < right <= 1000 and 0 <= top < bottom <= 1000:
            padding = 30
            clip = pymupdf.Rect(
                max(0, left - padding) / 1000 * page_rect.width,
                max(0, top - padding) / 1000 * page_rect.height,
                min(1000, right + padding) / 1000 * page_rect.width,
                min(1000, bottom + padding) / 1000 * page_rect.height,
            )
            return clip, "model_bbox"
    clip = pymupdf.Rect(area[0] * page_rect.width, area[1] * page_rect.height,
                        area[2] * page_rect.width, area[3] * page_rect.height)
    return clip, "approximate_area"


def _prepare_evidence(source: Path, answer: ModelAnswer, destination: Path, marked_pdf: Path) -> str:
    with pymupdf.open(source) as document:
        page = document[0]
        located = bool(answer.evidence.strip()) and answer.location.strip().lower().replace(" ", "_") in LOCATIONS \
            and answer.location.strip().lower().replace(" ", "_") != "unknown"
        clip, basis = _evidence_rect(page, answer) if located else (page.rect, "unlocated")
        scale = min(150 / 72, 2048 / max(clip.width, clip.height))
        page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=clip, alpha=False).save(destination)
        if located:
            annotation = page.add_rect_annot(clip)
            annotation.set_colors(stroke=(0.16, 0.42, 0.86))
            annotation.set_border(width=1.5)
            annotation.set_info(title="AI evidence area", content="Review this area against the original drawing.")
            annotation.update()
        document.save(marked_pdf)
        return basis


async def _run_ask_job(job: AskJob) -> None:
    source = job.directory / "source.pdf"
    image = job.directory / "page.png"
    phase = "render"
    try:
        job.status = "processing"
        job.progress = "Rendering the drawing..."
        searchable_text = await asyncio.to_thread(_render_for_model, source, image)
        job.page_ready = True
        job.progress = "Asking the vision model..."
        phase = "model"
        job.model_started_at = time.monotonic()
        def on_chunk(content: str) -> None:
            job.streamed_characters = len(content)
            job.live_answer = partial_json_string(content, "answer")
            job.live_evidence = partial_json_string(content, "evidence")
        def on_activity(count: int) -> None:
            job.stream_events = count
        def on_reasoning(preview: str, characters: int) -> None:
            job.reasoning_preview = preview
            job.reasoning_characters = characters
        def on_context_retry() -> None:
            job.context_image_reduced = True
            job.progress = "Model context full; retrying with a smaller image..."
        answer = await asyncio.to_thread(_ask_model, image, job.question, searchable_text,
                                          on_chunk, on_activity, on_context_retry,
                                          on_reasoning)
        job.progress = "Preparing visual evidence..."
        phase = "evidence"
        basis = await asyncio.to_thread(_prepare_evidence, source, answer,
                                        job.directory / "evidence.png", job.directory / "marked.pdf")
        job.result = {
            "answer": answer.answer,
            "evidence": answer.evidence,
            "location": answer.location if answer.location in LOCATIONS else "unknown",
            "uncertainty": answer.uncertainty,
            "evidence_basis": basis,
            "bbox": answer.bbox,
            "image_reduced_for_context": job.context_image_reduced,
            "page": 1,
        }
        (job.directory / "answer.json").write_text(json.dumps(job.result, ensure_ascii=False, indent=2), encoding="utf-8")
        job.status = "done"
        job.progress = "Done"
    except Exception as error:
        logger.exception("[%s] CAD question failed", job.job_id)
        job.status = "error"
        job.progress = "Failed"
        job.error = model_error_message(error) if phase == "model" else (
            "Could not render this drawing." if phase == "render" else
            "The answer was received, but visual evidence could not be prepared.")


async def _expire_job(job_id: str) -> None:
    await asyncio.sleep(JOB_TTL_SECONDS)
    job = ask_jobs.pop(job_id, None)
    if job:
        await asyncio.to_thread(shutil.rmtree, job.directory, ignore_errors=True)


@router.post("/ask", status_code=202)
async def ask_pdf(file: UploadFile, question: str = Form(...)):
    question = question.strip()
    if not question or len(question) > 500:
        raise HTTPException(status_code=400, detail="Enter a question of up to 500 characters")
    if not (settings.VLM_BASE_URL and settings.VLM_MODEL):
        raise HTTPException(status_code=503, detail="The vision model is not configured")

    job_id = str(uuid.uuid4())
    directory = ASK_DIR / job_id
    directory.mkdir(parents=True, exist_ok=True)
    source = directory / "source.pdf"
    try:
        total = 0
        async with aiofiles.open(source, "wb") as output:
            while chunk := await file.read(1024 * 1024):
                total += len(chunk)
                if total > MAX_BYTES:
                    raise HTTPException(status_code=413, detail=f"PDF exceeds {settings.ASK_MAX_FILE_SIZE_MB} MB")
                await output.write(chunk)
        async with aiofiles.open(source, "rb") as uploaded:
            if await uploaded.read(5) != b"%PDF-":
                raise HTTPException(status_code=400, detail="Upload a valid PDF")
        try:
            with pymupdf.open(source) as document:
                if len(document) != 1:
                    raise HTTPException(status_code=400, detail="This MVP accepts one-page PDFs only")
        except (pymupdf.FileDataError, pymupdf.EmptyFileError):
            raise HTTPException(status_code=400, detail="Upload a valid PDF") from None
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise

    job = AskJob(job_id=job_id, directory=directory, question=question)
    ask_jobs[job_id] = job
    asyncio.create_task(_run_ask_job(job))
    asyncio.create_task(_expire_job(job_id))
    return {"job_id": job_id}


@router.get("/ask/status/{job_id}")
async def ask_status(job_id: str):
    job = ask_jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Question job not found")
    return {
        "job_id": job.job_id,
        "status": job.status,
        "progress": job.progress,
        "live": {
            "page_ready": job.page_ready,
            "streamed_characters": job.streamed_characters,
            "stream_events": job.stream_events,
            "reasoning_characters": job.reasoning_characters,
            "reasoning_preview": job.reasoning_preview,
            "elapsed_seconds": int(time.monotonic() - job.model_started_at)
                               if job.model_started_at and job.status == "processing" else 0,
            "answer": job.live_answer,
            "evidence": job.live_evidence,
        },
        **({"result": job.result} if job.result else {}),
        **({"error": job.error} if job.error else {}),
    }


@router.get("/ask/file/{job_id}/{filename}")
async def ask_file(job_id: str, filename: str):
    media_types = {"source.pdf": "application/pdf", "marked.pdf": "application/pdf",
                   "page.png": "image/png", "evidence.png": "image/png", "answer.json": "application/json"}
    if filename not in media_types:
        raise HTTPException(status_code=404, detail="File not found")
    job = ask_jobs.get(job_id)
    if not job or (job.status != "done" and not (filename == "page.png" and job.page_ready)):
        raise HTTPException(status_code=404, detail="File not found")
    path = job.directory / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(path, media_type=media_types[filename])
