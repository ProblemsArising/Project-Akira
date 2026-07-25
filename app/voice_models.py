"""Discover and persist locally installed RVC voice models."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import Any

from app.paths import user_file_path
from config.settings import AppSettings, get_settings, update_settings

DEFAULT_VOICE_MODEL_ROOT = user_file_path("data/voice_models")


class VoiceModelError(RuntimeError):
    """Base error for voice-model discovery and selection."""


class VoiceModelNotFoundError(VoiceModelError):
    """Raised when a requested model does not exist in the managed directory."""


class VoiceModelValidationError(VoiceModelError):
    """Raised when a model identifier is unsafe or unusable."""


@dataclass(frozen=True, slots=True)
class VoiceModelInfo:
    """One local RVC model and its optional feature index."""

    id: str
    name: str
    filename: str
    model_path: str
    model_size_bytes: int
    index_path: str | None
    index_size_bytes: int | None
    active: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "filename": self.filename,
            "model_path": self.model_path,
            "model_size_bytes": self.model_size_bytes,
            "index_path": self.index_path,
            "index_size_bytes": self.index_size_bytes,
            "active": self.active,
        }


class VoiceModelStore:
    """Scan a writable directory for RVC ``.pth`` voice models."""

    def __init__(self, root: str | Path = DEFAULT_VOICE_MODEL_ROOT) -> None:
        self.root = Path(root).expanduser().resolve()
        self._lock = RLock()

    def ensure_directory(self) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        return self.root

    def list_models(self) -> list[VoiceModelInfo]:
        """Return every safe ``.pth`` file below the managed root."""

        with self._lock:
            root = self.ensure_directory()
            selected = self._selected_model_path()
            models: list[VoiceModelInfo] = []
            for model_path in sorted(
                root.rglob("*.pth"),
                key=lambda item: item.as_posix().casefold(),
            ):
                if not model_path.is_file() or model_path.is_symlink():
                    continue
                try:
                    resolved = model_path.resolve(strict=True)
                    resolved.relative_to(root)
                except (OSError, ValueError):
                    continue

                index_path = self._find_index(resolved)
                relative = resolved.relative_to(root).as_posix()
                models.append(
                    VoiceModelInfo(
                        id=relative,
                        name=_display_name(resolved, root),
                        filename=resolved.name,
                        model_path=str(resolved),
                        model_size_bytes=resolved.stat().st_size,
                        index_path=None if index_path is None else str(index_path),
                        index_size_bytes=(
                            None if index_path is None else index_path.stat().st_size
                        ),
                        active=selected is not None and resolved == selected,
                    )
                )
            return models

    def get(self, model_id: str) -> VoiceModelInfo:
        normalized = str(model_id).strip()
        if not normalized:
            raise VoiceModelValidationError("A voice model must be selected.")

        candidate_id = Path(normalized.replace("\\", "/"))
        if candidate_id.is_absolute() or ".." in candidate_id.parts:
            raise VoiceModelValidationError("Voice model ID must stay inside the model directory.")

        root = self.ensure_directory()
        candidate = (root / candidate_id).resolve()
        try:
            candidate.relative_to(root)
        except ValueError as error:
            raise VoiceModelValidationError(
                "Voice model ID must stay inside the model directory."
            ) from error

        if candidate.suffix.casefold() != ".pth" or not candidate.is_file():
            raise VoiceModelNotFoundError(f"Voice model was not found: {normalized}")
        if candidate.is_symlink():
            raise VoiceModelValidationError("Symbolic-link voice models are not supported.")

        for model in self.list_models():
            if model.id == candidate.relative_to(root).as_posix():
                return model
        raise VoiceModelNotFoundError(f"Voice model was not found: {normalized}")

    def select(
        self,
        model_id: str,
        *,
        enabled: bool = True,
        pitch_shift: int | None = None,
        output_gain: float | None = None,
    ) -> tuple[AppSettings, VoiceModelInfo]:
        """Persist the selected model and its user-facing conversion controls."""

        normalized_pitch: int | None = None
        if pitch_shift is not None:
            normalized_pitch = int(pitch_shift)
            if not -48 <= normalized_pitch <= 48:
                raise VoiceModelValidationError(
                    "Voice tune must be between -48 and 48 semitones."
                )

        normalized_gain: float | None = None
        if output_gain is not None:
            normalized_gain = float(output_gain)
            if not 0.0 <= normalized_gain <= 4.0:
                raise VoiceModelValidationError(
                    "Voice output gain must be between 0.0 and 4.0."
                )

        with self._lock:
            model = self.get(model_id)
            rvc_changes: dict[str, Any] = {
                "enabled": bool(enabled),
                "model_path": model.model_path,
                "index_path": model.index_path or "",
            }
            if normalized_pitch is not None:
                rvc_changes["pitch_shift"] = normalized_pitch
            if normalized_gain is not None:
                rvc_changes["output_gain"] = normalized_gain
            updated = update_settings({"rvc": rvc_changes})
            return updated, model

    def disable(self) -> AppSettings:
        """Disable conversion while preserving the last model selection."""

        return update_settings({"rvc": {"enabled": False}})

    def selected_id(self) -> str | None:
        selected = self._selected_model_path()
        if selected is None:
            return None
        try:
            return selected.relative_to(self.ensure_directory()).as_posix()
        except ValueError:
            return None

    def _selected_model_path(self) -> Path | None:
        raw = str(get_settings().rvc.model_path or "").strip()
        if not raw:
            return None
        try:
            return Path(raw).expanduser().resolve()
        except OSError:
            return None

    def _find_index(self, model_path: Path) -> Path | None:
        exact = model_path.with_suffix(".index")
        if exact.is_file() and not exact.is_symlink():
            return exact.resolve()

        indexes = [
            item.resolve()
            for item in model_path.parent.glob("*.index")
            if item.is_file() and not item.is_symlink()
        ]
        if len(indexes) == 1:
            return indexes[0]

        model_key = model_path.stem.casefold()
        related = [
            item
            for item in indexes
            if model_key in item.stem.casefold() or item.stem.casefold() in model_key
        ]
        return sorted(related, key=lambda item: item.name.casefold())[0] if related else None


def _display_name(model_path: Path, root: Path) -> str:
    label = model_path.stem.replace("_", " ").replace("-", " ").strip()
    name = " ".join(part for part in label.split() if part).title() or model_path.stem
    parent = model_path.parent.relative_to(root)
    if parent.parts:
        return f"{name} · {parent.as_posix()}"
    return name


_DEFAULT_STORE: VoiceModelStore | None = None
_DEFAULT_LOCK = RLock()


def get_voice_model_store() -> VoiceModelStore:
    global _DEFAULT_STORE
    with _DEFAULT_LOCK:
        if _DEFAULT_STORE is None or _DEFAULT_STORE.root != Path(DEFAULT_VOICE_MODEL_ROOT).resolve():
            _DEFAULT_STORE = VoiceModelStore()
        return _DEFAULT_STORE
