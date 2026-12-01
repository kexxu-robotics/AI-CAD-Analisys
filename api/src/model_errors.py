"""User-facing messages for failures from an OpenAI-compatible vision API."""

from urllib.error import HTTPError, URLError


class ModelStreamError(RuntimeError):
    """The model service reported an error inside a streaming response."""


class ModelRequestTooLarge(ValueError):
    """The request cannot fit the configured body limit after image reduction."""


def model_error_message(error: Exception) -> str:
    offline = "The vision model is offline. Try again when the model is running."
    if isinstance(error, ModelRequestTooLarge):
        return "The model request is too large even after reducing its image. Shorten the prompt or increase VLM_MAX_BODY_MB."
    if isinstance(error, HTTPError):
        detail = error.read(2048).decode("utf-8", errors="replace").lower()
        if error.code in (401, 403):
            return "The vision model rejected the configured API key. Contact the server administrator."
        if error.code == 413:
            return "The vision model rejected the request size. Ask the server administrator to check its image and body limits."
        if "not running" in detail or "redeploy" in detail:
            return offline
        if error.code == 429:
            return "The vision model is busy. Please try again shortly."
        if error.code in (404, 422):
            return "The vision model rejected this request. Contact the server administrator if it continues."
        return "The vision model service returned an error. Please try again shortly."
    if isinstance(error, ModelStreamError):
        if "not running" in str(error).lower() or "redeploy" in str(error).lower():
            return offline
        return "The vision model stopped while streaming. Please try again shortly."
    if isinstance(error, (TimeoutError,)):
        return "The vision model did not respond in time. Please try again shortly."
    if isinstance(error, (URLError, ConnectionError)):
        return "The vision model cannot be reached. Check the model service and try again."
    return "The vision model returned an invalid response. Please try again."
