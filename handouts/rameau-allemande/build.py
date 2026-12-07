"""Print Rameau's Allemande as two double-sided A4 landscape sheets to ../../pdf, one per page of the score.

Each front leaves the basse fondamentale staff empty for the students to fill in and drops the cadence labels
above the accords; each back shows the analysis as it appears on the slides of session 12.
The score exists only as SVG (pdftocairo output of a MuseScore PDF), so both are removed geometrically:
the staff loses everything in its band except staff lines, barlines, clef, time signature and label,
the accords lose the text and brackets between them and the basse continuë.
"""

import base64
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PAGES = [ROOT / "img" / f"rameau-allemande-a-{n}.svg" for n in (1, 2)]
TARGET = ROOT / "pdf" / "rameau-allemande-basse-fondamentale.pdf"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

SVG_NS = "http://www.w3.org/2000/svg"
HREF = "{http://www.w3.org/1999/xlink}href"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")

NUMBER = re.compile(r"-?\d+(?:\.\d+)?(?:[eE]-?\d+)?")
STAVES_PER_SYSTEM = 4  # basse continuë (two staves), accords, basse fondamentale
ACCORDS, BASSE_FONDAMENTALE = 2, 3
LINES_PER_STAFF = 5
# Clef and time signature lie within this distance of the staff's start; the first note comes later.
HEADER_SPACES = 5
# Both pages share one horizontal range so their systems line up when stacked.
X_RANGE = (10.4, 822.1)


@dataclass(frozen=True)
class Box:
    left: float
    top: float
    right: float
    bottom: float

    @classmethod
    def around(cls, points: list[tuple[float, float]]) -> "Box":
        xs, ys = zip(*points)
        return cls(min(xs), min(ys), max(xs), max(ys))

    def shifted(self, x: float, y: float) -> "Box":
        return Box(self.left + x, self.top + y, self.right + x, self.bottom + y)

    @property
    def width(self) -> float:
        return self.right - self.left

    @property
    def height(self) -> float:
        return self.bottom - self.top

    @property
    def middle(self) -> float:
        return (self.top + self.bottom) / 2


@dataclass(frozen=True)
class Mark:
    """One drawn element of the page and the box it covers."""

    element: ET.Element
    box: Box

    @property
    def is_glyph(self) -> bool:
        return self.element.tag == f"{{{SVG_NS}}}use"

    @property
    def is_horizontal_line(self) -> bool:
        return not self.is_glyph and self.box.height < 0.01

    @property
    def is_vertical_line(self) -> bool:
        return not self.is_glyph and self.box.width < 0.01


@dataclass(frozen=True)
class Staff:
    lines: tuple[float, ...]
    start: float
    end: float

    @property
    def top(self) -> float:
        return self.lines[0]

    @property
    def bottom(self) -> float:
        return self.lines[-1]

    @property
    def space(self) -> float:
        return (self.bottom - self.top) / (LINES_PER_STAFF - 1)


def points(path_data: str) -> list[tuple[float, float]]:
    numbers = [float(n) for n in NUMBER.findall(path_data)]
    return list(zip(numbers[::2], numbers[1::2]))


def transformed(points_: list[tuple[float, float]], transform: str | None) -> list[tuple[float, float]]:
    if not transform:
        return points_
    a, b, c, d, e, f = (float(n) for n in NUMBER.findall(transform))
    return [(a * x + c * y + e, b * x + d * y + f) for x, y in points_]


def glyph_boxes(root: ET.Element) -> dict[str, Box]:
    """The outline box of every glyph definition, relative to its origin."""
    return {
        glyph.get("id"): Box.around(points(path.get("d")))
        for glyph in root.iter(f"{{{SVG_NS}}}g")
        if glyph.get("id") and (path := glyph.find(f"{{{SVG_NS}}}path")) is not None and points(path.get("d"))
    }


def marks(root: ET.Element) -> list[Mark]:
    definitions = set(root.find(f"{{{SVG_NS}}}defs").iter())
    glyphs = glyph_boxes(root)

    def mark(element: ET.Element) -> Mark | None:
        if element.tag == f"{{{SVG_NS}}}path":
            return Mark(element, Box.around(transformed(points(element.get("d")), element.get("transform"))))
        if element.tag == f"{{{SVG_NS}}}use" and (glyph := glyphs.get(element.get(HREF)[1:])):
            return Mark(element, glyph.shifted(float(element.get("x")), float(element.get("y"))))
        return None

    return [m for element in root.iter() if element not in definitions and (m := mark(element))]


