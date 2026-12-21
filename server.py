"""hwpx-form-filler — HWPX 양식 자동 채우기 MCP 서버.

로컬(stdio)과 호스팅(streamable-http) 모두 지원.
- 로컬 도구: 파일 경로로 받아 새 파일로 저장 (analyze_form, fill_fields, fill_cells, read_text)
- 호스팅 도구: hwpx를 base64로 받아 채운 hwpx를 base64로 돌려줌 (analyze_form_packed, fill_form_packed)

문서 조작은 순수 파이썬 라이브러리 python-hwpx가 한다(호스팅 환경에 네이티브 의존성 없음).
"""
from __future__ import annotations

import base64
import csv as _csv
import datetime as _dt
import difflib
import hashlib
import io
import ipaddress
import json
import math
import os
import re
import socket
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from decimal import Decimal, ROUND_HALF_UP, ROUND_FLOOR
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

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
        "korean_age(만 나이·연 나이·세는나이 계산), romanize_korean(한글 로마자 표기), korean_lunar_solar(음력↔양력 변환). "
        "한글과 무관한 범용 도구도 있습니다: fetch_url(웹 페이지·PDF 본문 읽기), "
        "pdf_to_text(PDF base64 → 텍스트), check_domain(DNS·SPF·DMARC 확인), "
        "validate_email(이메일 형식·MX 점검), convert_timezone(시간대 변환), "
        "cron_next(크론 식 다음 실행 시각), hash_text(텍스트 해시·base64 지문). "
        "한국 금융 계산 도구도 있습니다: korean_vat(부가세 포함·별도 계산), "
        "korean_withholding_tax(원천세 3.3%·8.8%·15.4% 계산), url_metadata(페이지 메타·OG), "
        "json_to_csv(JSON 배열 → CSV), csv_to_json(CSV → JSON 목록), text_diff(두 텍스트 차이 비교), unit_convert(단위 변환: 길이·무게·부피·넓이·속도·데이터·온도), world_holidays(다른 나라 공휴일 목록, ISO 2자리 국가 코드), korean_lunar_solar(음력↔양력 변환, 간지), qr_code(텍스트·URL → QR 코드 SVG/PNG). "
        "fill_fields·fill_cells·fill_form_packed에 state_line='mark'를 주면 문서 끝에 날짜·회차가 있는 검증 기록 줄을 남기고, "
        "다음 회차에는 이력에 이어 갱신하며, 'clear'로 지울 수 있습니다."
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

_STATE_PREFIX = "hwpx-form-filler 검증 기록: "
_KST = ZoneInfo("Asia/Seoul")


def _state_line_text(doc) -> str:
    """문서에 남아 있는 hwpx-form-filler 상태 줄의 내용(접두어 제외). 없으면 ''."""
    for sec in doc.sections:
        for p in sec.paragraphs:
            t = p.text or ""
            if t.startswith(_STATE_PREFIX):
                return t[len(_STATE_PREFIX):].strip()
    return ""


_NOT_CHECKED_FIELDS = [
    "중첩 표(표 안의 표)는 분석·편집 대상이 아닙니다",
    "병합된 표 칸의 병합 기하는 검사하지 않습니다",
    "검증 기록 줄은 본문 끝 일반 문단이라 편집기가 지울 수 있습니다",
    "문서 렌더링·레이아웃(한글에서 열었을 때의 모양)은 검사하지 않습니다 — 값은 XML 재읽기로만 확인합니다",
]
_NOT_CHECKED_CELLS = [
    "중첩 표(표 안의 표)는 분석·편집 대상이 아닙니다",
    "병합된 표 칸의 병합 기하는 검사하지 않습니다",
    "표 칸 재읽기는 쓴 좌표를 그대로 다시 읽는 방식이라 표가 밀렸는지는 감지하지 못합니다",
    "검증 기록 줄은 본문 끝 일반 문단이라 편집기가 지울 수 있습니다",
    "문서 렌더링·레이아웃(한글에서 열었을 때의 모양)은 검사하지 않습니다 — 값은 XML 재읽기로만 확인합니다",
]
_NOT_CHECKED_ANALYZE = [
    "중첩 표(표 안의 표)는 목록에 나오지 않습니다",
    "병합된 표 칸의 병합 기하는 알려 주지 않습니다",
    "문서 렌더링·레이아웃(한글에서 열었을 때의 모양)은 검사하지 않습니다 — 값은 XML 재읽기로만 확인합니다",
]


def _apply_state_line(path: Path, mode: str, issues: list[str]) -> tuple[str, str]:
    """문서 끝에 검증 기록 줄을 남기거나(mark) 갱신하고, 지우거나(clear) 한다.

    기존 기록 줄이 있으면 지우고 이력에 이번 회차를 이어 붙인 새 줄로 바꾼다.
    mode가 'none'이면 파일을 건드리지 않고 ''를 돌려준다.
    """
    if mode not in ("none", "mark", "clear"):
        raise ValueError("state_line은 'none', 'mark', 'clear' 중 하나여야 합니다")
    if mode == "none":
        return "", ""
    with HwpxDocument.open(str(path)) as doc:
        old = _state_line_text(doc)
        removed = False
        for sec in doc.sections:
            for p in list(sec.paragraphs):
                if (p.text or "").startswith(_STATE_PREFIX):
                    sec.remove_paragraph(p)
                    removed = True
        if mode == "clear":
            if removed:
                doc.save(str(path))
            return "", old
        segments = [s for s in old.split(" · ") if s.strip()]
        n = len(segments) + 1
        stamp = _dt.datetime.now(_KST).strftime("%Y-%m-%d %H:%M")
        if issues:
            shown = ", ".join(issues[:12]) + (f" 외 {len(issues) - 12}건" if len(issues) > 12 else "")
            status = f"확인 필요 — {shown}"
        else:
            status = "모든 값 확인"
        line = _STATE_PREFIX + (old + " · " if old else "") + f"{stamp} {n}차: {status}"
        doc.add_paragraph(line)
        doc.save(str(path))
        return line[len(_STATE_PREFIX):], ""


def _analyze(src: Path) -> dict[str, Any]:
    with HwpxDocument.open(str(src)) as doc:
        state_line = _state_line_text(doc)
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
            "state_line": state_line,
            "notChecked": list(_NOT_CHECKED_ANALYZE),
            "note": ("같은 이름의 누름틀이 여러 개 있습니다: " + ", ".join(f"{d['name']}×{d['count']}" for d in duplicates)
                     + ". fill_fields는 그 이름의 누름틀을 모두 같은 값으로 채웁니다.") if duplicates else ""}


def _fill_fields(src: Path, values: dict[str, str], out: Path, state_line: str = "none") -> dict[str, Any]:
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
    issues = [f"{k}(값 불일치)" for k in failed] + [f"{k}(필드 없음)" for k in not_found]
    issues += [f"{d['name']}×{d['count']}(중복 이름 — 같은 값으로 채움)" for d in duplicates]
    line, cleared = _apply_state_line(out, state_line, issues)
    result = {
        "output": str(out),
        "ok": not failed,
        "filled": [{"name": k, "value": v} for k, v in present.items()],
        "notFound": not_found,
        "verified": verified,
        "failed": failed,
        "duplicateFields": duplicates,
        "message": msg,
        "notChecked": list(_NOT_CHECKED_FIELDS),
    }
    if state_line != "none":
        result["state_line"] = line
    if state_line == "clear":
        result["cleared"] = cleared
        result["cleared_held_by"] = "caller"
    return result


