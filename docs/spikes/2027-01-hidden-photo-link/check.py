"""Can Instagram take a photo from the link of a hidden Facebook Page photo?

Uploads ONE temporary, unpublished photo to the connected Page, creates Instagram containers that
are never published, and always deletes the photo. Prints no ids, links or tokens.
Run it from the folder that holds the studio's .env."""

from __future__ import annotations

import io
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import numpy as np
from PIL import Image, ImageDraw

from bscode_studio.config import get_settings
from bscode_studio.publish.meta_auth import load_meta_token
from bscode_studio.publish.meta_graph import GraphClient, UploadProcessingFailed

SIZE = (1440, 1800)
VIDEO_SECONDS = (75, 55)  # the length in doubt and a control


def artwork() -> Image.Image:
    """Soft gradients, grain and fine lines: what a watercolor loses first."""
    x, y = np.meshgrid(np.linspace(0, 1, SIZE[0]), np.linspace(0, 1, SIZE[1]))
    rgb = np.stack([200 + 40 * x, 170 + 60 * y, 150 + 70 * (1 - x) * y], axis=-1)
    rgb += np.random.default_rng(7).normal(0, 4, rgb.shape)
    image = Image.fromarray(rgb.clip(0, 255).astype(np.uint8))
    draw = ImageDraw.Draw(image)
    for i in range(0, SIZE[0], 24):
        draw.line([(i, 200), (SIZE[0] - i, 1600)], fill=(70, 60, 90), width=1)
    draw.text((80, 80), "BSCode - prueba tecnica, no publicar", fill=(20, 20, 20))
    return image


def video(folder: Path, seconds: int) -> Path:
    out = folder / f"{seconds}.mp4"
    source = f"testsrc2=size=1080x1350:rate=30:duration={seconds}"
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", source]
    cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={seconds}"]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-b:v", "2M", "-pix_fmt", "yuv420p"]
    cmd += ["-g", "60", "-c:a", "aac", "-movflags", "+faststart", "-shortest", str(out)]
    subprocess.run(cmd, check=True)
    return out


def wait(client: GraphClient, containers: dict[str, str], limit: float = 240) -> dict[str, str]:
    done: dict[str, str] = {}
    start = time.monotonic()
    while len(done) < len(containers) and time.monotonic() - start < limit:
        for name, cid in containers.items():
            if name in done:
                continue
            info = client.get(cid, fields="status_code,status")
            if info.get("status_code") != "IN_PROGRESS":
                took = time.monotonic() - start
                detail = str(info.get("status")).replace(cid, "…")[:160]
                done[name] = f"{info.get('status_code')} after {took:.0f} s ({detail})"
        time.sleep(4)
    return {name: done.get(name, "still IN_PROGRESS") for name in containers}


def report(client: GraphClient, containers: dict[str, str]) -> None:
    for name, status in wait(client, containers).items():
        print(f"{name}: {status}")


def upload_clips(client: GraphClient, ig: str, clips: dict[int, Path]) -> dict[str, str]:
    data = {"media_type": "VIDEO", "upload_type": "resumable", "is_carousel_item": "true"}
    containers = {}
    for seconds, clip in clips.items():
        cid = str(client.post(f"{ig}/media", data=data)["id"])
        containers[f"carousel video of {seconds} s"] = cid
        url = f"https://rupload.facebook.com/ig-api-upload/{client.version}/{cid}"
        try:
            client.rupload(url, clip)
        except UploadProcessingFailed as exc:  # intermittent: only the container status counts
            print(f"upload of {seconds} s answered: {str(exc)[:120]}")
    return containers


def main() -> int:
    settings = get_settings()
    token = load_meta_token(settings.secrets_dir)
    if token.page_name != "BSCode" or not token.ig_user_id:
        print("the connected Page is not BSCode; nothing was sent")
        return 1
    client = GraphClient(settings.meta_graph_version, token.page_token)
    original = artwork()
    body = io.BytesIO()
    original.save(body, "JPEG", quality=95, subsampling=0)
    print(f"photo sent: {SIZE[0]}x{SIZE[1]}, {len(body.getvalue()) / 1e6:.2f} MB")
    base = f"https://graph.facebook.com/{settings.meta_graph_version}"
    auth = {"Authorization": f"Bearer {token.page_token}"}
    photo_id = None
    containers: dict[str, str] = {}
    with tempfile.TemporaryDirectory() as tmp, httpx.Client(timeout=120) as http:
        clips = {seconds: video(Path(tmp), seconds) for seconds in VIDEO_SECONDS}
        try:
            answer = http.post(
                f"{base}/{token.page_id}/photos",
                headers=auth,
                data={"published": "false", "temporary": "true"},
                files={"source": ("photo.jpg", body.getvalue(), "image/jpeg")},
            ).json()
            photo_id = answer.get("id")
            if not photo_id:
                print("Facebook refused the photo:", answer.get("error", {}).get("message"))
                return 1
            images = client.get(photo_id, fields="images")["images"]
            best = max(images, key=lambda i: i["width"])
            served = http.get(best["source"])
            image = Image.open(io.BytesIO(served.content)).convert("RGB")
            wanted = original.resize(image.size, Image.LANCZOS)
            diff = np.abs(np.asarray(image, np.int16) - np.asarray(wanted, np.int16)).mean()
            print(f"photo served: {image.size}, {len(served.content) / 1e6:.2f} MB, diff {diff:.2f}")
            ig = token.ig_user_id
            single = client.post(f"{ig}/media", data={"image_url": best["source"]})
            containers["single photo"] = str(single["id"])
            child = {"image_url": best["source"], "is_carousel_item": "true"}
            containers["carousel photo"] = str(client.post(f"{ig}/media", data=child)["id"])
            report(client, containers)
            report(client, upload_clips(client, ig, clips))
        except Exception as exc:
            print("stopped:", type(exc).__name__, str(exc)[:300])
        finally:
            if photo_id:
                gone = http.delete(f"{base}/{photo_id}", headers=auth).json()
                print("hidden photo deleted:", bool(gone.get("success")))
                left = http.get(f"{base}/{photo_id}", headers=auth, params={"fields": "id"}).json()
                print("still there:", "id" in left)
            client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
