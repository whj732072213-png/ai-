"""docs/plans/31 阶段 A 测试：HTML 原型静态摄取 → 分块 → 证据隔离 → 需求分析闭环。

覆盖：字符集解码链（BOM/声明 charset/GBK 回退/未知拒绝）、str 重解析路径、结构抽取、
隐藏与脚本跳过、SPA 空壳、节点上限、chunker evidence_text 原子条目、_quote_ok_in_chunk
跨控件拼接拒绝、上传 API、mock LLM 全链路（explicit 降级与 requirement_html_v1 命名空间）。
"""

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.ingest import extractors, service as ingest_service
from app.ingest.extractors import extract_html
from app.main import app
from app.requirement import extractor as req_extractor
from app.requirement.chunker import Chunk, build_document_outline, chunk_document
from app.requirement.service import _quote_ok_in_chunk

SAMPLE_HTML = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>客户信息录入</title></head>
<body>
<h1>客户信息录入</h1>
<p>业务人员在客户管理模块录入新客户的基础信息并保存。</p>
<h2>填写信息</h2>
<form>
<label for="name">客户名称</label>
<input id="name" name="name" type="text" required minlength="2" placeholder="请输入客户名称">
<label for="phone">手机号</label>
<input id="phone" name="phone" type="tel" required pattern="1[3-9]\\d{9}" placeholder="请输入11位手机号">
<select name="level"><option value="A">重点客户</option><option>普通客户</option></select>
<button type="submit">保存</button>
<a href="privacy.html">隐私政策</a>
</form>
<script>alert('不应被抽取')</script>
<div hidden>隐藏内容不应出现</div>
<input type="hidden" name="token" value="secret-token">
</body></html>"""


# ---------- 字符集解码链 ----------

def test_html_charset_utf8_and_bom():
    parsed = extract_html(SAMPLE_HTML.encode("utf-8"))
    assert parsed["charset"] == "utf-8"
    assert parsed["title"] == "客户信息录入"
    bom = extract_html(b"\xef\xbb\xbf" + SAMPLE_HTML.encode("utf-8"))
    assert bom["charset"] == "utf-8"
    assert bom["title"] == "客户信息录入"


def test_html_charset_declared_gbk_and_gb2312():
    gbk = extract_html(SAMPLE_HTML.replace('charset="utf-8"', 'charset="gbk"').encode("gbk"))
    assert gbk["charset"] == "gbk"
    assert gbk["title"] == "客户信息录入"
    gb2312 = extract_html(SAMPLE_HTML.replace('charset="utf-8"', 'charset="gb2312"').encode("gb2312"))
    assert gb2312["charset"] == "gb2312"
    assert gb2312["title"] == "客户信息录入"


def test_html_charset_undeclared_gbk_fallback():
    no_meta = SAMPLE_HTML.replace('<meta charset="utf-8">', "").encode("gbk")
    parsed = extract_html(no_meta)
    assert parsed["charset"] == "gbk"
    assert parsed["title"] == "客户信息录入"


def test_html_charset_unsupported_declared_rejected():
    big5 = SAMPLE_HTML.replace('charset="utf-8"', 'charset="big5"').encode("utf-8")
    with pytest.raises(ValueError, match="不支持"):
        extract_html(big5)


def test_html_charset_garbage_rejected():
    with pytest.raises(ValueError, match="编码无法识别"):
        extract_html(b"\xff\xfe\x00\x00\xff\xff<html><meta charset='utf-8'>")


def test_html_str_path_matches_bytes_path():
    # 重解析路径：str 视为已解码源码、禁止再编码；结果必须与 bytes 首次解析一致
    from_bytes = extract_html(SAMPLE_HTML.encode("utf-8"))
    from_str = extract_html(SAMPLE_HTML)
    assert from_str["charset"] is None
    assert from_str["text"] == from_bytes["text"]
    assert from_str["sections"] == from_bytes["sections"]
    assert from_str["diagnosis"]["control_count"] == from_bytes["diagnosis"]["control_count"]
    # GBK：str 路径再编码后再按 charset=gbk 解码会解坏——此处直接验证 str 路径不二次解码
    gbk_source = SAMPLE_HTML.replace('charset="utf-8"', 'charset="gbk"')
    gbk_bytes = extract_html(gbk_source.encode("gbk"))
    gbk_str = extract_html(gbk_source)
    assert gbk_str["text"] == gbk_bytes["text"]


# ---------- 结构抽取与证据原子性 ----------

def test_html_structure_and_diagnosis():
    parsed = extract_html(SAMPLE_HTML.encode("utf-8"))
    diagnosis = parsed["diagnosis"]
    assert diagnosis["heading_count"] == 2
    assert diagnosis["form_count"] == 1
    assert diagnosis["control_count"] == 4
    assert diagnosis["link_count"] == 1
    assert diagnosis["script_count_ignored"] == 1
    assert diagnosis["spa_shell_suspect"] is False
    assert diagnosis["visible_text_chars"] > 0
    sections = parsed["sections"]
    assert sections[0]["heading_path"] == ["客户信息录入"]
    assert sections[1]["heading_path"] == ["客户信息录入", "填写信息"]
    assert parsed["links"] == [{"text": "隐私政策", "href": "privacy.html"}]
    assert parsed["forms"][0]["controls"]


def test_html_skips_scripts_hidden_and_secret_fields():
    parsed = extract_html(SAMPLE_HTML.encode("utf-8"))
    text = parsed["text"]
    assert "不应被抽取" not in text
    assert "隐藏内容不应出现" not in text
    assert "secret-token" not in text


def test_html_evidence_entries_are_atomic_source_values():
    parsed = extract_html(SAMPLE_HTML.encode("utf-8"))
    all_evidence = set()
    for section in parsed["sections"]:
        all_evidence.update(section["evidence_text"])
    # 原文可见文字与属性值：逐字可引用
    assert "请输入客户名称" in all_evidence
    assert "required" in all_evidence
    assert "minlength=2" in all_evidence
    assert "pattern=1[3-9]\\d{9}" in all_evidence
    assert "隐私政策" in all_evidence
    assert "保存" in all_evidence
    # 解析器合成标记不得进入证据条目
    for synthesized in ("必填", "按钮", "输入框", "标签", "下拉框"):
        assert synthesized not in all_evidence


def test_html_spa_shell_suspect():
    shell = (
        b'<html><body><div id="root"></div>'
        b"<script src='https://cdn.example/app.js'></script><script>a()</script><script>b()</script>"
        b"</body></html>"
    )
    parsed = extract_html(shell)
    assert parsed["diagnosis"]["visible_text_chars"] == 0
    assert parsed["diagnosis"]["control_count"] == 0
    assert parsed["diagnosis"]["spa_shell_suspect"] is True
    assert parsed["diagnosis"]["script_count_ignored"] == 3
    assert parsed["diagnosis"]["external_resource_count_ignored"] == 1


def test_html_empty_projection_rejected_at_ingest():
    shell = b"<html><body><div id='root'></div><script>a()</script></body></html>"
    with pytest.raises(ValueError, match="无可见文字与可识别控件"):
        ingest_service._extract("html", "shell.html", shell, shell.decode("utf-8", "replace"))


def test_html_node_cap_raises(monkeypatch):
    monkeypatch.setattr(extractors, "_HTML_MAX_NODES", 10)
    many = "<html><body>" + "<p>x</p>" * 20 + "</body></html>"
    with pytest.raises(ValueError, match="结构过大"):
        extract_html(many.encode("utf-8"))


# ---------- chunker 与证据隔离 ----------

def test_chunker_html_chunks_carry_atomic_evidence():
    parsed = extract_html(SAMPLE_HTML.encode("utf-8"))
    chunks = chunk_document(parsed, "html")
    assert len(chunks) == 2
    assert chunks[0].section == "客户信息录入"
    assert chunks[1].section == "客户信息录入 > 填写信息"
    assert chunks[1].evidence_text is not None
    assert "请输入客户名称" in chunks[1].evidence_text
    assert "minlength=2" in chunks[1].evidence_text


def test_chunker_html_outline():
    parsed = extract_html(SAMPLE_HTML.encode("utf-8"))
    outline = build_document_outline(parsed, "html")
    assert "客户信息录入 > 填写信息" in outline
    assert "文档章节" in outline


def test_quote_ok_in_chunk_atomic_boundary():
    chunk = Chunk(
        0,
        "填写信息",
        None,
        None,
        None,
        "标签「客户名称」，输入框（text），placeholder=「请输入客户名称」，minlength=2",
        evidence_text=["请输入客户名称", "minlength=2", "required"],
    )
    assert _quote_ok_in_chunk("请输入客户名称", chunk)
    assert _quote_ok_in_chunk("minlength=2", chunk)
    # 合成标记与跨条目拼接引文必须被拒（docs/plans/31 P0-2·b）
    assert not _quote_ok_in_chunk("必填", chunk)
    assert not _quote_ok_in_chunk("请输入客户名称minlength=2", chunk)


def test_quote_ok_in_chunk_whitespace_flexible_only_html_family():
    # div 排版换行折叠：HTML 家族允许去空白兜底（仍限定单条目），其余格式零变化
    html_chunk = Chunk(0, "", None, None, None, "隐私保护 指引概要", evidence_text=["隐私保护 指引概要"])
    assert _quote_ok_in_chunk("隐私保护指引概要", html_chunk)
    text_chunk = Chunk(0, "", None, None, None, "隐私保护 指引概要", evidence_text=None)
    assert not _quote_ok_in_chunk("隐私保护指引概要", text_chunk)


def test_html_prose_text_is_atomic_evidence():
    # 纯正文段落也是原文原子条目（P0-2·b 回归）：正文 quote 可通过、拼接仍被拒
    parsed = extract_html(
        "<html><meta charset='utf-8'><body><p>业务人员录入客户信息。</p><p>财务人员审核报销单。</p></body></html>".encode(
            "utf-8"
        )
    )
    section = parsed["sections"][0]
    assert "业务人员录入客户信息。" in section["evidence_text"]
    assert "财务人员审核报销单。" in section["evidence_text"]
    chunk = Chunk(0, "", None, None, None, section["text"], evidence_text=section["evidence_text"])
    assert _quote_ok_in_chunk("业务人员录入客户信息。", chunk)
    assert not _quote_ok_in_chunk("业务人员录入客户信息。财务人员审核报销单。", chunk)


def test_quote_ok_in_chunk_empty_entries_never_fall_back():
    # 空条目列表 ≠ None：HTML 家族无原子条目时不得回退 chunk.text（P0-2·b 回归）
    chunk = Chunk(0, "", None, None, None, "上下文里的合成标注", evidence_text=[])
    assert not _quote_ok_in_chunk("上下文里的合成标注", chunk)


def test_quote_ok_in_chunk_falls_back_to_text():
    chunk = Chunk(0, "", None, None, None, "普通文本块内容", evidence_text=None)
    assert _quote_ok_in_chunk("普通文本块内容", chunk)
    assert not _quote_ok_in_chunk("不存在的引文", chunk)


# ---------- 摄取入库与重解析 ----------

def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def test_ingest_html_document_raw_is_decoded_source_and_reparse_invariant():
    db = _session()
    document, hit = ingest_service.ingest_document(db, "customer.html", SAMPLE_HTML.encode("utf-8"))
    assert hit is False
    assert document.doc_type == "html"
    assert document.raw == SAMPLE_HTML
    diagnosis = document.diagnosis_report or {}
    assert diagnosis.get("control_count") == 4
    assert diagnosis.get("charset") == "utf-8"

    # 重解析路径：Document.raw（str）传回 _extract → 不二次解码，解析结果与首轮一致
    parsed2, diagnosis2, _meta2, raw2 = ingest_service._extract("html", "customer.html", document.raw, document.raw)
    assert raw2 == SAMPLE_HTML
    assert diagnosis2.get("control_count") == 4
    db.close()


def test_ingest_html_gbk_roundtrip():
    db = _session()
    gbk_source = SAMPLE_HTML.replace('charset="utf-8"', 'charset="gbk"')
    document, _hit = ingest_service.ingest_document(db, "customer-gbk.html", gbk_source.encode("gbk"))
    assert document.doc_type == "html"
    assert document.raw == gbk_source
    assert (document.diagnosis_report or {}).get("charset") == "gbk"
    # 重解析（str 路径）文本与首次解析一致（GBK 重解析不变验收，docs/plans/31 P0-1）
    parsed1 = ingest_service._extract("html", "x.html", gbk_source.encode("gbk"), gbk_source)[0]
    parsed2 = ingest_service._extract("html", "x.html", document.raw, document.raw)[0]
    assert parsed2["text"] == parsed1["text"]
    db.close()


# ---------- API 全链路（mock LLM） ----------

def _html_requirements_json(chunk_index: int) -> str:
    if chunk_index == 0:
        requirements = [
            {
                "module_name": "客户管理",
                "title": "客户信息录入",
                "description": "业务人员录入新客户的基础信息并保存。",
                "preconditions": [],
                "postconditions": [],
                "priority": "P1",
                "confidence": 0.9,
                "reasoning_type": "explicit",
                "rules": [],
                "evidence": [{"quote": "客户信息录入", "section": "", "page": None, "paragraph": None}],
                "clarifications": [],
            },
            {
                "module_name": "客户管理",
                "title": "保存按钮必填校验",
                "description": "点击保存前校验必填。",
                "preconditions": [],
                "postconditions": [],
                "priority": "P2",
                "confidence": 0.8,
                "reasoning_type": "explicit",
                "rules": [],
                # 解析器合成标记「按钮：保存」不是原文证据 → 必须被丢弃并降级
                "evidence": [{"quote": "按钮：保存", "section": "", "page": None, "paragraph": None}],
                "clarifications": [],
            },
        ]
    else:
        requirements = [
            {
                "module_name": "客户管理",
                "title": "客户名称输入约束",
                "description": "客户名称必填且至少 2 个字符。",
                "preconditions": [],
                "postconditions": [],
                "priority": "P1",
                "confidence": 0.9,
                "reasoning_type": "explicit",
                "rules": [
                    {
                        "name": "客户名称长度",
                        "description": "客户名称至少 2 个字符",
                        "rule_type": "business",
                        "is_explicit": True,
                        "needs_confirmation": False,
                        "reasoning_type": "explicit",
                        "evidence": [{"quote": "minlength=2", "section": "", "page": None, "paragraph": None}],
                    }
                ],
                "evidence": [{"quote": "请输入客户名称", "section": "", "page": None, "paragraph": None}],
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
            # op_id 形如 requirement_html_v1_{index}_{fp}_e{efp} / requirement_html_fine_v1_{index}...
            parts = operation_id.split("_")
            chunk_index = int(parts[parts.index("v1") + 1])
            return schema.model_validate_json(_html_requirements_json(chunk_index)), False
        return schema.model_validate_json('{"cases": [], "points": []}'), False

    monkeypatch.setattr(req_extractor, "call_structured", _fake_call)
    monkeypatch.setattr("app.core.llm_client.call_structured", _fake_call)
    try:
        yield TestClient(app), captured
    finally:
        app.dependency_overrides.pop(get_db, None)


def _upload_html(client: TestClient, project_id: int, name: str = "customer.html", content: str = SAMPLE_HTML):
    return client.post(
        "/api/documents/upload",
        files={"file": (name, content, "text/html")},
        data={"project_id": str(project_id)},
    )


def test_upload_html_and_analyze_end_to_end(client):
    test_client, captured = client
    project = test_client.post("/api/projects", json={"name": "HTML E2E", "description": "html"}).json()
    uploaded = _upload_html(test_client, project["id"])
    assert uploaded.status_code == 200, uploaded.text
    body = uploaded.json()
    assert body["doc_type"] == "html"
    document_id = body["document_id"]

    version = test_client.get(f"/api/documents/{document_id}/versions/1").json()
    assert version["raw"] == SAMPLE_HTML
    assert version["parsed"]["diagnosis"]["control_count"] == 4

    analyzed = test_client.post(
        f"/api/documents/{document_id}/analyze", json={"dry_run": False, "wait": True}
    ).json()
    stats = analyzed["stats"]
    assert stats["requirements_inserted"] == 3
    assert stats["needs_review"] == 1  # 合成标记引文被拒 → 降级待复核
    assert stats["evidence"] == 2  # 「客户信息录入」+「请输入客户名称」逐字通过
    assert stats["rule_evidence"] == 1  # minlength=2 原子条目通过
    assert stats["errors"] == []

    # HTML 独立缓存命名空间（docs/plans/31 P1-1）：普通与细化重抽都在 html 空间，不占既有 v5
    assert captured["operations"], "应产生 LLM 抽取调用"
    assert all(op.startswith("requirement_html_") for op in captured["operations"])
    assert any(op.startswith("requirement_html_v1_") for op in captured["operations"])

    listed = test_client.get(f"/api/requirements", params={"document_id": document_id, "size": 100}).json()
    items = listed.get("items") if isinstance(listed, dict) else listed
    titles = {item["title"] for item in items}
    assert {"客户信息录入", "客户名称输入约束", "保存按钮必填校验"} <= titles
    by_title = {item["title"]: item for item in items}
    assert by_title["客户名称输入约束"]["reasoning_type"] == "explicit"
    assert by_title["保存按钮必填校验"]["review_status"] == "needs_review"
    assert by_title["保存按钮必填校验"]["reasoning_type"] == "inferred"

    # 重新解析生成新版本（reparsable 白名单已含 html）
    reparsed = test_client.post(f"/api/documents/{document_id}/reparse")
    assert reparsed.status_code == 200
    versions = test_client.get(f"/api/documents/{document_id}/versions").json()
    assert [item["version"] for item in versions] == [1, 2]
    version2 = test_client.get(f"/api/documents/{document_id}/versions/2").json()
    assert version2["raw"] == SAMPLE_HTML


def test_upload_htm_extension_accepted_and_unsupported_still_rejected(client):
    test_client, _captured = client
    project = test_client.post("/api/projects", json={"name": "HTML ext", "description": "html"}).json()
    ok = test_client.post(
        "/api/documents/upload",
        files={"file": ("legacy.htm", SAMPLE_HTML, "text/html")},
        data={"project_id": str(project["id"])},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["doc_type"] == "html"
    bad = test_client.post(
        "/api/documents/upload",
        files={"file": ("evil.exe", b"MZ", "application/octet-stream")},
        data={"project_id": str(project["id"])},
    )
    assert bad.status_code == 400
    assert "HTML" in bad.json()["detail"]


def test_upload_html_script_only_rejected(client):
    test_client, _captured = client
    project = test_client.post("/api/projects", json={"name": "HTML shell", "description": "html"}).json()
    response = test_client.post(
        "/api/documents/upload",
        files={"file": ("shell.html", "<html><body><div id='root'></div><script>a()</script></body></html>", "text/html")},
        data={"project_id": str(project["id"])},
    )
    assert response.status_code == 400
    assert "无可见文字与可识别控件" in response.json()["detail"]
