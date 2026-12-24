"""Search: case, the yo/ye letter, wrong keyboard layout, page -> row results."""

import pytest
from conftest import load_json

from settings_hub import search

CASES = load_json("search_cases.json")


@pytest.mark.parametrize("case", CASES["find"], ids=lambda c: c["query"])
def test_query_finds_page_first(case):
    results = search.search(case["query"])
    assert results, f"nothing found for {case['query']!r}"
    assert results[0].page_id == case["page"]


@pytest.mark.parametrize("case", CASES["rows"], ids=lambda c: c["query"])
def test_query_finds_row(case):
    results = search.search(case["query"])
    hits = [(r.page_id, r.row_id) for r in results]
    assert (case["page"], case["row"]) in hits
    row = next(r for r in results if r.row_id == case["row"])
    assert row.row_title  # "Page -> row" needs the row's label
    assert row.title


@pytest.mark.parametrize("query", CASES["nothing"])
def test_unknown_or_blank_finds_nothing(query):
    assert search.search(query) == []


@pytest.mark.parametrize("pair", CASES["layout"], ids=lambda p: p["en"])
def test_layout_conversion(pair):
    assert search.to_russian_layout(pair["en"]) == pair["ru"]
    if not set(pair["en"]) & set('~{}:"<>'):  # shifted keys convert one way only
        assert search.to_english_layout(pair["ru"]) == pair["en"]


def test_normalize_treats_yo_as_ye_and_ignores_case():
    yo = CASES["yo"]
    assert search.normalize(yo["with"]) == yo["without"]


def test_layout_guess_ranks_below_exact_match():
    exact = search.search(CASES["find"][0]["query"])[0]
    guessed = search.search("cjy")[0]
    assert exact.page_id == guessed.page_id
    assert guessed.score < exact.score


def test_results_are_unique_and_limited():
    everything = search.search(CASES["broad"])
    assert len(everything) > 3
    assert len(search.search(CASES["broad"], limit=3)) == 3
    keys = [(r.page_id, r.row_id) for r in everything]
    assert len(keys) == len(set(keys))


def test_the_line_under_a_page_title_is_searched_too():
    """«Как дела с резервными копиями…» under Backups: "скопированного" under Clipboard."""
    from settings_hub import search
    index = search.Index()
    assert index.search("скопированного", limit=1)[0].page_id == "clipboard"
    assert any(r.page_id == "datetime" for r in index.search("часовой пояс", limit=5))


LOOSE = [  # what a person types -> a page that must be among the first three
    ("wifi пароль", "network"), ("как включить блютуз", "network"),
    ("звук тише", "sound"), ("ночной режим", "screen-sleep"), ("не спать", "screen-sleep"),
    ("сменить язык", "datetime"), ("обновление системы", "updates"),
    ("анимация закрытия", "animations"), ("горячие клавиши", "binds"), ("hotkey", "binds"),
    ("экономия батареи", "power"), ("яркость экрана", "power"), ("поменять обои", "wallpaper"),
    ("wifi password", "network"), ("как поменять обои?", "wallpaper"),
    ("Мой пароль!", "lockscreen"), ("как сделать темную тему", "themes"),
    ("включить ssh", "security"), ("rfr drk.xbnm ,k.nep", "network"),  # the wrong layout
]


@pytest.mark.parametrize("query, page", LOOSE)
def test_a_phrase_in_plain_words_finds_its_page(query, page):
    assert page in [r.page_id for r in search.search(query, limit=3)]


@pytest.mark.parametrize("query", ["принтер", "как включить", "wifi принтер", "громкость zzzz"])
def test_the_loose_pass_does_not_invent_results(query):
    """Every telling word must be somewhere; words like "how to" alone find nothing."""
    assert search.search(query) == []


def test_the_loose_pass_never_changes_an_exact_answer(monkeypatch):
    queries = [c["query"] for c in CASES["find"] + CASES["rows"]] + ["громкость микрофона"]
    before = [search.search(q) for q in queries]
    assert all(before)
    monkeypatch.setattr(search, "_loose_score", lambda *a: 1 / 0)
    assert [search.search(q) for q in queries] == before


@pytest.mark.parametrize("query,page", [
    ("яркасть", "power"),  # a wrong letter
    ("громкасть", "sound"),
    ("блютус", "network"),
    ("bluetoth", "network"),  # a missing one
    ("клавиатрура", "input"),  # an extra one
    ("клваиатура", "input"),  # two swapped
])
def test_one_slip_in_a_word_is_forgiven(query, page):
    found = search.search(query)
    assert found and found[0].page_id == page, found[:3]


@pytest.mark.parametrize("query", ["принтер", "гитара", "холодильник", "калькулятор",
                                   "музыкант", "переводчик", "громкаст яблоко"])
def test_forgiving_slips_does_not_invent_results(query):
    assert search.search(query) == []


def test_short_words_get_no_slip_and_the_first_letter_must_be_right():
    assert search._one_slip("звук", "звук") and not search._one_slip("звак", "звук")
    assert not search._one_slip("пкран", "экран")
    assert not search._one_slip("грамкасть", "громкость")  # two slips