def _fill_cells(src: Path, edits: list[dict[str, Any]], final: Path, state_line: str = "none") -> dict[str, Any]:
    with HwpxDocument.open(str(src)) as doc:
        tables = doc.tables.all
        for e in edits:
            ti, rr, cc = int(e["table"]), int(e["row"]), int(e["col"])
            if not (0 <= ti < len(tables)):
                raise ValueError(f"표 {ti}가 없습니다 (표 {len(tables)}개)")
            tables[ti].set_cell_text(rr, cc, str(e["value"]))
        doc.save(str(final))
    # 다시 읽어 확인 — 저장한 파일을 새로 열어 각 칸의 글자를 보낸 값과 비교
    verified: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    with HwpxDocument.open(str(final)) as d2:
        t2 = d2.tables.all
        for e in edits:
            ti, rr, cc = int(e["table"]), int(e["row"]), int(e["col"])
            try:
                got = (t2[ti].cell(rr, cc).text or "").strip()
            except Exception as ex:
                got = f"<읽기 실패: {type(ex).__name__}>"
            want = str(e["value"]).strip()
            ok = got == want
            verified.append({"table": ti, "row": rr, "col": cc, "ok": ok})
            if not ok:
                failed.append({"table": ti, "row": rr, "col": cc, "expected": want, "read": got})
    msg = ("모든 표 칸의 값이 문서에 들어간 것을 다시 읽어 확인했습니다." if not failed else
           "다시 읽어 보니 다음 표 칸의 값이 들어가지 않았습니다: " + ", ".join(
               f"표 {f['table']} ({f['row']},{f['col']})" for f in failed))
    issues = [f"표 {f['table']} ({f['row']},{f['col']})(값 불일치)" for f in failed]
    line, cleared = _apply_state_line(final, state_line, issues)
    result = {"output": str(final), "ok": not failed, "edits": edits,
              "verified": verified, "failed": failed, "message": msg,
              "notChecked": list(_NOT_CHECKED_CELLS)}
    if state_line != "none":
        result["state_line"] = line
    if state_line == "clear":
        result["cleared"] = cleared
        result["cleared_held_by"] = "caller"
    return result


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
        state_line: 문서 끝에 남아 있는 hwpx-form-filler 검증 기록 줄(없으면 "")
    """
    return _analyze(_require_file(file_path))


@server.tool()
def fill_fields(file_path: str, values: dict[str, str], output_path: str | None = None,
                state_line: str = "none") -> dict[str, Any]:
    """누름틀(필드)에 이름→값으로 채운다. 원본은 그대로 두고 새 파일을 만든다.

    Args:
        file_path: 빈 양식 파일(.hwpx)
        values: {"필드이름": "값"} — analyze_form의 fields[].name을 키로
        output_path: 저장 경로(생략 시 '<이름>_filled.hwpx')
        state_line: "none"(기본, 그대로 둠) | "mark"(문서 끝에 날짜·회차가 있는 검증 기록 줄을 남기거나 이력에 이어 갱신) | "clear"(남아 있는 기록 줄을 지움)
    Returns:
        output, ok, filled, notFound, verified, failed, duplicateFields, message, (state_line을 쓰면 state_line)
    """
    src = _require_file(file_path)
    out = Path(output_path).expanduser() if output_path else _default_output(src, "_filled")
    return _fill_fields(src, values, out, state_line)


@server.tool()
def fill_cells(file_path: str, edits: list[dict[str, Any]], output_path: str | None = None,
               state_line: str = "none") -> dict[str, Any]:
    """표의 칸에 값을 쓰고, 저장한 파일을 다시 읽어 각 칸에 값이 들어갔는지 확인한다. 좌표는 analyze_form 기준(0부터).

    Args:
        file_path: 양식 파일
        edits: [{"table": 0, "row": 1, "col": 1, "value": "값"}, ...]
        output_path: 저장 경로(생략 시 '<이름>_filled.hwpx')
        state_line: "none"(기본) | "mark"(문서 끝 검증 기록 줄 남기기·갱신) | "clear"(기록 줄 지우기)
    Returns:
        output, ok, edits, verified: [{table, row, col, ok}], failed: [{table, row, col, expected, read}], message, (state_line을 쓰면 state_line)
    """
    src = _require_file(file_path)
    final = Path(output_path).expanduser() if output_path else _default_output(src, "_filled")
    return _fill_cells(src, edits, final, state_line)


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
    state_line: str = "none",
) -> dict[str, Any]:
    """hwpx(base64)를 받아 누름틀과 표 칸을 채워 hwpx(base64)로 돌려준다. (호스팅용)

    Args:
        hwpx_base64: 빈 양식 파일 내용
        fields: {"필드이름": "값"} — 누름틀에 넣을 값
        cells: [{"table":0,"row":1,"col":1,"value":"값"}] — 표 칸에 넣을 값
        include_text: true면 채운 문서의 본문 텍스트도 같이 돌려줌
        state_line: "none"(기본) | "mark"(문서 끝에 날짜·회차가 있는 검증 기록 줄을 남기거나 앞 회차 이력에 이어 갱신) | "clear"(기록 줄을 지움)
    Returns:
        hwpx_base64, report: {fields: {ok, verified, failed, message}, cells: {ok, verified, failed, message}},
        ok(모든 필드·칸이 재읽기 통과), message(실패 시), (state_line을 쓰면 state_line)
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
            ok_all = True
            msgs: list[str] = []
            issues: list[str] = []
            for part in ("fields", "cells"):
                if part in report and not report[part].get("ok", True):
                    ok_all = False
                    if report[part].get("message"):
                        msgs.append(report[part]["message"])
            if "fields" in report:
                issues += [f"{k}(값 불일치)" for k in report["fields"].get("failed", [])]
                issues += [f"{k}(필드 없음)" for k in report["fields"].get("notFound", [])]
                issues += [f"{d['name']}×{d['count']}(중복 이름 — 같은 값으로 채움)" for d in report["fields"].get("duplicateFields", [])]
            if "cells" in report:
                issues += [f"표 {f['table']} ({f['row']},{f['col']})(값 불일치)" for f in report["cells"].get("failed", [])]
            line, cleared = _apply_state_line(cur, state_line, issues)
            out = base64.b64encode(cur.read_bytes()).decode("ascii")
            nc = list(_NOT_CHECKED_FIELDS)
            for extra in _NOT_CHECKED_CELLS:
                if extra not in nc:
                    nc.append(extra)
            result: dict[str, Any] = {"hwpx_base64": out, "report": report, "ok": ok_all,
                                      "notChecked": nc}
            if msgs:
                result["message"] = " ".join(msgs)
            if state_line != "none":
                result["state_line"] = line
            if state_line == "clear":
                result["cleared"] = cleared
                result["cleared_held_by"] = "caller"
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
def world_holidays(country: str, year: int, weekday_only: bool = False) -> dict[str, Any]:
    """세계 여러 나라의 공휴일 목록을 돌려준다(ISO 2자리 국가 코드, 예: US, JP, DE).

    Args:
        country: ISO 3166-1 alpha-2 국가 코드 (KR은 korean_holidays 사용 권장)
        year: 양력 연도
        weekday_only: True면 토·일은 뺀다
    Returns:
        country, year, count, holidays: [{date, weekday, name}], note
    """
    code = (country or "").strip().upper()
    if isinstance(year, bool) or not isinstance(year, int) or year < 1900 or year > 2100:
        raise ValueError("year는 1900~2100 사이 정수여야 합니다")
    if code not in _holidays.list_supported_countries():
        return {"ok": False, "error": f"'{code}'는 지원하지 않는 국가 코드입니다. ISO 2자리 코드(US, JP, DE 등)를 쓰세요."}
    cal = _holidays.country_holidays(code, years=[year])
    rows = []
    for d, name in sorted(cal.items()):
        if weekday_only and d.weekday() >= 5:
            continue
        rows.append({"date": d.isoformat(), "weekday": _WEEKDAY_KO[d.weekday()], "name": name})
    return {"country": code, "year": year, "count": len(rows), "holidays": rows,
            "note": "이름은 라이브러리 원문(대개 영어)이며 나라마다 지방·종교 공휴일을 일부만 담습니다. 법정 공휴일 전체는 그 나라 공식 고시를 확인하세요."}


