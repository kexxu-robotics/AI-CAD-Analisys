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
