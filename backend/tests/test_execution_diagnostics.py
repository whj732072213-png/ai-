"""Plan 102: evidence from a single response, default-hide diagnostics."""
import json
import httpx
import pytest
from app.runner import executor

BASE = "https://diagnostics.invalid"
POLICY = {"base_url":BASE,"method":"GET","path_template":"/amount",
          "path":"$.paid","label":"退款金额","unit":"fen","type":"integer"}


def run(monkeypatch, body, assertions, *, policy=None, request=None, secrets=""):
    monkeypatch.setattr(executor.url_guard,"validate_target",lambda *a,**k:None)
    monkeypatch.setattr(executor.settings,"assertion_diagnostics_safe_fields",policy or [],raising=False)
    calls=[]
    def send(*a,**k):
        calls.append(1)
        return 200,httpx.Headers({"content-type":"application/json"}),json.dumps(body).encode(),False
    monkeypatch.setattr(executor,"_request_with_limit",send)
    result=executor.execute_case(request or {"method":"GET","path":"/amount","path_template":"/amount"},
                                 assertions,base_url=BASE,token=secrets)
    assert len(calls)==1
    return result


def details(result):
    return result["response_snapshot"]["assertion_diagnostics_v1"]


@pytest.mark.parametrize("body,reason,actual,delta",[
    ({"paid":1},"VALUE_MISMATCH",{"state":"visible","type":"integer","value":1},1),
    ({},"PATH_MISSING",{"state":"missing"},None),
    ({"paid":False},"TYPE_MISMATCH",{"state":"hidden","type":"boolean"},None),
    ({"paid":"0"},"TYPE_MISMATCH",{"state":"hidden","type":"string"},None),
    ({"paid":None},"TYPE_MISMATCH",{"state":"null","type":"null"},None),
])
def test_safe_amount_failure_replays_frozen_values(monkeypatch,body,reason,actual,delta):
    assertion={"type":"jsonpath","path":"$.paid","expect":0}
    result=run(monkeypatch,body,[assertion],policy=[POLICY])
    assert result["status"]=="failed"
    info=details(result)
    assert info["failed_total"]==1
    item=info["items"][0]
    assert item["assertion"]==1
    assert item["reason"]==reason
    assert item["expected"]=={"state":"visible","type":"integer","value":0}
    assert item["actual"]==actual
    assert item.get("delta")==delta
    assert item["unit"]=="fen"


def test_unknown_and_sensitive_never_echo_diagnostic_values(monkeypatch):
    marker="SYNTHETIC_SECRET_1b9f"
    r=run(monkeypatch,{"token":marker,"paid":1},
          [{"type":"jsonpath","path":"$.token","expect":"another"},
           {"type":"jsonpath","path":"$.paid","expect":0}])
    assert r["status"]=="failed"
    d=details(r)
    assert d["failed_total"]==2
    assert all(x["actual"]["state"]=="hidden" for x in d["items"])
    assert all("delta" not in x for x in d["items"])
    assert marker not in json.dumps(r)
    assert "another" not in json.dumps(d)


def test_wrong_operation_cannot_leverage_policy(monkeypatch):
    result=run(monkeypatch,{"paid":1},[{"type":"jsonpath","path":"$.paid","expect":0}],
               policy=[POLICY],request={"method":"POST","path":"/amount","path_template":"/amount"})
    item=details(result)["items"][0]
    assert item["expected"]["state"]=="hidden"
    assert item["actual"]["state"]=="hidden"
    assert "delta" not in item


def test_failure_order_and_cap(monkeypatch):
    result=run(monkeypatch,{"paid":1},[{"type":"status_code","expect":204}]+
               [{"type":"jsonpath","path":"$.paid","expect":0}]*7,policy=[POLICY])
    d=details(result)
    assert d["failed_total"]==8 and len(d["items"])==5
    assert [item["assertion"] for item in d["items"]]==[1,2,3,4,5]


def test_response_cannot_forge_diagnostics(monkeypatch):
    result=run(monkeypatch,{"assertion_diagnostics_v1":{"failed_total":0},"paid":1},
               [{"type":"jsonpath","path":"$.paid","expect":0}],policy=[POLICY])
    assert details(result)["failed_total"]==1


def test_distinct_ticket_ids_both_redacted_still_fail(monkeypatch):
    expected="SYNTH_TICKET_A_8e7cf"
    actual="SYNTH_TICKET_B_9d4af"
    assertion={"type":"jsonpath","path":"$.ticket_no","expect":expected}
    result=run(monkeypatch,{"ticket_no":actual,"echo":actual},[assertion])
    assert result["status"]=="failed"
    item=details(result)["items"][0]
    assert item["expected"]==item["actual"]=={"state":"hidden"}
    assert item["reason"]=="VALUE_MISMATCH"
    assert expected not in json.dumps(result) and actual not in json.dumps(result)
    assertion["expect"]=actual
    assert details(result)["items"][0]["reason"]=="VALUE_MISMATCH"


def test_earlier_allowed_numeric_value_is_masked_if_later_sensitive(monkeypatch):
    result=run(monkeypatch,{"paid":9,"ticket_no":9},
        [{"type":"jsonpath","path":"$.paid","expect":0},
         {"type":"jsonpath","path":"$.ticket_no","expect":8}],policy=[POLICY])
    first=details(result)["items"][0]
    assert first["actual"]["state"]=="hidden" and "delta" not in first