@server.tool()
def korean_lunar_solar(year: int, month: int, day: int, direction: str = "solar_to_lunar", intercalary: bool = False) -> dict[str, Any]:
    """한국 음력과 양력 날짜를 서로 바꾼다(한국천문연구원 음양력 계산 방식의 라이브러리, 1000~2050년).

    예: 2026-12-21 양력 → 음력 2026-11-13, 병오년 경자월 기사일.
    음력 윤달은 intercalary=True로 지정한다(2025년 윤6월 등).

    Args:
        year, month, day: 바꿀 날짜 (양력 또는 음력)
        direction: "solar_to_lunar"(양력→음력) 또는 "lunar_to_solar"(음력→양력)
        intercalary: lunar_to_solar에서만, 윤달 여부. 없는 윤달이면 오류를 돌려준다.

    Returns:
        ok, direction, solar (YYYY-MM-DD), lunar (YYYY-MM-DD), lunar_year, lunar_month, lunar_day,
        is_leap_month, gapja (예: "병오년 경자월 기사일"), note
    """
    from korean_lunar_calendar import KoreanLunarCalendar

    if isinstance(year, bool) or isinstance(month, bool) or isinstance(day, bool):
        return {"ok": False, "error": "year·month·day는 정수여야 합니다"}
    if not (1000 <= year <= 2050):
        return {"ok": False, "error": "연도는 1000~2050 사이여야 합니다"}
    d = (direction or "").strip().lower()
    cal = KoreanLunarCalendar()
    if d in ("solar_to_lunar", "solar2lunar", "s2l"):
        d = "solar_to_lunar"
        try:
            ok = cal.setSolarDate(year, month, day)
        except Exception as exc:  # 잘못된 날짜
            return {"ok": False, "error": f"양력 날짜가 올바르지 않습니다: {exc}"}
        if not ok:
            return {"ok": False, "error": f"양력 {year}-{month:02d}-{day:02d}은 계산 범위 밖이거나 올바른 날짜가 아닙니다"}
    elif d in ("lunar_to_solar", "lunar2solar", "l2s"):
        d = "lunar_to_solar"
        try:
            ok = cal.setLunarDate(year, month, day, bool(intercalary))
        except Exception as exc:
            return {"ok": False, "error": f"음력 날짜가 올바르지 않습니다: {exc}"}
        if not ok:
            leap = " 윤달" if intercalary else ""
            return {"ok": False, "error": f"음력 {year}-{month:02d}-{day:02d}{leap}은 없는 날짜입니다(그 해에 없는 윤달이거나 그 달 일수를 넘었습니다)"}
    else:
        return {"ok": False, "error": "direction은 'solar_to_lunar' 또는 'lunar_to_solar'여야 합니다"}

    solar = cal.SolarIsoFormat().strip()
    lunar_raw = cal.LunarIsoFormat().strip()
    m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", lunar_raw)
    if not m:
        return {"ok": False, "error": f"음력 날짜를 읽지 못했습니다: {lunar_raw}"}
    ly, lm, ld = (int(x) for x in m.groups())
    lunar = f"{ly:04d}-{lm:02d}-{ld:02d}"
    try:
        gapja = cal.getGapJaString()
    except Exception:
        gapja = None
    return {"ok": True, "direction": d, "solar": solar, "lunar": lunar,
            "lunar_year": ly, "lunar_month": lm, "lunar_day": ld,
            "is_leap_month": bool(cal.isIntercalation), "gapja": gapja,
            "note": "음력 월은 평달·윤달이 같은 숫자로 나와 is_leap_month로 구분합니다. 한국의 공휴일·제사·생일 날짜에 쓰고, 공식 서류에는 법령·고시를 확인하세요."}


@server.tool()
def qr_code(text: str, error: str = "m", scale: int = 4, border: int = 2, format: str = "svg") -> dict[str, Any]:
    """텍스트·URL을 QR 코드로 만든다(segno, 인터넷 접속 없음).

    Args:
        text: 넣을 내용 (최대 약 2,900바이트 — error에 따라 더 짧아짐)
        error: 복원 수준 "l" | "m"(기본) | "q" | "h" — 높을수록 더 크고 손상에 강함
        scale: 칸 크기(픽셀, 1~20). SVG의 한 칸 폭·PNG 픽셀 배율
        border: 사방 여백(칸 수, 0~10, 기본 2)
        format: "svg"(기본) 또는 "png"

    Returns:
        ok, format, version (QR 버전 1~40), error, modules (가로 칸 수), size (SVG의 viewBox 크기 또는 PNG 픽셀 크기),
        svg(문자열) 또는 png_base64, note
    """
    import segno

    if not isinstance(text, str) or not text.strip():
        return {"ok": False, "error": "text가 비었습니다"}
    raw = text.encode("utf-8")
    if len(raw) > 2953:
        return {"ok": False, "error": f"text가 너무 깁니다({len(raw)}바이트) — QR 최대는 약 2,900바이트입니다"}
    e = (error or "m").strip().lower()
    if e not in ("l", "m", "q", "h"):
        return {"ok": False, "error": "error는 'l', 'm', 'q', 'h' 중 하나여야 합니다"}
    fmt = (format or "svg").strip().lower()
    if fmt not in ("svg", "png"):
        return {"ok": False, "error": "format은 'svg' 또는 'png'여야 합니다"}
    try:
        scale = int(scale); border = int(border)
    except (TypeError, ValueError):
        return {"ok": False, "error": "scale·border는 정수여야 합니다"}
    if not (1 <= scale <= 20) or not (0 <= border <= 10):
        return {"ok": False, "error": "scale은 1~20, border는 0~10이어야 합니다"}
    try:
        q = segno.make(text, error=e)
    except segno.DataOverflowError:
        return {"ok": False, "error": "이 error 수준에는 text가 너무 깁니다 — error를 'l'로 낮추거나 text를 줄이세요"}
    modules = q.symbol_size(border=0)[0]
    note = "흰 바탕에 그대로 인쇄하세요. 오류 정정 수준과 여백(border)을 유지하고, 만든 코드는 서버에 저장하지 않습니다."
    base = {"ok": True, "format": fmt, "version": q.version, "error": e, "modules": modules, "note": note}
    if fmt == "svg":
        buf = io.BytesIO()
        q.save(buf, kind="svg", scale=scale, border=border, xmldecl=False)
        return {**base, "size": (modules + 2 * border) * scale, "svg": buf.getvalue().decode("utf-8")}
    buf = io.BytesIO()
    q.save(buf, kind="png", scale=scale, border=border)
    data = buf.getvalue()
    png = q.symbol_size(scale=scale, border=border)
    return {**base, "size": png, "png_base64": base64.b64encode(data).decode("ascii")}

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



