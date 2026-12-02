import asyncio
import logging
import time
import uuid
import shutil
import zipfile
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional

import aiofiles
from fastapi import FastAPI, UploadFile, HTTPException, Form
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .config import settings
from .ask import router as ask_router
from .vlm import build_explanation

BINARY_PATH         = settings.BINARY_PATH.resolve()
TMP_DIR             = settings.TMP_DIR.resolve()
STATIC_DIR          = Path(__file__).resolve().parent.parent / "static"
MAX_FILE_SIZE       = settings.MAX_FILE_SIZE_MB * 1024 * 1024
PROCESS_TIMEOUT     = settings.PROCESS_TIMEOUT_SECONDS
CHUNK_SIZE          = settings.CHUNK_SIZE_MB * 1024 * 1024
MAX_CONCURRENT_JOBS = settings.MAX_CONCURRENT_JOBS

logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("pdf_comparator")

_semaphore: asyncio.Semaphore


class JobStatus(str, Enum):
    PENDING    = "pending"
    PROCESSING = "processing"
    DONE       = "done"
    ERROR      = "error"


@dataclass
class Job:
    job_id:       str
    status:       JobStatus = JobStatus.PENDING
    progress:     str       = "Awaiting processing slot"
    job_dir:      Optional[Path] = None
    zip_path:     Optional[Path] = None
    error_detail: str = ""
    explain: bool = False
    explanation_status: str = "not_requested"
    explanation_error: str = ""
    focus_prompt: str = ""
    current_region: int = 0
    region_count: int = 0
    current_image_ready: bool = False
    streamed_characters: int = 0
    stream_events: int = 0
    reasoning_characters: int = 0
    reasoning_preview: str = ""
    model_started_at: float = 0.0
    live_fields: dict = field(default_factory=dict)
    completed_regions: list[dict] = field(default_factory=list)


jobs: dict[str, Job] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _semaphore
    _semaphore = asyncio.Semaphore(MAX_CONCURRENT_JOBS)

    TMP_DIR.mkdir(parents=True, exist_ok=True)
    
    if not BINARY_PATH.exists():
        raise RuntimeError(f"C++ binary not found: {BINARY_PATH}")
    yield


app = FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.include_router(ask_router)


@app.get("/", include_in_schema=False)
async def home():
    return FileResponse(STATIC_DIR / "index.html", media_type="text/html")


@app.get("/ask", include_in_schema=False)
async def ask_home():
    return FileResponse(STATIC_DIR / "ask.html", media_type="text/html")


@app.get("/ui/config", include_in_schema=False)
async def ui_config():
    return {
        "explanation_available": bool(settings.VLM_BASE_URL and settings.VLM_MODEL),
        "ask_available": bool(settings.VLM_BASE_URL and settings.VLM_MODEL),
        "max_file_size_mb": settings.MAX_FILE_SIZE_MB,
        "ask_max_file_size_mb": settings.ASK_MAX_FILE_SIZE_MB,
    }


def cleanup(path: Path):
    shutil.rmtree(path, ignore_errors=True)
    logger.debug("job dir cleaned: %s", path)


async def save_upload(upload: UploadFile, dest: Path) -> int:
    total = 0
    async with aiofiles.open(dest, "wb") as f:
        while True:
            chunk = await upload.read(CHUNK_SIZE)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_FILE_SIZE:
                raise HTTPException(
                    status_code=413,
                    detail=f"File exceeds the limit of {MAX_FILE_SIZE // (1024**2)} MB",
                )
            await f.write(chunk)
    return total


async def validate_pdf_magic(path: Path):
    async with aiofiles.open(path, "rb") as f:
        header = await f.read(5)
    if header != b"%PDF-":
        raise HTTPException(status_code=400, detail="This file is not a valid PDF")


