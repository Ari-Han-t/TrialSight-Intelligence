import pymupdf
import pytest

from app.services.europepmc import EpmcRecord, abstract_to_parsed, jats_to_parsed, strip_markup
from app.services.pdf_parser import parse_pdf

JATS = """<article><front><article-meta><abstract><p>Short abstract text.</p></abstract></article-meta></front>
<body>
<sec><title>Introduction</title><p>Intro paragraph. Registered NCT04280705.</p></sec>
<sec><title>Methods</title><p>We randomised patients.</p>
  <sec><title>Statistical analysis</title><p>Cox models were used.</p></sec>
  <table-wrap><label>Table 1</label><caption><p>Baseline</p></caption><table><thead><tr><th>Arm</th><th>N</th></tr></thead>
  <tbody><tr><td>A</td><td>10</td></tr><tr><td>B</td><td>12</td></tr></tbody></table></table-wrap></sec>
<sec><title>Results</title><p>Primary outcome improved.</p><fig><label>Figure 1</label><caption><p>Flow of patients</p></caption></fig></sec>
</body><back><ack><p>Funded by someone.</p></ack></back></article>"""


def test_jats_sections_tables_figures():
    p = jats_to_parsed(JATS)
    secs = {x.section for x in p.paras}
    assert {"abstract", "introduction", "methods", "results", "back_matter"} <= secs
    stat = next(x for x in p.paras if "Cox" in x.text)
    assert stat.section == "methods"  # subsection inherits the parent
    assert len(p.tables) == 1 and p.tables[0].rows == [["Arm", "N"], ["A", "10"], ["B", "12"]]
    assert p.tables[0].caption.startswith("Table 1")
    assert p.figures[0].caption.startswith("Figure 1")
    assert p.metadata.nct_ids == ["NCT04280705"]


def test_strip_markup_and_abstract_doc():
    assert strip_markup("<h4>Aim</h4> a &amp; b") == "Aim a & b"
    rec = EpmcRecord("1", None, "T", [], 2020, None, None, "Abstract NCT01234567 text.", False, None)
    parsed = abstract_to_parsed(rec)
    assert parsed.paras[0].section == "abstract" and parsed.metadata.nct_ids == ["NCT01234567"]


def _synthetic_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    y = 72
    page.insert_text((72, y), "A Randomised Trial of Drug X in Adults", fontsize=20)
    y += 40
    for heading, body in [
        ("Abstract", "We tested drug X. Registered as NCT04280705."),
        ("Introduction", "Condition Y is common."),
        ("Methods", "Adults were randomised 1:1 to drug X or placebo."),
        ("Results", "The primary outcome occurred in 10% versus 20%."),
        ("References", "1. Someone. A paper."),
    ]:
        page.insert_text((72, y), heading, fontsize=12)
        page.insert_text((72, y + 16), body, fontsize=10)
        y += 50
    return doc.tobytes()


def test_parse_synthetic_pdf():
    parsed = parse_pdf(_synthetic_pdf())
    assert len(parsed.pages) == 1 and parsed.pages[0].thumbnail and parsed.pages[0].thumbnail[:4] == b"\x89PNG"
    sections = {p.section: p.text for p in parsed.paras}
    assert "randomised 1:1" in sections["methods"]
    assert "10% versus 20%" in sections["results"]
    assert "references" in sections
    assert parsed.metadata.nct_ids == ["NCT04280705"]
    assert parsed.metadata.title and "Randomised Trial" in parsed.metadata.title


def test_parse_rejects_bad_pdf():
    with pytest.raises((ValueError, RuntimeError)):
        parse_pdf(b"%PDF-1.4 not really")
