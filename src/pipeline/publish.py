"""Instagram Graph API publishing (carousel = child containers -> carousel container -> media_publish)."""
from __future__ import annotations

import time
from datetime import datetime

import requests

from . import config


class IGError(RuntimeError):
    def __init__(self, payload: dict, status: int):
        e = payload.get("error", payload)
        self.code = e.get("code")
        self.subcode = e.get("error_subcode")
        self.status = status
        super().__init__(f"Instagram API error {self.code}/{self.subcode} (HTTP {status}): {e.get('message')}")

    @property
    def transient(self) -> bool:
        return self.status >= 500 or self.code in (1, 2, 4, 17, 32, 613)


def _call(method: str, path: str, token: str, retries: int = 3, **params) -> dict:
    url = f"{config.IG_GRAPH_BASE}/{path}"
    for attempt in range(retries + 1):
        r = requests.request(method, url, params=params if method == "GET" else None,
                             data=params if method != "GET" else None,
                             headers={"Authorization": f"Bearer {token}"}, timeout=60)
        try:
            body = r.json()
        except ValueError:
            body = {"error": {"message": r.text[:200]}}
        if r.ok and "error" not in body:
            return body
        err = IGError(body, r.status_code)
        if attempt < retries and err.transient:
            time.sleep(5 * (attempt + 1))
            continue
        raise err
    raise RuntimeError("unreachable")


def wait_for_urls(urls: list[str], timeout: int = 180, video: bool = False) -> None:
    """raw.githubusercontent.com can lag a few seconds behind a push; Instagram fetches the URL itself."""
    deadline = time.time() + timeout
    pending = list(urls)
    while pending and time.time() < deadline:
        pending = [u for u in pending if not (_is_video(u) if video else _is_image(u))]
        if pending:
            time.sleep(5)
    if pending:
        raise RuntimeError(f"image URLs not reachable yet: {pending[:2]}")


def _is_image(url: str) -> bool:
    try:
        r = requests.head(url, timeout=15, allow_redirects=True)
        return r.status_code == 200 and r.headers.get("content-type", "").startswith("image/")
    except requests.RequestException:
        return False


def _is_video(url: str) -> bool:
    try:
        r = requests.head(url, timeout=15, allow_redirects=True)
        return r.status_code == 200 and int(r.headers.get("content-length", "0") or 0) > 10_000
    except (requests.RequestException, ValueError):
        return False


def _wait_ready(container: str, token: str, timeout: int = 180, every: int = 4) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        st = _call("GET", container, token, fields="status_code,status")
        code = st.get("status_code")
        if code == "FINISHED":
            return
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"container {container} {code}: {st.get('status')}")
        time.sleep(every)
    raise RuntimeError(f"container {container} not ready after {timeout}s")


def quota(ig_user: str, token: str) -> dict:
    r = _call("GET", f"{ig_user}/content_publishing_limit", token, fields="quota_usage,config")
    return (r.get("data") or [{}])[0]


def _find_live(ig_user: str, token: str, caption: str, since: float) -> dict | None:
    """The post with this caption that went live after `since`, or None. Reads only."""
    for m in _call("GET", f"{ig_user}/media", token, fields="id,permalink,caption,timestamp", limit=5).get("data", []):
        try:
            at = datetime.strptime(m.get("timestamp", ""), "%Y-%m-%dT%H:%M:%S%z").timestamp()
        except ValueError:
            continue
        if at >= since and (m.get("caption") or "").split() == caption.split():
            return m
    return None


def _publish_container(ig_user: str, token: str, container: str, caption: str) -> tuple[str, str]:
    """media_publish, once. Instagram sometimes answers with an error (4/2207051 on 27 and 28 Dec 2026) although the
    post went live; then the live post is used, so that nothing is posted twice. Returns (media id, warning)."""
    since = time.time() - 60
    try:
        return _call("POST", f"{ig_user}/media_publish", token, retries=0, creation_id=container)["id"], ""
    except (IGError, requests.RequestException) as e:
        for wait in (10, 20, 30):
            time.sleep(wait)
            try:
                live = _find_live(ig_user, token, caption, since)
            except Exception:  # noqa: BLE001  the first error is the one to report
                continue
            if live:
                print(f"WARNING: the post is live, but Instagram answered: {e}")
                return live["id"], str(e)[:300]
        raise


