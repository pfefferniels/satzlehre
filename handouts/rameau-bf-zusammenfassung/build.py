# /// script
# requires-python = ">=3.10"
# dependencies = ["verovio"]
# ///
"""Print the one-page summary of „Einführung in Rameaus Basse fondamentale“ to pdf/ in the course folder.

Same route as scores/handout.py: Verovio SVG inline in HTML, printed by headless Chrome, which loads the
web font Verovio uses for figured-bass accidentals.
"""

import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from string import Template

import verovio

HERE = Path(__file__).resolve().parent
TARGET = HERE.parents[1] / "pdf" / "rameau-basse-fondamentale-zusammenfassung.pdf"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

# Verovio lays out in tenths of a millimetre at scale 100; every example prints at this fraction of that,
# so that all of them share one staff size.
PRINT_SCALE = 0.62
COLUMN_MM = 88

# Tighter than Verovio's default spacing, so that the longer examples fit one column in one system.
TIGHT = {"spacingLinear": 0.15, "spacingNonLinear": 0.5}


@dataclass(frozen=True)
class Example:
    width_mm: float | None = None  # one system justified to this printed width; natural width if None
    tight: bool = False


EXAMPLES = {
    "pardies": Example(),
    "enchainement": Example(COLUMN_MM),
    "marches": Example(COLUMN_MM, tight=True),
    "kadenzen": Example(COLUMN_MM),
    "unique": Example(COLUMN_MM, tight=True),
    "corelli": Example(),
}

OPTIONS = {
    "adjustPageHeight": True,
    "header": "none",
    "footer": "none",
    "svgViewBox": True,
    "spacingStaff": 6,
    "pageMarginTop": 10,
    "pageMarginBottom": 10,
    "pageMarginLeft": 10,
    "pageMarginRight": 10,
}


def layout(example: Example) -> dict:
    spacing = TIGHT if example.tight else {}
    if example.width_mm is None:
        return spacing | {"breaks": "none", "adjustPageWidth": True}
    width = round(example.width_mm * 10 / PRINT_SCALE)
    return spacing | {"breaks": "auto", "pageWidth": width, "minLastJustification": 0}


def printed_size(svg: str) -> str:
    """The SVG with width and height in millimetres, from Verovio's viewBox in tenths of a millimetre."""
    width, height = (float(n) / 10 * PRINT_SCALE for n in re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', svg).groups())
    return svg.replace("<svg ", f'<svg width="{width:.1f}mm" height="{height:.1f}mm" ', 1)


def render(name: str, example: Example) -> str:
    toolkit = verovio.toolkit()
    toolkit.setOptions(OPTIONS | layout(example))
    if not toolkit.loadFile(str(HERE / f"{name}.mei")):
        raise ValueError(f"Verovio could not load {name}.mei")
    svg = toolkit.renderToSVG(1)
    if toolkit.getPageCount() != 1 or svg.count('class="system"') != 1:
        raise ValueError(f"{name}.mei does not fit in one system")
    return printed_size(svg)


def handout_html() -> str:
    figures = {name: render(name, example) for name, example in EXAMPLES.items()}
    return Template((HERE / "handout.html").read_text(encoding="utf-8")).substitute(figures)


def print_pdf(html: str, target: Path) -> Path:
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "handout.html"
        page.write_text(html, encoding="utf-8")
        subprocess.run(
            [CHROME, "--headless", "--disable-gpu", "--no-pdf-header-footer", f"--print-to-pdf={target}", page.as_uri()],
            check=True,
            capture_output=True,
        )
    return target


if __name__ == "__main__":
    TARGET.parent.mkdir(exist_ok=True)
    print(print_pdf(handout_html(), TARGET))
