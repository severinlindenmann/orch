//! Verified webhooks in (message-standard.md §5.8): GitHub and Stripe calls with their own proof headers.
mod common;
use common::*;
use serde_json::{json, Value};

async fn verified_webhook(t: &T, w: &Ws, body: Value) -> (u16, Value, String) {
    let (s, v) = t.call(w, "POST", "/v1/webhooks", Some(body)).await;
    let url = v["url"].as_str().map(|u| {
        format!(
            "{}{}",
            t.base,
            u.strip_prefix("https://relay.test").unwrap()
        )
    });
    (s, v, url.unwrap_or_default())
}

#[tokio::test]
async fn github_webhook_calls_are_verified_and_never_delivered_twice() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let (s, v, url) =
        verified_webhook(&t, &a, json!({"mode": "permanent", "verify": "github"})).await;
    assert_eq!(s, 201, "{v}");
    let secret = v["secret"].as_str().unwrap().to_string();
    assert!(secret.starts_with("whs_"));
    let body = "{\"action\":\"closed\"}";
    let sig = format!(
        "sha256={}",
        hex::encode(orch_relay::webhook_proof::hmac_sha256(
            secret.as_bytes(),
            body.as_bytes()
        ))
    );
    let call = |sig: String, delivery: &str| {
        t.http
            .post(&url)
            .header("X-GitHub-Event", "pull_request")
            .header("X-GitHub-Delivery", delivery.to_string())
            .header("X-Hub-Signature-256", sig)
            .body(body)
            .send()
    };
    assert_eq!(call(sig.clone(), "d-1").await.unwrap().status(), 202);
    // the same delivery again is a replay
    let r = call(sig.clone(), "d-1").await.unwrap();
    assert_eq!(r.status(), 401);
    let e: Value = r.json().await.unwrap();
    assert_eq!(e["error"], "bad_proof");
    // the same body and proof under a new delivery id is a replay too (the id is not covered by the proof)
    assert_eq!(call(sig.clone(), "d-9").await.unwrap().status(), 401);
    // a wrong proof
    assert_eq!(
        call(format!("sha256={}", "0".repeat(64)), "d-2")
            .await
            .unwrap()
            .status(),
        401
    );
    let items = t.inbox(&a).await;
    assert_eq!(items.len(), 1);
    assert_eq!(items[0]["body"]["verified"], true);
    assert_eq!(items[0]["body"]["integration"], "github");
    // a plain webhook says it is not verified
    let (_, _, plain) = verified_webhook(&t, &a, json!({"mode": "once"})).await;
    assert_eq!(
        t.http.post(&plain).body("x").send().await.unwrap().status(),
        202
    );
    let items = t.inbox(&a).await;
    assert_eq!(items[1]["body"]["verified"], false);
    // listed with its kind of proof; the secret is never listed
    let (_, l) = t.call(&a, "GET", "/v1/webhooks", None).await;
    let text = serde_json::to_string(&l).unwrap();
    assert!(
        text.contains("\"verify\":\"github\"") && !text.contains(&secret),
        "{text}"
    );
}

#[tokio::test]
async fn stripe_webhook_needs_its_secret_and_a_fresh_timestamp() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let (s, _, _) =
        verified_webhook(&t, &a, json!({"mode": "permanent", "verify": "stripe"})).await;
    assert_eq!(s, 422);
    let secret = "whsec_test0123456789abcdef";
    let (s, v, url) = verified_webhook(
        &t,
        &a,
        json!({"mode": "permanent", "verify": "stripe", "secret": secret}),
    )
    .await;
    assert_eq!(s, 201, "{v}");
    assert!(
        v.get("secret").is_none(),
        "a secret passed in is not echoed"
    );
    let body = "{\"type\":\"invoice.paid\"}";
    let head = |ts: i64| {
        let sig = orch_relay::webhook_proof::hmac_sha256(
            secret.as_bytes(),
            format!("{ts}.{body}").as_bytes(),
        );
        format!("t={ts},v1={}", hex::encode(sig))
    };
    let now = orch_relay::util::now();
    let post = |h: String| {
        t.http
            .post(&url)
            .header("Stripe-Signature", h)
            .body(body)
            .send()
    };
    assert_eq!(post(head(now)).await.unwrap().status(), 202);
    assert_eq!(post(head(now)).await.unwrap().status(), 401, "replay");
    assert_eq!(
        post(head(now - 600)).await.unwrap().status(),
        401,
        "too old"
    );
    assert_eq!(
        post("v1=abc".into()).await.unwrap().status(),
        401,
        "no timestamp"
    );
    assert_eq!(t.inbox(&a).await.len(), 1);
}
