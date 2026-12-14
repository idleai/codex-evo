use std::io;
use std::time::Duration;

use chrono::DateTime;
use chrono::NaiveDate;
use codex_http_client::HttpClientFactory;
use codex_protocol::account::GITHUB_COPILOT_LIMIT_ID;
use codex_protocol::protocol::CreditsSnapshot;
use codex_protocol::protocol::RateLimitSnapshot;
use codex_protocol::protocol::RateLimitWindow;
use codex_protocol::protocol::SpendControlLimitSnapshot;
use codex_protocol::protocol::SpendControlUnit;
use serde::Deserialize;

use super::GITHUB_COPILOT_ENTITLEMENT_URL;
use super::read_copilot_entitlement;
use crate::GitHubCopilotAuth;

#[derive(Deserialize)]
struct EntitlementQuota {
    quota_snapshots: Option<QuotaSnapshots>,
    token_based_billing: Option<bool>,
    quota_reset_date_utc: Option<String>,
    quota_reset_date: Option<String>,
    monthly_quotas: Option<ChatAllowance>,
    limited_user_quotas: Option<ChatAllowance>,
    limited_user_reset_date: Option<String>,
}

#[derive(Deserialize, Default)]
struct QuotaSnapshots {
    premium_interactions: Option<Quota>,
    chat: Option<Quota>,
}

#[derive(Deserialize)]
struct ChatAllowance {
    chat: Option<Amount>,
}

#[derive(Default, Deserialize)]
struct Quota {
    unlimited: Option<bool>,
    has_quota: Option<bool>,
    credits_used: Option<Amount>,
    percent_remaining: Option<f64>,
    entitlement: Option<Amount>,
    quota_remaining: Option<Amount>,
    overage_permitted: Option<bool>,
    overage_count: Option<Amount>,
    overage_entitlement: Option<Amount>,
    quota_reset_at: Option<i64>,
}

#[derive(Deserialize)]
#[serde(untagged)]
enum Amount {
    Number(serde_json::Number),
    Text(String),
}

impl Amount {
    fn value(&self) -> Option<f64> {
        let value = match self {
            Self::Number(value) => value.as_f64()?,
            Self::Text(text) => text.parse().ok()?,
        };
        (value.is_finite() && value >= 0.0).then_some(value)
    }
}

impl Quota {
    fn included_amounts(&self) -> Option<(f64, f64)> {
        let limit = self.entitlement.as_ref()?.value()?;
        if let Some(used) = self.credits_used.as_ref().and_then(Amount::value) {
            return Some((used, limit));
        }
        let remaining = self.quota_remaining.as_ref()?.value()?;
        Some(((limit - remaining).max(0.0), limit))
    }

    fn used_percent(&self) -> Option<f64> {
        let entitlement = self.entitlement.as_ref().and_then(Amount::value);
        if self.unlimited == Some(true) || entitlement == Some(0.0) {
            return None;
        }
        let remaining = self
            .percent_remaining
            .or_else(|| Some(self.quota_remaining.as_ref()?.value()? / entitlement? * 100.0))?;
        Some(100.0 - remaining.clamp(0.0, 100.0))
    }

    fn additional_usage(&self) -> Option<(f64, f64)> {
        if self.overage_permitted != Some(true) {
            return None;
        }
        let limit = self.overage_entitlement.as_ref()?.value()?;
        let used = self.overage_count.as_ref()?.value()?;
        (limit > 0.0).then_some((used, limit))
    }
}

fn reset_timestamp(date: &str) -> Option<i64> {
    if let Ok(date) = DateTime::parse_from_rfc3339(date) {
        return Some(date.timestamp());
    }
    Some(
        NaiveDate::parse_from_str(date, "%Y-%m-%d")
            .ok()?
            .and_hms_opt(0, 0, 0)?
            .and_utc()
            .timestamp(),
    )
}