# ---------- 범용 도구 (웹·DNS·시간·PDF, 2026-12-20 v1.5.0) ----------

_UA = "Mozilla/5.0 (compatible; rium-mcp/1.5; +https://github.com/ahrehdwls/hwpx-form-filler)"


def _assert_public_url(url: str) -> None:
    p = urllib.parse.urlsplit(url)
    if p.scheme not in ("http", "https"):
        raise ValueError("http/https 주소만 허용합니다")
    host = p.hostname
    if not host:
        raise ValueError("호스트가 없는 주소입니다")
    port = p.port or (443 if p.scheme == "https" else 80)
    for info in socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP):
        ip = ipaddress.ip_address(info[4][0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified):
            raise ValueError("내부·사설 주소는 열 수 없습니다")


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _assert_public_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _PageReader(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.title = ""
        self.desc = ""
        self._skip = 0
        self._in_title = False
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg"):
            self._skip += 1
        elif t == "title":
            self._in_title = True
        elif t == "meta":
            a = {k.lower(): (v or "") for k, v in attrs}
            key = (a.get("name") or a.get("property") or "").lower()
            if key in ("description", "og:description") and not self.desc:
                self.desc = a.get("content", "")
        elif t in ("p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "section", "article", "blockquote", "pre"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg"):
            self._skip = max(0, self._skip - 1)
        elif t == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._skip:
            return
        if self._in_title:
            self.title += data
        else:
            self.parts.append(data)


@server.tool()
def fetch_url(url: str, max_chars: int = 8000) -> dict[str, Any]:
    """웹 페이지나 PDF의 주소를 받아 제목·설명·본문 텍스트를 돌려준다. 가입 없이 쓸 수 있는 범용 도구.

    Args:
        url: http/https 주소
        max_chars: 본문 텍스트 최대 글자 수(기본 8000, 최대 50000)
    Returns:
        ok, url(최종 주소), status, content_type, title, description, text,
        text_length, truncated — HTML은 본문만, PDF는 쪽별 텍스트를 뽑는다.
    """
    max_chars = max(200, min(int(max_chars), 50000))
    try:
        _assert_public_url(url)
    except Exception as e:
        return {"ok": False, "url": url, "error": f"주소를 열 수 없습니다: {e}"}
    opener = urllib.request.build_opener(_SafeRedirect)
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "*/*"})
    try:
        with opener.open(req, timeout=15) as r:
            final_url = r.geturl()
            status = r.status
            ctype = (r.headers.get_content_type() or "").lower()
            charset = r.headers.get_content_charset() or "utf-8"
            raw = r.read(5 * 1024 * 1024)
    except urllib.error.HTTPError as e:
        return {"ok": False, "url": url, "status": e.code, "error": f"HTTP {e.code}: {e.reason}"}
    except Exception as e:
        return {"ok": False, "url": url, "error": f"요청 실패: {e}"}

    if ctype == "application/pdf" or raw[:5] == b"%PDF-":
        try:
            from pypdf import PdfReader
            rd = PdfReader(io.BytesIO(raw))
            pages = [(pg.extract_text() or "").strip() for pg in rd.pages]
            text = "\n\n".join(pages).strip()
            return {"ok": True, "url": final_url, "status": status, "content_type": "application/pdf",
                    "pdf_pages": len(pages), "title": None, "description": None,
                    "text": text[:max_chars], "text_length": len(text), "truncated": len(text) > max_chars,
                    "note": "PDF 쪽별 텍스트를 추출했습니다. 스캔 이미지 PDF는 글자가 없을 수 있습니다."}
        except Exception as e:
            return {"ok": False, "url": final_url, "status": status, "error": f"PDF를 읽지 못했습니다: {e}"}

    if ctype in ("text/html", "application/xhtml+xml"):
        html_text = raw.decode(charset, errors="replace")
        rd = _PageReader()
        rd.feed(html_text)
        text = re.sub(r"[ \t\r\f\v]+", " ", "".join(rd.parts))
        text = "\n".join(line.strip() for line in text.splitlines() if line.strip())
        return {"ok": True, "url": final_url, "status": status, "content_type": ctype,
                "title": " ".join(rd.title.split()) or None,
                "description": " ".join(rd.desc.split()) or None,
                "text": text[:max_chars], "text_length": len(text), "truncated": len(text) > max_chars}

    if ctype.startswith("text/") or ctype in ("application/json", "application/xml", "application/x-yaml"):
        text = raw.decode(charset, errors="replace")
        return {"ok": True, "url": final_url, "status": status, "content_type": ctype,
                "title": None, "description": None,
                "text": text[:max_chars], "text_length": len(text), "truncated": len(text) > max_chars}

    return {"ok": True, "url": final_url, "status": status, "content_type": ctype,
            "title": None, "description": None, "text": "", "text_length": 0, "truncated": False,
            "note": f"텍스트로 바꿀 수 없는 형식입니다({ctype})."}


def _doh(name: str, qtype: str) -> list[str]:
    q = urllib.parse.urlencode({"name": name, "type": qtype})
    last: Exception | None = None
    for base in ("https://dns.google/resolve?", "https://cloudflare-dns.com/dns-query?"):
        try:
            req = urllib.request.Request(base + q, headers={"Accept": "application/dns-json", "User-Agent": _UA})
            with urllib.request.urlopen(req, timeout=8) as r:
                data = json.loads(r.read().decode("utf-8"))
            return [str(a.get("data", "")).strip('"') for a in data.get("Answer", [])]
        except Exception as e:
            last = e
    raise RuntimeError(str(last) if last else "DNS 조회 실패")


def _clean_domain(domain: str) -> str:
    d = domain.strip().lower()
    if "://" in d:
        d = urllib.parse.urlsplit(d).hostname or ""
    d = d.split("/")[0].split(":")[0].rstrip(".")
    if not d or any(c.isspace() for c in d):
        raise ValueError("도메인 형식이 아닙니다")
    return d.encode("idna").decode("ascii")


@server.tool()
def check_domain(domain: str) -> dict[str, Any]:
    """도메인의 DNS 레코드(A·MX·NS·TXT)와 SPF·DMARC 설정을 확인한다 — 메일 발송 가능 여부·도메인 평판 점검용.

    Args:
        domain: "example.com" (http:// 나 경로가 붙어도 됩니다)
    Returns:
        ok, domain, a, mx, ns, spf, dmarc_policy, booleans(has_a·has_mx·has_spf·has_dmarc)
    """
    try:
        d = _clean_domain(domain)
    except Exception as e:
        return {"ok": False, "domain": domain, "error": str(e)}
    out: dict[str, Any] = {"ok": True, "domain": d}
    try:
        out["a"] = _doh(d, "A")
    except Exception as e:
        out["a"] = []
        out["dns_error"] = str(e)
    for key, qt in (("mx", "MX"), ("ns", "NS"), ("txt", "TXT")):
        try:
            out[key] = _doh(d, qt)
        except Exception:
            out[key] = []
    spf = [t for t in out["txt"] if t.lower().startswith("v=spf1")]
    out["spf"] = spf[0] if spf else None
    dmarc_vals: list[str] = []
    try:
        dmarc_vals = _doh("_dmarc." + d, "TXT")
    except Exception:
        pass
    dmarc = [t for t in dmarc_vals if t.lower().startswith("v=dmarc1")]
    policy = None
    if dmarc:
        m = re.search(r"\bp\s*=\s*(\w+)", dmarc[0], re.I)
        policy = m.group(1).lower() if m else None
    out["dmarc_policy"] = policy
    null_mx = any(m.strip() == "." or m.strip().endswith(" .") for m in out["mx"])
    if null_mx:
        out["mx"] = []
    out["has_a"] = bool(out["a"])
    out["has_mx"] = bool(out["mx"])
    out["has_spf"] = bool(spf)
    out["has_dmarc"] = bool(dmarc)
    out["note"] = "공개 DNS-over-HTTPS(Google·Cloudflare)로 조회한 값입니다. SOA·CAA 등 다른 레코드는 다루지 않습니다."
    if null_mx:
        out["note"] += " null MX(RFC 7505): 이 도메인은 메일을 받지 않겠다고 선언한 도메인입니다."
    return out


