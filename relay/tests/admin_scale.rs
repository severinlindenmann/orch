//! ORCH-3440: the relay admin API hands out People and Phones a page at a time and searches and filters itself, so
//! the admin page stays fast at 10,000 people, 100 workspaces and 300 phones. Without `limit` the old answers stay.
mod common;
use common::*;
use serde_json::Value;
use std::collections::HashSet;

const PEOPLE: usize = 10_000;
const WORKSPACES: usize = 100;
const PHONES: usize = 300;

struct Seeded {
    t: T,
    ws: Vec<String>,
}

fn person_name(k: usize) -> String {
    const FIRST: [&str; 10] = [
        "Anna", "Ben", "Clara", "David", "Elena", "Felix", "Greta", "Hannah", "Ivan", "Julia",
    ];
    format!("{} Person{k:05}", FIRST[k % FIRST.len()])
}

/// 100 workspaces through the API; 10,000 people (every third waits for setup, rights on 1-3 workspaces) and 300
/// phones and browsers (a third online, a third never set up, a third last seen 10 days ago; four of five belong
/// to a person) written straight into the database, as the API takes one per call.
async fn seed() -> Seeded {
    let t = start().await;
    let mut ws = vec![];
    for i in 0..WORKSPACES {
        ws.push(t.add_ws(&format!("Team {i:03}")).await.id);
    }
    {
        let mut c = t.app.db.lock().unwrap();
        let tx = c.transaction().unwrap();
        let now = orch_relay::util::now();
        for k in 0..PEOPLE {
            let id = format!("rp_{k:016x}");
            let set_up = k % 3 != 0;
            tx.execute(
                "INSERT INTO people(id,name,email,created_at,pw_hash,totp) VALUES(?1,?2,?3,?4,?5,?6)",
                rusqlite::params![
                    id,
                    person_name(k),
                    format!("p{k}@example.com"),
                    now,
                    set_up.then_some("x"),
                    set_up.then_some(b"x".to_vec())
                ],
            )
            .unwrap();
            for j in 0..(k % 3 + 1) {
                tx.execute(
                    "INSERT OR IGNORE INTO person_rights(person,workspace,access) VALUES(?1,?2,?3)",
                    rusqlite::params![
                        id,
                        ws[(k * 7 + j * 29) % WORKSPACES],
                        if j == 0 { "owner" } else { "member" }
                    ],
                )
                .unwrap();
            }
        }
        for k in 0..PHONES {
            let reach: Vec<&String> = (0..k % 4 + 1)
                .map(|j| &ws[(k * 3 + j * 17) % WORKSPACES])
                .collect();
            let (token, last) = match k % 3 {
                0 => (Some("h"), Some(now)),
                1 => (None, None),
                _ => (Some("h"), Some(now - 10 * 86400)),
            };
            let person = (k % 5 != 0).then(|| format!("rp_{:016x}", k * 31 % PEOPLE));
            tx.execute(
                "INSERT INTO phones(id,name,workspaces,token_hash,created_at,last_seen,kind,person_id) VALUES(?1,?2,?3,?4,?5,?6,?7,?8)",
                rusqlite::params![
                    format!("ph_{k:05}"),
                    format!("Device {k:03}"),
                    serde_json::to_string(&reach).unwrap(),
                    token,
                    now,
                    last,
                    if k % 4 == 0 { "browser" } else { "phone" },
                    person
                ],
            )
            .unwrap();
        }
        tx.commit().unwrap();
    }
    Seeded { t, ws }
}

async fn get(t: &T, path: &str) -> Value {
    let (s, v) = t.admin_json("GET", path, None).await;
    assert_eq!(s, 200, "{path}: {v}");
    v
}

