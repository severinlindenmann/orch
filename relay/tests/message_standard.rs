//! Message standard v2 through the running relay (message-standard.md §11 ORCH-2536): workspace to workspace,
//! workspace to phone (translated for older phones), phone commands, verified webhooks in, version lists.
mod common;
use common::*;
use orch_relay::msgv2::ms_params_sha;
use serde_json::{json, Value};

const CHAT: &str = "c_secondserver0001";

fn v2(from: &Ws, to: &str, kind: &str, subtype: &str, extra: Value) -> Value {
    let mut m = json!({"schema": "orch.msg/2", "id": mid(), "from": from.id, "to": to, "chat": CHAT,
        "created_at": "2026-11-30T09:00:00Z", "kind": kind, "subtype": subtype});
    for (k, v) in extra.as_object().unwrap() {
        m[k] = v.clone();
    }
    m
}

fn command(from: &str, to: &str, subtype: &str) -> Value {
    let mut m = json!({"schema": "orch.msg/2", "id": mid(), "from": from, "to": to, "chat": CHAT,
        "created_at": "2026-11-30T09:00:00Z", "kind": "command", "subtype": subtype,
        "summary": "Management asks to start: Test the second server",
        "command": {"target": to, "title": "Test the second server", "task": "Run the switch-over test on Friday",
            "limits": {"money": false}}});
    let sha = ms_params_sha(&m);
    m["command"]["params_sha256"] = sha.into();
    m
}

async fn reads_v2(t: &T, w: &Ws) {
    let (s, v) = t
        .call(w, "PATCH", "/v1/me", Some(json!({"msg": {"versions": [1, 2],
            "actions": ["message", "files", "request", "open_chat", "make_ticket", "start_ticket"]}})))
        .await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(v["msg"]["versions"], json!([1, 2]));
}

async fn post(t: &T, w: &Ws, m: &Value) -> (u16, Value) {
    t.call(w, "POST", "/v1/messages", Some(m.clone())).await
}

#[tokio::test]
async fn v2_message_to_a_v2_workspace_is_kept_as_is_with_the_relays_via() {
    let t = start().await;
    let (a, b) = (t.add_ws("Management").await, t.add_ws("Orch Dev").await);
    t.rules(json!([rule(&a, &b, [true, false, false, false])]))
        .await;
    reads_v2(&t, &b).await;
    let m = v2(
        &a,
        &b.id,
        "message",
        "result",
        json!({"summary": "Second server is ordered; CHF 6 a month.",
        "details": "- ordered\n- paid", "ticket": {"id": "t_mgmt24", "key": "MGMT-24", "owner": a.id}}),
    );
    let (s, v) = post(&t, &a, &m).await;
    assert_eq!(s, 201, "{v}");
    // a retry with the same id and content is a duplicate; other content is a conflict
    assert_eq!(post(&t, &a, &m).await.1["duplicate"], true);
    let mut other = m.clone();
    other["summary"] = "Something else".into();
    assert_eq!(post(&t, &a, &other).await.0, 409);
    let items = t.inbox(&b).await;
    assert_eq!(items.len(), 1);
    let got = &items[0];
    assert_eq!(got["schema"], "orch.msg/2");
    assert_eq!(got["summary"], m["summary"]);
    assert_eq!(got["via"], json!({"by": "workspace"}));
    // the directory tells others what b reads
    let (_, r) = t.call(&a, "GET", "/v1/refresh", None).await;
    let dir = serde_json::to_string(&r).unwrap();
    assert!(dir.contains("\"versions\":[1,2]"), "{dir}");
}

