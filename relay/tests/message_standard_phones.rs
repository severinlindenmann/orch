//! The new message format to phones (ORCH-2622, message-standard.md §5.7, §6, §7.2): a phone tells the relay what
//! it reads and gets orch.msg/2 items in its own list (state, requests, the command cards of its workspaces); a
//! phone's decision reaches the command's workspace; a phone asks to take back an Always. The relay faces the
//! outside: every way around a rule is refused here.
mod common;
use common::*;
use orch_relay::msgv2::ms_params_sha;
use serde_json::{json, Value};

const CHAT: &str = "c_secondserver0001";
const AT: &str = "2026-11-30T09:00:00Z";

fn v2(from: &str, to: &str, kind: &str, subtype: &str, extra: Value) -> Value {
    let mut m = json!({"schema": "orch.msg/2", "id": mid(), "from": from, "to": to, "chat": CHAT,
        "created_at": AT, "kind": kind, "subtype": subtype});
    for (k, v) in extra.as_object().unwrap() {
        m[k] = v.clone();
    }
    m
}

fn command(from: &str, to: &str, subtype: &str) -> Value {
    let mut m = v2(
        from,
        to,
        "command",
        subtype,
        json!({"summary": "Management asks to start: Test the second server",
        "command": {"target": to, "title": "Test the second server", "task": "Run the switch-over test on Friday",
            "limits": {"money": false}}}),
    );
    let sha = ms_params_sha(&m);
    m["command"]["params_sha256"] = sha.into();
    m
}

fn grant(id: &str, sender: &str, receiver: &str) -> Value {
    json!({"id": id, "sender": sender, "receiver": receiver, "action": "start_ticket",
        "scope": {"of": "chat", "chat": CHAT}, "created_by": "human:workspace", "created_at": AT})
}

fn grant_state(from: &str, to: &str, g: Value) -> Value {
    v2(
        from,
        to,
        "state",
        "grant",
        json!({"state": {"at": AT, "grant": g}}),
    )
}

/// The workspace takes these commands as v2 and nothing else (what orch lists, commands.READS).
async fn takes_commands(t: &T, w: &Ws) {
    let (s, v) = t
        .call(
            w,
            "PATCH",
            "/v1/me",
            Some(json!({"msg": {"versions": [1, 2], "actions": ["make_ticket", "start_ticket"]}})),
        )
        .await;
    assert_eq!(s, 200, "{v}");
}

async fn phone_reads_v2(t: &T, p: &(String, String)) {
    let (s, v) = t
        .phone(
            p,
            "PATCH",
            "/v1/phone/settings",
            Some(json!({"msg": {"versions": [1, 2]}})),
        )
        .await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(v["msg"]["versions"], json!([1, 2]));
}

async fn post(t: &T, w: &Ws, m: &Value) -> (u16, Value) {
    t.call(w, "POST", "/v1/messages", Some(m.clone())).await
}

async fn psend(t: &T, p: &(String, String), m: &Value) -> (u16, Value) {
    t.phone(p, "POST", "/v1/phone/messages", Some(m.clone()))
        .await
}

async fn items(t: &T, p: &(String, String), after: Option<&str>) -> Value {
    let path = match after {
        Some(a) => format!("/v1/phone/items?after={a}"),
        None => "/v1/phone/items".into(),
    };
    let (s, v) = t.phone(p, "GET", &path, None).await;
    assert_eq!(s, 200, "{v}");
    v
}

