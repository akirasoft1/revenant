"""Star Citizen answer rules (2026-12-06 Wikelo incident, 2026-12-10 fix).

The agent searched 4-23 times per turn yet: answered "what should I get"
questions without the per-item research the guide rule requires (the rule
only fired on "guide / full list / route / plan"); said loot-only items were
sold in shops without calling sc_find_item; dropped the tier locks and limits
its sources attached; reversed itself without new evidence when challenged;
and answered "revalidate everything" with a "validation" that cited sites it
never retrieved. These rules close each gap. They live in the SC notes (both
search variants, sc tools up or down) and name only tools that are attached."""
import pytest

from src.agent import (
    SC_TOOLS_PREAMBLE,
    SC_TOOLS_UNAVAILABLE_NOTE,
    _sc_answer_rules,
    sc_tools_preamble,
    sc_tools_unavailable_note,
)

ALL_NOTES = [
    sc_tools_preamble(web_search=True),
    sc_tools_preamble(web_search=False),
    sc_tools_unavailable_note(web_search=True),
    sc_tools_unavailable_note(web_search=False),
]


def test_guide_rule_now_covers_recommendation_questions():
    for ws in (True, False):
        p = sc_tools_preamble(web_search=ws).lower()
        guide = p.split("when someone asks for a guide", 1)[1][:400]
        assert "recommendation" in guide
        assert "what to get" in guide and "cheapest" in guide


@pytest.mark.parametrize("note", ALL_NOTES)
def test_every_note_requires_specifics_to_come_from_results(note):
    n = note.lower()
    assert "every specific" in n
    assert "couldn't confirm" in n


@pytest.mark.parametrize("note", ALL_NOTES)
def test_every_note_keeps_conditions_and_checks_constraints(note):
    n = note.lower()
    assert "tier" in n and "once per player" in n
    assert "ruled out" in n
    assert "sources disagree" in n


@pytest.mark.parametrize("note", ALL_NOTES)
def test_every_note_forbids_unretrieved_citations_and_unchecked_reversals(note):
    n = note.lower()
    assert "never cite a site" in n
    assert "without new evidence" in n


def test_buyable_check_names_sc_find_item_only_when_tools_attached():
    for ws in (True, False):
        assert "no shop listing" in sc_tools_preamble(web_search=ws).lower()
        assert "sc_find_item" in _sc_answer_rules(web_search=ws, tools_attached=True)
        assert "sc_find_item" not in _sc_answer_rules(web_search=ws, tools_attached=False)


def test_challenge_rule_names_the_search_tool_only_when_attached():
    assert "google_search" in _sc_answer_rules(web_search=True, tools_attached=True)
    assert "google_search" not in _sc_answer_rules(web_search=False, tools_attached=True)


def test_research_budget_present_with_search():
    r = _sc_answer_rules(web_search=True, tools_attached=True).lower()
    assert "about 10 searches" in r
    assert "near-identical" in r


def test_static_variants_carry_the_rules():
    for note in (SC_TOOLS_PREAMBLE, SC_TOOLS_UNAVAILABLE_NOTE):
        assert "every specific" in note.lower()
