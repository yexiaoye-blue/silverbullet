//! Optional server-admin configured OpenAI-compatible Granite endpoint.
//! Only the public model spec reaches the dashboard and persisted index.
use std::io::Read;
use std::sync::OnceLock;
use std::time::Duration;

use reqwest::{blocking::Client, redirect::Policy, Url};
use serde::Deserialize;
use sha2::{Digest, Sha256};

use super::catalog::{granite_97m, ModelSpec};
use super::embed::{l2_normalize, EmbedError, EmbedKind, Embedder};

pub(super) const ID: &str = "remote-granite-97m-r2";
// Leave space for special tokens in a TEI instance limited to 768 tokens.
// Granite's byte-level vocabulary can fall back to individual UTF-8 bytes.
pub(super) const INPUT_BYTES: usize = 704;
pub(super) const INDEX_BATCH: usize = 2;
const MAX_RESPONSE: u64 = 1024 * 1024;

pub(super) struct Config {
    pub spec: ModelSpec,
    url: Url,
    model: String,
    key: Option<String>,
}

fn endpoint(raw: &str, allow_http: bool) -> Option<Url> {
    let url = Url::parse(raw).ok()?;
    let local = matches!(url.host_str()?, "127.0.0.1" | "[::1]" | "localhost");
    let permitted = url.scheme() == "https" || (url.scheme() == "http" && (local || allow_http));
    (permitted
        && url.username().is_empty()
        && url.password().is_none()
        && url.query().is_none()
        && url.fragment().is_none())
    .then_some(url)
}

fn fingerprint(url: &Url, model: &str, revision: &str) -> String {
    let key = format!("granite-api-v2\0{url}\0{model}\0{revision}");
    format!("{:x}", Sha256::digest(key.as_bytes()))
}

pub(super) fn configured() -> Option<&'static Config> {
    static CONFIG: OnceLock<Option<Config>> = OnceLock::new();
    CONFIG.get_or_init(|| {
        let raw = std::env::var("SB_EMBEDDINGS_URL").ok()?;
        let allow_http = std::env::var("SB_EMBEDDINGS_ALLOW_HTTP").as_deref() == Ok("true");
        let Some(url) = endpoint(&raw, allow_http) else {
            tracing::warn!("Ignoring invalid or insecure SB_EMBEDDINGS_URL");
            return None;
        };
        let mut spec = granite_97m();
        let model = std::env::var("SB_EMBEDDINGS_MODEL").unwrap_or_else(|_| spec.repo.into());
        let revision = std::env::var("SB_EMBEDDINGS_REVISION").unwrap_or_default();
        let key = std::env::var("SB_EMBEDDINGS_API_KEY").ok().filter(|s| !s.is_empty());
        spec.id = ID;
        spec.display_name = "Granite Embedding 97M Multilingual R2 (external API)";
        spec.notice = "Page names, Markdown passages and semantic queries are sent to the configured embedding service.";
        spec.files.clear();
        spec.resident_bytes = 0;
        // ModelSpec uses static strings. Allocate once for the process lifetime.
        spec.revision = fingerprint(&url, &model, &revision).leak();
        Some(Config { spec, url, model, key })
    }).as_ref()
}

impl Config {
    pub(super) fn connect(&'static self) -> Result<Remote, String> {
        let client = Client::builder()
            .redirect(Policy::none())
            .connect_timeout(Duration::from_secs(1))
            .timeout(crate::limits::DEADLINE)
            .build()
            .map_err(|_| "Could not create the embedding API client")?;
        Ok(Remote { api: self, client })
    }
}

pub(super) struct Remote {
    api: &'static Config,
    client: Client,
}

#[derive(Deserialize)]
struct Response {
    data: Vec<Row>,
}

#[derive(Deserialize)]
struct Row {
    index: usize,
    embedding: Vec<f32>,
}

fn invalid() -> EmbedError {
    EmbedError::Run("Invalid embedding API response".into())
}

