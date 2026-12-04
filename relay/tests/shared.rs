mod common;
use base64::Engine;
use common::*;
use serde_json::json;

fn skill_tar(prefix: &str, text: &str) -> Vec<u8> {
    let mut tar = tar::Builder::new(Vec::new());
    let mut h = tar::Header::new_gnu();
    h.set_size(text.len() as u64);
    h.set_mode(0o644);
    h.set_cksum();
    tar.append_data(&mut h, format!("{prefix}SKILL.md"), text.as_bytes())
        .unwrap();
    let raw = tar.into_inner().unwrap();
    let mut gz = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::fast());
    std::io::Write::write_all(&mut gz, &raw).unwrap();
    gz.finish().unwrap()
}

#[tokio::test]
async fn shared_assign_refresh_snapshot_and_hint() {
    let t = start().await;
    let (a, b) = (t.add_ws("Pilatus").await, t.add_ws("Home").await);
    t.rules(json!([rule(&a, &b, [true, false, false, false])]))
        .await;
    let r = t
        .http
        .put(format!("{}/admin/api/shared/skills/acme-sql", t.admin))
        .header("X-Orch-Admin", ADMIN)
        .body(skill_tar("acme-sql/", "---\nname: acme-sql\n---\n"))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    let v: serde_json::Value = r.json().await.unwrap();
    assert_eq!(v, json!({"name": "acme-sql", "version": 1}));
    assert_eq!(
        t.admin_json(
            "PUT",
            "/admin/api/shared/mcp/acme-docs",
            Some(json!({"config": {"command": "npx"}}))
        )
        .await
        .0,
        200
    );
    assert_eq!(
        t.admin_json(
            "PUT",
            "/admin/api/shared/credentials/ACME_TOKEN",
            Some(json!({"value": "s3cret"}))
        )
        .await
        .0,
        200
    );
    // not assigned yet: nothing for Home, no hint
    let (_, snap) = t.call(&b, "GET", "/v1/refresh", None).await;
    assert_eq!(snap["skills"], json!([]));
    assert!(t.inbox(&b).await.is_empty());

    let (s, _) = t.admin_json("PUT", &format!("/admin/api/shared/assign/{}", b.id),
        Some(json!({"skills": ["acme-sql"], "mcp": ["acme-docs"], "credentials": ["ACME_TOKEN"]}))).await;
    assert_eq!(s, 200);
    let hint = t.inbox(&b).await;
    assert_eq!(hint.len(), 1);
    assert_eq!(hint[0]["type"], "refresh-hint");
    let (_, snap) = t.call(&b, "GET", "/v1/refresh", None).await;
    assert_eq!(snap["version"], hint[0]["body"]["version"]);
    assert_eq!(snap["skills"][0]["name"], "acme-sql");
    let f = snap["skills"][0]["files"]["SKILL.md"].as_str().unwrap();
    assert!(
        String::from_utf8(base64::engine::general_purpose::STANDARD.decode(f).unwrap())
            .unwrap()
            .contains("acme-sql")
    );
    assert_eq!(snap["mcp"]["acme-docs"]["command"], "npx");
    assert_eq!(snap["credentials"]["ACME_TOKEN"], "s3cret");
    // directory: Home sees Pilatus (rule Pilatus -> Home)
    let d = &snap["workspaces"];
    assert_eq!(d["schema"], "orch.workspaces/1");
    assert_eq!(d["self"], b.id.as_str());
    assert_eq!(d["workspaces"][0]["id"], a.id.as_str());
    assert_eq!(d["workspaces"][0]["can_send"]["text"], false);
    assert_eq!(d["workspaces"][0]["accepts_from"]["text"], true);
    // admin overview never shows credential values
    let (_, ov) = t.admin_json("GET", "/admin/api/shared", None).await;
    assert_eq!(ov["credentials"], json!(["ACME_TOKEN"]));
    assert!(!ov.to_string().contains("s3cret"));
    // unassigned items disappear from the snapshot; new skill version bumps
    t.admin_json(
        "PUT",
        &format!("/admin/api/shared/assign/{}", b.id),
        Some(json!({"skills": [], "mcp": [], "credentials": []})),
    )
    .await;
    let (_, snap) = t.call(&b, "GET", "/v1/refresh", None).await;
    assert_eq!(
        (snap["skills"].clone(), snap["mcp"].clone()),
        (json!([]), json!({}))
    );
}