fn ids(v: &Value) -> Vec<String> {
    v["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|i| i["message"]["id"].as_str().unwrap().to_string())
        .collect()
}

#[tokio::test]
async fn a_phone_tells_what_it_reads_and_its_workspaces_hear_it() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let p = t.pair_phone(&[&a]).await;
    // never said: v1 only
    let (_, s) = t.phone(&p, "GET", "/v1/phone/settings", None).await;
    assert_eq!(s["msg"]["versions"], json!([1]));
    for bad in [
        json!({"msg": {"versions": [3]}}),
        json!({"msg": {"versions": []}}),
        json!({"msg": {"versions": [1, 2], "actions": ["run_anything"]}}),
        json!({"msg": {"versions": [1, 2], "more": true}}),
        json!({"msg": "2"}),
    ] {
        let (s, v) = t
            .phone(&p, "PATCH", "/v1/phone/settings", Some(bad.clone()))
            .await;
        assert_eq!(s, 422, "{bad} {v}");
    }
    let (_, s) = t.phone(&p, "GET", "/v1/phone/settings", None).await;
    assert_eq!(
        s["msg"]["versions"],
        json!([1]),
        "a refused value is not kept"
    );
    phone_reads_v2(&t, &p).await;
    // the workspace's phone list carries it (refresh)
    let (_, r) = t.call(&a, "GET", "/v1/refresh", None).await;
    let phone = r["workspaces"]["phones"]
        .as_array()
        .unwrap()
        .iter()
        .find(|x| x["id"] == p.0.as_str())
        .unwrap()
        .clone();
    assert_eq!(phone["msg"]["versions"], json!([1, 2]));
    // no token, or another phone's id with this token: nothing is set
    let stranger = (p.0.clone(), "orn_not-a-token".to_string());
    let (s, _) = t
        .phone(
            &stranger,
            "PATCH",
            "/v1/phone/settings",
            Some(json!({"msg": {"versions": [1, 2]}})),
        )
        .await;
    assert_eq!(s, 401);
}

#[tokio::test]
async fn pairing_takes_the_versions_and_a_new_sign_in_without_them_is_v1() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let pair = |msg: Option<Value>| {
        let t = &t;
        let a = &a;
        async move {
            let (s, v) = t.phone_code(&[&a.id], json!({"name": "Test iPhone"})).await;
            assert_eq!(s, 201, "{v}");
            let code = v["link"].as_str().unwrap().split("code=").nth(1).unwrap();
            let mut body = json!({"code": code, "name": "Test iPhone"});
            if let Some(m) = msg {
                body["msg"] = m;
            }
            let r = t
                .http
                .post(format!("{}/v1/phone/pair", t.base))
                .json(&body)
                .send()
                .await
                .unwrap();
            (
                r.status().as_u16(),
                r.json::<Value>().await.unwrap_or(Value::Null),
            )
        }
    };
    let (s, v) = pair(Some(json!({"versions": [1, 2]}))).await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(v["msg"]["versions"], json!([1, 2]));
    let (s, v) = pair(None).await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(v["msg"]["versions"], json!([1]));
    // a bad value refuses the pairing (the code is not used up by it)
    let (s, _) = pair(Some(json!({"versions": [9]}))).await;
    assert_eq!(s, 422);
}

