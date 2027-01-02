//! ORCH-7021: a helper's words on the phone while it writes them (`POST /v1/live-words`, `event: words`), and how
//! long a push takes (`/v1/phone/push-seen`, `/v1/push-times`).
mod common;
use common::*;
use serde_json::{json, Value};
use std::time::Duration;

type Phone = (String, String);

/// The phone writes in the workspace's General chat: the id of its text.
async fn asks(t: &T, p: &Phone, ws: &Ws) -> String {
    let (s, v) = t
        .phone(
            p,
            "POST",
            "/v1/phone/send",
            Some(
                json!({"to": ws.id, "general": true, "text": "What is open?",
                "client_id": "506c7836-7437-445a-9d9b-d89cfa9280b1"}),
            ),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    v["id"].as_str().unwrap().into()
}

fn words(ws: &Ws, to: &str, asked: &str, n: i64, text: &str) -> Value {
    json!({"schema": "orch.msg/1", "id": mid(), "from": ws.id, "to": to, "type": "text", "reply_to": asked,
        "created_at": "2027-01-02T09:00:00Z",
        "body": {"text": text, "general": true, "live": {"n": n}}})
}

async fn live(t: &T, ws: &Ws, m: Value) -> (u16, Value) {
    t.call(ws, "POST", "/v1/live-words", Some(m)).await
}

struct Stream {
    r: reqwest::Response,
    buf: String,
}

async fn open(t: &T, p: &Phone) -> Stream {
    let r = t
        .http
        .get(format!("{}/v1/feed/live", t.base))
        .header("X-Orch-Phone", &p.0)
        .header("Authorization", format!("Bearer {}", p.1))
        .header("Origin", "https://relay.test")
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    Stream {
        r,
        buf: String::new(),
    }
}

impl Stream {
    /// The next `words` event, or None when none comes within `ms`.
    async fn words(&mut self, ms: u64) -> Option<Value> {
        let read = async {
            loop {
                while let Some(i) = self.buf.find("\n\n") {
                    let ev: String = self.buf.drain(..i + 2).collect();
                    if ev.contains("event: words") {
                        assert!(!ev.contains("id:"), "the cursor stays: {ev}");
                        let d = ev.lines().find_map(|l| l.strip_prefix("data:")).unwrap();
                        return serde_json::from_str(d.trim()).unwrap();
                    }
                }
                let b = self.r.chunk().await.unwrap().expect("the stream is open");
                self.buf.push_str(&String::from_utf8_lossy(&b));
            }
        };
        tokio::time::timeout(Duration::from_millis(ms), read)
            .await
            .ok()
    }
}

#[tokio::test]
async fn only_the_phone_that_asked_reads_the_words_while_they_are_written() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let (lea, marco) = (t.pair_phone(&[&a]).await, t.pair_phone(&[&a]).await);
    let asked = asks(&t, &lea, &a).await;
    let (mut hers, mut his) = (open(&t, &lea).await, open(&t, &marco).await);
    let (s, v) = live(&t, &a, words(&a, &lea.0, &asked, 1, "Two are open.")).await;
    assert_eq!(s, 200, "{v}");
    let got = hers.words(3000).await.expect("at once");
    assert_eq!(got["text"], "Two are open.");
    assert_eq!(
        (&got["workspace"], &got["reply_to"]),
        (&json!(a.id), &json!(asked))
    );
    live(
        &t,
        &a,
        words(&a, &lea.0, &asked, 3, "Two are open.\nFlour first."),
    )
    .await;
    assert_eq!(
        hers.words(3000).await.unwrap()["text"],
        "Two are open.\nFlour first."
    );
    // an older call that comes late changes nothing
    live(&t, &a, words(&a, &lea.0, &asked, 2, "late")).await;
    assert!(hers.words(300).await.is_none());
    assert!(his.words(300).await.is_none(), "never another phone");
    // a page that connects again has the newest words at once
    drop(hers);
    let mut again = open(&t, &lea).await;
    assert_eq!(
        again.words(3000).await.unwrap()["text"],
        "Two are open.\nFlour first."
    );
    // the end: nothing more to show
    let mut end = words(&a, &lea.0, &asked, 4, "-");
    end["body"]["live"]["end"] = json!(true);
    assert_eq!(live(&t, &a, end).await.0, 200);
    assert_eq!(again.words(3000).await.unwrap()["text"], "");
    // nothing was kept: no message, no push
    let n: i64 = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row(
            "SELECT COUNT(*) FROM messages WHERE from_addr=?1",
            [&a.id],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(n, 0);
    assert!(t.push.sent.lock().unwrap().is_empty());
}

#[tokio::test]
async fn words_for_a_phone_that_did_not_ask_are_refused() {
    let t = start().await;
    let (a, b) = (t.add_ws("Alpha").await, t.add_ws("Beta").await);
    let (lea, marco) = (t.pair_phone(&[&a, &b]).await, t.pair_phone(&[&a]).await);
    let asked = asks(&t, &lea, &a).await;
    let refused = [
        words(&a, &marco.0, &asked, 1, "not his"),
        words(&a, &lea.0, "m_zzzzzzzzzzzzzzzz", 1, "nobody asked"),
        words(&b, &lea.0, &asked, 1, "asked another workspace"),
        words(&a, "phones", &asked, 1, "everybody"),
        words(&b, &marco.0, &asked, 1, "not connected"),
    ];
    for (m, by) in refused.into_iter().zip([&a, &a, &b, &a, &b]) {
        let (s, v) = live(&t, by, m.clone()).await;
        assert!(s == 403 || s == 422, "{s} {v} for {m}");
    }
    // not in another's name, not without the access key, not with more than words
    assert_eq!(live(&t, &b, words(&a, &lea.0, &asked, 1, "x")).await.0, 403);
    let wrong = Ws {
        id: a.id.clone(),
        token: "orn_wrong".into(),
    };
    assert_eq!(
        live(&t, &wrong, words(&a, &lea.0, &asked, 1, "x")).await.0,
        401
    );
    let mut card = words(&a, &lea.0, &asked, 1, "x");
    card["body"]["speak"] = json!({"lang": "en"});
    assert_eq!(live(&t, &a, card).await.0, 422);
    // live words are never stored as a message
    let m = words(&a, &lea.0, &asked, 1, "x");
    assert_eq!(t.call(&a, "POST", "/v1/messages", Some(m)).await.0, 422);
    // a text of more than an hour ago is answered by its message only
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE messages SET stored_at=stored_at-3601 WHERE id=?1",
            [&asked],
        )
        .unwrap();
    assert_eq!(live(&t, &a, words(&a, &lea.0, &asked, 1, "x")).await.0, 403);
    let mut hers = open(&t, &lea).await;
    assert!(hers.words(300).await.is_none());
}