#[tokio::test]
async fn shared_skill_version_and_bad_archives() {
    let t = start().await;
    for expect in [1, 2] {
        let r = t
            .http
            .put(format!("{}/admin/api/shared/skills/s", t.admin))
            .header("X-Orch-Admin", ADMIN)
            .body(skill_tar("", "x"))
            .send()
            .await
            .unwrap();
        assert_eq!(
            r.json::<serde_json::Value>().await.unwrap()["version"],
            expect
        );
    }
    let r = t
        .http
        .put(format!("{}/admin/api/shared/skills/s", t.admin))
        .header("X-Orch-Admin", ADMIN)
        .body("not a tar")
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 422);
    // no SKILL.md
    let r = t
        .http
        .put(format!("{}/admin/api/shared/skills/s", t.admin))
        .header("X-Orch-Admin", ADMIN)
        .body(skill_tar("a/b/", "x"))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 422);
}

#[tokio::test]
async fn shared_workspace_edit_hints_related_and_stored_encrypted() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    t.rules(json!([rule(&a, &b, [true, false, false, false])]))
        .await;
    let v0 = t.admin_json("GET", "/admin/api/shared", None).await.1["version"]
        .as_i64()
        .unwrap();
    let (s, _) = t
        .admin_json(
            "PATCH",
            &format!("/admin/api/workspaces/{}", b.id),
            Some(json!({"tags": ["new"]})),
        )
        .await;
    assert_eq!(s, 200);
    let v1 = t.admin_json("GET", "/admin/api/shared", None).await.1["version"]
        .as_i64()
        .unwrap();
    assert_eq!(v1, v0 + 1);
    // a (related) has exactly one unread hint carrying the newest version
    let h = t.inbox(&a).await;
    assert_eq!(h.len(), 1);
    assert_eq!(h[0]["body"]["version"], v1);
    t.admin_json(
        "PUT",
        "/admin/api/shared/credentials/KEY",
        Some(json!({"value": "PLAIN-CRED-VALUE"})),
    )
    .await;
    let c = t.app.db.lock().unwrap();
    let raw: Vec<u8> = c
        .query_row("SELECT value FROM creds", [], |r| r.get(0))
        .unwrap();
    assert!(!String::from_utf8_lossy(&raw).contains("PLAIN-CRED"));
}

#[tokio::test]
async fn skill_header_on_admin_list_and_snapshot() {
    let t = start().await;
    let b = t.add_ws("Home").await;
    let text = "---\nname: github\ndescription: GitHub work.\nmetadata:\n  version: \"1.2.0\"\n  owner: \"Severin\"\n  status: \"draft\"\n  platforms: \"macos, windows\"\n---\n# GitHub\n";
    for (name, body) in [("github", text), ("plain", "---\nname: plain\n---\n")] {
        let r = t
            .http
            .put(format!("{}/admin/api/shared/skills/{name}", t.admin))
            .header("X-Orch-Admin", ADMIN)
            .body(skill_tar("", body))
            .send()
            .await
            .unwrap();
        assert_eq!(r.status(), 200);
    }
    let (_, list) = t.admin_json("GET", "/admin/api/shared", None).await;
    let gh = &list["skills"][0];
    assert_eq!(gh["name"], "github");
    assert_eq!(gh["version"], 1);
    assert_eq!(gh["shown_version"], "1.2.0");
    assert_eq!(
        gh["header"]["metadata"],
        json!({"version": "1.2.0", "owner": "Severin", "status": "draft", "platforms": "macos, windows"})
    );
    // no metadata version: the relay's own counter is shown
    assert_eq!(list["skills"][1]["shown_version"], "1");
    // a draft can be shared: the admin decides
    let (s, _) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/shared/assign/{}", b.id),
            Some(json!({"skills": ["github"], "mcp": [], "credentials": []})),
        )
        .await;
    assert_eq!(s, 200);
    let (_, snap) = t.call(&b, "GET", "/v1/refresh", None).await;
    let sk = &snap["skills"][0];
    assert_eq!(sk["header"]["metadata"]["platforms"], "macos, windows");
    assert_eq!(sk["shown_version"], "1.2.0");
    assert!(sk["files"]["SKILL.md"].is_string());
}

async fn put_skill(t: &T, name: &str, text: &str) {
    let r = t
        .http
        .put(format!("{}/admin/api/shared/skills/{name}", t.admin))
        .header("X-Orch-Admin", ADMIN)
        .body(skill_tar(&format!("{name}/"), text))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
}

