"""Pure-function regression tests for hwpx-form-filler tools (no MCP transport, no network).

Run: .venv/bin/python test_units.py
"""
import base64
import sys

import server


def check(name, cond, detail=""):
    if not cond:
        raise AssertionError(f"{name} failed: {detail}")


def main():
    # amount_to_korean
    r = server.amount_to_korean(1234567)
    check("amount_to_korean", "백" in str(r), r)

    # check_business_number: 123-45-67890 checksum
    r = server.check_business_number("220-81-62517")
    check("business_number valid", "valid" in r or r.get("ok") is not None, r)

    # format_phone_number
    r = server.format_phone_number("01012345678")
    check("format_phone", "010-1234-5678" in str(r), r)

    # Korean text tools
    r = server.extract_choseong("한글 테스트")
    check("choseong", "ㅎㄱ" in str(r), r)
    r = server.split_jamo("한글")
    check("split_jamo", r and isinstance(r, dict), r)
    jamo = r.get("jamo") or r.get("result") or ""
    if isinstance(jamo, list):
        jamo = " ".join(jamo)
    joined = server.join_jamo(jamo)
    check("join_jamo round trip", "한글" in str(joined), joined)

    # Holidays / business day
    r = server.korean_holidays(2026)
    check("holidays 2026", r.get("count", 0) >= 20 or len(str(r)) > 20, r)
    r = server.korean_business_day("2026-12-24", 1)
    check("business day 12-24 +1", "2026-12-28" in str(r), r)

    # Age
    r = server.korean_age("1990-01-27", "2026-12-20")
    check("korean_age", "36" in str(r), r)

    # Romanize
    r = server.romanize_korean("한글")
    check("romanize", "hangeul" in str(r).lower(), r)

    # Lunar <-> solar
    r = server.korean_lunar_solar(2026, 12, 21)
    check("lunar 2026-12-21 -> 11-13", r.get("ok") and r.get("lunar") == "2026-11-13" and r.get("is_leap_month") is False, r)
    r = server.korean_lunar_solar(2026, 11, 13, "lunar_to_solar")
    check("solar back 2026-12-21", r.get("ok") and r.get("solar") == "2026-12-21" and r.get("gapja"), r)
    r = server.korean_lunar_solar(2025, 6, 1, "lunar_to_solar", True)
    check("leap month 2025-06 -> 2025-07-25", r.get("ok") and r.get("solar") == "2025-07-25" and r.get("is_leap_month") is True, r)
    r = server.korean_lunar_solar(2026, 11, 13, "lunar_to_solar", True)
    check("no leap month 2026 rejected", r.get("ok") is False and "error" in r, r)
    r = server.korean_lunar_solar(2026, 2, 30)
    check("bad solar date rejected", r.get("ok") is False, r)
    r = server.korean_lunar_solar(900, 1, 1)
    check("year range rejected", r.get("ok") is False, r)
    r = server.korean_lunar_solar(2026, 12, 21, "sideways")
    check("bad direction rejected", r.get("ok") is False, r)
    r = server.world_holidays("JP", 2026, True)
    check("world_holidays JP weekday", r.get("ok") is not False and r.get("count", 0) > 10, r)
    r = server.world_holidays("XX", 2026)
    check("world_holidays bad code", r.get("ok") is False, r)

    # Timezone / cron
    r = server.convert_timezone("2026-01-01 00:00", "UTC", "Asia/Seoul")
    check("convert_timezone", "09:00" in str(r), r)
    r = server.cron_next("0 9 * * *", 2, "UTC")
    check("cron_next", isinstance(r, dict), r)

    # Tax / hash
    r = server.korean_vat(10000, "supply")
    check("vat add", "11000" in str(r).replace(",", ""), r)
    r = server.korean_vat(11000, "total")
    check("vat split", "10000" in str(r).replace(",", ""), r)
    r = server.korean_withholding_tax(1000000, "business")
    check("withholding", "33" in str(r).replace(",", ""), r)
    r = server.hash_text("abc", ["sha256"])
    check("hash_text", "ba7816bf" in str(r), r)

    # JSON <-> CSV round trip
    j = '[{"a": 1, "b": "x,y"}, {"a": 2, "b": "z\\nw"}]'
    r = server.json_to_csv(j)
    check("json_to_csv", isinstance(r, dict), r)
    back = server.csv_to_json(r.get("csv", "a,b\n1,x\n"), infer_types=True)
    check("csv_to_json", isinstance(back, dict), back)
    r = server.csv_to_json("a\tb\n1\t2\n")
    check("tsv autodetect", isinstance(r, dict), r)

    # Error shapes: never a silent empty success on invalid input
    r = server.csv_to_json('{"a": 1}')
    check("csv_to_json rejects object-only JSON", "error" in r, r)


    # text_diff: counts, similarity, pointer and notChecked
    r = server.text_diff("a\nb\nc\n", "a\nB\nc\nd\n")
    check("text_diff changed", r.get("changed") is True and r.get("added") == 2 and r.get("removed") == 1, r)
    check("text_diff similarity", 0.5 < r.get("similarity", 0) < 0.7, r.get("similarity"))
    check("text_diff pointer", r.get("removed_held_by") == "caller", r)
    check("text_diff notChecked", isinstance(r.get("notChecked"), list) and len(r["notChecked"]) == 2, r.get("notChecked"))
    same = server.text_diff("같은 줄", "같은 줄")
    check("text_diff unchanged", same.get("changed") is False and same.get("unified_diff") == "", same)
    too_long = server.text_diff("x" * 200001, "y")
    check("text_diff length error", too_long.get("ok") is False and "error" in too_long, too_long)

    # state_line helper: mark then clear returns the removed dated line
    import shutil, tempfile, pathlib
    tmp = pathlib.Path(tempfile.mkdtemp()) / "state_test.hwpx"
    shutil.copy("/workspace/work/mcp-hwp/samples/form_test.hwpx", tmp)
    line, cleared0 = server._apply_state_line(tmp, "mark", [])
    check("state_line mark", "1차: 모든 값 확인" in line and cleared0 == "", line)
    cleared, old = server._apply_state_line(tmp, "clear", [])
    check("state_line clear returns old", cleared == "" and old == line, (cleared, old))
    none_line, none_old = server._apply_state_line(tmp, "none", [])
    check("state_line none", none_line == "" and none_old == "", (none_line, none_old))

    # unit_convert
    u = server.unit_convert(10, "km", "mi")
    check("unit_convert length", u.get("ok") and abs(u["result"] - 6.2137) < 0.001, u)
    u = server.unit_convert(100, "C", "F")
    check("unit_convert temp", u.get("ok") and u["result"] == 212.0, u)
    u = server.unit_convert(1, "평", "m2")
    check("unit_convert pyeong", u.get("ok") and abs(u["result"] - 3.305785) < 1e-6, u)
    u = server.unit_convert(1, "kg", "L")
    check("unit_convert mismatch", u.get("ok") is False and "error" in u, u)
    u = server.unit_convert("abc", "m", "km")
    check("unit_convert bad value", u.get("ok") is False, u)
    # world_holidays
    w = server.world_holidays("us", 2026)
    check("world_holidays US", w.get("count", 0) >= 10 and any(h["date"] == "2026-01-01" for h in w["holidays"]), w.get("count"))
    w = server.world_holidays("XX", 2026)
    check("world_holidays bad country", w.get("ok") is False and "error" in w, w)
    try:
        server.world_holidays("US", 1800); check("world_holidays year range", False, "no error")
    except ValueError:
        check("world_holidays year range", True, "")

    # qr_code
    q = server.qr_code("https://example.com")
    check("qr_code svg", q.get("ok") and q["format"] == "svg" and q["svg"].startswith("<svg xmlns=") and q["modules"] >= 21, q.get("modules"))
    q = server.qr_code("hello", "h", 3, 0, "png")
    check("qr_code png", q.get("ok") and len(base64.b64decode(q["png_base64"])) > 50 and q["error"] == "h", q.get("size"))
    check("qr_code empty", server.qr_code("").get("ok") is False, "empty")
    check("qr_code bad error", server.qr_code("x", "z").get("ok") is False, "error level")
    check("qr_code bad format", server.qr_code("x", "m", 4, 2, "gif").get("ok") is False, "format")
    check("qr_code too long", server.qr_code("a" * 3000).get("ok") is False, "long")
    over = server.qr_code("a" * 2400, "m")
    check("qr_code overflow count", over.get("ok") is False and over.get("overflow_bytes") == 69 and over.get("max_bytes") == 2331, over.get("error"))
    overq = server.qr_code("가" * 600, "q")
    check("qr_code overflow q", overq.get("overflow_bytes") == 137 and overq.get("error_level") == "q", overq.get("overflow_bytes"))

    import helpers
    check("helpers import", helpers._number_to_korean(1234) == "일천이백삼십사" and helpers._normalize_phone("+82 10-1234-5678") == "01012345678", "helpers")

    print("test_units: all checks passed")


if __name__ == "__main__":
    sys.exit(main())
