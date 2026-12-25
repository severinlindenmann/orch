use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use rusqlite::{params, Connection, OptionalExtension, Row};
use serde::{Deserialize, Serialize};

#[derive(Serialize, Deserialize, Clone, Debug, Default, PartialEq)]
pub struct Rights {
    #[serde(default)]
    pub files: bool,
    #[serde(default)]
    pub apps: bool,
    #[serde(default)]
    pub permanent: bool,
    #[serde(default)]
    pub public: bool,
    /// plain, unencrypted download links (`rawfiles`, ORCH-5069); off unless the admin turned it on
    #[serde(default)]
    pub raw: bool,
}

#[derive(Clone, Debug)]
pub struct Workspace {
    pub id: String,
    pub name: String,
    pub description: String,
    pub tags: Vec<String>,
    pub rights: Rights,
    pub token_hash: String,
    /// Who wrote the live description / tags: "admin" or "workspace" (owner-approved).
    pub description_by: String,
    pub tags_by: String,
    /// The change the workspace proposed for itself, waiting for the owner.
    pub pending: Option<Pending>,
    /// Workspace look (contracts/look.md): `None` = letter / Automatic colour; `look_by` = admin | workspace | None.
    pub icon: Option<String>,
    pub color: Option<String>,
    pub look_by: Option<String>,
    /// Shared file pages show the workspace name and icon (default on).
    pub show_on_shared_pages: bool,
    /// Chat previews of its file links (default on); off = every link shows the private card.
    pub link_previews: bool,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Pending {
    pub description: Option<String>,
    pub tags: Option<Vec<String>>,
    pub at: String,
    pub rev: String,
}

impl Pending {
    pub fn json(p: &Option<Pending>) -> serde_json::Value {
        match p {
            Some(p) => {
                serde_json::json!({"description": p.description, "tags": p.tags, "at": p.at, "rev": p.rev})
            }
            None => serde_json::Value::Null,
        }
    }
}

#[derive(Clone, Debug)]
pub struct FileRow {
    pub id: String,
    pub workspace: String,
    pub size: i64,
    pub created_at: String,
    pub expires_at: Option<String>,
    /// Set for a plain download link (`rawfiles`): the file's name. None = an encrypted file.
    pub raw_name: Option<String>,
}

#[derive(Clone, Debug)]
pub struct AppRow {
    pub name: String,
    pub workspace: String,
    pub about: String,
    pub stack: String,
    pub store: String,
    /// no auth (open to everyone who can reach it); the older name of `!auth`
    pub public: bool,
    /// "public" | "private" (private network only)
    pub reach: String,
    pub health: String,
    pub status: String, // running | stopped
    pub port: u16,
    pub code_dir: String,
    pub view_token_hash: Option<String>,
    pub expires_at: Option<String>,
    pub updated_at: String,
    /// random per app; mixed into the open private-network address, new on create and on a reach/auth change
    pub cap_nonce: String,
}

/// The version of the database layout this program knows (`PRAGMA user_version`, ORCH-5032). Raise it by one in
/// every release that adds a table, column or index, and add the new lines to `schema.txt`.
pub const SCHEMA: i64 = 1;

/// Stops before anything is changed when a newer program wrote the file (AGENTS R8.2): this one does not know
/// what the newer layout means. A file from before the number existed reads 0.
pub fn check_schema(c: &Connection) -> Result<(), String> {
    let found: i64 = c
        .query_row("PRAGMA user_version", [], |r| r.get(0))
        .map_err(start_error)?;
    if found > SCHEMA {
        return Err(format!(
            "This database was written by a newer orch-publish (schema {found}, this program knows {SCHEMA}): \
             install the newer version or restore the backup from before the update."
        ));
    }
    Ok(())
}

/// Writes the number, as the last step of a start that worked: the server updater puts the old program back when
/// the new one does not come up, and that one must still open the file.
pub fn write_schema(c: &Connection) -> rusqlite::Result<()> {
    c.pragma_update(None, "user_version", SCHEMA)
}

/// Adds a column an older database does not have yet (`col` = its name and type, as in `ALTER TABLE`). `true` when
/// it was added, `false` when it was already there. Every other outcome is an error that names the column
/// (ORCH-5032): a start that swallowed it left the server running without the column, and queries failed later
/// with "no such column".
pub fn add_column(c: &Connection, table: &str, col: &str) -> rusqlite::Result<bool> {
    let name = col.split_whitespace().next().unwrap_or(col);
    let named = |e: rusqlite::Error| match e {
        rusqlite::Error::SqliteFailure(code, why) => rusqlite::Error::SqliteFailure(
            code,
            Some(format!(
                "adding the column {table}.{name}: {}",
                why.unwrap_or_else(|| code.to_string())
            )),
        ),
        e => e,
    };
    let has: bool = c
        .query_row(
            "SELECT COUNT(*) FROM pragma_table_info(?1) WHERE name=?2",
            [table, name],
            |r| r.get::<_, i64>(0).map(|n| n > 0),
        )
        .map_err(named)?;
    if has {
        return Ok(false);
    }
    c.execute(&format!("ALTER TABLE {table} ADD COLUMN {col}"), [])
        .map_err(named)?;
    Ok(true)
}

/// What the start prints when the database could not be opened or brought to this version: one sentence with
/// what to do (AGENTS R8.4).
pub fn start_error(e: impl std::fmt::Display) -> String {
    format!(
        "The database could not be prepared for this version ({e}): check that the data folder can be written \
         and has free space, then start again."
    )
}

/// A read in a background job: an error is logged and gives None, so the job skips this round instead of taking
/// the error for "nothing there" (ORCH-5028).
pub fn read_or_log<T>(what: &str, r: rusqlite::Result<T>) -> Option<T> {
    r.map_err(|e| tracing::error!("{what} cannot be read, tried again on the next run: {e}"))
        .ok()
}

pub fn open(path: &std::path::Path) -> rusqlite::Result<Connection> {
    let c = Connection::open(path)?;
    c.execute_batch(
        "PRAGMA journal_mode=WAL;
         CREATE TABLE IF NOT EXISTS workspaces(
            id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
            tags TEXT NOT NULL DEFAULT '[]', rights TEXT NOT NULL, token_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            description_by TEXT NOT NULL DEFAULT 'workspace', tags_by TEXT NOT NULL DEFAULT 'workspace',
            pending_description TEXT, pending_tags TEXT, pending_at TEXT, pending_rev TEXT);
         CREATE TABLE IF NOT EXISTS files(
            id TEXT PRIMARY KEY, workspace TEXT NOT NULL, size INTEGER NOT NULL,
            created_at TEXT NOT NULL, expires_at TEXT);
         CREATE TABLE IF NOT EXISTS previews(
            file TEXT PRIMARY KEY, kind TEXT NOT NULL, text TEXT, image BLOB, rev TEXT NOT NULL);
         CREATE TABLE IF NOT EXISTS apps(
            name TEXT PRIMARY KEY, workspace TEXT NOT NULL, about TEXT NOT NULL DEFAULT '',
            stack TEXT NOT NULL, store TEXT NOT NULL, public INTEGER NOT NULL,
            health TEXT NOT NULL DEFAULT '', status TEXT NOT NULL, port INTEGER NOT NULL DEFAULT 0,
            code_dir TEXT NOT NULL, view_token_hash TEXT, expires_at TEXT,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
         CREATE TABLE IF NOT EXISTS app_domains(
            app TEXT PRIMARY KEY, host TEXT NOT NULL, workspace TEXT NOT NULL,
            added_at TEXT NOT NULL, verified_at TEXT, checked_at TEXT, problem TEXT,
            proof_checked_at TEXT, proof_misses INTEGER NOT NULL DEFAULT 0);
         CREATE INDEX IF NOT EXISTS app_domains_host ON app_domains(host);
         CREATE TABLE IF NOT EXISTS s3_objects(
            key TEXT PRIMARY KEY, kind TEXT NOT NULL, owner TEXT NOT NULL, version TEXT NOT NULL,
            path TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL, moved_at TEXT NOT NULL,
            UNIQUE(kind, owner, version, path));
         CREATE TABLE IF NOT EXISTS s3_deletes(
            key TEXT PRIMARY KEY, since TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 0);
         CREATE TABLE IF NOT EXISTS app_ops(
            app TEXT PRIMARY KEY, memory_mb INTEGER, cpu_milli INTEGER,
            awake INTEGER NOT NULL DEFAULT 0, backup INTEGER NOT NULL DEFAULT 0,
            backup_since TEXT, backup_tried TEXT, backup_error TEXT);
         CREATE TABLE IF NOT EXISTS app_backups(
            id TEXT PRIMARY KEY, app TEXT NOT NULL, workspace TEXT NOT NULL, created_at TEXT NOT NULL,
            size INTEGER NOT NULL, local INTEGER NOT NULL, s3 INTEGER NOT NULL, note TEXT NOT NULL DEFAULT '');
         CREATE TABLE IF NOT EXISTS s3_meta(k TEXT PRIMARY KEY, v TEXT NOT NULL);",
    )?;
    // Older databases: add the profile columns. Existing rows count as written by the workspace.
    for col in [
        "description_by TEXT NOT NULL DEFAULT 'workspace'",
        "tags_by TEXT NOT NULL DEFAULT 'workspace'",
        "pending_description TEXT",
        "pending_tags TEXT",
        "pending_at TEXT",
        "pending_rev TEXT",
        "icon TEXT",
        "color TEXT",
        "look_by TEXT",
        "show_on_shared_pages INTEGER NOT NULL DEFAULT 1",
        "link_previews INTEGER NOT NULL DEFAULT 1",
    ] {
        add_column(&c, "workspaces", col)?;
    }
    // Older databases: files get their stored blob bytes (ORCH-4008; the claimed size is the best guess for
    // old rows). One transaction: the column never exists without its values.
    {
        let tx = c.unchecked_transaction()?;
        if add_column(&tx, "files", "stored INTEGER NOT NULL DEFAULT 0")? {
            tx.execute("UPDATE files SET stored=size", [])?;
        }
        tx.commit()?;
    }
    // Older databases: every file so far is an encrypted one (no plain name; ORCH-5069).
    add_column(&c, "files", "raw_name TEXT")?;
    // Older databases: own domains get the proof re-check (ORCH-3687). Old verified rows have no proof_checked_at,
    // so the next sweep looks their proof up.
    for col in [
        "proof_checked_at TEXT",
        "proof_misses INTEGER NOT NULL DEFAULT 0",
    ] {
        add_column(&c, "app_domains", col)?;
    }
    // Older databases: apps get a reach (existing rows stay public).
    add_column(&c, "apps", "reach TEXT NOT NULL DEFAULT 'public'")?;
    // Open-cap nonce: older rows get their own random value (never empty, never shared).
    add_column(&c, "apps", "cap_nonce TEXT NOT NULL DEFAULT ''")?;
    c.execute(
        "UPDATE apps SET cap_nonce=lower(hex(randomblob(16))) WHERE cap_nonce=''",
        [],
    )?;
    Ok(c)
}

fn ws_from(r: &Row) -> rusqlite::Result<Workspace> {
    let tags: String = r.get(3)?;
    let rights: String = r.get(4)?;
    Ok(Workspace {
        id: r.get(0)?,
        name: r.get(1)?,
        description: r.get(2)?,
        tags: serde_json::from_str(&tags).unwrap_or_default(),
        rights: serde_json::from_str(&rights).unwrap_or_default(),
        token_hash: r.get(5)?,
        description_by: r.get(6)?,
        tags_by: r.get(7)?,
        pending: match r.get::<_, Option<String>>(10)? {
            Some(at) => Some(Pending {
                description: r.get(8)?,
                tags: r
                    .get::<_, Option<String>>(9)?
                    .map(|t| serde_json::from_str(&t).unwrap_or_default()),
                at,
                rev: r.get::<_, Option<String>>(11)?.unwrap_or_default(),
            }),
            None => None,
        },
        icon: r.get(12)?,
        color: r.get(13)?,
        look_by: r.get(14)?,
        show_on_shared_pages: r.get::<_, i64>(15)? != 0,
        link_previews: r.get::<_, i64>(16)? != 0,
    })
}
const WS_COLS: &str = "id,name,description,tags,rights,token_hash,description_by,tags_by,pending_description,pending_tags,pending_at,pending_rev,icon,color,look_by,show_on_shared_pages,link_previews";

pub fn get_workspace(c: &Connection, id: &str) -> rusqlite::Result<Option<Workspace>> {
    c.query_row(
        &format!("SELECT {WS_COLS} FROM workspaces WHERE id=?1"),
        [id],
        ws_from,
    )
    .optional()
}

pub fn insert_workspace(c: &Connection, w: &Workspace, now: &str) -> rusqlite::Result<()> {
    c.execute(
        "INSERT INTO workspaces(id,name,description,tags,rights,token_hash,created_at,description_by,tags_by,icon,color,look_by) VALUES(?1,?2,?3,?4,?5,?6,?7,'admin','admin',?8,?9,?10)",
        params![
            w.id,
            w.name,
            w.description,
            serde_json::to_string(&w.tags).unwrap(),
            serde_json::to_string(&w.rights).unwrap(),
            w.token_hash,
            now,
            w.icon,
            w.color,
            w.look_by
        ],
    )?;
    Ok(())
}

/// Rotating the token also drops a pending proposal.
pub fn clear_pending(c: &Connection, id: &str) -> rusqlite::Result<()> {
    c.execute(
        "UPDATE workspaces SET pending_description=NULL,pending_tags=NULL,pending_at=NULL,pending_rev=NULL WHERE id=?1",
        [id],
    )?;
    Ok(())
}

pub fn update_workspace(c: &Connection, w: &Workspace) -> rusqlite::Result<()> {
    c.execute(
        "UPDATE workspaces SET name=?2,description=?3,tags=?4,rights=?5,token_hash=?6,description_by=?7,tags_by=?8 WHERE id=?1",
        params![
            w.id,
            w.name,
            w.description,
            serde_json::to_string(&w.tags).unwrap(),
            serde_json::to_string(&w.rights).unwrap(),
            w.token_hash,
            w.description_by,
            w.tags_by
        ],
    )?;
    Ok(())
}

/// Store a proposed description/tags (replacing an earlier proposal), only while the token is still the one
/// that authenticated. Returns rows changed. Nothing live changes until the owner approves.
pub fn set_pending(
    c: &Connection,
    id: &str,
    token_hash: &str,
    description: Option<&str>,
    tags: Option<&[String]>,
    at: &str,
    rev: &str,
) -> rusqlite::Result<usize> {
    c.execute(
        "UPDATE workspaces SET pending_description=?3,pending_tags=?4,pending_at=?5,pending_rev=?6 WHERE id=?1 AND token_hash=?2",
        params![
            id,
            token_hash,
            description,
            tags.map(|t| serde_json::to_string(t).unwrap()),
            at,
            rev
        ],
    )
}

/// Pending becomes live (marked "workspace"). Returns rows changed (0 = nothing pending).
pub fn approve_pending(c: &Connection, id: &str, rev: &str) -> rusqlite::Result<usize> {
    c.execute(
        "UPDATE workspaces SET
           description_by=CASE WHEN pending_description IS NULL THEN description_by ELSE 'workspace' END,
           tags_by=CASE WHEN pending_tags IS NULL THEN tags_by ELSE 'workspace' END,
           description=COALESCE(pending_description,description), tags=COALESCE(pending_tags,tags),
           pending_description=NULL, pending_tags=NULL, pending_at=NULL, pending_rev=NULL
         WHERE id=?1 AND pending_rev=?2",
        [id, rev],
    )
}

pub fn reject_pending(c: &Connection, id: &str, rev: &str) -> rusqlite::Result<usize> {
    c.execute(
        "UPDATE workspaces SET pending_description=NULL,pending_tags=NULL,pending_at=NULL,pending_rev=NULL WHERE id=?1 AND pending_rev=?2",
        [id, rev],
    )
}

pub fn delete_workspace(c: &Connection, id: &str) -> rusqlite::Result<()> {
    c.execute("DELETE FROM workspaces WHERE id=?1", [id])?;
    Ok(())
}

/// (workspace, file count, app count) rows plus the next cursor
pub type WsRows = (Vec<(Workspace, i64, i64)>, Option<String>);

pub fn list_workspaces(
    c: &Connection,
    limit: usize,
    after: Option<i64>,
) -> rusqlite::Result<WsRows> {
    let mut st = c.prepare(&format!(
        "SELECT {WS_COLS},rowid,
           (SELECT COUNT(*) FROM files f WHERE f.workspace=workspaces.id),
           (SELECT COUNT(*) FROM apps a WHERE a.workspace=workspaces.id)
         FROM workspaces WHERE rowid<?1 ORDER BY rowid DESC LIMIT ?2"
    ))?;
    let rows = st
        .query_map(params![after.unwrap_or(i64::MAX), limit + 1], |r| {
            Ok((
                ws_from(r)?,
                r.get::<_, i64>(17)?,
                r.get::<_, i64>(18)?,
                r.get::<_, i64>(19)?,
            ))
        })?
        .collect::<Result<Vec<_>, _>>()?;
    Ok(page(rows, limit, |t| t.1).map_items(|t| (t.0, t.2, t.3)))
}

pub fn workspace_by_token_hash_exists(c: &Connection, h: &str) -> rusqlite::Result<bool> {
    c.query_row("SELECT 1 FROM workspaces WHERE token_hash=?1", [h], |_| {
        Ok(())
    })
    .optional()
    .map(|o| o.is_some())
}

// ---- files

fn file_from(r: &Row) -> rusqlite::Result<FileRow> {
    Ok(FileRow {
        id: r.get(0)?,
        workspace: r.get(1)?,
        size: r.get(2)?,
        created_at: r.get(3)?,
        expires_at: r.get(4)?,
        raw_name: r.get(5)?,
    })
}
const FILE_COLS: &str = "id,workspace,size,created_at,expires_at,raw_name";

/// Inserts the file only while its workspace exists (a workspace deleted during the upload gets no file):
/// `false` when the workspace is gone.
/// `stored` is the blob's length on disk (the quota counts it, never the claimed `size`).
pub fn insert_file(c: &Connection, f: &FileRow, stored: i64) -> rusqlite::Result<bool> {
    let n = c.execute(
        "INSERT INTO files(id,workspace,size,created_at,expires_at,stored,raw_name)
         SELECT ?1,?2,?3,?4,?5,?6,?7 WHERE EXISTS(SELECT 1 FROM workspaces WHERE id=?2)",
        params![
            f.id,
            f.workspace,
            f.size,
            f.created_at,
            f.expires_at,
            stored,
            f.raw_name
        ],
    )?;
    Ok(n == 1)
}

/// A workspace's files: how many and their stored bytes with their preview pictures, leaving out the file `except` (a replace).
pub fn file_use(c: &Connection, workspace: &str, except: &str) -> rusqlite::Result<(i64, i64)> {
    c.query_row(
        "SELECT count(*), coalesce(sum(f.stored + coalesce(length(p.image),0)),0)
         FROM files f LEFT JOIN previews p ON p.file=f.id WHERE f.workspace=?1 AND f.id<>?2",
        params![workspace, except],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )
}

/// The workspaces that can have running app code: those with the apps right, and those that still own an app
/// with a process (losing the right does not stop it). Those that own one come first, then the oldest.
pub fn app_workspaces(c: &Connection) -> rusqlite::Result<Vec<String>> {
    let mut st = c.prepare(
        "SELECT id,rights,EXISTS(SELECT 1 FROM apps a WHERE a.workspace=workspaces.id AND a.stack!='static') AS owns
         FROM workspaces ORDER BY owns DESC,created_at,rowid",
    )?;
    let mut out: Vec<String> = st
        .query_map([], |r| {
            let rights: String = r.get(1)?;
            let rights: Rights = serde_json::from_str(&rights).unwrap_or_default();
            Ok((r.get::<_, String>(0)?, rights.apps || r.get(2)?))
        })?
        .filter(|r| !matches!(r, Ok((_, false))))
        .map(|r| r.map(|(id, _)| id))
        .collect::<Result<_, _>>()?;
    // a workspace that is being deleted: its apps run until the purge has stopped them
    let mut st = c.prepare(
        "SELECT DISTINCT workspace FROM apps WHERE stack!='static'
         AND workspace NOT IN (SELECT id FROM workspaces) ORDER BY workspace",
    )?;
    for id in st.query_map([], |r| r.get(0))? {
        out.push(id?);
    }
    Ok(out)
}

/// How many apps a workspace owns.
pub fn app_count(c: &Connection, workspace: &str) -> rusqlite::Result<i64> {
    c.query_row(
        "SELECT count(*) FROM apps WHERE workspace=?1",
        [workspace],
        |r| r.get(0),
    )
}

pub fn get_file(c: &Connection, id: &str) -> rusqlite::Result<Option<FileRow>> {
    c.query_row(
        &format!("SELECT {FILE_COLS} FROM files WHERE id=?1"),
        [id],
        file_from,
    )
    .optional()
}

pub fn update_file_expiry(c: &Connection, id: &str, expires_at: &str) -> rusqlite::Result<()> {
    c.execute(
        "UPDATE files SET expires_at=?2 WHERE id=?1",
        params![id, expires_at],
    )?;
    Ok(())
}

pub fn update_file_size(c: &Connection, id: &str, size: i64, stored: i64) -> rusqlite::Result<()> {
    c.execute(
        "UPDATE files SET size=?2, stored=?3 WHERE id=?1",
        params![id, size, stored],
    )?;
    Ok(())
}

pub fn delete_file(c: &Connection, id: &str) -> rusqlite::Result<()> {
    c.execute("DELETE FROM files WHERE id=?1", [id])?;
    delete_preview(c, id)
}

/// The unencrypted chat preview of a file, without its picture bytes; `image` = the picture's version when it has one.
#[derive(Clone, Debug)]
pub struct Preview {
    pub kind: String,
    pub text: Option<String>,
    pub image: Option<String>,
}

pub fn get_preview(c: &Connection, id: &str) -> rusqlite::Result<Option<Preview>> {
    c.query_row(
        "SELECT kind,text,CASE WHEN image IS NULL THEN NULL ELSE rev END FROM previews WHERE file=?1",
        [id],
        |r| {
            Ok(Preview {
                kind: r.get(0)?,
                text: r.get(1)?,
                image: r.get(2)?,
            })
        },
    )
    .optional()
}

/// file id -> kind, for the files of one list page that have a preview.
pub fn preview_kinds(
    c: &Connection,
    files: &[FileRow],
) -> rusqlite::Result<std::collections::HashMap<String, String>> {
    let mut st = c.prepare("SELECT kind FROM previews WHERE file=?1")?;
    let mut out = std::collections::HashMap::new();
    for f in files {
        if let Some(k) = st.query_row([&f.id], |r| r.get(0)).optional()? {
            out.insert(f.id.clone(), k);
        }
    }
    Ok(out)
}

pub fn preview_image(c: &Connection, id: &str) -> rusqlite::Result<Option<Vec<u8>>> {
    c.query_row("SELECT image FROM previews WHERE file=?1", [id], |r| {
        r.get(0)
    })
    .optional()
    .map(Option::flatten)
}

/// Sets the preview only while the file exists (`false` when it is gone).
pub fn put_preview(
    c: &Connection,
    id: &str,
    kind: &str,
    text: Option<&str>,
    image: Option<&[u8]>,
) -> rusqlite::Result<bool> {
    let n = c.execute(
        "INSERT OR REPLACE INTO previews(file,kind,text,image,rev)
         SELECT ?1,?2,?3,?4,?5 WHERE EXISTS(SELECT 1 FROM files WHERE id=?1)",
        params![id, kind, text, image, crate::util::rand_id(12)],
    )?;
    Ok(n == 1)
}

/// The bytes a file takes on disk.
pub fn stored(c: &Connection, id: &str) -> rusqlite::Result<i64> {
    c.query_row(
        "SELECT coalesce(max(stored),0) FROM files WHERE id=?1",
        [id],
        |r| r.get(0),
    )
}

pub fn delete_preview(c: &Connection, id: &str) -> rusqlite::Result<()> {
    c.execute("DELETE FROM previews WHERE file=?1", [id])?;
    Ok(())
}

pub fn list_files(
    c: &Connection,
    workspace: Option<&str>,
    limit: usize,
    after: Option<i64>,
) -> rusqlite::Result<(Vec<FileRow>, Option<String>)> {
    let mut st = c.prepare(&format!(
        "SELECT {FILE_COLS},rowid FROM files
         WHERE rowid<?1 AND (?2 IS NULL OR workspace=?2) ORDER BY rowid DESC LIMIT ?3"
    ))?;
    let rows = st
        .query_map(
            params![after.unwrap_or(i64::MAX), workspace, limit + 1],
            |r| Ok((file_from(r)?, r.get::<_, i64>(6)?)),
        )?
        .collect::<Result<Vec<_>, _>>()?;
    Ok(page(rows, limit, |t| t.1).map_items(|t| t.0))
}

pub fn expired_files(c: &Connection, now: &str) -> rusqlite::Result<Vec<String>> {
    let mut st =
        c.prepare("SELECT id FROM files WHERE expires_at IS NOT NULL AND expires_at<=?1")?;
    let v = st
        .query_map([now], |r| r.get(0))?
        .collect::<Result<Vec<_>, _>>()?;
    Ok(v)
}

/// Every file row (the big-files mover walks them).
pub fn all_files(c: &Connection) -> rusqlite::Result<Vec<FileRow>> {
    let mut st = c.prepare(&format!("SELECT {FILE_COLS} FROM files"))?;
    let v = st
        .query_map([], file_from)?
        .collect::<Result<Vec<_>, _>>()?;
    Ok(v)
}

/// Workspace ids that still own files or apps but have no workspace row (a delete that was cut off, ORCH-4010).
pub fn orphan_workspaces(c: &Connection) -> rusqlite::Result<Vec<String>> {
    let mut st = c.prepare(
        "SELECT workspace FROM files WHERE workspace NOT IN (SELECT id FROM workspaces)
         UNION SELECT workspace FROM apps WHERE workspace NOT IN (SELECT id FROM workspaces)",
    )?;
    let v = st
        .query_map([], |r| r.get(0))?
        .collect::<Result<Vec<_>, _>>()?;
    Ok(v)
}

pub fn file_ids_of(c: &Connection, ws: &str) -> rusqlite::Result<Vec<String>> {
    let mut st = c.prepare("SELECT id FROM files WHERE workspace=?1")?;
    let v = st
        .query_map([ws], |r| r.get(0))?
        .collect::<Result<Vec<_>, _>>()?;
    Ok(v)
}

// ---- apps

const APP_COLS: &str = "name,workspace,about,stack,store,public,health,status,port,code_dir,view_token_hash,expires_at,updated_at,reach,cap_nonce";

/// The same columns for reading. An app the operator keeps awake or backs up (ORCH-5269) is in real use: it never
/// expires, whatever its row says (this one place covers the sweep, serving and every answer).
const APP_READ: &str = "name,workspace,about,stack,store,public,health,status,port,code_dir,view_token_hash,
    CASE WHEN EXISTS(SELECT 1 FROM app_ops o WHERE o.app=apps.name AND (o.awake=1 OR o.backup=1)) THEN NULL ELSE expires_at END,
    updated_at,reach,cap_nonce";

fn app_from(r: &Row) -> rusqlite::Result<AppRow> {
    Ok(AppRow {
        name: r.get(0)?,
        workspace: r.get(1)?,
        about: r.get(2)?,
        stack: r.get(3)?,
        store: r.get(4)?,
        public: r.get::<_, i64>(5)? != 0,
        health: r.get(6)?,
        status: r.get(7)?,
        port: r.get::<_, i64>(8)? as u16,
        code_dir: r.get(9)?,
        view_token_hash: r.get(10)?,
        expires_at: r.get(11)?,
        updated_at: r.get(12)?,
        reach: r.get(13)?,
        cap_nonce: r.get(14)?,
    })
}

pub fn get_app(c: &Connection, name: &str) -> rusqlite::Result<Option<AppRow>> {
    c.query_row(
        &format!("SELECT {APP_READ} FROM apps WHERE name=?1"),
        [name],
        app_from,
    )
    .optional()
}

/// insert or replace (keeps nothing of the old row: callers pass the full new row)
pub fn put_app(c: &Connection, a: &AppRow, now: &str) -> rusqlite::Result<()> {
    c.execute(
        &format!(
            "INSERT INTO apps({APP_COLS},created_at) VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12,?13,?14,?15,?16)
             ON CONFLICT(name) DO UPDATE SET workspace=?2,about=?3,stack=?4,store=?5,public=?6,health=?7,
               status=?8,port=?9,code_dir=?10,view_token_hash=?11,expires_at=?12,updated_at=?13,reach=?14,cap_nonce=?15"
        ),
        params![
            a.name,
            a.workspace,
            a.about,
            a.stack,
            a.store,
            a.public as i64,
            a.health,
            a.status,
            a.port as i64,
            a.code_dir,
            a.view_token_hash,
            a.expires_at,
            a.updated_at,
            a.reach,
            a.cap_nonce,
            now
        ],
    )?;
    Ok(())
}

/// Deletes the app and the domain it had (ORCH-3268).
pub fn delete_app(c: &Connection, name: &str) -> rusqlite::Result<()> {
    c.execute("DELETE FROM apps WHERE name=?1", [name])?;
    c.execute("DELETE FROM app_ops WHERE app=?1", [name])?;
    delete_domain_of(c, name)?;
    Ok(())
}

// ---- what the operator set for one app (ORCH-5269), apart from the app row: a deploy never changes it

#[derive(Clone, Debug, Default, PartialEq)]
pub struct AppOps {
    pub memory_mb: Option<u32>,
    pub cpu_milli: Option<u32>,
    pub awake: bool,
    pub backup: bool,
    /// when backups were turned on
    pub backup_since: Option<String>,
    /// last try, and why it failed (None: it worked)
    pub backup_tried: Option<String>,
    pub backup_error: Option<String>,
}

pub fn app_ops(c: &Connection, app: &str) -> rusqlite::Result<AppOps> {
    Ok(c.query_row(
        "SELECT memory_mb,cpu_milli,awake,backup,backup_since,backup_tried,backup_error FROM app_ops WHERE app=?1",
        [app],
        |r| {
            Ok(AppOps {
                memory_mb: r.get(0)?,
                cpu_milli: r.get(1)?,
                awake: r.get(2)?,
                backup: r.get(3)?,
                backup_since: r.get(4)?,
                backup_tried: r.get(5)?,
                backup_error: r.get(6)?,
            })
        },
    )
    .optional()?
    .unwrap_or_default())
}

pub fn put_app_ops(c: &Connection, app: &str, o: &AppOps) -> rusqlite::Result<()> {
    c.execute(
        "INSERT OR REPLACE INTO app_ops(app,memory_mb,cpu_milli,awake,backup,backup_since,backup_tried,backup_error)
         VALUES(?1,?2,?3,?4,?5,?6,?7,?8)",
        params![app, o.memory_mb, o.cpu_milli, o.awake, o.backup, o.backup_since, o.backup_tried, o.backup_error],
    )?;
    Ok(())
}

/// Notes a backup try; nothing for an app that has no settings row (deleted meanwhile, or a backup by hand).
pub fn backup_tried(
    c: &Connection,
    app: &str,
    now: &str,
    error: Option<&str>,
) -> rusqlite::Result<()> {
    c.execute(
        "UPDATE app_ops SET backup_tried=?2,backup_error=?3 WHERE app=?1",
        params![app, now, error],
    )?;
    Ok(())
}

/// Memory the operator gave to other apps than `app`, in MB.
pub fn ops_memory(c: &Connection, app: &str) -> rusqlite::Result<i64> {
    c.query_row(
        "SELECT COALESCE(SUM(memory_mb),0) FROM app_ops WHERE app<>?1",
        [app],
        |r| r.get(0),
    )
}

/// Apps that must stay awake (`awake`) or get backups (`backup`).
pub fn ops_apps(c: &Connection, col: &str) -> rusqlite::Result<Vec<String>> {
    let col = if col == "awake" { "awake" } else { "backup" };
    c.prepare(&format!(
        "SELECT app FROM app_ops WHERE {col}=1 ORDER BY app"
    ))?
    .query_map([], |r| r.get(0))?
    .collect()
}

/// One finished backup. It outlives its app (a delete by mistake is what it is for).
#[derive(Clone, Debug, PartialEq)]
pub struct BackupRow {
    pub id: String,
    pub app: String,
    pub workspace: String,
    pub created_at: String,
    pub size: i64,
    pub local: bool,
    pub s3: bool,
    pub note: String,
}

pub fn put_backup(c: &Connection, b: &BackupRow) -> rusqlite::Result<()> {
    c.execute(
        "INSERT OR REPLACE INTO app_backups(id,app,workspace,created_at,size,local,s3,note) VALUES(?1,?2,?3,?4,?5,?6,?7,?8)",
        params![b.id, b.app, b.workspace, b.created_at, b.size, b.local, b.s3, b.note],
    )?;
    Ok(())
}

pub fn delete_backup(c: &Connection, id: &str) -> rusqlite::Result<()> {
    c.execute("DELETE FROM app_backups WHERE id=?1", [id])?;
    Ok(())
}

/// The workspace's own backups of an app, newest first. A name may be taken by another workspace after a delete:
/// that one's app never sees, counts or gets the earlier one's backups.
pub fn backups_of(c: &Connection, app: &str, workspace: &str) -> rusqlite::Result<Vec<BackupRow>> {
    let mut v = backups(c, Some(app))?;
    v.retain(|b| b.workspace == workspace);
    Ok(v)
}

/// Backups, newest first: of one app name, or all.
pub fn backups(c: &Connection, app: Option<&str>) -> rusqlite::Result<Vec<BackupRow>> {
    c.prepare(
        "SELECT id,app,workspace,created_at,size,local,s3,note FROM app_backups
         WHERE ?1 IS NULL OR app=?1 ORDER BY created_at DESC, id DESC",
    )?
    .query_map([app], |r| {
        Ok(BackupRow {
            id: r.get(0)?,
            app: r.get(1)?,
            workspace: r.get(2)?,
            created_at: r.get(3)?,
            size: r.get(4)?,
            local: r.get(5)?,
            s3: r.get(6)?,
            note: r.get(7)?,
        })
    })?
    .collect()
}

// ---- own domain per app (ORCH-3268, see domains.rs)

/// One app's own domain. `workspace` is the one that set it: the name is served only while that workspace
/// still owns the app. Several apps may wait for one name; at most one of them is ever verified.
#[derive(Clone, Debug, PartialEq)]
pub struct DomainRow {
    pub app: String,
    pub host: String,
    pub workspace: String,
    pub added_at: String,
    /// When the workspace's proof and the name's DNS were first seen; from then on the name is served.
    pub verified_at: Option<String>,
    /// The last DNS check and what was wrong then (None = all good).
    pub checked_at: Option<String>,
    pub problem: Option<String>,
    /// When the TXT proof of a verified name was last looked up, and how many lookups in a row missed it
    /// (ORCH-3687): a name whose proof stays gone stops being the app's.
    pub proof_checked_at: Option<String>,
    pub proof_misses: i64,
}

const DOMAIN_COLS: &str =
    "app,host,workspace,added_at,verified_at,checked_at,problem,proof_checked_at,proof_misses";

fn domain_from(r: &Row) -> rusqlite::Result<DomainRow> {
    Ok(DomainRow {
        app: r.get(0)?,
        host: r.get(1)?,
        workspace: r.get(2)?,
        added_at: r.get(3)?,
        verified_at: r.get(4)?,
        checked_at: r.get(5)?,
        problem: r.get(6)?,
        proof_checked_at: r.get(7)?,
        proof_misses: r.get(8)?,
    })
}

/// The row for a host name: the verified one when there is one, else one that waits.
pub fn get_domain(c: &Connection, host: &str) -> rusqlite::Result<Option<DomainRow>> {
    c.query_row(
        &format!(
            "SELECT {DOMAIN_COLS} FROM app_domains WHERE host=?1 ORDER BY verified_at IS NULL, app LIMIT 1"
        ),
        [host],
        domain_from,
    )
    .optional()
}

pub fn domain_of(c: &Connection, app: &str) -> rusqlite::Result<Option<DomainRow>> {
    c.query_row(
        &format!("SELECT {DOMAIN_COLS} FROM app_domains WHERE app=?1"),
        [app],
        domain_from,
    )
    .optional()
}

/// A new, unverified domain for the app, in place of the one it had.
pub fn put_domain(
    c: &Connection,
    host: &str,
    app: &str,
    workspace: &str,
    now: &str,
) -> rusqlite::Result<()> {
    c.execute(
        "INSERT OR REPLACE INTO app_domains(app,host,workspace,added_at) VALUES(?1,?2,?3,?4)",
        params![app, host, workspace, now],
    )?;
    Ok(())
}

/// Stores a DNS check, only while the row is still the one that was checked (same app, host and workspace).
/// A good check sets `verified_at` once; a bad check keeps it. `proof`: whether the TXT proof was looked up
/// now and found (Some(true)), looked up and missing (Some(false)), or not looked up (None).
pub fn set_domain_check(
    c: &Connection,
    d: &DomainRow,
    now: &str,
    problem: Option<&str>,
    proof: Option<bool>,
) -> rusqlite::Result<usize> {
    c.execute(
        "UPDATE app_domains SET checked_at=?4, problem=?5,
           verified_at=CASE WHEN ?5 IS NULL THEN COALESCE(verified_at,?4) ELSE verified_at END,
           proof_checked_at=CASE WHEN ?6 IS NULL THEN proof_checked_at ELSE ?4 END,
           proof_misses=CASE WHEN ?6 IS NULL THEN proof_misses WHEN ?6 THEN 0 ELSE proof_misses+1 END
         WHERE app=?1 AND host=?2 AND workspace=?3",
        params![d.app, d.host, d.workspace, now, problem, proof],
    )
}

/// The name is no longer the app's (ORCH-3687): its proof stayed gone, or another workspace proved it holds
/// the name now. The row stays, unverified, with `problem` saying why; nothing is served on the name from then
/// on. Only while the row is still the verified one that was checked.
pub fn drop_domain_verified(
    c: &Connection,
    d: &DomainRow,
    now: &str,
    problem: &str,
) -> rusqlite::Result<usize> {
    c.execute(
        "UPDATE app_domains SET verified_at=NULL, checked_at=?4, problem=?5, proof_checked_at=NULL,
           proof_misses=0
         WHERE app=?1 AND host=?2 AND workspace=?3 AND verified_at IS NOT NULL",
        params![d.app, d.host, d.workspace, now, problem],
    )
}

/// Every verified own domain (for the proof re-check of the hourly sweep).
pub fn verified_domains(c: &Connection) -> rusqlite::Result<Vec<DomainRow>> {
    let mut q = c.prepare(&format!(
        "SELECT {DOMAIN_COLS} FROM app_domains WHERE verified_at IS NOT NULL ORDER BY app"
    ))?;
    let rows = q.query_map([], domain_from)?;
    rows.collect()
}

pub fn delete_domain_of(c: &Connection, app: &str) -> rusqlite::Result<usize> {
    c.execute("DELETE FROM app_domains WHERE app=?1", [app])
}

pub fn list_apps(
    c: &Connection,
    workspace: Option<&str>,
    limit: usize,
    after: Option<i64>,
) -> rusqlite::Result<(Vec<AppRow>, Option<String>)> {
    let mut st = c.prepare(&format!(
        "SELECT {APP_READ},rowid FROM apps
         WHERE rowid<?1 AND (?2 IS NULL OR workspace=?2) ORDER BY rowid DESC LIMIT ?3"
    ))?;
    let rows = st
        .query_map(
            params![after.unwrap_or(i64::MAX), workspace, limit + 1],
            |r| Ok((app_from(r)?, r.get::<_, i64>(15)?)),
        )?
        .collect::<Result<Vec<_>, _>>()?;
    Ok(page(rows, limit, |t| t.1).map_items(|t| t.0))
}

pub fn all_apps(c: &Connection) -> rusqlite::Result<Vec<AppRow>> {
    Ok(list_apps(c, None, 100_000, None)?.0)
}

// ---- paging

pub struct Paged<T>(pub Vec<T>, pub Option<String>);
impl<T> Paged<T> {
    pub fn map_items<U>(self, f: impl FnMut(T) -> U) -> (Vec<U>, Option<String>) {
        (self.0.into_iter().map(f).collect(), self.1)
    }
}

/// `rows` holds up to limit+1 entries; the cursor is the rowid of the last returned one.
fn page<T>(mut rows: Vec<T>, limit: usize, rowid: impl Fn(&T) -> i64) -> Paged<T> {
    let next = if rows.len() > limit {
        rows.truncate(limit);
        rows.last()
            .map(|t| URL_SAFE_NO_PAD.encode(rowid(t).to_string()))
    } else {
        None
    };
    Paged(rows, next)
}

#[allow(clippy::result_unit_err)]
pub fn decode_cursor(after: Option<&str>) -> Result<Option<i64>, ()> {
    match after {
        None => Ok(None),
        Some(a) => URL_SAFE_NO_PAD
            .decode(a)
            .ok()
            .and_then(|b| String::from_utf8(b).ok())
            .and_then(|s| s.parse().ok())
            .map(Some)
            .ok_or(()),
    }
}

// ---- big files in S3 (ORCH-4026)

/// One file that lives in S3: a shared file (`kind` "file", `owner` = file id, version and path empty) or a file
/// of a static app (`kind` "app", `owner` = app name, `version` = the app's code folder, `path` below it).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct S3Object {
    pub key: String,
    pub kind: String,
    pub owner: String,
    pub version: String,
    pub path: String,
    pub size: i64,
    pub sha256: String,
    pub moved_at: String,
}

fn s3_from(r: &Row) -> rusqlite::Result<S3Object> {
    Ok(S3Object {
        key: r.get(0)?,
        kind: r.get(1)?,
        owner: r.get(2)?,
        version: r.get(3)?,
        path: r.get(4)?,
        size: r.get(5)?,
        sha256: r.get(6)?,
        moved_at: r.get(7)?,
    })
}

const S3_COLS: &str = "key,kind,owner,version,path,size,sha256,moved_at";

pub fn s3_insert(c: &Connection, o: &S3Object) -> rusqlite::Result<()> {
    c.execute(
        &format!("INSERT INTO s3_objects({S3_COLS}) VALUES(?1,?2,?3,?4,?5,?6,?7,?8)"),
        params![o.key, o.kind, o.owner, o.version, o.path, o.size, o.sha256, o.moved_at],
    )?;
    // a key that was queued for deletion and is written again is no longer to delete
    c.execute("DELETE FROM s3_deletes WHERE key=?1", [&o.key])?;
    Ok(())
}

pub fn s3_get(
    c: &Connection,
    kind: &str,
    owner: &str,
    version: &str,
    path: &str,
) -> rusqlite::Result<Option<S3Object>> {
    c.query_row(
        &format!(
            "SELECT {S3_COLS} FROM s3_objects WHERE kind=?1 AND owner=?2 AND version=?3 AND path=?4"
        ),
        params![kind, owner, version, path],
        s3_from,
    )
    .optional()
}

/// Every object of one owner (a file id or an app name).
pub fn s3_of(c: &Connection, kind: &str, owner: &str) -> rusqlite::Result<Vec<S3Object>> {
    let mut st = c.prepare(&format!(
        "SELECT {S3_COLS} FROM s3_objects WHERE kind=?1 AND owner=?2"
    ))?;
    let v = st
        .query_map(params![kind, owner], s3_from)?
        .collect::<Result<Vec<_>, _>>()?;
    Ok(v)
}

pub fn s3_all_keys(c: &Connection) -> rusqlite::Result<std::collections::HashSet<String>> {
    let mut st = c.prepare("SELECT key FROM s3_objects UNION SELECT key FROM s3_deletes")?;
    let v = st
        .query_map([], |r| r.get(0))?
        .collect::<Result<std::collections::HashSet<String>, _>>()?;
    Ok(v)
}

/// Objects in S3, their bytes, and keys waiting for deletion.
pub fn s3_totals(c: &Connection) -> rusqlite::Result<(i64, i64, i64)> {
    c.query_row(
        "SELECT (SELECT COUNT(*) FROM s3_objects), (SELECT COALESCE(SUM(size),0) FROM s3_objects),
                (SELECT COUNT(*) FROM s3_deletes)",
        [],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
    )
}

pub fn s3_count(c: &Connection) -> rusqlite::Result<i64> {
    c.query_row("SELECT COUNT(*) FROM s3_objects", [], |r| r.get(0))
}

/// Drops the pointers and queues their objects for deletion (same connection, so it can run inside the caller's
/// lock). `keep_version`: for apps, the code folder whose objects stay (the live version).
pub fn s3_drop(
    c: &Connection,
    kind: &str,
    owner: &str,
    keep_version: Option<&str>,
) -> rusqlite::Result<usize> {
    let gone: Vec<S3Object> = s3_of(c, kind, owner)?
        .into_iter()
        .filter(|o| keep_version.is_none_or(|k| o.version != k))
        .collect();
    let now = crate::util::now();
    for o in &gone {
        c.execute("DELETE FROM s3_objects WHERE key=?1", [&o.key])?;
        s3_queue_delete(c, &o.key, &now)?;
    }
    Ok(gone.len())
}

pub fn s3_queue_delete(c: &Connection, key: &str, now: &str) -> rusqlite::Result<()> {
    c.execute(
        "INSERT OR IGNORE INTO s3_deletes(key,since) VALUES(?1,?2)",
        params![key, now],
    )?;
    Ok(())
}

pub fn s3_deletes(c: &Connection, limit: usize) -> rusqlite::Result<Vec<String>> {
    let mut st = c.prepare("SELECT key FROM s3_deletes ORDER BY since LIMIT ?1")?;
    let v = st
        .query_map([limit as i64], |r| r.get(0))?
        .collect::<Result<Vec<_>, _>>()?;
    Ok(v)
}

pub fn s3_delete_done(c: &Connection, key: &str) -> rusqlite::Result<()> {
    // a key written again meanwhile (a pointer exists) is never deleted: the pointer wins
    c.execute("DELETE FROM s3_deletes WHERE key=?1", [key])?;
    Ok(())
}

/// A refused delete goes to the back of the queue; after 10 tries it leaves the queue (the leftover check then
/// counts the object). True when it left.
pub fn s3_delete_failed(c: &Connection, key: &str, now: &str) -> rusqlite::Result<bool> {
    c.execute(
        "UPDATE s3_deletes SET tries=tries+1, since=?2 WHERE key=?1",
        params![key, now],
    )?;
    let n = c.execute("DELETE FROM s3_deletes WHERE key=?1 AND tries>=10", [key])?;
    Ok(n > 0)
}

/// Every pointer as (kind, owner, version, path): the mover reads them once per pass.
pub fn s3_pointer_set(
    c: &Connection,
) -> rusqlite::Result<std::collections::HashSet<(String, String, String, String)>> {
    let mut st = c.prepare("SELECT kind,owner,version,path FROM s3_objects")?;
    let v = st
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)))?
        .collect::<Result<_, _>>()?;
    Ok(v)
}