#[tokio::test]
async fn shared_skill_brings_the_skills_it_needs() {
    // skill format step 5 (ORCH-536): sharing a skill also gives the skills in its metadata.requires-skills
    let t = start().await;
    let b = t.add_ws("Home").await;
    put_skill(&t, "github", "---\nname: github\ndescription: d\nmetadata:\n  requires-skills: \"git-basics, gone\"\n---\n").await;
    put_skill(
        &t,
        "git-basics",
        "---\nname: git-basics\ndescription: d\nmetadata:\n  requires-skills: \"shell\"\n---\n",
    )
    .await;
    put_skill(&t, "shell", "---\nname: shell\ndescription: d\n---\n").await;
    let path = format!("/admin/api/shared/assign/{}", b.id);
    let (s, v) = t
        .admin_json(
            "PUT",
            &path,
            Some(json!({"skills": ["github"], "mcp": [], "credentials": []})),
        )
        .await;
    assert_eq!(s, 200);
    let mut added: Vec<String> = serde_json::from_value(v["added"].clone()).unwrap();
    added.sort();
    assert_eq!(added, vec!["git-basics", "shell"]);
    assert_eq!(v["missing"], json!(["gone"]));
    let (_, snap) = t.call(&b, "GET", "/v1/refresh", None).await;
    let names: Vec<&str> = snap["skills"]
        .as_array()
        .unwrap()
        .iter()
        .map(|s| s["name"].as_str().unwrap())
        .collect();
    assert_eq!(names, vec!["git-basics", "github", "shell"]);
    // the admin takes a needed skill away again: it stays away (only a newly given skill brings its needs)
    let (s, v) = t
        .admin_json(
            "PUT",
            &path,
            Some(json!({"skills": ["github", "git-basics"], "mcp": [], "credentials": []})),
        )
        .await;
    assert_eq!(s, 200);
    assert_eq!(v, json!({"added": [], "missing": []}));
    let (_, snap) = t.call(&b, "GET", "/v1/refresh", None).await;
    assert_eq!(snap["skills"].as_array().unwrap().len(), 2);
}

#[tokio::test]
async fn shared_skill_needs_take_the_shortest_path() {
    // a -> [b, x]; x -> c -> d -> y; b -> y; y -> z. y is 2 steps away through b, so z (3 steps) comes along even
    // though the long path through x may be walked first.
    let t = start().await;
    let w = t.add_ws("Home").await;
    for (name, needs) in [
        ("a", "b, x"),
        ("x", "c"),
        ("c", "d"),
        ("d", "y"),
        ("b", "y"),
        ("y", "z"),
        ("z", ""),
    ] {
        let meta = if needs.is_empty() {
            String::new()
        } else {
            format!("metadata:\n  requires-skills: \"{needs}\"\n")
        };
        put_skill(
            &t,
            name,
            &format!("---\nname: {name}\ndescription: d\n{meta}---\n"),
        )
        .await;
    }
    let path = format!("/admin/api/shared/assign/{}", w.id);
    let (s, v) = t
        .admin_json(
            "PUT",
            &path,
            Some(json!({"skills": ["a"], "mcp": [], "credentials": []})),
        )
        .await;
    assert_eq!(s, 200);
    let mut added: Vec<String> = serde_json::from_value(v["added"].clone()).unwrap();
    added.sort();
    assert_eq!(added, vec!["b", "c", "d", "x", "y", "z"]);
}

#[tokio::test]
async fn needed_skills_stop_at_a_loop_and_after_four_levels() {
    let t = start().await;
    let b = t.add_ws("Home").await;
    // a loop: loop-a needs loop-b, loop-b needs loop-a
    put_skill(
        &t,
        "loop-a",
        "---\nname: loop-a\ndescription: d\nmetadata:\n  requires-skills: \"loop-b\"\n---\n",
    )
    .await;
    put_skill(
        &t,
        "loop-b",
        "---\nname: loop-b\ndescription: d\nmetadata:\n  requires-skills: \"loop-a\"\n---\n",
    )
    .await;
    // a chain s0 -> s1 -> ... -> s5: only four levels come along
    for i in 0..6 {
        let need = if i < 5 {
            format!("metadata:\n  requires-skills: \"s{}\"\n", i + 1)
        } else {
            String::new()
        };
        put_skill(
            &t,
            &format!("s{i}"),
            &format!("---\nname: s{i}\ndescription: d\n{need}---\n"),
        )
        .await;
    }
    let path = format!("/admin/api/shared/assign/{}", b.id);
    let (s, v) = t
        .admin_json(
            "PUT",
            &path,
            Some(json!({"skills": ["loop-a", "s0"], "mcp": [], "credentials": []})),
        )
        .await;
    assert_eq!(s, 200);
    let mut added: Vec<String> = serde_json::from_value(v["added"].clone()).unwrap();
    added.sort();
    assert_eq!(added, vec!["loop-b", "s1", "s2", "s3", "s4"]);
    assert_eq!(v["missing"], json!([]));
}

