"""Tests for the web server's authentication, limits and usage log.

The app is built with `create_app()` and fakes: an RSA key pair stands in for
Cloudflare's signing keys, `cite_rules` and `get_store` are patched so no
index or API key is needed.
"""

import importlib
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from pfruleslawyer.rag.cite import CiteResult
from pfruleslawyer.rag.rules_lawyer import Conversation
from pfruleslawyer.web.auth import JWT_HEADER, AccessConfig, AccessVerifier
from pfruleslawyer.web.limits import Guardrails, RateLimiter, ServerLimits, conversation_chars
from pfruleslawyer.web.usage import UsageLog, UsageRecord, format_summary

# `pfruleslawyer.web` re-exports the FastAPI object as `app`, which shadows
# the submodule's name on the package; import the module itself.
app_module = importlib.import_module("pfruleslawyer.web.app")

TEAM = "https://friends.cloudflareaccess.com"
AUD = "a" * 64


@pytest.fixture(scope="module")
def keys():
    """An RSA key pair, its JWKS document, and a second key Cloudflare never published."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    jwk["kid"] = "kid-1"
    jwk["alg"] = "RS256"
    jwk["use"] = "sig"
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return {"private": key, "jwks": {"keys": [jwk]}, "other": other}


def make_token(keys, *, aud=AUD, iss=TEAM, email="friend@example.com", exp_in=3600, key=None, kid="kid-1"):
    now = datetime.now(timezone.utc)
    claims = {
        "aud": [aud], "iss": iss, "email": email, "sub": "user-1",
        "iat": int(now.timestamp()), "exp": int((now + timedelta(seconds=exp_in)).timestamp()),
    }
    return jwt.encode(claims, key or keys["private"], algorithm="RS256", headers={"kid": kid})


@pytest.fixture
def verifier(keys):
    calls = {"n": 0}

    def fetch():
        calls["n"] += 1
        return keys["jwks"]

    v = AccessVerifier(AccessConfig(team_domain=TEAM, aud=AUD), fetch_keys=fetch)
    v.fetch_calls = calls
    return v


class FakeStore:
    pass


def fake_cite(question, **kwargs):
    conv = Conversation(messages=[{"role": "user", "content": question},
                                  {"role": "assistant", "content": [{"type": "text", "text": "{}"}]}], sources=[])
    return CiteResult(citations=[], raw="{}", sources=[], conversation=conv, cost_usd=0.05, tool_calls=1,
                      tokens={"input": 1000, "output": 100, "cache_read": 0, "cache_write": 0})


@pytest.fixture
def client_factory(tmp_path, monkeypatch):
    # The repo's .env may configure Cloudflare Access (streaming.py loads it on
    # import); `create_app(verifier=None)` would then build a verifier from it.
    monkeypatch.delenv("PFRULES_ACCESS_TEAM_DOMAIN", raising=False)
    monkeypatch.delenv("PFRULES_ACCESS_AUD", raising=False)
    monkeypatch.setattr(app_module, "get_store", lambda: FakeStore())
    monkeypatch.setattr(app_module, "cite_rules", fake_cite)

    def make(limits=None, verifier=None):
        log = UsageLog(tmp_path / "usage.db")
        app = app_module.create_app(limits=limits or ServerLimits(), verifier=verifier, usage_log=log)
        client = TestClient(app)
        client.usage_log = log
        return client

    return make


# --- authentication ---------------------------------------------------------

class TestAccessVerifier:
    def test_valid_token_yields_claims(self, verifier, keys):
        claims = verifier.verify(make_token(keys))
        assert claims["email"] == "friend@example.com"
        assert verifier.fetch_calls["n"] == 1

    def test_keys_are_cached_across_tokens(self, verifier, keys):
        verifier.verify(make_token(keys))
        verifier.verify(make_token(keys))
        assert verifier.fetch_calls["n"] == 1

    def test_wrong_audience_rejected(self, verifier, keys):
        with pytest.raises(jwt.InvalidAudienceError):
            verifier.verify(make_token(keys, aud="b" * 64))

    def test_wrong_issuer_rejected(self, verifier, keys):
        with pytest.raises(jwt.InvalidIssuerError):
            verifier.verify(make_token(keys, iss="https://someone-else.cloudflareaccess.com"))

    def test_expired_rejected(self, verifier, keys):
        with pytest.raises(jwt.ExpiredSignatureError):
            verifier.verify(make_token(keys, exp_in=-60))

    def test_unknown_key_refetches_once_then_rejects(self, verifier, keys):
        token = make_token(keys, key=keys["other"], kid="kid-unpublished")
        with pytest.raises(jwt.PyJWTError):
            verifier.verify(token)
        assert verifier.fetch_calls["n"] == 1  # the miss triggered the (only) fetch

    def test_forged_signature_with_known_kid_rejected(self, verifier, keys):
        token = make_token(keys, key=keys["other"], kid="kid-1")
        with pytest.raises(jwt.InvalidSignatureError):
            verifier.verify(token)


class TestAuthMiddleware:
    def test_disabled_lets_anonymous_requests_through(self, client_factory):
        client = client_factory()
        r = client.get("/api/me")
        assert r.status_code == 200
        assert r.json() == {"email": None, "auth_enabled": False, "allowed_models": ["sonnet", "opus", "haiku"]}

    def test_missing_token_is_401(self, client_factory, verifier):
        client = client_factory(verifier=verifier)
        assert client.get("/api/health").status_code == 401
        assert client.post("/api/cite", json={"question": "q"}).status_code == 401

    def test_header_token_identifies_user(self, client_factory, verifier, keys):
        client = client_factory(verifier=verifier)
        r = client.get("/api/me", headers={JWT_HEADER: make_token(keys)})
        assert r.status_code == 200
        assert r.json()["email"] == "friend@example.com"
        assert r.json()["auth_enabled"] is True

    def test_cookie_token_accepted(self, client_factory, verifier, keys):
        client = client_factory(verifier=verifier)
        client.cookies.set("CF_Authorization", make_token(keys))
        assert client.get("/api/health").status_code == 200

    def test_bad_token_is_401_with_reload_hint(self, client_factory, verifier, keys):
        client = client_factory(verifier=verifier)
        r = client.get("/api/health", headers={JWT_HEADER: make_token(keys, exp_in=-5)})
        assert r.status_code == 401
        assert "reload" in r.json()["detail"]

    def test_key_fetch_failure_is_503_not_open_door(self, client_factory, keys):
        def broken():
            raise ConnectionError("no network")
        v = AccessVerifier(AccessConfig(team_domain=TEAM, aud=AUD), fetch_keys=broken)
        client = client_factory(verifier=v)
        assert client.get("/api/health", headers={JWT_HEADER: make_token(keys)}).status_code == 503


class TestAccessConfig:
    def test_unset_means_off(self, monkeypatch):
        monkeypatch.delenv("PFRULES_ACCESS_TEAM_DOMAIN", raising=False)
        monkeypatch.delenv("PFRULES_ACCESS_AUD", raising=False)
        assert AccessConfig.from_env() is None

    def test_bare_team_domain_gets_https(self, monkeypatch):
        monkeypatch.setenv("PFRULES_ACCESS_TEAM_DOMAIN", "friends.cloudflareaccess.com")
        monkeypatch.setenv("PFRULES_ACCESS_AUD", AUD)
        cfg = AccessConfig.from_env()
        assert cfg.certs_url == "https://friends.cloudflareaccess.com/cdn-cgi/access/certs"
        assert cfg.issuer == "https://friends.cloudflareaccess.com"


# --- limits -------------------------------------------------------------------

class TestServerLimits:
    def test_defaults_allow_everything(self, monkeypatch):
        for name in ("PFRULES_ALLOWED_MODELS", "PFRULES_RATE_PER_MINUTE", "PFRULES_DAILY_BUDGET_USD"):
            monkeypatch.delenv(name, raising=False)
        limits = ServerLimits.from_env()
        assert limits.allowed_models == ("sonnet", "opus", "haiku")
        assert limits.rate_per_minute == 0 and limits.daily_budget_usd == 0

    def test_env_values_parse(self, monkeypatch):
        monkeypatch.setenv("PFRULES_ALLOWED_MODELS", "sonnet, haiku")
        monkeypatch.setenv("PFRULES_RATE_PER_HOUR", "20")
        monkeypatch.setenv("PFRULES_DAILY_BUDGET_USD", "2.5")
        monkeypatch.setenv("PFRULES_ALLOW_VERBOSE", "0")
        limits = ServerLimits.from_env()
        assert limits.allowed_models == ("sonnet", "haiku")
        assert limits.rate_per_hour == 20
        assert limits.daily_budget_usd == 2.5
        assert limits.allow_verbose is False

    def test_unknown_model_is_a_config_error(self, monkeypatch):
        monkeypatch.setenv("PFRULES_ALLOWED_MODELS", "sonnet,gpt")
        with pytest.raises(ValueError):
            ServerLimits.from_env()


class TestRateLimiter:
    def test_unlimited_when_no_windows(self):
        assert RateLimiter({60: 0}).enabled is False
        assert RateLimiter({60: 0}).check("k") is None

    def test_limit_then_wait_then_free(self):
        rl = RateLimiter({60: 2})
        assert rl.check("a", now=0) is None
        assert rl.check("a", now=1) is None
        wait = rl.check("a", now=2)
        assert wait is not None and 55 <= wait <= 60
        assert rl.check("b", now=2) is None          # other keys unaffected
        assert rl.check("a", now=61) is None          # first hit has aged out

    def test_longer_window_also_enforced(self):
        rl = RateLimiter({60: 10, 3600: 3})
        for t in (0, 100, 200):
            assert rl.check("a", now=t) is None
        assert rl.check("a", now=300) is not None


class TestConversationChars:
    def test_counts_strings_at_any_depth(self):
        messages = [{"role": "user", "content": "abcd"},
                    {"role": "assistant", "content": [{"type": "text", "text": "ef"}, {"type": "tool_use", "input": {"query": "ghi"}}]}]
        # role strings count too: "user" + "assistant" + the four type/role values
        assert conversation_chars(messages) >= 4 + 2 + 3


class TestGuardrailsOnEndpoints:
    def test_disallowed_model_is_400(self, client_factory):
        client = client_factory(limits=ServerLimits(allowed_models=("sonnet", "haiku")))
        r = client.post("/api/cite", json={"question": "q", "model": "opus"})
        assert r.status_code == 400
        assert "opus" in r.json()["detail"]
        assert client.get("/api/me").json()["allowed_models"] == ["sonnet", "haiku"]

    def test_allowed_model_runs_and_is_logged(self, client_factory):
        client = client_factory(limits=ServerLimits(allowed_models=("sonnet", "haiku")))
        r = client.post("/api/cite", json={"question": "Can I cast while grappled?", "model": "haiku"})
        assert r.status_code == 200
        rows = client.usage_log.summary(days=1)
        assert rows == [{
            "user": "(anonymous)", "mode": "cite", "requests": 1, "cost_usd": 0.05,
            "input_tokens": 1000, "output_tokens": 100, "avg_ms": rows[0]["avg_ms"], "errors": 0,
        }]

    def test_logged_under_the_signed_in_user(self, client_factory, verifier, keys):
        client = client_factory(verifier=verifier)
        r = client.post("/api/cite", json={"question": "q"}, headers={JWT_HEADER: make_token(keys)})
        assert r.status_code == 200
        assert client.usage_log.summary(days=1)[0]["user"] == "friend@example.com"

    def test_question_too_long_is_422(self, client_factory):
        client = client_factory()
        assert client.post("/api/cite", json={"question": "x" * 2001}).status_code == 422

    def test_oversized_conversation_is_413(self, client_factory):
        client = client_factory(limits=ServerLimits(max_conversation_chars=100))
        conv = {"messages": [{"role": "user", "content": "y" * 200}], "sources": []}
        r = client.post("/api/cite", json={"question": "q", "conversation": conv})
        assert r.status_code == 413

    def test_too_many_turns_is_413(self, client_factory):
        client = client_factory(limits=ServerLimits(max_conversation_messages=2))
        conv = {"messages": [{"role": "user", "content": "a"}] * 3, "sources": []}
        assert client.post("/api/cite", json={"question": "q", "conversation": conv}).status_code == 413

    def test_rate_limit_is_429_with_retry_after(self, client_factory):
        client = client_factory(limits=ServerLimits(rate_per_minute=2))
        assert client.post("/api/cite", json={"question": "q"}).status_code == 200
        assert client.post("/api/cite", json={"question": "q"}).status_code == 200
        r = client.post("/api/cite", json={"question": "q"})
        assert r.status_code == 429
        assert "Retry-After" in r.headers
        # Lookup has its own, separate limiter
        client.app.state.guardrails.lookup_limiter.check  # exists
        assert client.usage_log.summary(days=1)[0]["requests"] == 2  # refused requests are not logged

    def test_daily_budget_is_429_once_spent(self, client_factory):
        client = client_factory(limits=ServerLimits(daily_budget_usd=0.08))
        assert client.post("/api/cite", json={"question": "q"}).status_code == 200  # $0.05 spent
        assert client.post("/api/cite", json={"question": "q"}).status_code == 200  # $0.10 spent
        r = client.post("/api/cite", json={"question": "q"})
        assert r.status_code == 429
        assert "budget" in r.json()["detail"]

    def test_verbose_flag_ignored_when_disallowed(self, client_factory, monkeypatch):
        seen = {}

        def spy(question, **kwargs):
            seen.update(kwargs)
            return fake_cite(question, **kwargs)

        monkeypatch.setattr(app_module, "cite_rules", spy)
        client = client_factory(limits=ServerLimits(allow_verbose=False))
        client.post("/api/cite", json={"question": "q", "verbose": True})
        assert seen["verbose"] is False

    def test_judge_slots_bounded(self, client_factory):
        client = client_factory(limits=ServerLimits(max_concurrent_judge=2))
        client.post("/api/cite", json={"question": "q"})
        assert client.app.state.judge_slots._value == 2


# --- usage log ------------------------------------------------------------------

class TestUsageLog:
    def test_record_and_spent_today(self, tmp_path):
        log = UsageLog(tmp_path / "u.db")
        assert log.spent_today() == 0
        log.record(UsageRecord(user="a@x", mode="ruling", model="sonnet", cost_usd=0.03,
                               tokens={"input": 10, "output": 5}))
        log.record(UsageRecord(user="b@x", mode="lookup", model=None))
        assert log.spent_today() == pytest.approx(0.03)
        rows = log.summary(days=7)
        assert {(r["user"], r["mode"], r["requests"]) for r in rows} == {("a@x", "ruling", 1), ("b@x", "lookup", 1)}
        text = format_summary(rows, 7)
        assert "a@x" in text and "Total: $0.0300" in text

    def test_errors_counted(self, tmp_path):
        log = UsageLog(tmp_path / "u.db")
        log.record(UsageRecord(user="a@x", mode="cite", model="sonnet", status=500))
        assert log.summary(days=1)[0]["errors"] == 1

    def test_empty_summary_text(self):
        assert "No requests" in format_summary([], 7)


# --- static files and request checks -----------------------------------------

def asgi_request(app, path: str, method: str = "GET", headers: dict | None = None, body: bytes = b""):
    """Call the ASGI app directly with a raw path.

    HTTP clients normalise `..` segments and read `//etc/passwd` as a host, so
    the paths these tests need never reach the server through `TestClient`.
    """
    import asyncio

    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
        "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
        "client": ("127.0.0.1", 1234), "server": ("127.0.0.1", 8000),
    }
    messages = [{"type": "http.request", "body": body, "more_body": False}]
    sent = {"status": None, "body": b""}

    async def receive():
        return messages.pop(0) if messages else {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.start":
            sent["status"] = message["status"]
        elif message["type"] == "http.response.body":
            sent["body"] += message.get("body", b"")

    asyncio.run(app(scope, receive, send))
    return sent["status"], sent["body"]


class TestStaticFiles:
    @pytest.fixture
    def static_client(self, client_factory, tmp_path, monkeypatch):
        static = tmp_path / "static"
        (static / "assets").mkdir(parents=True)
        (static / "index.html").write_text("<!doctype html>app")
        (static / "assets" / "x.js").write_text("js")
        (tmp_path / "secret.env").write_text("KEY=1")
        monkeypatch.setattr(app_module, "STATIC_DIR", static)
        return client_factory()

    def test_spa_routes_and_assets_served(self, static_client):
        assert static_client.get("/").text == "<!doctype html>app"
        assert static_client.get("/some/client/route").text == "<!doctype html>app"
        assert static_client.get("/index.html").text == "<!doctype html>app"
        assert static_client.get("/assets/x.js").text == "js"
        assert static_client.get("/api/nothing").status_code == 404

    def test_absolute_path_does_not_escape_static_dir(self, static_client):
        # `//etc/passwd` is `etc/passwd` under the static dir: not a file, so
        # the SPA fallback answers. The point is that /etc/passwd is not read.
        status, body = asgi_request(static_client.app, "//etc/passwd")
        assert (status, body) == (200, b"<!doctype html>app")

    def test_dot_segments_do_not_escape_static_dir(self, static_client):
        for path in ("/../secret.env", "/../../etc/passwd", "/assets/../../secret.env"):
            status, body = asgi_request(static_client.app, path)
            assert status == 404, path
            assert b"KEY=1" not in body and b"root:" not in body


class TestRequestChecks:
    def test_body_over_cap_is_413_before_parsing(self, client_factory):
        client = client_factory(limits=ServerLimits(max_body_bytes=100))
        r = client.post("/api/cite", json={"question": "x" * 200})
        assert r.status_code == 413
        assert client.post("/api/cite", json={"question": "q"}).status_code == 200

    def test_body_must_be_json(self, client_factory):
        client = client_factory()
        body = b'{"question": "q"}'
        assert client.post("/api/cite", content=body).status_code == 415
        assert client.post("/api/cite", content=body, headers={"Content-Type": "text/plain"}).status_code == 415
        assert client.post("/api/cite", content=body,
                           headers={"Content-Type": "application/json; charset=utf-8"}).status_code == 200

    def test_cross_site_is_403(self, client_factory):
        client = client_factory()
        assert client.post("/api/cite", json={"question": "q"}, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
        assert client.post("/api/cite", json={"question": "q"}, headers={"Sec-Fetch-Site": "same-origin"}).status_code == 200

    def test_chunked_body_without_length_is_411(self, client_factory):
        client = client_factory()
        status, _ = asgi_request(client.app, "/api/cite", "POST",
                                 {"content-type": "application/json", "transfer-encoding": "chunked"},
                                 b'{"question": "q"}')
        assert status == 411

    def test_reads_are_not_checked(self, client_factory):
        client = client_factory()
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/me").status_code == 200

    def test_authentication_is_checked_first(self, client_factory, verifier):
        client = client_factory(verifier=verifier)
        assert client.post("/api/cite", content=b"{}").status_code == 401

    def test_body_cap_from_env(self, monkeypatch):
        monkeypatch.setenv("PFRULES_MAX_BODY_BYTES", "4096")
        assert ServerLimits.from_env().max_body_bytes == 4096
        monkeypatch.delenv("PFRULES_MAX_BODY_BYTES")
        assert ServerLimits.from_env().max_body_bytes == 2_000_000


class TestBuildEndpoint:
    @pytest.fixture
    def build_client(self, client_factory, monkeypatch):
        from pfruleslawyer.rag.builder import BuildAnswer

        calls = {}

        def fake_build(question, **kwargs):
            calls.update(kwargs, question=question)
            conv = Conversation(messages=[{"role": "user", "content": question},
                                          {"role": "assistant", "content": [{"type": "text", "text": "s"}]}],
                                sources=[])
            return BuildAnswer(text="**Expert Sniper** [S1]", sources=[], citations=[], conversation=conv,
                               builds=[{"name": "Sniper", "class": "slayer", "levels": []}], cost_usd=0.2,
                               tool_calls=9, tokens={"input": 50, "output": 4000, "cache_read": 9000, "cache_write": 3000})

        monkeypatch.setattr(app_module, "build_character", fake_build)
        monkeypatch.setattr(app_module, "get_options", lambda: "index")
        monkeypatch.setattr(app_module, "check_build_legality",
                            lambda b, index: {"name": b["name"], "problems": ["level 1: x needs y first"]})
        client = client_factory(limits=ServerLimits(allowed_models=("sonnet",)))
        client.calls = calls
        return client

    def test_build_returns_survey_builds_and_legality(self, build_client):
        r = build_client.post("/api/build", json={"question": "a sniper", "level": 8})
        assert r.status_code == 200
        data = r.json()
        assert data["survey"] == "**Expert Sniper** [S1]"
        assert data["builds"][0]["name"] == "Sniper"
        assert data["legality"] == [{"name": "Sniper", "problems": ["level 1: x needs y first"]}]
        assert data["conversation"]["messages"][0]["content"] == "a sniper"
        assert build_client.calls["level"] == 8 and build_client.calls["options"] == "index"
        assert build_client.usage_log.summary(days=1)[0]["mode"] == "build"

    def test_build_has_its_own_conversation_cap(self, build_client):
        limits = build_client.app.state.guardrails.limits
        limits.max_conversation_chars, limits.max_build_conversation_chars = 100, 300

        def status(path, chars):
            conv = {"messages": [{"role": "user", "content": "y" * chars}], "sources": []}
            return build_client.post(path, json={"question": "q", "conversation": conv}).status_code

        assert status("/api/build", 200) == 200
        assert status("/api/build", 400) == 413
        assert status("/api/cite", 200) == 413

    def test_build_goes_through_the_judge_guardrails(self, build_client):
        assert build_client.post("/api/build", json={"question": "q", "model": "opus"}).status_code == 400
        assert build_client.post("/api/build", json={"question": "q", "level": 25}).status_code == 422