def publish_carousel(ig_user: str, token: str, image_urls: list[str], caption: str, pending: dict) -> dict:
    """Publish; `pending` is mutated with container ids so a rerun can resume instead of double-posting."""
    if not 2 <= len(image_urls) <= 10:
        raise ValueError("a carousel needs 2-10 images")
    if pending.get("media_id"):
        return pending
    if not pending.get("carousel_id"):
        children = []
        for u in image_urls:
            c = _call("POST", f"{ig_user}/media", token, image_url=u, is_carousel_item="true")["id"]
            children.append(c)
        for c in children:
            _wait_ready(c, token)
        car = _call("POST", f"{ig_user}/media", token, media_type="CAROUSEL", children=",".join(children),
                    caption=caption)["id"]
        pending["carousel_id"] = car
    _wait_ready(pending["carousel_id"], token)
    media, warning = _publish_container(ig_user, token, pending["carousel_id"], caption)
    if warning:
        pending["publish_warning"] = warning
    pending["media_id"] = media
    try:
        pending["permalink"] = _call("GET", media, token, fields="permalink").get("permalink", "")
    except Exception:  # noqa: BLE001
        pending["permalink"] = ""
    return pending


def create_reel(ig_user: str, token: str, video_url: str, caption: str, cover_url: str = "", ai_label: bool = False) -> str:
    """Upload a Reel to Instagram and wait until it is ready to publish. Nothing is visible yet. Returns the container id.
    ai_label adds Instagram's "AI info" label (self-disclosure, e.g. for an AI voice)."""
    params = {"media_type": "REELS", "video_url": video_url, "caption": caption, "share_to_feed": "true"}
    if cover_url:
        params["cover_url"] = cover_url
    if ai_label:
        params["is_ai_generated"] = "true"
    container = _call("POST", f"{ig_user}/media", token, **params)["id"]
    _wait_ready(container, token, timeout=420, every=15)      # a video takes minutes, and Meta allows about 200 requests an hour
    return container


def publish_reel(ig_user: str, token: str, video_url: str, caption: str, cover_url: str = "", ai_label: bool = False) -> dict:
    """Publish a Reel (also shown in the feed). Returns {"reel_id", "reel_permalink"}."""
    container = create_reel(ig_user, token, video_url, caption, cover_url, ai_label)
    media, warning = _publish_container(ig_user, token, container, caption)
    try:
        link = _call("GET", media, token, fields="permalink").get("permalink", "")
    except Exception:  # noqa: BLE001
        link = ""
    return {"reel_id": media, "reel_permalink": link, **({"publish_warning": warning} if warning else {})}


REEL_METRICS = ("reach", "views", "saved", "shares", "ig_reels_avg_watch_time")      # watch time is in milliseconds


def media_insights(media_id: str, token: str, metrics: tuple[str, ...] = ("reach", "saved", "shares", "views")) -> dict:
    """Reach, saves, shares... need the instagram_manage_insights permission. likes/comments are always readable.
    If insights are refused, the reason is returned under "_error" instead of being swallowed."""
    out: dict = {}
    errors: list[str] = []
    for metric in metrics:
        try:
            r = _call("GET", f"{media_id}/insights", token, retries=1, metric=metric)
            out[metric] = (r.get("data") or [{}])[0].get("values", [{}])[0].get("value", 0)
        except IGError as e:
            errors.append(str(e))
    try:
        r = _call("GET", media_id, token, retries=1, fields="like_count,comments_count")
        out["likes"], out["comments"] = r.get("like_count", 0), r.get("comments_count", 0)
    except IGError as e:
        errors.append(str(e))
    if errors and "reach" not in out:
        out["_error"] = errors[0]
    return out


def account_info(ig_user: str, token: str) -> dict:
    return _call("GET", ig_user, token, fields="username,followers_count,media_count")


def refresh_ig_token(token: str) -> dict | None:
    """Only for 60-day Instagram-login tokens. System-user tokens never expire and need no refresh."""
    r = requests.get(f"{config.IG_REFRESH_BASE}/refresh_access_token",
                     params={"grant_type": "ig_refresh_token", "access_token": token}, timeout=30)
    if not r.ok:
        return None
    return r.json()
