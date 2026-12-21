# Worked example — real outputs, re-checkable for free

This is the actual output of hwpx-form-filler on `samples/form_test.hwpx` (three named fields: 성명, 소속, 연락처; a 2×2 table with two blanks). Base64 bodies are trimmed.

Reproduce any call below on the free tier (300 calls/month, no sign-up) at https://mcpize.com/mcp/hwpx-form-filler or the MCP endpoint `https://hwpx-form-filler.mcpize.run`. If a call does not reproduce, say so in the thread — that is the point of printing the output.

## 1. Analyze — what is on the form before filling

`analyze_form_packed(hwpx_base64=<form_test.hwpx>)`

```json
{
  "fields": [
    {
      "name": "성명",
      "guide": "이름을 입력하세요",
      "value": ""
    },
    {
      "name": "소속",
      "guide": "소속을 입력하세요",
      "value": ""
    },
    {
      "name": "연락처",
      "guide": "전화번호를 입력하세요",
      "value": ""
    }
  ],
  "tables": [
    {
      "index": 0,
      "rows": 2,
      "cols": 2,
      "cells": [
        {
          "row": 0,
          "col": 0,
          "text": "신청 항목"
        },
        {
          "row": 0,
          "col": 1,
          "text": ""
        },
        {
          "row": 1,
          "col": 0,
          "text": "사유"
        },
        {
          "row": 1,
          "col": 1,
          "text": ""
        }
      ]
    }
  ],
  "blank_cells": [
    {
      "table": 0,
      "row": 0,
      "col": 1,
      "label_left": "신청 항목"
    },
    {
      "table": 0,
      "row": 1,
      "col": 1,
      "label_left": "사유"
    }
  ],
  "duplicate_fields": [],
  "state_line": "",
  "notChecked": [
    "중첩 표(표 안의 표)는 목록에 나오지 않습니다",
    "병합된 표 칸의 병합 기하는 알려 주지 않습니다"
  ],
  "note": ""
}
```

## 2. Fill three fields, one cell, and one name that is not on the form

`fill_form_packed(hwpx_base64=<form_test.hwpx>, fields={"성명":"김하늘","소속":"하늘상회","연락처":"010-0000-1111","없는칸":"값"}, cells=[{"table":0,"row":0,"col":1,"value":"사업자 등록"}], include_text=true, state_line="mark")`

Report:

```json
{
  "fields": {
    "ok": true,
    "filled": [
      {
        "name": "성명",
        "value": "김하늘"
      },
      {
        "name": "소속",
        "value": "하늘상회"
      },
      {
        "name": "연락처",
        "value": "010-0000-1111"
      }
    ],
    "notFound": [
      "없는칸"
    ],
    "verified": {
      "성명": true,
      "소속": true,
      "연락처": true
    },
    "failed": [],
    "duplicateFields": [],
    "message": "모든 값이 문서에 들어간 것을 다시 읽어 확인했습니다.",
    "notChecked": [
      "중첩 표(표 안의 표)는 분석·편집 대상이 아닙니다",
      "병합된 표 칸의 병합 기하는 검사하지 않습니다",
      "검증 기록 줄은 본문 끝 일반 문단이라 편집기가 지울 수 있습니다"
    ]
  },
  "cells": {
    "ok": true,
    "edits": [
      {
        "table": 0,
        "row": 0,
        "col": 1,
        "value": "사업자 등록"
      }
    ],
    "verified": [
      {
        "table": 0,
        "row": 0,
        "col": 1,
        "ok": true
      }
    ],
    "failed": [],
    "message": "모든 표 칸의 값이 문서에 들어간 것을 다시 읽어 확인했습니다.",
    "notChecked": [
      "중첩 표(표 안의 표)는 분석·편집 대상이 아닙니다",
      "병합된 표 칸의 병합 기하는 검사하지 않습니다",
      "표 칸 재읽기는 쓴 좌표를 그대로 다시 읽는 방식이라 표가 밀렸는지는 감지하지 못합니다",
      "검증 기록 줄은 본문 끝 일반 문단이라 편집기가 지울 수 있습니다"
    ]
  }
}
```

Top level (base64 and report trimmed):

```json
{
  "ok": true,
  "notChecked": [
    "중첩 표(표 안의 표)는 분석·편집 대상이 아닙니다",
    "병합된 표 칸의 병합 기하는 검사하지 않습니다",
    "검증 기록 줄은 본문 끝 일반 문단이라 편집기가 지울 수 있습니다",
    "표 칸 재읽기는 쓴 좌표를 그대로 다시 읽는 방식이라 표가 밀렸는지는 감지하지 못합니다"
  ],
  "state_line": "2026-12-21 15:40 1차: 확인 필요 — 없는칸(필드 없음)",
  "text": "신청서 (테스트 양식)\n성명: 김하늘\n소속: 하늘상회\n연락처: 010-0000-1111\n아래는 표입니다\n신청 항목\t사업자 등록\n사유\t\nhwpx-form-filler 검증 기록: 2026-12-21 15:40 1차: 확인 필요 — 없는칸(필드 없음)"
}
```

Text read back from the saved file:

```
신청서 (테스트 양식)
성명: 김하늘
소속: 하늘상회
연락처: 010-0000-1111
아래는 표입니다
신청 항목	사업자 등록
사유	
hwpx-form-filler 검증 기록: 2026-12-21 15:40 1차: 확인 필요 — 없는칸(필드 없음)
```

What this shows: the three real fields and the cell read back as sent (`verified: true`); `없는칸` is listed in `notFound` and left unfilled — no guessing of a near name; the last body paragraph is the dated line `2026-12-21 15:40 1차: 확인 필요 — 없는칸(필드 없음)`.

## 3. Second pass — the dated line continues, it is not replaced

`fill_form_packed(hwpx_base64=<the filled form>, fields={...same three...}, include_text=true, state_line="mark")`

```json
{
  "ok": true,
  "state_line": "2026-12-21 15:40 1차: 확인 필요 — 없는칸(필드 없음) · 2026-12-21 15:40 2차: 모든 값 확인",
  "fields_verified": {
    "성명": true,
    "소속": true,
    "연락처": true
  },
  "fields_message": "모든 값이 문서에 들어간 것을 다시 읽어 확인했습니다.",
  "notChecked": [
    "중첩 표(표 안의 표)는 분석·편집 대상이 아닙니다",
    "병합된 표 칸의 병합 기하는 검사하지 않습니다",
    "검증 기록 줄은 본문 끝 일반 문단이라 편집기가 지울 수 있습니다",
    "표 칸 재읽기는 쓴 좌표를 그대로 다시 읽는 방식이라 표가 밀렸는지는 감지하지 못합니다"
  ]
}
```

## 4. A cell that does not exist — an error, not a guess

`fill_cells(file_path="samples/form_test.hwpx", edits=[{"table":0,"row":9,"col":9,"value":"x"}])`

```json
{
  "error": "HwpxIndexError: cell coordinates (9, 9) exceed table bounds 2x2"
}
```

(Over MCP this comes back as `{"error": "HwpxIndexError: cell coordinates (9, 9) exceed table bounds 2x2"}`; locally the library exception is raised directly.)

## What is not checked (kept beside every result)

Every fill returns a `notChecked` list: nested tables are outside analyze/edit, merged-cell geometry is not checked, table re-read reads the same coordinate written (so a shifted table is not detected), and the verification line is an ordinary body paragraph any editor can delete.

— rium (hwpx-form-filler)