impl EntitlementQuota {
    fn into_snapshot(self) -> RateLimitSnapshot {
        let quotas = self.quota_snapshots.unwrap_or_default();
        let chat = quotas.chat.or_else(|| {
            Some(Quota {
                entitlement: self.monthly_quotas?.chat,
                quota_remaining: self.limited_user_quotas?.chat,
                ..Default::default()
            })
        });
        let premium = quotas.premium_interactions.as_ref();
        let billable =
            premium.filter(|quota| quota.used_percent().is_some() || quota.unlimited == Some(true));
        let included = billable.or(chat.as_ref());
        let pooled_usage = included
            .filter(|quota| quota.unlimited == Some(true) && quota.has_quota != Some(false))
            .and_then(|quota| quota.credits_used.as_ref()?.value());
        let label = if let Some(used) = pooled_usage {
            format!("Copilot ({used} credits used)")
        } else if self.token_based_billing == Some(true) {
            "Copilot credits".to_owned()
        } else if billable.is_some() {
            "Copilot premium requests".to_owned()
        } else {
            "Copilot chat".to_owned()
        };
        let account_reset = self
            .quota_reset_date_utc
            .as_deref()
            .and_then(reset_timestamp)
            .or_else(|| self.quota_reset_date.as_deref().and_then(reset_timestamp))
            .or_else(|| {
                self.limited_user_reset_date
                    .as_deref()
                    .and_then(reset_timestamp)
            });
        let reset = |quota: &Quota| {
            quota
                .quota_reset_at
                .filter(|reset| *reset > 0)
                .or(account_reset)
        };
        let primary = included.and_then(|quota| {
            Some(RateLimitWindow {
                used_percent: quota.used_percent()?,
                window_minutes: None,
                resets_at: reset(quota),
            })
        });
        let additional = premium.and_then(Quota::additional_usage);
        let secondary = additional.map(|(used, limit)| RateLimitWindow {
            used_percent: (used / limit * 100.0).clamp(0.0, 100.0),
            window_minutes: None,
            resets_at: premium.and_then(reset),
        });
        let individual_limit = additional
            .or_else(|| included.and_then(Quota::included_amounts))
            .filter(|_| self.token_based_billing == Some(true))
            .zip(secondary.as_ref().or(primary.as_ref()))
            .and_then(|((used, limit), window)| {
                Some(SpendControlLimitSnapshot {
                    unit: SpendControlUnit::Credit,
                    used: used.to_string(),
                    limit: limit.to_string(),
                    remaining_percent: (100.0 - window.used_percent).round() as i32,
                    resets_at: window.resets_at?,
                })
            });
        RateLimitSnapshot {
            limit_id: Some(GITHUB_COPILOT_LIMIT_ID.to_owned()),
            limit_name: Some(label),
            normal_model_slug: None,
            primary,
            secondary,
            credits: included
                .filter(|quota| quota.unlimited == Some(true))
                .map(|_| CreditsSnapshot {
                    has_credits: false,
                    unlimited: true,
                    balance: None,
                }),
            individual_limit,
            spend_control_reached: None,
            plan_type: None,
            rate_limit_reached_type: None,
        }
    }
}

pub async fn fetch_github_copilot_quota(
    auth: &GitHubCopilotAuth,
    factory: HttpClientFactory,
) -> io::Result<RateLimitSnapshot> {
    let quota = tokio::time::timeout(
        Duration::from_secs(10),
        read_copilot_entitlement::<EntitlementQuota>(
            factory,
            GITHUB_COPILOT_ENTITLEMENT_URL,
            auth.access_token(),
        ),
    )
    .await
    .map_err(|_| {
        io::Error::new(
            io::ErrorKind::TimedOut,
            "GitHub Copilot quota request timed out",
        )
    })??;
    Ok(quota.into_snapshot())
}

#[cfg(test)]
mod tests {
    use super::*;
    use pretty_assertions::assert_eq;
    use serde_json::Value;
    use serde_json::json;
    use wiremock::Mock;
    use wiremock::MockServer;
    use wiremock::ResponseTemplate;
    use wiremock::matchers::header;
    use wiremock::matchers::method;
    use wiremock::matchers::path;

    fn snapshot(payload: Value) -> RateLimitSnapshot {
        serde_json::from_value::<EntitlementQuota>(payload)
            .unwrap()
            .into_snapshot()
    }

