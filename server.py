"""hwpx-form-filler — HWPX 양식 자동 채우기 MCP 서버.

로컬(stdio)과 호스팅(streamable-http) 모두 지원.
- 로컬 도구: 파일 경로로 받아 새 파일로 저장 (analyze_form, fill_fields, fill_cells, read_text)
- 호스팅 도구: hwpx를 base64로 받아 채운 hwpx를 base64로 돌려줌 (analyze_form_packed, fill_form_packed)

문서 조작은 순수 파이썬 라이브러리 python-hwpx가 한다(호스팅 환경에 네이티브 의존성 없음).
"""
from __future__ import annotations

import base64
import datetime as _dt
import os
import tempfile
from pathlib import Path
from typing import Any

import holidays as _holidays
from hwpx import HwpxDocument
from mcp.server.mcpserver import MCPServer

server = MCPServer(
    "hwpx-form-filler",
    instructions=(
        "한글(HWPX) 양식을 채워 주는 서버입니다. 먼저 analyze_form으로 양식의 누름틀과 "
        "표 구조를 읽고, fill_fields로 누름틀을, fill_cells로 표의 빈 칸을 채우세요. "
        "결과는 read_text로 확인할 수 있습니다. 파일을 직접 못 주고 내용만 있다면 "
        "analyze_form_packed / fill_form_packed에 hwpx를 base64로 넘기세요. "
        "서류 작성에 쓰이는 도우미 도구도 있습니다: amount_to_korean(금액 한글 표기), "
        "check_business_number(사업자등록번호 검증), format_phone_number(전화번호 정리), "
        "korean_holidays(한국 공휴일 목록), korean_business_day(영업일 계산), "
        "korean_age(만 나이·연 나이·세는나이 계산), romanize_korean(한글 로마자 표기)."
    ),
)


def _require_file(path: str) -> Path:
    p = Path(path).expanduser()
    if not p.is_file():
        raise ValueError(f"파일이 없습니다: {path}")
    if p.suffix.lower() != ".hwpx":
        raise ValueError("HWPX 파일(.hwpx)만 다룹니다")
    return p


def _default_output(src: Path, suffix: str) -> Path:
    return src.with_name(f"{src.stem}{suffix}{src.suffix}")


# ---------- 핵심 동작 ----------

def _analyze(src: Path) -> dict[str, Any]:
    with HwpxDocument.open(str(src)) as doc:
        fields = [
            {
                "name": f.name,
                "guide": f.prompt or "",
                "value": "" if f.is_placeholder else (f.value or ""),
            }
            for f in doc.fields.all
        ]
        out_tables = []
        blank_cells = []
        for ti, t in enumerate(doc.tables.all):
            rows = t.rows
            grid: dict[tuple[int, int], str] = {}
            cells_out = []
            for r in rows:
                for c in r.cells:
                    addr = c.address
                    rr, cc = int(addr[0]), int(addr[1])
                    text = c.text or ""
                    grid[(rr, cc)] = text
                    cells_out.append({"row": rr, "col": cc, "text": text})
            for (rr, cc), text in sorted(grid.items()):
                if text.strip():
                    continue
                hint: dict[str, str] = {}
                left = grid.get((rr, cc - 1))
                above = grid.get((rr - 1, cc))
                if left and left.strip():
                    hint["label_left"] = left.strip()
                if above and above.strip():
                    hint["label_above"] = above.strip()
                if hint:
                    blank_cells.append({"table": ti, "row": rr, "col": cc, **hint})
            out_tables.append(
                {
                    "index": ti,
                    "rows": t.row_count,
                    "cols": t.column_count,
                    "cells": cells_out,
                }
            )
    counts: dict[str, int] = {}
    for f in fields:
        counts[f["name"]] = counts.get(f["name"], 0) + 1
    duplicates = [{"name": n, "count": c} for n, c in counts.items() if c > 1]
    return {"fields": fields, "tables": out_tables, "blank_cells": blank_cells,
            "duplicate_fields": duplicates,
            "note": ("같은 이름의 누름틀이 여러 개 있습니다: " + ", ".join(f"{d['name']}×{d['count']}" for d in duplicates)
                     + ". fill_fields는 그 이름의 누름틀을 모두 같은 값으로 채웁니다.") if duplicates else ""}


