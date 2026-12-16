"""Local screen capture, optional OCR, and optional accessibility snapshots."""

from __future__ import annotations

import hashlib
import os
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Callable

import config

from .store import Evidence, EvidenceStore


class PerceptionUnavailable(RuntimeError):
    """Raised when an explicitly requested local perception dependency is absent."""


class PerceptionService:
    def __init__(
        self,
        store: EvidenceStore | None = None,
        *,
        capture_fn: Callable[[], Any] | None = None,
        ocr_fn: Callable[[Path], str] | None = None,
        accessibility_fn: Callable[[int], dict[str, Any]] | None = None,
    ) -> None:
        self.store = store or EvidenceStore()
        self.capture_fn = capture_fn
        self.ocr_fn = ocr_fn
        self.accessibility_fn = accessibility_fn

    @property
    def capture_root(self) -> Path:
        root = Path(
            getattr(
                config, "PERCEPTION_SCREENSHOT_DIR", os.path.join(config.DATA_DIR, "screenshots")
            )
        ).resolve()
        root.mkdir(parents=True, exist_ok=True)
        return root

    def capture_screen(
        self,
        *,
        session_id: str,
        client_identity: str,
        task_id: str | None = None,
    ) -> Evidence:
        capture = self.capture_fn or self._capture_with_pyautogui
        try:
            image = capture()
        except PerceptionUnavailable:
            raise
        except Exception as exc:
            raise PerceptionUnavailable("Screen capture failed") from exc

        destination = self.capture_root / f"capture-{uuid.uuid4().hex}.png"
        temporary = destination.with_suffix(".tmp")
        try:
            image.save(temporary, format="PNG")
            size_bytes = temporary.stat().st_size
            if size_bytes > getattr(config, "PERCEPTION_MAX_IMAGE_BYTES", 10 * 1024 * 1024):
                temporary.unlink(missing_ok=True)
                raise PerceptionUnavailable("Screen capture exceeds the configured size limit")
            os.replace(temporary, destination)
        except PerceptionUnavailable:
            raise
        except Exception as exc:
            temporary.unlink(missing_ok=True)
            raise PerceptionUnavailable("Screen capture could not be saved") from exc

        width, height = getattr(image, "size", (None, None))
        return self.store.record(
            kind="screen_capture",
            session_id=session_id,
            task_id=task_id,
            client_identity=client_identity,
            status="captured",
            artifact_path=str(destination),
            sha256=self._sha256(destination),
            metadata={"bytes": size_bytes, "width": width, "height": height},
        )

    def extract_ocr(self, evidence: Evidence) -> str:
        path = self._safe_capture_path(evidence)
        if evidence.sha256 and self._sha256(path) != evidence.sha256:
            raise ValueError("capture_artifact_integrity_mismatch")
        ocr = self.ocr_fn or self._ocr_with_tesseract
        try:
            text = ocr(path)
        except PerceptionUnavailable:
            raise
        except Exception as exc:
            raise PerceptionUnavailable("OCR failed") from exc
        return str(text).strip()[: getattr(config, "PERCEPTION_MAX_OCR_CHARS", 4_000)]

    def accessibility_snapshot(
        self,
        *,
        session_id: str,
        client_identity: str,
        task_id: str | None = None,
    ) -> tuple[Evidence, dict[str, Any]]:
        provider = self.accessibility_fn or self._accessibility_with_uiautomation
        max_nodes = getattr(config, "PERCEPTION_ACCESSIBILITY_MAX_NODES", 100)
        try:
            snapshot = provider(max_nodes)
        except PerceptionUnavailable:
            raise
        except Exception as exc:
            raise PerceptionUnavailable("Accessibility snapshot failed") from exc
        encoded = repr(snapshot).encode("utf-8", errors="replace")
        evidence = self.store.record(
            kind="accessibility_snapshot",
            session_id=session_id,
            task_id=task_id,
            client_identity=client_identity,
            status="captured",
            sha256=hashlib.sha256(encoded).hexdigest(),
            metadata={"bytes": len(encoded), "node_count": len(snapshot.get("nodes", []))},
        )
        return evidence, snapshot

    def _safe_capture_path(self, evidence: Evidence) -> Path:
        if evidence.kind != "screen_capture" or not evidence.artifact_path:
            raise ValueError("evidence_is_not_a_screen_capture")
        path = Path(evidence.artifact_path).resolve()
        try:
            path.relative_to(self.capture_root)
        except ValueError as exc:
            raise ValueError("capture_path_outside_configured_root") from exc
        if not path.is_file():
            raise FileNotFoundError("capture_artifact_missing")
        return path

    @staticmethod
    def _capture_with_pyautogui():
        try:
            import pyautogui
        except Exception as exc:
            raise PerceptionUnavailable(
                "pyautogui is not available for local screen capture"
            ) from exc
        return pyautogui.screenshot()

    @staticmethod
    def _ocr_with_tesseract(path: Path) -> str:
        try:
            import pytesseract
            from PIL import Image
        except Exception as exc:
            raise PerceptionUnavailable(
                "Install pytesseract and Tesseract OCR to enable OCR"
            ) from exc
        with Image.open(path) as image:
            return pytesseract.image_to_string(image)

    @staticmethod
    def _accessibility_with_uiautomation(max_nodes: int) -> dict[str, Any]:
        if os.name != "nt":
            raise PerceptionUnavailable("Windows accessibility is available only on Windows")
        try:
            import uiautomation as auto
        except Exception as exc:
            raise PerceptionUnavailable(
                "Install uiautomation to enable accessibility snapshots"
            ) from exc

        root = auto.GetForegroundControl()
        if root is None:
            return {"nodes": [], "truncated": False}
        nodes: list[dict[str, str]] = []
        pending = deque([root])
        while pending and len(nodes) < max_nodes:
            control = pending.popleft()
            try:
                nodes.append(
                    {
                        "name": str(getattr(control, "Name", ""))[:160],
                        "type": str(getattr(control, "ControlTypeName", ""))[:80],
                        "automation_id": str(getattr(control, "AutomationId", ""))[:80],
                    }
                )
                pending.extend(list(control.GetChildren())[: max_nodes - len(nodes)])
            except Exception:
                continue
        return {"nodes": nodes, "truncated": bool(pending)}

    @staticmethod
    def _sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as artifact:
            for chunk in iter(lambda: artifact.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