pub fn s3_meta_get(c: &Connection, k: &str) -> rusqlite::Result<Option<String>> {
    c.query_row("SELECT v FROM s3_meta WHERE k=?1", [k], |r| r.get(0))
        .optional()
}

pub fn s3_meta_set(c: &Connection, k: &str, v: &str) -> rusqlite::Result<()> {
    c.execute(
        "INSERT INTO s3_meta(k,v) VALUES(?1,?2) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
        params![k, v],
    )?;
    Ok(())
}

pub fn s3_is_pointer(c: &Connection, key: &str) -> rusqlite::Result<bool> {
    c.query_row(
        "SELECT EXISTS(SELECT 1 FROM s3_objects WHERE key=?1)",
        [key],
        |r| r.get(0),
    )
}

#[cfg(test)]
mod add_column_tests {
    use super::*;

    #[test]
    fn adds_a_missing_column_once() {
        let c = Connection::open_in_memory().unwrap();
        c.execute_batch("CREATE TABLE t(a TEXT)").unwrap();
        assert!(add_column(&c, "t", "b INTEGER NOT NULL DEFAULT 7").unwrap());
        assert!(!add_column(&c, "t", "b INTEGER NOT NULL DEFAULT 7").unwrap());
        c.execute("INSERT INTO t(a) VALUES('x')", []).unwrap();
        let b: i64 = c.query_row("SELECT b FROM t", [], |r| r.get(0)).unwrap();
        assert_eq!(b, 7);
    }