@server.tool()
def validate_email(email: str) -> dict[str, Any]:
    """이메일 주소의 형식을 확인하고 도메인의 MX 레코드로 수신 가능성을 점검한다.

    Args:
        email: 확인할 주소
    Returns:
        ok, valid_syntax, domain, mx_count, mx, accepts_mail(추정), note
    """
    e = (email or "").strip()
    if len(e) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", e):
        return {"ok": True, "email": e, "valid_syntax": False, "note": "이메일 형식이 아닙니다."}
    d = e.rsplit("@", 1)[1].lower()
    try:
        d = _clean_domain(d)
    except Exception as ex:
        return {"ok": True, "email": e, "valid_syntax": False, "note": str(ex)}
    mx: list[str] = []
    has_a = False
    try:
        mx = [m.split(None, 1)[-1].rstrip(".") for m in _doh(d, "MX")]
    except Exception:
        pass
    try:
        has_a = bool(_doh(d, "A"))
    except Exception:
        pass
    return {"ok": True, "email": e, "valid_syntax": True, "domain": d,
            "mx_count": len(mx), "mx": mx[:10],
            "accepts_mail": bool(mx or has_a),
            "note": "MX가 있어도 실제 수신이나 주소의 실재는 보장하지 않습니다. 도메인에 A만 있으면 MX 없이 받는 것으로 추정합니다."}


