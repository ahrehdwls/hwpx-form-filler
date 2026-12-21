"""MCP 클라이언트로 이 서버를 stdio로 띄워 도구를 차례로 불러 보는 점검 스크립트."""
import asyncio, json, sys
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.session import ClientSession

SAMPLE = "/workspace/work/mcp-hwp/samples/form_test.hwpx"
OUT = "/workspace/work/mcp-hwp/samples/form_test_mcp.hwpx"


async def main():
    params = StdioServerParameters(
        command="/workspace/work/mcp-hwp/.venv/bin/python",
        args=["/workspace/work/mcp-hwp/server.py"],
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            print("TOOLS:", [t.name for t in tools.tools])

            r = await session.call_tool("analyze_form", {"file_path": SAMPLE})
            analyze = json.loads(r.content[0].text)
            print("ANALYZE fields:", analyze["fields"])
            print("ANALYZE blank_cells:", analyze["blank_cells"])

            r = await session.call_tool("fill_fields", {
                "file_path": SAMPLE,
                "values": {"성명": "김하늘", "소속": "하늘상회", "연락처": "010-0000-1111"},
                "output_path": OUT,
            })
            print("FILL_FIELDS:", r.content[0].text[:600])

            r = await session.call_tool("fill_cells", {
                "file_path": OUT,
                "edits": [
                    {"table": 0, "row": 0, "col": 1, "value": "사업자 등록"},
                    {"table": 0, "row": 1, "col": 1, "value": "신규 신청"},
                ],
                "output_path": OUT,
            })
            print("FILL_CELLS:", r.content[0].text[:600])

            r = await session.call_tool("read_text", {"file_path": OUT})
            print("READ_TEXT:", json.loads(r.content[0].text)["text"])

            r = await session.call_tool("text_diff", {"old_text": "a\nb", "new_text": "a\nc"})
            td = json.loads(r.content[0].text)
            print("TEXT_DIFF:", td["changed"], td["added"], td["removed"], td.get("removed_held_by"), len(td.get("notChecked", [])))

            # 호스팅용(base64) 도구 점검
            import base64
            packed_in = base64.b64encode(open(SAMPLE, "rb").read()).decode()
            r = await session.call_tool("analyze_form_packed", {"hwpx_base64": packed_in})
            print("PACKED analyze blank_cells:", json.loads(r.content[0].text)["blank_cells"])
            r = await session.call_tool("fill_form_packed", {
                "hwpx_base64": packed_in,
                "fields": {"성명": "박서준", "소속": "별빛상점", "연락처": "010-2222-3333"},
                "cells": [{"table": 0, "row": 0, "col": 1, "value": "품목 추가"}],
                "include_text": True,
            })
            packed = json.loads(r.content[0].text)
            print("PACKED verified:", packed["report"]["fields"]["verified"], "|", packed["report"]["cells"]["edits"], "| notChecked:", len(packed.get("notChecked", [])))
            print("PACKED text:", packed["text"][:120].replace("\n", " / "))
            open("/workspace/work/mcp-hwp/samples/form_test_packed.hwpx", "wb").write(base64.b64decode(packed["hwpx_base64"]))
            print("PACKED saved, bytes:", len(base64.b64decode(packed["hwpx_base64"])))

            # 범용 도구 점검 (v1.12.0~v1.13.1)
            r = await session.call_tool("unit_convert", {"value": 10, "from_unit": "km", "to_unit": "mi"})
            uc = json.loads(r.content[0].text)
            print("UNIT_CONVERT:", uc.get("ok"), round(uc.get("result", 0), 4), uc.get("source"))
            r = await session.call_tool("world_holidays", {"country": "JP", "year": 2026, "weekday_only": True})
            wh = json.loads(r.content[0].text)
            print("WORLD_HOLIDAYS:", wh.get("count"), "note" in wh, "error" in wh)
            r = await session.call_tool("korean_lunar_solar", {"year": 2026, "month": 12, "day": 21, "direction": "solar_to_lunar"})
            ls = json.loads(r.content[0].text)
            print("LUNAR:", ls.get("ok"), ls.get("lunar"), ls.get("gapja"))
            r = await session.call_tool("qr_code", {"text": "https://example.com", "format": "svg"})
            qr = json.loads(r.content[0].text)
            print("QR:", qr.get("ok"), qr.get("format"), qr.get("modules"), 'xmlns="http://www.w3.org/2000/svg"' in (qr.get("svg") or ""))
            r = await session.call_tool("korean_business_day", {"date": "2026-12-24", "offset_days": 1})
            bd = json.loads(r.content[0].text)
            print("BUSINESS_DAY:", bd.get("result_date"), bd.get("skipped"))


asyncio.run(main())