#[tokio::test]
async fn v2_message_to_an_older_workspace_is_translated_down() {
    let t = start().await;
    let (a, b) = (t.add_ws("Management").await, t.add_ws("Fernscout").await);
    t.rules(json!([rule(&a, &b, [true, false, true, true])]))
        .await;
    let m = v2(
        &a,
        &b.id,
        "message",
        "note",
        json!({"summary": "3 things need you; the rest is done.",
        "details": "- ORCH-2509 merged"}),
    );
    assert_eq!(post(&t, &a, &m).await.0, 201);
    let mk = command(&a.id, &b.id, "make_ticket");
    assert_eq!(post(&t, &a, &mk).await.0, 201);
    // start_ticket on an existing ticket cannot be carried by v1: the sender hears the receiver needs an update
    let mut on_ticket = command(&a.id, &b.id, "start_ticket");
    on_ticket["command"]["ticket"] = json!({"id": "t_fern12", "owner": b.id});
    let sha = ms_params_sha(&on_ticket);
    on_ticket["command"]["params_sha256"] = sha.into();
    let (s, v) = post(&t, &a, &on_ticket).await;
    assert_eq!((s, v["error"].as_str()), (422, Some("needs_update")), "{v}");
    assert_eq!(v["message"], "Fernscout needs an update for this.");
    let items = t.inbox(&b).await;
    assert_eq!(items.len(), 2);
    assert_eq!(items[0]["schema"], "orch.msg/1");
    assert_eq!(items[0]["type"], "text");
    assert_eq!(
        items[0]["body"]["text"],
        "3 things need you; the rest is done.\n\n- ORCH-2509 merged"
    );
    assert_eq!(items[0]["id"], m["id"]);
    assert_eq!(items[1]["type"], "delegate");
    assert_eq!(items[1]["body"]["title"], "Test the second server");
}

#[tokio::test]
async fn each_action_needs_its_own_pair_rule() {
    let t = start().await;
    let (a, b) = (t.add_ws("Management").await, t.add_ws("Orch Dev").await);
    t.rules(json!([rule(&a, &b, [true, false, false, false])]))
        .await;
    reads_v2(&t, &b).await;
    // text allowed, but no command and no file rides along on it
    let (s, v) = post(&t, &a, &command(&a.id, &b.id, "start_ticket")).await;
    assert_eq!((s, v["error"].as_str()), (403, Some("not_allowed")), "{v}");
    assert_eq!(v["message"], "Management may not send this to Orch Dev.");
    assert_eq!(
        post(&t, &a, &command(&a.id, &b.id, "make_ticket")).await.0,
        403
    );
    // open_chat follows text
    assert_eq!(
        post(&t, &a, &command(&a.id, &b.id, "open_chat")).await.0,
        201
    );
    let with_file = v2(
        &a,
        &b.id,
        "message",
        "note",
        json!({"summary": "The order",
        "attachments": [{"kind": "file", "id": "b_0000000000000001", "name": "order.pdf", "size": 3,
        "sha256": "0".repeat(64)}]}),
    );
    assert_eq!(post(&t, &a, &with_file).await.0, 403);
    // a link is not a file
    let with_link = v2(
        &a,
        &b.id,
        "message",
        "note",
        json!({"summary": "The order",
        "attachments": [{"kind": "link", "name": "Hoster", "url": "https://example.com/order"}]}),
    );
    assert_eq!(post(&t, &a, &with_link).await.0, 201);
    // unknown subtype of a command is refused by the shape
    let mut odd = command(&a.id, &b.id, "start_ticket");
    odd["subtype"] = "delete_everything".into();
    assert_eq!(post(&t, &a, &odd).await.0, 422);
    // the other way has no rule at all
    let back = v2(&b, &a.id, "message", "note", json!({"summary": "Hi"}));
    assert_eq!(post(&t, &b, &back).await.0, 403);
}

