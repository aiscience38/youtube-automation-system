#!/usr/bin/env python3
"""Stage 6 — publish a selection of films and Shorts to YouTube, unlisted, fully packaged.

Reads the run's manifests (`shorts-upload.json` for the verticals, `packaging.json` /
explicit flags for the long form), uploads resumably, then proves the result by reading
each video back from the API.

  env: SF_YT_KEYCHAIN=<service> to publish to a different channel's token

  plan    --run DIR [--only S1,S3]              what would upload + quota estimate
  upload  --run DIR [--only ...] [--privacy unlisted] [--limit N]
  upload-main --file FILM.mp4 [--meta packaging.json] [--thumbnail T.jpg] [--privacy unlisted]
  link    --run DIR --film VIDEO_ID             cross-link: shorts listed in the film's
                                                description, film linked in each short
  verify  --run DIR                             read back ids, assert privacy + links

Why a separate stage: uploading is the only irreversible act in the pipeline, so it is
never a side effect of `render`. Every upload writes an id to `uploads.json` before the
next file starts, so a failure half-way through is resumable and auditable.

Quota (as of 2026): videos.insert 1600 units, videos.update 50, videos.list 1, 10,000/day.
A five-short batch costs ~8,000 — that is one batch per day, not five.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent

KEYCHAIN_SERVICE = os.environ.get("SF_YT_KEYCHAIN", "strategic-frontier-youtube")
KEYCHAIN_ACCOUNT = os.environ.get("SF_YT_ACCOUNT", "oauth-token")
SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube.readonly",
          "https://www.googleapis.com/auth/youtube.force-ssl"]


def ensure_google_libs() -> None:
    """Re-exec under an interpreter that actually carries the Google client libraries."""
    try:
        import google.oauth2.credentials  # noqa: F401
        return
    except ImportError:
        pass
    roots = [Path.home() / ".hermes/tools", Path("/opt/homebrew/opt")]
    cands = sorted(p for root in roots if root.exists()
                   for p in root.glob("python-*/bin/python3"))
    if cands and Path(sys.executable).resolve() != cands[-1].resolve():
        os.execv(str(cands[-1]), [str(cands[-1]), *sys.argv])
    sys.exit("missing Google libs — run: python3 -m pip install "
             "google-api-python-client google-auth google-auth-oauthlib")


def kc_get() -> dict | None:
    r = subprocess.run(["security", "find-generic-password", "-s", KEYCHAIN_SERVICE,
                        "-a", KEYCHAIN_ACCOUNT, "-w"], capture_output=True, text=True)
    if r.returncode != 0:
        return None
    try:
        return json.loads(r.stdout.strip())
    except json.JSONDecodeError:
        return None


def creds_from_keychain():
    """Read the authorized-user blob the OAuth flow stored, and refresh it in place.

    This repo deliberately ships no OAuth client and no consent flow: bring a refresh
    token that is already in your Keychain (service `strategic-frontier-youtube`,
    account `oauth-token`, value = the authorized-user JSON), or override both names
    with SF_YT_KEYCHAIN / SF_YT_ACCOUNT. Without one, nothing here can authenticate.
    """
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    import subprocess as _sp

    info = kc_get()
    if not info:
        sys.exit(f"no token in the Keychain (service {KEYCHAIN_SERVICE!r}, "
                 f"account {KEYCHAIN_ACCOUNT!r}). This repo ships no OAuth flow; "
                 "supply your own refresh token first.")
    creds = Credentials.from_authorized_user_info(info, SCOPES)
    if not creds.valid:
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            _sp.run(["security", "add-generic-password", "-U", "-s", KEYCHAIN_SERVICE,
                     "-a", KEYCHAIN_ACCOUNT, "-w", creds.to_json()], check=False,
                    capture_output=True)
        else:
            sys.exit("token cannot be refreshed — supply a fresh refresh token")
    return creds


ensure_google_libs()
from googleapiclient.discovery import build  # noqa: E402
from googleapiclient.errors import HttpError  # noqa: E402
from googleapiclient.http import MediaFileUpload  # noqa: E402

CATEGORY = "28"          # Science & Technology — matches the channel's existing uploads
LANGUAGE = "en"
COST_INSERT, COST_UPDATE, COST_THUMB, COST_LIST = 1600, 50, 50, 1


CHANNEL_KEY = os.environ.get("SF_YT_KEYCHAIN", "")   # publish to a different channel


def yt():
    """Channel is selectable: SF_YT_KEYCHAIN names another keychain service holding a
    refresh token for a different account/channel. Same code, any channel."""
    global KEYCHAIN_SERVICE
    if CHANNEL_KEY:
        KEYCHAIN_SERVICE = CHANNEL_KEY
    return build("youtube", "v3", credentials=creds_from_keychain(), cache_discovery=False)


# ------------------------------------------------------------------------ helpers
def manifest_path(run: Path, explicit: str | None) -> Path:
    return Path(explicit) if explicit else run / "shorts-upload.json"


def load(run: Path, explicit: str | None = None) -> dict:
    return json.loads(manifest_path(run, explicit).read_text())


def save(run: Path, doc: dict, explicit: str | None = None) -> None:
    manifest_path(run, explicit).write_text(json.dumps(doc, indent=1, ensure_ascii=False))


def log_upload(run: Path, rec: dict) -> None:
    p = run / "uploads.json"
    doc = json.loads(p.read_text()) if p.exists() else {"uploads": []}
    doc["uploads"] = [u for u in doc["uploads"] if u.get("id") != rec.get("id")] + [rec]
    doc["uploads"].sort(key=lambda u: u.get("at", ""))
    p.write_text(json.dumps(doc, indent=1, ensure_ascii=False))


def pick(doc: dict, only: str | None) -> list[dict]:
    if not only:
        return doc["shorts"]
    want = {s.strip().upper() for s in only.split(",") if s.strip()}
    return [s for s in doc["shorts"] if s["id"].upper() in want]


def body_for(short: dict, privacy: str, film_url: str) -> dict:
    desc = short["description"]
    if film_url and film_url not in desc:
        desc = f"{desc}\n\n{film_url}"
    tags = short.get("hashtags") or []
    extra = ["jensen huang", "nvidia", "strategic frontier", "documentary", "shorts"]
    return {
        "snippet": {
            "title": short["title"][:100],
            "description": desc,
            "tags": list(dict.fromkeys([t.lstrip("#") for t in tags] + extra))[:500],
            "categoryId": CATEGORY,
            "defaultLanguage": LANGUAGE,
            "defaultAudioLanguage": LANGUAGE,
        },
        "status": {
            "privacyStatus": privacy,
            "license": "youtube",
            "embeddable": True,
            "selfDeclaredMadeForKids": False,
            "publicStatsViewable": True,
        },
    }


def insert_video(svc, path: Path, body: dict, retries: int = 4) -> str:
    """Resumable insert with backoff. Returns the video id."""
    for attempt in range(1, retries + 1):
        try:
            media = MediaFileUpload(str(path), chunksize=8 * 1024 * 1024, resumable=True,
                                    mimetype="video/mp4")
            req = svc.videos().insert(part="snippet,status", body=body, media_body=media,
                                      notifySubscribers=False)
            resp = None
            while resp is None:
                status, resp = req.next_chunk()
                if status:
                    print(f"      {int(status.progress() * 100):3d}%", flush=True)
            return resp["id"]
        except HttpError as e:
            code = getattr(e.resp, "status", 0)
            msg = e.content.decode("utf-8", "replace")[:400]
            if code in (500, 502, 503, 504) and attempt < retries:
                wait = 2 ** attempt
                print(f"      retry {attempt}/{retries} in {wait}s ({code})")
                time.sleep(wait)
                continue
            raise SystemExit(f"upload failed: HTTP {code} {msg}")
        except Exception as e:  # noqa: BLE001
            if attempt < retries:
                time.sleep(2 ** attempt)
                continue
            raise SystemExit(f"upload failed: {type(e).__name__}: {e}")
    raise SystemExit("upload failed after retries")


# --------------------------------------------------------------------------- plan
def cmd_plan(args) -> int:
    run = Path(args.run)
    doc = load(run, getattr(args, "manifest", None))
    sel = pick(doc, args.only)
    print(f"film link: {doc.get('film_url')}")
    print(f"{'id':4} {'file':34} {'sec':>5} {'MB':>6}  {'title'}")
    total = 0
    for s in sel:
        f = run / s["file"]
        mb = f.stat().st_size / 1e6 if f.exists() else 0
        print(f"{s['id']:4} {s['file']:34} {s.get('duration_s', 0):5.1f} {mb:6.1f}  {s['title'][:60]}")
        total += COST_INSERT
    print(f"\n{len(sel)} upload(s) -> {total} quota units "
          f"(+{len(sel) * (COST_LIST + COST_UPDATE)} for verify/link); daily cap 10,000")
    if total > 10000:
        print("WARNING: this batch exceeds the daily quota; split it across days")
    return 0


# ------------------------------------------------------------------------- upload
def cmd_upload(args) -> int:
    run = Path(args.run)
    doc = load(run, getattr(args, "manifest", None))
    svc = yt()
    sel = pick(doc, args.only)[: args.limit or None]
    film_url = doc.get("film_url", "")
    done = 0
    for s in sel:
        if s.get("video_id"):
            print(f"  {s['id']}  already uploaded as {s['video_id']} — skipping")
            continue
        f = run / s["file"]
        if not f.exists():
            raise SystemExit(f"missing file for {s['id']}: {f}")
        body = body_for(s, args.privacy, film_url)
        print(f"  {s['id']}  {f.stat().st_size/1e6:.1f} MB  '{body['snippet']['title']}'")
        vid = insert_video(svc, f, body)
        s["video_id"] = vid
        s["privacy"] = args.privacy
        save(run, doc, getattr(args, "manifest", None))
        log_upload(run, {"id": s["id"], "video_id": vid, "title": s["title"],
                         "file": s["file"], "privacy": args.privacy,
                         "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
        print(f"      -> https://youtu.be/{vid}")
        done += 1
    print(f"\n{done} uploaded, {len(sel) - done} skipped/already present")
    return 0


# --------------------------------------------------------------------------- link
SHORTS_BLOCK_HEAD = "SHORTS FROM THIS FILM"


def shorts_block(doc: dict, film_url: str) -> str:
    ids = [s for s in doc["shorts"] if s.get("video_id")]
    lines = [SHORTS_BLOCK_HEAD]
    for s in ids:
        lines.append(f"{s['title']} — https://youtu.be/{s['video_id']}")
    return "\n".join(lines)


def cmd_link(args) -> int:
    """Two directions, because YouTube exposes no 'related video' API for Shorts:
    the film's description lists every Short, and each Short links the film."""
    run = Path(args.run)
    doc = load(run, getattr(args, "manifest", None))
    film_url = args.film_url or doc.get("film_url") or f"https://youtu.be/{args.film}"
    svc = yt()

    # 1. each short links the film (repair descriptions uploaded before the link existed)
    fixed = 0
    for s in pick(doc, args.only):
        vid = s.get("video_id")
        if not vid:
            continue
        cur = svc.videos().list(part="snippet", id=vid).execute()["items"][0]["snippet"]
        if film_url in cur["description"]:
            continue
        sn = dict(cur)
        sn["description"] = f"{cur['description']}\n\n{film_url}"
        svc.videos().update(part="snippet", body={"id": vid, "snippet": sn}).execute()
        fixed += 1
        print(f"  {s['id']}: added film link to description")

    # 2. the film lists the shorts
    item = svc.videos().list(part="snippet,status", id=args.film).execute()["items"][0]
    sn = item["snippet"]
    backup = run / "packaging" / f"main-description-backup-{args.film}.md"
    backup.parent.mkdir(exist_ok=True)
    if not backup.exists():
        backup.write_text(sn["description"], encoding="utf-8")
        print(f"  backup of the live description -> {backup}")

    new_lines = [ln.strip() for ln in shorts_block(doc, film_url).split("\n")[1:] if ln.strip()]
    existing = []
    if SHORTS_BLOCK_HEAD in sn["description"]:
        head, _, tail = sn["description"].partition(SHORTS_BLOCK_HEAD)
        body, sep, rest = tail.partition("\n\n")
        existing = [ln.strip() for ln in body.split("\n") if ln.strip()]
        tail_text = (sep + rest) if sep else ""
    else:
        head, tail_text = sn["description"], ""
    seen = {ln.rsplit("/", 1)[-1] for ln in existing}
    merged = existing + [ln for ln in new_lines if ln.rsplit("/", 1)[-1] not in seen]
    sn["description"] = (head + SHORTS_BLOCK_HEAD + "\n" + "\n".join(merged) +
                         (("\n\n" + tail_text.strip()) if tail_text.strip() else ""))
    print(f"  film: shorts block now lists {len(merged)} "
          f"({len(existing)} existing + {len(merged) - len(existing)} new)")
    svc.videos().update(part="snippet", body={"id": args.film, "snippet": sn}).execute()

    # read back both directions — the API is eventually consistent, so poll rather than
    # trusting the first read (a single immediate read reports the pre-update text)
    want = [f"https://youtu.be/{s['video_id']}" for s in doc["shorts"] if s.get("video_id")]
    ok_film = False
    for attempt in range(8):
        after = svc.videos().list(part="snippet", id=args.film).execute()["items"][0]["snippet"]
        ok_film = all(u in after["description"] for u in want)
        if ok_film:
            break
        time.sleep(2 + attempt)
    print(f"  film lists {len(want)} short(s): {ok_film} (after {attempt + 1} read(s)); "
          f"links repaired: {fixed}")
    return 0 if ok_film else 1