#[tokio::test]
async fn a_v2_phone_gets_messages_requests_and_state_as_v2_oldest_first() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let p = t.pair_phone(&[&a]).await;
    phone_reads_v2(&t, &p).await;
    let (s, _) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/push",
            Some(json!({"apns_token": "abcdef0123000000000000000000000000000000000000000000000000000000", "sandbox": true})),
        )
        .await;
    assert_eq!(s, 204);
    let ticket = json!({"id": "t_nm391q", "key": "ORCH-2535", "owner": a.id});
    let note = v2(
        &a.id,
        "phones",
        "message",
        "result",
        json!({"summary": "ORCH-2535 is merged.", "details": "- the secret part stays in the app",
        "ticket": ticket}),
    );
    assert_eq!(post(&t, &a, &note).await.0, 201);
    let ask = v2(
        &a.id,
        "phones",
        "request",
        "question",
        json!({"summary": "Ship it today?", "ticket": ticket,
        "request": {"options": [{"id": "yes", "label": "Yes"}, {"id": "no", "label": "No"}],
            "respondents": ["human:owner"]}}),
    );
    let (s, v) = post(&t, &a, &ask).await;
    assert_eq!(s, 201, "{v}");
    // what v1 cannot carry now reaches the phone: a read mark and the state of the request
    let read = v2(
        &a.id,
        "phones",
        "state",
        "read",
        json!({"ticket": ticket,
        "state": {"reader": "human:workspace", "read_up_to": 2, "at": AT}}),
    );
    let (s, v) = post(&t, &a, &read).await;
    assert_eq!(s, 201, "{v}");
    let answered = v2(
        &a.id,
        "phones",
        "state",
        "item",
        json!({"state": {"of": ask["id"], "value": "answered", "where": "workspace", "rev": 1, "at": AT}}),
    );
    let (s, v) = post(&t, &a, &answered).await;
    assert_eq!(s, 201, "{v}");
    let got = items(&t, &p, None).await;
    assert_eq!(
        ids(&got),
        [&note, &ask, &read, &answered].map(|m| m["id"].as_str().unwrap().to_string())
    );
    let first = &got["items"][0];
    assert_eq!(first["message"]["schema"], "orch.msg/2");
    assert_eq!(first["message"]["via"], json!({"by": "workspace"}));
    assert_eq!(first["workspace_name"], "Orch Dev");
    assert_eq!(got["more"], false);
    // the place after the last item: nothing new there, and a made-up place is refused
    let next = got["next"].as_str().unwrap().to_string();
    let later = items(&t, &p, Some(&next)).await;
    assert_eq!(later["items"], json!([]));
    assert_eq!(later["next"], Value::Null);
    let (s, _) = t
        .phone(&p, "GET", "/v1/phone/items?after=not-a-place", None)
        .await;
    assert_eq!(s, 422);
    // paging keeps the order
    let (_, one) = t.phone(&p, "GET", "/v1/phone/items?limit=1", None).await;
    assert_eq!(ids(&one), [note["id"].as_str().unwrap()]);
    assert_eq!(one["more"], true);
    let rest = items(&t, &p, one["next"].as_str()).await;
    assert_eq!(ids(&rest).len(), 3);
    // v2 items are not in the older text list
    let (_, texts) = t.phone(&p, "GET", "/v1/phone/messages", None).await;
    assert_eq!(texts["items"], json!([]));
    // pushed with the summary alone: the message and the request, never state, never details
    let sent = t.push.sent.lock().unwrap().clone();
    assert_eq!(sent.len(), 2, "{sent:?}");
    let all = serde_json::to_string(&sent.iter().map(|s| &s.2).collect::<Vec<_>>()).unwrap();
    assert!(all.contains("ORCH-2535 is merged."), "{all}");
    assert!(all.contains("Ship it today?"), "{all}");
    assert!(!all.contains("secret part"), "{all}");
    assert_eq!(sent[1].2["message_id"], ask["id"]);
}

