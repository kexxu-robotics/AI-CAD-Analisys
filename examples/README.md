# CAD drawing examples

`plate_A.pdf` and `plate_B.pdf` are one-page A4 vector exports from the corresponding DXF files. They represent two revisions of the same mounting plate. The only intended edits are the top-right H4 hole diameter (**12 to 16 mm**) and central slot length (**40 to 50 mm**); the slot height remains 14 mm. These are synthetic test drawings, not customer files.

Start the application as described in the root README. Then run:

```bash
python examples/run_demo.py --mode compare
python examples/run_demo.py --mode compare --ai
python examples/run_demo.py --mode ask
```

The visual Compare example needs no model. `--ai` and Ask require an OpenAI-compatible vision model configured in `.env`. The script uses `http://localhost:8000` by default; pass `--base-url` to use another server. Pass `--output` to choose a different result directory. The default `examples/output/` is ignored by Git.

Compare saves `results.zip`, the three PDF outputs, `status.json`, and `changes.md` when AI is enabled. Ask saves `source.pdf`, `marked.pdf`, `evidence.png`, `answer.json`, and `status.json`. The AI report can vary between runs or be partial when the model service fails; read `explanation_status` before using it. The visual engine still returns its marked PDFs when AI explanations fail.

To regenerate the PDFs from their DXF sources, install `requirements.txt` in a Python environment and run `python examples/generate.py` from the repository root. The script independently reads each DXF and exports it as PDF through ezdxf's PyMuPDF drawing backend.

## Record a continuous UI showcase

With Docker running, start the optional recorder from the repository root:

```bash
docker compose --profile recording run -d --build recorder
```

The returned container ID can be followed with `docker logs -f <container-id>`. The browser runs headlessly in an isolated container and uses the live backend and configured vision model. It records complete Ask and Compare interactions, saves the downloaded PDF/ZIP and result text, then converts each continuous recording to an accelerated MP4. The full WebM recordings remain available. Results are written under the ignored `examples/output/showcase/<timestamp>-sample/`; a partial or failed model result is labeled as such in `results.json`. Headless Chromium may leave embedded PDF frames blank in the recording; inspect the downloaded marked PDF separately.

For the customer drawing pair, copy `P006647-115BK10-020-MC0001_0.PDF` and `P006647-115BK10-020-MC0001_1E.PDF` into the ignored `examples/private/` directory on the machine running Docker. After the sample succeeds, run:

```bash
SHOWCASE_MODE=real docker compose --profile recording run -d --build recorder
```

The real run uses revision B for Ask and asks about legend numbers, duplicates, and unmatched callouts. It compares A to B without a focus prompt. Outputs go to a separate `-real/` directory. Keep customer PDFs and recordings out of Git unless sharing is explicitly approved.
