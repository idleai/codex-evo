#![cfg(all(test, debug_assertions))]

//! Exercise local analytics capture and the isolated distribution’s host transport policy.

use super::AnalyticsEventsClient;
use super::AnalyticsEventsDestination;
use super::sample_regular_track_event;
use super::sample_thread_start_response;
use super::send_track_events;
use crate::AnalyticsEventDelivery;
use crate::AnalyticsEventTransport;
use crate::AnalyticsTransportEvent;
use crate::events::AppServerRpcTransport;
use crate::events::CodexAppServerClientMetadata;
use crate::events::CodexCompactionEventRequest;
use crate::events::CodexRuntimeMetadata;
use crate::events::TrackEventRequest;
use crate::events::codex_compaction_event_params;
use crate::facts::CodexCompactionEvent;
use crate::facts::CompactionImplementation;
use crate::facts::CompactionPhase;
use crate::facts::CompactionReason;
use crate::facts::CompactionStatus;
use crate::facts::CompactionStrategy;
use crate::facts::CompactionTrigger;
use crate::product_attribution::ThreadProducts;
use codex_app_server_protocol::ClientInfo;
use codex_app_server_protocol::ClientResponsePayload;
use codex_app_server_protocol::InitializeParams;
use codex_app_server_protocol::RequestId;
use codex_login::AuthManager;
use codex_login::CodexAuth;
use pretty_assertions::assert_eq;
use std::future::Future;
use std::pin::Pin;
use std::sync::Arc;
use std::sync::Mutex;
use wiremock::Mock;
use wiremock::MockServer;
use wiremock::ResponseTemplate;
use wiremock::matchers::path;

struct RecordingTransport {
    selected_type: &'static str,
    delivery: AnalyticsEventDelivery,
    events: Arc<Mutex<Vec<AnalyticsTransportEvent>>>,
}

impl AnalyticsEventTransport for RecordingTransport {
    fn selects(&self, event_type: &str) -> bool {
        self.selected_type == event_type
    }

    fn publish(
        &self,
        event: AnalyticsTransportEvent,
    ) -> Pin<Box<dyn Future<Output = AnalyticsEventDelivery> + Send + '_>> {
        Box::pin(async move {
            self.events.lock().unwrap().push(event);
            self.delivery
        })
    }
}

fn copilot_auth_manager() -> Arc<AuthManager> {
    AuthManager::from_auth_for_testing(CodexAuth::from_github_copilot(
        crate::tests::copilot_credentials("test", "token"),
    ))
}

fn compaction_fact() -> CodexCompactionEvent {
    CodexCompactionEvent {
        thread_id: "thread-1".to_string(),
        turn_id: "turn-1".to_string(),
        trigger: CompactionTrigger::Auto,
        reason: CompactionReason::ContextLimit,
        implementation: CompactionImplementation::ResponsesCompactionV2,
        phase: CompactionPhase::MidTurn,
        strategy: CompactionStrategy::Memento,
        status: CompactionStatus::Completed,
        codex_error_kind: None,
        codex_error_http_status_code: None,
        usage_limit_window_minutes: None,
        active_context_tokens_before: 120_000,
        active_context_tokens_after: 18_000,
        retained_image_count: None,
        compaction_summary_tokens: None,
        cached_input_tokens: None,
        cache_write_input_tokens: None,
        started_at: 100,
        completed_at: 106,
        duration_ms: Some(6543),
    }
}

fn compaction() -> TrackEventRequest {
    TrackEventRequest::Compaction(Box::new(CodexCompactionEventRequest {
        event_type: "codex_compaction_event",
        event_params: codex_compaction_event_params(
            compaction_fact(),
            "session-1".to_string(),
            CodexAppServerClientMetadata {
                product_client_id: "codex-cloud-agent".to_string(),
                client_name: Some("codex-cloud-agent".to_string()),
                client_version: Some("1.0.0".to_string()),
                rpc_transport: AppServerRpcTransport::InProcess,
                experimental_api_enabled: Some(true),
            },
            CodexRuntimeMetadata {
                codex_rs_version: "0.1.0".to_string(),
                runtime_os: "linux".to_string(),
                runtime_os_version: "6".to_string(),
                runtime_arch: "x86_64".to_string(),
            },
            /*thread_source*/ None,
            /*subagent_source*/ None,
            /*parent_thread_id*/ None,
        ),
    }))
}

