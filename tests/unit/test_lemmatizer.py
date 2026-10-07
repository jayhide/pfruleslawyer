"""Unit tests for the lemmatizer.

These load the spaCy model, so they take a second or two, but need no index.
"""

import pytest

from pfruleslawyer.search.lemmatizer import Lemmatizer


@pytest.fixture(scope="module")
def lem():
    return Lemmatizer()


class TestMarkdownEscapes:
    """Escaped markdown in titles must not swallow words."""

    def test_escaped_asterisk_keeps_last_word(self, lem):
        assert lem.lemmatize("Focusing Attack\\*") == ["focus", "attack"]

    def test_escaped_asterisk_single_word_title(self, lem):
        assert lem.lemmatize("Flight\\*") == ["flight"]

    def test_lemmatize_word_strips_escapes(self, lem):
        assert lem.lemmatize_word("Healing\\*") == lem.lemmatize_word("Healing")


class TestKnownWordsUseSpacyLemma:
    """Known English words keep spaCy's lemma instead of a Porter stem."""

    @pytest.mark.parametrize("a,b", [
        ("divine", "divination"),
        ("wit", "witness"),
        ("restoration", "restorer"),
        ("confusion", "confused"),
    ])
    def test_distinct_words_stay_distinct(self, lem, a, b):
        assert lem.lemmatize_word(a) != lem.lemmatize_word(b)

    @pytest.mark.parametrize("word,expected", [
        ("grappled", "grapple"),
        ("grappling", "grapple"),
        ("components", "component"),
        ("focusing", "focus"),
        ("blinded", "blind"),
        ("abilities", "ability"),
    ])
    def test_inflections_collapse(self, lem, word, expected):
        assert lem.lemmatize_word(word) == expected


class TestUnknownWordsFallBackToStemmer:
    """Domain terms spaCy does not know are stemmed consistently."""

    @pytest.mark.parametrize("a,b", [
        ("polymorph", "polymorphed"),
        ("polymorph", "polymorphing"),
        ("spellcaster", "spellcasting"),
        ("cantrip", "cantrips"),
        ("bloodrager", "bloodragers"),
    ])
    def test_variants_share_a_key(self, lem, a, b):
        assert lem.lemmatize_word(a) == lem.lemmatize_word(b)


class TestQueryVsTitleAgreement:
    """Query phrasing and index phrasing must normalize identically."""

    def test_sentence_matches_title(self, lem):
        title = " ".join(lem.lemmatize("Grappled"))
        query = lem.lemmatize("what happens when I am grappled by a monster")
        assert title in query

    def test_divine_query_does_not_hit_divination(self, lem):
        query = lem.lemmatize("divine focus component spell components")
        assert "divination" not in query
        assert lem.lemmatize_word("divination") not in query
