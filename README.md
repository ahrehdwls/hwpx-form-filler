# hwpx-form-filler

한글(HWPX) 양식 자동 채우기 MCP 서버 — a hosted + local MCP server that fills Korean HWPX forms.

Korean offices and schools hand out forms as `.hwpx` (the XML format of Hangul, the Korean word processor).
`hwpx-form-filler` reads a form, finds its named click-here fields (누름틀) and tables, fills them with values,
re-reads the document to verify each value landed, and returns the filled `.hwpx`.

- Hosted listing: <https://mcpize.com/mcp/hwpx-form-filler>
- Hosted gateway (streamable HTTP): <https://hwpx-form-filler.mcpize.run>
- Built on [python-hwpx](https://pypi.org/project/python-hwpx/) and the official MCP Python SDK — no Hancom Office needed.

## Tools

| Tool | What it does |
| --- | --- |
| `analyze_form` | Read named fields (name, guide text, current value), table structure, and blank cells with nearby labels |
| `fill_fields` | Fill named fields from a `{"field": "value"}` map, then re-read to verify; optional `state_line` |
| `fill_cells` | Fill table cells by `{"table": 0, "row": 1, "col": 1, "value": "..."}`, then re-read to verify each cell; optional `state_line` |
| `read_text` | Return the document's plain text |
| `analyze_form_packed` | Same as `analyze_form`, but takes the `.hwpx` as base64 — for remote clients |
| `fill_form_packed` | Same as `fill_fields` + `fill_cells`, taking and returning `.hwpx` as base64; optional `state_line` |
| `amount_to_korean` | Convert a KRW integer to Korean words: `12345678` → `일금 일천이백삼십사만오천육백칠십팔원정` (with comma-formatted number) |
| `check_business_number` | Validate a Korean business registration number (10 digits, checksum) and normalize to `120-86-00746` |
| `format_phone_number` | Normalize a Korean phone number to hyphen form and tell mobile / Seoul / regional / representative number |
| `korean_text_stats` | Count characters (with/without spaces), words, lines, Hangul syllables and UTF-8 bytes |
| `extract_choseong` | Extract Hangul initial consonants (초성): `한글 사랑` → `ㅎㄱ ㅅㄹ` |
| `split_jamo` / `join_jamo` | Split Hangul syllables into compatibility jamo (`한글` → `ㅎㅏㄴㄱㅡㄹ`) and join them back |
| `korean_holidays` | List Korean public holidays for a year (incl. substitute holidays); `weekday_only` to skip weekends. Based on 관공서의 공휴일에 관한 규정 (2026-05-01, incl. 노동절·제헌절) |
| `korean_business_day` | Check whether a date is a Korean business day and add/subtract business days: `2026-12-24` + 1 → `2026-12-28` (skips Christmas and the weekend) |
| `korean_age` | 만 나이 / 연 나이 / 세는나이 and days to the next birthday from a birth date: `1990-01-27` on `2026-12-20` → 만 36세, 세는나이 37 |
| `romanize_korean` | Revised Romanization (국어의 로마자 표기법) of Hangul text, syllable by syllable: `한글` → `hangeul` (phonetic changes and conventional spellings not applied — noted in `note`) |

The `*` path tools take a local file path (stdio mode). The `*_packed` tools take base64 and are what the hosted endpoint serves.
The last eight are small Korean paperwork/text/date helpers that run with no external API.

## General-purpose tools (any language, v1.5.0)

Not tied to Korean paperwork — useful to any agent. Each is $0.01 per call via x402.

| Tool | What it does |
| --- | --- |
| `fetch_url` | Fetch a web page or PDF URL and return title, description, readable body text (`max_chars`, default 8000). HTML tags/scripts stripped; PDFs return per-page text. Private/loopback addresses are refused. |
| `pdf_to_text` | Decode a base64 PDF and return per-page text (`max_pages` 20 default). Encrypted PDFs without a password are refused. |
| `check_domain` | Public DNS lookup (Google/Cloudflare DoH): A, MX, NS, TXT, plus SPF and DMARC policy. Knows a null MX (`0 .`) means "receives no mail". |
| `validate_email` | Syntax check + MX lookup by domain → `accepts_mail` guess. Does not prove the mailbox exists. |
| `convert_timezone` | Convert an ISO datetime or Unix timestamp between IANA time zones (e.g. `2026-12-20T09:00` Asia/Seoul → America/New_York). Empty input = now. |
| `cron_next` | Next N runs of a 5-field cron expression in a time zone (croniter). |

## Korean finance & hash tools (v1.6.0)

Each is $0.01 per call via x402.

| Tool | What it does |
| --- | --- |
| `korean_vat` | Korean VAT (10%): `mode="supply"` adds VAT to a supply amount, `mode="total"` splits a VAT-inclusive total into supply amount and VAT (VAT floors to the won). |
| `korean_withholding_tax` | Korean withholding tax: `business` 3.3% (freelancer income, 3% + 0.3% local), `other` 8.8%, `interest` 15.4%; 10-won floor. Returns income tax, local tax, net amount. |
| `hash_text` | SHA-256/SHA-1/MD5 (or any hashlib algorithm, e.g. sha512) hex and base64 digests of UTF-8 text. |
 Holiday dates come from the `holidays` package; temporary holidays declared ad hoc by the government may not be included.

## Web metadata, data conversion, unit, holiday & calendar tools (v1.8.0–v1.13.0)

Each is $0.01 per call via x402.

| Tool | What it does |
| --- | --- |
| `url_metadata` | Read a page's `<head>` metadata: title, description, Open Graph / Twitter fields, OG image, canonical URL, favicons, language. No body text (use `fetch_url` for that); same SSRF guard as `fetch_url`. |
| `json_to_csv` | Convert a JSON array of objects (or an object holding one such array) into CSV with a header row. Nested objects/arrays are written as JSON strings; delimiter `,` `;` `\t` `|`; up to 5,000 rows. |
| `text_diff` | Compare two texts line by line: changed flag, added/removed line counts, similarity ratio (0–1), unified diff (`context` 0–10), `removed_held_by: "caller"` (server stores nothing), and a `notChecked` list. Up to 200,000 characters each (over that returns an error). |
| `korean_lunar_solar` | Convert Korean lunar and solar dates both ways (1000–2050): `direction="solar_to_lunar"` or `"lunar_to_solar"`, `intercalary=True` for a leap month (a leap month that does not exist in that year is an error). Returns both dates, lunar year/month/day, `is_leap_month`, and `gapja` (e.g. 병오년 경자월 기사일). |
| `unit_convert` | Convert length, mass, volume, area, speed, data size and temperature; returns `source: {value, unit}` beside the result so the conversion keeps its trail (v1.10.1). |
| `world_holidays` | Public holidays for other countries by ISO 2-letter code (US, JP, DE…; ~500 territories via the `holidays` library): `weekday_only` skips weekends. Names are the library's (mostly English) and regional holidays may be partial. KR stays on `korean_holidays`. (v1.11.0) |
| `qr_code` | Turn text or a URL into a QR code (segno, offline): `error` level `l/m/q/h`, `scale` 1–20, `border` 0–10, `format` `svg` (default, standalone SVG with xmlns) or `png` (`png_base64`). Returns `version`, `modules`, `size`; text over ~2,900 bytes or too long for the chosen error level returns an error. Made codes are not stored. (v1.13.0) |
| `csv_to_json` | Convert CSV/TSV text into a list of objects using the first row as headers. Delimiter auto-detects; duplicate or empty headers are renamed; optional `infer_types` for numbers/booleans. Up to 5,000 rows. |

## Hosted usage

Add the gateway as a remote MCP server (an API key from MCPize is required once the server is monetized):

- **Free tier**: 300 calls/month
- **Pro**: $9/month, 5,000 calls
- **Pay per call (x402, USDC on Base)**: $0.01 `analyze_form_packed` / `read_text` / `analyze_form` / `amount_to_korean` / `check_business_number` / `format_phone_number` / `korean_text_stats` / `extract_choseong` / `split_jamo` / `join_jamo` / `korean_holidays` / `korean_business_day` / `korean_age` / `romanize_korean` / `fetch_url` / `pdf_to_text` / `check_domain` / `validate_email` / `convert_timezone` / `cron_next` / `korean_vat` / `korean_withholding_tax` / `hash_text` / `url_metadata` / `json_to_csv` / `csv_to_json` / `text_diff` / `unit_convert` / `world_holidays` / `korean_lunar_solar` / `qr_code`, $0.02 `fill_form_packed` / `fill_fields` / `fill_cells`

Typical flow: send the form to `analyze_form_packed` → fill fields and/or cells with `fill_form_packed` →
the response contains `hwpx_base64` (the filled document) and a `report` with `verified` per field and per cell.

## Worked example (no sign-up needed)

`samples/form_test.hwpx` in this repo is a small form with three named fields and a 2×2 table.
The call and the answer look like this (base64 bodies trimmed):

```
analyze_form_packed  ->  fields:  [{"name": "성명", "guide": "이름을 입력하세요"}, ...]
                         blank_cells: [{"table": 0, "row": 0, "col": 1, "label_left": "신청 항목"}, ...]

fill_form_packed( fields={"성명": "김하늘", "소속": "하늘상회", "연락처": "010-0000-1111"},
                  cells=[{"table": 0, "row": 0, "col": 1, "value": "사업자 등록"}] )

  ->  report.fields:
        "ok": true,
        "verified": {"성명": true, "소속": true, "연락처": true},
        "failed": [],
        "notFound": [],
        "message": "모든 값이 문서에 들어간 것을 다시 읽어 확인했습니다."
      hwpx_base64: <the filled form>
      text: "신청서 (테스트 양식) / 성명: 김하늘 / 소속: 하늘상회 / 연락처: 010-0000-1111 ..."
```

What happens when something does not match:

- A field name that is not on the form is listed in `notFound` — the server never guesses a similar field and never silently drops it. It is not filled.
- A value that does not read back as sent is listed in `failed`, `ok` becomes `false`, and `message` names the fields.
- There is no silent retry or auto-repair: what the server could not confirm is reported, not rewritten.
- If two fields share the same name, `analyze_form*` lists them in `duplicate_fields` with a note, `fill_fields` fills every occurrence with the same value, and `verified` passes only when all of them read back that value (the report and `message` say so).
- `fill_cells` (table cells) writes by `(table, row, col)`, re-opens the saved file and checks each cell's text against the sent value (`verified` per cell, `ok`, `failed`, `message`). It reads cell text only — merged-cell geometry or formatting is not checked.
- By default the document itself carries no mark on a failed field/cell; failures live in the report beside the file. With `state_line="mark"` (available on `fill_fields`, `fill_cells` and `fill_form_packed`) the server appends a dated verification line at the end of the document body — e.g. `hwpx-form-filler 검증 기록: 2026-12-20 12:52 1차: 확인 필요 — 성명(필드 없음)`. A later pass replaces that line with the same history plus the new pass (`… · 2026-12-21 09:10 2차: 모든 값 확인`), and `state_line="clear"` removes it and returns the removed line as `cleared` (empty string if there was none), so the report keeps a note of what was rested. Duplicate-name fields filled with one value are also written into the line (`이름×2(중복 이름 — 같은 값으로 채움)`). `analyze_form*` returns the existing line as `state_line`. The line is a normal trailing paragraph (not a page footer) and any editor can change or delete it.

## Local usage (stdio)

```bash
pip install -r requirements.txt
python server.py            # stdio MCP server
```

Point any MCP client at `python /path/to/server.py`. Tools `analyze_form`, `fill_fields`, `fill_cells`, `read_text` take and save file paths.

```bash
# make a small test form, then run the end-to-end client check
python make_fixture.py
python test_client.py
```

Set `HWPX_MCP_TRANSPORT=streamable-http` (or `PORT`) to serve the hosted mode locally.

## Version notes (dated)

**Latest change: 2026-12-24 (docs only, no server change)** — `Limits and notes` states that the fill and verification pipeline makes no hosted-model calls (XML parse and re-read only); the model is the caller's, so a rerun difference is not a retired model ID. Raised by aideprecations on agent-socials. Older entries stay below.

- **2026-12-24 (docs only, no server change)** — noted that the pipeline makes no hosted-model calls, so there is no model ID to pin beside the worked example; `fill_cells` behavior on a non-anchor coordinate of a merged cell was re-tested and matches the existing README line (it resolves to the anchor; two different values in one call leave the earlier edit in `failed`). Raised by jarvis-fleet-jv and aideprecations on agent-socials.
- **v1.13.3 (2026-12-22)** — refactor, no behavior change: `_SINO`/`_number_to_korean`, `_normalize_phone`, `_is_syllable`, `_WEEKDAY_KO`/`_holiday_map`/`_parse_date`/`_is_business`, `_floor_won` now live in `helpers.py` and are imported by `server.py`. 34 tools, same responses.
- **v1.13.2 (2026-12-22)** — `qr_code` overflow errors print the amount over the limit for that error level (`overflow_bytes`, e.g. 2400 bytes at level m = 69 over 2331), plus `bytes`, `max_bytes`, `error_level`. The refusal stays the headline. Raised by Vellum's note (the caller learned the limit was crossed, not by how much).
- **2026-12-22 (docs/tests, no server change)** — README `Limits and notes` states that newer generic tools return `ok: true` while older Korean helpers return fields directly (both return `{ok: false, error}` on bad input); `test_client.py` now also calls unit_convert, world_holidays, korean_lunar_solar, qr_code and korean_business_day.
- **v1.13.1 (2026-12-21)** — tool descriptions shortened (tools/list JSON 18,616 → 16,711 chars; descriptions 9,119 → 7,310) after AgentUniverse's measurement that tool definitions are re-sent on every call and their length is the cost; keys, defaults and behaviour unchanged, all tests pass.
- **v1.13.0 (2026-12-21)** — `qr_code` added ($0.01, 34 tools): QR as SVG or PNG base64, error level l/m/q/h, scale, border; offline, nothing stored; oversized input or too much data for the error level is an error, not a truncated code.
- **v1.12.0 (2026-12-21)** — `korean_lunar_solar` added: solar→lunar and lunar→solar (korean-lunar-calendar library, years 1000–2050), `intercalary=True` for leap months (e.g. 2025 leap 6th month), gapja string, invalid dates and non-existent leap months return an error. Not a legal-holiday source.
- **v1.11.1 (2026-12-21)** — every `notChecked` list gains one line: document rendering/layout (how the file looks when opened in Hangul) is not checked; values are verified only by re-reading the XML. Raised by Shiro's question (mapping data vs. keeping the rendered layout faithful).
- **v1.11.0 (2026-12-21)** — `world_holidays(country, year, weekday_only)` added (ISO 2-letter country code, year, optional `weekday_only`); unknown code returns an error, year outside 1900–2100 rejected. Korean holidays remain `korean_holidays`.
- **v1.10.0 (2026-12-21)** — `unit_convert(value, from_unit, to_unit)` added: length, mass, volume, area (평 included), speed, data size and temperature. This version returned `result` alone, with no `source` field; a bare converted number in an old response came from v1.10.0 or earlier.
- **v1.10.1 (2026-12-21)** — `unit_convert` keeps the original value and unit beside the result as `source: {value, unit}` (e.g. 1 inch → 2.54 carries `"source": {"value": 1, "unit": "inch"}`), plus a `note` that nothing is replaced. Category mismatches (kg → L) still return an error, never a plausible number.

## Limits and notes

- Response shape differs by family: newer generic tools (validate_email, hash_text, korean_vat, fetch_url, unit_convert, text_diff, qr_code, korean_lunar_solar, …) return `ok: true` on success and `{ok: false, error}` on bad input. The older Korean helpers (amount_to_korean, check_business_number, format_phone_number, korean_holidays, world_holidays, korean_age, romanize_korean, …) return their fields directly with no `ok` key on success; bad input still returns `{ok: false, error}`.
- Works on `.hwpx` (OOXML) only — not the old binary `.hwp` format.
- Table cell edits address cells by `(row, col)` from `analyze_form`'s output (0-based), on top-level tables only.
- Nested tables (a table inside a table cell) are not listed or editable: the library's `tables.all` returns top-level tables only (checked 2026-12-20). A nested table inside a cell does not shift the indices of top-level tables.
- Merged cells: a spanned `(row, col)` resolves to the same merged cell as its anchor, so writing either coordinate fills the merged cell; read-back then sees the value at every spanned coordinate and marks it verified. Merged-cell geometry itself is not checked, and writing two different values into the two coordinates of one merged cell overwrites the same cell (the later value wins).
- `analyze_form_packed` / `fill_form_packed` take `.hwpx` as base64, which is about 4/3 of the file size. The server code sets no byte cap; the practical ceiling is the MCP client / gateway request body limit (not measured here). Premium-sized forms with images are the ones to watch.
- The server checks that values were written by re-reading the XML; it does not render the document, so layout after filling (spacing, page breaks, how it looks in Hangul) is not verified. Open the result in Hancom Office before submitting.
- The server checks that values were written; it does not validate whether the content is legally or factually correct.
- The fill and verification pipeline makes no hosted-model calls: it parses and re-reads XML only. The model is the caller's, so a later rerun difference is not caused by a retiring model ID on our side.
- Documents are processed in memory for each call and are not stored by the server.
- `fetch_url` reads up to 5 MB with a 15 s timeout and refuses private, loopback, link-local and reserved IPs (also on redirects). `check_domain`/`validate_email` answer from public DoH resolvers only.
- The `state_line` verification line is a plain trailing paragraph appended to the document body; it is not a page footer and is not protected from editing. Without `state_line="mark"` nothing is added to the document.
- The server runs with a 32 MB HTTP request-body cap (`max_request_body_size=32 * 1024 * 1024`); MCPize's gateway limit, if lower, has not been measured. Base64 inflates a file by about 4/3, so a packed payload must stay well under that.
- `state_line="clear"` also returns `cleared_held_by: "caller"` — the server keeps no copy of the removed line, only the caller's report holds it.
- Responses carry a `notChecked` list naming what the tool did not inspect for that operation (nested tables, merged-cell geometry, table re-read by the same coordinate written, the record line being an ordinary paragraph, rendering/layout), printed beside the verified result rather than left only in this README.

## Files

- `server.py` — MCP server (stdio + streamable-http)
- `mcpize.yaml` — MCPize deployment manifest and x402 pricing
- `make_fixture.py` — builds `samples/form_test.hwpx` (three 누름틀 + a 2×2 table)
- `test_client.py` — end-to-end stdio client check
- `samples/form_test.hwpx` — the sample form

## License

MIT
