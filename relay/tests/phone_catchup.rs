//! ORCH-3535 (B2, issue 4459): a phone that missed a busy day catches up in seconds. The relay keeps for a phone only
//! the newest quiet ticket snapshot (`state` `ticket`) per ticket, ordered by the snapshot's ticket revision
//! (`state.rev`): an older one never hides a newer one. Questions, results and failures are never dropped or changed.
//!
//! `catch_up_after_100_tickets` is the CI perf test: 100 tickets, each with 17 quiet snapshots (the median of the
//! orch workspace on 9 Dec was 10, up to 58), a result each and 20 questions; then a phone reads its feed from the
//! start in pages of 200, as the app does. It prints rows, bytes and time, and fails when the catch-up reads more than
//! one snapshot per ticket or loses a question or result.
mod common;
use common::*;
use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};
use std::time::Instant;

const AT: &str = "2026-12-09T09:00:00Z";

fn chat_of(ws: &str, tid: &str) -> String {
    orch_relay::fanout::ms_chat_id(ws, tid)
}

fn tid(n: usize) -> String {
    format!("t_perf{n:04}")
}

/// A quiet snapshot of ticket `t` at revision `rev` (`light`: the small status-only view).
fn snapshot(w: &Ws, t: &str, rev: i64, light: bool, lines: usize) -> Value {
    let mut view = json!({"title": format!("Ticket {t}"), "status": "open", "running": true});
    if light {
        view["light"] = true.into();
    } else {
        view["checklist"] =
            json!([{"text": "Build it", "done": rev % 2 == 1}, {"text": "Test it", "done": false}]);
        view["done"] = (rev % 2).into();
        view["total"] = 2.into();
        view["attachments"] = json!([]);
        view["history_tail"] = (0..lines)
            .map(|i| json!({"at": AT, "who": "Claude", "role": "agent", "text": format!("Step {i} of revision {rev}: wrote the code and ran the tests again")}))
            .collect::<Vec<_>>()
            .into();
    }
    json!({"schema": "orch.msg/2", "id": mid(), "from": w.id, "to": "person", "chat": chat_of(&w.id, t),
        "created_at": AT, "kind": "state", "subtype": "ticket", "ticket": {"id": t, "owner": w.id},
        "state": {"ticket_view": view, "rev": rev, "at": AT}})
}

/// A pushed result (a message with the ticket's page in its body): never dropped.
fn result(w: &Ws, t: &str, seq: i64) -> Value {
    json!({"schema": "orch.msg/2", "id": mid(), "from": w.id, "to": "person", "chat": chat_of(&w.id, t),
        "created_at": AT, "kind": "message", "subtype": "update", "ticket": {"id": t, "owner": w.id}, "seq": seq,
        "summary": format!("Done: Ticket {t}"),
        "body": {"update": {"kind": "result"}, "ticket_view": {"title": format!("Ticket {t}"), "status": "done", "running": false,
            "checklist": [], "done": 0, "total": 0, "history_tail": [], "attachments": []}}})
}

fn question(w: &Ws, t: &str, seq: i64) -> Value {
    json!({"schema": "orch.msg/2", "id": mid(), "from": w.id, "to": "person", "chat": chat_of(&w.id, t),
        "created_at": AT, "kind": "request", "subtype": "question", "ticket": {"id": t, "owner": w.id}, "seq": seq,
        "summary": "Ship it today?",
        "request": {"options": [{"id": "yes", "label": "Yes", "recommended": true}, {"id": "no", "label": "No"}],
            "respondents": ["human:owner"], "question_id": format!("q{}", seq)}})
}

async fn post(t: &T, w: &Ws, m: &Value) {
    let (s, v) = t.call(w, "POST", "/v1/messages", Some(m.clone())).await;
    assert!(s == 201 || s == 200, "{s} {v}");
}

/// Everything the phone reads from cursor `after` on, in pages of 200 (AppModel+V2.swift loadFeed): the items, the
/// pages, the bytes of the answers.
async fn read_all(
    t: &T,
    p: &(String, String),
    after: Option<String>,
) -> (Vec<Value>, usize, usize, Option<String>) {
    let (mut items, mut pages, mut bytes, mut cursor) = (vec![], 0, 0, after);
    loop {
        let q = match &cursor {
            Some(c) => format!("/v1/feed?limit=200&after={c}"),
            None => "/v1/feed?limit=200".to_string(),
        };
        let (s, v) = t.phone(p, "GET", &q, None).await;
        assert_eq!(s, 200, "{v}");
        pages += 1;
        bytes += serde_json::to_vec(&v).unwrap().len();
        items.extend(v["items"].as_array().unwrap().iter().cloned());
        if let Some(n) = v["next"].as_str() {
            cursor = Some(n.to_string());
        }
        if v["more"] != json!(true) {
            break;
        }
    }
    (items, pages, bytes, cursor)
}

