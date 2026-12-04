"""响应模型：两个接口返回体同构。"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class LikeState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    liked: bool
    like_count: int