#[tokio::test]
async fn loopback_capture_preserves_mixed_payloads_and_product() {
    let server = MockServer::start().await;
    let endpoint = "/codex/analytics-events/events";
    Mock::given(path(endpoint))
        .respond_with(ResponseTemplate::new(200))
        .expect(1)
        .mount(&server)
        .await;
    let events = vec![compaction(), sample_regular_track_event("thread-1")];
    let expected = serde_json::json!({ "events": &events });
    let mut products = ThreadProducts::default();
    products.register("thread-1".to_string(), Some("tpp".to_string()));
    send_track_events(
        &copilot_auth_manager(),
        &AnalyticsEventsDestination::LoopbackHttp {
            url: format!("{}{endpoint}", server.uri()),
        },
        events,
        &products,
        /*runtime_auth*/ None,
    )
    .await;
    let requests = server.received_requests().await.unwrap();
    assert_eq!(requests.len(), 1);
    assert_eq!(
        requests[0].body_json::<serde_json::Value>().unwrap(),
        expected
    );
    assert_eq!(requests[0].headers["x-openai-product-sku"], "tpp");
    assert!(!requests[0].headers.contains_key("authorization"));
}

#[tokio::test]
async fn api_key_auth_does_not_send_ineligible_compaction_to_loopback() {
    let server = MockServer::start().await;
    send_track_events(
        &AuthManager::from_auth_for_testing(CodexAuth::from_api_key("test-key")),
        &AnalyticsEventsDestination::LoopbackHttp {
            url: format!("{}/events", server.uri()),
        },
        vec![compaction()],
        &ThreadProducts::default(),
        /*runtime_auth*/ None,
    )
    .await;
    assert!(server.received_requests().await.unwrap().is_empty());
}

#[tokio::test]
async fn capture_file_preserves_source_payload() {
    let capture = std::env::temp_dir().join(format!(
        "analytics-host-capture-{}-{}.jsonl",
        std::process::id(),
        crate::now_unix_millis()
    ));
    send_track_events(
        &copilot_auth_manager(),
        &AnalyticsEventsDestination::CaptureFile {
            path: capture.clone(),
        },
        vec![compaction()],
        &ThreadProducts::default(),
        /*runtime_auth*/ None,
    )
    .await;
    let payload: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(&capture).unwrap()).unwrap();
    std::fs::remove_file(capture).unwrap();
    assert_eq!(payload, serde_json::json!({"events": [compaction()]}));
}

#[tokio::test]
async fn copilot_distribution_never_invokes_host_transport() {
    enum Mode {
        Host,
        Disabled,
        Rebound,
    }
    for mode in [Mode::Host, Mode::Disabled, Mode::Rebound] {
        let server = MockServer::start().await;
        Mock::given(path("/codex/analytics-events/events"))
            .respond_with(ResponseTemplate::new(200))
            .mount(&server)
            .await;
        let recorded = Arc::new(Mutex::new(Vec::new()));
        let transport = Arc::new(RecordingTransport {
            selected_type: "codex_compaction_event",
            delivery: AnalyticsEventDelivery::Handled,
            events: Arc::clone(&recorded),
        });
        let client = AnalyticsEventsClient::new_with_event_transport(
            copilot_auth_manager(),
            server.uri(),
            Some(!matches!(mode, Mode::Disabled)),
            transport,
        );
        let client = if matches!(mode, Mode::Rebound) {
            client.for_auth_context(
                copilot_auth_manager(),
                server.uri(),
                /*runtime_auth*/ None,
                /*api_key_headers*/ Default::default(),
            )
        } else {
            client
        };
        client.track_initialize(
            /*connection_id*/ 1,
            InitializeParams {
                client_info: ClientInfo {
                    name: "test".to_string(),
                    title: None,
                    version: "1".to_string(),
                },
                capabilities: None,
            },
            "test_client".to_string(),
            AppServerRpcTransport::InProcess,
        );
        let response = sample_thread_start_response();
        let ClientResponsePayload::ThreadStart(started) = &response else {
            unreachable!()
        };
        let mut fact = compaction_fact();
        fact.thread_id = started.thread.id.clone();
        client.track_response(/*connection_id*/ 1, RequestId::Integer(1), &response);
        client.track_compaction(fact);
        client.flush().await;

        let http_events = server
            .received_requests()
            .await
            .unwrap()
            .iter()
            .flat_map(|request| {
                request.body_json::<serde_json::Value>().unwrap()["events"]
                    .as_array()
                    .unwrap()
                    .clone()
            })
            .collect::<Vec<_>>();
        let http_compactions = http_events
            .iter()
            .filter(|event| event["event_type"] == "codex_compaction_event")
            .count();
        assert!(recorded.lock().unwrap().is_empty());
        match mode {
            Mode::Disabled => assert!(http_events.is_empty()),
            Mode::Host | Mode::Rebound => assert_eq!(http_compactions, 1),
        }
    }
}