#[tokio::test]
async fn sender_via_summary_and_hash_are_checked() {
    let t = start().await;
    let (a, b) = (t.add_ws("Management").await, t.add_ws("Orch Dev").await);
    t.rules(json!([rule(&a, &b, [true, true, true, true])]))
        .await;
    reads_v2(&t, &b).await;
    // from is the sign-in
    let spoof = v2(&b, &b.id, "message", "note", json!({"summary": "x"}));
    assert_eq!(post(&t, &a, &spoof).await.0, 403);
    // via is the relay's
    let own_via = v2(
        &a,
        &b.id,
        "message",
        "note",
        json!({"summary": "x", "via": {"by": "webhook"}}),
    );
    let (s, v) = post(&t, &a, &own_via).await;
    assert_eq!((s, v["error"].as_str()), (422, Some("invalid")));
    // the summary rule is repairable and says how
    let long = v2(
        &a,
        &b.id,
        "message",
        "note",
        json!({"summary": "x".repeat(236)}),
    );
    let (s, v) = post(&t, &a, &long).await;
    assert_eq!(s, 422);
    assert_eq!(
        v["message"],
        "Summary is 236 characters; at most 200. Move the rest to details."
    );
    // a command whose hash does not match what it asks
    let mut cmd = command(&a.id, &b.id, "start_ticket");
    cmd["command"]["task"] = "Something the card did not show".into();
    let (s, v) = post(&t, &a, &cmd).await;
    assert_eq!(
        (s, v["message"].as_str()),
        (422, Some("params_sha256 does not match the command."))
    );
    // an expired command
    let mut old = command(&a.id, &b.id, "start_ticket");
    old["command"]["expires_at"] = "2020-01-01T00:00:00Z".into();
    let sha = ms_params_sha(&old);
    old["command"]["params_sha256"] = sha.into();
    assert_eq!(
        post(&t, &a, &old).await.1["message"],
        "This command has expired."
    );
    // a file the sender did not upload
    let (s2, up) = t.call(&b, "POST", "/v1/blobs", None).await;
    assert_eq!(s2, 201, "{up}");
    let theirs = v2(
        &a,
        &b.id,
        "message",
        "file",
        json!({"summary": "File",
        "attachments": [{"kind": "file", "id": up["blob_id"], "name": "x.pdf", "size": up["size"],
        "sha256": up["sha256"]}]}),
    );
    assert_eq!(
        post(&t, &a, &theirs).await.1["message"],
        "You did not upload that file."
    );
}

#[tokio::test]
async fn a_command_is_decided_once() {
    let t = start().await;
    let (a, b) = (t.add_ws("Management").await, t.add_ws("Orch Dev").await);
    t.rules(json!([
        rule(&a, &b, [true, false, false, true]),
        rule(&b, &a, [true, false, false, false])
    ]))
    .await;
    reads_v2(&t, &a).await;
    reads_v2(&t, &b).await;
    let cmd = command(&a.id, &b.id, "start_ticket");
    assert_eq!(post(&t, &a, &cmd).await.0, 201);
    // the same command id again (a retry) is one command
    assert_eq!(post(&t, &a, &cmd).await.1["duplicate"], true);
    let sha = cmd["command"]["params_sha256"].clone();
    let decision = |choice: &str| {
        v2(
            &b,
            &a.id,
            "message",
            "decision",
            json!({"reply_to": cmd["id"], "summary": "Allowed once",
            "decision": {"choice": choice, "params_sha256": sha, "by": "human:Severin", "where": "workspace"}}),
        )
    };
    // the sender may not decide its own command
    let mut own = decision("allow_once");
    own["from"] = a.id.clone().into();
    own["to"] = b.id.clone().into();
    assert_eq!(post(&t, &a, &own).await.0, 403);
    // a decision for another version of the command
    let mut wrong = decision("allow_once");
    wrong["decision"]["params_sha256"] = "0".repeat(64).into();
    assert_eq!(post(&t, &b, &wrong).await.0, 422);
    assert_eq!(post(&t, &b, &decision("allow_once")).await.0, 201);
    let (s, v) = post(&t, &b, &decision("no")).await;
    assert_eq!(
        (s, v["error"].as_str()),
        (409, Some("already_decided")),
        "{v}"
    );
    // the target settles the command's state; the sender cannot mark it finished
    let st = |from: &Ws, to: &Ws, value: &str| {
        v2(
            from,
            &to.id,
            "state",
            "item",
            json!({"state": {"of": cmd["id"], "value": value,
            "at": "2026-11-30T10:00:00Z"}}),
        )
    };
    assert_eq!(post(&t, &b, &st(&b, &a, "started")).await.0, 201);
    let (s, v) = post(&t, &a, &st(&a, &b, "finished")).await;
    assert_eq!((s, v["error"].as_str()), (403, Some("not_allowed")), "{v}");
}

