"""Build two revisions of one DXF drawing and independently export both to PDF."""

from pathlib import Path

import ezdxf
from ezdxf.addons.drawing import Frontend, RenderContext, config, layout, pymupdf


ROOT = Path(__file__).resolve().parent


def build_drawing(hole_diameter: int, slot_width: int) -> ezdxf.document.Drawing:
    drawing = ezdxf.new("R2018", setup=True)
    drawing.header["$INSUNITS"] = 4  # millimeters
    for name, weight in (("FRAME", 18), ("OUTLINE", 35), ("DIM", 18)):
        drawing.layers.new(name, dxfattribs={"color": 7, "lineweight": weight})
    model = drawing.modelspace()

    def line(start, end, layer="DIM"):
        model.add_line(start, end, dxfattribs={"layer": layer})

    def rectangle(x0, y0, x1, y1, layer="OUTLINE"):
        model.add_lwpolyline(
            [(x0, y0), (x1, y0), (x1, y1), (x0, y1)],
            close=True,
            dxfattribs={"layer": layer},
        )

    def label(value, x, y, height=3.2, layer="DIM"):
        model.add_text(
            value,
            dxfattribs={"insert": (x, y), "height": height, "layer": layer},
        )

    # Fixed sheet and title block keep the export bounds identical in both revisions.
    rectangle(5, 5, 292, 205, "FRAME")
    line((5, 28), (292, 28), "FRAME")
    line((205, 5), (205, 28), "FRAME")
    line((245, 5), (245, 28), "FRAME")
    label("MOUNTING PLATE - FRONT AND EDGE VIEWS", 13, 191, 4.2)
    label("PART: MP-160-100", 211, 19, 2.7)
    label("UNITS: mm", 211, 11, 2.7)
    label("DXF / A4 / 1:1", 251, 19, 2.7)
    label("REVISION TEST", 251, 11, 2.5)

    # Front view: 160 x 100 plate, four holes and a central rounded slot.
    rectangle(38, 60, 198, 160)
    holes = [(58, 80), (178, 80), (58, 140), (178, 140)]
    for index, center in enumerate(holes):
        diameter = hole_diameter if index == 3 else 12
        model.add_circle(center, diameter / 2, dxfattribs={"layer": "OUTLINE"})
        x, y = center
        line((x - 9, y), (x + 9, y))
        line((x, y - 9), (x, y + 9))

    radius = 7
    left = 118 - (slot_width / 2 - radius)
    right = 118 + (slot_width / 2 - radius)
    line((left, 110 + radius), (right, 110 + radius), "OUTLINE")
    line((left, 110 - radius), (right, 110 - radius), "OUTLINE")
    model.add_arc((left, 110), radius, 90, 270, dxfattribs={"layer": "OUTLINE"})
    model.add_arc((right, 110), radius, 270, 90, dxfattribs={"layer": "OUTLINE"})
    label(f"SLOT {slot_width} x 14", 96, 91, 3.4)

    # Stable dimension lines and labels make the changed geometry readable.
    line((38, 160), (38, 174))
    line((198, 160), (198, 174))
    line((38, 171), (198, 171))
    label("160", 113, 175)
    line((38, 60), (23, 60))
    line((38, 160), (23, 160))
    line((26, 60), (26, 160))
    label("100", 15, 108)
    line((184, 146), (214, 166))
    label(f"H4 DIA {hole_diameter}", 213, 169, 3.2)
    label("FRONT VIEW", 94, 48, 3.5)

    # Edge view is unchanged between revisions.
    rectangle(225, 69, 237, 151)
    line((225, 69), (225, 158))
    line((237, 69), (237, 158))
    line((225, 155), (237, 155))
    label("12", 227, 160)
    label("EDGE", 224, 48, 3.5)
    return drawing


def export_pdf(dxf_path: Path, pdf_path: Path) -> None:
    # Read the saved CAD file for each revision before producing its vector PDF.
    drawing = ezdxf.readfile(dxf_path)
    backend = pymupdf.PyMuPdfBackend()
    frontend = Frontend(
        RenderContext(drawing), backend,
        config=config.Configuration(background_policy=config.BackgroundPolicy.WHITE),
    )
    frontend.draw_layout(drawing.modelspace())
    page = layout.Page(297, 210, layout.Units.mm, margins=layout.Margins.all(0))
    pdf_path.write_bytes(backend.get_pdf_bytes(page, settings=layout.Settings(scale=1, fit_page=False)))


for name, diameter, width in (("A", 12, 40), ("B", 16, 50)):
    dxf = ROOT / f"plate_{name}.dxf"
    pdf = ROOT / f"plate_{name}.pdf"
    build_drawing(diameter, width).saveas(dxf)
    export_pdf(dxf, pdf)
    print(f"{name}: H4 diameter {diameter} mm, slot width {width} mm -> {pdf.name}")
