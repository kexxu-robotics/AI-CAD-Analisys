"""Optional explanations for visual differences found by the C++ engine."""

import asyncio
import base64
import ipaddress
import json
import logging
import math
import re
from pathlib import Path
from typing import Callable
from urllib import request
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

from pydantic import BaseModel, ValidationError
import pymupdf

from .model_errors import ModelRequestTooLarge, ModelStreamError, model_error_message

logger = logging.getLogger("pdf_comparator.vlm")


class RegionExplanation(BaseModel):
    before: str
    after: str
    change: str
    uncertainty: str


def _image_content(path: Path) -> dict:
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{encoded}"}}


def _request_data(body: dict, image_path: Path, max_body_bytes: int = 32 * 1024 * 1024) -> bytes:
    """Reduce the PNG only when the complete model request exceeds its byte limit."""
    if max_body_bytes <= 0:
        raise ValueError("The vision request size limit must be positive.")
    data = json.dumps(body).encode("utf-8")
    if len(data) <= max_body_bytes:
        return data

    image_url = body["messages"][1]["content"][1]["image_url"]
    original_bytes = image_path.read_bytes()
    with pymupdf.open(stream=original_bytes, filetype="png") as document:
        page = document[0]
        original_width = int.from_bytes(original_bytes[16:20], "big")
        original_height = int.from_bytes(original_bytes[20:24], "big")
        scale = min(0.95, 0.95 * math.sqrt(max_body_bytes / len(data)))
        for _ in range(16):
            matrix = pymupdf.Matrix(scale * original_width / page.rect.width,
                                    scale * original_height / page.rect.height)
            pixmap = page.get_pixmap(matrix=matrix, alpha=False)
            encoded = base64.b64encode(pixmap.tobytes("png")).decode("ascii")
            image_url["url"] = f"data:image/png;base64,{encoded}"
            data = json.dumps(body).encode("utf-8")
            if len(data) <= max_body_bytes:
                logger.info("Reduced model image from %dx%d to %dx%d to fit %d-byte request limit",
                            original_width, original_height, pixmap.width, pixmap.height,
                            max_body_bytes)
                return data
            if pixmap.width == 1 and pixmap.height == 1:
                break
            scale *= min(0.8, 0.9 * math.sqrt(max_body_bytes / len(data)))
    raise ModelRequestTooLarge("The vision request exceeds the configured size limit even after reducing its image.")


