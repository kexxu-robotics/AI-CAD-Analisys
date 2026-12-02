import asyncio
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

from fastapi import HTTPException

os.environ.setdefault("BINARY_PATH", sys.executable)
os.environ.setdefault("TMP_DIR", "tmp")
os.environ.setdefault("CORS_ORIGINS", "*")

from api.src import main  # noqa: E402


class ResultPreviewTests(unittest.TestCase):
    def test_compare_status_reports_model_activity(self):
        job = main.Job(job_id="activity-test", explain=True,
                       status=main.JobStatus.PROCESSING, stream_events=9,
                       reasoning_characters=17, reasoning_preview="checking the crop",
                       model_started_at=time.monotonic() - 5)
        main.jobs[job.job_id] = job
        try:
            status = asyncio.run(main.get_status(job.job_id))
            self.assertEqual(status["analysis"]["stream_events"], 9)
            self.assertEqual(status["analysis"]["reasoning_preview"], "checking the crop")
            self.assertGreaterEqual(status["analysis"]["elapsed_seconds"], 5)
        finally:
            main.jobs.pop(job.job_id, None)

    def test_current_region_image_is_available_during_analysis(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "regions").mkdir()
            image = directory / "regions" / "1_pair.png"
            image.write_bytes(b"png-test")
            job = main.Job(job_id="region-test", job_dir=directory, explain=True,
                           current_region=1, region_count=1)
            main.jobs[job.job_id] = job
            try:
                response = asyncio.run(main.get_analysis_image(job.job_id, 1))
                self.assertEqual(Path(response.path), image)
                with self.assertRaises(HTTPException):
                    asyncio.run(main.get_analysis_image(job.job_id, 2))
            finally:
                main.jobs.pop(job.job_id, None)

    def test_preview_requires_completed_job_and_allowed_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            pdf = directory / "comparison.pdf"
            pdf.write_bytes(b"%PDF-test")
            job = main.Job(job_id="preview-test", job_dir=directory)
            main.jobs[job.job_id] = job
            try:
                with self.assertRaises(HTTPException) as pending:
                    asyncio.run(main.get_result_file(job.job_id, "comparison.pdf"))
                self.assertEqual(pending.exception.status_code, 409)

                job.status = main.JobStatus.DONE
                response = asyncio.run(main.get_result_file(job.job_id, "comparison.pdf"))
                self.assertEqual(Path(response.path), pdf)
                self.assertEqual(response.media_type, "application/pdf")

                with self.assertRaises(HTTPException) as denied:
                    asyncio.run(main.get_result_file(job.job_id, "../a.pdf"))
                self.assertEqual(denied.exception.status_code, 404)
            finally:
                main.jobs.pop(job.job_id, None)


if __name__ == "__main__":
    unittest.main()