#[tokio::test]
async fn an_older_phone_next_to_a_new_one_still_gets_what_v1_can_carry() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let (old, new) = (t.pair_phone(&[&a]).await, t.pair_phone(&[&a]).await);
    phone_reads_v2(&t, &new).await;
    let note = v2(
        &a.id,
        "phones",
        "message",
        "note",
        json!({"summary": "Lunch is at twelve."}),
    );
    assert_eq!(post(&t, &a, &note).await.0, 201);
    // stored once, as the translation every phone reads
    for p in [&old, &new] {
        let (_, texts) = t.phone(p, "GET", "/v1/phone/messages", None).await;
        assert_eq!(texts["items"][0]["message"]["id"], note["id"]);
        assert_eq!(items(&t, p, None).await["items"], json!([]));
    }
    // a read mark has no v1 form: it goes to the phone that reads v2 (the older one keeps today's behaviour)
    let read = v2(
        &a.id,
        "phones",
        "state",
        "read",
        json!({"state": {"reader": "human:workspace", "read_up_to": 1, "at": AT}}),
    );
    assert_eq!(post(&t, &a, &read).await.0, 201);
    assert_eq!(ids(&items(&t, &new, None).await).len(), 1);
    // to the older phone alone: refused, the workspace hears why
    let mut to_old = read.clone();
    to_old["id"] = mid().into();
    to_old["to"] = old.0.clone().into();
    let (s, v) = post(&t, &a, &to_old).await;
    assert_eq!((s, v["error"].as_str()), (422, Some("needs_update")), "{v}");
    // and with no v2 phone at all the workspace hears the same (it then waits, chatstate.BACK_OFF)
    let b = t.add_ws("Fernscout").await;
    let _p = t.pair_phone(&[&b]).await;
    let mut alone = read.clone();
    alone["id"] = mid().into();
    alone["from"] = b.id.clone().into();
    let (s, v) = post(&t, &b, &alone).await;
    assert_eq!((s, v["error"].as_str()), (422, Some("needs_update")), "{v}");
}

#[tokio::test]
async fn a_phone_sees_only_its_own_workspaces_items() {
    let t = start().await;
    let (a, b) = (t.add_ws("Orch Dev").await, t.add_ws("Fernscout").await);
    t.rules(json!([rule(&a, &b, [true, false, true, true])]))
        .await;
    takes_commands(&t, &b).await;
    let (pa, pb) = (t.pair_phone(&[&a]).await, t.pair_phone(&[&b]).await);
    phone_reads_v2(&t, &pa).await;
    phone_reads_v2(&t, &pb).await;
    let note = v2(
        &b.id,
        "phones",
        "message",
        "note",
        json!({"summary": "Only for Fernscout's phones."}),
    );
    assert_eq!(post(&t, &b, &note).await.0, 201);
    let cmd = command(&a.id, &b.id, "start_ticket");
    assert_eq!(post(&t, &a, &cmd).await.0, 201);
    // the target's phone gets the card; the sender's phone gets neither (a command is no message to phones)
    assert_eq!(
        ids(&items(&t, &pb, None).await),
        [note["id"].as_str().unwrap(), cmd["id"].as_str().unwrap()]
    );
    assert_eq!(items(&t, &pa, None).await["items"], json!([]));
    // to one phone: only that phone, and only from a workspace on its list
    let direct = v2(
        &b.id,
        &pa.0,
        "message",
        "note",
        json!({"summary": "Not your phone."}),
    );
    assert!(post(&t, &b, &direct).await.0 >= 403);
    // the workspace takes itself off the phone: its items are gone from that phone's list at once
    let (s, _) = t
        .call(&b, "DELETE", &format!("/v1/phones/{}", pb.0), None)
        .await;
    assert_eq!(s, 204);
    // ORCH-4504: a phone reaches what its person may, so a drop only sticks when the person loses the right
    t.set_rights(&t.person_of(&pb.0), &[]).await;
    assert_eq!(items(&t, &pb, None).await["items"], json!([]));
    // a phone that was paired later sees no older broadcast
    tokio::time::sleep(std::time::Duration::from_millis(1100)).await;
    let late = t.pair_phone(&[&b]).await;
    phone_reads_v2(&t, &late).await;
    assert!(!ids(&items(&t, &late, None).await).contains(&note["id"].as_str().unwrap().to_string()));
}

