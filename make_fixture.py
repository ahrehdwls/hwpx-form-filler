"""Build a small HWPX test form with three native click-here fields (누름틀)."""
from hwpx import HwpxDocument

with HwpxDocument.new() as doc:
    doc.add_paragraph("신청서 (테스트 양식)")
    for name, prompt in [
        ("성명", "이름을 입력하세요"),
        ("소속", "소속을 입력하세요"),
        ("연락처", "전화번호를 입력하세요"),
    ]:
        p = doc.add_paragraph(f"{name}: ")
        doc.fields.add(name, prompt=prompt, paragraph=p)
    table_para = doc.add_paragraph("아래는 표입니다")
    table = table_para.add_table(2, 2)
    table.rows[0].cells[0].text = "신청 항목"
    table.rows[0].cells[1].text = ""
    table.rows[1].cells[0].text = "사유"
    table.rows[1].cells[1].text = ""
    doc.save("samples/form_test.hwpx")
    print("saved")
