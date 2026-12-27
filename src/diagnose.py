"""Why are my posts not getting views? Prints what Instagram itself reports. Never prints the token.

Usage: python src/diagnose.py   (needs IG_ACCESS_TOKEN and IG_USER_ID in the environment)
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pipeline import publish  # noqa: E402
from pipeline.publish import IGError  # noqa: E402

token, ig = os.environ.get("IG_ACCESS_TOKEN", "").replace("\ufeff", "").strip(), os.environ.get("IG_USER_ID", "").strip()
if not (token and ig):
    sys.exit("IG_ACCESS_TOKEN and IG_USER_ID must be set")


def call(path: str, **params):
    try:
        return publish._call("GET", path, token, retries=1, **params)
    except IGError as e:
        return {"_error": str(e)}


print("== account")
acc = call(ig, fields="username,name,biography,followers_count,follows_count,media_count,profile_picture_url,website")
for k, v in acc.items():
    print(f"  {k}: {str(v)[:120]}")

print("\n== recent media (what Instagram has)")
media = call(f"{ig}/media", fields="id,permalink,timestamp,media_type,media_product_type,like_count,comments_count,caption", limit=10)
if "_error" in media:
    print("  ", media["_error"])
for m in media.get("data", []):
    print(f"  {m.get('timestamp', '')[:16]} {m.get('media_type')}/{m.get('media_product_type')} likes={m.get('like_count')} "
          f"comments={m.get('comments_count')} {m.get('permalink')}")
    for metric in ("reach", "views", "saved", "shares", "total_interactions", "profile_visits", "follows"):
        r = call(f"{m['id']}/insights", metric=metric)
        if "_error" in r:
            print(f"      {metric}: ERROR {r['_error'][:170]}")
        else:
            d = (r.get("data") or [{}])[0]
            val = (d.get("values") or [{}])[0].get("value", d.get("total_value", {}).get("value"))
            print(f"      {metric}: {val}")

print("\n== account-level insights (last 7 days)")
for metric in ("reach", "views", "profile_views", "accounts_engaged", "follower_count"):
    r = call(f"{ig}/insights", metric=metric, period="day", metric_type="total_value")
    if "_error" in r:
        print(f"  {metric}: ERROR {r['_error'][:170]}")
    else:
        d = (r.get("data") or [{}])[0]
        print(f"  {metric}: {d.get('total_value', {}).get('value')}")

print("\n== content publishing limit")
print("  ", call(f"{ig}/content_publishing_limit", fields="quota_usage,config"))

print("\n== permissions on the token")
r = call("me/permissions")
print("  ", r.get("_error") or ", ".join(sorted(p["permission"] for p in r.get("data", []) if p.get("status") == "granted")))

print("\n== trending audio this account may add to a Reel")
r = call("ig_audio", audio_type="music", user_id=ig)
if "_error" in r:
    print("  ERROR", r["_error"][:300])
for a in r.get("audio", [])[:40]:
    print(f"  {a.get('audio_id')} {round((a.get('duration_in_ms') or 0) / 1000)}s {a.get('title')} | {a.get('display_artist')}")
