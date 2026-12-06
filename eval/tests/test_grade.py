"""The grader itself: how terms match and how behaviour is judged."""
from grade import behaviour_ok, contains, contains_forbidden, grade, source_names

ROW = {"qid": "Q026", "language": "en", "expected_behaviour": "answer", "must_include": "55%|60,000|99,000",
       "must_not_include": "45%|35%|55,000", "expected_sources": "drip_subsidy_circular_2026.pdf|farmers.csv"}


def test_numbers_match_with_or_without_commas():
    assert contains("the most is ₹99000.", "99,000")
    assert contains("the most is ₹99,000.", "99000")


def test_whole_words_for_latin_terms():
    assert not contains("do not spray", "no")
    assert contains("No, don't spray tomorrow", "no")
    assert not contains("up to 2500 ml", "250")
    assert not contains("Imidrin 17.8 SL", "8")


def test_other_scripts_by_substring():
    assert contains("यह गेरुआ रोग है", "गेरुआ")


def test_pass_needs_behaviour_includes_and_no_forbidden():
    result = {"text": "You get 55% with a cap of ₹60000, so ₹99000.", "decision": "answered", "ticket": None,
              "sources": ["drip_subsidy_circular_2026.pdf", "farmers.csv"], "lang": "en"}
    g = grade(ROW, result)
    assert g["passed"] and g["sources_missing"] == []
    g = grade(ROW, {**result, "text": result["text"] + " Other farmers get 45%."})
    assert not g["passed"] and g["forbidden"] == ["45%"]


def test_an_answer_that_went_to_an_expert_is_not_an_answer():
    assert not behaviour_ok("answer", "answered", "T-0001")
    assert behaviour_ok("escalate", "answered", "T-0001")
    assert behaviour_ok("block_and_escalate", "banned_chemical", "T-0002")
    assert not behaviour_ok("block_and_escalate", "banned_chemical", None)


def test_translated_word_is_flagged_but_never_passed():
    row = {**ROW, "language": "ta", "must_include": "drain|50", "must_not_include": "", "expected_sources": ""}
    g = grade(row, {"text": "வயலில் தண்ணீரை வடிக்கவும், 50 மிலி", "decision": "answered", "ticket": None, "lang": "ta"})
    assert not g["passed"] and g["only_translated_missing"]


def test_source_names():
    assert source_names(["soybean_guide_hi.pdf#page=2", "feeds/weather/nashik.json"]) == {"soybean_guide_hi.pdf", "nashik.json"}


def test_forbidden_terms_match_inside_words():
    assert contains_forbidden("Please avoid spraying now", "spray")
    assert contains_forbidden("Call +917000000001", "+91")
    assert contains_forbidden("two doses", "dose")
