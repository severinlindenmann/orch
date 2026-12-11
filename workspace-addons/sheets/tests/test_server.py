import json
import threading
import urllib.error
import urllib.request

import pytest

from orch_sheets import server, store

SID = "travel-budget"


@pytest.fixture
def srv(ws):
    s = server.make_server(ws, 0)
    t = threading.Thread(target=s.serve_forever, daemon=True)
    t.start()
    yield s
    s.shutdown()
    s.server_close()


def get(s, path, headers=None):
    port = s.server_address[1]
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", headers={"Host": f"127.0.0.1:{port}", **(headers or {})}
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def post(s, body, headers=None, raw=None):
    port = s.server_address[1]
    h = {
        "Host": f"127.0.0.1:{port}",
        "Content-Type": "application/json",
        "Origin": f"http://127.0.0.1:{port}",
        "Sec-Fetch-Site": "same-origin",
        **(headers or {}),
    }
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/act", data=raw or json.dumps(body).encode(), headers=h, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            return e.code, json.loads(body)
        except ValueError:
            return e.code, body.decode()


def test_pages_and_prefix(srv):
    code, h, body = get(srv, "/", {"X-Forwarded-Prefix": "/addon/sheets"})
    assert code == 200 and b'data-prefix="/addon/sheets"' in body and b"/addon/sheets/web/sheets.js" in body
    assert "frame-ancestors 'self'" in h["Content-Security-Policy"]
    assert get(srv, f"/sheet/{SID}")[0] == 200
    assert get(srv, "/", {"X-Forwarded-Prefix": "/evil/x"})[2].count(b"/evil") == 0
    assert get(srv, "/sheet/../x")[0] == 404
    assert get(srv, "/web/sheets.js")[0] == 200
    assert get(srv, "/web/other.js")[0] == 404


def test_kit_files_come_from_the_master(srv):
    code, _, body = get(srv, "/kit/widgets.css")
    assert code == 200 and b".sheet-grid" in body


def test_overview_and_sheet(srv):
    code, _, body = get(srv, "/api/overview")
    o = json.loads(body)
    assert code == 200 and o["count"] == 1 and o["sheets"][0]["id"] == SID
    code, _, body = get(srv, f"/api/sheet?s={SID}&tab=1")
    d = json.loads(body)
    assert code == 200 and d["tab"] == 1 and d["tabs"] == ["Budget", "Rates"] and d["changes"] == []
    assert get(srv, "/api/sheet?s=nope")[0] == 404
    assert get(srv, "/api/sheet?s=../../etc")[0] == 404


def test_download(srv):
    code, h, body = get(srv, f"/api/download?s={SID}")
    assert code == 200 and body[:2] == b"PK" and "travel-budget.xlsx" in h["Content-Disposition"]


def test_typing_through_the_page(srv, ws):
    code, res = post(
        srv, {"op": "set", "args": {"sheet": SID, "tab": 0, "ref": "E3", "text": "820", "rev": 0}}
    )
    assert code == 200 and res == {"result": {"rev": 1, "changed": True}}
    assert store.read_sheet(ws, SID)["rows"][6][8]["v"] == "7,652"
    code, res = post(
        srv, {"op": "set", "args": {"sheet": SID, "tab": 0, "ref": "E3", "text": "900", "rev": 0}}
    )
    assert code == 409 and res["conflict"] is True


@pytest.mark.parametrize(
    "args",
    [
        {"sheet": SID, "tab": 0, "ref": "E3"},
        {"sheet": SID, "tab": "0", "ref": "E3", "text": "1"},
        {"sheet": SID, "tab": True, "ref": "E3", "text": "1"},
        {"sheet": SID, "tab": 0, "ref": "E3", "text": "1", "rev": "0"},
        {"sheet": SID, "tab": 0, "ref": "3E", "text": "1"},
        {"sheet": SID, "tab": 0, "ref": "E3", "text": "x" * 5000},
    ],
)
def test_bad_typing_is_refused(srv, args):
    assert post(srv, {"op": "set", "args": args})[0] == 400


def test_unknown_sheet_and_action(srv):
    assert post(srv, {"op": "set", "args": {"sheet": "nope", "tab": 0, "ref": "A1", "text": "1"}})[0] == 404
    assert post(srv, {"op": "delete", "args": {}})[0] == 400
    assert post(srv, {"op": "set", "args": {}, "more": 1})[0] == 400