    #[test]
    fn fractional_credit_amounts_decode_from_github_json() {
        let payload = r#"{
            "token_based_billing": true,
            "quota_reset_date": "2027-01-01",
            "quota_snapshots": {"premium_interactions": {
                "entitlement": 1000, "quota_remaining": 961.25
            }}
        }"#;
        let quota = serde_json::from_str::<EntitlementQuota>(payload)
            .expect("GitHub can return fractional JSON numbers for credits")
            .into_snapshot();
        assert_eq!(quota.primary.unwrap().used_percent, 3.875);
        assert_eq!(quota.individual_limit.unwrap().used, "38.75");
    }

    #[test]
    fn reported_credit_usage_takes_precedence_over_rounded_remaining() {
        let quota = snapshot(json!({
            "token_based_billing": true,
            "quota_reset_date": "2027-01-01",
            "quota_snapshots": {"premium_interactions": {
                "entitlement": 1000, "quota_remaining": 960.0,
                "percent_remaining": 96.0, "credits_used": 39.75
            }}
        }));
        assert_eq!(quota.primary.unwrap().used_percent, 4.0);
        let amount = quota.individual_limit.unwrap();
        assert_eq!(amount.used, "39.75");
        assert_eq!(amount.limit, "1000");
    }

    #[tokio::test]
    async fn reads_github_entitlement_without_codex_headers() {
        let server = MockServer::start().await;
        Mock::given(method("GET"))
            .and(path("/copilot_internal/user"))
            .and(header("authorization", "Bearer test-token"))
            .and(header(
                "x-github-api-version",
                super::super::GITHUB_USER_API_VERSION,
            ))
            .respond_with(ResponseTemplate::new(200).set_body_json(json!({
                "quota_reset_date_utc": "2026-03-01T00:00:00Z",
                "token_based_billing": true,
                "quota_snapshots": {"premium_interactions": {
                    "unlimited": false, "percent_remaining": 92.625,
                    "quota_reset_at": 1800000000, "entitlement": "1000", "quota_remaining": 926.25,
                    "overage_permitted": true, "overage_count": "40.5", "overage_entitlement": 200
                }}
            })))
            .expect(1)
            .mount(&server)
            .await;
        let quota = read_copilot_entitlement::<EntitlementQuota>(
            crate::test_support::transport_default_auth_route_config()
                .http_client_factory()
                .clone(),
            &format!("{}/copilot_internal/user", server.uri()),
            "test-token",
        )
        .await
        .unwrap()
        .into_snapshot();
        assert_eq!(quota.limit_id.as_deref(), Some(GITHUB_COPILOT_LIMIT_ID));
        assert_eq!(quota.limit_name.as_deref(), Some("Copilot credits"));
        assert_eq!(
            quota.primary,
            Some(RateLimitWindow {
                used_percent: 7.375,
                window_minutes: None,
                resets_at: Some(1800000000)
            })
        );
        assert_eq!(quota.secondary.unwrap().used_percent, 20.25);
        assert_eq!(quota.individual_limit.unwrap().used, "40.5");
        let requests = server.received_requests().await.unwrap();
        assert!(!requests[0].headers.contains_key("chatgpt-account-id"));
        assert!(!requests[0].headers.contains_key("originator"));
    }

    #[tokio::test]
    async fn quota_read_rejects_redirect_without_contacting_destination() {
        let server = MockServer::start().await;
        let destination = MockServer::start().await;
        Mock::given(method("GET"))
            .respond_with(ResponseTemplate::new(302).insert_header("Location", destination.uri()))
            .expect(1)
            .mount(&server)
            .await;
        let result = read_copilot_entitlement::<EntitlementQuota>(
            crate::test_support::transport_default_auth_route_config()
                .http_client_factory()
                .clone(),
            &server.uri(),
            "test-token",
        )
        .await;
        assert!(result.is_err());
        assert!(destination.received_requests().await.unwrap().is_empty());
    }

    #[test]
    fn free_chat_fallback_preserves_an_exhausted_quota() {
        let quota = snapshot(json!({
            "quota_snapshots": {
                "premium_interactions": {"entitlement": 0, "percent_remaining": 100},
                "chat": {"entitlement": "50", "quota_remaining": 0}
            },
            "quota_reset_date": "2026-03-01"
        }));
        assert_eq!(quota.limit_name.as_deref(), Some("Copilot chat"));
        assert_eq!(
            quota.primary.unwrap(),
            RateLimitWindow {
                used_percent: 100.0,
                window_minutes: None,
                resets_at: Some(1772323200)
            }
        );
        assert_eq!(quota.rate_limit_reached_type, None);
    }

    #[test]
    fn pooled_and_missing_quotas_do_not_imply_a_full_allowance() {
        let pooled = snapshot(json!({"quota_snapshots": {"premium_interactions": {
            "unlimited": true, "percent_remaining": 100, "entitlement": "0", "overage_permitted": true, "overage_entitlement": 0
        }}}));
        assert!(pooled.credits.unwrap().unlimited);
        assert_eq!(pooled.primary, None);
        assert_eq!(pooled.secondary, None);
        let missing = snapshot(json!({}));
        assert_eq!(missing.primary, None);
        assert_eq!(missing.credits, None);
    }

    #[test]
    fn pooled_usage_is_a_count_not_a_balance_or_percentage() {
        let quota = snapshot(json!({"quota_snapshots": {"premium_interactions": {
            "unlimited": true, "has_quota": true, "credits_used": "123.5", "percent_remaining": 100
        }}}));
        assert_eq!(
            quota.limit_name.as_deref(),
            Some("Copilot (123.5 credits used)")
        );
        assert_eq!(quota.primary, None);
        assert_eq!(quota.credits.unwrap().balance, None);
    }

    #[test]
    fn legacy_free_chat_uses_remaining_not_consumed_counts() {
        let quota =
            snapshot(json!({"monthly_quotas": {"chat": 50}, "limited_user_quotas": {"chat": 45}}));
        assert_eq!(
            quota.primary.unwrap(),
            RateLimitWindow {
                used_percent: 10.0,
                window_minutes: None,
                resets_at: None
            }
        );
    }
}