fn of_kind<'a>(items: &'a [Value], kind: &str, subtype: &str) -> Vec<&'a Value> {
    items
        .iter()
        .map(|i| &i["message"])
        .filter(|m| m["kind"] == kind && m["subtype"] == subtype)
        .collect()
}

fn ids(items: &[Value]) -> Vec<String> {
    items
        .iter()
        .map(|i| i["message"]["id"].as_str().unwrap().to_string())
        .collect()
}

#[tokio::test]
async fn catch_up_after_100_tickets() {
    let t = start().await;
    // a busy day sent in seconds: more than a workspace may send in a minute (ORCH-4843)
    t.app
        .sends_per_minute
        .store(u32::MAX, std::sync::atomic::Ordering::Relaxed);
    let w = t.add_ws("Busy").await;
    let p = t.pair_phone(&[&w]).await;
    let (tickets, per_ticket) = (100usize, 17i64);
    let mut must: HashSet<String> = HashSet::new();
    let mut newest: HashMap<String, i64> = HashMap::new();
    // the steps of all tickets interleave, as a busy workspace sends them
    for rev in 1..=per_ticket {
        for n in 0..tickets {
            let id = tid(n);
            post(&t, &w, &snapshot(&w, &id, rev, rev % 4 == 3, 12)).await;
            newest.insert(id, rev);
        }
    }
    for n in 0..tickets {
        let r = result(&w, &tid(n), 1);
        must.insert(r["id"].as_str().unwrap().into());
        post(&t, &w, &r).await;
        if n % 5 == 0 {
            let q = question(&w, &tid(n), 2);
            must.insert(q["id"].as_str().unwrap().into());
            post(&t, &w, &q).await;
        }
    }
    let stored = tickets * per_ticket as usize + must.len();

    let started = Instant::now();
    let (items, pages, bytes, _) = read_all(&t, &p, None).await;
    let ms = started.elapsed().as_millis();
    let snaps = of_kind(&items, "state", "ticket");
    println!(
        "ORCH-3535 catch-up: {tickets} tickets, {stored} rows stored -> phone read {} rows ({} snapshots) in {pages} pages, {bytes} bytes, {ms} ms",
        items.len(),
        snaps.len()
    );
    // every question and result is there, unchanged
    let got: HashSet<String> = ids(&items).into_iter().collect();
    for id in &must {
        assert!(got.contains(id), "a question or result was lost: {id}");
    }
    // one snapshot per ticket: the newest full one (the light ones at rev 3, 7, 11, 15 are older than rev 17)
    assert_eq!(snaps.len(), tickets, "one snapshot per ticket");
    for m in snaps {
        let t = m["ticket"]["id"].as_str().unwrap();
        assert_eq!(m["state"]["rev"].as_i64(), newest.get(t).copied(), "{t}");
    }
    assert!(pages <= 2, "{pages} pages");
}

/// Sends `ms` in order and returns what a phone reading from the start sees of ticket `id`: (rev, light) in feed order.
async fn seen(t: &T, w: &Ws, p: &(String, String), id: &str, ms: &[Value]) -> Vec<(i64, bool)> {
    for m in ms {
        post(t, w, m).await;
    }
    let (items, ..) = read_all(t, p, None).await;
    of_kind(&items, "state", "ticket")
        .into_iter()
        .filter(|m| m["ticket"]["id"] == id)
        .map(|m| {
            (
                m["state"]["rev"].as_i64().unwrap(),
                m["state"]["ticket_view"]["light"] == json!(true),
            )
        })
        .collect()
}

#[tokio::test]
async fn a_newer_snapshot_hides_the_older_ones_of_its_ticket_only() {
    let t = start().await;
    let w = t.add_ws("Orch").await;
    let p = t.pair_phone(&[&w]).await;
    let (a, b) = ("t_aaaaaa", "t_bbbbbb");
    let got = seen(
        &t,
        &w,
        &p,
        a,
        &[
            snapshot(&w, a, 1, false, 2),
            snapshot(&w, b, 1, false, 2),
            snapshot(&w, a, 2, false, 2),
        ],
    )
    .await;
    assert_eq!(got, vec![(2, false)]);
    let (items, ..) = read_all(&t, &p, None).await;
    let bs: Vec<_> = of_kind(&items, "state", "ticket")
        .into_iter()
        .filter(|m| m["ticket"]["id"] == b)
        .collect();
    assert_eq!(bs.len(), 1, "another ticket keeps its own snapshot");
}