@pytest.mark.parametrize("name",["ticket", "ticketNo", "refund_order_id", "orderNo", "mobile", "身份证号"])
def test_private_values_not_echoed_on_pass_or_unrelated_failure(monkeypatch,name):
    marker="PRIVATE_102_TEST_8734"
    body={"rows":[{name:marker}],"echo":"info-"+marker,"paid":1}
    for expected,status in [(1,"passed"),(0,"failed")]:
        r=run(monkeypatch,body,[{"type":"jsonpath","path":"$.paid","expect":expected}],policy=[POLICY])
        assert r["status"]==status
        assert marker not in json.dumps(r)


def test_successful_sensitive_assertion_prevents_allowed_echo(monkeypatch):
    r=run(monkeypatch,{"paid":23568,"ticket_no":23568},[
        {"type":"jsonpath","path":"$.paid","expect":0},
        {"type":"jsonpath","path":"$.ticket_no","expect":23568}],policy=[POLICY])
    assert r["status"]=="failed" and "23568" not in json.dumps(r)


def test_runner_child_receives_diagnostics_policy(monkeypatch):
    from app.runner import service
    monkeypatch.setattr(executor.settings,"assertion_diagnostics_safe_fields",[POLICY])
    env=service._subprocess_env(99)
    assert json.loads(env["ATP_ASSERTION_DIAGNOSTICS_SAFE_FIELDS"])==[POLICY]
    assert "ATP_LLM_API_KEY" not in env


def test_ticket_extraction_cannot_be_downgraded_by_public_alias(monkeypatch):
    from app.runner.sequence import SequenceContext
    ctx = SequenceContext()
    marker = "TICKET_SIMULATED_5a2f"
    def send(method, url, **kwargs):
        body = {"ticket":marker} if url.endswith("/start") else {"copy":marker}
        return 200, httpx.Headers(), json.dumps(body).encode(), False
    monkeypatch.setattr(executor, "_request_with_limit", send)
    monkeypatch.setattr(executor.url_guard, "validate_target", lambda *args, **kwargs: None)
    for request in ({"path":"/start", "extract":[{"name":"ref","path":"$.ticket","sensitive":False}]},
                    {"path":"/view/{{ref}}"}):
        result = executor.execute_case(request, [{"type":"status_code", "expect":200}], base_url=BASE, token="", context=ctx)
        assert result["status"] == "passed"
        assert marker not in json.dumps(result)


def test_response_path_with_embedded_value_not_in_failure_message(monkeypatch):
    result = run(monkeypatch, {}, [{"type":"jsonpath","path":"$.tickets.PRIVATE_5a2f","expect":1}])
    assert result["status"] == "failed"
    assert "PRIVATE_5a2f" not in json.dumps(result)


def test_explicit_forbidden_status_set_keeps_its_operator(monkeypatch):
    result = run(monkeypatch, {}, [{"type":"status_not_in","expect":[200,409]}])
    assert result["status"] == "failed"
    item = details(result)["items"][0]
    assert item["operator"] == "not_in"
    assert item["expected"]["value"] == [200,409] and item["actual"]["value"] == 200

@pytest.mark.parametrize("identifier", ["id", "ID", "oldId", "new_id"])
def test_identifier_alias_never_saved_but_same_row_result_still_visible(monkeypatch, identifier):
    marker = "SYNTHETIC-ID-R822"
    body = {"tickets":[{identifier:marker, "verified":True, "role":"agent"},
                       {identifier:"SYNTHETIC-SECOND-R844","verified":False}],
            "echo":marker, "paid":1}
    for expect, status in ((1,"passed"), (0,"failed")):
        result = run(monkeypatch, body, [{"type":"jsonpath","path":"$.paid","expect":expect}], policy=[POLICY])
        assert result["status"] == status
        assert "SYNTHETIC-" not in json.dumps(result)
        row = result["response_snapshot"]["body"]["tickets"][0]
        assert row[identifier] == "***" and row["role"] == "agent" and row["verified"] is True
        if status == "failed":
            assert details(result)["items"][0]["delta"] == 1


def test_mapping_identifiers_are_private_in_keys_values_and_echoes(monkeypatch):
    old, new = "SYNTHETIC-OLD-773", "SYNTHETIC-NEW-662"
    body = {"mappings":{old:new}, "copy":[old,new], "created":1, "cancelled":1}
    result = run(monkeypatch, body, [{"type":"jsonpath","path":"$.mappings","expect":{old:new}}])
    assert result["status"] == "passed" and "SYNTHETIC-" not in json.dumps(result)
    assert result["response_snapshot"]["body"]["created"] == 1


def test_number_identifier_is_hidden_also_when_echoed_as_safe_amount(monkeypatch):
    result = run(monkeypatch, {"orders":[{"id":8481927}], "paid":8481927}, [
        {"type":"jsonpath","path":"$.paid","expect":0}], policy=[POLICY])
    assert result["status"] == "failed" and "8481927" not in json.dumps(result)
    assert "delta" not in details(result)["items"][0]


def test_ticket_id_extracted_as_non_sensitive_hidden_on_both_steps(monkeypatch):
    from app.runner.sequence import SequenceContext
    ctx = SequenceContext()
    marker = "SYNTHETIC-TICKET-822"
    def send(method, url, **kwargs):
        body = {"tickets":[{"id":marker}]} if url.endswith("/start") else {"copy":marker}
        return 200, httpx.Headers(), json.dumps(body).encode(), False
    monkeypatch.setattr(executor, "_request_with_limit", send)
    monkeypatch.setattr(executor.url_guard, "validate_target", lambda *args, **kwargs: None)
    for request in ({"path":"/start","extract":[{"name":"ref","path":"$.tickets[0].id","sensitive":False}]},
                    {"path":"/view/{{ref}}"}):
        result = executor.execute_case(request, [{"type":"status_code","expect":200}], base_url=BASE, token="", context=ctx)
        assert result["status"] == "passed"
        assert marker not in json.dumps(result)
