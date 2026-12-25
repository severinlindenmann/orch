//! ORCH-5028: a change that could not be saved is answered as an error and leaves everything as it was; what a crash
//! or a failed write leaves behind is cleaned up; a broken admin token file stops the start with a sentence.
mod common;
use common::*;
use orch_publish::{apps, db, sweep, Config};
use std::io::Write;
use std::path::Path;
use std::sync::{Arc, Mutex};

const STATIC_TOML: &str = "name = \"site\"\nstack = \"static\"\nabout = \"x\"\n";

fn blob(n: usize, fill: u8) -> Vec<u8> {
    let mut b = b"OPF1".to_vec();
    b.resize(n, fill);
    b
}

fn sql(t: &T, s: &str) {
    t.st.db.lock().unwrap().execute_batch(s).unwrap();
}

/// Every `what` (for example `DELETE ON files`) fails from now on, as on a full disk.
fn break_step(t: &T, what: &str) {
    sql(
        t,
        &format!("CREATE TRIGGER broken BEFORE {what} BEGIN SELECT RAISE(ABORT,'disk full'); END;"),
    );
}

/// `what` itself works, but the save at the end of its transaction fails.
fn break_commit(t: &T, what: &str) {
    sql(
        t,
        &format!(
            "PRAGMA foreign_keys=ON; CREATE TABLE t_p(id INTEGER PRIMARY KEY);
             CREATE TABLE t_c(x INTEGER REFERENCES t_p(id) DEFERRABLE INITIALLY DEFERRED);
             CREATE TRIGGER broken AFTER {what} BEGIN INSERT INTO t_c VALUES(1); END;"
        ),
    );
}

fn mend(t: &T) {
    sql(t, "DROP TRIGGER broken;");
}

fn names(dir: &Path) -> Vec<String> {
    let mut v: Vec<String> = std::fs::read_dir(dir)
        .unwrap()
        .map(|e| e.unwrap().file_name().into_string().unwrap())
        .collect();
    v.sort();
    v
}

fn make_old(p: &Path) {
    let t = std::time::SystemTime::now() - std::time::Duration::from_secs(25 * 3600);
    let f = std::fs::File::options().write(true).open(p).unwrap();
    f.set_modified(t).unwrap();
}

async fn upload(t: &T, ws: &(String, String), b: Vec<u8>) -> String {
    let r = t.api(ws, "POST", "/v1/files?days=7", b).await;
    assert_eq!(r.status, 201, "{}", r.text());
    r.json()["id"].as_str().unwrap().to_string()
}

async fn served(t: &T, id: &str) -> Vec<u8> {
    let r = call(&t.public, "GET", &format!("/f/{id}/blob"), &[], vec![]).await;
    assert_eq!(r.status, 200, "{}", r.text());
    r.body
}

async fn deploy(t: &T, ws: &(String, String), name: &str, files: &[(&str, &str)]) {
    let r = t
        .api(ws, "PUT", &format!("/v1/apps/{name}"), bundle(files))
        .await;
    assert_eq!(r.status, 200, "{}", r.text());
}

#[tokio::test]
async fn a_file_delete_that_is_not_saved_answers_an_error_and_keeps_the_file() {
    for commit in [false, true] {
        let t = setup();
        let ws = t.workspace("A", all_rights()).await;
        let id = upload(&t, &ws, blob(64, 1)).await;
        if commit {
            break_commit(&t, "DELETE ON files");
        } else {
            break_step(&t, "DELETE ON files");
        }
        let uri = format!("/v1/files/{id}");
        for r in [
            t.api(&ws, "DELETE", &uri, vec![]).await,
            t.adm("DELETE", &format!("/admin/api/files/{id}"), json_null())
                .await,
        ] {
            assert_eq!(r.status, 500, "{}", r.text());
            assert!(r.text().contains("still there"), "{}", r.text());
        }
        assert_eq!(served(&t, &id).await, blob(64, 1));
        mend(&t);
        assert_eq!(t.api(&ws, "DELETE", &uri, vec![]).await.status, 204);
        assert!(names(&t.dir.path().join("files")).is_empty());
    }
}

