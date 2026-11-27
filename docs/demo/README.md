# Recorded live-model demo

These files record a successful end-to-end UI test on November 26, 2026. Isolated Chromium submitted `examples/plate_A.pdf` and `examples/plate_B.pdf` to the running FastAPI application. The application used an OpenAI-compatible remote vision model with streaming enabled. No mock model or fixture was started for this run; no credentials are included.

The root README embeds short animated previews from the two MP4 recordings. Click a preview to open the complete video.

- [Ask video](ask-dynamic.mp4) and [streaming screenshot](ask-streaming.png): the model answered that H4 is 16 mm and identified the upper-right hole in the front view. The UI response is in [`ask-result.json`](ask-result.json).
- [Compare video](compare-dynamic.mp4) and [streaming screenshot](compare-streaming.png): all four regions received explanations. The model identified the slot label change from `40 x 14` to `50 x 14` and the H4 diameter label change from `12` to `16`. See [`compare-report.txt`](compare-report.txt) and [`compare-result.json`](compare-result.json).

The screenshots were taken while model text was still arriving. The image shown next to the text is rendered from the input PDF and sent to the vision model; it is not a model-generated image. The final seconds of each MP4 show a render of the downloaded PDF because the headless browser did not display embedded PDF frames. Model wording and timing can vary in future runs. A separate earlier attempt had a transient model connection error and was labeled partial; the videos here are from the successful run.