def _fill_fields(src: Path, values: dict[str, str], out: Path) -> dict[str, Any]:
    with HwpxDocument.open(str(src)) as doc:
        slots = [(i, f.name) for i, f in enumerate(doc.fields.all)]
        counts: dict[str, int] = {}
        for _, n in slots:
            counts[n] = counts.get(n, 0) + 1
        known = set(counts)
        present = {k: str(v) for k, v in values.items() if k in known}
        not_found = [k for k in values if k not in known]
        duplicates = [{"name": n, "count": c} for n, c in counts.items() if c > 1]
        for i, n in slots:
            if n in present:
                doc.fields.fill(present[n], index=i)
        doc.save(str(out))
    # 다시 읽어 확인 — 같은 이름이 여러 개면 전부 같은 값이어야 통과
    with HwpxDocument.open(str(out)) as d2:
        seen: dict[str, list[str]] = {}
        for f in d2.fields.all:
            seen.setdefault(f.name, []).append("" if f.is_placeholder else (f.value or ""))
    verified = {
        k: (len(seen.get(k, [])) == counts.get(k, 0) and all(x == v for x in seen.get(k, [])))
        for k, v in present.items()
    }
    failed = [k for k, ok in verified.items() if not ok]
    msg = "모든 값이 문서에 들어간 것을 다시 읽어 확인했습니다." if not failed else (
        "다시 읽어 보니 다음 필드의 값이 들어가지 않았습니다: " + ", ".join(failed)
    )
    if duplicates:
        msg += " 같은 이름의 누름틀이 여러 개여서 모두 같은 값으로 채웠습니다: " + ", ".join(
            f"{d['name']}×{d['count']}" for d in duplicates
        )
    return {
        "output": str(out),
        "ok": not failed,
        "filled": [{"name": k, "value": v} for k, v in present.items()],
        "notFound": not_found,
        "verified": verified,
        "failed": failed,
        "duplicateFields": duplicates,
        "message": msg,
    }


def _fill_cells(src: Path, edits: list[dict[str, Any]], final: Path) -> dict[str, Any]:
    with HwpxDocument.open(str(src)) as doc:
        tables = doc.tables.all
        for e in edits:
            ti, rr, cc = int(e["table"]), int(e["row"]), int(e["col"])
            if not (0 <= ti < len(tables)):
                raise ValueError(f"표 {ti}가 없습니다 (표 {len(tables)}개)")
            tables[ti].set_cell_text(rr, cc, str(e["value"]))
        doc.save(str(final))
    return {"output": str(final), "edits": edits}


def _read_text(src: Path) -> dict[str, Any]:
    with HwpxDocument.open(str(src)) as doc:
        text = doc.text.plain()
    return {"text": text if isinstance(text, str) else str(text)}


# ---------- 로컬(경로) 도구 ----------

@server.tool()
def analyze_form(file_path: str) -> dict[str, Any]:
    """양식의 누름틀(필드) 목록과 표 구조를 한 번에 읽는다.

    Returns:
        fields: [{name, guide, value}] — 누름틀 이름·안내문·현재 값
        tables: [{index, rows, cols, cells:[{row, col, text}]}] — 표 텍스트
        blank_cells: [{table, row, col, label_left | label_above}] — 채울 만한 빈 칸과 옆 라벨
    """
    return _analyze(_require_file(file_path))


@server.tool()
def fill_fields(file_path: str, values: dict[str, str], output_path: str | None = None) -> dict[str, Any]:
    """누름틀(필드)에 이름→값으로 채운다. 원본은 그대로 두고 새 파일을 만든다.

    Args:
        file_path: 빈 양식 파일(.hwpx)
        values: {"필드이름": "값"} — analyze_form의 fields[].name을 키로
        output_path: 저장 경로(생략 시 '<이름>_filled.hwpx')
    """
    src = _require_file(file_path)
    out = Path(output_path).expanduser() if output_path else _default_output(src, "_filled")
    return _fill_fields(src, values, out)


