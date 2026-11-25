import pymupdf
import pytest

from app.services.page_render import PageOutOfRange, render_page


def _pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Adults were randomised 1:1 to drug X or placebo.", fontsize=11)
    return doc.tobytes()


def test_render_with_and_without_highlight():
    plain = render_page(_pdf(), 1, 500)
    assert plain.png[:4] == b"\x89PNG" and plain.highlights == 0
    hit = render_page(_pdf(), 1, 500, "Adults were randomised 1:1 to drug X or placebo. And more words that are not on the page")
    assert hit.highlights >= 1 and hit.png != plain.png
    miss = render_page(_pdf(), 1, 500, "text that does not appear anywhere on this page at all")
    assert miss.highlights == 0


def test_page_out_of_range():
    with pytest.raises(PageOutOfRange):
        render_page(_pdf(), 2)


def test_pdf_cache_evicts_least_recently_used_within_budget():
    import uuid

    from app.services.page_render import PdfCache

    c = PdfCache(max_bytes=10)
    a, b, d = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    c.put(a, b"1234")
    c.put(b, b"5678")
    assert c.get(a) == b"1234"  # a is now most recent
    c.put(d, b"abcd")  # 12 bytes > 10: evicts b
    assert c.get(b) is None and c.get(a) == b"1234" and c.get(d) == b"abcd"
    c.put(uuid.uuid4(), b"x" * 11)  # larger than the whole budget: not cached
    assert c.get(a) == b"1234"
    c.discard(a)
    assert c.get(a) is None
