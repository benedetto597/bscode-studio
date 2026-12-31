"""A pretend Meta that remembers what it received, so a cut connection can be replayed for real.

``cut(n, "before")`` loses request number ``n`` on its way; ``"after"`` loses only the answer:
Meta did the work and the studio never knew.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs

import httpx

from bscode_studio.publish.meta_auth import MetaToken
from bscode_studio.publish.meta_graph import GraphClient

START = datetime(2027, 1, 3, 19, 0, tzinfo=UTC)
TOKEN = MetaToken("P1", "Marca Uno", "tok", "IG1", "marca_uno", None)
DAY = timedelta(hours=24)


class Clock:
    def __init__(self) -> None:
        self.t = START

    def now(self) -> datetime:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += timedelta(seconds=seconds)

    def advance(self, **parts: float) -> None:
        self.t += timedelta(**parts)


class Refused(Exception):
    def __init__(self, message: str, code: int = 100, subcode: int | None = None) -> None:
        self.error = {"message": message, "code": code, "error_subcode": subcode}


class FakeMeta:
    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.calls: list[tuple[str, str, dict]] = []
        self.photos: dict[str, dict] = {}
        self.containers: dict[str, dict] = {}
        self.videos: dict[str, dict] = {}
        self.media: list[dict] = []  # what is public on Instagram
        self.feed: list[dict] = []  # what is public on the Page
        self.matches = False  # someone else's music
        self.token_ok = True
        self.soft_upload_error = False  # rupload says it failed although the bytes landed
        self.lost_uploads = 0  # rupload says it failed and it is true
        self.reject_next_video = False
        self._ids = 0
        self._cut: tuple[int | tuple[str, str], str] | None = None

    # -- what the tests use -------------------------------------------------------
    def client(self) -> GraphClient:
        http = httpx.Client(transport=httpx.MockTransport(self._handle))
        return GraphClient("v23.0", "tok", http=http)

    def cut(self, number: int, when: str) -> None:
        self._cut = (number, when)

    def cut_on(self, method: str, ending: str, when: str) -> None:
        """Lose the next request of this kind."""
        self._cut = ((method, ending), when)

    def sent(self, method: str, ending: str) -> list[dict]:
        return [f for m, path, f in self.calls if m == method and path.endswith(ending)]

    # -- requests -----------------------------------------------------------------
    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = re.sub(r"^/v23\.0/", "", request.url.path)
        body = request.read()
        fields = self._fields(request, body)
        number, (cut, when) = len(self.calls), self._cut or (None, "")
        self.calls.append((request.method, path, fields))
        hit = cut == number or (
            isinstance(cut, tuple) and cut[0] == request.method and path.endswith(cut[1])
        )
        if hit:
            self._cut = None
            if when == "before":
                raise httpx.ConnectError("cut", request=request)
        try:
            answer, status = self._route(request, path, fields, body), 200
        except Refused as refused:
            answer, status = {"error": refused.error}, 400
        if isinstance(answer, httpx.Response):
            response = answer
        else:
            response = httpx.Response(status, json=answer)
        if hit:
            raise httpx.ReadTimeout("cut", request=request)
        return response

    @staticmethod
    def _fields(request: httpx.Request, body: bytes) -> dict:
        kind = request.headers.get("content-type", "")
        if kind.startswith("multipart/form-data"):
            boundary = kind.split("boundary=")[1].strip('"').encode()
            fields: dict = {}
            for part in body.split(b"--" + boundary)[1:-1]:
                head, _, value = part.partition(b"\r\n\r\n")
                name = re.search(rb'name="([^"]+)"', head)[1].decode()  # type: ignore[index]
                value = value.removesuffix(b"\r\n")
                fields[name] = value if b"filename=" in head else value.decode()
            return fields
        if kind.startswith("application/x-www-form-urlencoded"):
            return {k: v[0] for k, v in parse_qs(body.decode(), keep_blank_values=True).items()}
        return dict(request.url.params)

    def _route(self, request: httpx.Request, path: str, fields: dict, body: bytes):
        auth = request.headers.get("authorization")
        if not self.token_ok:
            raise Refused("Error validating access token", 190)
        if request.url.host == "rupload.facebook.com":
            assert auth == "OAuth tok"
            return self._rupload(request, path, body)
        assert auth == "Bearer tok" and "access_token" not in str(request.url)
        routes: dict[tuple[str, str], Callable[[dict], object]] = {
            ("POST", "P1/photos"): self._hide_photo,
            ("POST", "IG1/media"): self._container,
            ("POST", "IG1/media_publish"): self._publish,
            ("POST", "P1/feed"): self._post_feed,
            ("POST", "P1/video_reels"): self._reel,
            ("GET", "IG1/media"): lambda _: {"data": self.media[::-1]},
            ("GET", "P1/feed"): lambda _: {"data": [_shown(p) for p in self.feed[::-1]]},
        }
        if route := routes.get((request.method, path)):
            return route(fields)
        assert request.method == "GET", (request.method, path)
        return self._read(path)

    def _id(self, prefix: str) -> str:
        self._ids += 1
        return f"{prefix}{self._ids}"

    def _old(self, thing: dict) -> bool:
        return self.clock.now() - thing["at"] >= DAY

    # -- photos -------------------------------------------------------------------
    def _hide_photo(self, f: dict) -> dict:
        assert (f["published"], f["temporary"]) == ("false", "true"), "the photo would be public"
        photo = self._id("F")
        self.photos[photo] = {"bytes": f["source"], "at": self.clock.now()}
        return {"id": photo}

    def _photo(self, photo_id: str) -> dict:
        photo = self.photos.get(photo_id)
        if photo is None or self._old(photo):
            raise Refused("Unsupported get request. Object does not exist", 100, 33)
        return photo

    # -- Instagram ----------------------------------------------------------------
    def _container(self, f: dict) -> dict:
        assert not (f.get("is_carousel_item") and f.get("caption")), "only the parent has text"
        kind = f.get("media_type", "IMAGE")
        box = {"kind": kind, "fields": f, "at": self.clock.now(), "looks": 0, "bytes": b"-"}
        if kind == "IMAGE":
            photo = re.fullmatch(r"https://cdn\.test/(F\d+)/1440\.jpg", f["image_url"])
            if photo is None:
                raise Refused("Media download has failed. The media URI doesn't meet...", 9004)
            box["photo"] = self._photo(photo[1])["bytes"]
        elif kind == "CAROUSEL":
            box["children"] = f["children"].split(",")
            for child in box["children"]:
                if self._status(self.containers[child]) != "FINISHED":
                    raise Refused("Media ID is not available", 9007)
        else:
            assert (kind, f["upload_type"]) in (("REELS", "resumable"), ("VIDEO", "resumable"))
            box["bytes"] = None
            box["rejected"], self.reject_next_video = self.reject_next_video, False
        container = self._id("C")
        self.containers[container] = box
        return {"id": container}

    def _rupload(self, request: httpx.Request, path: str, body: bytes):
        target = path.rsplit("/", 1)[1]
        assert request.headers["file_size"] == str(len(body)) and request.headers["offset"] == "0"
        lost = self.lost_uploads > 0
        self.lost_uploads -= lost
        if not lost:
            box = self.containers if "/ig-api-upload/" in f"/{path}" else self.videos
            box[target]["bytes"] = body
        if lost or self.soft_upload_error:
            debug = {"type": "ProcessingFailedError", "message": "failed", "retriable": False}
            return httpx.Response(400, json={"debug_info": debug})
        return {"success": True}

    def _status(self, box: dict) -> str:
        if box.get("published"):
            return "PUBLISHED"
        if self._old(box):
            return "EXPIRED"
        if box.get("rejected"):
            return "ERROR"
        if box["bytes"] is None:
            return "IN_PROGRESS"
        return "FINISHED" if box["kind"] == "IMAGE" or box["looks"] > 1 else "IN_PROGRESS"

    def _publish(self, f: dict) -> dict:
        container = self.containers[f["creation_id"]]
        status = self._status(container)
        if status != "FINISHED":
            raise Refused(f"Media ID is not available: {status}", 9007)
        container["published"] = True
        media = self._id("M")
        self.show_on_instagram(container["fields"].get("caption", ""), media)
        return {"id": media}

    def show_on_instagram(self, caption: str, media: str = "M0") -> None:
        stamp = self.clock.now().strftime("%Y-%m-%dT%H:%M:%S+0000")
        link = f"https://www.instagram.com/p/{media}/"
        item = {"id": media, "caption": caption.strip(), "timestamp": stamp, "permalink": link}
        self.media.append(item)

    # -- the Page -----------------------------------------------------------------
    def _post_feed(self, f: dict) -> dict:
        keys = [k for k in f if k.startswith("attached_media[")]
        assert keys == [f"attached_media[{i}]" for i in range(len(keys))] and keys
        photos = [json.loads(f[k])["media_fbid"] for k in keys]
        shown = [self._photo(p)["bytes"] for p in photos]
        post = self._id("P1_")
        self.show_on_page(f["message"], f"https://www.facebook.com/{post}", post, shown)
        return {"id": post}

    def show_on_page(self, text: str, link: str, post: str = "P1_0", photos: list | None = None):
        stamp = self.clock.now().strftime("%Y-%m-%dT%H:%M:%S+0000")
        item = {"id": post, "message": text.strip(), "created_time": stamp, "permalink_url": link}
        self.feed.append({**item, "photos": photos or []})

    def _reel(self, f: dict) -> dict:
        if f["upload_phase"] == "start":
            video = self._id("V")
            self.videos[video] = {"bytes": None, "at": self.clock.now(), "text": None}
            return {"video_id": video, "upload_url": "https://rupload.facebook.com/x"}
        assert (f["upload_phase"], f["video_state"]) == ("finish", "PUBLISHED")
        video = self.videos[f["video_id"]]
        if video["bytes"] is None:
            raise Refused("The video is not uploaded", 6000)
        video["text"] = f["description"]
        return {"success": True}

    def published_reels(self) -> list[dict]:
        return [v for v in self.videos.values() if v["text"] is not None and not v.get("dead")]

    # -- reading ------------------------------------------------------------------
    def _read(self, path: str) -> dict:
        if path in self.photos:
            self._photo(path)
            sizes = (720, 1440, 130)  # Meta gives no order guarantee
            return {"images": [_size(path, w) for w in sizes], "id": path}
        if path in self.containers:
            box = self.containers[path]
            box["looks"] += 1
            check = {"status": "completed", "matches_found": self.matches}
            status = self._status(box)
            return {"status_code": status, "status": status, "copyright_check_status": check}
        if path in self.videos:
            return self._video(path)
        for item in (*self.media, *self.feed):
            if item["id"] == path:
                return _shown(item)
        raise Refused("Unsupported get request. Object does not exist", 100, 33)

    def _video(self, video_id: str) -> dict:
        video = self.videos[video_id]
        up = "complete" if video["bytes"] is not None else "in_progress"
        out = "complete" if video["text"] is not None else "not_started"
        state = "error" if video.get("dead") else "ready" if video["text"] else "processing"
        phases = {"uploading_phase": up, "processing_phase": out, "publishing_phase": out}
        check = {"status": {"status": "complete", "matches_found": self.matches}}
        return {
            "status": {"video_status": state} | {k: {"status": v} for k, v in phases.items()},
            "permalink_url": f"/reel/{video_id}/",
            "copyright_check_information": check,
        }


def _shown(item: dict) -> dict:
    return {k: v for k, v in item.items() if k != "photos"}


def _size(photo: str, width: int) -> dict:
    return {"width": width, "height": width, "source": f"https://cdn.test/{photo}/{width}.jpg"}


def piece(folder: Path, name: str) -> Path:
    """A file whose content is its name: enough to follow it through Meta."""
    path = folder / name
    path.write_bytes(name.encode())
    return path
