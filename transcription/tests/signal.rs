//! ORCH-3816 B: a systemd stop (SIGTERM) ends the service cleanly, like Ctrl-C. Its own test binary: it signals itself.
#![cfg(unix)]
use std::time::Duration;

#[tokio::test]
async fn sigterm_stops_the_service_cleanly() {
    let stop = orch_transcription::shutdown_signal();
    let st = std::process::Command::new("kill")
        .args(["-TERM", &std::process::id().to_string()])
        .status()
        .unwrap();
    assert!(st.success());
    let why = tokio::time::timeout(Duration::from_secs(10), stop)
        .await
        .expect("the stop signal came through");
    assert_eq!(why, "terminate");
}
