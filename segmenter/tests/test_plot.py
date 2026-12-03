import xml.etree.ElementTree as ET

from fleet_segment.align import Match
from fleet_segment.plot import svg
from fleet_segment.table import Line

NS = "{http://www.w3.org/2000/svg}"


def test_one_dot_per_line_bands_per_scene_and_no_line_text():
    lines = [Line("e", i, f"SECRET LINE {i}", 10 * i) for i in range(1, 4)]
    ms = [
        Match(line, 100.0 + 5 * i, 102.0 + 5 * i, 0.9 if i < 3 else 0.5)
        for i, line in enumerate(lines, 1)
    ]
    scenes = [{"scene": "ch1-s001", "start": 98.0, "end": 120.0}]
    out = svg(scenes, ms)
    root = ET.fromstring(out)
    assert len(root.findall(f".//{NS}circle")) == 3
    assert len(root.findall(f".//{NS}rect[@class='scene']")) == 1
    assert "SECRET" not in out
    assert "ch1-s001" in out


def test_empty_input_is_still_a_valid_svg():
    ET.fromstring(svg([], []))
