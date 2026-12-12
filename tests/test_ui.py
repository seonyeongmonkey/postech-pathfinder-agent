"""담당자 화면: LLM 없이 열리는지와 업로드 파서 (lec02_04 Streamlit)."""

import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = str(ROOT / "src" / "pathfinder" / "ui" / "app.py")


def test_upload_roundtrip(tmp_path):
    from pathfinder.parsers.receipts import claims_from_upload, write_upload_xlsx
    from pathfinder.parsers.testset import load_testset

    ts = load_testset()
    src = [c for c in ts.claims if c.claim_id in ("PF-015", "PF-016")]
    write_upload_xlsx(src, tmp_path / "u.xlsx")
    got = claims_from_upload("u.xlsx", (tmp_path / "u.xlsx").read_bytes())
    assert [c.model_dump(exclude={"set_name"}) for c in got] == [c.model_dump(exclude={"set_name"}) for c in src]
    with pytest.raises(ValueError, match="신청건 정보"):
        claims_from_upload("r.csv", "신청ID,항목번호,영수증번호,신청 항목,내역,결제일,통화,결제 금액(결제 통화),신청 원화금액(원),증빙 첨부\n"
                           "X,1,R1,항공료,항공권,2026-11-01,KRW,1000,1000,Y\n".encode("utf-8"))


def test_app_pages_render_without_llm(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("PF_UI_DB", str(tmp_path / "ui.db"))
    import pathfinder.ui.service as svc
    monkeypatch.setattr(svc, "UI_DB", tmp_path / "ui.db")
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception
    for page in ("정산 접수", "계획서 접수", "발송함", "품질 지표", "대기열"):
        at.sidebar.radio[0].set_value(page).run()
        assert not at.exception, page
