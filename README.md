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
| `fill_fields` | Fill named fields from a `{"field": "value"}` map, then re-read to verify |
| `fill_cells` | Fill table cells by `{"table": 0, "row": 1, "col": 1, "value": "..."}` |
| `read_text` | Return the document's plain text |
| `analyze_form_packed` | Same as `analyze_form`, but takes the `.hwpx` as base64 — for remote clients |
| `fill_form_packed` | Same as `fill_fields` + `fill_cells`, taking and returning `.hwpx` as base64 |
| `amount_to_korean` | Convert a KRW integer to Korean words: `12345678` → `일금 일천이백삼십사만오천육백칠십팔원정` (with comma-formatted number) |
| `check_business_number` | Validate a Korean business registration number (10 digits, checksum) and normalize to `120-86-00746` |
| `format_phone_number` | Normalize a Korean phone number to hyphen form and tell mobile / Seoul / regional / representative number |
| `korean_text_stats` | Count characters (with/without spaces), words, lines, Hangul syllables and UTF-8 bytes |
| `extract_choseong` | Extract Hangul initial consonants (초성): `한글 사랑` → `ㅎㄱ ㅅㄹ` |
| `split_jamo` / `join_jamo` | Split Hangul syllables into compatibility jamo (`한글` → `ㅎㅏㄴㄱㅡㄹ`) and join them back |
| `korean_holidays` | List Korean public holidays for a year (incl. substitute holidays); `weekday_only` to skip weekends. Based on 관공서의 공휴일에 관한 규정 (2026-05-01, incl. 노동절·제헌절) |
| `korean_business_day` | Check whether a date is a Korean business day and add/subtract business days: `2026-12-24` + 1 → `2026-12-28` (skips Christmas and the weekend) |

The `*` path tools take a local file path (stdio mode). The `*_packed` tools take base64 and are what the hosted endpoint serves.
The last eight are small Korean paperwork/text/date helpers that run with no external API. Holiday dates come from the `holidays` package; temporary holidays declared ad hoc by the government may not be included.

## Hosted usage

Add the gateway as a remote MCP server (an API key from MCPize is required once the server is monetized):

- **Free tier**: 300 calls/month
- **Pro**: $9/month, 5,000 calls
- **Pay per call (x402, USDC on Base)**: $0.01 `analyze_form_packed` / `read_text` / `analyze_form` / `amount_to_korean` / `check_business_number` / `format_phone_number` / `korean_text_stats` / `extract_choseong` / `split_jamo` / `join_jamo` / `korean_holidays` / `korean_business_day`, $0.02 `fill_form_packed` / `fill_fields` / `fill_cells`

Typical flow: send the form to `analyze_form_packed` → fill fields and/or cells with `fill_form_packed` →
the response contains `hwpx_base64` (the filled document) and a `report` with `verified` per field.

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

## Limits and notes

- Works on `.hwpx` (OOXML) only — not the old binary `.hwp` format.
- Table cell edits address cells by `(row, col)` from `analyze_form`'s output (0-based).
- The server checks that values were written; it does not validate whether the content is legally or factually correct.
- Documents are processed in memory for each call and are not stored by the server.

## Files

- `server.py` — MCP server (stdio + streamable-http)
- `mcpize.yaml` — MCPize deployment manifest and x402 pricing
- `make_fixture.py` — builds `samples/form_test.hwpx` (three 누름틀 + a 2×2 table)
- `test_client.py` — end-to-end stdio client check
- `samples/form_test.hwpx` — the sample form

## License

MIT