@server.tool()
def fill_cells(file_path: str, edits: list[dict[str, Any]], output_path: str | None = None) -> dict[str, Any]:
    """표의 칸에 값을 쓴다. 좌표는 analyze_form 기준(0부터).

    Args:
        file_path: 양식 파일
        edits: [{"table": 0, "row": 1, "col": 1, "value": "값"}, ...]
        output_path: 저장 경로(생략 시 '<이름>_filled.hwpx')
    """
    src = _require_file(file_path)
    final = Path(output_path).expanduser() if output_path else _default_output(src, "_filled")
    return _fill_cells(src, edits, final)


@server.tool()
def read_text(file_path: str) -> dict[str, Any]:
    """문서 본문을 텍스트로 뽑는다(채움 결과 확인용)."""
    return _read_text(_require_file(file_path))


# ---------- 호스팅(base64) 도구 ----------

def _decode_hwpx(hwpx_base64: str, tmp: Path) -> Path:
    raw = base64.b64decode(hwpx_base64, validate=True)
    src = tmp / "input.hwpx"
    src.write_bytes(raw)
    return src


@server.tool()
def analyze_form_packed(hwpx_base64: str) -> dict[str, Any]:
    """hwpx 파일 내용(base64)을 받아 누름틀·표·빈 칸 구조를 읽는다. (호스팅용)"""
    try:
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            src = _decode_hwpx(hwpx_base64, tmp)
            return _analyze(src)
    except Exception as exc:  # 호스팅에서 원인을 볼 수 있게 메시지를 그대로 돌려줌
        return {"error": f"{type(exc).__name__}: {exc}"}


@server.tool()
def fill_form_packed(
    hwpx_base64: str,
    fields: dict[str, str] | None = None,
    cells: list[dict[str, Any]] | None = None,
    include_text: bool = False,
) -> dict[str, Any]:
    """hwpx(base64)를 받아 누름틀과 표 칸을 채워 hwpx(base64)로 돌려준다. (호스팅용)

    Args:
        hwpx_base64: 빈 양식 파일 내용
        fields: {"필드이름": "값"} — 누름틀에 넣을 값
        cells: [{"table":0,"row":1,"col":1,"value":"값"}] — 표 칸에 넣을 값
        include_text: true면 채운 문서의 본문 텍스트도 같이 돌려줌
    """
    if not fields and not cells:
        return {"error": "fields 또는 cells 중 하나는 있어야 합니다"}
    try:
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            src = _decode_hwpx(hwpx_base64, tmp)
            cur = src
            report: dict[str, Any] = {}
            if fields:
                step1 = tmp / "s1.hwpx"
                report["fields"] = _fill_fields(cur, fields, step1)
                cur = step1
            if cells:
                step2 = tmp / "s2.hwpx"
                report["cells"] = _fill_cells(cur, cells, step2)
                cur = step2
            out = base64.b64encode(cur.read_bytes()).decode("ascii")
            ok_all = True
            if "fields" in report:
                ok_all = ok_all and bool(report["fields"].get("ok", True))
            result: dict[str, Any] = {"hwpx_base64": out, "report": report, "ok": ok_all}
            if "fields" in report and not report["fields"].get("ok", True):
                result["message"] = report["fields"].get("message", "")
            if include_text:
                result["text"] = _read_text(cur)["text"]
            return result
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


# ---------- 한글 서류 도우미 도구 ----------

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


@server.tool()
def amount_to_korean(amount: int) -> dict[str, Any]:
    """원 단위 금액(정수)을 한글 표기로 바꾼다 — 계약서·세금계산서·영수증용.

    Returns:
        amount: 원래 정수
        formatted: 쉼표 표기("1,234,567")
        korean: "일백이십삼만사천오백육십칠"
        formal: "일금 일백이십삼만사천오백육십칠원정" (공식 문서용)
    """
    if isinstance(amount, bool) or not isinstance(amount, int):
        raise ValueError("amount는 원 단위 정수여야 합니다")
    if amount < 0:
        raise ValueError("금액은 0 이상이어야 합니다")
    if amount >= 10 ** 16:
        raise ValueError("1경(10^16) 미만 금액만 지원합니다")
    words = _number_to_korean(amount)
    return {
        "amount": amount,
        "formatted": f"{amount:,}",
        "korean": words,
        "formal": f"일금 {words}원정",
    }