def test_new_sheet(srv, ws):
    code, res = post(srv, {"op": "new", "args": {}})
    assert code == 200 and res["result"] == {"id": "sheet-1", "title": "Sheet 1"}


def test_writes_need_this_site(srv):
    body = {"op": "new", "args": {}}
    assert post(srv, body, {"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert post(srv, body, {"Origin": "http://evil.example"})[0] == 403
    assert post(srv, body, {"Content-Type": "text/plain"})[0] in (403, 415)
    assert post(srv, None, raw=b"{")[0] == 400


def test_other_methods_refused(srv):
    port = srv.server_address[1]
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/act", method="DELETE")
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req, timeout=5)
    assert e.value.code in (403, 405)


def test_sheet_view_lists_charts_and_serves_them_as_svg(srv, ws):
    import xml.etree.ElementTree as ET

    from orch_sheets import chart

    sheet = ws / "sheets" / "travel-budget.xlsx"
    chart.save_chart(sheet, {"kind": "bar", "title": "Per country", "labels": "A2:A6", "values": "I2:I6"})
    chart.save_chart(
        sheet, {"kind": "bar", "id": "broken", "labels": "A2:A6", "values": "C2:C6"}
    )  # text cells
    code, _, body = get(srv, f"/api/sheet?s={SID}")
    charts = json.loads(body)["charts"]
    assert code == 200 and [c["id"] for c in charts] == [
        "per-country"
    ]  # one that cannot be drawn is left out
    assert charts[0]["title"] == "Per country" and charts[0]["alt"].startswith("Per country: Colombia")
    code, headers, svg = get(srv, charts[0]["src"])
    assert code == 200 and headers["Content-Type"].startswith("image/svg+xml")
    assert headers["X-Content-Type-Options"] == "nosniff" and "Content-Security-Policy" in headers
    assert ET.fromstring(svg).get("role") == "img"
    code, _, body = get(srv, f"/api/chart?s={SID}&c=broken")
    assert code == 400 and b"not a number" in body
    assert get(srv, f"/api/chart?s={SID}&c=nope")[0] == 400
    assert get(srv, "/api/chart?s=../../etc&c=x")[0] == 400


def test_sheet_view_opens_with_a_broken_chart_file(srv, ws):
    (ws / "sheets" / "travel-budget.charts.json").write_text("{broken")
    code, _, body = get(srv, f"/api/sheet?s={SID}")
    assert code == 200 and json.loads(body)["charts"] == []


def test_charts_on_the_sheet_page(srv, ws):
    from orch_sheets import chart

    assert json.loads(get(srv, f"/api/sheet?s={SID}")[2])["charts"] == []
    chart.save_chart(
        ws / "sheets" / f"{SID}.xlsx",
        {"kind": "bar", "title": "Spend per country", "labels": "A2:A6", "values": "I2:I6"},
    )
    d = json.loads(get(srv, f"/api/sheet?s={SID}")[2])
    (ch,) = d["charts"]
    assert ch["title"] == "Spend per country" and ch["alt"].startswith("Spend per country: Colombia")
    code, h, body = get(srv, ch["src"])
    assert code == 200 and h["Content-Type"].startswith("image/svg+xml") and b"<svg" in body
    assert get(srv, f"/api/chart?s={SID}&c=nope")[0] == 400
    assert get(srv, f"/api/chart?s={SID}&c=../x")[0] == 404


def test_a_broken_xlsx_gets_plain_words_not_a_dropped_connection(srv, ws):
    """ORCH-3854: the engine's own error on a broken file was not caught; the page saw the connection drop."""
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("xl/workbook.xml", "<workbook")  # broken xml: the engine refuses it
    (ws / "sheets" / "travel-budget.xlsx").write_bytes(buf.getvalue())
    code, _, body = get(srv, f"/api/sheet?s={SID}")
    assert code == 400 and b"orch cannot open this file" in body
    code, out = post(srv, {"op": "set", "args": {"sheet": SID, "tab": 0, "ref": "E3", "text": "1"}})
    assert code == 400 and "orch cannot open this file" in out
