"""docs/plans/31 阶段 B 测试：ZIP 原型包安全摄取 → 页面清单 → 复用分块/证据/分析链路。

覆盖：防穿越/压缩炸弹/加密拒绝/成员与页面上限/超大页跳过、非 ZIP 与非 HTML 包提示、
index.html 入口与资源目录排除、页面分区投影、manifest 重解析不变、chunker/大纲、
上传+分析+重解析 API 闭环（requirement_htmlzip_v1 命名空间）、性能冒烟（含阶段 A 大页面回归）。
"""

import base64
import io
import json
import time
import zipfile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.ingest import extractors
from app.ingest.extractors import extract_html, extract_html_zip
from app.main import app
from app.requirement import extractor as req_extractor
from app.requirement.chunker import build_document_outline, chunk_document

PAGE_LEAVE = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>请假申请</title></head>
<body>
<h1>请假申请</h1>
<p>员工提交请假申请，由部门主管审批。</p>
<h2>填写申请</h2>
<form>
<label for="days">请假天数</label>
<input id="days" name="days" type="number" required min="1" max="30" placeholder="请输入请假天数">
<label for="reason">请假事由</label>
<textarea id="reason" name="reason" required minlength="5" maxlength="200" placeholder="请说明请假原因"></textarea>
<button type="submit">提交申请</button>
<a href="policy.html">请假管理制度</a>
</form>
<script>ignore_me()</script>
</body></html>"""

PAGE_EXPENSE = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>报销申请</title></head>
<body>
<h1>报销申请</h1>
<p>员工提交费用报销单，附发票照片。</p>
<form>
<label for="amount">报销金额</label>
<input id="amount" name="amount" type="number" required min="0.01" placeholder="请输入报销金额">
<button type="submit">提交报销单</button>
</form>
</body></html>"""

