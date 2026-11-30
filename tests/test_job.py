import asyncio
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import ANY, AsyncMock, patch
from fastapi import HTTPException

os.environ.setdefault("BINARY_PATH", sys.executable)
os.environ.setdefault("TMP_DIR", "tmp")
os.environ.setdefault("CORS_ORIGINS", "*")

from api.src import main  # noqa: E402


class FakeProcess:
    returncode = 0

    async def communicate(self):
        return b"", b""


class JobTests(unittest.TestCase):
    def run_case(self, explain: bool, focus_prompt: str = ""):
        with tempfile.TemporaryDirectory() as temporary:
            job_dir = Path(temporary)
            job = main.Job(job_id="test", job_dir=job_dir, explain=explain,
                           focus_prompt=focus_prompt)
            commands = []

            async def fake_engine(*command, **kwargs):
                commands.append(command)
                for output in command[3:6]:
                    Path(output).write_bytes(b"%PDF-test")
                return FakeProcess()

            async def execute_job():
                main._semaphore = asyncio.Semaphore(1)
                await main.run_job(job, job_dir / "a.pdf", job_dir / "b.pdf")

            fake_explanation = AsyncMock(return_value=("# Changes\n", "ready"))
            with patch("api.src.main.asyncio.create_subprocess_exec", side_effect=fake_engine), \
                 patch("api.src.main.build_explanation", new=fake_explanation):
                asyncio.run(execute_job())

            self.assertEqual(job.status, main.JobStatus.DONE)
            self.assertEqual(len(commands[0]), 7 if explain else 6)
            with zipfile.ZipFile(job.zip_path) as result:
                names = set(result.namelist())
                self.assertEqual(names, {"comparison.pdf", "output_a.pdf", "output_b.pdf"}
                                 | ({"changes.md"} if explain else set()))
            if explain:
                self.assertEqual(job.explanation_status, "ready")
                fake_explanation.assert_awaited_once_with(job_dir / "regions.json", main.settings,
                                                         focus_prompt, ANY)

    def test_default_zip(self):
        self.run_case(False)

    def test_opt_in_zip(self):
        self.run_case(True)

    def test_focus_prompt_reaches_explanation(self):
        self.run_case(True, "Focus on hole diameters")

    def test_model_failure_keeps_visual_pdf_and_exposes_error(self):
        with tempfile.TemporaryDirectory() as temporary:
            job_dir = Path(temporary)
            job = main.Job(job_id="failed-model", job_dir=job_dir, explain=True)

            async def fake_engine(*command, **kwargs):
                for output in command[3:6]:
                    Path(output).write_bytes(b"%PDF-test")
                return FakeProcess()

            async def fake_explanation(manifest, settings, prompt, on_progress):
                on_progress({"kind": "model_error", "message": "The vision model is offline."})
                return "# Changes\n\nThe vision model is offline.\n", "unavailable"

            async def execute_job():
                main._semaphore = asyncio.Semaphore(1)
                await main.run_job(job, job_dir / "a.pdf", job_dir / "b.pdf")

            with patch("api.src.main.asyncio.create_subprocess_exec", side_effect=fake_engine), \
                 patch("api.src.main.build_explanation", side_effect=fake_explanation):
                asyncio.run(execute_job())
            self.assertEqual(job.status, main.JobStatus.DONE)
            self.assertEqual(job.explanation_status, "unavailable")
            self.assertIn("offline", job.explanation_error)
            with zipfile.ZipFile(job.zip_path) as result:
                self.assertIn("comparison.pdf", result.namelist())
                self.assertIn("changes.md", result.namelist())
            main.jobs[job.job_id] = job
            try:
                status = asyncio.run(main.get_status(job.job_id))
                self.assertEqual(status["explanation_error"], "The vision model is offline.")
            finally:
                main.jobs.pop(job.job_id, None)

    def test_prompt_requires_ai_explanation(self):
        with self.assertRaises(HTTPException) as failure:
            asyncio.run(main.process(None, None, False, "Focus on holes"))
        self.assertEqual(failure.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main()