    /// An older database gets its columns and its rows keep working (the stored bytes take the claimed size).
    #[test]
    fn an_older_database_is_brought_up_and_keeps_its_rows() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("publish.db");
        {
            let c = open(&path).unwrap();
            c.execute_batch(
                "ALTER TABLE files DROP COLUMN stored; ALTER TABLE apps DROP COLUMN reach;
                 INSERT INTO files(id, workspace, size, created_at) VALUES('f1', 'w', 42, 'now');",
            )
            .unwrap();
        }
        let c = open(&path).unwrap();
        let stored: i64 = c
            .query_row("SELECT stored FROM files WHERE id='f1'", [], |r| r.get(0))
            .unwrap();
        assert_eq!(stored, 42);
        assert!(!add_column(&c, "apps", "reach TEXT NOT NULL DEFAULT 'public'").unwrap());
    }

    /// A database from an older version that cannot be written: the start fails and says so in one sentence,
    /// it never comes up without the column.
    #[test]
    fn a_database_that_cannot_be_written_fails_the_start_with_one_sentence() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("publish.db");
        {
            let c = open(&path).unwrap();
            // as an older version left it; back to a rollback journal so the read-only open needs no side files
            c.execute_batch("ALTER TABLE apps DROP COLUMN reach; PRAGMA journal_mode=DELETE;")
                .unwrap();
        }
        let ro =
            Connection::open_with_flags(&path, rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY).unwrap();
        let e = add_column(&ro, "apps", "reach TEXT NOT NULL DEFAULT 'public'").unwrap_err();
        assert!(
            e.to_string().contains("adding the column apps.reach"),
            "{e}"
        );
        let said = start_error(e);
        assert!(
            said.starts_with("The database could not be prepared for this version ("),
            "{said}"
        );
        assert!(said.ends_with("then start again."), "{said}");
        assert_eq!(said.matches(". ").count(), 0, "one sentence: {said}");
    }

    /// Any other failure than "already there" is an error too (here: the table is not there).
    #[test]
    fn another_failure_is_not_swallowed() {
        let c = Connection::open_in_memory().unwrap();
        let e = add_column(&c, "nope", "b TEXT").unwrap_err();
        assert!(e.to_string().contains("adding the column nope.b"), "{e}");
    }
}
