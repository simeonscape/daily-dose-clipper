"""Upload a Short to YouTube and post the first comment.

Needs YT_CLIENT_ID, YT_CLIENT_SECRET and YT_REFRESH_TOKEN (get the token once
with `python setup_youtube.py` on any computer).

Quota: YouTube gives 10,000 units a day. An upload costs 1,600, a comment 50
and a like 50, so 5 Shorts with their comments and likes (8,500) fits.

Right after the upload the channel likes its own Short (`youtube.like_own_video`
in config.yaml; skipped when the day's quota is needed for uploads, see
slots.like_fits). YouTube's API can't pin, like or heart a comment: do those in
YouTube Studio if you want them.
"""
import os
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube.force-ssl"]


def client():
    creds = Credentials(
        None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"],
        client_id=os.environ["YT_CLIENT_ID"],
        client_secret=os.environ["YT_CLIENT_SECRET"],
        token_uri="https://oauth2.googleapis.com/token",
        scopes=SCOPES,
    )
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def like(yt, video_id):
    """The channel likes its own video (50 quota units). Never fails the upload."""
    try:
        yt.videos().rate(id=video_id, rating="like").execute()
        print("  liked the Short")
        return True
    except Exception as e:
        print(f"  (couldn't like the Short: {str(e)[:150]})")
        return False


def upload(path, meta, privacy="public", like_it=False):
    """Upload, post the first comment and (with `like_it`) like the video.
    Returns the video id; meta["liked"] says whether the like went through."""
    yt = client()
    tags = [h.lstrip("#") for h in meta["hashtags"]]
    description = meta["description"].strip() + "\n\n" + " ".join(meta["hashtags"])
    body = {
        "snippet": {
            "title": meta["title"],
            "description": description,
            "tags": tags,
            "categoryId": "24",          # Entertainment
            "defaultLanguage": "en",     # English title/description and audio: helps YouTube
            "defaultAudioLanguage": "en",  # show it to English-speaking (US) viewers
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
        },
    }
    req = yt.videos().insert(part="snippet,status", body=body,
                             media_body=MediaFileUpload(path, mimetype="video/mp4", resumable=True))
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    video_id = resp["id"]

    if meta.get("first_comment") and privacy == "public":
        try:
            yt.commentThreads().insert(part="snippet", body={
                "snippet": {"videoId": video_id,
                            "topLevelComment": {"snippet": {"textOriginal": meta["first_comment"]}}}
            }).execute()
        except Exception as e:
            # Happens while YouTube keeps uploads private (before the API audit).
            print(f"Couldn't post the first comment ({e}). Post it yourself: {meta['first_comment']}")
    meta["liked"] = bool(like_it and privacy == "public" and like(yt, video_id))
    return video_id


def ensure_country(code):
    """Set the channel's country (YouTube Studio > Settings > Channel > Basic
    info) if it isn't `code` yet, e.g. "US". Costs 1 quota unit to check and
    50 to change, so it's checked once per run. Returns what it did."""
    code = str(code or "").upper().strip()
    if not code:
        return "no channel_country set"
    yt = client()
    items = yt.channels().list(part="brandingSettings", mine=True).execute().get("items", [])
    if not items:
        return "no channel found for this account"
    ch = items[0]
    bs = ch.get("brandingSettings") or {}
    if (bs.get("channel") or {}).get("country", "").upper() == code:
        return f"channel country is already {code}"
    # brandingSettings is replaced as a whole, so send everything back with only the country changed
    bs.setdefault("channel", {})["country"] = code
    bs.pop("hints", None)
    yt.channels().update(part="brandingSettings", body={"id": ch["id"], "brandingSettings": bs}).execute()
    return f"channel country set to {code}"
