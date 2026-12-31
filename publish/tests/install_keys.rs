//! The installer's key block, run for real in a temporary folder without root or services (ORCH-5639): both
//! keys are text an admin can copy, the server reads them, and an older raw key is never replaced.
use orch_publish::appenv::key_file;
use std::process::Command;

#[test]
fn installer_keys_are_copyable_private_and_preserved() {
    let dir = tempfile::tempdir().unwrap();
    let installer = include_str!("../deploy/install.sh");
    let start = installer
        .find("[ -f /etc/orch-publish/app-env.key ]")
        .unwrap();
    let end = installer
        .find("chown orch-publish:orch-publish /etc/orch-publish/app-env.key")
        .unwrap();
    let script = format!(
        "set -eu\n{}",
        installer[start..end].replace("/etc/orch-publish", dir.path().to_str().unwrap())
    );
    let run = || {
        let output = Command::new("sh").arg("-c").arg(&script).output().unwrap();
        assert!(output.status.success());
        String::from_utf8(output.stdout).unwrap()
    };
    let output = run();
    let names = ["app-env.key", "app-backup.key"];
    let mut keys = Vec::new();
    for name in names {
        let path = dir.path().join(name);
        let text = std::fs::read_to_string(&path).unwrap();
        assert_eq!(text.len(), 64, "{name}");
        assert!(text.bytes().all(|b| b.is_ascii_hexdigit()), "{name}");
        // the installer names the file to save, never the key itself
        assert!(output.contains(path.to_str().unwrap()), "{output}");
        assert!(!output.contains(&text));
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let mode = std::fs::metadata(&path).unwrap().permissions().mode();
            assert_eq!(mode & 0o777, 0o600, "{name}");
        }
        keys.push((path.clone(), text, key_file(&path, name).unwrap()));
    }
    assert_ne!(keys[0].2, keys[1].2, "two keys, not one written twice");
    // the line that prints an older raw key as text is there
    assert!(output.contains("od -An -tx1"), "{output}");

    // a second run keeps both
    run();
    for (path, text, _) in &keys {
        assert_eq!(&std::fs::read_to_string(path).unwrap(), text);
    }
    // an older raw key stays byte for byte, reads as the same key, and the printed line gives the text form
    for (path, text, key) in &keys {
        std::fs::write(path, key).unwrap();
        run();
        assert_eq!(std::fs::read(path).unwrap(), key);
        assert_eq!(&key_file(path, "key").unwrap(), key);
        let printed = Command::new("sh")
            .arg("-c")
            .arg("od -An -tx1 \"$0\" | tr -d ' \\n'")
            .arg(path)
            .output()
            .unwrap();
        assert_eq!(&String::from_utf8(printed.stdout).unwrap(), text);
    }
}
