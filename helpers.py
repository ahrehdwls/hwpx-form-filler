"""Pure helper functions for hwpx-form-filler (no MCP tools here).

Kept apart so they can be unit-tested without a running server.
"""
from __future__ import annotations

import datetime as _dt
from decimal import Decimal, ROUND_FLOOR

import holidays as _holidays

_SINO = ["", "일", "이", "삼", "사", "오", "육", "칠", "팔", "구"]
_UNITS = ["", "십", "백", "천"]
_GROUPS = ["", "만", "억", "조"]


def _four_digits_to_korean(n: int) -> str:
    out = []
    for pos in range(3, -1, -1):
        d = (n // (10 ** pos)) % 10
        if d:
            out.append(_SINO[d] + _UNITS[pos])
    return "".join(out)


def _number_to_korean(n: int) -> str:
    if n == 0:
        return "영"
    parts = []
    g = 0
    while n > 0:
        four = n % 10000
        if four:
            parts.append(_four_digits_to_korean(four) + _GROUPS[g])
        n //= 10000
        g += 1
    return "".join(reversed(parts))


def _normalize_phone(phone: str) -> str:
    digits = "".join(ch for ch in str(phone) if ch.isdigit())
    if digits.startswith("82"):
        digits = "0" + digits[2:]
    return digits


def _is_syllable(ch: str) -> bool:
    return 0xAC00 <= ord(ch) <= 0xD7A3


# ---------- 한국 공휴일·영업일 ----------
_WEEKDAY_KO = ["월", "화", "수", "목", "금", "토", "일"]
_NAME_FIX = {
    "신정연휴": "1월 1일(새해)",
    "삼일절": "3·1절",
    "기독탄신일": "기독탄신일(크리스마스)",
    "지방선거일": "전국동시지방선거일",
    "부처님오신날": "부처님 오신 날",
}
_CAL_CACHE: dict[int, dict[_dt.date, tuple[str, bool]]] = {}
_HOLIDAY_NOTE = (
    "「관공서의 공휴일에 관한 규정」(2026-05-01 시행: 노동절·제헌절 공휴일 포함) 기준입니다. "
    "정부가 수시로 지정하는 임시공휴일은 반영되지 않을 수 있습니다."
)


def _holiday_map(year: int) -> dict[_dt.date, tuple[str, bool]]:
    if year not in _CAL_CACHE:
        cal = _holidays.SouthKorea(years=[year])
        m: dict[_dt.date, tuple[str, bool]] = {}
        for d, raw in cal.items():
            if d.year != year:
                continue
            is_sub = "대체" in raw
            base = raw.replace("대체 휴일", "").replace("대체공휴일", "").strip()
            base = _NAME_FIX.get(base, base)
            name = f"{base} 대체공휴일" if is_sub else base
            m[d] = (name, is_sub)
        _CAL_CACHE[year] = m
    return _CAL_CACHE[year]


def _parse_date(value: str) -> _dt.date:
    try:
        return _dt.date.fromisoformat(str(value).strip())
    except Exception as exc:  # noqa: BLE001
        raise ValueError("날짜는 YYYY-MM-DD 형식이어야 합니다 (예: 2026-12-25)") from exc


def _is_business(d: _dt.date) -> bool:
    if d.weekday() >= 5:
        return False
    if d.year < 1900 or d.year > 2100:
        raise ValueError("1900~2100년 사이 날짜만 지원합니다")
    return d not in _holiday_map(d.year)


def _floor_won(x: Decimal, unit: int = 1) -> Decimal:
    return (x / unit).to_integral_value(rounding=ROUND_FLOOR) * unit