fn ids(v: &Value) -> Vec<String> {
    v["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|p| p["id"].as_str().unwrap().to_string())
        .collect()
}

#[tokio::test]
async fn people_come_a_page_at_a_time_at_ten_thousand() {
    let Seeded { t, ws } = seed().await;
    let started = std::time::Instant::now();
    let r = t
        .http
        .get(format!("{}/admin/api/people?limit=15", t.admin))
        .header("X-Orch-Admin", ADMIN)
        .send()
        .await
        .unwrap();
    let body = r.text().await.unwrap();
    println!(
        "one page of 10,000 people: {} bytes in {:?}",
        body.len(),
        started.elapsed()
    );
    assert!(
        body.len() < 20_000,
        "one page stays small: {} bytes",
        body.len()
    );
    let v: Value = serde_json::from_str(&body).unwrap();
    assert_eq!(v["items"].as_array().unwrap().len(), 15);
    assert_eq!(
        (
            v["total"].as_i64(),
            v["offset"].as_i64(),
            v["limit"].as_i64()
        ),
        (Some(10_000), Some(0), Some(15))
    );
    let waiting = (0..PEOPLE).filter(|k| k % 3 == 0).count() as i64;
    assert_eq!(v["counts"]["all"], 10_000);
    assert_eq!(v["counts"]["waiting"], waiting);
    assert_eq!(v["counts"]["set_up"], 10_000 - waiting);
    // sorted by name, every person once over all pages
    let first = &v["items"][0];
    assert_eq!(first["name"], "Anna Person00000");
    assert!(first["workspaces"].is_object() && first["set_up"] == false);
    let mut seen = HashSet::new();
    let mut offset = 0;
    while offset < PEOPLE {
        let p = get(&t, &format!("/admin/api/people?limit=100&offset={offset}")).await;
        for id in ids(&p) {
            assert!(seen.insert(id), "a person came twice");
        }
        offset += 100;
    }
    assert_eq!(seen.len(), PEOPLE);
    // past the end: an empty page, the total still right
    let p = get(&t, "/admin/api/people?limit=15&offset=20000").await;
    assert!(ids(&p).is_empty() && p["total"] == 10_000);
    // limit is held to 1-100
    assert_eq!(
        get(&t, "/admin/api/people?limit=5000").await["items"]
            .as_array()
            .unwrap()
            .len(),
        100
    );
    assert_eq!(
        get(&t, "/admin/api/people?limit=0").await["items"]
            .as_array()
            .unwrap()
            .len(),
        1
    );

    // state filter
    let p = get(&t, "/admin/api/people?limit=100&state=waiting").await;
    assert_eq!(p["total"], waiting);
    assert!(p["items"]
        .as_array()
        .unwrap()
        .iter()
        .all(|x| x["set_up"] == false));
    let p = get(&t, "/admin/api/people?limit=100&state=set_up").await;
    assert_eq!(p["total"], 10_000 - waiting);
    assert!(p["items"]
        .as_array()
        .unwrap()
        .iter()
        .all(|x| x["set_up"] == true));

    // workspace filter: exactly the people with a right on it, counted under the filter
    let w = &ws[7];
    let expect: HashSet<String> = (0..PEOPLE)
        .filter(|k| (0..k % 3 + 1).any(|j| &ws[(k * 7 + j * 29) % WORKSPACES] == w))
        .map(|k| format!("rp_{k:016x}"))
        .collect();
    let p = get(&t, &format!("/admin/api/people?limit=100&ws={w}")).await;
    assert_eq!(p["counts"]["all"].as_u64().unwrap() as usize, expect.len());
    let mut got = HashSet::new();
    let mut offset = 0;
    loop {
        let p = get(
            &t,
            &format!("/admin/api/people?limit=100&ws={w}&offset={offset}"),
        )
        .await;
        let page = ids(&p);
        if page.is_empty() {
            break;
        }
        for x in p["items"].as_array().unwrap() {
            assert!(
                x["workspaces"].get(w).is_some(),
                "every match can open the workspace"
            );
        }
        got.extend(page);
        offset += 100;
    }
    assert_eq!(got, expect);

    // search: name or e-mail, any case; the counts follow the search
    let p = get(&t, "/admin/api/people?limit=15&q=person0004").await;
    assert_eq!(p["total"], 10, "Person00040-Person00049");
    assert_eq!(p["counts"]["all"], 10);
    let p = get(&t, "/admin/api/people?limit=15&q=P1234%40EXAMPLE").await;
    assert_eq!(ids(&p), vec![format!("rp_{:016x}", 1234)]);
    let p = get(&t, "/admin/api/people?limit=15&q=anna%20person0000").await;
    assert_eq!(p["total"], 1);
    // umlauts and other non-ASCII letters fold in any case (ORCH-3482)
    {
        let c = t.app.db.lock().unwrap();
        for (id, name) in [
            ("rp_umlaut_a", "Ärger Özil"),
            ("rp_umlaut_b", "ŁÓDŹ Straße"),
        ] {
            c.execute(
                "INSERT INTO people(id,name,email,created_at) VALUES(?1,?2,NULL,?3)",
                rusqlite::params![id, name, orch_relay::util::now()],
            )
            .unwrap();
        }
    }
    for (q, want) in [
        ("%C3%A4rger", "rp_umlaut_a"),
        ("%C3%B6zil", "rp_umlaut_a"),
        ("%C3%84RGER", "rp_umlaut_a"),
        ("%C5%82%C3%B3d%C5%BA", "rp_umlaut_b"),
    ] {
        let p = get(&t, &format!("/admin/api/people?limit=15&q={q}")).await;
        assert_eq!(ids(&p), vec![want.to_string()], "q={q}");
    }
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "DELETE FROM people WHERE id LIKE 'rp\\_umlaut\\_%' ESCAPE '\\'",
            [],
        )
        .unwrap();
    // %, _ and \ are plain characters, not patterns
    for q in ["%25", "_", "%5C", "%25%25"] {
        let p = get(&t, &format!("/admin/api/people?limit=15&q={q}")).await;
        assert_eq!(p["total"], 0, "q={q} must match nothing");
    }
    // a quote cannot break out of the query
    let p = get(&t, "/admin/api/people?limit=15&q=%27%20OR%201%3D1%20--").await;
    assert_eq!(p["total"], 0);
    let p = get(&t, "/admin/api/people?limit=15&ws=%27%20OR%201%3D1%20--").await;
    assert_eq!(p["total"], 0);
    // search, filter and workspace together
    let p = get(
        &t,
        &format!("/admin/api/people?limit=100&q=clara&state=set_up&ws={w}"),
    )
    .await;
    for x in p["items"].as_array().unwrap() {
        assert!(
            x["name"].as_str().unwrap().starts_with("Clara")
                && x["set_up"] == true
                && x["workspaces"].get(w).is_some()
        );
    }

    // one person by id (a panel opened from a link)
    let one = get(&t, &format!("/admin/api/people/rp_{:016x}", 42)).await;
    assert_eq!(one["name"], person_name(42));
    let (s, _) = t
        .admin_json("GET", "/admin/api/people/rp_nobody", None)
        .await;
    assert_eq!(s, 404);
}

