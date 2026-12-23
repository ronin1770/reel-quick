"""Validated snapshot for the single-asset wizard render."""
from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field


class WizardLayer(BaseModel):
    text: str = Field(max_length=300)
    fontFamily: Literal['FreeSans', 'FreeSerif', 'FreeMono', 'DejaVuSans', 'DejaVuSerif']
    fontSize: int = Field(ge=8, le=64)
    fontColor: Literal['#FFFFFF', '#000000', '#FFFF00', '#FF0000', '#00FFFF']
    start: float
    end: float
    yPercent: float = Field(ge=0, le=100)


class WizardGenerate(BaseModel):
    asset_id: str
    hookTitle: WizardLayer
    hookDescription: WizardLayer
    watermark: WizardLayer
    noise_reduction: bool = False
    engine: Literal['deepfilternet'] = 'deepfilternet'