#[tokio::test]
async fn an_older_revision_that_comes_late_never_replaces_a_newer_one() {
    let t = start().await;
    let w = t.add_ws("Orch").await;
    let p = t.pair_phone(&[&w]).await;
    let a = "t_aaaaaa";
    let got = seen(
        &t,
        &w,
        &p,
        a,
        &[snapshot(&w, a, 5, false, 2), snapshot(&w, a, 4, false, 2)],
    )
    .await;
    assert_eq!(got, vec![(5, false)]);
}

#[tokio::test]
async fn a_light_view_never_hides_a_full_one_and_a_full_one_hides_older_light_ones() {
    let t = start().await;
    let w = t.add_ws("Orch").await;
    let p = t.pair_phone(&[&w]).await;
    let a = "t_aaaaaa";
    // full 1, light 2, light 3: the full page stays (a light view only overlays it), only the newest light one
    let got = seen(
        &t,
        &w,
        &p,
        a,
        &[
            snapshot(&w, a, 1, false, 2),
            snapshot(&w, a, 2, true, 0),
            snapshot(&w, a, 3, true, 0),
        ],
    )
    .await;
    assert_eq!(got, vec![(1, false), (3, true)]);
    // a full 4 hides both; a late light 3b stays hidden behind it
    let got = seen(
        &t,
        &w,
        &p,
        a,
        &[snapshot(&w, a, 4, false, 2), snapshot(&w, a, 3, true, 0)],
    )
    .await;
    assert_eq!(got, vec![(4, false)]);
}

#[tokio::test]
async fn questions_results_and_messages_are_never_dropped() {
    let t = start().await;
    let w = t.add_ws("Orch").await;
    let p = t.pair_phone(&[&w]).await;
    let a = "t_aaaaaa";
    let (r, q) = (result(&w, a, 1), question(&w, a, 2));
    for m in [
        snapshot(&w, a, 1, false, 2),
        r.clone(),
        q.clone(),
        snapshot(&w, a, 2, false, 2),
    ] {
        post(&t, &w, &m).await;
    }
    let (items, ..) = read_all(&t, &p, None).await;
    let got = ids(&items);
    assert!(got.contains(&r["id"].as_str().unwrap().to_string()));
    assert!(got.contains(&q["id"].as_str().unwrap().to_string()));
    // the result keeps its own ticket page, unchanged
    let res = items
        .iter()
        .find(|i| i["message"]["id"] == r["id"])
        .unwrap();
    assert_eq!(res["message"]["body"]["ticket_view"]["status"], "done");
    assert_eq!(of_kind(&items, "state", "ticket").len(), 1);
}

#[tokio::test]
async fn a_phone_reading_from_its_cursor_gets_only_what_is_new() {
    let t = start().await;
    let w = t.add_ws("Orch").await;
    let p = t.pair_phone(&[&w]).await;
    let a = "t_aaaaaa";
    post(&t, &w, &snapshot(&w, a, 1, false, 2)).await;
    let (_, _, _, cursor) = read_all(&t, &p, None).await;
    assert!(cursor.is_some());
    // the phone kept its cursor (ORCH-3535 c2): after a start it reads on from there
    for rev in 2..=6 {
        post(&t, &w, &snapshot(&w, a, rev, false, 2)).await;
    }
    let (items, ..) = read_all(&t, &p, cursor).await;
    let revs: Vec<i64> = of_kind(&items, "state", "ticket")
        .iter()
        .map(|m| m["state"]["rev"].as_i64().unwrap())
        .collect();
    assert_eq!(revs, vec![6]);
}

#[tokio::test]
async fn a_snapshot_to_another_address_never_hides_one_to_the_person() {
    let t = start().await;
    let w = t.add_ws("Orch").await;
    let p = t.pair_phone(&[&w]).await;
    let a = "t_aaaaaa";
    post(&t, &w, &snapshot(&w, a, 1, false, 2)).await;
    // a newer snapshot of the same ticket to an address that reaches other devices (here: the ticket's chat)
    let mut other = snapshot(&w, a, 2, false, 2);
    other["to"] = chat_of(&w.id, a).into();
    let _ = t.call(&w, "POST", "/v1/messages", Some(other)).await;
    let (items, ..) = read_all(&t, &p, None).await;
    let revs: Vec<i64> = of_kind(&items, "state", "ticket")
        .iter()
        .filter(|m| m["to"] == "person")
        .map(|m| m["state"]["rev"].as_i64().unwrap())
        .collect();
    assert_eq!(revs, vec![1], "the person's own page stays");
}