async def run_job(job: Job, input1: Path, input2: Path):
    job_dir     = job.job_dir
    output_comp = job_dir / "comparison.pdf"
    output_a    = job_dir / "output_a.pdf"
    output_b    = job_dir / "output_b.pdf"
    zip_path    = job_dir / "results.zip"
    region_manifest = job_dir / "regions.json"
    explanation_path = job_dir / "changes.md"

    try:
        job.progress = "Awaiting processing slot…"
        async with _semaphore:
            job.status   = JobStatus.PROCESSING
            job.progress = "Comparing PDF pages…"
            logger.info("[%s] Processing started", job.job_id)

            command = [
                str(BINARY_PATH), str(input1), str(input2),
                str(output_comp), str(output_a), str(output_b),
            ]
            if job.explain:
                command.append(str(region_manifest))
            proc = await asyncio.create_subprocess_exec(
                *command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=job_dir,
            )

            try:
                _, stderr_bytes = await asyncio.wait_for(
                    proc.communicate(), timeout=PROCESS_TIMEOUT
                )
            except asyncio.TimeoutError:
                proc.kill()
                logger.warning("[%s] Timeout", job.job_id)
                job.status       = JobStatus.ERROR
                job.error_detail = "Processing timeout"
                return

        if proc.returncode != 0:
            logger.error("[%s] Binary error: %s", job.job_id, stderr_bytes.decode()[:500])
            job.status       = JobStatus.ERROR
            job.error_detail = "Internal processing error"
            return

        if not (output_comp.exists() and output_a.exists() and output_b.exists()):
            job.status       = JobStatus.ERROR
            job.error_detail = "Some output PDFs are missing"
            return

        if job.explain:
            job.progress = "Explaining visual changes…"
            try:
                def on_explanation_progress(event: dict) -> None:
                    kind = event["kind"]
                    if kind == "region_started":
                        job.current_region = event["index"]
                        job.region_count = event["total"]
                        job.current_image_ready = event["image_ready"]
                        job.live_fields = {}
                        job.streamed_characters = 0
                        job.stream_events = 0
                        job.reasoning_characters = 0
                        job.reasoning_preview = ""
                        job.model_started_at = time.monotonic()
                        job.progress = f"AI analyzing change {job.current_region}/{job.region_count}..."
                    elif kind == "stream":
                        job.live_fields = event["fields"]
                        job.streamed_characters = event["characters"]
                    elif kind == "stream_activity":
                        job.stream_events = event["events"]
                    elif kind == "reasoning":
                        job.reasoning_preview = event["preview"]
                        job.reasoning_characters = event["characters"]
                    elif kind == "region_done":
                        job.completed_regions.append({"index": event["index"],
                                                      "summary": event["summary"]})
                    elif kind == "model_error":
                        job.explanation_error = event["message"]
                        job.progress = "AI unavailable; preparing visual results..."
                report, job.explanation_status = await build_explanation(
                    region_manifest, settings, job.focus_prompt, on_explanation_progress)
            except Exception:
                logger.exception("[%s] Explanation failed", job.job_id)
                report = "# Changes\n\nThe explanation could not be generated. Review the marked comparison PDF.\n"
                job.explanation_status = "unavailable"
                job.explanation_error = "The AI explanation failed. The marked PDF is still available."
            await asyncio.to_thread(explanation_path.write_text, report, encoding="utf-8")

        job.progress = "Compressing results…"

        def create_zip():
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.write(output_comp, output_comp.name)
                zf.write(output_a,    output_a.name)
                zf.write(output_b,    output_b.name)
                if job.explain:
                    zf.write(explanation_path, explanation_path.name)

        await asyncio.to_thread(create_zip)

        job.zip_path = zip_path
        job.status   = JobStatus.DONE
        job.progress = "Done!"
        logger.info("[%s] Done", job.job_id)

    except Exception:
        logger.exception("[%s] Unexpected error", job.job_id)
        job.status       = JobStatus.ERROR
        job.error_detail = "Unexpected internal error"


@app.post("/process", status_code=202)
async def process(file1: UploadFile, file2: UploadFile, explain: bool = Form(False),
                  prompt: str = Form("")):
    focus_prompt = " ".join(prompt.split())
    if len(focus_prompt) > 500:
        raise HTTPException(status_code=400, detail="The AI focus prompt must be 500 characters or fewer")
    if focus_prompt and not explain:
        raise HTTPException(status_code=400, detail="An AI focus prompt requires explain=true")
    job_id  = str(uuid.uuid4())
    job_dir = TMP_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    input1 = job_dir / "a.pdf"
    input2 = job_dir / "b.pdf"

    try:
        await save_upload(file1, input1)
        await save_upload(file2, input2)
        await validate_pdf_magic(input1)
        await validate_pdf_magic(input2)
    except HTTPException:
        cleanup(job_dir)
        raise

    job          = Job(job_id=job_id, job_dir=job_dir, explain=explain,
                       focus_prompt=focus_prompt,
                       explanation_status="pending" if explain else "not_requested")
    jobs[job_id] = job

    asyncio.create_task(run_job(job, input1, input2))

    logger.info("[%s] Job created", job_id)
    return {"job_id": job_id}


@app.get("/status/{job_id}")
async def get_status(job_id: str):
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return {
        "job_id":   job.job_id,
        "status":   job.status,
        "progress": job.progress,
        **({"analysis": {
            "current_region": job.current_region,
            "total_regions": job.region_count,
            "image_ready": job.current_image_ready,
            "streamed_characters": job.streamed_characters,
            "stream_events": job.stream_events,
            "reasoning_characters": job.reasoning_characters,
            "reasoning_preview": job.reasoning_preview,
            "elapsed_seconds": int(time.monotonic() - job.model_started_at)
                               if job.model_started_at and job.status == JobStatus.PROCESSING else 0,
            "fields": job.live_fields,
            "completed": job.completed_regions,
        }} if job.explain else {}),
        **({"explanation_status": job.explanation_status} if job.explain else {}),
        **({"explanation_error": job.explanation_error} if job.explanation_error else {}),
        **({"error": job.error_detail} if job.status == JobStatus.ERROR else {}),
    }


@app.get("/analysis/{job_id}/region/{index}.png")
async def get_analysis_image(job_id: str, index: int):
    job = jobs.get(job_id)
    if not job or not job.explain or index < 1 or index > job.current_region:
        raise HTTPException(status_code=404, detail="Analysis image not found")
    path = job.job_dir / "regions" / f"{index}_pair.png"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Analysis image not found")
    return FileResponse(path, media_type="image/png")


@app.get("/result/{job_id}")
async def get_result(job_id: str):
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.DONE:
        raise HTTPException(status_code=409, detail=f"Job not ready: {job.status}")

    jobs.pop(job_id, None)

    return FileResponse(
        path=job.zip_path,
        media_type="application/zip",
        filename="results.zip",
        background=BackgroundTask(cleanup, job.job_dir),
    )


@app.get("/result/{job_id}/file/{filename}")
async def get_result_file(job_id: str, filename: str):
    allowed = {
        "comparison.pdf": "application/pdf",
        "output_a.pdf": "application/pdf",
        "output_b.pdf": "application/pdf",
        "changes.md": "text/plain; charset=utf-8",
    }
    if filename not in allowed:
        raise HTTPException(status_code=404, detail="Result file not found")
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != JobStatus.DONE:
        raise HTTPException(status_code=409, detail=f"Job not ready: {job.status}")
    path = job.job_dir / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Result file not found")
    return FileResponse(path, media_type=allowed[filename])


@app.get("/health")
async def health_check():
    return {"status": "ok", "message": "API running"}
