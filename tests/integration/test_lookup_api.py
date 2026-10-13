"""Integration tests for lookup mode against the real index.

Run with: poetry run pytest tests/integration/test_lookup_api.py -v
"""

import os

import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient

load_dotenv()

from pfruleslawyer.rag.lookup import lookup_rules
from pfruleslawyer.search import RulesVectorStore


@pytest.fixture(scope="module")
def store():
    s = RulesVectorStore()
    s.warmup()
    return s


class TestLookupRules:
    def test_long_section_gets_a_sub_heading_snippet(self, store):
        records = lookup_rules("Can I take a 5-foot step while grappled?", n_results=5, store=store)
        titles = [r["title"] for r in records]
        assert "Grapple" in titles
        grapple = next(r for r in records if r["title"] == "Grapple")
        # Grapple is ~11k chars; the snippet must be a passage, not the head
        assert grapple["snippet"]["whole_section"] is False
        assert grapple["snippet"]["heading"] is not None
        assert 0 < len(grapple["snippet"]["text"]) <= 700
        assert grapple["snippet"]["highlights"]

    def test_title_only_spell_gets_a_snippet(self, store):
        records = lookup_rules("Does Freedom of Movement let me ignore difficult terrain?", n_results=5, store=store)
        spell = next(r for r in records if r["title"] == "Freedom of Movement" and r["category"] == "Spells")
        assert spell["snippet"]["text"]
        assert "freedom-of-movement" in spell["url"]

    def test_short_section_is_shown_whole(self, store):
        records = lookup_rules("Can I take a 5-foot step while grappled?", n_results=5, store=store)
        step = next(r for r in records if r["title"] == "5-foot Step")
        assert step["snippet"]["whole_section"] is True
        assert not step["snippet"]["text"].startswith("5-foot Step")


class TestLookupEndpoint:
    def test_lookup_returns_ranked_sections_with_snippets(self):
        from pfruleslawyer.web.app import app

        with TestClient(app) as client:
            response = client.post("/api/lookup", json={"question": "What is the DC to cast defensively?", "n_results": 4})
        assert response.status_code == 200
        body = response.json()
        assert body["question"] == "What is the DC to cast defensively?"
        assert 1 <= len(body["results"]) <= 4
        first = body["results"][0]
        assert first["n"] == 1 and first["primary"] is True
        assert set(first["snippet"]) >= {"text", "heading", "whole_section", "truncated_start", "truncated_end", "highlights"}
        assert first["url"].startswith("http")
        assert body["search_ms"] >= 0


@pytest.mark.skipif(not os.environ.get("ANTHROPIC_API_KEY"), reason="needs ANTHROPIC_API_KEY for the Haiku call")
class TestExtractiveEndpoint:
    def test_extractive_lookup_returns_verified_quotes(self):
        from pfruleslawyer.web.app import app

        with TestClient(app) as client:
            response = client.post(
                "/api/lookup",
                json={"question": "What is the DC to cast defensively?", "n_results": 4, "extractive": True},
            )
        assert response.status_code == 200
        results = response.json()["results"]
        quoted = [r for r in results if r["snippet"]["extracted"]]
        assert quoted, "expected at least one quoted primary result"
        cast = next(r for r in results if r["title"].startswith("Standard Actions: Cast a Spell"))
        assert cast["snippet"]["extracted"] is True
        assert "DC 15" in cast["snippet"]["text"]
        for r in results:
            if not r["primary"]:
                assert r["snippet"]["extracted"] is False
