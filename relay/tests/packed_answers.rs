//! Compressed list answers (ORCH-5789, contracts/relay-api.md "Compressed answers").
mod common;
use common::*;
use serde_json::{json, Value};
use std::io::Read;

struct Got {
    encoding: Option<String>,
    vary: Option<String>,
    wire: Vec<u8>,
}

async fn get(t: &T, p: &(String, String), path: &str, accept: Option<&str>) -> Got {
    let mut r = t
        .http
        .get(format!("{}{path}", t.base))
        .header("X-Orch-Phone", &p.0)
        .bearer_auth(&p.1);
    if let Some(a) = accept {
        r = r.header("accept-encoding", a);
    }
    let r = r.send().await.unwrap();
    assert_eq!(r.status(), 200, "{path}");
    let head = |n: &str| r.headers().get(n).map(|v| v.to_str().unwrap().to_string());
    let (encoding, vary) = (head("content-encoding"), head("vary"));
    Got {
        encoding,
        vary,
        wire: r.bytes().await.unwrap().to_vec(),
    }
}

fn unpacked(b: &[u8]) -> Value {
    let mut s = String::new();
    flate2::read::GzDecoder::new(b)
        .read_to_string(&mut s)
        .unwrap();
    serde_json::from_str(&s).unwrap()
}

/// A ticket's page as a workspace sends it to its person.
fn page(w: &Ws, n: usize) -> Value {
    let lines: Vec<Value> = (0..20)
        .map(|i| json!({"at": "2026-12-20T10:00:00Z", "who": "Claude", "role": "agent", "chat": true, "id": mid(),
            "text": format!("Step {i} of ticket {n} is done: the numbers were checked against the list and saved.")}))
        .collect();
    let ticket = format!("t_pack{n:02}");
    json!({"schema": "orch.msg/2", "id": mid(), "from": w.id, "to": "person",
        "chat": orch_relay::fanout::ms_chat_id(&w.id, &ticket), "created_at": "2026-12-20T10:00:00Z",
        "kind": "state", "subtype": "ticket", "ticket": {"id": ticket, "key": format!("PIL-{n}"), "owner": w.id},
        "state": {"rev": 1, "at": "2026-12-20T10:00:00Z", "ticket_view": {"title": format!("Ticket {n}"), "status": "active",
            "running": false, "checklist": [], "done": 0, "total": 0, "attachments": [], "history_tail": lines}}})
}

#[tokio::test]
async fn the_phones_lists_come_compressed_and_say_the_same() {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let p = t.pair_phone(&[&w]).await;
    for n in 1..=20 {
        let (s, v) = t.call(&w, "POST", "/v1/messages", Some(page(&w, n))).await;
        assert_eq!(s, 201, "{v}");
        let (s, v) = t
            .send(
                &w,
                "phones",
                "text",
                json!({"text": format!("Update {n}: the numbers were checked and saved."),
            "update": {"kind": "note", "title": "Numbers"}}),
            )
            .await;
        assert_eq!(s, 201, "{v}");
    }
    for path in [
        "/v1/feed?limit=200",
        "/v1/phone/messages?limit=100",
        "/v1/phone/updates?limit=100",
        "/v1/phone/items?limit=200",
        "/v1/phone/questions",
        "/v1/phone/workspaces",
    ] {
        let raw = get(&t, &p, path, None).await;
        assert_eq!(
            (raw.encoding, raw.vary.as_deref()),
            (None, Some("accept-encoding")),
            "{path}"
        );
        let zip = get(&t, &p, path, Some("gzip, deflate, br")).await;
        let plain: Value = serde_json::from_slice(&raw.wire).unwrap();
        println!(
            "PACKED {path} plain={} sent={}",
            raw.wire.len(),
            zip.wire.len()
        );
        if raw.wire.len() < 1024 {
            assert_eq!(zip.encoding, None, "{path}: small, nothing to win");
            assert_eq!(zip.wire, raw.wire);
            continue;
        }
        assert_eq!(zip.encoding.as_deref(), Some("gzip"), "{path}");
        assert!(zip.wire.len() < raw.wire.len(), "{path}");
        assert_eq!(unpacked(&zip.wire), plain, "{path}");
    }
    let feed = get(&t, &p, "/v1/feed?limit=200", None).await.wire.len();
    let sent = get(&t, &p, "/v1/feed?limit=200", Some("gzip"))
        .await
        .wire
        .len();
    assert!(sent * 3 < feed, "ticket pages: {feed} -> {sent}");
}

#[tokio::test]
async fn sign_in_settings_and_errors_stay_uncompressed() {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let p = t.pair_phone(&[&w]).await;
    for path in ["/v1/phone/settings", "/health"] {
        let g = get(&t, &p, path, Some("gzip")).await;
        assert_eq!(g.encoding, None, "{path}");
    }
    let r = t
        .http
        .get(format!("{}/v1/feed", t.base))
        .header("accept-encoding", "gzip")
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 401);
    assert!(r.headers().get("content-encoding").is_none());
}

/// The attack over the real route: a connected workspace writes guesses of another workspace's words to the phone.
#[tokio::test]
async fn a_neighbours_guess_does_not_shorten_the_answer() {
    let mut sizes = vec![];
    for guess in ["door is 7351-GROTTO-88", "door is 9264-PLANTS-31"] {
        let t = start().await;
        let (a, b) = (t.add_ws("Pilatus").await, t.add_ws("Reports").await);
        let p = t.pair_phone(&[&a, &b]).await;
        let text = |x: String| json!({"text": x});
        t.send(
            &a,
            "phones",
            "text",
            text("The code of the front door is 7351-GROTTO-88. ".repeat(30)),
        )
        .await;
        t.send(&b, "phones", "text", text(format!("{guess}. ").repeat(30)))
            .await;
        let raw: Value =
            serde_json::from_slice(&get(&t, &p, "/v1/phone/messages", None).await.wire).unwrap();
        let g = get(&t, &p, "/v1/phone/messages", Some("gzip")).await;
        assert_eq!(g.encoding.as_deref(), Some("gzip"));
        assert_eq!(unpacked(&g.wire), raw);
        sizes.push(g.wire.len() as i64);
    }
    // ids and times differ between the two relays by a few bytes; a match would save far more on 30 repeats
    println!("PACKED guess right={} wrong={}", sizes[0], sizes[1]);
    assert!((sizes[0] - sizes[1]).abs() < 40, "{sizes:?}");
}