#[tokio::test]
async fn a_phone_cut_from_the_workspace_reads_nothing_more() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let lea = t.pair_phone(&[&a]).await;
    let asked = asks(&t, &lea, &a).await;
    assert_eq!(live(&t, &a, words(&a, &lea.0, &asked, 1, "x")).await.0, 200);
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE phones SET workspaces='[]' WHERE id=?1", [&lea.0])
        .unwrap();
    let mut hers = open(&t, &lea).await;
    assert!(hers.words(300).await.is_none(), "kept words neither");
    assert_eq!(live(&t, &a, words(&a, &lea.0, &asked, 2, "y")).await.0, 403);
}

#[tokio::test]
async fn unsigned_words_are_refused_when_only_signed_messages_count() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let lea = t.pair_phone(&[&a]).await;
    let asked = asks(&t, &lea, &a).await;
    orch_relay::signgate::set_require_signed(&t.app.db.lock().unwrap(), true).unwrap();
    let (s, v) = live(&t, &a, words(&a, &lea.0, &asked, 1, "x")).await;
    assert_eq!(
        (s, v["error"].as_str()),
        (422, Some("missing_signature")),
        "{v}"
    );
}

#[tokio::test]
async fn how_long_a_push_took_is_kept_once_and_only_as_a_time() {
    let t = start().await;
    let (a, b) = (t.add_ws("Alpha").await, t.add_ws("Beta").await);
    let (lea, marco) = (t.pair_phone(&[&a]).await, t.pair_phone(&[&a]).await);
    let token = "abcdef0123000000000000000000000000000000000000000000000000000000";
    let body = json!({"apns_token": token, "sandbox": true});
    assert_eq!(
        t.phone(&lea, "POST", "/v1/phone/push", Some(body)).await.0,
        204
    );
    let (s, v) = t.send(&a, "phones", "text", json!({"text": "Ready"})).await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(t.push.sent.lock().unwrap().len(), 1);
    let seen = format!("/v1/phone/push-seen?id={}", v["id"].as_str().unwrap());
    // a phone that got no push, and a push nobody sent, count for nothing
    assert_eq!(t.phone(&marco, "GET", &seen, None).await.0, 200);
    assert_eq!(
        t.phone(&lea, "GET", "/v1/phone/push-seen?id=m_x", None)
            .await
            .0,
        200
    );
    let times = || async { t.call(&a, "GET", "/v1/push-times", None).await.1 };
    assert_eq!(times().await["app"], json!({"count": 0}));
    for _ in 0..2 {
        assert_eq!(t.phone(&lea, "GET", &seen, None).await.0, 200); // the second time counts for nothing
    }
    let got = times().await;
    assert_eq!(got["app"]["count"], 1, "{got}");
    assert!(got["app"]["median_ms"].as_i64().unwrap() < 5000, "{got}");
    assert_eq!(got["web"], json!({"count": 0}));
    // another workspace sees only its own; without a sign-in nobody says or reads anything
    let (_, other) = t.call(&b, "GET", "/v1/push-times", None).await;
    assert_eq!(other["app"], json!({"count": 0}));
    let bad = (lea.0.clone(), "wrong".to_string());
    assert_eq!(t.phone(&bad, "GET", &seen, None).await.0, 401);
}
