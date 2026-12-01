use super::*;

#[tokio::test]
async fn foreign_pid_namespace_keeps_a_live_authenticated_service_record() {
    let data = tempfile::tempdir().unwrap();
    let listener = tokio::net::TcpListener::bind(("127.0.0.1", 0)).await.unwrap();
    let endpoint = Endpoint {
        protocol_version: VERSION,
        port: listener.local_addr().unwrap().port(),
        pid: 2_000_000_000, // A foreign namespace PID that does not exist locally.
        token: "namespace-test-token".into(),
    };
    let record = data.path().join("sag-service.json");
    std::fs::write(&record, serde_json::to_vec(&endpoint).unwrap()).unwrap();
    let pid = endpoint.pid;
    let server = tokio::spawn(async move {
        let (stream, _) = listener.accept().await.unwrap();
        let (read, mut write) = stream.into_split();
        let mut read = BufReader::new(read);
        match wire::read(&mut read).await.unwrap().unwrap() {
            Frame::Hello { token, protocol_version } => {
                assert_eq!(token, "namespace-test-token");
                assert_eq!(protocol_version, VERSION);
            }
            _ => panic!("Authentication handshake is required"),
        }
        wire::write(&mut write, &Frame::Welcome { info: ServiceInfo {
            version: Some(BUILD_VERSION.into()), protocol_version: VERSION,
            build_id: BUILD_ID.into(), channel: BUILD_CHANNEL.into(), pid,
            executable: "/app/lib/SAG Wiki/bin/sag".into(), data_directory: String::new(),
        }}).await.unwrap();
        let _ = wire::read(&mut read).await;
    });
    // The ordinary native client still detects a stale PID.
    assert!(Client::connect_with_pid_check(data.path(), true).await.unwrap().is_none());
    assert!(!record.exists());
    std::fs::write(&record, serde_json::to_vec(&endpoint).unwrap()).unwrap();
    let client = Client::connect_with_pid_check(data.path(), false).await.unwrap().unwrap();
    assert_eq!(client.info().pid, pid);
    assert!(record.exists(), "A live endpoint must survive namespace mismatch");
    server.abort();
}