#[tokio::test]
async fn state_writers_are_checked() {
    let t = start().await;
    let (a, b) = (t.add_ws("Management").await, t.add_ws("Orch Dev").await);
    t.rules(json!([rule(&a, &b, [true, false, false, false])]))
        .await;
    reads_v2(&t, &b).await;
    // a ticket snapshot only from the ticket's workspace
    let snap = |owner: &str| {
        v2(
            &a,
            &b.id,
            "state",
            "ticket",
            json!({"ticket": {"id": "t_mgmt24", "owner": owner},
            "state": {"ticket_view": {"title": "Second server", "status": "active", "running": false, "light": true}, "rev": 3,
            "at": "2026-11-30T10:00:00Z"}}),
        )
    };
    assert_eq!(post(&t, &a, &snap(&a.id)).await.0, 201);
    assert_eq!(post(&t, &a, &snap(&b.id)).await.0, 403);
    // a workspace does not read; a grant is kept by its receiver
    let read = v2(
        &a,
        &b.id,
        "state",
        "read",
        json!({"state": {"reader": "human:Severin", "read_up_to": 4,
        "at": "2026-11-30T10:00:00Z"}}),
    );
    assert_eq!(post(&t, &a, &read).await.0, 403);
    let grant = v2(
        &a,
        &b.id,
        "state",
        "grant",
        json!({"state": {"at": "2026-11-30T10:00:00Z", "grant": {
        "id": "g_0000000000000001", "sender": b.id, "receiver": b.id, "action": "start_ticket",
        "scope": {"of": "chat", "chat": CHAT}, "created_by": "human:Severin", "created_at": "2026-11-30T10:00:00Z"}}}),
    );
    let (s, v) = post(&t, &a, &grant).await;
    assert!(s == 403 || s == 422, "{s} {v}");
}

#[tokio::test]
async fn workspace_to_phone_goes_down_to_the_older_phone_and_is_pushed() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let p = t.pair_phone(&[&a]).await;
    let m = v2(
        &a,
        "phones",
        "message",
        "result",
        json!({"summary": "ORCH-2535 is merged.",
        "ticket": {"id": "t_nm391q", "key": "ORCH-2535", "owner": a.id}}),
    );
    let (s, v) = post(&t, &a, &m).await;
    assert_eq!(s, 201, "{v}");
    let (_, msgs) = t.phone(&p, "GET", "/v1/phone/messages", None).await;
    let text = serde_json::to_string(&msgs).unwrap();
    assert!(text.contains("ORCH-2535 is merged."), "{text}");
    // a command never goes to a phone
    let mut cmd = command(&a.id, "phones", "start_ticket");
    cmd["command"]["target"] = a.id.clone().into();
    assert!(post(&t, &a, &cmd).await.0 >= 403);
}

#[tokio::test]
async fn phone_starts_a_ticket_under_the_workspaces_allow() {
    let t = start().await;
    let (a, b) = (t.add_ws("Orch Dev").await, t.add_ws("Fernscout").await);
    let other = t.add_ws("Elsewhere").await;
    let p = t.pair_phone(&[&a, &b]).await;
    reads_v2(&t, &a).await;
    let mut cmd = command(&p.0, &a.id, "start_ticket");
    cmd["summary"] = "Start: check the winter routes".into();
    let (s, v) = t
        .phone(&p, "POST", "/v1/phone/messages", Some(cmd.clone()))
        .await;
    assert_eq!(s, 201, "{v}");
    // a second tap or a retry is the same command
    let (s, v) = t
        .phone(&p, "POST", "/v1/phone/messages", Some(cmd.clone()))
        .await;
    assert_eq!((s, v["duplicate"].clone()), (200, json!(true)));
    let items: Vec<Value> = t
        .inbox(&a)
        .await
        .into_iter()
        .filter(|m| m["kind"] == "command")
        .collect();
    assert_eq!(items.len(), 1);
    assert_eq!(
        items[0]["via"],
        json!({"by": "phone", "person": "human:Test iPhone"})
    );
    // New chat too
    let chat = command(&p.0, &a.id, "open_chat");
    assert_eq!(
        t.phone(&p, "POST", "/v1/phone/messages", Some(chat))
            .await
            .0,
        201
    );
    // a workspace not on the phone's list
    let not_listed = command(&p.0, &other.id, "start_ticket");
    assert_eq!(
        t.phone(&p, "POST", "/v1/phone/messages", Some(not_listed))
            .await
            .0,
        403
    );
    // an older workspace on the list: the phone hears it needs an update
    let older = command(&p.0, &b.id, "start_ticket");
    let (s, v) = t.phone(&p, "POST", "/v1/phone/messages", Some(older)).await;
    assert_eq!((s, v["error"].as_str()), (422, Some("needs_update")), "{v}");
    // from is the phone
    let mut spoof = command(&a.id, &a.id, "start_ticket");
    spoof["id"] = mid().into();
    assert_eq!(
        t.phone(&p, "POST", "/v1/phone/messages", Some(spoof))
            .await
            .0,
        403
    );
    // a phone does not send requests
    let req = json!({"schema": "orch.msg/2", "id": mid(), "from": p.0, "to": a.id, "chat": CHAT,
        "created_at": "2026-11-30T09:00:00Z", "kind": "request", "subtype": "question", "summary": "Ok?",
        "request": {"options": [{"id": "yes", "label": "Yes"}, {"id": "no", "label": "No"}],
            "respondents": ["human:owner"]}});
    assert_eq!(
        t.phone(&p, "POST", "/v1/phone/messages", Some(req)).await.0,
        403
    );
}

