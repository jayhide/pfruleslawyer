"""Unit tests for the answer benchmark (`cli.answer_benchmark`): question
selection, grader reply parsing, grading with a fake client, scoring and the
summary/comparison reports. No API calls."""

from types import SimpleNamespace

from cli.answer_benchmark import (
    format_comparison, format_summary, grade_ruling, parse_verdict, regrade_question, score, select_questions,
)

QUESTIONS = [
    {"id": "a", "topic": "combat", "faq_backed": True, "question": "A?", "answer": "Yes."},
    {"id": "b", "topic": "magic", "faq_backed": False, "question": "B?", "answer": "No."},
    {"id": "c", "topic": "combat", "faq_backed": False, "question": "C?", "answer": "Two."},
]


class TestSelectQuestions:
    def test_no_filters_keeps_everything_in_order(self):
        assert [q["id"] for q in select_questions(QUESTIONS)] == ["a", "b", "c"]

    def test_filters_combine(self):
        assert [q["id"] for q in select_questions(QUESTIONS, topics=["combat"], faq=False)] == ["c"]
        assert [q["id"] for q in select_questions(QUESTIONS, ids=["b", "c"], limit=1)] == ["b"]
        assert [q["id"] for q in select_questions(QUESTIONS, faq=True)] == ["a"]


class TestParseVerdict:
    def test_plain_json(self):
        assert parse_verdict('{"verdict": "correct", "reason": "matches"}') == {"verdict": "correct", "reason": "matches"}

    def test_prose_around_json_and_case(self):
        text = 'Thinking it over.\n{"verdict": "Partial", "reason": "missed the haste point"}\nDone.'
        assert parse_verdict(text)["verdict"] == "partial"

    def test_last_verdict_object_wins(self):
        text = '{"verdict": "wrong", "reason": "draft"} ... final: {"verdict": "correct", "reason": "ok"}'
        assert parse_verdict(text)["verdict"] == "correct"

    def test_invalid_json_still_yields_the_verdict(self):
        # an unescaped quote inside the reason breaks json.loads
        text = '{"verdict": "partial", "reason": "The ruling says "probably yes" and hedges."}'
        got = parse_verdict(text)
        assert got["verdict"] == "partial" and got["reason"].startswith('The ruling says "probably yes"')
        # a reply cut off by max_tokens
        cut = '{"verdict":"correct","reason":"The ruling reaches the reference\'s conclusion: greater dispel'
        assert parse_verdict(cut) == {"verdict": "correct",
                                      "reason": "The ruling reaches the reference's conclusion: greater dispel"}

    def test_unusable_reply_is_ungraded(self):
        assert parse_verdict("I cannot decide.")["verdict"] == "ungraded"
        assert parse_verdict('{"verdict": "maybe"}')["verdict"] == "ungraded"


class FakeClient:
    def __init__(self, reply: str):
        self.reply = reply
        self.calls = []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=self.reply)],
            usage=SimpleNamespace(input_tokens=1000, output_tokens=50),
        )


class TestGradeRuling:
    def test_grader_gets_question_reference_and_ruling_and_cost_is_priced(self):
        client = FakeClient('{"verdict": "wrong", "reason": "said yes"}')
        result = grade_ruling("Q?", "No.", "Yes [S1].", client, "claude-haiku-5-5")
        assert result["verdict"] == "wrong" and result["reason"] == "said yes"
        assert result["grade_cost_usd"] is not None and result["grade_cost_usd"] > 0
        sent = client.calls[0]["messages"][0]["content"]
        assert "Q?" in sent and "No." in sent and "Yes [S1]." in sent
        assert client.calls[0]["model"] == "claude-haiku-5-5"

    def test_empty_ruling_is_marked_for_the_grader(self):
        client = FakeClient('{"verdict": "wrong", "reason": "nothing"}')
        grade_ruling("Q?", "No.", "", client, "claude-sonnet-5-5")
        assert "(no ruling produced)" in client.calls[0]["messages"][0]["content"]


    def test_regrade_keeps_the_saved_ruling_and_its_numbers(self):
        client = FakeClient('{"verdict": "correct", "reason": "now matches"}')
        saved = {"ruling": "Yes [S1].", "verdict": "wrong", "reason": "old", "seconds": 12.0, "cost_usd": 0.05,
                 "tool_calls": 2, "cited": ["X"]}
        q = {"id": "a", "topic": "magic", "faq_backed": True, "question": "Q?", "answer": "Yes."}
        got = regrade_question(q, saved, client, "claude-sonnet-5-5")
        assert got["verdict"] == "correct" and got["reason"] == "now matches"
        assert got["seconds"] == 12.0 and got["cost_usd"] == 0.05 and got["tool_calls"] == 2
        assert got["faq_backed"] is True and "Yes [S1]." in client.calls[0]["messages"][0]["content"]

    def test_regrade_without_a_ruling_keeps_the_saved_verdict(self):
        client = FakeClient("unused")
        got = regrade_question({"id": "a", "question": "Q?", "answer": "A"}, {"ruling": "", "verdict": "error", "reason": "boom"}, client, "m")
        assert got["verdict"] == "error" and not client.calls


def rec(id_, verdict, topic="combat", faq=False, **extra):
    return {"id": id_, "verdict": verdict, "topic": topic, "faq_backed": faq, "seconds": 10.0,
            "cost_usd": 0.03, "grade_cost_usd": 0.001, **extra}


class TestReports:
    def test_score_weights_partial_half_and_skips_ungraded(self):
        assert score([rec("a", "correct"), rec("b", "partial"), rec("c", "wrong"), rec("d", "error")]) == 0.5
        assert score([rec("d", "error")]) is None

    def test_summary_splits_by_faq_and_topic(self):
        text = format_summary([rec("a", "correct", faq=True), rec("b", "wrong", topic="magic"), rec("c", "partial")])
        assert "3 question(s): 1 correct, 1 partial, 1 wrong  (score 0.50)" in text
        assert "FAQ-backed:   1 question(s): 1 correct" in text
        assert "rules text:   2 question(s): 1 partial, 1 wrong" in text
        assert "combat:" in text and "magic:" in text
        assert "cost $0.09" in text

    def test_comparison_lists_changed_verdicts_and_scores_common_questions(self):
        previous = {"questions": {"a": rec("a", "wrong"), "b": rec("b", "correct")}}
        text = format_comparison([rec("a", "correct"), rec("b", "correct"), rec("new", "wrong")], previous)
        assert "1 verdict(s) changed" in text
        assert "a" in text and "wrong -> correct" in text
        assert "score 0.50 -> 1.00 on the 2 common question(s)" in text