fn decode(bytes: &[u8], count: usize, dim: usize) -> Result<Vec<Vec<f32>>, EmbedError> {
    let Response { mut data } = serde_json::from_slice(bytes).map_err(|_| invalid())?;
    if data.len() != count {
        return Err(invalid());
    }
    data.sort_unstable_by_key(|row| row.index);
    data.into_iter()
        .enumerate()
        .map(|(i, mut row)| {
            if row.index != i || row.embedding.len() != dim {
                return Err(invalid());
            }
            l2_normalize(&mut row.embedding)?;
            Ok(row.embedding)
        })
        .collect()
}

impl Embedder for Remote {
    fn spec(&self) -> &ModelSpec {
        &self.api.spec
    }

    fn fit(&self, text: &str) -> usize {
        super::chunk::floor_char_boundary(text, INPUT_BYTES)
    }

    fn embed(&self, texts: &[&str], _kind: EmbedKind) -> Result<Vec<Vec<f32>>, EmbedError> {
        if texts.is_empty() {
            return Ok(Vec::new());
        }
        // Granite uses the same unprefixed input for queries and passages.
        let input: Vec<_> = texts.iter().map(|s| &s[..self.fit(s)]).collect();
        let mut request = self
            .client
            .post(self.api.url.clone())
            .json(&serde_json::json!({
                "model": self.api.model, "input": input, "encoding_format": "float"
            }));
        if let Some(key) = &self.api.key {
            request = request.bearer_auth(key);
        }
        // Errors reach users. Never include the URL, provider body or raw request errors.
        let response = request
            .send()
            .map_err(|_| EmbedError::Run("Embedding API request failed".into()))?;
        if !response.status().is_success() {
            return Err(EmbedError::Run(format!(
                "Embedding API HTTP {}",
                response.status().as_u16()
            )));
        }
        let mut bytes = Vec::new();
        response
            .take(MAX_RESPONSE + 1)
            .read_to_end(&mut bytes)
            .map_err(|_| invalid())?;
        if bytes.len() as u64 > MAX_RESPONSE {
            return Err(invalid());
        }
        decode(&bytes, input.len(), self.spec().dim)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_trusted_endpoints_and_no_inline_credentials() {
        for url in [
            "file:///tmp/test",
            "http://host/api",
            "https://key@host",
            "https://host/?key=test",
            "https://host/#frag",
        ] {
            assert!(endpoint(url, false).is_none());
        }
        assert!(endpoint("http://embedding:8080/v1/embeddings", true).is_some());
        assert!(endpoint("http://127.0.0.1:8000/v1/embeddings", false).is_some());
        assert!(endpoint("https://host/v1/embeddings", false).is_some());
    }

    #[test]
    fn index_depends_on_endpoint_model_and_revision() {
        let url = Url::parse("https://host/v1/embeddings").unwrap();
        let base = fingerprint(&url, "a", "1");
        assert_ne!(base, fingerprint(&url, "a", "2"));
        assert_ne!(base, fingerprint(&url, "b", "1"));
        assert_ne!(base, fingerprint(&url.join("/other").unwrap(), "a", "1"));
    }

    #[test]
    fn malformed_vectors_cannot_enter_the_index() {
        let row = br#"{"data":[{"index":0,"embedding":[1,2]}]}"#;
        assert!(decode(row, 1, 384).is_err());
        assert!(decode(row, 2, 2).is_err());
        assert!(decode(br#"{"data":[{"index":0,"embedding":[0]}]}"#, 1, 1).is_err());
        assert!(decode(
            br#"{"data":[{"index":0,"embedding":[1]},{"index":0,"embedding":[1]}]}"#,
            2,
            1
        )
        .is_err());
        assert!(decode(br#"{"data":[{"index":1,"embedding":[1]}]}"#, 1, 1).is_err());
        assert!(decode(b"private text", 1, 1).is_err());
    }
}
