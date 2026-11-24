"""Section (heading) detection for scientific papers.

Headings are recognised by *text* (a known vocabulary, optionally numbered or upper-cased) and
the parser decides whether a line looks like a heading from layout (short, standalone or bold lead).
`SectionTracker` turns a stream of heading labels into the current canonical section."""

from __future__ import annotations

import re

SECTION_TITLES = {
    "front": "Front matter",
    "abstract": "Abstract",
    "introduction": "Introduction",
    "methods": "Methods",
    "results": "Results",
    "discussion": "Discussion",
    "conclusion": "Conclusion",
    "back_matter": "Back matter",
    "references": "References",
}

# Registry / external text sections use free-form names and bypass this module.

_MAIN = {
    "introduction": "introduction",
    "background": "introduction",
    "background and objectives": "introduction",
    "background and aims": "introduction",
    "methods": "methods",
    "method": "methods",
    "materials and methods": "methods",
    "methods and materials": "methods",
    "patients and methods": "methods",
    "participants and methods": "methods",
    "subjects and methods": "methods",
    "design and methods": "methods",
    "methodology": "methods",
    "study design": "methods",
    "study design and participants": "methods",
    "trial design": "methods",
    "experimental procedures": "methods",
    "results": "results",
    "findings": "results",
    "results and discussion": "results",
    "discussion": "discussion",
    "comment": "discussion",
    "conclusion": "conclusion",
    "conclusions": "conclusion",
    "conclusions and relevance": "conclusion",
    "interpretation": "conclusion",
    "summary and conclusions": "conclusion",
    "references": "references",
    "bibliography": "references",
    "literature cited": "references",
    "acknowledgements": "back_matter",
    "acknowledgments": "back_matter",
    "acknowledgement": "back_matter",
    "funding": "back_matter",
    "funding source": "back_matter",
    "sources of funding": "back_matter",
    "conflict of interest": "back_matter",
    "conflicts of interest": "back_matter",
    "competing interests": "back_matter",
    "declaration of interests": "back_matter",
    "declarations": "back_matter",
    "author contributions": "back_matter",
    "authors contributions": "back_matter",
    "data availability": "back_matter",
    "data sharing statement": "back_matter",
    "ethics approval and consent to participate": "back_matter",
    "availability of data and materials": "back_matter",
    "abbreviations": "back_matter",
    "supplementary material": "back_matter",
    "supplementary information": "back_matter",
    "disclosures": "back_matter",
}

_ABSTRACT_KEYS = {"abstract", "summary", "structured abstract"}

# Sub-labels of structured abstracts; they stay "abstract" while inside one.
_ABSTRACT_SUB = {
    "background", "importance", "objective", "objectives", "aim", "aims", "purpose", "context",
    "design", "setting", "participants", "patients", "interventions", "intervention",
    "main outcome measures", "main outcomes and measures", "outcome measures", "measurements",
    "methods", "design setting and participants", "design, setting, and participants",
    "results", "findings", "conclusion", "conclusions", "interpretation", "trial registration",
    "conclusions and relevance", "exposures", "background and objectives", "background and aims",
    "funding", "registration",
}
_ABSTRACT_START = {"background", "importance", "objective", "objectives", "purpose", "aims", "aim", "context"}

_NUM_PREFIX = re.compile(r"^\s*(?:\d+(?:\.\d+)*\.?|[IVX]{1,4}\.)\s+")


def normalize_heading(text: str) -> str:
    t = _NUM_PREFIX.sub("", text.strip())
    t = t.rstrip(" :.—-").lower()
    t = re.sub(r"\s+", " ", t)
    return t


def is_heading_label(text: str) -> bool:
    key = normalize_heading(text)
    return len(text) <= 70 and (
        key in _MAIN or key in _ABSTRACT_KEYS or key in _ABSTRACT_SUB or key in {"keywords", "key words"}
    )


def _abstract_rank(key: str) -> int:
    """Position of a label within a structured abstract (background < methods < results < conclusions)."""
    if key in {"methods", "design", "setting", "participants", "patients", "interventions", "intervention",
               "main outcome measures", "main outcomes and measures", "outcome measures", "measurements",
               "design setting and participants", "design, setting, and participants", "exposures"}:
        return 1
    if key in {"results", "findings"}:
        return 2
    if key in {"conclusion", "conclusions", "interpretation", "conclusions and relevance"}:
        return 3
    if key in {"trial registration", "registration", "funding"}:
        return 4
    return 0  # background, objective, aims, importance, context ...


class SectionTracker:
    def __init__(self) -> None:
        self.section = "front"
        self.in_abstract = False
        self._abstract_rank = -1
        self._abstract_done = False

    def heading(self, label: str, page: int = 1) -> str | None:
        """Feed a candidate heading. Returns the new section if it is a heading, else None."""
        key = normalize_heading(label)
        if key in _ABSTRACT_KEYS:
            self.in_abstract, self._abstract_done, self.section, self._abstract_rank = True, False, "abstract", -1
            return self.section
        if key in {"keywords", "key words"}:
            self.in_abstract, self._abstract_done = False, True
            self.section = "front"
            return self.section
        if key in _ABSTRACT_SUB:
            if not self.in_abstract and not self._abstract_done and self.section == "front" and page == 1 and key in _ABSTRACT_START:
                self.in_abstract, self._abstract_rank = True, -1
            if self.in_abstract:
                rank = _abstract_rank(key)
                if rank > self._abstract_rank or (rank == 0 and self._abstract_rank == -1):
                    self._abstract_rank = rank
                    self.section = "abstract"
                    return self.section
                self.in_abstract, self._abstract_done = False, True  # order went backwards: the body has started
        mapped = _MAIN.get(key)
        if mapped is None:
            return None
        if self.section == "references" and mapped != "references":
            return None  # nothing after the bibliography is a new body section
        if self.in_abstract:
            self._abstract_done = True
        self.in_abstract = False
        self.section = mapped
        return self.section


def canonical_section(title: str) -> str | None:
    """Map a heading title (e.g. from JATS XML) to a canonical section, or None if unknown."""
    key = normalize_heading(title)
    if key in _ABSTRACT_KEYS:
        return "abstract"
    return _MAIN.get(key)