#[tokio::test]
async fn the_old_people_answer_is_unchanged_without_limit() {
    let t = start().await;
    let w = t.add_ws("Studio").await;
    for n in ["Ben", "anna"] {
        let (s, v) = t
            .admin_json(
                "POST",
                "/admin/api/people",
                Some(serde_json::json!({"name": n, "workspaces": {w.id.clone(): "member"}})),
            )
            .await;
        assert_eq!(s, 201, "{v}");
    }
    let v = get(&t, "/admin/api/people").await;
    let names: Vec<&str> = v
        .as_array()
        .expect("a plain list")
        .iter()
        .map(|p| p["name"].as_str().unwrap())
        .collect();
    assert_eq!(names, ["anna", "Ben"]);
    let v = get(&t, "/admin/api/phones").await;
    assert!(
        v["items"].as_array().unwrap().is_empty()
            && v["next"].is_null()
            && v.get("total").is_none()
    );
}

#[tokio::test]
async fn phones_come_a_page_at_a_time_with_filters_and_search() {
    let Seeded { t, .. } = seed().await;
    let all = get(&t, "/admin/api/phones").await;
    assert_eq!(
        all["items"].as_array().unwrap().len(),
        PHONES,
        "without limit every phone, as before"
    );
    let v = get(&t, "/admin/api/phones?limit=15").await;
    assert_eq!(v["items"].as_array().unwrap().len(), 15);
    assert_eq!(v["total"], PHONES);
    let third = PHONES / 3;
    assert_eq!(v["counts"]["all"], PHONES);
    assert_eq!(v["counts"]["online"], third);
    assert_eq!(v["counts"]["waiting"], third);
    assert_eq!(v["counts"]["away"], third);
    assert_eq!(v["items"][0]["name"], "Device 000");
    // the person's name rides along (Belongs to) and the idle fields stay
    let p1 = v["items"]
        .as_array()
        .unwrap()
        .iter()
        .find(|p| p["id"] == "ph_00001")
        .unwrap();
    assert_eq!(p1["person_name"], person_name(31));
    assert_eq!(p1["person"], format!("rp_{:016x}", 31));
    assert!(p1.get("days_left").is_some() && p1.get("_last").is_none());
    let p0 = v["items"]
        .as_array()
        .unwrap()
        .iter()
        .find(|p| p["id"] == "ph_00000")
        .unwrap();
    assert!(p0["person"].is_null() && p0["person_name"].is_null());

    for (state, want) in [("online", 0), ("waiting", 1), ("away", 2)] {
        let mut offset = 0;
        let mut n = 0;
        loop {
            let p = get(
                &t,
                &format!("/admin/api/phones?limit=100&state={state}&offset={offset}"),
            )
            .await;
            let items = p["items"].as_array().unwrap();
            if items.is_empty() {
                break;
            }
            for x in items {
                let k: usize = x["id"].as_str().unwrap()[3..].parse().unwrap();
                assert_eq!(k % 3, want, "{state}: {x}");
            }
            n += items.len();
            offset += 100;
        }
        assert_eq!(n, third, "{state}");
    }
    let b = get(&t, "/admin/api/phones?limit=100&kind=browser").await;
    assert_eq!(b["total"], PHONES / 4);
    assert_eq!(b["counts"]["all"], PHONES / 4, "counts follow the kind");
    assert!(b["items"]
        .as_array()
        .unwrap()
        .iter()
        .all(|p| p["kind"] == "browser"));
    // search by the phone's name or by its person's name
    let s = get(&t, "/admin/api/phones?limit=15&q=device%20012").await;
    assert_eq!(ids(&s), ["ph_00012"]);
    let s = get(
        &t,
        &format!(
            "/admin/api/phones?limit=15&q={}",
            person_name(31).replace(' ', "%20")
        ),
    )
    .await;
    assert!(ids(&s).contains(&"ph_00001".to_string()));
    let s = get(&t, "/admin/api/phones?limit=15&q=nobody-has-this").await;
    assert_eq!(
        (s["total"].as_i64(), s["counts"]["all"].as_i64()),
        (Some(0), Some(0))
    );
}