#[tokio::test]
async fn a_phones_decision_reaches_a_workspace_that_takes_only_commands_and_the_state_comes_back() {
    let t = start().await;
    let (a, b, c) = (
        t.add_ws("Management").await,
        t.add_ws("Orch Dev").await,
        t.add_ws("Elsewhere").await,
    );
    t.rules(json!([
        rule(&a, &b, [true, false, false, true]),
        rule(&c, &b, [true, false, false, false])
    ]))
    .await;
    takes_commands(&t, &b).await;
    let p = t.pair_phone(&[&b]).await;
    phone_reads_v2(&t, &p).await;
    let outsider = t.pair_phone(&[&c]).await;
    let cmd = command(&a.id, &b.id, "start_ticket");
    assert_eq!(post(&t, &a, &cmd).await.0, 201);
    let decision = |from: &str, sha: &Value, choice: &str| {
        v2(
            from,
            &b.id,
            "message",
            "decision",
            json!({"reply_to": cmd["id"], "summary": "Allowed once",
            "decision": {"choice": choice, "params_sha256": sha, "by": "human:Somebody Else",
                "client_id": uuid()}}),
        )
    };
    let sha = &cmd["command"]["params_sha256"];
    // a phone that is not on the target's list decides nothing
    let (s, _) = psend(&t, &outsider, &decision(&outsider.0, sha, "allow_once")).await;
    assert_eq!(s, 403);
    // a decision for another version of the command
    let other_sha = json!("0".repeat(64));
    let (s, _) = psend(&t, &p, &decision(&p.0, &other_sha, "allow_once")).await;
    assert_eq!(s, 422);
    // the sender never decides its own command, and never marks it allowed
    let mut own = decision(&a.id, sha, "allow_once");
    own["to"] = b.id.clone().into();
    assert!(post(&t, &a, &own).await.0 >= 403);
    let allowed = |from: &str, to: &str| {
        v2(
            from,
            to,
            "state",
            "item",
            json!({"state": {"of": cmd["id"], "value": "allowed", "where": "phone", "rev": 1, "at": AT}}),
        )
    };
    let (s, v) = post(&t, &a, &allowed(&a.id, &b.id)).await;
    assert_eq!(s, 403, "{v}");
    // a workspace that never had the command hears that there is none (ORCH-4843)
    let (s, v) = post(&t, &c, &allowed(&c.id, &b.id)).await;
    assert_eq!(s, 404, "{v}");
    // the real one: stored as v2 for the workspace although it lists no `message` action. The phone need not
    // name its person: the relay sets it from the sign-in
    let mut d = decision(&p.0, sha, "allow_once");
    d["decision"].as_object_mut().unwrap().remove("by");
    let (s, v) = psend(&t, &p, &d).await;
    assert_eq!(s, 201, "{v}");
    let inbox = t.inbox(&b).await;
    let got = inbox.iter().find(|m| m["subtype"] == "decision").unwrap();
    assert_eq!(got["schema"], "orch.msg/2");
    assert_eq!(got["decision"]["by"], format!("human:{}", p.0));
    // a second phone tap is too late
    let (s, v) = psend(&t, &p, &decision(&p.0, sha, "no")).await;
    assert_eq!(
        (s, v["error"].as_str()),
        (409, Some("already_decided")),
        "{v}"
    );
    // the target tells its phones; they fold it onto the card
    let st = allowed(&b.id, "phones");
    let (s, v) = post(&t, &b, &st).await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(
        ids(&items(&t, &p, None).await),
        [&cmd, &d, &st].map(|m| m["id"].as_str().unwrap().to_string())
    );
    // a plain v2 note still reaches this workspace as v1 (it lists no `message`)
    let note = v2(
        &a.id,
        &b.id,
        "message",
        "note",
        json!({"summary": "Thanks."}),
    );
    assert_eq!(post(&t, &a, &note).await.0, 201);
    let inbox = t.inbox(&b).await;
    let n = inbox.iter().find(|m| m["id"] == note["id"]).unwrap();
    assert_eq!(n["schema"], "orch.msg/1");
}

