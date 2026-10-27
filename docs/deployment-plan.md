# Deployment plan: sharing the rules lawyer with friends

Written 2026-10-24. Goal: expose the web UI (ruling and cite modes; lookup left the UI on 2026-10-24) to a
small, fixed set of friends and nobody else, without exposing the Anthropic API
key or letting anyone outside that group spend money on it. Run it on the home
WSL2 machine first; move to a rented box if the friends end up wanting it 24/7.

Overuse by the friends themselves is considered unlikely. The spending
guardrails below are still included because they are cheap and protect against
a leaked session, a compromised laptop or a frontend bug looping on requests.

## Status (2026-10-24)

Layers 3 to 6 are implemented: `web/auth.py` (Access JWT middleware),
`web/limits.py` (model allowlist, size caps, rate limits, daily budget,
judge semaphore), `web/usage.py` and `pfrules-server --usage`, the frontend's
`apiFetch` session handling and server-driven model list, with tests in
`tests/unit/test_web_guardrails.py`. `deploy/` holds the systemd unit, an
example `.env` and the step-by-step checklist for layers 1, 2, 7 and 8, which
are done outside the repo (Console, Cloudflare, WSL2 or VPS).

## Where the server stood before this work

- `pfrules-server` binds `127.0.0.1:8000` and serves the built frontend plus
  `/api/ask`, `/api/ask/sync`, `/api/lookup`, `/api/cite`, `/api/health`,
  `/api/stats`.
- No authentication, no rate limiting, no request accounting.
- The client chooses the model (`sonnet`, `opus`, `haiku`), `n_results` up to
  20, `use_tools`, `verbose`, and sends the whole follow-up conversation back,
  which the server replays as input tokens.
- `ANTHROPIC_API_KEY` and `TYPESAFE_API_KEY` come from `.env`, which is
  gitignored. The key never reaches the browser.
  `pfrules-server` uses `PFRULES_SERVER_ANTHROPIC_API_KEY` in place of
  `ANTHROPIC_API_KEY` when set (added 2026-10-27), so friends' queries and
  local testing bill to separate keys.
- One process holds the vector store, embedding model and cross-encoder;
  `--workers 1` is the right setting.

## Architecture

```
friend's browser
   │  HTTPS, must pass Cloudflare Access (email allowlist, one-time PIN login)
   ▼
Cloudflare edge  ──── Cloudflare Tunnel (outbound-only from the server) ────┐
                                                                            ▼
                                             cloudflared  →  uvicorn on 127.0.0.1:8000
                                                             │ verifies the Access JWT
                                                             │ pins model, caps sizes, rate limits
                                                             ▼
                                                      Anthropic API (dedicated workspace key)
```

Why this shape:

- **No open ports, home IP never published.** `cloudflared` makes outbound
  connections only. Moving to a VPS later means running the same `cloudflared`
  there and deleting it here; nothing changes for the friends.
- **Friends install nothing.** Cloudflare Access is free for up to 50 users.
  Login is a one-time PIN sent to an allowlisted email, or Google if preferred.
- **The server trusts nobody by default.** The app verifies the Access token
  itself, so a misconfigured tunnel or a device on the LAN still gets a 401.

Alternatives considered: Tailscale sharing (zero code, very secure, but every
friend installs a client and accepts a share; good fallback for two or three
technical friends), an open port with basic auth (exposes the home IP, no
per-user identity), hosted PaaS (2-3 GB RAM for the index and models, still
needs auth in front, more cost for no gain).

Requirements: a domain on Cloudflare (about $10/year) and a Cloudflare account
with Zero Trust enabled on the free plan.

## Layers

### 1. Key hygiene (Anthropic Console)

- Create a separate workspace for this app and a new API key inside it.
- Set a hard monthly spend limit on the workspace and email alerts at 50% and
  80%. A $25-40 cap is a sensible start; a Sonnet ruling or cite run costs a few
  cents, so ten friends asking a dozen questions a week is roughly $10-30/month.
- Put only that key in the server's `.env`. Rotate it in the Console if exposure
  is ever suspected, then restart the service.
- If the `jev` reranker provider offers a spend cap, set one there too.

### 2. Network (Cloudflare)

- Keep uvicorn on `127.0.0.1:8000`.
- Install `cloudflared`, create a named tunnel, route `pfrules.<domain>` to
  `http://127.0.0.1:8000`.
- In Zero Trust, create an Access application for that hostname with one policy:
  Allow when email is in the friends list. Login method: One-time PIN. Session
  duration 2-4 weeks so re-login is rare.
- No bypass rules. `/api/health` and `/api/stats` sit behind Access as well.
- Note the application's AUD tag and the team domain
  (`https://<team>.cloudflareaccess.com`); the middleware below needs both.

### 3. Authentication inside the app

Cloudflare sends the user's signed JWT in the `Cf-Access-Jwt-Assertion` header
and the email in `Cf-Access-Authenticated-User-Email`.

- Add a FastAPI middleware (`src/pfruleslawyer/web/auth.py`) that verifies the
  JWT with the JWKS at `<team domain>/cdn-cgi/access/certs` (RS256), checks the
  `aud` claim against the application's AUD tag, and rejects with 401 otherwise.
  Cache the JWKS and refresh on a key-id miss.
- Configure with env vars: `PFRULES_ACCESS_TEAM_DOMAIN`, `PFRULES_ACCESS_AUD`.
  When both are unset the middleware is off, so local development and the test
  suite keep working unchanged. Log a loud warning at startup when the server
  binds to anything other than localhost with the middleware off.