fn json_null() -> serde_json::Value {
    serde_json::Value::Null
}

#[tokio::test]
async fn an_app_delete_that_is_not_saved_answers_an_error_and_keeps_the_app() {
    for commit in [false, true] {
        let t = setup();
        let ws = t.workspace("A", all_rights()).await;
        let toml = format!("{STATIC_TOML}public = true\n");
        deploy(
            &t,
            &ws,
            "site",
            &[("app.toml", &toml), ("index.html", "hi")],
        )
        .await;
        let env = t.dir.path().join("app-env/site.json");
        std::fs::create_dir_all(env.parent().unwrap()).unwrap();
        std::fs::write(&env, "x").unwrap();
        if commit {
            break_commit(&t, "DELETE ON apps");
        } else {
            break_step(&t, "DELETE ON apps");
        }
        let r = t.api(&ws, "DELETE", "/v1/apps/site", vec![]).await;
        assert_eq!(r.status, 500, "{}", r.text());
        assert!(r.text().contains("still there"), "{}", r.text());
        let r = call(&t.public, "GET", "/a/site/", &[], vec![]).await;
        assert_eq!((r.status.as_u16(), r.text().contains("hi")), (200, true));
        assert!(env.exists());
        mend(&t);
        let r = t.api(&ws, "DELETE", "/v1/apps/site", vec![]).await;
        assert_eq!(r.status, 204, "{}", r.text());
        assert!(names(&t.dir.path().join("apps")).is_empty());
        assert!(names(&t.dir.path().join("app-env")).is_empty());
    }
}

#[tokio::test]
async fn restart_and_stop_report_what_was_saved() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    let toml = py_toml("pyapp", "public = true");
    deploy(
        &t,
        &ws,
        "pyapp",
        &[("app.toml", &toml), ("main.py", PY_APP)],
    )
    .await;
    let row = |t: &T| {
        let a = db::get_app(&t.st.db.lock().unwrap(), "pyapp").unwrap();
        a.unwrap().status
    };
    // a stop that is not saved leaves the app running
    break_step(&t, "UPDATE ON apps");
    let r = t.api(&ws, "POST", "/v1/apps/pyapp/stop", vec![]).await;
    assert_eq!(r.status, 500, "{}", r.text());
    assert!(r.text().contains("still runs"), "{}", r.text());
    // and so does a restart
    let r = t.api(&ws, "POST", "/v1/apps/pyapp/restart", vec![]).await;
    assert_eq!(r.status, 500, "{}", r.text());
    assert_eq!(row(&t), "running");
    let r = call(&t.public, "GET", "/a/pyapp/", &[], vec![]).await;
    assert_eq!(r.status, 200, "{}", r.text());
    mend(&t);
    // a restart of a stopped app that is not saved: still stopped, nothing runs
    let r = t.api(&ws, "POST", "/v1/apps/pyapp/stop", vec![]).await;
    assert_eq!(r.status, 200, "{}", r.text());
    break_step(&t, "UPDATE ON apps");
    let r = t.api(&ws, "POST", "/v1/apps/pyapp/restart", vec![]).await;
    assert_eq!(r.status, 500, "{}", r.text());
    assert_eq!(row(&t), "stopped");
    assert!(!t.st.runner.is_alive("pyapp"));
    mend(&t);
    let r = t.api(&ws, "POST", "/v1/apps/pyapp/restart", vec![]).await;
    assert_eq!(r.json()["status"], "running", "{}", r.text());
    assert_eq!(row(&t), "running");
    t.api(&ws, "DELETE", "/v1/apps/pyapp", vec![]).await;
}