PAGE_INDEX = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>员工自助</title></head>
<body>
<h1>员工自助</h1>
<p><a href="leave.html">请假申请</a> <a href="expense.html">报销申请</a></p>
</body></html>"""


def _make_zip(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def _sample_zip() -> bytes:
    return _make_zip(
        {
            "index.html": PAGE_INDEX.encode("utf-8"),
            "leave.html": PAGE_LEAVE.encode("utf-8"),
            "expense.html": PAGE_EXPENSE.encode("utf-8"),
            "resources/css/style.css": b"body{}",
            "data/document.js": b"var d = {};",
            "plugins/axure.js": b"// runtime",
            "images/logo.png": b"\x89PNG fake",
        }
    )


# ---------- 安全与上限 ----------

def test_zip_traversal_rejected():
    data = _make_zip({"../evil.html": PAGE_LEAVE.encode("utf-8")})
    with pytest.raises(ValueError, match="路径穿越"):
        extract_html_zip(data)


def test_zip_absolute_path_rejected():
    data = _make_zip({"/etc/evil.html": PAGE_LEAVE.encode("utf-8")})
    with pytest.raises(ValueError, match="路径穿越"):
        extract_html_zip(data)


def test_zip_encrypted_member_rejected():
    # 真实加密 ZIP（系统 zip -P secret 生成，标准 ZipCrypto）；读取须明确拒绝而非解出乱码
    encrypted = base64.b64decode(
        "UEsDBBQACQAIAEZ0h138Jp7LWgAAAGcAAAAKABwAaW5kZXguaHRtbFVUCQADY1MWa2NTFmt1eAsAAQT1AQAABAAAAABZTEyUNnmXeAIEJOdPYi3KxWGiHKueqZwKUM5GWtFI+tAFbN5xUtDQY7F+HEQsbKGwSlo9BHFmQZLhBKSB45DKUYXeG8aspRuluErWuJEkzyU7jdmFWqhQUmhQSwcI/Caey1oAAABnAAAAUEsBAh4DFAAJAAgARnSHXfwmnstaAAAAZwAAAAoAGAAAAAAAAQAAAKSBAAAAAGluZGV4Lmh0bWxVVAUAA2NTFmt1eAsAAQT1AQAABAAAAABQSwUGAAAAAAEAAQBQAAAArgAAAAAA"
    )
    with pytest.raises(ValueError, match="加密"):
        extract_html_zip(encrypted)


def test_zip_compression_bomb_rejected():
    data = _make_zip({"index.html": b"\x00" * (1100 * 1024)})  # 1.1MB 高压缩比
    with pytest.raises(ValueError, match="压缩比异常"):
        extract_html_zip(data)


def test_zip_member_cap_rejected(monkeypatch):
    monkeypatch.setattr(extractors, "_ZIP_MAX_MEMBERS", 3)
    data = _make_zip(
        {
            "index.html": PAGE_INDEX.encode("utf-8"),
            "a.css": b"a",
            "b.js": b"b",
            "c.png": b"c",
        }
    )
    with pytest.raises(ValueError, match="成员过多"):
        extract_html_zip(data)


def test_zip_page_cap_rejected(monkeypatch):
    monkeypatch.setattr(extractors, "_ZIP_MAX_PAGES", 2)
    data = _make_zip(
        {
            "index.html": PAGE_INDEX.encode("utf-8"),
            "leave.html": PAGE_LEAVE.encode("utf-8"),
            "expense.html": PAGE_EXPENSE.encode("utf-8"),
        }
    )
    with pytest.raises(ValueError, match="页面过多"):
        extract_html_zip(data)


def test_zip_oversized_page_skipped_with_warning(monkeypatch):
    monkeypatch.setattr(extractors, "_ZIP_MAX_PAGE_HTML_BYTES", 500)
    data = _make_zip(
        {
            "index.html": PAGE_INDEX.encode("utf-8"),
            "big.html": PAGE_LEAVE.encode("utf-8"),  # > 500 bytes → 跳过
        }
    )
    parsed = extract_html_zip(data)
    assert parsed["diagnosis"]["page_count"] == 1
    assert any("big.html" in warning for warning in parsed["diagnosis"]["warnings"])


def test_zip_not_a_zip_rejected():
    with pytest.raises(ValueError, match="不是有效的 ZIP"):
        extract_html_zip(b"this is not a zip")


def test_zip_without_html_rejected():
    data = _make_zip({"assets/a.txt": b"hello", "assets/b.png": b"\x89PNG"})
    with pytest.raises(ValueError, match="未找到可解析的 HTML 页面"):
        extract_html_zip(data)


# ---------- 页面发现与投影 ----------

def test_zip_pages_entry_and_runtime_dirs():
    parsed = extract_html_zip(_sample_zip())
    diagnosis = parsed["diagnosis"]
    assert diagnosis["entry_page"] == "index.html"
    assert diagnosis["page_count"] == 3
    assert diagnosis["runtime_files_ignored"] == 3  # resources/data/plugins 各 1
    assert diagnosis["asset_files_ignored"] == 1  # images/logo.png
    titles = {page["title"] for page in parsed["pages"]}
    assert titles == {"员工自助", "请假申请", "报销申请"}
    assert parsed["title"] == "员工自助"
    # 页面证据边界：leave 页表单分区的原文条目进入对应 section（原子条目）
    leave_form_section = next(
        s for s in parsed["sections"] if "请输入请假天数" in s["evidence_text"]
    )
    assert leave_form_section["heading_path"] == ["请假申请", "填写申请"]
    assert "请输入请假天数" in leave_form_section["evidence_text"]
    assert "min=1" in leave_form_section["evidence_text"]
    assert "required" in leave_form_section["evidence_text"]
    assert "ignore_me" not in parsed["text"]


def test_zip_reparse_manifest_invariant():
    from_bytes = extract_html_zip(_sample_zip())
    from_manifest = extract_html_zip(from_bytes["source"])
    assert from_manifest["text"] == from_bytes["text"]
    assert from_manifest["sections"] == from_bytes["sections"]
    assert from_manifest["diagnosis"]["page_count"] == from_bytes["diagnosis"]["page_count"]


def test_zip_gbk_filename_member_still_parsed():
    # 真实 Axure 交付常见 GBK 文件名（zipfile 以 cp437 呈现为乱码）；页面标题取自 HTML <title>
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("║≤╠¿┐≥╝▄─ú░σ/index.html", PAGE_LEAVE.encode("utf-8"))
    parsed = extract_html_zip(buffer.getvalue())
    assert parsed["diagnosis"]["page_count"] == 1
    assert parsed["title"] == "请假申请"


def test_zip_member_name_gbk_roundtrip():
    # 易用性：无 UTF-8 标志的中文成员名（zipfile 按 cp437 呈现为乱码）→ 还原真实名
    utf8_mojibake = zipfile.ZipInfo("Σ╕╗τòîΘ¥ó.html")  # UTF-8 字节未置标志（macOS zip 常见）
    utf8_mojibake.flag_bits = 0x0
    assert extractors._zip_member_name(utf8_mojibake) == "主界面.html"
    gbk_mojibake = zipfile.ZipInfo("主界面.html".encode("gbk").decode("cp437"))
    gbk_mojibake.flag_bits = 0x0
    assert extractors._zip_member_name(gbk_mojibake) == "主界面.html"
    ascii_info = zipfile.ZipInfo("index.html")
    ascii_info.flag_bits = 0x0
    assert extractors._zip_member_name(ascii_info) == "index.html"
    utf8_info = zipfile.ZipInfo("主界面.html")
    utf8_info.flag_bits = 0x800
    assert extractors._zip_member_name(utf8_info) == "主界面.html"


# ---------- chunker / 大纲 ----------

def test_zip_chunker_and_outline():
    parsed = extract_html_zip(_sample_zip())
    chunks = chunk_document(parsed, "html_zip")
    assert chunks, "应产出分块"
    assert all(chunk.evidence_text for chunk in chunks)
    assert all(chunk.section for chunk in chunks)
    outline = build_document_outline(parsed, "html_zip")
    assert "请假申请" in outline and "报销申请" in outline


# ---------- 性能冒烟（阶段 A 回归 + 阶段 B 多页面，宽松上限防 CI 抖动） ----------

def test_perf_large_single_html_under_5s():
    # 阶段 A 已有模块性能回归：3000 控件大页面
    rows = []
    for index in range(3000):
        rows.append(
            f'<label for="f{index}">字段{index}</label>'
            f'<input id="f{index}" name="f{index}" required minlength="2" placeholder="请输入字段{index}">'
        )
    page = f"<html><head><meta charset='utf-8'><title>大表单</title></head><body><h1>大表单</h1><form>{''.join(rows)}</form></body></html>"
    started = time.perf_counter()
    parsed = extract_html(page.encode("utf-8"))
    elapsed = time.perf_counter() - started
    assert parsed["diagnosis"]["control_count"] == 3000
    assert elapsed < 5.0, f"3000 控件页面解析 {elapsed:.2f}s 超 5s 上限"


def test_perf_many_page_zip_under_5s():
    # 阶段 B 未开发模块性能：40 页原型包
    entries = {"index.html": PAGE_INDEX.encode("utf-8")}
    for index in range(40):
        page = (
            f"<html><head><meta charset='utf-8'><title>功能页{index}</title></head><body>"
            f"<h1>功能页{index}</h1><form><input required placeholder='输入{index}'>"
            f"<button>保存{index}</button></form><p>功能页{index}的业务说明文字。</p></body></html>"
        )
        entries[f"page{index}.html"] = page.encode("utf-8")
    started = time.perf_counter()
    parsed = extract_html_zip(_make_zip(entries))
    elapsed = time.perf_counter() - started
    assert parsed["diagnosis"]["page_count"] == 41
    assert elapsed < 5.0, f"41 页原型包解析 {elapsed:.2f}s 超 5s 上限"


# ---------- API 全链路（mock LLM） ----------

def _zip_requirements_json(chunk_index: int) -> str:
    # 分块顺序：index 页(0) → 请假申请页 h1 节(1) → 填写申请表单节(2) → 报销申请页(3)
    quotes = {0: "员工自助", 1: "请假申请", 2: "请输入请假天数", 3: "请输入报销金额"}
    quote = quotes[chunk_index]
    requirements = [
        {
            "module_name": "员工自助",
            "title": f"需求{chunk_index}",
            "description": "页面功能。",
            "preconditions": [],
            "postconditions": [],
            "priority": "P1",
            "confidence": 0.9,
            "reasoning_type": "explicit",
            "rules": [],
            "evidence": [{"quote": quote, "section": "", "page": None, "paragraph": None}],
            "clarifications": [],
        }
    ]
    return json.dumps({"requirements": requirements}, ensure_ascii=False)


@pytest.fixture()
def client(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    captured = {"operations": []}

    def _fake_call(system, user, schema, **kwargs):
        if schema.__name__ == "RequirementExtractionResult":
            operation_id = kwargs.get("operation_id", "")
            captured["operations"].append(operation_id)
            parts = operation_id.split("_")
            chunk_index = int(parts[parts.index("v1") + 1])
            return schema.model_validate_json(_zip_requirements_json(chunk_index)), False
        return schema.model_validate_json('{"cases": [], "points": []}'), False

    monkeypatch.setattr(req_extractor, "call_structured", _fake_call)
    monkeypatch.setattr("app.core.llm_client.call_structured", _fake_call)
    try:
        yield TestClient(app), captured
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_upload_zip_analyze_reparse_end_to_end(client):
    test_client, captured = client
    project = test_client.post("/api/projects", json={"name": "ZIP E2E", "description": "zip"}).json()
    upload = test_client.post(
        "/api/documents/upload",
        files={"file": ("prototype.zip", _sample_zip(), "application/zip")},
        data={"project_id": str(project["id"])},
    )
    assert upload.status_code == 200, upload.text
    body = upload.json()
    assert body["doc_type"] == "html_zip"
    assert body["diagnosis"]["page_count"] == 3
    document_id = body["document_id"]

    version = test_client.get(f"/api/documents/{document_id}/versions/1").json()
    manifest = json.loads(version["raw"])
    assert manifest["parser"] == "htmlzip-v1"
    assert {page["path"] for page in manifest["pages"]} == {"index.html", "leave.html", "expense.html"}

    analyzed = test_client.post(
        f"/api/documents/{document_id}/analyze", json={"dry_run": False, "wait": True}
    ).json()
    stats = analyzed["stats"]
    assert stats["chunks"] == 4  # index 1 + 请假申请 2 节 + 报销申请 1
    assert stats["chunks_succeeded"] == 4
    assert stats["requirements_inserted"] == 4
    assert stats["evidence"] == 4
    assert stats["errors"] == []
    assert captured["operations"], "应产生 LLM 抽取调用"
    assert all(op.startswith("requirement_htmlzip_") for op in captured["operations"])
    assert any(op.startswith("requirement_htmlzip_v1_") for op in captured["operations"])

    reparsed = test_client.post(f"/api/documents/{document_id}/reparse")
    assert reparsed.status_code == 200
    versions = test_client.get(f"/api/documents/{document_id}/versions").json()
    assert [item["version"] for item in versions] == [1, 2]


def test_upload_bad_zip_rejected(client):
    test_client, _captured = client
    project = test_client.post("/api/projects", json={"name": "ZIP bad", "description": "zip"}).json()
    bad = test_client.post(
        "/api/documents/upload",
        files={"file": ("broken.zip", b"not-a-zip", "application/zip")},
        data={"project_id": str(project["id"])},
    )
    assert bad.status_code == 400
    assert "ZIP" in bad.json()["detail"]
    nohtml = test_client.post(
        "/api/documents/upload",
        files={"file": ("empty.zip", _make_zip({"a.txt": b"x"}), "application/zip")},
        data={"project_id": str(project["id"])},
    )
    assert nohtml.status_code == 400
    assert "HTML 页面" in nohtml.json()["detail"]