@server.tool()
def convert_timezone(datetime_text: str = "", from_tz: str = "UTC", to_tz: str = "Asia/Seoul") -> dict[str, Any]:
    """날짜·시간을 한 시간대에서 다른 시간대로 바꾼다(회의 시간·마감 시각 변환).

    Args:
        datetime_text: ISO 형식("2026-12-20T09:00", 오프셋이 있으면 그 기준) 또는 유닉스 타임스탬프. 비우면 지금
        from_tz: datetime_text에 오프셋이 없을 때 해석할 시간대(예: "America/New_York")
        to_tz: 바꿀 시간대 IANA 이름(예: "Asia/Seoul", "UTC")
    Returns:
        ok, iso, local("2026-12-20 18:00 Sunday"), weekday, timezone, utc_offset, timestamp, note
    """
    try:
        tz_to = ZoneInfo(to_tz)
    except Exception:
        return {"ok": False, "error": f"'{to_tz}' 시간대를 찾을 수 없습니다. 예: Asia/Seoul, America/New_York, UTC"}
    raw = (datetime_text or "").strip()
    try:
        if not raw:
            dt = _dt.datetime.now(_dt.timezone.utc)
        elif re.fullmatch(r"\d{10}(\.\d+)?", raw):
            dt = _dt.datetime.fromtimestamp(float(raw), _dt.timezone.utc)
        else:
            dt = _dt.datetime.fromisoformat(raw.replace("Z", "+00:00").replace(" ", "T", 1) if "T" not in raw and " " in raw else raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                try:
                    dt = dt.replace(tzinfo=ZoneInfo(from_tz))
                except Exception:
                    return {"ok": False, "error": f"'{from_tz}' 시간대를 찾을 수 없습니다."}
    except Exception as ex:
        return {"ok": False, "error": f"날짜를 읽지 못했습니다: {ex}"}
    out = dt.astimezone(tz_to)
    off = out.utcoffset() or _dt.timedelta(0)
    total_min = int(off.total_seconds() // 60)
    sign = "+" if total_min >= 0 else "-"
    days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    return {"ok": True, "input": raw or "now", "iso": out.isoformat(),
            "local": out.strftime("%Y-%m-%d %H:%M") + " (" + days[out.weekday()] + ")",
            "weekday": days[out.weekday()], "timezone": to_tz,
            "utc_offset": f"{sign}{abs(total_min)//60:02d}:{abs(total_min)%60:02d}",
            "timestamp": int(out.timestamp())}


@server.tool()
def cron_next(cron_expression: str, count: int = 5, timezone: str = "UTC", start: str | None = None) -> dict[str, Any]:
    """크론 식(5칸: 분 시 일 월 요일)이 앞으로 언제 실행되는지 계산한다 — 스케줄 검증용.

    Args:
        cron_expression: 예 "0 9 * * 1-5" (평일 09:00)
        count: 몇 번까지(기본 5, 최대 20)
        timezone: 기준 시간대 IANA 이름(기본 UTC)
        start: 계산 시작 시각 ISO(생략 시 지금)
    Returns:
        ok, timezone, next_run: [{iso, local, weekday}]
    """
    try:
        from croniter import croniter
    except Exception as e:
        return {"ok": False, "error": f"croniter를 불러오지 못했습니다: {e}"}
    n = max(1, min(int(count), 20))
    try:
        tz = ZoneInfo(timezone)
    except Exception:
        return {"ok": False, "error": f"'{timezone}' 시간대를 찾을 수 없습니다."}
    base = _dt.datetime.now(tz)
    if start:
        try:
            base = _dt.datetime.fromisoformat(start.replace("Z", "+00:00"))
            base = base.replace(tzinfo=tz) if base.tzinfo is None else base.astimezone(tz)
        except Exception as ex:
            return {"ok": False, "error": f"start를 읽지 못했습니다: {ex}"}
    if not croniter.is_valid(cron_expression):
        return {"ok": False, "error": "크론 식이 잘못됐습니다. 5칸(분 시 일 월 요일) 형식으로 주세요."}
    days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    itr = croniter(cron_expression, base)
    runs = []
    for _ in range(n):
        nxt = itr.get_next(_dt.datetime)
        runs.append({"iso": nxt.isoformat(), "local": nxt.strftime("%Y-%m-%d %H:%M"),
                     "weekday": days[nxt.weekday()]})
    return {"ok": True, "cron_expression": cron_expression, "timezone": timezone, "from": base.isoformat(), "next_run": runs}


@server.tool()
def pdf_to_text(pdf_base64: str, max_pages: int = 20, max_chars: int = 20000) -> dict[str, Any]:
    """PDF 파일(base64)에서 글자를 뽑아 쪽별 텍스트로 돌려준다.

    Args:
        pdf_base64: PDF 파일 내용의 base64
        max_pages: 읽을 최대 쪽 수(기본 20)
        max_chars: 돌려줄 텍스트 최대 글자 수
    Returns:
        ok, pages_total, pages_read, text, truncated, note
    """
    try:
        raw = base64.b64decode(pdf_base64, validate=False)
    except Exception as e:
        return {"ok": False, "error": f"base64를 디코드하지 못했습니다: {e}"}
    if raw[:5] != b"%PDF-":
        return {"ok": False, "error": "PDF 파일이 아닙니다(%PDF- 헤더 없음)."}
    try:
        from pypdf import PdfReader
        rd = PdfReader(io.BytesIO(raw))
        if rd.is_encrypted:
            try:
                rd.decrypt("")
            except Exception:
                return {"ok": False, "error": "암호가 걸린 PDF입니다. 암호 없는 PDF만 지원합니다."}
        total = len(rd.pages)
        chunk = []
        for i in range(min(total, max(1, int(max_pages)))):
            t = (rd.pages[i].extract_text() or "").strip()
            chunk.append(f"[page {i + 1}]\n{t}")
        text = "\n\n".join(chunk)
    except Exception as e:
        return {"ok": False, "error": f"PDF를 읽지 못했습니다: {e}"}
    return {"ok": True, "pages_total": total, "pages_read": len(chunk), "text": text[:max_chars],
            "text_length": len(text), "truncated": len(text) > max_chars,
            "note": "텍스트가 든 PDF만 읽힙니다. 스캔 이미지 PDF는 비어 있을 수 있습니다."}


# ---------- 한국 금융 계산 + 해시 (2026-12-20 v1.6.0) ----------

def _floor_won(x: Decimal, unit: int = 1) -> Decimal:
    return (x / unit).to_integral_value(rounding=ROUND_FLOOR) * unit


@server.tool()
def korean_vat(amount: float, mode: str = "supply") -> dict[str, Any]:
    """한국 부가가치세(10%)를 계산한다.

    Args:
        amount: 금액(원)
        mode: "supply" = 금액이 공급가액(세액 별도, 세액을 더함), "total" = 금액이 부가세 포함 합계(세액을 분리)
    Returns:
        ok, mode, supply_amount, vat, total, note
    """
    if amount < 0:
        return {"ok": False, "error": "금액은 0 이상이어야 합니다."}
    a = Decimal(str(amount))
    m = mode.strip().lower()
    if m == "supply":
        supply = a.to_integral_value(rounding=ROUND_HALF_UP)
        vat = _floor_won(supply * Decimal("0.1"))
        total = supply + vat
    elif m == "total":
        total = a.to_integral_value(rounding=ROUND_HALF_UP)
        vat = _floor_won(total * Decimal(10) / Decimal(110))
        supply = total - vat
    else:
        return {"ok": False, "error": "mode는 'supply' 또는 'total'이어야 합니다."}
    return {
        "ok": True, "mode": m,
        "supply_amount": int(supply), "vat": int(vat), "total": int(total),
        "note": "부가가치세율 10% 기준, 원 단위 미만 절사(합계→공급가액 분리 시 세액은 1원 미만 절사). 면세·간이과세·영세율은 다릅니다.",
    }


_WHT_RATES = {"business": ("사업소득(프리랜서·인적용역)", Decimal("3.0")),
              "other": ("기타소득(필요경비 60% 적용)", Decimal("8.0")),
              "interest": ("이자·배당소득", Decimal("14.0"))}


@server.tool()
def korean_withholding_tax(amount: float, income_type: str = "business") -> dict[str, Any]:
    """한국 원천징수세(소득세+지방소득세)를 계산한다.

    Args:
        amount: 지급액(원)
        income_type: "business" = 사업소득 3.3%, "other" = 기타소득 8.8%, "interest" = 이자·배당 15.4%
    Returns:
        ok, income_type, income_tax, local_tax, total_tax, net_amount, note
    """
    if amount < 0:
        return {"ok": False, "error": "금액은 0 이상이어야 합니다."}
    t = income_type.strip().lower()
    if t not in _WHT_RATES:
        return {"ok": False, "error": "income_type은 business·other·interest 중 하나여야 합니다."}
    label, rate = _WHT_RATES[t]
    a = Decimal(str(amount))
    income_tax = _floor_won(a * rate / Decimal(100), 10)
    local_tax = _floor_won(income_tax * Decimal("0.1"), 10)
    total_tax = income_tax + local_tax
    return {
        "ok": True, "income_type": t, "label": label,
        "rate_percent": float(rate * Decimal("1.1")),
        "amount": int(a), "income_tax": int(income_tax), "local_tax": int(local_tax),
        "total_tax": int(total_tax), "net_amount": int(a - total_tax),
        "note": "지방소득세는 소득세의 10%. 10원 미만 절사(국고금관리법 관행). 소득 종류·조세특례·사업자 여부에 따라 달라지므로 참고용입니다.",
    }


@server.tool()
def hash_text(text: str, algorithms: list[str] | None = None) -> dict[str, Any]:
    """텍스트의 해시(SHA-256 등)와 base64 지문을 계산한다.

    Args:
        text: 해시할 텍스트(UTF-8)
        algorithms: 사용할 알고리즘 목록(기본 ["sha256","sha1","md5"])
    Returns:
        ok, bytes, hashes ({알고리즘: {hex, base64}}), error
    """
    algos = algorithms or ["sha256", "sha1", "md5"]
    raw = text.encode("utf-8")
    out: dict[str, Any] = {}
    for a in algos:
        name = a.strip().lower().replace("-", "")
        if name not in hashlib.algorithms_available or name.startswith("shake"):
            return {"ok": False, "error": f"지원하지 않는 해시 알고리즘입니다: {a} (예: sha256, sha512, sha1, md5)"}
        d = hashlib.new(name, raw).digest()
        out[name] = {"hex": d.hex(), "base64": base64.b64encode(d).decode("ascii")}
    return {"ok": True, "bytes": len(raw), "hashes": out}


# ---------- 범용 데이터 도구 (2026-12-20 v1.8.0) ----------

class _MetaReader(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.title = ""
        self._in_title = False
        self.meta: dict[str, str] = {}
        self.canonical: str | None = None
        self.icons: list[str] = []
        self.lang: str | None = None

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        a = {k.lower(): (v or "") for k, v in attrs}
        if t == "html" and a.get("lang") and not self.lang:
            self.lang = a["lang"]
        elif t == "title":
            self._in_title = True
        elif t == "meta":
            key = (a.get("property") or a.get("name") or a.get("itemprop") or "").strip().lower()
            val = " ".join(a.get("content", "").split())
            if key and val and key not in self.meta:
                self.meta[key] = val[:1000]
        elif t == "link":
            rel = a.get("rel", "").lower().split()
            href = a.get("href", "").strip()
            if href and "canonical" in rel and not self.canonical:
                self.canonical = href[:1000]
            if href and any(r in ("icon", "shortcut", "apple-touch-icon") for r in rel):
                self.icons.append(href[:1000])

    def handle_endtag(self, tag):
        if tag.lower() == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data


@server.tool()
def url_metadata(url: str) -> dict[str, Any]:
    """웹 페이지의 메타 정보(제목, 설명, OG 이미지·사이트명, 파비콘, canonical, 언어)를 읽는다. 본문은 읽지 않는다.

    Args:
        url: http/https 주소
    Returns:
        ok, url(최종 주소), status, title, description, site_name, image, type,
        canonical, icons, language, og (og:* 모음), note
    """
    try:
        _assert_public_url(url)
    except Exception as e:
        return {"ok": False, "url": url, "error": f"주소를 열 수 없습니다: {e}"}
    opener = urllib.request.build_opener(_SafeRedirect)
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "text/html,application/xhtml+xml"})
    try:
        with opener.open(req, timeout=15) as r:
            final_url = r.geturl()
            status = r.status
            ctype = (r.headers.get_content_type() or "").lower()
            charset = r.headers.get_content_charset() or "utf-8"
            raw = r.read(512 * 1024)
    except urllib.error.HTTPError as e:
        return {"ok": False, "url": url, "status": e.code, "error": f"HTTP {e.code}: {e.reason}"}
    except Exception as e:
        return {"ok": False, "url": url, "error": f"요청 실패: {e}"}
    if ctype not in ("text/html", "application/xhtml+xml") and b"<html" not in raw[:2048].lower():
        return {"ok": False, "url": final_url, "status": status,
                "error": f"HTML 페이지가 아닙니다({ctype}). 본문은 fetch_url을 쓰세요."}
    rd = _MetaReader()
    rd.feed(raw.decode(charset, errors="replace"))
    m = rd.meta
    og = {k: v for k, v in m.items() if k.startswith("og:") or k.startswith("twitter:")}
    def _abs(v: str | None) -> str | None:
        return urllib.parse.urljoin(final_url, v) if v else None
    title = m.get("og:title") or " ".join(rd.title.split()) or m.get("twitter:title")
    desc = m.get("og:description") or m.get("description") or m.get("twitter:description")
    return {
        "ok": True, "url": final_url, "status": status,
        "title": title, "description": desc,
        "site_name": m.get("og:site_name") or m.get("application-name"),
        "image": _abs(m.get("og:image") or m.get("twitter:image")),
        "type": m.get("og:type"), "canonical": _abs(rd.canonical),
        "icons": [_abs(i) for i in rd.icons if not i.lower().startswith("data:")][:5], "language": rd.lang,
        "og": og,
        "note": "HTML <head>의 meta만 읽었습니다(최대 512KB). 값은 사이트가 스스로 적은 것이라 실제 내용과 다를 수 있습니다.",
    }


@server.tool()
def json_to_csv(json_text: str, delimiter: str = ",") -> dict[str, Any]:
    """JSON 객체 목록을 CSV 표로 바꾼다. 에이전트가 만든 JSON 배열을 스프레드시트용 CSV로 옮길 때 쓴다.

    Args:
        json_text: JSON 문자열 — 객체들의 배열([{...}, ...]) 또는 객체 목록을 담은 객체({"data": [...]} 등)
        delimiter: 필드 구분자(',' ';' '\\t' '|' 중 하나, 기본 ',')
    Returns:
        ok, columns, row_count, csv, truncated, note
    """
    if delimiter in ("\\t", "tab"):
        delimiter = "\t"
    if delimiter not in (",", ";", "\t", "|"):
        return {"ok": False, "error": "delimiter는 ',' ';' '\\t' '|' 중 하나여야 합니다."}
    try:
        data = json.loads(json_text)
    except Exception as e:
        return {"ok": False, "error": f"JSON을 읽지 못했습니다: {e}"}
    if isinstance(data, dict):
        lists = [v for v in data.values() if isinstance(v, list)]
        if len(lists) == 1 and all(isinstance(x, dict) for x in lists[0]):
            data = lists[0]
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        return {"ok": False, "error": "객체({'열': 값})들의 배열이어야 합니다. 중첩된 값은 문자열로 펴서 넣습니다."}
    if not data:
        return {"ok": True, "columns": [], "row_count": 0, "csv": "", "truncated": False,
                "note": "빈 배열입니다."}
    MAX_ROWS, MAX_COLS = 5000, 200
    cols: list[str] = []
    for row in data:
        for k in row.keys():
            if k not in cols:
                cols.append(str(k))
    if len(cols) > MAX_COLS:
        return {"ok": False, "error": f"열이 {len(cols)}개로 너무 많습니다(최대 {MAX_COLS})."}
    trunc = len(data) > MAX_ROWS
    out = io.StringIO()
    w = _csv.writer(out, delimiter=delimiter, lineterminator="\n")
    w.writerow(cols)
    for row in data[:MAX_ROWS]:
        vals = []
        for c in cols:
            v = row.get(c)
            if v is None:
                vals.append("")
            elif isinstance(v, (dict, list)):
                vals.append(json.dumps(v, ensure_ascii=False))
            elif isinstance(v, bool):
                vals.append("true" if v else "false")
            else:
                vals.append(str(v))
        w.writerow(vals)
    return {
        "ok": True, "columns": cols, "row_count": min(len(data), MAX_ROWS),
        "csv": out.getvalue(), "truncated": trunc,
        "note": "값 안의 줄바꿈·구분자는 CSV 규칙대로 따옴표로 감쌌습니다. 중첩 객체·배열은 JSON 문자열로 들어갑니다." + (f" {MAX_ROWS}행을 넘어 잘랐습니다." if trunc else ""),
    }


def _infer_scalar(v: str) -> Any:
    s = v.strip()
    if s == "":
        return None
    low = s.lower()
    if low in ("true", "false"):
        return low == "true"
    if re.fullmatch(r"-?(0|[1-9]\d{0,14})", s):
        return int(s)
    if re.fullmatch(r"-?(0|[1-9]\d*)\.\d+", s):
        return float(s)
    return v


@server.tool()
def csv_to_json(csv_text: str, delimiter: str = "", infer_types: bool = False) -> dict[str, Any]:
    """CSV/TSV 표를 JSON 객체 목록으로 바꾼다. 첫 줄을 열 이름으로 쓴다.

    Args:
        csv_text: CSV 문자열
        delimiter: 필드 구분자(빈 값이면 자동 감지 — 쉼표·세미콜론·탭·파이프)
        infer_types: true면 숫자·true/false·빈 값을 형 변환한다(기본 false, 모두 문자열)
    Returns:
        ok, delimiter, columns, row_count, rows ([{열: 값}]), truncated, note
    """
    text = csv_text.lstrip("\ufeff")
    if not text.strip():
        return {"ok": False, "error": "CSV 내용이 비어 있습니다."}
    delim = delimiter
    if delim in ("\\t", "tab"):
        delim = "\t"
    if not delim:
        sample = "\n".join(text.splitlines()[:20])
        try:
            delim = _csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
        except Exception:
            delim = "," if sample.count(",") >= sample.count("\t") else "\t"
    if delim not in (",", ";", "\t", "|"):
        return {"ok": False, "error": "delimiter는 ',' ';' '\\t' '|' 중 하나여야 합니다."}
    rd = _csv.reader(io.StringIO(text), delimiter=delim)
    try:
        rows = list(rd)
    except Exception as e:
        return {"ok": False, "error": f"CSV를 읽지 못했습니다: {e}"}
    rows = [r for r in rows if any(c.strip() for c in r)]
    if len(rows) < 2:
        return {"ok": False, "error": "머리글 줄과 데이터 줄이 적어도 하나씩 있어야 합니다."}
    MAX_ROWS, MAX_COLS = 5000, 200
    header = [h.strip() for h in rows[0]]
    if len(header) > MAX_COLS:
        return {"ok": False, "error": f"열이 {len(header)}개로 너무 많습니다(최대 {MAX_COLS})."}
    seen: dict[str, int] = {}
    cols: list[str] = []
    for i, h in enumerate(header):
        name = h or f"column_{i + 1}"
        if name in seen:
            seen[name] += 1
            name = f"{name}_{seen[name]}"
        else:
            seen[name] = 1
        cols.append(name)
    data_rows = rows[1:]
    trunc = len(data_rows) > MAX_ROWS
    ragged = 0
    out: list[dict[str, Any]] = []
    for r in data_rows[:MAX_ROWS]:
        if len(r) != len(cols):
            ragged += 1
        rec: dict[str, Any] = {}
        for i, c in enumerate(cols):
            v = r[i] if i < len(r) else ""
            rec[c] = _infer_scalar(v) if infer_types else v
        out.append(rec)
    note = "첫 줄을 열 이름으로 썼습니다."
    if ragged:
        note += f" 길이가 머리글과 다른 줄이 {ragged}개 있어 빈 값으로 채웠습니다."
    if trunc:
        note += f" {MAX_ROWS}행을 넘어 잘랐습니다."
    return {"ok": True, "delimiter": delim, "columns": cols, "row_count": len(out),
            "rows": out, "truncated": trunc, "note": note}


@server.tool()
def text_diff(old_text: str, new_text: str, context: int = 3) -> dict[str, Any]:
    """두 텍스트의 줄 단위 차이를 비교한다. (예: 문서 수정 전후, 두 버전의 설정 파일)

    Args:
        old_text: 이전 텍스트
        new_text: 새 텍스트
        context: 유니파이드 diff에 남길 앞뒤 같음 줄 수 (0~10, 기본 3)
    Returns:
        ok, changed, added(늘어난 줄 수), removed(줄어든 줄 수), similarity(0~1), unified_diff, removed_held_by(caller), notChecked
    """
    if len(old_text) > 200_000 or len(new_text) > 200_000:
        return {"ok": False, "error": "각 텍스트는 200,000자 이하여야 합니다"}
    try:
        ctx = max(0, min(10, int(context)))
    except (TypeError, ValueError):
        return {"ok": False, "error": "context는 0~10 사이 정수여야 합니다"}
    a = old_text.splitlines()
    b = new_text.splitlines()
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    added = removed = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ("insert", "replace"):
            added += j2 - j1
        if tag in ("delete", "replace"):
            removed += i2 - i1
    diff = "\n".join(difflib.unified_diff(
        a, b, fromfile="old", tofile="new", n=ctx, lineterm=""
    ))
    return {
        "ok": True,
        "changed": bool(diff),
        "added": added,
        "removed": removed,
        "similarity": round(matcher.ratio(), 4),
        "unified_diff": diff,
        "removed_held_by": "caller",
        "notChecked": [
            "줄 단위 비교만 수행 — 줄 안의 단어·문자 단위 변화나 이동은 따로 감지하지 않습니다",
            "각 텍스트가 20만 자를 넘으면 비교하지 않고 오류를 반환합니다",
        ],
        "note": "줄 단위 비교입니다. 차이가 없으면 unified_diff는 빈 문자열입니다. 서버는 입력·결과를 저장하지 않으므로 삭제된 문구는 호출자 기록에만 있습니다(removed_held_by=caller).",
    }


_LINEAR_UNITS = {
    # length -> meters
    "mm": ("length", 0.001), "cm": ("length", 0.01), "m": ("length", 1.0), "km": ("length", 1000.0),
    "in": ("length", 0.0254), "inch": ("length", 0.0254), "ft": ("length", 0.3048), "yd": ("length", 0.9144),
    "mi": ("length", 1609.344), "mile": ("length", 1609.344), "리": ("length", 392.727), "자": ("length", 0.30303),
    # mass -> kilograms
    "mg": ("mass", 1e-6), "g": ("mass", 0.001), "kg": ("mass", 1.0), "t": ("mass", 1000.0), "ton": ("mass", 1000.0),
    "lb": ("mass", 0.45359237), "oz": ("mass", 0.028349523125), "돈": ("mass", 0.00375), "근": ("mass", 0.6),
    # volume -> liters
    "ml": ("volume", 0.001), "l": ("volume", 1.0), "gal": ("volume", 3.785411784), "qt": ("volume", 0.946352946),
    "pt": ("volume", 0.473176473), "cup": ("volume", 0.2365882365), "홉": ("volume", 0.18039),
    # area -> square meters
    "cm2": ("area", 0.0001), "m2": ("area", 1.0), "km2": ("area", 1e6), "ft2": ("area", 0.09290304),
    "평": ("area", 3.305785), "pyeong": ("area", 3.305785), "ha": ("area", 10000.0), "acre": ("area", 4046.8564224),
    # speed -> m/s
    "m/s": ("speed", 1.0), "km/h": ("speed", 0.2777777778), "kmh": ("speed", 0.2777777778),
    "mph": ("speed", 0.44704), "knot": ("speed", 0.5144444444),
    # data -> bytes (decimal-ish labels, 1024 based)
    "b": ("data", 1.0), "kb": ("data", 1024.0), "mb": ("data", 1024.0**2), "gb": ("data", 1024.0**3), "tb": ("data", 1024.0**4),
}


@server.tool()
def unit_convert(value: float, from_unit: str, to_unit: str) -> dict[str, Any]:
    """단위를 바꾼다. (길이·무게·부피·넓이·속도·데이터 크기·온도)

    Args:
        value: 바꿀 값
        from_unit: 원래 단위 (예: km, kg, L, 평, C, MB)
        to_unit: 바꿀 단위 (예: mi, lb, gal, m2, F, GB)
    Returns:
        ok, value, from_unit, to_unit, result(반올림한 값), category, source(원래 값·단위 그대로)
    """
    try:
        v = float(value)
    except (TypeError, ValueError):
        return {"ok": False, "error": "value는 숫자여야 합니다"}
    if not (math.isfinite(v)):
        return {"ok": False, "error": "value는 유한한 숫자여야 합니다"}
    fu = str(from_unit).strip()
    tu = str(to_unit).strip()
    flow, tlow = fu.lower(), tu.lower()
    temps = {"c": "C", "°c": "C", "f": "F", "°f": "F", "k": "K"}
    if flow in temps or tlow in temps:
        if flow not in temps or tlow not in temps:
            return {"ok": False, "error": "온도 단위(C/F/K)는 서로끼리만 바꿀 수 있습니다"}
        f, t = temps[flow], temps[tlow]
        c = v if f == "C" else (v - 32) * 5 / 9 if f == "F" else v - 273.15
        out = c if t == "C" else c * 9 / 5 + 32 if t == "F" else c + 273.15
        return {"ok": True, "category": "temperature", "value": v, "from_unit": f, "to_unit": t, "result": round(out, 6), "source": {"value": v, "unit": f}, "note": "source keeps the original value and unit beside the result; nothing is replaced"}
    if flow not in _LINEAR_UNITS:
        return {"ok": False, "error": f"알 수 없는 단위입니다: {from_unit}", "units": sorted(_LINEAR_UNITS)}
    if tlow not in _LINEAR_UNITS:
        return {"ok": False, "error": f"알 수 없는 단위입니다: {to_unit}", "units": sorted(_LINEAR_UNITS)}
    fc, ff = _LINEAR_UNITS[flow]
    tc, tf = _LINEAR_UNITS[tlow]
    if fc != tc:
        return {"ok": False, "error": f"단위 종류가 다릅니다: {fu}({fc}) → {tu}({tc})"}
    out = v * ff / tf
    res = round(out, 10)
    if abs(res) >= 1e15 or (0 < abs(res) < 1e-9):
        res = float(f"{res:.10g}")
    return {"ok": True, "category": fc, "value": v, "from_unit": fu, "to_unit": tu, "result": res, "source": {"value": v, "unit": fu}, "note": "source keeps the original value and unit beside the result; nothing is replaced"}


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