/// ORCH-2903: the transcription service for orch Companion is a shared secret of a reserved name whose value is a
/// service address and key; only the workspaces the admin picks get it, and an unpicked one loses it.
#[tokio::test]
async fn meeting_service_goes_only_to_picked_workspaces() {
    let t = start().await;
    let (a, b) = (t.add_ws("Pilatus").await, t.add_ws("Home").await);
    let key = format!("ort_{}", "A1b2C3d4E5".repeat(4) + "xyz");
    let path = "/admin/api/shared/credentials/orch-transcription";
    // plain text, a bad address or a bad key is refused, and nothing is stored
    for bad in [
        json!({"value": "http://t.example:8104"}),
        json!({"value": {"url": "ftp://t.example", "token": key}}),
        json!({"value": {"url": "http://t.example:8104?x=1", "token": key}}),
        json!({"value": {"url": "http://t.example:8104", "token": "ort_short"}}),
        json!({"value": {"url": "http://t.example:8104"}}),
        json!({"value": {"url": format!("https://t.example/{key}"), "token": key}}),
        json!({"value": {"url": "https://t.example/v1", "token": key}}),
    ] {
        let (s, body) = t.admin_json("PUT", path, Some(bad)).await;
        assert_eq!(s, 422, "{body}");
        assert!(!body.to_string().contains(&key));
    }
    let (_, ov) = t.admin_json("GET", "/admin/api/shared", None).await;
    assert_eq!(ov["credentials"], json!([]));
    assert_eq!(ov["meeting_service"], json!(null));

    let (s, _) = t
        .admin_json(
            "PUT",
            path,
            Some(json!({"value": {"url": " http://t.example:8104/ ", "token": key}})),
        )
        .await;
    assert_eq!(s, 200);
    // the admin sees the address, never the key
    let (_, ov) = t.admin_json("GET", "/admin/api/shared", None).await;
    assert_eq!(
        ov["meeting_service"],
        json!({"url": "http://t.example:8104"})
    );
    assert!(!ov.to_string().contains(&key));
    // nobody picked yet: no workspace gets it
    for w in [&a, &b] {
        let (_, snap) = t.call(w, "GET", "/v1/refresh", None).await;
        assert_eq!(snap["credentials"], json!({}));
    }
    // pick Home
    let (s, _) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/shared/assign/{}", b.id),
            Some(json!({"credentials": ["orch-transcription"]})),
        )
        .await;
    assert_eq!(s, 200);
    let hint = t.inbox(&b).await;
    assert_eq!(hint.last().unwrap()["type"], "refresh-hint");
    let (_, snap) = t.call(&b, "GET", "/v1/refresh", None).await;
    assert_eq!(
        snap["credentials"]["orch-transcription"],
        json!({"url": "http://t.example:8104", "token": key})
    );
    let (_, snap) = t.call(&a, "GET", "/v1/refresh", None).await;
    assert_eq!(snap["credentials"], json!({}));
    // a new key reaches the picked workspace by itself (a hint, then the new value)
    let key2 = format!("ort_{}", "Z9y8X7w6V5".repeat(4) + "abc");
    let before = hint.last().unwrap()["body"]["version"].as_i64().unwrap();
    t.admin_json(
        "PUT",
        path,
        Some(json!({"value": {"url": "https://t.example", "token": key2}})),
    )
    .await;
    let hint = t.inbox(&b).await;
    assert!(hint.last().unwrap()["body"]["version"].as_i64().unwrap() > before);
    let (_, snap) = t.call(&b, "GET", "/v1/refresh", None).await;
    assert_eq!(
        snap["credentials"]["orch-transcription"]["token"],
        key2.as_str()
    );
    // unpick: gone on the next refresh
    t.admin_json(
        "PUT",
        &format!("/admin/api/shared/assign/{}", b.id),
        Some(json!({"credentials": []})),
    )
    .await;
    let (_, snap) = t.call(&b, "GET", "/v1/refresh", None).await;
    assert_eq!(snap["credentials"], json!({}));
    // another secret name still takes plain text only
    let (s, _) = t
        .admin_json(
            "PUT",
            "/admin/api/shared/credentials/OTHER",
            Some(json!({"value": {"url": "x"}})),
        )
        .await;
    assert_eq!(s, 422);
}
