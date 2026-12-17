#![cfg(feature = "semantic")]

use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpListener;
use std::process::Command;
use std::sync::Arc;
use std::time::Duration;

use serde_json::{json, Value};
use silverbullet_server_search::semantic::{
    catalog, download::ModelStore, inference::Inference, sink::SemanticSink,
};
use silverbullet_server_search::{Change, FileStamp, IndexSink, Location, RequestCx};

#[test]
fn remote_index_and_query() {
    // Isolate the server's process-wide configuration from other tests.
    if std::env::var_os("SB_TEST_EMBEDDING_CHILD").is_some() {
        exercise_worker();
        return;
    }
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let url = format!("http://{}/v1/embeddings", listener.local_addr().unwrap());
    let mock = std::thread::spawn(move || {
        let mut received = 0;
        for step in 0..7 {
            let (mut socket, _) = listener.accept().unwrap();
            socket
                .set_read_timeout(Some(Duration::from_secs(5)))
                .unwrap();
            let mut input = BufReader::new(&mut socket);
            let headers: Vec<_> = input
                .by_ref()
                .lines()
                .map(|line| line.unwrap().to_lowercase())
                .take_while(|line| !line.is_empty())
                .collect();
            assert_eq!(headers[0], "post /v1/embeddings http/1.1");
            assert!(headers
                .iter()
                .any(|h| h == "authorization: bearer test-only"));
            let size = headers
                .iter()
                .find_map(|h| h.strip_prefix("content-length: "))
                .unwrap();
            let mut bytes = vec![0; size.parse().unwrap()];
            input.read_exact(&mut bytes).unwrap();
            let body: Value = serde_json::from_slice(&bytes).unwrap();
            assert_eq!(body["model"], "granite-alias");
            assert_eq!(body["encoding_format"], "float");
            let texts = body["input"].as_array().unwrap();
            assert!((1..=2).contains(&texts.len()));
            let mut rows = Vec::new();
            for (index, text) in texts.iter().enumerate() {
                let mut vector = vec![0.0; 384];
                let axis = match (step, text.as_str().unwrap()) {
                    (0, "报告\n支付超时") | (1, "付款没响应") => 0,
                    (0, "其他\n天气") | (2, "报告\n改为天气") => 1,
                    (3, "错误") => 2,
                    (4..=6, input) => {
                        assert!(input.len() <= 704);
                        let (head, text) = input.split_once('\n').unwrap();
                        assert!(head.ends_with("长文"));
                        assert!(text.chars().all(|c| c == '测'));
                        received += text.chars().count();
                        1
                    }
                    _ => panic!("unexpected input"),
                };
                vector[axis] = 2.0;
                rows.push(json!({"index":index,"embedding":vector}));
            }
            rows.reverse();
            let (status, reply) = if step == 3 {
                ("401 Unauthorized", "private text test-only".to_string())
            } else {
                ("200 OK", json!({"data": rows}).to_string())
            };
            write!(
                socket,
                "HTTP/1.1 {status}\r\nConnection: close\r\nContent-Length: {}\r\n\r\n{reply}",
                reply.len()
            )
            .unwrap();
        }
        assert_eq!(received, 800);
    });
    let status = Command::new(std::env::current_exe().unwrap())
        .args(["--exact", "remote_index_and_query"])
        .env("SB_TEST_EMBEDDING_CHILD", "1")
        .env("SB_EMBEDDINGS_URL", url)
        .env("SB_EMBEDDINGS_MODEL", "granite-alias")
        .env("SB_EMBEDDINGS_API_KEY", "test-only")
        .status()
        .unwrap();
    assert!(status.success());
    mock.join().unwrap();
}

fn exercise_worker() {
    let spec = catalog::resolve("remote-granite-97m-r2").unwrap();
    assert_eq!(spec.download_bytes(), 0);
    assert!(!format!("{spec:?}").contains("test-only"));
    let dir = tempfile::tempdir().unwrap();
    let models = dir.path().join("models");
    let inference = Inference::start(spec.clone(), Arc::new(ModelStore::new(models.clone())), 1);
    let rt = tokio::runtime::Builder::new_current_thread()
        .enable_time()
        .build()
        .unwrap();
    rt.block_on(inference.wait_ready()).unwrap();
    let sink = SemanticSink::open(&Location::Memory, inference.clone());
    let note = |name: &str, body: &str| Change::Upsert {
        path: name.into(),
        text: body.into(),
        stamp: FileStamp {
            modified: 1,
            size: body.len() as u64,
        },
    };
    let notes = [note("报告.md", "支付超时"), note("其他.md", "天气")];
    sink.apply(&notes).unwrap();
    sink.apply(&notes).unwrap(); // Unchanged chunks reuse their vectors.
    let query = |text: &str| {
        rt.block_on(inference.embed_query(text, &RequestCx::unlimited(Duration::from_secs(5))))
    };
    let vector = query("付款没响应").unwrap();
    assert_eq!(vector[0], 1.0);
    let hits = || {
        sink.read()
            .nearest(&vector, &|_| true, spec.thresholds.search_min, 5)
    };
    assert_eq!(hits().len(), 1);
    assert_eq!(hits()[0].path, "报告.md");
    sink.apply(&[note("报告.md", "改为天气")]).unwrap();
    assert!(hits().is_empty());
    let error = query("错误").unwrap_err().to_string();
    assert!(error.contains("401"));
    assert!(!error.contains("private") && !error.contains("test-only"));
    let path = format!("{}长文.md", "目录/".repeat(30));
    sink.apply(&[note(&path, &"测".repeat(800))]).unwrap();
    assert_eq!(sink.read().get(&path).unwrap().chunks.len(), 5);
    assert!(!models.exists());
    inference.stop();
}
