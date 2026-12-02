import asyncio
import base64
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import patch

import pymupdf
from fastapi import HTTPException, UploadFile

os.environ.setdefault("BINARY_PATH", sys.executable)
os.environ.setdefault("TMP_DIR", "tmp")
os.environ.setdefault("CORS_ORIGINS", "*")

from api.src import ask
from api.src.model_errors import ModelStreamError, model_error_message


def sample_pdf(path: Path, pages: int = 1) -> None:
    document = pymupdf.open()
    for _ in range(pages):
        page = document.new_page(width=600, height=400)
        page.insert_text((360, 100), "H4 DIA 16", fontsize=18)
    document.save(path)
    document.close()


class AskTests(unittest.TestCase):
    def test_context_limit_error_names_the_real_limit(self):
        error = ModelStreamError("request (4191 tokens) exceeds the available context size (4096 tokens)")
        message = model_error_message(error)
        self.assertIn("4191 requested; 4096 available", message)
        self.assertIn("cropped drawing", message)

    def test_model_413_has_actionable_message(self):
        failure = HTTPError("http://test/v1/chat/completions", 413, "Payload Too Large", {},
                            io.BytesIO(b'{"error":"body too large"}'))
        self.assertIn("request size", model_error_message(failure))

    def test_failed_model_deploy_returns_actionable_error(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            sample_pdf(directory / "source.pdf")
            job = ask.AskJob("offline-model", directory, "What is the H4 diameter?")
            failure = HTTPError("http://test/v1/chat/completions", 422, "Unprocessable", {},
                                io.BytesIO(b'{"detail":"model is not running right now (failed)"}'))
            with patch.object(ask, "_ask_model", side_effect=failure):
                asyncio.run(ask._run_ask_job(job))
            self.assertEqual(job.status, "error")
            self.assertEqual(job.progress, "Failed")
            self.assertIn("vision model is offline", job.error)
            self.assertFalse((directory / "answer.json").exists())

    def test_job_marks_searchable_evidence_and_saves_answer(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            sample_pdf(directory / "source.pdf")
            job = ask.AskJob("test-job", directory, "What is the H4 diameter?")
            answer = ask.ModelAnswer(answer="The H4 diameter is 16 mm.", evidence="H4 DIA 16",
                                     location="top_right", uncertainty="")
            def fake_model(image, question, searchable_text, on_chunk, on_activity,
                           on_context_retry, on_reasoning):
                on_activity(4)
                on_reasoning("reading the label", 17)
                on_chunk('{"answer":"The H4 diameter is 16 mm.","evidence":"H4 DIA 16"}')
                on_context_retry()
                return answer

            with patch.object(ask, "_ask_model", side_effect=fake_model) as model:
                asyncio.run(ask._run_ask_job(job))
            self.assertEqual(job.status, "done")
            self.assertTrue(job.page_ready)
            self.assertEqual(job.live_answer, "The H4 diameter is 16 mm.")
            self.assertEqual(job.live_evidence, "H4 DIA 16")
            self.assertEqual(job.stream_events, 4)
            self.assertEqual(job.reasoning_preview, "reading the label")
            self.assertEqual(job.reasoning_characters, 17)
            self.assertTrue(job.result["image_reduced_for_context"])
            self.assertEqual(job.result["evidence_basis"], "searchable_text")
            self.assertEqual(json.loads((directory / "answer.json").read_text())["page"], 1)
            self.assertTrue((directory / "evidence.png").stat().st_size > 0)
            self.assertTrue(model.call_args.args[0].exists())
            with pymupdf.open(directory / "marked.pdf") as marked:
                page = marked[0]
                annotations = list(page.annots())
                self.assertEqual(len(annotations), 1)
                self.assertTrue(annotations[0].rect.contains(page.search_for("H4 DIA 16")[0]))

    def test_ask_status_reports_model_activity(self):
        with tempfile.TemporaryDirectory() as temporary:
            job = ask.AskJob("activity-test", Path(temporary), "Where is H4?",
                             status="processing", stream_events=12,
                             reasoning_characters=17, reasoning_preview="reading the label",
                             model_started_at=time.monotonic() - 5)
            ask.ask_jobs[job.job_id] = job
            try:
                status = asyncio.run(ask.ask_status(job.job_id))
                self.assertEqual(status["live"]["stream_events"], 12)
                self.assertEqual(status["live"]["reasoning_preview"], "reading the label")
                self.assertGreaterEqual(status["live"]["elapsed_seconds"], 5)
            finally:
                ask.ask_jobs.pop(job.job_id, None)

    def test_vector_drawing_uses_model_box(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            source = directory / "source.pdf"
            document = pymupdf.open()
            page = document.new_page(width=600, height=400)
            page.draw_rect(pymupdf.Rect(380, 60, 500, 160), color=(0, 0, 0))
            document.save(source)
            document.close()
            answer = ask.ModelAnswer(answer="The H4 diameter is 16 mm.", evidence="H4 DIA 16",
                                     location="top_right", uncertainty="", bbox=[550, 150, 800, 400])
            basis = ask._prepare_evidence(source, answer, directory / "evidence.png",
                                          directory / "marked.pdf")
            self.assertEqual(basis, "model_bbox")
            with pymupdf.open(directory / "marked.pdf") as marked:
                page = marked[0]
                annotation = list(page.annots())[0]
                self.assertTrue(annotation.rect.contains(pymupdf.Point(450, 100)))

    def test_vector_drawing_falls_back_to_broad_area_without_box(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            source = directory / "source.pdf"
            sample_pdf(source)
            answer = ask.ModelAnswer(answer="16 mm", evidence="unsearchable label",
                                     location="top_right", uncertainty="")
            basis = ask._prepare_evidence(source, answer, directory / "evidence.png",
                                          directory / "marked.pdf")
            self.assertEqual(basis, "approximate_area")

    def test_uncertain_answer_does_not_mark_a_false_location(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            source = directory / "source.pdf"
            sample_pdf(source)
            answer = ask.ModelAnswer(answer="I cannot confirm this dimension.", evidence="",
                                     location="unknown", uncertainty="The label is not visible.")
            basis = ask._prepare_evidence(source, answer, directory / "evidence.png",
                                          directory / "marked.pdf")
            self.assertEqual(basis, "unlocated")
            with pymupdf.open(directory / "marked.pdf") as marked:
                page = marked[0]
                self.assertFalse(list(page.annots()))

    def test_rejects_multipage_pdf_and_cleans_upload(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            source = directory / "two.pdf"
            sample_pdf(source, pages=2)
            upload = UploadFile(io.BytesIO(source.read_bytes()), filename="two.pdf")
            with patch.object(ask, "ASK_DIR", directory / "jobs"), \
                 patch.object(ask.settings, "VLM_BASE_URL", "http://test/v1"), \
                 patch.object(ask.settings, "VLM_MODEL", "test"):
                with self.assertRaises(HTTPException) as failure:
                    asyncio.run(ask.ask_pdf(upload, "Where is H4?"))
            self.assertEqual(failure.exception.status_code, 400)
            self.assertEqual(list((directory / "jobs").iterdir()), [])

    def test_file_endpoint_allows_only_completed_job_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            sample_pdf(directory / "source.pdf")
            job = ask.AskJob("test-file", directory, "Where is H4?")
            ask.ask_jobs[job.job_id] = job
            try:
                with self.assertRaises(HTTPException):
                    asyncio.run(ask.ask_file(job.job_id, "source.pdf"))
                job.status = "processing"
                job.page_ready = True
                (directory / "page.png").write_bytes(b"png-test")
                preview = asyncio.run(ask.ask_file(job.job_id, "page.png"))
                self.assertEqual(preview.media_type, "image/png")
                job.status = "done"
                response = asyncio.run(ask.ask_file(job.job_id, "source.pdf"))
                self.assertEqual(Path(response.path), directory / "source.pdf")
                with self.assertRaises(HTTPException):
                    asyncio.run(ask.ask_file(job.job_id, "../source.pdf"))
            finally:
                ask.ask_jobs.pop(job.job_id, None)

    def test_model_request_contains_image_and_question(self):
        with tempfile.TemporaryDirectory() as temporary:
            image = Path(temporary) / "page.png"
            image.write_bytes(b"png-test")
            response = {"choices": [{"message": {"content": json.dumps({
                "answer": "16 mm", "evidence": "H4 DIA 16", "location": "top_right", "uncertainty": ""
            })}}]}
            with patch.object(ask.settings, "VLM_BASE_URL", "http://test/v1"), \
                 patch.object(ask.settings, "VLM_MODEL", "test-model"), \
                 patch.object(ask.settings, "VLM_STREAM", False), \
                 patch.object(ask.request, "build_opener") as build_opener:
                build_opener.return_value.open.return_value = io.BytesIO(json.dumps(response).encode())
                result = ask._ask_model(image, "What is the H4 diameter?", "")
            sent = json.loads(build_opener.return_value.open.call_args.args[0].data)
            self.assertEqual(result.answer, "16 mm")
            self.assertEqual(sent["model"], "test-model")
            self.assertIn("What is the H4 diameter?", sent["messages"][1]["content"][0]["text"])
            self.assertEqual(sent["messages"][1]["content"][1]["type"], "image_url")

    def test_context_limit_retries_once_with_smaller_image(self):
        with tempfile.TemporaryDirectory() as temporary:
            image = Path(temporary) / "page.png"
            document = pymupdf.open()
            page = document.new_page(width=600, height=400)
            for x in range(20, 580, 15):
                page.draw_line((x, 20), (x, 380), color=(0, 0, 0))
            page.get_pixmap(alpha=False).save(image)
            document.close()
            error_event = b'data: {"error":{"message":"request (4191 tokens) exceeds the available context size (4096 tokens)"}}\n\n'
            answer = json.dumps({"answer": "16 mm", "evidence": "H4 DIA 16",
                                 "location": "top_right", "uncertainty": ""})
            success_event = b'data: ' + json.dumps({"choices": [{"delta": {"content": answer},
                                                              "finish_reason": "stop"}]}).encode() + b'\n\n'
            retries = []
            with patch.object(ask.settings, "VLM_BASE_URL", "http://test/v1"), \
                 patch.object(ask.settings, "VLM_MODEL", "test-model"), \
                 patch.object(ask.settings, "VLM_STREAM", True), \
                 patch.object(ask.request, "build_opener") as build_opener:
                open_url = build_opener.return_value.open
                open_url.side_effect = [io.BytesIO(error_event), io.BytesIO(success_event)]
                result = ask._ask_model(image, "What is H4?", "", on_context_retry=lambda: retries.append(True))
            self.assertEqual(result.answer, "16 mm")
            self.assertEqual(retries, [True])
            self.assertEqual(open_url.call_count, 2)
            requests = [json.loads(call.args[0].data) for call in open_url.call_args_list]
            images = [item["messages"][1]["content"][1]["image_url"]["url"].split(",", 1)[1]
                      for item in requests]
            self.assertLess(len(base64.b64decode(images[1])), len(base64.b64decode(images[0])))


if __name__ == "__main__":
    unittest.main()
