from app.agent.citations import (
    best_quote,
    is_refusal,
    marker_ids,
    sanitize_markers,
    split_claims,
    strip_markers,
)


def test_marker_ids_in_order_and_multi_forms():
    t = "A [c:12]. B [c:7, c:12][c: 9,10]. C [c:7]."
    assert marker_ids(t) == [12, 7, 9, 10]
    assert marker_ids("no markers [c:] [cite 5] [c:x]") == []


def test_sanitize_drops_ids_that_were_never_retrieved():
    text, invalid = sanitize_markers("Fact one [c:1][c:99]. Fact two [c:99]. Fact three [c:2, c:1].", {1, 2})
    assert text == "Fact one [c:1]. Fact two . Fact three [c:2][c:1]."
    assert invalid == [99]


def test_strip_markers_and_refusal():
    assert strip_markers("Rate was 5% [c:3][c:4] overall.") == "Rate was 5% overall."
    assert is_refusal("Not found in the project's sources. I searched for X.")
    assert not is_refusal("The trial found it in the sources.")


def test_split_claims_cited_and_uncited():
    md = (
        "## Findings\n"
        "The primary outcome occurred in 10% versus 20% of participants [c:5]. "
        "Nausea was the most common adverse event [c:6][c:7].\n"
        "- Mortality at 28 days was similar between groups [c:8]\n"
        "This sentence has no citation but states a fact about the trial design.\n"
        "Summary:\n"
        "| a | b |\n"
    )
    cited, uncited = split_claims(md)
    assert [c.chunk_ids for c in cited] == [[5], [6, 7], [8]]
    assert cited[0].text.startswith("The primary outcome occurred in 10% versus 20%")
    assert "[c:" not in cited[2].text and not cited[2].text.startswith("-")
    assert uncited == 1


def test_marker_after_period_belongs_to_the_previous_sentence():
    cited, uncited = split_claims("Dose was 5 mg daily in all arms. [c:3] Other sentences follow here without any marker at all.")
    assert [c.chunk_ids for c in cited] == [[3]] and cited[0].text.startswith("Dose was 5 mg")
    assert uncited == 1


def test_decimals_do_not_split_sentences():
    cited, _ = split_claims("The ED95 was 7.72 IU/h (95% CI 5.80-12.67) in the cohort [c:1].")
    assert len(cited) == 1


def test_best_quote_prefers_the_overlapping_sentence_and_truncates():
    text = "Participants were recruited in two centres. The ED95 of oxytocin was 7.72 IU/h. Funding came from a grant."
    assert best_quote(text, "What was the ED95 of oxytocin?") == "The ED95 of oxytocin was 7.72 IU/h."
    assert best_quote("x " * 400, None, max_chars=50).endswith("...")


def test_fullwidth_bracket_markers_are_accepted_and_normalised():
    t = "ED95 was 7.72 IU/h\u3010c:13\u3011 and dose 5 mg\u3010c:4, c:9\u3011."
    assert marker_ids(t) == [13, 4, 9]
    clean, invalid = sanitize_markers(t, {13, 4})
    assert clean == "ED95 was 7.72 IU/h[c:13] and dose 5 mg[c:4]." and invalid == [9]
    assert [c.chunk_ids for c in split_claims(t)[0]] == [[13, 4, 9]]


def test_markers_tolerate_spaces_inside_brackets():
    from app.agent.citations import marker_ids

    assert marker_ids("a [ c:176 ] b [c:187] c [ c: 5, c:6 ]") == [176, 187, 5, 6]
