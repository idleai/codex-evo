mod suite;
mod support;

#[cfg(debug_assertions)]
pub(crate) fn copilot_credentials(login: &str, token: &str) -> codex_login::GitHubCopilotAuth {
    codex_login::GitHubCopilotAuth::new(
        token.into(),
        "https://api.individual.githubcopilot.com".into(),
        Some(login.into()),
        None,
        vec!["test-model".into()],
    )
    .unwrap()
}