#[tokio::test]
async fn paged_lists_and_busiest_stay_admin_only() {
    let t = start().await;
    for path in [
        "/admin/api/people?limit=15",
        "/admin/api/people?limit=15&q=a",
        "/admin/api/people/rp_0000000000000001",
        "/admin/api/phones?limit=15",
        "/admin/api/messages/busiest",
    ] {
        for key in [None, Some("wrong-key")] {
            let mut r = t.http.get(format!("{}{path}", t.admin));
            if let Some(k) = key {
                r = r.header("X-Orch-Admin", k);
            }
            assert_eq!(r.send().await.unwrap().status(), 401, "{path} with {key:?}");
        }
        // the public listener does not serve the admin API at all
        let r = t
            .http
            .get(format!("{}{path}", t.base))
            .header("X-Orch-Admin", ADMIN)
            .send()
            .await
            .unwrap();
        assert_ne!(r.status(), 200, "{path} on the public side");
    }
    // a workspace's own token is not an admin key
    let w = t.add_ws("Studio").await;
    let r = t
        .http
        .get(format!("{}/admin/api/people?limit=15", t.admin))
        .header("X-Orch-Admin", &w.token)
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 401);
}

#[tokio::test]
async fn busiest_connections_of_the_week() {
    let t = start().await;
    let (a, b, c) = (
        t.add_ws("Alpha").await,
        t.add_ws("Beta").await,
        t.add_ws("Gamma").await,
    );
    t.rules(serde_json::json!([
        rule(&a, &b, [true, true, false, false]),
        rule(&b, &c, [true, true, false, false])
    ]))
    .await;
    for _ in 0..3 {
        let (s, v) = t
            .send(&a, &b.id, "text", serde_json::json!({"text": "hi"}))
            .await;
        assert_eq!(s, 201, "{v}");
    }
    let (s, _) = t
        .send(&b, &c.id, "text", serde_json::json!({"text": "hi"}))
        .await;
    assert_eq!(s, 201);
    // an old message does not count
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE messages SET stored_at=stored_at-8*86400 WHERE from_addr=?1",
            [&b.id],
        )
        .unwrap();
    let v = get(&t, "/admin/api/messages/busiest").await;
    let items = v["items"].as_array().unwrap();
    assert_eq!(items.len(), 1, "{v}");
    assert_eq!(
        (
            items[0]["from"].as_str(),
            items[0]["to"].as_str(),
            items[0]["messages"].as_i64()
        ),
        (Some(a.id.as_str()), Some(b.id.as_str()), Some(3))
    );
    let v = get(&t, "/admin/api/messages/busiest?days=30").await;
    assert_eq!(v["items"].as_array().unwrap().len(), 2);
    // traffic with an address that is not a workspace (a phone) never takes a top-five place
    {
        let db = t.app.db.lock().unwrap();
        for i in 0..10 {
            db.execute(
                "INSERT INTO messages(id,from_addr,to_addr,type,created_at,digest,payload,stored_at)
                 VALUES(?1,'ph_x',?2,'text','2026-12-08T00:00:00Z','d',x'00',strftime('%s','now'))",
                rusqlite::params![format!("m_phone_{i}"), a.id],
            )
            .unwrap();
        }
    }
    let v = get(&t, "/admin/api/messages/busiest?days=30").await;
    let items = v["items"].as_array().unwrap();
    assert_eq!(items.len(), 2, "{v}");
    assert!(items.iter().all(|x| x["from"] != "ph_x"), "{v}");
}

