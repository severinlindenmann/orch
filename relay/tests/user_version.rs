//! ORCH-5032: the database carries the number of its layout; a newer one stops the start before anything changes.
use rusqlite::Connection;

use orch_relay::push::NoPush;
use orch_relay::state::{App, Config};
use orch_relay::store::SCHEMA;
use std::sync::Arc;

fn start(dir: &std::path::Path) -> Result<(), String> {
    let cfg = Config {
        public_listen: String::new(),
        admin_listen: String::new(),
        data_dir: dir.to_path_buf(),
        master_key_file: dir.join("master.key"),
        admin_token: "0123456789abcdef0123456789abcdef".into(),
        public_url: "https://relay.test".into(),
        install_ref: "develop".into(),
        apns: None,
        update_note: dir.join("update-note.json"),
    };
    App::new(cfg, [7u8; 32], Arc::new(NoPush)).map(drop)
}

fn number(db: &std::path::Path) -> i64 {
    Connection::open(db)
        .unwrap()
        .query_row("PRAGMA user_version", [], |r| r.get(0))
        .unwrap()
}

/// Every table column and index of a fresh database, one line each.
fn layout(db: &std::path::Path) -> String {
    let c = Connection::open(db).unwrap();
    let mut st = c
        .prepare(
            "SELECT m.name || '.' || p.name FROM sqlite_master m, pragma_table_info(m.name) p
               WHERE m.type='table' AND m.name NOT LIKE 'sqlite_%'
             UNION ALL SELECT 'index ' || name FROM sqlite_master WHERE type='index' AND sql IS NOT NULL
             ORDER BY 1",
        )
        .unwrap();
    let rows = st.query_map([], |r| r.get::<_, String>(0)).unwrap();
    rows.map(|r| r.unwrap() + "\n").collect()
}

#[test]
fn a_new_and_an_unnumbered_database_get_the_number() {
    let dir = tempfile::tempdir().unwrap();
    let db = dir.path().join("relay.db");
    start(dir.path()).unwrap();
    assert_eq!(number(&db), SCHEMA);
    // today's files read 0
    Connection::open(&db)
        .unwrap()
        .execute_batch("PRAGMA user_version=0")
        .unwrap();
    start(dir.path()).unwrap();
    assert_eq!(number(&db), SCHEMA);
}

#[test]
fn a_newer_database_stops_the_start_and_stays_as_it_is() {
    let dir = tempfile::tempdir().unwrap();
    let db = dir.path().join("relay.db");
    Connection::open(&db)
        .unwrap()
        .execute_batch(&format!("PRAGMA user_version={}", SCHEMA + 1))
        .unwrap();
    let e = start(dir.path()).unwrap_err();
    assert_eq!(
        e,
        format!(
            "This database was written by a newer orch-relay (schema {}, this program knows {SCHEMA}): \
             install the newer version or restore the backup from before the update.",
            SCHEMA + 1
        )
    );
    assert_eq!(number(&db), SCHEMA + 1);
    assert_eq!(layout(&db), "", "nothing was added to it");
}

#[test]
fn a_changed_layout_comes_with_a_new_number() {
    let dir = tempfile::tempdir().unwrap();
    start(dir.path()).unwrap();
    assert_eq!(
        layout(&dir.path().join("relay.db")),
        include_str!("../schema.txt"),
        "the database layout changed: raise SCHEMA in src/store.rs (once per release) and update schema.txt"
    );
}
