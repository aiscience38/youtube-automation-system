# YouTube upload automation

Manifest-driven publishing for a YouTube channel: upload a selection of films and vertical
Shorts as **unlisted**, fully packaged, and cross-linked — then prove each upload by reading it
back from the API.

Built for [The Strategic Frontier](https://www.youtube.com/@TheStrategicFrontier), but nothing in
it is channel-specific: point `SF_YT_KEYCHAIN` at another token and it publishes somewhere else.

## What you must supply

Nothing is bundled — no credentials, no agent, no model access. Bring all of it:

| you provide | why | where it goes |
|---|---|---|
| **Your own harness** | this repo is scripts, not an agent. Codex, Claude Code, OpenCode, Cursor, or a plain shell | your machine |
| **Your own model / LLM access** | the scripts make no model calls, but the pipeline that drives them does — your provider, your model, your key | your provider / `$*_API_KEY` in your own shell |
| **Your own Google Cloud project** | YouTube Data API v3 must be enabled in *your* project, with *your* quota | console.cloud.google.com |
| **Your own OAuth client + refresh token** | this repo ships no consent flow and no client id. A desktop-client refresh token must already exist in your Keychain | `strategic-frontier-youtube` / `oauth-token`, or `SF_YT_KEYCHAIN` / `SF_YT_ACCOUNT` |
| **Your own channel authorization** | uploads land on whichever channel authorized that token — verify it before the first insert | `videos.list` read-back in `verify` |

If any of those is missing the scripts stop with a message naming what is absent; they never
fall back to a shared credential and never prompt for one. There is no subscription, API key,
token or login anywhere in this repository.

## Why it exists

Uploading is the only irreversible step in a video pipeline, so it is a stage of its own, driven
by a manifest — never a side effect of rendering. Every upload records its video id before the
next file starts, so a half-finished batch is resumable and auditable.

## Stages

| stage | script | what it does |
|---|---|---|
| publish | `scripts/yt_stage6.py` | `plan` · `upload` · `upload-main` · `link` · `verify` |

**OAuth is not included.** This repo ships no consent flow, no client id and no token — only the
publishing layer. You supply a refresh token already present in your Keychain before anything
runs:

```
service  strategic-frontier-youtube      (or set SF_YT_KEYCHAIN)
account  oauth-token                     (or set SF_YT_ACCOUNT)
value    the authorized-user JSON: client_id, client_secret, refresh_token, token, scopes
```

Scopes needed: `youtube.upload`, `youtube.readonly`, and `youtube.force-ssl` (only for deletes).
Obtain the token with whatever OAuth client you already control — a desktop client, your own
consent flow, or `gcloud auth`. If the Keychain item is missing, the scripts exit with a message
saying exactly that, and nothing is uploaded.

## Quick start

```bash
python3 -m pip install google-api-python-client google-auth google-auth-oauthlib

# 1. prerequisite: a valid refresh token in your Keychain (see "OAuth is not included")
security find-generic-password -s strategic-frontier-youtube -a oauth-token >/dev/null \
  && echo "token present"

# 2. what would upload, and what it costs
python3 scripts/yt_stage6.py plan --run <run>/exports/shorts-run

# 3. upload five Shorts as unlisted
python3 scripts/yt_stage6.py upload --run <run>/exports/shorts-run --privacy unlisted

# 4. cross-link: every Short links the film, the film lists every Short
python3 scripts/yt_stage6.py link --run <run>/exports/shorts-run --film <long-form-id>

# 5. prove it
python3 scripts/yt_stage6.py verify --run <run>/exports/shorts-run

# a long-form film, with a custom thumbnail and chaptered description
python3 scripts/yt_stage6.py upload-main --file exports/master.mp4 \
    --meta packaging.json --thumbnail exports/thumb.jpg --privacy unlisted
```

## Manifests

`upload` reads `<run>/shorts-upload.json`; see `templates/shorts-upload.example.json`.
`upload-main` reads any `packaging.json` with `title`, `description`, `tags`, `categoryId`.

Selection is explicit: `--only S1,S3` uploads a subset, `--limit 2` stops after two.

## Behaviour worth knowing

- **Privacy defaults to `unlisted`.** Flipping to public is a deliberate act in Studio.
- **Resumable uploads** with backoff on 5xx; ids are written to `uploads.json` as they land, and
  re-running `upload` skips anything that already has a `video_id`.
- **The API is eventually consistent.** A `videos.update` read back immediately still returns the
  old text, and a fresh upload reports `duration: P0D` while processing — `link` and `verify` poll
  instead of trusting one read.
- **Quota:** `videos.insert` costs 1,600 units, daily cap 10,000 → about six uploads a day. A five
  Short batch is one day's budget. `plan` prints the cost before you spend it.
- **No thumbnail on Shorts.** The feed pulls a frame; a custom image only surfaces in search and
  the channel page, so effort belongs in the title and the first frame.

## Security

- Credentials live in the **macOS Keychain** (`security` service `strategic-frontier-youtube`,
  account `oauth-token`), never in a file and never on stdout. `.gitignore` blocks `.env`,
  `*token*`, `client_secret*` and `secrets/`.
- The OAuth client json is *not* in this repo. `SF_OAUTH_CLIENT` points at wherever yours lives.
- `SF_YT_KEYCHAIN` selects a different channel's token; `SF_YT_ACCOUNT` fills the account hint
  used by the keepalive.

## Related

Cutting the Shorts themselves (planning beats from a finished film, burned captions, measured
timing) is a separate tool — `yt-shorts`. This repo only publishes what that produces.