/// ORCH-3747: Online, Offline and Not set up hold every phone once, so the Overview's numbers each have a tab with the
/// same count. A phone seen yesterday is Offline but not Seen long ago (before, such phones fit no tab: 50 of 300 in
/// the map harness).
#[tokio::test]
async fn every_phone_is_in_exactly_one_of_online_offline_or_not_set_up() {
    let Seeded { t, .. } = seed().await;
    let third = PHONES / 3;
    // ten phones that were "seen long ago" were seen yesterday instead
    {
        let db = t.app.db.lock().unwrap();
        db.execute(
            "UPDATE phones SET last_seen=strftime('%s','now')-86400 WHERE id IN (SELECT id FROM phones WHERE token_hash IS NOT NULL AND last_seen < strftime('%s','now')-7*86400 ORDER BY id LIMIT 10)",
            [],
        )
        .unwrap();
    }
    let v = get(&t, "/admin/api/phones?limit=15").await;
    let c = &v["counts"];
    let n = |k: &str| c[k].as_u64().unwrap() as usize;
    assert_eq!(n("online") + n("offline") + n("waiting"), n("all"), "{c}");
    assert_eq!(n("offline"), third, "{c}");
    assert_eq!(n("away"), third - 10, "seen yesterday is not long ago: {c}");
    // the filter lists exactly as many as its count says, and each one is set up and not online
    let f = get(&t, "/admin/api/phones?limit=100&state=offline").await;
    let items = f["items"].as_array().unwrap();
    assert_eq!(f["total"], third);
    assert_eq!(items.len(), third.min(100));
    assert!(
        items
            .iter()
            .all(|p| p["paired"] == true && p["online"] == false),
        "{f}"
    );
    // the plain list the Overview counts from agrees with the relay's counts
    let all = get(&t, "/admin/api/phones").await;
    let list = all["items"].as_array().unwrap();
    assert_eq!(
        list.iter().filter(|p| p["online"] == true).count(),
        n("online")
    );
    assert_eq!(
        list.iter().filter(|p| p["paired"] == false).count(),
        n("waiting")
    );
}