# ---------------------------------------------------------------------- long form
def cmd_upload_main(args) -> int:
    """Any long video: metadata from a packaging file, optional custom thumbnail.

    Kept separate from the Shorts path because a film uploads once with a thumbnail and
    chaptered description, while Shorts upload as a batch with no thumbnail at all.
    """
    run = Path(args.run) if args.run else Path(args.file).parent
    f = Path(args.file)
    if not f.exists():
        raise SystemExit(f"missing file: {f}")
    meta = json.loads(Path(args.meta).read_text()) if args.meta else {}
    title = (args.title or meta.get("title") or f.stem)[:100]
    desc = (Path(args.description_file).read_text(encoding="utf-8") if args.description_file
            else meta.get("description", ""))
    tags = args.tags.split(",") if args.tags else meta.get("tags", [])
    svc = yt()
    body = {
        "snippet": {"title": title, "description": desc,
                    "tags": [t.strip() for t in tags if t.strip()][:500],
                    "categoryId": str(meta.get("categoryId", CATEGORY)),
                    "defaultLanguage": LANGUAGE, "defaultAudioLanguage": LANGUAGE},
        "status": {"privacyStatus": args.privacy, "license": "youtube", "embeddable": True,
                   "selfDeclaredMadeForVideoKids": False, "selfDeclaredMadeForKids": False,
                   "publicStatsViewable": True},
    }
    print(f"  {f.stat().st_size/1e9:.2f} GB  '{title}'  -> {args.privacy}")
    vid = insert_video(svc, f, body)
    print(f"      -> https://youtu.be/{vid}")
    thumb = Path(args.thumbnail) if args.thumbnail else None
    if thumb and thumb.exists():
        svc.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(thumb))).execute()
        print(f"      thumbnail set: {thumb.name} ({thumb.stat().st_size/1e6:.1f} MB)")
    log_upload(run, {"kind": "video", "video_id": vid, "title": title,
                     "file": str(f), "privacy": args.privacy,
                     "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    return 0


# ------------------------------------------------------------------------- verify
def cmd_verify(args) -> int:
    run = Path(args.run)
    doc = load(run, getattr(args, "manifest", None))
    svc = yt()
    film_url = doc.get("film_url", "")
    bad = 0
    print(f"{'id':4} {'video':12} {'privacy':10} {'dur':>6} {'desc':>5}  title")
    for s in pick(doc, args.only):
        vid = s.get("video_id")
        if not vid:
            print(f"{s['id']:4} {'—':12} {'NOT UPLOADED':10}")
            bad += 1
            continue
        for _ in range(12):          # a fresh upload reports duration P0D while processing
            it = svc.videos().list(part="snippet,status,contentDetails",
                                   id=vid).execute()["items"][0]
            if it["contentDetails"]["duration"].startswith("PT"):
                break
            time.sleep(10)
        st, sn = it["status"], it["snippet"]
        has = film_url in sn["description"] if film_url else True
        ok = st["privacyStatus"] == (args.privacy or "unlisted") and has
        bad += 0 if ok else 1
        print(f"{s['id']:4} {vid:12} {st['privacyStatus']:10} "
              f"{it['contentDetails']['duration']:>6} {len(sn['description']):5}  "
              f"{sn['title'][:52]}{'' if ok else '   <-- CHECK'}")
    print("\nOK — every selected short is live as expected, with the film linked"
          if not bad else f"\n{bad} problem(s)")
    return 0 if not bad else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan"); p.add_argument("--run", required=True)
    p.add_argument("--only", default=None, help="S1,S3 — subset of the manifest")
    p.add_argument("--manifest", default=None, help="default <run>/shorts-upload.json")
    p.set_defaults(fn=cmd_plan)
    u = sub.add_parser("upload"); u.add_argument("--run", required=True)
    u.add_argument("--only", default=None); u.add_argument("--limit", type=int, default=0)
    u.add_argument("--privacy", choices=["unlisted", "private", "public"], default="unlisted")
    u.add_argument("--manifest", default=None)
    u.set_defaults(fn=cmd_upload)
    l = sub.add_parser("link"); l.add_argument("--run", required=True)
    l.add_argument("--film", required=True, help="long-form video id")
    l.add_argument("--film-url", default=None); l.add_argument("--only", default=None)
    l.add_argument("--manifest", default=None)
    l.set_defaults(fn=cmd_link)
    m = sub.add_parser("upload-main", help="a long-form film with metadata + thumbnail")
    m.add_argument("--file", required=True); m.add_argument("--run", default=None)
    m.add_argument("--meta", default=None, help="packaging.json (title/description/tags)")
    m.add_argument("--title", default=None); m.add_argument("--tags", default=None)
    m.add_argument("--description-file", default=None)
    m.add_argument("--thumbnail", default=None)
    m.add_argument("--privacy", choices=["unlisted", "private", "public"], default="unlisted")
    m.set_defaults(fn=cmd_upload_main)
    v = sub.add_parser("verify"); v.add_argument("--run", required=True)
    v.add_argument("--only", default=None); v.add_argument("--privacy", default="unlisted")
    v.add_argument("--manifest", default=None)
    v.set_defaults(fn=cmd_verify)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())