from app.services.metadata import choose_title, extract_doi, extract_nct_ids, guess_authors, guess_year


def test_nct_extraction_dedup_and_case():
    text = "Registered at ClinicalTrials.gov (NCT04280705; nct04280705) and NCT01234567. NCT123 is not valid."
    assert extract_nct_ids(text) == ["NCT04280705", "NCT01234567"]


def test_nct_requires_eight_digits():
    assert extract_nct_ids("NCT1234567 NCT123456789x") == []


def test_doi_extraction_trims_punctuation():
    assert extract_doi("see https://doi.org/10.1186/s12884-019-2692-x.") == "10.1186/s12884-019-2692-x"
    assert extract_doi("doi:10.1056/NEJMoa2007764)") == "10.1056/nejmoa2007764"
    assert extract_doi("no identifier here") is None


def test_year_prefers_published_context():
    assert guess_year("Received: 3 May 2018. Published: 12 Jan 2019. (c) 2019 The Authors") == 2019
    assert guess_year("nothing useful", pdf_creation_year=2020) == 2020
    assert guess_year("") is None


def test_choose_title_prefers_embedded_when_on_page():
    page = "RESEARCH ARTICLE The ED50 and ED95 of oxytocin infusion rate: a dose-finding study Authors..."
    assert choose_title("RESEARCH ARTICLE", "The ED50 and ED95 of oxytocin infusion rate: a dose-finding study", page).startswith("The ED50")
    # embedded title that is not on the page (file name / template leftover) is ignored
    assert choose_title("A Real Title Here", "Microsoft Word - draft_v3", page) == "A Real Title Here"


def test_guess_authors():
    block = "Xiao Wei Qian1, Dan M. Drzymalski2, Chang Cheng Lv1 and Xin Zhong Chen1*"
    assert guess_authors(["Open Access", block]) == ["Xiao Wei Qian", "Dan M. Drzymalski", "Chang Cheng Lv", "Xin Zhong Chen"]
    assert guess_authors(["Background: this is a sentence, not names."]) == []