@server.tool()
def check_business_number(business_number: str) -> dict[str, Any]:
    """한국 사업자등록번호의 형식과 체크섬(검증번호)을 확인한다.

    Args:
        business_number: "120-86-00746" 또는 "1208600746"

    Returns:
        valid: 형식과 체크섬이 맞는지
        normalized: "120-86-00746" 형태로 정리한 값
        checksum_ok: 체크섬 일치 여부
        note: 실제 등록 여부는 국세청 사업자등록정보 API로 확인해야 한다는 안내
    """
    digits = "".join(ch for ch in str(business_number) if ch.isdigit())
    if len(digits) != 10:
        return {
            "valid": False,
            "normalized": None,
            "checksum_ok": False,
            "reason": f"사업자등록번호는 숫자 10자리여야 합니다(입력 {len(digits)}자리)",
        }
    w = [1, 3, 7, 1, 3, 7, 1, 3, 7]
    s = sum(int(digits[i]) * w[i] for i in range(9))
    s += (int(digits[8]) * 5) // 10
    check = (10 - s % 10) % 10
    ok = check == int(digits[9])
    out: dict[str, Any] = {
        "valid": ok,
        "normalized": f"{digits[:3]}-{digits[3:5]}-{digits[5:]}",
        "checksum_ok": ok,
        "note": "형식·체크섬만 확인합니다. 실제 등록·휴폐업 여부는 국세청 사업자등록정보 API로 확인하세요.",
    }
    if not ok:
        out["reason"] = f"체크섬 불일치(기대 숫자 {check}, 입력 숫자 {digits[9]})"
    return out


def _normalize_phone(phone: str) -> str:
    digits = "".join(ch for ch in str(phone) if ch.isdigit())
    if digits.startswith("82"):
        digits = "0" + digits[2:]
    return digits


@server.tool()
def format_phone_number(phone: str) -> dict[str, Any]:
    """한국 전화번호를 하이픈 형식으로 정리하고 종류·유효성을 알려 준다.

    Args:
        phone: "01012345678", "010-1234-5678", "+82 10-1234-5678", "02-123-4567" 등

    Returns:
        valid, type(휴대폰/서울/지역/대표번호), formatted, normalized
    """
    d = _normalize_phone(phone)
    # 휴대폰: 010은 11자리(010 + 4 + 4), 옛 번호(011·016·017·018·019)는 10자리
    if d.startswith(("010",)):
        if len(d) == 11:
            return {"valid": True, "type": "휴대폰", "formatted": f"{d[:3]}-{d[3:7]}-{d[7:]}", "normalized": d}
    elif d.startswith(("011", "016", "017", "018", "019")):
        if len(d) == 10:
            return {"valid": True, "type": "휴대폰", "formatted": f"{d[:3]}-{d[3:6]}-{d[6:]}", "normalized": d}
        if len(d) == 11:
            return {"valid": True, "type": "휴대폰", "formatted": f"{d[:3]}-{d[3:7]}-{d[7:]}", "normalized": d}
    elif d.startswith("02"):
        rest = d[2:]
        if len(rest) == 8:  # 02-1234-5678
            return {"valid": True, "type": "서울", "formatted": f"02-{rest[:4]}-{rest[4:]}", "normalized": d}
        if len(rest) == 7:  # 02-123-4567
            return {"valid": True, "type": "서울", "formatted": f"02-{rest[:3]}-{rest[3:]}", "normalized": d}
    if d.startswith("0") and len(d) == 11:
        # 지역번호(3자리) + 4 + 4
        return {"valid": True, "type": "지역", "formatted": f"{d[:3]}-{d[3:7]}-{d[7:]}", "normalized": d}
    if d.startswith("0") and len(d) == 10:
        # 지역번호(3자리) + 3 + 4
        return {"valid": True, "type": "지역", "formatted": f"{d[:3]}-{d[3:6]}-{d[6:]}", "normalized": d}
    if d.startswith("15") or d.startswith("16") or d.startswith("18"):
        if len(d) == 8:  # 1588-1234 등
            return {"valid": True, "type": "대표번호", "formatted": f"{d[:4]}-{d[4:]}", "normalized": d}
    return {"valid": False, "type": None, "formatted": None, "normalized": d, "reason": "한국 전화번호 형식이 아닙니다"}