def staves(page: list[Mark]) -> list[Staff]:
    staff_lines = [m.box for m in page if m.is_horizontal_line and m.box.width > 300]
    heights = sorted({round(line.top, 2) for line in staff_lines})
    if len(heights) % LINES_PER_STAFF:
        raise ValueError(f"{len(heights)} staff lines do not make whole staves")
    groups = [tuple(heights[i : i + LINES_PER_STAFF]) for i in range(0, len(heights), LINES_PER_STAFF)]
    extent = {round(line.top, 2): line for line in staff_lines}
    return [Staff(group, extent[group[0]].left, extent[group[0]].right) for group in groups]


def font(mark: Mark) -> str:
    """pdftocairo numbers glyphs font by font, as glyph-<font>-<glyph>."""
    return mark.element.get(HREF).rsplit("-", 1)[0]


def systems(page_staves: list[Staff], role: int) -> list[tuple[int, Staff]]:
    """The staff with the given role in every system, with its index on the page."""
    return [(index, page_staves[index]) for index in range(role, len(page_staves), STAVES_PER_SYSTEM)]


def basse_fondamentale_bands(page_staves: list[Staff], page_bottom: float) -> list[tuple[Staff, float, float]]:
    """Each basse fondamentale staff with the vertical band its notes and figures occupy."""

    def band(index: int, staff: Staff) -> tuple[Staff, float, float]:
        foot = (staff.bottom + page_staves[index + 1].top) / 2 if index + 1 < len(page_staves) else page_bottom
        return staff, (page_staves[index - 1].bottom + staff.top) / 2, foot

    return [band(index, staff) for index, staff in systems(page_staves, BASSE_FONDAMENTALE)]


def belongs_to_frame(mark: Mark, staff: Staff) -> bool:
    """Staff lines, barlines, label, clef and time signature: what an empty staff still shows."""
    box = mark.box
    if mark.is_glyph:
        return box.left < staff.start + HEADER_SPACES * staff.space
    if mark.is_horizontal_line:
        return box.width > 300
    spans_staff = abs(box.top - staff.top) < 0.5 and abs(box.bottom - staff.bottom) < 0.5
    return spans_staff and box.width < 3


def basse_fondamentale(page: list[Mark], page_staves: list[Staff], page_bottom: float) -> list[Mark]:
    return [
        mark
        for staff, top, bottom in basse_fondamentale_bands(page_staves, page_bottom)
        for mark in page
        if top <= mark.box.middle <= bottom and mark.box.height < 2 * (staff.bottom - staff.top)
        and not belongs_to_frame(mark, staff)
    ]


def score_fonts(page: list[Mark], page_staves: list[Staff], page_bottom: float) -> set[str]:
    """The fonts of notes and of thoroughbass figures: text in any other font is an analytical label."""
    staff = page_staves[0]
    clef = min((m for m in page if m.is_glyph and m.box.left >= staff.start and staff.top <= m.box.middle <= staff.bottom),
               key=lambda m: m.box.left)
    below_basse_fondamentale = Counter(
        font(m) for staff, _, bottom in basse_fondamentale_bands(page_staves, page_bottom)
        for m in page if m.is_glyph and staff.bottom < m.box.top and m.box.bottom <= bottom and font(m) != font(clef)
    )
    figures, _ = below_basse_fondamentale.most_common(1)[0]
    return {font(clef), figures}


def is_bracket(mark: Mark, accords: Staff) -> bool:
    """The lines and hooks marking the span of a cadence or an enchaînement, just above the accords."""
    box, space = mark.box, accords.space
    above = accords.top - 3.5 * space <= box.top and box.bottom <= accords.top - 0.5 * space
    hook = mark.is_vertical_line and box.height < 2 * space
    line = mark.is_horizontal_line and box.width > 4 * space
    return above and (hook or line)


def system_labels(page: list[Mark], bass: Staff, accords: Staff, kept_fonts: set[str]) -> list[Mark]:
    """Cadence names, enchaînements and their brackets between basse continuë and accords.

    A text counts as a label when it stands over a bracket, which keeps the "etc." at the end of the piece.
    """
    brackets = [mark for mark in page if is_bracket(mark, accords)]
    reach = 6 * accords.space
    lines = [bracket.box for bracket in brackets if bracket.is_horizontal_line]

    def over_bracket(box: Box) -> bool:
        centre = (box.left + box.right) / 2
        return any(line.left - reach <= centre <= line.right + reach and box.bottom <= line.top for line in lines)

    texts = [
        mark
        for mark in page
        if mark.is_glyph and font(mark) not in kept_fonts and bass.bottom < mark.box.middle < accords.top
        and over_bracket(mark.box)
    ]
    return brackets + texts