- Attach the verified email to the request for the limits and the usage log.
- Dependencies: `PyJWT[crypto]` (or `python-jose`).

### 4. Server-side spending guardrails

Priority order, highest first. Everything in this section is small.

1. **Pin the model server-side.** Allowlist from env
   (`PFRULES_ALLOWED_MODELS=sonnet,haiku`); reject other values with 400. Opus
   is twice the price and is currently selectable from the client.
2. **Cap request sizes.** `question` gets a `max_length` (2,000 chars).
   `conversation` gets a cap on message count (40) and total serialized size
   (200k chars). The client controls that history and the server replays it as
   input tokens on every follow-up.
   The body itself is capped from `Content-Length` before it is read
   (`PFRULES_MAX_BODY_BYTES`, 2MB): the other caps run after the whole body is
   parsed, and uvicorn has no body limit of its own. The same middleware
   requires `application/json` and refuses `Sec-Fetch-Site: cross-site`, the
   CSRF defence for the Access cookie.
3. **Concurrency semaphore** of 3-4 simultaneous judge runs (`/api/ask`,
   `/api/ask/sync`, `/api/cite`), so a burst cannot fan out into many parallel
   tool-using loops. Excess requests wait rather than fail.
4. **Per-user rate limit** keyed on the Access email: about 20 ruling/cite
   requests per hour, a smaller per-minute limit; lookup mode makes no Claude
   call and can be far looser. In-memory counters are fine for one process.
5. **Daily budget.** The pricing table in `rag/rules_lawyer.py` already prices
   each call; accumulate cost per day in SQLite and return a friendly 429 when
   the day's budget is spent. Backstop for the workspace cap, not a replacement.
6. **Ignore the client `verbose` flag** in production (`PFRULES_ALLOW_VERBOSE`
   unset). It only writes to server logs, but callers should not control them.

### 5. Usage log

One SQLite table (`data/usage.db`): timestamp, user email, mode, model, input
and output tokens, cost, elapsed ms, HTTP status. A `pfrules-server --usage`
or small `pfrules-db usage` subcommand prints the last week by user. This is
how the limits above get tuned and how a surprise bill gets explained.

### 6. Frontend touches

- When an Access session expires, a `fetch` to `/api/...` is redirected to the
  Cloudflare login page and returns HTML, not JSON. Detect `response.redirected`
  or a non-JSON content type and reload the page so Cloudflare re-prompts.
- Show a clear message on 429 (rate limit or daily budget) and on 400 (model not
  allowed) rather than a generic error.
- Optionally show the signed-in email from `Cf-Access-Authenticated-User-Email`
  (expose it through `/api/health` or a tiny `/api/me`).
- Hide or disable the Opus option in Settings so the UI matches the server.

### 7. Running locally on WSL2 (phase one)

- Enable systemd: `[boot] systemd=true` in `/etc/wsl.conf`, then
  `wsl --shutdown` once.
- Two systemd units: `pfrules.service` (runs `poetry run pfrules-server` from
  the repo with `--workers 1`, `Restart=on-failure`, reads `.env`) and the
  `cloudflared` service the installer creates. Both `WantedBy=multi-user.target`.
- Keep the distro alive: a Windows Task Scheduler task at logon that runs
  `wsl.exe -d <distro> --exec /bin/true` starts the VM so systemd comes up; if
  WSL idles the VM out, set `vmIdleTimeout` in `%UserProfile%\.wslconfig` or
  run a keepalive task.
- Expectation to set with the friends: the tool is down whenever the PC is
  asleep, rebooting for Windows updates, or shut off. That is the signal for
  phase two.

### 8. Moving to a rented box (phase two)

Trigger: friends ask for it when the PC is off, or uptime becomes annoying.

- A 4 GB RAM VPS (Hetzner CX22 class, about $5/month) is enough: the index is
  about 500 MB on disk, models and the loaded store take 2-3 GB resident.
- Install Python 3.10+, Poetry, `poetry install`, the spaCy model; copy
  `data/vectordb/`, `data/static/` and `.env` (scp, not git; both are
  gitignored). Create the same two systemd units.
- Run `cloudflared tunnel` on the VPS with the same tunnel credentials, or a new
  tunnel routed to the same hostname. Stop the WSL instance. Friends notice
  nothing; the Access policy and sessions are unchanged.
- Rebuilding the index on the box is not needed; rebuild locally and rsync
  `data/vectordb/` when content changes.

## Order of work

1. Console: new workspace, key, spend cap, alerts. Nothing else before this.
2. Cloudflare: domain, tunnel, Access application with only your own email.
   Confirm the UI loads through the hostname and a non-listed email is refused.
3. Code: auth middleware, model allowlist, size caps, semaphore, rate limit,
   daily budget, usage log, frontend 401/429 handling. Unit tests for the
   middleware (valid, expired, wrong audience, missing header, disabled) and
   for the limits. Update `src/pfruleslawyer/web/CLAUDE.md`, `cli/CLAUDE.md`
   and `frontend/CLAUDE.md`.
4. WSL2: systemd units, logon task, a reboot test.
5. Add the friends' emails, send the URL, watch the usage log for a week, then
   loosen or tighten limits.
6. When the trigger in section 8 fires, move to the VPS.

## Out of scope for now

- Multiple worker processes or horizontal scaling.
- Per-user accounts or billing inside the app; Access identity plus the usage
  log is enough for a friends group.
- Public access of any kind.
