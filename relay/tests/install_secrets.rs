//! Exercise the real installer secret block in a temporary folder, without root or services.
use orch_relay::crypto::load_master_key;
use std::process::Command;

#[test]
fn installer_keys_are_copyable_private_and_preserved() {
    let dir = tempfile::tempdir().unwrap();
    let installer = include_str!("../deploy/install.sh");
    let start = installer.find("[ -f /etc/orch-relay/master.key ]").unwrap();
    let end = installer.find("[ -f /etc/orch-relay/env ] || cat").unwrap();
    let script = format!(
        "{}{}",
        &installer[installer.find("set -eu").unwrap()..installer.find("BIN=\"$1\"").unwrap()],
        installer[start..end].replace("/etc/orch-relay", dir.path().to_str().unwrap())
    );
    let run = || {
        let output = Command::new("sh")
            .arg("-c")
            .arg(&script)
            .arg("installer-secrets")
            .arg("unused-binary")
            .output()
            .unwrap();
        assert!(output.status.success());
        String::from_utf8(output.stdout).unwrap()
    };
    let output = run();
    let master = dir.path().join("master.key");
    let token = dir.path().join("admin-token");
    let text = std::fs::read_to_string(&master).unwrap();
    assert_eq!(text.len(), 64);
    assert!(text.bytes().all(|b| b.is_ascii_hexdigit()));
    let key = load_master_key(&master).unwrap();
    let admin = std::fs::read_to_string(&token).unwrap();
    assert!(output.contains(master.to_str().unwrap()));
    assert!(output.contains(token.to_str().unwrap()));
    assert!(!output.contains(&text));
    assert!(!output.contains(&admin));
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        for path in [&master, &token] {
            assert_eq!(
                std::fs::metadata(path).unwrap().permissions().mode() & 0o777,
                0o600
            );
        }
    }
    run();
    assert_eq!(std::fs::read_to_string(&master).unwrap(), text);
    // Older raw files must remain byte-for-byte unchanged and decode to the same key.
    std::fs::write(&master, key).unwrap();
    run();
    assert_eq!(std::fs::read(&master).unwrap(), key);
    assert_eq!(load_master_key(&master).unwrap(), key);
    assert_eq!(std::fs::read_to_string(&token).unwrap(), admin);
}
