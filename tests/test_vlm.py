import asyncio
import base64
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from unittest.mock import patch

import pymupdf

from api.src.vlm import RegionExplanation, _completion, _image_content, _request_data, build_explanation, partial_json_string


REGION = {
    "page_a": 1, "page_b": 1, "output_page": 1,
    "kind": "changed_region", "x": 10, "y": 20,
    "width": 30, "height": 40, "pair_image": "regions/1_pair.png",
}


class VlmTests(unittest.TestCase):
    def test_request_keeps_original_png_when_it_fits(self):
        with tempfile.TemporaryDirectory() as temporary:
            image = Path(temporary) / "page.png"
            image.write_bytes(b"original-png-bytes")
            body = {"messages": [{}, {"content": [{"type": "text", "text": "Inspect this"},
                                                _image_content(image)]}]}
            data = _request_data(body, image, max_body_bytes=1000)
            sent = json.loads(data)
            encoded = sent["messages"][1]["content"][1]["image_url"]["url"].split(",", 1)[1]
            self.assertEqual(base64.b64decode(encoded), image.read_bytes())

    def test_request_reduces_oversized_png_and_preserves_aspect_ratio(self):
        with tempfile.TemporaryDirectory() as temporary:
            image = Path(temporary) / "page.png"
            document = pymupdf.open()
            page = document.new_page(width=600, height=400)
            for row in range(35):
                for column in range(20):
                    x, y = column * 29, row * 11
                    page.draw_rect(pymupdf.Rect(x, y, x + 20, y + 8), color=(0, 0, 0))
                    page.insert_text((x + 1, y + 7), str(row * 20 + column), fontsize=6)
            original = page.get_pixmap(alpha=False)
            original.save(image)
            document.close()
            body = {"messages": [{}, {"content": [{"type": "text", "text": "Inspect this"},
                                                _image_content(image)]}]}
            limit = 15_000
            self.assertGreater(len(json.dumps(body).encode()), limit)
            data = _request_data(body, image, max_body_bytes=limit)
            self.assertLessEqual(len(data), limit)
            encoded = json.loads(data)["messages"][1]["content"][1]["image_url"]["url"].split(",", 1)[1]
            with pymupdf.open(stream=base64.b64decode(encoded), filetype="png") as reduced:
                width, height = reduced[0].rect.width, reduced[0].rect.height
            self.assertLess(width, original.width)
            self.assertLess(height, original.height)
            self.assertAlmostEqual(width / height, original.width / original.height, delta=0.03)

    def test_service_failure_stops_repeated_region_requests(self):
        with tempfile.TemporaryDirectory() as temporary:
            manifest = Path(temporary) / "regions.json"
            manifest.write_text(json.dumps({"regions": [REGION, REGION]}), encoding="utf-8")
            settings = SimpleNamespace(VLM_BASE_URL="http://example.test/v1", VLM_MODEL="test",
                                       VLM_MAX_REGIONS=50)
            failure = HTTPError("http://test/v1/chat/completions", 422, "Unprocessable", {},
                                io.BytesIO(b'{"detail":"model is not running right now (failed)"}'))
            events = []
            with patch("api.src.vlm._completion", side_effect=failure) as completion:
                report, status = asyncio.run(build_explanation(manifest, settings, "", events.append))
            self.assertEqual(completion.call_count, 1)
            self.assertEqual(status, "unavailable")
            self.assertIn("vision model is offline", report)
            self.assertIn("Remaining regions were not sent", report)
            self.assertEqual([event["kind"] for event in events].count("model_error"), 1)

    def test_partial_json_fields_stream_as_text_arrives(self):
        self.assertEqual(partial_json_string('{"answer":"The H4 dia', "answer"), "The H4 dia")
        self.assertEqual(partial_json_string('{"answer":"H4 \\"16\\""}', "answer"), 'H4 "16"')
        self.assertEqual(partial_json_string('{"before":"12","after":"16', "after"), "16")

    def test_completion_sends_one_labeled_pair_image(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "regions").mkdir()
            (directory / REGION["pair_image"]).write_bytes(b"png-bytes")
            settings = SimpleNamespace(
                VLM_BASE_URL="http://example.test/v1", VLM_MODEL="qwen-test",
                VLM_API_KEY="test-key", VLM_TIMEOUT_SECONDS=10,
            )
            answer = {"choices": [{"message": {"content": json.dumps({
                "before": "25", "after": "30", "change": "dimension changed",
                "uncertainty": "",
            })}}]}
            with patch("api.src.vlm.request.build_opener") as build_opener:
                open_url = build_opener.return_value.open
                open_url.return_value = io.BytesIO(json.dumps(answer).encode())
                result = _completion(REGION, directory, settings, "Focus on hole diameters")

            sent = open_url.call_args.args[0]
            body = json.loads(sent.data)
            content = body["messages"][1]["content"]
            self.assertEqual(len([item for item in content if item["type"] == "image_url"]), 1)
            self.assertIn("A/before is on the left", content[0]["text"])
            self.assertIn("Describe only observable changes, in English", content[0]["text"])
            self.assertIn("Requested focus from the user: Focus on hole diameters", content[0]["text"])
            self.assertEqual(result.change, "dimension changed")
            self.assertEqual(sent.get_header("Authorization"), "Bearer test-key")

    def test_completion_retries_truncated_json(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "regions").mkdir()
            (directory / REGION["pair_image"]).write_bytes(b"png-bytes")
            settings = SimpleNamespace(
                VLM_BASE_URL="http://example.test/v1", VLM_MODEL="qwen-test",
                VLM_API_KEY="", VLM_TIMEOUT_SECONDS=10,
            )
            responses = [
                {"choices": [{"finish_reason": "length", "message": {"content": '{"before":"partial'}}]},
                {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
                    "before": "12", "after": "16", "change": "hole enlarged", "uncertainty": "",
                })}}]},
            ]
            with patch("api.src.vlm.request.build_opener") as build_opener:
                open_url = build_opener.return_value.open
                open_url.side_effect = [io.BytesIO(json.dumps(item).encode()) for item in responses]
                result = _completion(REGION, directory, settings)
            self.assertEqual(result.change, "hole enlarged")
            self.assertEqual(open_url.call_count, 2)
            self.assertEqual(json.loads(open_url.call_args.args[0].data)["max_tokens"], 3200)

    def test_completion_assembles_streamed_content(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "regions").mkdir()
            (directory / REGION["pair_image"]).write_bytes(b"png-bytes")
            settings = SimpleNamespace(
                VLM_BASE_URL="http://example.test/v1", VLM_MODEL="qwen-test",
                VLM_API_KEY="", VLM_TIMEOUT_SECONDS=10, VLM_STREAM=True,
            )
            answer = json.dumps({
                "before": "12", "after": "16", "change": "hole enlarged", "uncertainty": "",
            })
            midpoint = len(answer) // 2
            events = [
                {"choices": [{"delta": {"reasoning_content": "checking the crop"}, "finish_reason": None}]},
                {"choices": [{"delta": {"content": answer[:midpoint]}, "finish_reason": None}]},
                {"choices": [{"delta": {"content": answer[midpoint:]}, "finish_reason": "stop"}]},
            ]
            stream = b"".join(b"data: " + json.dumps(event).encode() + b"\n\n" for event in events)
            stream += b"data: [DONE]\n\n"
            partials = []
            activities = []
            reasoning = []
            with patch("api.src.vlm.request.build_opener") as build_opener:
                open_url = build_opener.return_value.open
                open_url.return_value = io.BytesIO(stream)
                result = _completion(REGION, directory, settings, "", partials.append,
                                     activities.append,
                                     lambda preview, count: reasoning.append((preview, count)))
            self.assertEqual(result.change, "hole enlarged")
            self.assertTrue(json.loads(open_url.call_args.args[0].data)["stream"])
            self.assertEqual(open_url.call_count, 1)
            self.assertTrue(any(0 < len(part) < len(answer) for part in partials))
            self.assertEqual(partials[-1], answer)
            self.assertEqual(activities, [0, 1, 2, 3])
            self.assertEqual(reasoning, [("", 0), ("checking the crop", 17)])

    def test_report_emits_live_region_and_stream_fields(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            manifest = directory / "regions.json"
            manifest.write_text(json.dumps({"regions": [REGION]}), encoding="utf-8")
            settings = SimpleNamespace(VLM_BASE_URL="http://example.test/v1", VLM_MODEL="test",
                                       VLM_MAX_REGIONS=50)
            events = []

            def fake_completion(region, parent, config, focus, on_chunk, on_activity,
                                on_reasoning):
                on_activity(2)
                on_reasoning("checking the crop", 17)
                on_chunk('{"before":"12","after":"1')
                on_chunk('{"before":"12","after":"16","change":"hole enlarged"}')
                return RegionExplanation(before="12", after="16", change="hole enlarged",
                                         uncertainty="")

            with patch("api.src.vlm._completion", side_effect=fake_completion):
                report, status = asyncio.run(build_explanation(manifest, settings, "", events.append))
            self.assertEqual(status, "ready")
            self.assertIn("hole enlarged", report)
            self.assertEqual(events[0]["kind"], "region_started")
            self.assertEqual(events[1], {"kind": "stream_activity", "events": 2})
            self.assertEqual(events[2], {"kind": "reasoning", "preview": "checking the crop",
                                         "characters": 17})
            self.assertEqual(events[3]["fields"]["after"], "1")
            self.assertEqual(events[-1]["summary"], "hole enlarged")

    def test_report_handles_page_changes_and_failed_explanation(self):
        with tempfile.TemporaryDirectory() as temporary:
            manifest = Path(temporary) / "regions.json"
            manifest.write_text(json.dumps({"regions": [
                REGION,
                {**REGION, "kind": "added_page", "page_a": 0, "page_b": 2, "output_page": 2},
            ]}), encoding="utf-8")
            settings = SimpleNamespace(VLM_BASE_URL="", VLM_MODEL="", VLM_MAX_REGIONS=50)
            report, status = asyncio.run(build_explanation(manifest, settings,
                                                           "Focus on hole diameters"))
            self.assertEqual(status, "partial")
            self.assertTrue(report.startswith("# Changes\n"))
            self.assertIn("Requested AI focus: Focus on hole diameters", report)
            self.assertIn("configure VLM_BASE_URL", report)
            self.assertIn("Page B 2 was added", report)


if __name__ == "__main__":
    unittest.main()
