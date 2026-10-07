"""Unit tests for passage splitting in the vector store."""

from pfruleslawyer.search.vector_store import split_into_passages


def para(n: int, tag: str = "x") -> str:
    """Build a paragraph of roughly n characters."""
    sentence = f"This is filler sentence {tag}. "
    return (sentence * (n // len(sentence) + 1))[:n].rstrip()


class TestHeadingBoundaries:
    def test_splits_at_headings_and_records_them(self):
        content = "## Grapple {#grapple}\n\nIntro text " + para(300) + "\n\n#### Pin\n\n" + para(300) + "\n\n#### Tie Up\n\n" + para(300)
        passages = split_into_passages(content)
        assert [p["heading"] for p in passages] == ["Grapple", "Pin", "Tie Up"]
        assert passages[1]["text"].startswith("#### Pin")

    def test_short_lead_in_merges_forward_not_backward(self):
        """A heading with a one-line intro belongs with its own body, not the previous heading."""
        content = "#### Necromancy\n\n" + para(400, "n") + "\n\n#### Transmutation\n\nShort intro.\n\n" + para(1200, "t")
        passages = split_into_passages(content)
        necro = [p for p in passages if p["heading"] == "Necromancy"]
        trans = [p for p in passages if p["heading"] == "Transmutation"]
        assert len(necro) == 1 and "Short intro" not in necro[0]["text"]
        assert trans and trans[0]["text"].startswith("#### Transmutation\n\nShort intro.")

    def test_whole_section_small_stays_single(self):
        content = "## Tiny\n\nJust a line."
        passages = split_into_passages(content)
        assert len(passages) == 1 and passages[0]["heading"] == "Tiny"


class TestSizeLimits:
    def test_long_block_splits_at_paragraphs_under_target(self):
        content = "## Big\n\n" + "\n\n".join(para(400, str(i)) for i in range(10))
        passages = split_into_passages(content, target_chars=1000, max_chars=1400)
        assert len(passages) > 1
        assert all(len(p["text"]) <= 1400 for p in passages)
        assert all(p["heading"] == "Big" for p in passages)

    def test_single_overlong_line_is_split(self):
        content = "## Wall\n\n" + para(6000)
        passages = split_into_passages(content, target_chars=1000, max_chars=1400)
        assert len(passages) >= 4
        assert max(len(p["text"]) for p in passages) <= 1400 + 150  # overlap allowance

    def test_no_text_is_lost(self):
        content = "## A\n\n" + para(2500, "a") + "\n\n### B\n\n" + para(90, "b") + "\n\n### C\n\n" + para(700, "c")
        passages = split_into_passages(content)
        joined = "".join(p["text"] for p in passages).replace("\n", "").replace(" ", "")
        for needle in ("filler sentence a", "filler sentence b", "filler sentence c", "###B", "###C"):
            assert needle.replace(" ", "") in joined
