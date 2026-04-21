import asyncio
import logging
import uuid
import shutil
import zipfile
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional

import aiofiles
from fastapi import FastAPI, UploadFile, HTTPException
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
from fastapi.middleware.cors import CORSMiddleware

from .config import settings

BINARY_PATH         = settings.BINARY_PATH.resolve()
TMP_DIR             = settings.TMP_DIR.resolve()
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

    try:
        job.progress = "Awaiting processing slot…"
        async with _semaphore:
            job.status   = JobStatus.PROCESSING
            job.progress = "Processando PDFs…"
            logger.info("[%s] Processing started", job.job_id)

            proc = await asyncio.create_subprocess_exec(
                str(BINARY_PATH),
                str(input1), str(input2),
                str(output_comp), str(output_a), str(output_b),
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

        job.progress = "Compressing results…"

        def create_zip():
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.write(output_comp, output_comp.name)
                zf.write(output_a,    output_a.name)
                zf.write(output_b,    output_b.name)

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
async def process(file1: UploadFile, file2: UploadFile):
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

    job          = Job(job_id=job_id, job_dir=job_dir)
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
        **({"error": job.error_detail} if job.status == JobStatus.ERROR else {}),
    }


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


@app.get("/health")
async def health_check():
    return {"status": "ok", "message": "API running"}