def _direct_connection(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    if host in {"localhost", "host.docker.internal"} or host.endswith(".local"):
        return True
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return False


def partial_json_string(content: str, field: str) -> str:
    """Read a string field from an incomplete streamed JSON object."""
    match = re.search(rf'"{re.escape(field)}"\s*:\s*"', content)
    if not match:
        return ""
    result = []
    position = match.end()
    escapes = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\", "/": "/"}
    while position < len(content):
        char = content[position]
        if char == '"':
            break
        if char == "\\":
            position += 1
            if position >= len(content):
                break
            escaped = content[position]
            if escaped == "u":
                digits = content[position + 1:position + 5]
                if len(digits) != 4 or not all(digit in "0123456789abcdefABCDEF" for digit in digits):
                    break
                result.append(chr(int(digits, 16)))
                position += 4
            else:
                result.append(escapes.get(escaped, escaped))
        else:
            result.append(char)
        position += 1
    return "".join(result)


def _read_stream(response, on_chunk: Callable[[str], None] | None = None,
                 on_activity: Callable[[int], None] | None = None,
                 on_reasoning: Callable[[str, int], None] | None = None) -> dict:
    chunks = []
    reasoning_tail = ""
    reasoning_characters = 0
    finish_reason = None
    received = False
    event_count = 0
    for raw_line in response:
        line = raw_line.strip()
        if not line.startswith(b"data:"):
            continue
        data = line[5:].strip()
        if data == b"[DONE]":
            break
        event = json.loads(data)
        if "error" in event:
            raise ModelStreamError(str(event["error"]))
        event_count += 1
        if on_activity:
            on_activity(event_count)
        if not received:
            logger.info("VLM stream is returning events")
            received = True
        for choice in event.get("choices", []):
            delta = choice.get("delta") or {}
            reasoning = delta.get("reasoning_content")
            if isinstance(reasoning, str) and reasoning:
                reasoning_characters += len(reasoning)
                reasoning_tail = (reasoning_tail + reasoning)[-2000:]
                if on_reasoning:
                    on_reasoning(reasoning_tail, reasoning_characters)
            content = delta.get("content")
            length_before = len(chunks)
            if isinstance(content, str):
                chunks.append(content)
            elif isinstance(content, list):
                chunks.extend(part.get("text", "") for part in content if isinstance(part, dict))
            if on_chunk and len(chunks) > length_before:
                on_chunk("".join(chunks))
            if choice.get("finish_reason"):
                finish_reason = choice["finish_reason"]
    content = "".join(chunks)
    logger.info("VLM stream ended with %s content characters", len(content))
    return {"choices": [{"message": {"content": content}, "finish_reason": finish_reason}]}


def _completion(region: dict, directory: Path, settings, focus_prompt: str = "",
                on_chunk: Callable[[str], None] | None = None,
                on_activity: Callable[[int], None] | None = None,
                on_reasoning: Callable[[str, int], None] | None = None) -> RegionExplanation:
    page_a = region["page_a"]
    page_b = region["page_b"]
    box = ", ".join(str(region[key]) for key in ("x", "y", "width", "height"))
    focus_note = (
        "The same blue outline in both panels marks the target area; ignore the outline as CAD content. "
        if region["kind"] == "changed_region" else ""
    )
    requested_focus = (
        f"Requested focus from the user: {focus_prompt}. Prioritize it when relevant to this region, "
        "but still report other visible changes. Never infer details that are not visible. "
        if focus_prompt else ""
    )
    prompt = (
        ("/no_think " if "qwen" in settings.VLM_MODEL.lower() else "")
        + f"Compare only this region of a CAD drawing. Page A/before: {page_a}; "
        f"page B/after: {page_b}; detected box (x,y,width,height): {box}. "
        "The visual engine found a difference here but did not determine what it means. "
        "In the paired image, A/before is on the left and B/after is on the right. "
        + focus_note
        + requested_focus
        + "Describe only observable changes, in English. Quote numbers and units only if legible. "
        "The crop may show only part of a shape: do not say a line was removed or added "
        "only because it moved or left the crop boundary. "
        "Focus before, after, and change on the modified element inside the blue outline. "
        "Do not claim geometry stayed the same when only part of it is visible. "
        "Do not attribute changes to centerlines, leaders, or secondary details without direct evidence. "
        "State anything you cannot confirm in uncertainty. Use at most 25 words per field. "
        'Reply with JSON only: {"before":"...","after":"...",'
        '"change":"...","uncertainty":"..."}. Use empty strings when a field does not apply.'
    )
    body = {
        "model": settings.VLM_MODEL,
        "messages": [
            {"role": "system", "content": "You carefully analyze visual differences in CAD drawings. Answer in English."},
            {"role": "user", "content": [
                {"type": "text", "text": prompt},
                _image_content(directory / region["pair_image"]),
            ]},
        ],
        "temperature": 0,
        "max_tokens": 1600,
    }
    url = settings.VLM_BASE_URL.rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    streaming = bool(getattr(settings, "VLM_STREAM", False))
    if streaming:
        headers["Accept"] = "text/event-stream"
    if settings.VLM_API_KEY:
        headers["Authorization"] = f"Bearer {settings.VLM_API_KEY}"
    opener = request.build_opener(request.ProxyHandler({})) if _direct_connection(url) else request.build_opener()
    for token_budget in (1600, 3200):
        if on_chunk:
            on_chunk("")
        if on_activity:
            on_activity(0)
        if on_reasoning:
            on_reasoning("", 0)
        body["max_tokens"] = token_budget
        body["stream"] = streaming
        call = request.Request(
            url,
            data=_request_data(body, directory / region["pair_image"],
                               getattr(settings, "VLM_MAX_BODY_MB", 32) * 1024 * 1024),
            headers=headers,
        )
        with opener.open(call, timeout=settings.VLM_TIMEOUT_SECONDS) as response:
            payload = _read_stream(response, on_chunk, on_activity, on_reasoning) if streaming else json.load(response)
        choice = payload["choices"][0]
        content = choice["message"]["content"]
        if isinstance(content, list):
            content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
        if not isinstance(content, str):
            raise ValueError("VLM response content is not text")
        content = content.strip()
        if content.startswith("```"):
            content = content.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        try:
            return RegionExplanation.model_validate_json(content)
        except ValidationError as error:
            # Some compatible servers prepend reasoning text to the JSON answer.
            start, end = content.find("{"), content.rfind("}")
            if start >= 0 and end >= start:
                try:
                    return RegionExplanation.model_validate_json(content[start:end + 1])
                except ValidationError:
                    pass
            truncated = choice.get("finish_reason") == "length" or not content.endswith("}")
            if token_budget == 1600 and truncated:
                logger.warning("VLM response truncated; retrying with a larger token budget")
                continue
            raise error
    raise ValueError("VLM response remained incomplete after retry")


async def build_explanation(manifest: Path, settings, focus_prompt: str = "",
                            on_progress: Callable[[dict], None] | None = None) -> tuple[str, str]:
    regions = json.loads(manifest.read_text(encoding="utf-8"))["regions"]
    lines = ["# Changes", "", "Comparison from A (before) to B (after).", ""]
    if focus_prompt:
        lines.extend([f"Requested AI focus: {focus_prompt}", ""])
    if not regions:
        lines.append("The visual engine found no changed regions. This does not prove that the PDFs are identical.")
        return "\n".join(lines) + "\n", "ready"

    configured = bool(settings.VLM_BASE_URL and settings.VLM_MODEL)
    successes = 0
    failures = 0
    service_failed = False
    for index, region in enumerate(regions, start=1):
        if on_progress:
            on_progress({"kind": "region_started", "index": index, "total": len(regions),
                         "image_ready": region["kind"] == "changed_region"})
        page = region["output_page"]
        lines.append(f"## Output page {page} — change {index}")
        lines.append("")
        kind = region["kind"]
        if kind == "added_page":
            lines.append(f"Page B {region['page_b']} was added; there is no matching page in A.")
            summary = f"Page B {region['page_b']} was added."
            successes += 1
        elif kind == "removed_page":
            lines.append(f"Page A {region['page_a']} was removed; there is no matching page in B.")
            summary = f"Page A {region['page_a']} was removed."
            successes += 1
        elif index > settings.VLM_MAX_REGIONS:
            lines.append("Visual difference detected; the configured limit for AI analysis was reached.")
            summary = "AI analysis limit reached for this region."
            failures += 1
        elif not configured:
            lines.append("Visual difference detected; configure VLM_BASE_URL and VLM_MODEL to generate an explanation.")
            summary = "Vision model is not configured."
            failures += 1
        else:
            lines.append(
                f"Pages A {region['page_a']} → B {region['page_b']}; "
                f"box (x, y, width, height): {region['x']}, {region['y']}, "
                f"{region['width']}, {region['height']} pixels."
            )
            lines.append("")
            try:
                def report_chunk(content: str) -> None:
                    if on_progress:
                        on_progress({
                            "kind": "stream", "index": index, "characters": len(content),
                            "fields": {field: partial_json_string(content, field)
                                       for field in ("before", "after", "change", "uncertainty")},
                        })
                def report_activity(count: int) -> None:
                    if on_progress:
                        on_progress({"kind": "stream_activity", "events": count})
                def report_reasoning(preview: str, characters: int) -> None:
                    if on_progress:
                        on_progress({"kind": "reasoning", "preview": preview,
                                     "characters": characters})
                result = await asyncio.to_thread(_completion, region, manifest.parent, settings,
                                                 focus_prompt, report_chunk, report_activity,
                                                 report_reasoning)
                lines.extend([
                    f"- Before: {result.before or 'Not confirmed.'}",
                    f"- After: {result.after or 'Not confirmed.'}",
                    f"- Change: {result.change or 'Not confirmed.'}",
                ])
                if result.uncertainty:
                    lines.append(f"- Uncertainty: {result.uncertainty}")
                summary = result.change or "Change not confirmed."
                successes += 1
            except (HTTPError, URLError, TimeoutError, ConnectionError,
                    ModelStreamError, ModelRequestTooLarge) as error:
                message = model_error_message(error)
                logger.warning("VLM service failed for output page %s, region %s: %s",
                               page, index, type(error).__name__)
                lines.append(message)
                summary = message
                failures += 1
                service_failed = True
                if on_progress:
                    on_progress({"kind": "model_error", "message": message})
            except (OSError, ValueError, KeyError, IndexError, ValidationError) as error:
                logger.warning("VLM explanation failed for output page %s, region %s: %s",
                               page, index, type(error).__name__)
                lines.append("A reliable explanation could not be generated for this region.")
                summary = "A reliable explanation could not be generated."
                failures += 1
        if on_progress:
            on_progress({"kind": "region_done", "index": index, "summary": summary})
        lines.append("")
        if service_failed:
            if index < len(regions):
                lines.append("Remaining regions were not sent to the unavailable vision model.")
                lines.append("")
            break
    status = "partial" if successes and failures else "unavailable" if failures else "ready"
    return "\n".join(lines) + "\n", status
