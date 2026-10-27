# Deploying the rules lawyer for friends

The plan and its reasoning are in `docs/deployment-plan.md`. This is the
checklist. The code side (Access token verification, model allowlist, size
caps, rate limits, daily budget, usage log) is in `src/pfruleslawyer/web/`;
these steps are the parts done outside the repo.

## 1. Anthropic Console

1. Create a workspace for this app and an API key inside it.
2. Set a monthly spend limit on the workspace and alerts at 50% and 80%.
3. Put the key in `.env` as `PFRULES_SERVER_ANTHROPIC_API_KEY`. Never commit it.
   `pfrules-server` uses it in place of `ANTHROPIC_API_KEY`, which stays the
   key for local testing (`pfrules`, the benchmarks, preprocessing), so the two
   bill separately. Make the local key in a different workspace.

## 2. Cloudflare

Needs a domain on Cloudflare and Zero Trust enabled (free up to 50 users).

1. Install `cloudflared` on the server machine and log in:
   `cloudflared tunnel login`.
2. Create a tunnel and route a hostname to the local server:
   ```bash
   cloudflared tunnel create pfrules
   cloudflared tunnel route dns pfrules pfrules.yourdomain.com
   ```
   Config at `~/.cloudflared/config.yml`:
   ```yaml
   tunnel: <tunnel id>
   credentials-file: /home/<user>/.cloudflared/<tunnel id>.json
   ingress:
     - hostname: pfrules.yourdomain.com
       service: http://127.0.0.1:8000
     - service: http_status:404
   ```
   Install it as a service: `sudo cloudflared service install`.
3. In Zero Trust, Access, Applications: add a self-hosted application for
   `pfrules.yourdomain.com`. Login method: One-time PIN. Session duration:
   2-4 weeks. One policy, action Allow, include "Emails" with the friends'
   addresses. No bypass rules.
   Under the application's Settings, Cookie settings: SameSite Attribute
   "Lax" and HTTP Only on, so a page on another site cannot send a friend's
   session cookie with a request to the API (the server also refuses
   cross-site writes itself).
4. From the application's overview copy the Audience (AUD) tag, and note the
   team domain (`https://<team>.cloudflareaccess.com`). Put both in `.env`:
   `PFRULES_ACCESS_AUD`, `PFRULES_ACCESS_TEAM_DOMAIN`.
5. Copy the rest of `deploy/pfrules.env.example` into `.env` and adjust the
   limits.

Check: `pfrules-server` prints "Cloudflare Access verification on" at start;
`curl -i http://127.0.0.1:8000/api/health` from the machine itself returns
401; the hostname in a browser asks for a PIN and then loads the app; an
email not on the list is refused by Cloudflare.

## 3. The server as a service

### WSL2

1. `/etc/wsl.conf`:
   ```ini
   [boot]
   systemd=true
   ```
   then `wsl --shutdown` from Windows and reopen.
2. `sudo cp deploy/pfrules.service /etc/systemd/system/`, edit `User`, the
   paths and the virtualenv in `ExecStart` (`poetry env info --path`), then
   `sudo systemctl daemon-reload && sudo systemctl enable --now pfrules`.
   `cloudflared service install` already made its own unit.
3. Keep the distro running: Windows Task Scheduler, trigger "At log on", action
   `wsl.exe -d <distro> --exec /bin/true`, "Run whether user is logged on or
   not". If WSL still idles the VM out, add to `%UserProfile%\.wslconfig`:
   ```ini
   [wsl2]
   vmIdleTimeout=-1
   ```
4. Set expectations: the service is down whenever the PC sleeps or reboots.

### A rented box

Debian or Ubuntu, 4 GB RAM. Install Python 3.10+, Poetry and Node is not
needed (copy the built frontend). Then:

```bash
git clone <repo> ~/pfruleslawyer && cd ~/pfruleslawyer
poetry install && poetry run python -m spacy download en_core_web_sm
rsync -a <wsl>:~/projects/pfruleslawyer/data/vectordb/ data/vectordb/
rsync -a <wsl>:~/projects/pfruleslawyer/data/static/  data/static/
scp   <wsl>:~/projects/pfruleslawyer/.env .env
```

Install the systemd unit as above. Move the tunnel: copy
`~/.cloudflared/` from the WSL machine (or create a new tunnel and route the
same hostname), `sudo cloudflared service install`, then stop the WSL
services. The Access policy and the friends' sessions are untouched.

## 4. Watching it

```bash
poetry run pfrules-server --usage        # last 7 days by user and mode
poetry run pfrules-server --usage 30
journalctl -u pfrules -f                 # live log
```

Rotate the API key in the Console if it may have leaked, update `.env`, and
`sudo systemctl restart pfrules`.