#[tokio::test]
async fn a_failed_upload_leaves_nothing() {
    for commit in [false, true] {
        let t = setup();
        let ws = t.workspace("A", all_rights()).await;
        if commit {
            break_commit(&t, "INSERT ON files");
        } else {
            break_step(&t, "INSERT ON files");
        }
        let r = t.api(&ws, "POST", "/v1/files?days=7", blob(64, 1)).await;
        assert_eq!(r.status, 500, "{}", r.text());
        assert!(names(&t.dir.path().join("files")).is_empty());
    }
}

#[tokio::test]
async fn a_replace_happens_as_a_whole_or_not_at_all() {
    // (the size, the end of the transaction)
    for commit in [false, true] {
        let t = setup();
        let ws = t.workspace("A", all_rights()).await;
        let id = upload(&t, &ws, blob(64, 1)).await;
        if commit {
            break_commit(&t, "UPDATE ON files");
        } else {
            break_step(&t, "UPDATE ON files");
        }
        let uri = format!("/v1/files/{id}");
        let r = t.api(&ws, "PUT", &uri, blob(99, 2)).await;
        assert_eq!(r.status, 500, "{}", r.text());
        assert_eq!(served(&t, &id).await, blob(64, 1));
        assert_eq!(
            names(&t.dir.path().join("files")),
            std::slice::from_ref(&id)
        );
        mend(&t);
        assert_eq!(t.api(&ws, "PUT", &uri, blob(99, 2)).await.status, 200);
        assert_eq!(served(&t, &id).await, blob(99, 2));
        assert_eq!(names(&t.dir.path().join("files")), [id]);
    }
}

#[tokio::test]
async fn a_failed_replace_of_a_file_in_s3_leaves_no_local_blob() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    let id = upload(&t, &ws, blob(64, 1)).await;
    let p = t.dir.path().join("files").join(&id);
    std::fs::remove_file(&p).unwrap(); // as after the move to S3
    break_commit(&t, "UPDATE ON files");
    let r = t
        .api(&ws, "PUT", &format!("/v1/files/{id}"), blob(99, 2))
        .await;
    assert_eq!(r.status, 500, "{}", r.text());
    assert!(names(&t.dir.path().join("files")).is_empty());
}

#[tokio::test]
async fn the_sweep_removes_old_files_without_a_row_only() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    let id = upload(&t, &ws, blob(64, 1)).await;
    let dir = t.dir.path().join("files");
    make_old(&dir.join(&id));
    for n in ["f_lost", "f_lost.abc.tmp", "f_new.abc.tmp", "readme"] {
        std::fs::write(dir.join(n), "x").unwrap();
    }
    for n in ["f_lost", "f_lost.abc.tmp", "readme"] {
        make_old(&dir.join(n));
    }
    // the rows cannot be read: nothing is taken for a leftover
    sql(&t, "ALTER TABLE files RENAME TO files_away;");
    sweep::sweep(&t.st).await;
    assert_eq!(names(&dir).len(), 5);
    sql(&t, "ALTER TABLE files_away RENAME TO files;");
    sweep::sweep(&t.st).await;
    let mut want = vec![id, "f_new.abc.tmp".into(), "readme".into()];
    want.sort();
    assert_eq!(names(&dir), want);
}

#[tokio::test]
async fn an_app_delete_cut_off_is_finished_or_taken_back() {
    let t = setup();
    let ws = t.workspace("A", all_rights()).await;
    let toml = format!("{STATIC_TOML}public = true\n");
    deploy(
        &t,
        &ws,
        "site",
        &[("app.toml", &toml), ("index.html", "hi")],
    )
    .await;
    let apps_dir = t.dir.path().join("apps");
    // stopped before the row was gone: the folder comes back; stopped after it: the folder goes
    std::fs::rename(apps_dir.join("site"), apps_dir.join(".gone-site-abcd1234")).unwrap();
    std::fs::create_dir_all(apps_dir.join(".gone-old-app-abcd1234/data")).unwrap();
    apps::finish_deletes(&t.st).await;
    assert_eq!(names(&apps_dir), ["site"]);
    let r = call(&t.public, "GET", "/a/site/", &[], vec![]).await;
    assert!(r.text().contains("hi"), "{}", r.text());
}