#[tokio::test]
async fn take_back_from_a_phone_is_only_a_request_for_a_grant_on_record() {
    let t = start().await;
    let (a, b) = (t.add_ws("Management").await, t.add_ws("Orch Dev").await);
    t.rules(json!([rule(&a, &b, [true, false, false, true])]))
        .await;
    takes_commands(&t, &b).await;
    takes_commands(&t, &a).await;
    let p = t.pair_phone(&[&b]).await;
    phone_reads_v2(&t, &p).await;
    let other_phone = t.pair_phone(&[&a]).await;
    phone_reads_v2(&t, &other_phone).await;
    let gid = "g_a1a1a1a1a1a1a1a1";
    let g = grant(gid, &a.id, &b.id);
    // only the receiving workspace tells its phones about a grant
    assert_eq!(
        post(&t, &a, &grant_state(&a.id, "phones", g.clone()))
            .await
            .0,
        403
    );
    let mut back = g.clone();
    back["taken_back_at"] = "2026-12-01T08:00:00Z".into();
    back["taken_back_by"] = "human:Somebody Else".into();
    // before the workspace told its phones: no such Always for a phone
    let (s, _) = psend(&t, &p, &grant_state(&p.0, &b.id, back.clone())).await;
    assert_eq!(s, 403);
    let told = grant_state(&b.id, "phones", g.clone());
    let (s, v) = post(&t, &b, &told).await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(
        ids(&items(&t, &p, None).await),
        [told["id"].as_str().unwrap()]
    );
    // a phone never gives an Always this way
    let (s, v) = psend(&t, &p, &grant_state(&p.0, &b.id, g.clone())).await;
    assert_eq!(s, 403, "{v}");
    // another grant id, or the same id with another sender
    let mut unknown = back.clone();
    unknown["id"] = "g_b2b2b2b2b2b2b2b2".into();
    assert_eq!(
        psend(&t, &p, &grant_state(&p.0, &b.id, unknown)).await.0,
        403
    );
    let mut other_sender = back.clone();
    other_sender["sender"] = b.id.clone().into();
    assert_eq!(
        psend(&t, &p, &grant_state(&p.0, &b.id, other_sender))
            .await
            .0,
        403
    );
    // to a workspace that did not give it (on the phone's list or not), and from a phone of another workspace
    assert_eq!(
        psend(&t, &p, &grant_state(&p.0, &a.id, back.clone()))
            .await
            .0,
        403
    );
    assert_eq!(
        psend(
            &t,
            &other_phone,
            &grant_state(&other_phone.0, &b.id, back.clone())
        )
        .await
        .0,
        403
    );
    // `from` is the phone itself
    assert_eq!(
        psend(&t, &p, &grant_state(&b.id, &b.id, back.clone()))
            .await
            .0,
        403
    );
    // the real one: the workspace gets it, with the person from the sign-in (never the body's name)
    let ask = grant_state(&p.0, &b.id, back.clone());
    let (s, v) = psend(&t, &p, &ask).await;
    assert_eq!(s, 201, "{v}");
    let (s, v) = psend(&t, &p, &ask).await;
    assert_eq!((s, v["duplicate"].clone()), (200, json!(true)));
    let inbox = t.inbox(&b).await;
    let got = inbox.iter().find(|m| m["id"] == ask["id"]).unwrap();
    assert_eq!(
        got["state"]["grant"]["taken_back_by"],
        format!("human:{}", p.0)
    );
    assert_eq!(got["via"]["by"], "phone");
    // the relay took nothing back itself: the workspace keeps the grant and tells its phones the result
    let mut done = back.clone();
    done["taken_back_by"] = format!("human:{}", p.0).into();
    let result = grant_state(&b.id, "phones", done);
    assert_eq!(post(&t, &b, &result).await.0, 201);
    assert_eq!(ids(&items(&t, &p, None).await).len(), 3);
}

fn uuid() -> String {
    use rand::Rng;
    let h = format!("{:032x}", rand::thread_rng().gen::<u128>());
    format!(
        "{}-{}-{}-{}-{}",
        &h[..8],
        &h[8..12],
        &h[12..16],
        &h[16..20],
        &h[20..32]
    )
}
