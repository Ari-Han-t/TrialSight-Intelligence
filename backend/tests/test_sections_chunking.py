from app.services.chunking import Para, chunk_paragraphs, make_header, table_chunks
from app.services.sections import SectionTracker, canonical_section, normalize_heading


def test_normalize_heading():
    assert normalize_heading("2. Materials and Methods") == "materials and methods"
    assert normalize_heading("RESULTS:") == "results"
    assert normalize_heading("III. Discussion") == "discussion"


def test_tracker_basic_flow():
    t = SectionTracker()
    assert t.section == "front"
    assert t.heading("Abstract") == "abstract"
    assert t.heading("Introduction") == "introduction"
    assert t.heading("Patients and Methods") == "methods"
    assert t.heading("Results") == "results"
    assert t.heading("Discussion") == "discussion"
    assert t.heading("Conclusions") == "conclusion"
    assert t.heading("References") == "references"
    assert t.heading("Methods") is None  # nothing after references reopens the body
    assert t.heading("Statistical analysis") is None  # unknown subheading keeps the section


def test_structured_abstract_does_not_hijack_body():
    t = SectionTracker()
    t.heading("Abstract")
    for label in ("Background", "Methods", "Results", "Conclusions"):
        assert t.heading(label) == "abstract"
    t.heading("Keywords")
    assert t.heading("Background") == "introduction"  # body heading after the abstract
    assert t.heading("Methods") == "methods"
    assert t.heading("Results") == "results"


def test_abstract_without_heading_on_first_page():
    t = SectionTracker()
    assert t.heading("Background", page=1) == "abstract"
    assert t.heading("Methods", page=1) == "abstract"
    assert t.heading("Introduction", page=1) == "introduction"


def test_canonical_section():
    assert canonical_section("Materials and Methods") == "methods"
    assert canonical_section("Something else") is None


def _words(n: int, prefix: str = "w") -> str:
    # n words arranged in 10-word sentences
    sents = []
    for i in range(0, n, 10):
        sents.append(" ".join(f"{prefix}{j}" for j in range(i, min(n, i + 10))).capitalize() + ".")
    return " ".join(sents)


def test_chunks_respect_section_boundaries_and_size():
    paras = [Para(1, "methods", _words(500)), Para(2, "results", _words(100, "r"))]
    chunks = chunk_paragraphs(paras, title="Trial X", target_words=200, overlap_words=30)
    assert {c.section for c in chunks} == {"methods", "results"}
    assert all(len(c.text.split()) <= 200 for c in chunks)
    methods = [c for c in chunks if c.section == "methods"]
    assert len(methods) >= 3
    # overlap: the next chunk starts with sentences contained in the previous one
    first_tail = methods[0].text.split(". ")[-1]
    assert first_tail.rstrip(".") in methods[1].text


def test_chunks_track_pages_and_header():
    paras = [Para(3, "results", _words(150)), Para(4, "results", _words(150, "b"))]
    chunks = chunk_paragraphs(paras, title="Trial X", target_words=400, overlap_words=0)
    assert len(chunks) == 1
    assert (chunks[0].page_start, chunks[0].page_end) == (3, 4)
    assert chunks[0].header == "Trial X — Results — p.3-4"


def test_references_skipped_and_no_duplicate_tail():
    paras = [Para(1, "methods", _words(50)), Para(2, "references", "1. Foo. 2. Bar.")]
    chunks = chunk_paragraphs(paras, title=None)
    assert [c.section for c in chunks] == ["methods"]
    assert len(chunks) == 1


def test_header_unpaginated():
    assert make_header("NCT1", "results", 2, 2, paginated=False) == "NCT1 — Results"


def test_table_chunks_split_and_repeat_header():
    rows = [["Arm", "N", "Events"]] + [[f"Arm {i}", str(i), str(i * 2)] for i in range(80)]
    chunks = table_chunks(rows, "Table 1. Outcomes", 5, title="T", table_index=0, max_words=120)
    assert len(chunks) > 1
    assert all(c.chunk_type == "table" and c.page_start == 5 for c in chunks)
    assert all("| Arm | N | Events |" in c.text for c in chunks)
    assert chunks[0].text.startswith("Table 1. Outcomes")