#[tokio::test]
async fn phone_decision_needs_and_compares_its_client_id() {
    let t = start().await;
    let (a, b) = (t.add_ws("Management").await, t.add_ws("Orch Dev").await);
    t.rules(json!([rule(&a, &b, [true, false, false, true])]))
        .await;
    reads_v2(&t, &b).await;
    let p = t.pair_phone(&[&b]).await;
    let cmd = command(&a.id, &b.id, "start_ticket");
    assert_eq!(post(&t, &a, &cmd).await.0, 201);
    let decision = |cid: &str, choice: &str| {
        json!({"schema": "orch.msg/2", "id": mid(), "from": p.0, "to": b.id, "chat": CHAT,
            "created_at": "2026-11-30T09:00:00Z", "kind": "message", "subtype": "decision", "reply_to": cmd["id"],
            "summary": "Allowed once", "decision": {"choice": choice,
            "params_sha256": cmd["command"]["params_sha256"], "by": "human:Test iPhone", "client_id": cid}})
    };
    let mut no_cid = decision("x", "allow_once");
    no_cid["decision"]
        .as_object_mut()
        .unwrap()
        .remove("client_id");
    let (s, v) = t
        .phone(&p, "POST", "/v1/phone/messages", Some(no_cid))
        .await;
    assert_eq!(
        (s, v["message"].as_str()),
        (
            422,
            Some("An answer or decision from a phone needs its client_id.")
        )
    );
    let cid = "8f14e45f-ceea-4e7a-9c3b-1f6c2b3a4d5e";
    let first = decision(cid, "allow_once");
    assert_eq!(
        t.phone(&p, "POST", "/v1/phone/messages", Some(first.clone()))
            .await
            .0,
        201
    );
    let (s, v) = t.phone(&p, "POST", "/v1/phone/messages", Some(first)).await;
    assert_eq!((s, v["duplicate"].clone()), (200, json!(true)));
    // the same client_id with another choice is a conflict, never a second decision
    let (s, _) = t
        .phone(&p, "POST", "/v1/phone/messages", Some(decision(cid, "no")))
        .await;
    assert_eq!(s, 409);
    // another tap with a new client_id: already decided
    let (s, v) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/messages",
            Some(decision("1f0e3dad-9990-4c3b-8d2e-5a4b3c2d1e0f", "no")),
        )
        .await;
    assert_eq!(
        (s, v["error"].as_str()),
        (409, Some("already_decided")),
        "{v}"
    );
    let items = t.inbox(&b).await;
    let d = items.iter().find(|m| m["subtype"] == "decision").unwrap();
    assert_eq!(d["decision"]["by"], "human:Test iPhone");
}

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
        hex::encode(orch_relay::webhooks::hmac_sha256(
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
    // a wrong signature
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
        let sig =
            orch_relay::webhooks::hmac_sha256(secret.as_bytes(), format!("{ts}.{body}").as_bytes());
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

#[tokio::test]
async fn version_list_is_checked() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    for bad in [
        json!({"versions": [3]}),
        json!({"versions": []}),
        json!({"versions": [2], "actions": ["fly"]}),
        json!({"versions": [2], "other": 1}),
    ] {
        let (s, v) = t
            .call(&a, "PATCH", "/v1/me", Some(json!({"msg": bad})))
            .await;
        assert_eq!(s, 422, "{bad} {v}");
    }
    let (s, _) = t
        .call(
            &a,
            "PATCH",
            "/v1/me",
            Some(json!({"msg": {"versions": [2]}, "description": "x"})),
        )
        .await;
    assert_eq!(s, 422);
    let (_, me) = t.call(&a, "GET", "/v1/whoami", None).await;
    assert_eq!(me["msg"]["versions"], json!([1]));
}
