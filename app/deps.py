"""身份与租户上下文。会员鉴权由会员账号工单提供，本单用请求头接口桩。"""
from __future__ import annotations

from fastapi import Header, HTTPException


def current_member_id(x_member_id: str | None = Header(default=None, alias="X-Member-Id")) -> str:
    if not x_member_id or not x_member_id.strip():
        raise HTTPException(status_code=401, detail="member identity required")
    value = x_member_id.strip()
    if len(value) > 64:
        raise HTTPException(status_code=401, detail="member identity invalid")
    return value


def current_site_id(x_site_id: str | None = Header(default=None, alias="X-Site-Id")) -> str | None:
    if not x_site_id or not x_site_id.strip():
        return None
    return x_site_id.strip()
