"""Contract shared by offline audio engines."""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path


class DenoiseEngine(ABC):
    name: str
    version: str
    model_version: str | None = None
    supported_presets = frozenset({"light", "standard", "strong"})

    @abstractmethod
    def process(self, source: Path, target: Path, preset: str, *, timeout: int, threads: int) -> None:
        """Write denoised PCM WAV from a source PCM WAV."""
