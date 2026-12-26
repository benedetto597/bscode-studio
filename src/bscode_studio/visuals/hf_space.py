"""Generate pictures and short clips through public Hugging Face Spaces."""

from __future__ import annotations

import logging
import random
import shutil
import tempfile
from pathlib import Path
from typing import Any

from bscode_studio.visuals.spec import QuotaExhausted, VisualError

log = logging.getLogger(__name__)

# Seen in answers: "exceeded your GPU quota" and "exceeded your ZeroGPU runs limit".
_QUOTA_MARKERS = ("quota", "runs limit")

_MAX_SEED = 2_147_483_647


def _default_client(
    space: str, *, token: str | None = None, download_files: str, verbose: bool = False
) -> Any:
    from gradio_client import Client

    return Client(
        space,
        token=token,
        download_files=download_files,
        verbose=verbose,
        analytics_enabled=False,
    )


def _handle_file(path: Path) -> Any:
    from gradio_client import handle_file

    return handle_file(str(path))


def _redact(text: str, token: str | None) -> str:
    return text.replace(token, "***") if token else text


def _extract_path(raw: Any, tmp_dir: Path) -> Path:
    item = raw[0] if isinstance(raw, (tuple, list)) and raw else raw
    if isinstance(item, dict):
        item = item.get("path") or item.get("video")
        if isinstance(item, dict):
            item = item.get("path")
    if not isinstance(item, (str, Path)) or not str(item).strip():
        raise VisualError("Hugging Face devolvió una respuesta inesperada.")
    root = tmp_dir.resolve()
    try:
        path = Path(item).resolve()
    except OSError:
        raise VisualError("Hugging Face devolvió una respuesta inesperada.") from None
    if not path.is_relative_to(root) or not path.is_file():
        raise VisualError("Hugging Face devolvió una respuesta inesperada.")
    return path


class HuggingFaceSpaces:
    """Calls public Gradio Spaces with keyword inputs and cleans up every download."""

    def __init__(
        self,
        image_space: str,
        clip_space: str,
        token: str | None = None,
        *,
        timeout: int = 300,
        client_factory=None,
    ) -> None:
        self.image_space = image_space
        self.clip_space = clip_space
        self.token = token
        self.timeout = timeout
        self.client_factory = client_factory or _default_client

    def _run(self, space: str, api_name: str, inputs: dict[str, Any], out: Path) -> Path:
        with tempfile.TemporaryDirectory(prefix="bscode-hf-", ignore_cleanup_errors=True) as tmp:
            client = None
            try:
                client = self.client_factory(
                    space, token=self.token, download_files=tmp, verbose=False
                )
                raw = client.submit(api_name=api_name, **inputs).result(timeout=self.timeout)
            except VisualError:
                raise
            except Exception as exc:
                msg = _redact(str(exc), self.token)
                log.warning("HF space %s failed (%s): %s", space, type(exc).__name__, msg)
                if any(marker in msg.lower() for marker in _QUOTA_MARKERS):
                    raise QuotaExhausted(
                        "Hugging Face ya no tiene cuota gratuita por hoy."
                        if self.token
                        else "Hugging Face ya no tiene cuota gratuita por hoy. "
                        "Con una cuenta gratis da más."
                    ) from None
                raise VisualError("Hugging Face no respondió.") from None
            finally:  # each client keeps a thread and a connection open until it is closed
                close = getattr(client, "close", None)
                if callable(close):
                    close()

            src = _extract_path(raw, Path(tmp))
            out = Path(out)
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, out)
            return out

    def image(self, prompt: str, out: Path) -> Path:
        return self._run(
            self.image_space,
            "/infer",
            {
                "prompt": prompt,
                "seed": random.randint(0, _MAX_SEED),
                "randomize_seed": False,
                "width": 768,
                "height": 1344,
                "num_inference_steps": 4,
            },
            out,
        )

    def clip(self, image: Path, prompt: str, out: Path) -> Path:
        try:
            input_image = _handle_file(image)
        except Exception as exc:
            log.warning("HF clip input failed (%s)", type(exc).__name__)
            raise VisualError("Hugging Face no respondió.") from None
        return self._run(
            self.clip_space,
            "/generate_video",
            {
                "input_image": input_image,
                "prompt": prompt,
                "steps": 4,
                "duration_seconds": 3.5,
                "seed": random.randint(0, _MAX_SEED),
                "randomize_seed": False,
            },
            out,
        )