/// Log lines of the calling thread while the returned guard lives.
#[derive(Clone, Default)]
struct Log(Arc<Mutex<Vec<u8>>>);

impl Write for Log {
    fn write(&mut self, b: &[u8]) -> std::io::Result<usize> {
        self.0.lock().unwrap().extend_from_slice(b);
        Ok(b.len())
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

impl Log {
    fn text(&self) -> String {
        String::from_utf8_lossy(&self.0.lock().unwrap()).into_owned()
    }
    fn start(&self) -> tracing::subscriber::DefaultGuard {
        let l = self.clone();
        tracing::subscriber::set_default(
            tracing_subscriber::fmt()
                .with_ansi(false)
                .with_writer(move || l.clone())
                .finish(),
        )
    }
}

#[tokio::test]
async fn background_reads_that_fail_are_logged() {
    let t = setup();
    sql(&t, "DROP TABLE files; DROP TABLE apps;");
    let log = Log::default();
    let _g = log.start();
    sweep::sweep(&t.st).await;
    apps::resume_all(&t.st).await;
    let l = log.text();
    for what in ["expired files", "expired apps", "the apps to start again"] {
        assert!(l.contains(&format!("{what} cannot be read")), "{what}: {l}");
    }
}

/// One test for everything that reads the process's environment (tests of one file run side by side).
#[test]
fn settings_and_the_admin_token_are_read_honestly() {
    let d = tempfile::tempdir().unwrap();
    let file = d.path().join("token");
    let own = d.path().join("data/admin-token");
    std::env::set_var("ORCH_PUBLISH_DATA_DIR", d.path().join("data"));
    std::env::set_var("ORCH_PUBLISH_ADMIN_TOKEN_FILE", &file);
    let log = Log::default();
    let _g = log.start();

    // no file yet: a token of its own, whole and private, the same on the next start
    let c = Config::from_env();
    c.validate().unwrap();
    assert!(c.admin_token.len() > 30);
    assert_eq!(std::fs::read_to_string(&own).unwrap(), c.admin_token);
    assert_eq!(names(own.parent().unwrap()), ["admin-token"]);
    assert_eq!(Config::from_env().admin_token, c.admin_token);
    assert!(log.text().contains("does not exist"), "{}", log.text());

    let refused = |what: &str| {
        let e = Config::from_env().validate().unwrap_err();
        assert!(e.contains("admin token file") && e.contains(what), "{e}");
    };
    // the named file is empty, or there but not readable (a folder): never another token
    std::fs::write(&file, " \n").unwrap();
    refused("is empty");
    std::fs::remove_file(&file).unwrap();
    std::fs::create_dir(&file).unwrap();
    refused("cannot be read");
    std::fs::remove_dir(&file).unwrap();
    // the own file is empty
    std::fs::write(&own, "").unwrap();
    refused("is empty");
    std::fs::write(&file, "tok\n").unwrap();
    assert_eq!(Config::from_env().admin_token, "tok");

    // a number that does not parse: the default, said in the log without the value
    std::env::set_var("ORCH_PUBLISH_WORKSPACE_MAX_MB", "10GB");
    std::env::set_var("ORCH_PUBLISH_APP_PORTS", "9100");
    std::env::set_var("ORCH_PUBLISH_MAX_DAYS", " 30 ");
    std::env::set_var("ORCH_PUBLISH_MAX_FILE_MB", "");
    let c = Config::from_env();
    assert_eq!(
        (c.workspace_max_mb, c.port_lo, c.max_days),
        (5120, 9100, 30)
    );
    let l = log.text();
    assert!(
        l.contains("ORCH_PUBLISH_WORKSPACE_MAX_MB is not a valid number"),
        "{l}"
    );
    assert!(
        l.contains("ORCH_PUBLISH_APP_PORTS is not a port range"),
        "{l}"
    );
    assert!(!l.contains("10GB") && !l.contains("MAX_FILE_MB"), "{l}");
}