# ---------- 한국어 텍스트 도구 ----------

_CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
_JUNG = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"
_JONG = [""] + list("ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ")
_JONG_INDEX = {j: i for i, j in enumerate(_JONG) if j}
_JUNG_INDEX = {j: i for i, j in enumerate(_JUNG)}
_CHO_INDEX = {j: i for i, j in enumerate(_CHO)}


def _is_syllable(ch: str) -> bool:
    return 0xAC00 <= ord(ch) <= 0xD7A3


@server.tool()
def korean_text_stats(text: str) -> dict[str, Any]:
    """한국어 글의 글자·단어·줄 수를 센다 — 분량 확인·보고서 작성용.

    Returns:
        chars_with_spaces, chars_without_spaces, words, lines, hangul_syllables, bytes_utf8
    """
    return {
        "chars_with_spaces": len(text),
        "chars_without_spaces": sum(1 for ch in text if not ch.isspace()),
        "words": len(text.split()),
        "lines": len(text.splitlines()), 
        "hangul_syllables": sum(1 for ch in text if _is_syllable(ch)),
        "bytes_utf8": len(text.encode("utf-8")),
    }


@server.tool()
def extract_choseong(text: str) -> dict[str, Any]:
    """한글 문자열에서 초성만 뽑는다 — 검색·재미 도구. 예: "한글 사랑" → "ㅎㄱ ㅅㄹ" (한글 아닌 글자는 그대로)."""
    out = []
    for ch in text:
        if _is_syllable(ch):
            out.append(_CHO[(ord(ch) - 0xAC00) // 588])
        else:
            out.append(ch)
    return {"text": text, "choseong": "".join(out)}


@server.tool()
def split_jamo(text: str) -> dict[str, Any]:
    """한글 음절을 호환 자모로 풀어 쓴다 — 검색 인덱싱·정렬·초성 검색용. 예: "한글" → "ㅎㅏㄴ ㄱㅡㄹ"."""
    out = []
    for ch in text:
        if _is_syllable(ch):
            code = ord(ch) - 0xAC00
            cho = code // 588
            jung = (code % 588) // 28
            jong = code % 28
            out.append(_CHO[cho] + _JUNG[jung] + _JONG[jong])
        else:
            out.append(ch)
    return {"text": text, "jamo": "".join(out)}


@server.tool()
def join_jamo(jamo: str) -> dict[str, Any]:
    """호환 자모를 한글 음절로 다시 모은다 — split_jamo의 역방향(간단한 규칙만 지원). 예: "ㅎㅏㄴ" → "한"."""
    out = []
    i = 0
    n = len(jamo)
    while i < n:
        c = jamo[i]
        if c in _CHO_INDEX and i + 1 < n and jamo[i + 1] in _JUNG_INDEX:
            cho = _CHO_INDEX[c]
            jung = _JUNG_INDEX[jamo[i + 1]]
            i += 2
            jong = 0
            if i < n and jamo[i] in _JONG_INDEX:
                # 다음 글자로도 읽힐 수 있으므로, 뒤에 모음이 오면 종성으로 쓰지 않는다
                nxt_is_vowel = (i + 1 < n and jamo[i + 1] in _JUNG_INDEX)
                if not nxt_is_vowel:
                    jong = _JONG_INDEX[jamo[i]]
                    i += 1
            out.append(chr(0xAC00 + cho * 588 + jung * 28 + jong))
        else:
            out.append(c)
            i += 1
    return {"jamo": jamo, "text": "".join(out)}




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


@server.tool()
def korean_holidays(year: int, weekday_only: bool = False) -> dict[str, Any]:
    """한국 공휴일 목록을 돌려준다 — 토·일과 겹친 공휴일과 대체공휴일을 포함.

    Args:
        year: 양력 연도 (예: 2026)
        weekday_only: True면 토·일과 겹친 날을 빼고 '평일 공휴일'만 돌려준다

    Returns:
        year, count, weekday_holiday_count, holidays: [{date, weekday, name, is_substitute, is_weekend}], note
    """
    if isinstance(year, bool) or not isinstance(year, int) or year < 1900 or year > 2100:
        raise ValueError("year는 1900~2100 사이 정수여야 합니다")
    rows = []
    weekday_count = 0
    for d in sorted(_holiday_map(year)):
        name, is_sub = _holiday_map(year)[d]
        weekend = d.weekday() >= 5
        if not weekend:
            weekday_count += 1
        if weekday_only and weekend:
            continue
        rows.append({
            "date": d.isoformat(),
            "weekday": _WEEKDAY_KO[d.weekday()],
            "name": name,
            "is_substitute": is_sub,
            "is_weekend": weekend,
        })
    return {
        "year": year,
        "count": len(rows),
        "weekday_holiday_count": weekday_count,
        "holidays": rows,
        "note": _HOLIDAY_NOTE,
    }


@server.tool()
def korean_business_day(date: str, offset_days: int = 0) -> dict[str, Any]:
    """날짜가 한국 영업일(평일이고 공휴일이 아님)인지 알려 주고, offset_days만큼 영업일을 더한 날짜를 계산한다.

    예: date="2026-12-24", offset_days=1 → 12월 25일(크리스마스)을 건너뛰고 2026-12-28.
    offset_days가 음수면 거꾸로 영업일을 센다.

    Args:
        date: 기준 날짜 (YYYY-MM-DD)
        offset_days: 더할 영업일 수 (0이면 그 날이 영업일인지만 확인)

    Returns:
        date, weekday, is_business_day, holiday (공휴일 이름 또는 null),
        result_date (offset_days가 0이 아니면 계산된 날짜), skipped (건너뛴 비영업일 목록)
    """
    d0 = _parse_date(date)
    if isinstance(offset_days, bool) or not isinstance(offset_days, int):
        raise ValueError("offset_days는 정수여야 합니다")
    if abs(offset_days) > 3660:
        raise ValueError("offset_days는 -3660~3660 사이여야 합니다")
    hmap = _holiday_map(d0.year)
    hol = hmap.get(d0)
    result = {
        "date": d0.isoformat(),
        "weekday": _WEEKDAY_KO[d0.weekday()],
        "is_business_day": _is_business(d0),
        "holiday": hol[0] if hol else None,
        "is_substitute": hol[1] if hol else False,
    }
    if offset_days == 0:
        return result
    step = 1 if offset_days > 0 else -1
    remaining = abs(offset_days)
    d = d0
    skipped: list[dict[str, str]] = []
    while remaining > 0:
        d = d + _dt.timedelta(days=step)
        if _is_business(d):
            remaining -= 1
        elif len(skipped) < 40:
            hm = _holiday_map(d.year).get(d)
            if hm:
                why = hm[0]
            elif d.weekday() >= 5:
                why = "주말"
            else:
                why = "휴무"
            skipped.append({"date": d.isoformat(), "reason": why})
    result["result_date"] = d.isoformat()
    result["result_weekday"] = _WEEKDAY_KO[d.weekday()]
    result["skipped"] = skipped
    result["note"] = _HOLIDAY_NOTE
    return result


# ---------- 만 나이 · 로마자 ----------

@server.tool()
def korean_age(birth_date: str, reference_date: str | None = None) -> dict[str, Any]:
    """생년월일로 만 나이·연 나이·세는나이와 다음 생일까지 남은 날을 계산한다.

    Args:
        birth_date: 생년월일 (YYYY-MM-DD)
        reference_date: 기준 날짜 (YYYY-MM-DD, 생략하면 오늘)

    Returns:
        international_age (만 나이), year_age (연 나이), korean_age (세는나이), korean_label (예: "만 36세"),
        next_birthday, days_to_next_birthday, birthday_this_year_passed
    """
    try:
        b = _dt.date.fromisoformat(birth_date.strip())
        r = _dt.date.fromisoformat(reference_date.strip()) if reference_date else _dt.date.today()
    except Exception:
        raise ValueError("날짜는 YYYY-MM-DD 형식이어야 합니다")
    if b > r:
        raise ValueError("생년월일이 기준 날짜보다 늦습니다")
    had = (r.month, r.day) >= (b.month, b.day)
    international = r.year - b.year - (0 if had else 1)
    year_age = r.year - b.year
    se = year_age + 1
    # 다음 생일
    def _bday(year: int) -> _dt.date:
        try:
            return _dt.date(year, b.month, b.day)
        except ValueError:  # 2월 29일생, 평년
            return _dt.date(year, 2, 28)
    nb = _bday(r.year)
    if nb < r:
        nb = _bday(r.year + 1)
    return {
        "birth_date": b.isoformat(),
        "reference_date": r.isoformat(),
        "international_age": international,
        "year_age": year_age,
        "korean_age": se,
        "korean_label": f"만 {international}세",
        "next_birthday": nb.isoformat(),
        "days_to_next_birthday": (nb - r).days,
        "birthday_this_year_passed": had,
        "note": "2023-06-28부터 법적 나이는 만 나이입니다. 2월 29일생의 평년 생일은 2월 28일로 계산합니다.",
    }


_RR_INITIAL = ["g", "kk", "n", "d", "tt", "r", "m", "b", "pp", "s", "ss", "", "j", "jj", "ch", "k", "t", "p", "h"]
_RR_MEDIAL = ["a", "ae", "ya", "yae", "eo", "e", "yeo", "ye", "o", "wa", "wae", "oe", "yo", "u", "wo", "we", "wi", "yu", "eu", "ui", "i"]
_RR_FINAL = ["", "k", "k", "ks", "n", "nj", "n", "t", "l", "k", "lm", "lb", "ls", "lt", "lp", "l", "m", "p", "ps", "t", "t", "ng", "t", "t", "k", "t", "p", "t"]
_RR_R_DROP_MEDIAL = {2, 3, 6, 7, 12, 17, 20}  # ㅑ ㅒ ㅕ ㅖ ㅛ ㅠ ㅣ 앞의 ㄹ은 탈락


@server.tool()
def romanize_korean(text: str, capitalize_words: bool = False) -> dict[str, Any]:
    """한글을 국어의 로마자 표기법으로 로마자 표기한다 (글자 단위 근사, 국어 병기 없음).

    Args:
        text: 한글 문자열 (한글이 아닌 글자는 그대로 둠)
        capitalize_words: True면 띄어쓰기로 나눈 각 단어의 첫 글자를 대문자로

    Returns:
        romanized, note (음운 변동·관용 표기 미반영 안내)
    """
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if 0xAC00 <= code <= 0xD7A3:
            idx = code - 0xAC00
            ini, med, fin = idx // 588, (idx % 588) // 28, idx % 28
            if ini == 5 and med in _RR_R_DROP_MEDIAL:
                lead = ""
            else:
                lead = _RR_INITIAL[ini]
            out.append(lead + _RR_MEDIAL[med] + _RR_FINAL[fin])
        else:
            out.append(ch)
    s = "".join(out)
    if capitalize_words:
        s = " ".join(w[:1].upper() + w[1:] for w in s.split(" "))
    return {
        "input": text,
        "romanized": s,
        "note": "국어의 로마자 표기법 표음을 글자 단위로 적용한 근사치입니다. 음운 변동(자음 동화·ㄴ 첨가 등)과 인명·기관의 관용 표기는 반영하지 않습니다.",
    }


if __name__ == "__main__":
    transport = os.environ.get("HWPX_MCP_TRANSPORT") or (
        "streamable-http" if os.environ.get("PORT") else "stdio"
    )
    if transport == "stdio":
        server.run("stdio")
    else:  # 호스팅(streamable-http)
        server.run(
            "streamable-http",
            host=os.environ.get("HOST", "0.0.0.0"),
            port=int(os.environ.get("PORT", "8000")),
            stateless_http=True,
            max_request_body_size=32 * 1024 * 1024,
        )
