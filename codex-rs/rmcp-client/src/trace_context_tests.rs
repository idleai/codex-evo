//! Checks that trace metadata uses the SDK's envelope/params merge precedence.

use super::McpRequestTrace;
use super::current_w3c_trace_context;
use super::merged_request_meta;
use super::traced_custom_request;
use super::traced_pagination;
use codex_protocol::protocol::W3cTraceContext;
use pretty_assertions::assert_eq;
use rmcp::model::ClientRequest;
use rmcp::model::CustomRequest;
use rmcp::model::GetMeta;
use rmcp::model::ListToolsRequest;
use rmcp::model::PaginatedRequestParams;
use rmcp::model::RequestMetaObject;
use serde_json::json;

#[tokio::test]
async fn copilot_distribution_keeps_inbound_trace_out_of_mcp_requests() {
    let trace = W3cTraceContext {
        traceparent: Some("00-11111111111111111111111111111111-2222222222222222-01".into()),
        tracestate: Some("vendor=value".into()),
    };
    McpRequestTrace::from_w3c(Some(trace))
        .scope(async {
            assert!(current_w3c_trace_context().is_none());
            assert!(traced_pagination(None).is_none());
            let request =
                traced_custom_request("test", Some(json!({"_meta":{"routing":"explicit"}})));
            let wire = serde_json::to_value(ClientRequest::CustomRequest(request)).unwrap();
            assert_eq!(wire["params"]["_meta"], json!({"routing":"explicit"}));
        })
        .await;
}

#[test]
fn merged_metadata_preserves_params_and_prefers_extensions() -> serde_json::Result<()> {
    let params_meta = json!({"application": "preserved", "traceparent": "params-parent"});
    let mut params = PaginatedRequestParams::default();
    params.meta = Some(serde_json::from_value::<RequestMetaObject>(
        params_meta.clone(),
    )?);
    let requests = [
        ClientRequest::ListToolsRequest(ListToolsRequest::with_param(params)),
        ClientRequest::CustomRequest(CustomRequest::new(
            "test/custom",
            Some(json!({"_meta": params_meta})),
        )),
    ];
    for mut request in requests {
        let params_only = serde_json::to_value(&request)?;
        assert_eq!(merged_request_meta(&params_only), params_meta.as_object());

        request.get_meta_mut().set_traceparent("extension-parent");
        request.get_meta_mut().set_tracestate("vendor=value");
        let merged = serde_json::to_value(&request)?;
        assert_eq!(
            merged_request_meta(&merged),
            json!({
                "application": "preserved",
                "traceparent": "extension-parent",
                "tracestate": "vendor=value",
            })
            .as_object(),
        );
    }
    Ok(())
}
