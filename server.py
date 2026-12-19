"""hwpx-form-filler — HWPX 양식 자동 채우기 MCP 서버.

로컬(stdio)과 호스팅(streamable-http) 모두 지원.
- 로컬 도구: 파일 경로로 받아 새 파일로 저장 (analyze_form, fill_fields, fill_cells, read_text)
- 호스팅 도구: hwpx를 base64로 받아 채운 hwpx를 base64로 돌려줌 (analyze_form_packed, fill_form_packed)

문서 조작은 순수 파이썬 라이브러리 python-hwpx가 한다(호스팅 환경에 네이티브 의존성 없음).
"""
from __future__ import annotations

import base64
import os
import tempfile
from pathlib import Path
from typing import Any

from hwpx import HwpxDocument
from mcp.server.mcpserver import MCPServer

server = MCPServer(
    "hwpx-form-filler",
    instructions=(
        "한글(HWPX) 양식을 채워 주는 서버입니다. 먼저 analyze_form으로 양식의 누름틀과 "
        "표 구조를 읽고, fill_fields로 누름틀을, fill_cells로 표의 빈 칸을 채우세요. "
        "결과는 read_text로 확인할 수 있습니다. 파일을 직접 못 주고 내용만 있다면 "
        "analyze_form_packed / fill_form_packed에 hwpx를 base64로 넘기세요."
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
    return {"fields": fields, "tables": out_tables, "blank_cells": blank_cells}


def _fill_fields(src: Path, values: dict[str, str], out: Path) -> dict[str, Any]:
    with HwpxDocument.open(str(src)) as doc:
        known = {f.name for f in doc.fields.all}
        present = {k: v for k, v in values.items() if k in known}
        not_found = [k for k in values if k not in known]
        if present:
            doc.fields.fill_many(present)
        doc.save(str(out))
    # 다시 읽어 확인
    with HwpxDocument.open(str(out)) as d2:
        current = {f.name: ("" if f.is_placeholder else (f.value or "")) for f in d2.fields.all}
    verified = {k: (current.get(k) == v) for k, v in present.items()}
    return {
        "output": str(out),
        "filled": [{"name": k, "value": v} for k, v in present.items()],
        "notFound": not_found,
        "verified": verified,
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
                if not fields:
                    step2 = tmp / "s2.hwpx"
                else:
                    step2 = tmp / "s2.hwpx"
                report["cells"] = _fill_cells(cur, cells, step2)
                cur = step2
            out = base64.b64encode(cur.read_bytes()).decode("ascii")
            result: dict[str, Any] = {"hwpx_base64": out, "report": report}
            if include_text:
                result["text"] = _read_text(cur)["text"]
            return result
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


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