def cadence_labels(page: list[Mark], page_staves: list[Staff], page_bottom: float) -> list[Mark]:
    kept_fonts = score_fonts(page, page_staves, page_bottom)
    return [
        mark
        for index, accords in systems(page_staves, ACCORDS)
        for mark in system_labels(page, page_staves[index - 1], accords, kept_fonts)
    ]


def exercise(svg: Path) -> ET.ElementTree:
    """The page with an empty basse fondamentale staff and the accords without their cadence labels."""
    tree = ET.parse(svg)
    root = tree.getroot()
    page = marks(root)
    page_staves = staves(page)
    _, top, _, height = (float(n) for n in root.get("viewBox").split())
    doomed = basse_fondamentale(page, page_staves, top + height) + cadence_labels(page, page_staves, top + height)
    parents = {child: parent for parent in root.iter() for child in parent}
    for element in {mark.element for mark in doomed}:
        parents[element].remove(element)
    return tree


def cropped(tree: ET.ElementTree, top: float, bottom: float) -> str:
    """The page as SVG markup, cut to the shared horizontal range and the given vertical one."""
    root = tree.getroot()
    left, right = X_RANGE
    root.set("viewBox", f"{left} {top} {right - left} {bottom - top}")
    for size in ("width", "height"):
        root.attrib.pop(size, None)
    return ET.tostring(root, encoding="unicode")


def page_range(svg: Path) -> tuple[float, float]:
    """The vertical extent of the music: from the page's first mark below the running header to its foot."""
    root = ET.parse(svg).getroot()
    page = marks(root)
    first_staff = staves(page)[0]
    header_limit = first_staff.top - 8 * first_staff.space
    _, top, _, height = (float(n) for n in root.get("viewBox").split())
    music_top = min(m.box.top for m in page if m.box.top > header_limit)
    return min(top + height, music_top) - 2, top + height


SHEET = """<!doctype html>
<html lang="de">
<head>
<meta charset="utf-8">
<style>
  @page {{ size: A4 landscape; margin: 0; }}
  body {{ margin: 0; color: #111827; font-family: "Iowan Old Style", "Palatino Linotype", Palatino, Georgia, serif; }}
  .side {{ width: 297mm; height: 210mm; box-sizing: border-box; padding: 6mm 7mm 5mm; break-after: page; display: flex; flex-direction: column; }}
  .side:last-child {{ break-after: auto; }}
  .running {{ font-size: 8.5pt; color: #6b7280; border-bottom: 0.4pt solid #e5e7eb; padding-bottom: 1mm; }}
  .score {{ display: block; width: 100%; height: auto; }}
  .source {{ margin: auto 0 0; font-size: 7pt; color: #4b5563; }}
</style>
</head>
<body>
{sides}
</body>
</html>
"""

SIDE = """<section class="side">
  <div class="running">Seminar Satzlehre ZHdK 2026</div>
  {score}
  <p class="source">Jean-Philippe Rameau, <cite>Nouvelles Suites de pièces de clavecin</cite>, Paris o. J., Allemande. Akkorde und basse fondamentale: Niels Pfeffer.</p>
</section>"""


def side(svg: str) -> str:
    """One page of the score, as an image: inline, the pages' identical glyph ids would resolve to each other's glyphs."""
    data = base64.b64encode(svg.encode()).decode()
    return SIDE.format(score=f'<img class="score" src="data:image/svg+xml;base64,{data}" alt="">')


def sheets() -> str:
    """Each page of the score on its own sheet: the exercise on the front, the analysis on the back."""
    sides = [
        side(cropped(tree, *page_range(svg)))
        for svg in PAGES
        for tree in (exercise(svg), ET.parse(svg))
    ]
    return SHEET.format(sides="\n".join(sides))


def print_pdf(html: str, target: Path) -> Path:
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "sheet.html"
        page.write_text(html, encoding="utf-8")
        subprocess.run(
            [CHROME, "--headless", "--disable-gpu", "--no-pdf-header-footer", f"--print-to-pdf={target}", page.as_uri()],
            check=True,
            capture_output=True,
        )
    return target


if __name__ == "__main__":
    print(print_pdf(sheets(), TARGET))
