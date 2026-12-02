# AI CAD Analysis

A local web application for reviewing changes between two CAD-exported PDFs and asking a question about one drawing. A C++23 engine detects visual differences and produces marked PDFs. An optional vision model adds English explanations through an OpenAI-compatible Chat Completions API. During streaming, the browser shows the image sent to the model, a live preview of model reasoning when the API supplies `reasoning_content`, and partial structured answer text.

## Live demo

These animations show a recorded run against the configured remote vision model. Click either preview to watch the full video.

### Ask a drawing

[![Ask demo: model answer arriving beside the CAD drawing](docs/demo/ask-preview.gif)](docs/demo/ask-dynamic.mp4)

### Compare drawings

[![Compare demo: model explanation arriving beside before and after CAD crops](docs/demo/compare-preview.gif)](docs/demo/compare-dynamic.mp4)

[Run details and the model's returned text](docs/demo/README.md)

## Quick start

With Docker Desktop running:

```bash
git clone https://github.com/kexxu-robotics/AI-CAD-Analisys.git
cd AI-CAD-Analisys
docker compose up --build -d
curl http://localhost:8000/health
```

On PowerShell, use `curl.exe` instead of `curl`. Open [Compare](http://localhost:8000/) and upload the included PDFs from `examples/`. API documentation is at [localhost:8000/docs](http://localhost:8000/docs). Stop the service with `docker compose down`. No `.env` is needed for visual comparison.

On Macs with Apple Silicon, Compose builds and runs the current `linux/amd64` image through Docker's architecture emulation because the Conan profile is fixed to x86_64. The first build may take longer. The same commands work on Intel Macs. If port 8000 is already in use, change the host side of `8000:8000` in `docker-compose.yml`.

To enable AI explanations and Ask, copy `.env.example` to `.env` (`cp .env.example .env` on macOS; `Copy-Item .env.example .env` on PowerShell) and set the model connection:

```dotenv
VLM_BASE_URL=http://your-model-host:8001/v1
VLM_MODEL=your-vision-model-id
VLM_API_KEY=your-key-if-required
VLM_STREAM=true
```

The model server must be reachable **from the Docker container**, accept image input through `/chat/completions`, and return text in the OpenAI-compatible response format. Restart the service after changing `.env`: `docker compose up -d --force-recreate`. Never commit `.env` or customer drawings.

Model requests are capped at 32 MB by default (`VLM_MAX_BODY_MB`). Ask and Compare preserve the PNG image as generated when the full request fits; if it exceeds the limit, they reduce its dimensions while preserving aspect ratio before sending it. The model server may impose a smaller limit.

A model with a short context window may reject a dense drawing even when the request is under 32 MB. If Ask receives a context-limit error, it retries once with a smaller image and flags the reduced resolution in the answer. If the retry still exceeds the model context, the UI reports the token limit and recommends a cropped drawing or a larger server-side context window.

`/ui/config` confirms that model settings are present; it does not check whether the model is currently running. If the model API rejects a request, Ask displays an error instead of continuing to load. Compare stops further AI requests, reports the problem, and still provides the marked visual PDFs. Check `docker compose logs --tail=100 backend` for server-side details.

## Run the included examples

[`examples/plate_A.pdf`](examples/plate_A.pdf) and [`examples/plate_B.pdf`](examples/plate_B.pdf) are independent vector PDF exports of two DXF revisions of a mounting plate. Revision B changes the H4 hole from **12 to 16 mm** and the central slot from **40 × 14 to 50 × 14 mm**. The PDFs are ready to upload in the UI.

With the service running, these commands submit the same files over HTTP and save the outputs under `examples/output/`:

```bash
python examples/run_demo.py --mode compare       # Visual PDF diff; no model needed
python examples/run_demo.py --mode compare --ai  # Adds a vision-model report
python examples/run_demo.py --mode ask           # Asks about H4 in plate_B.pdf
```

The AI commands require the model settings above. The script calls the running API, polls the job, and downloads its actual outputs; it contains no mock responses. See [example details](examples/README.md) for the expected files and how to regenerate the PDFs from DXF.

The [recorded live-model demo](docs/demo/README.md) shows these same PDFs in the UI, including partial text arriving beside the drawing. It records an observed run, not a fixed response built into the application.

## Processing and outputs

**Compare** accepts two PDFs at `POST /process`. Poll `/status/{job_id}` and download `/result/{job_id}`. The ZIP contains `comparison.pdf`, `output_a.pdf`, and `output_b.pdf`; with `explain=true`, it also contains `changes.md`. The optional `prompt` field guides the written explanation while the visual engine still detects every change. Each detected region is rendered as an A/B crop for the model. During streaming, `/status/{job_id}` exposes partial fields and `/analysis/{job_id}/region/{index}.png` serves the current crop. Downloading the ZIP removes the temporary job.

**Ask** accepts one single-page PDF (up to 20 MB) and a question at `POST /ask`. Poll `/ask/status/{job_id}`; fetch `marked.pdf`, `evidence.png`, and `answer.json` from `/ask/file/{job_id}/{filename}`. The model receives a rendered page and searchable text when present. Its reported location helps mark an approximate evidence area. The model generates text, not a new CAD file or image. Confirm critical measurements against the original drawing.

The live status endpoints expose up to the latest 2,000 characters of model reasoning as `reasoning_preview` when the model emits it. This is provisional model output, separate from the validated JSON fields and absent from the downloaded report.

## Development

`api/src/` holds FastAPI routes, configuration, and vision-model integration. `api/static/` contains the English UI. `engine/src/` contains the native comparator; `engine/CMakeLists.txt`, `engine/conanfile.txt`, and `engine/conan_profiles/` define its build. `tests/` contains Python `unittest` checks. Run `python -m unittest discover -s tests -v` after installing `api/requirements.txt`; rebuild the Docker image after native changes. Unit tests use controlled responses, while the included demo script uses the configured live API.
