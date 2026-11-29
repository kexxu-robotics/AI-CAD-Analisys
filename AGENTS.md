# Repository Guidelines

## Project Structure

`api/src/` contains the FastAPI routes, configuration, Ask flow, and OpenAI-compatible vision integration. `api/static/` contains the English Compare and Ask pages. `engine/src/` contains the C++23 PDF comparison engine; `engine/CMakeLists.txt`, `engine/conanfile.txt`, and `engine/conan_profiles/` define its native build. `tests/test_*.py` holds Python `unittest` checks. `examples/` contains synthetic DXF/PDF revisions and a script that calls the running API.

## Build and Development

Run `docker compose up --build -d` from this directory; visual comparison needs no `.env`. Check `curl http://localhost:8000/health`, browse `http://localhost:8000/`, and stop with `docker compose down`. Copy `.env.example` to `.env` when configuring a vision API. Rebuild after changes to native code or dependencies. Run `python examples/run_demo.py --mode compare` to exercise the visual path without a model; add `--ai` or use `--mode ask` only when a vision API is configured.

## Code Style

Follow surrounding code: four-space indentation in Python and C++, `snake_case` for Python functions and C++ filenames, and descriptive module names. Keep route and job handling in `api/src/main.py` or `api/src/ask.py`, settings in `api/src/config.py`, and PDF processing in `engine/src/`. The CMake build requires C++23 and enables `-Wall -Wextra -Wpedantic` for GCC and Clang. No formatter or linter is configured; avoid unrelated formatting changes.

## Testing

Install `api/requirements.txt`, then run `python -m unittest discover -s tests -v`. Unit tests use controlled model responses. For integration changes, run the bundled PDFs through Compare and Ask, inspect the marked PDFs and `changes.md`, and check `explanation_status`: a partial model report is not a complete AI result. Name new unit tests `test_*.py`. No coverage threshold is configured.

## Commits and Pull Requests

The original application history contains only `First commit.`, so it establishes no message convention. Use short imperative subjects. In a pull request, summarize behavior, list test results, link any issue, and include before/after PDFs or screenshots for visual changes.

## Security

Keep `.env`, API keys, customer drawings, generated ZIPs, and `examples/output/` out of Git. Use only the synthetic files in `examples/` for shareable tests. The vision model produces text; generated PDF marks are review aids, not CAD measurements.
