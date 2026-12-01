//! Server-path operations for the TUI. These never access the local filesystem.

use codex_utils_path_uri::LegacyAppPathString;
use codex_utils_path_uri::PathUri;
use std::io;
use std::path::Path;

pub(crate) fn path_uri(path: &Path) -> io::Result<PathUri> {
    LegacyAppPathString::from_path(path)
        .to_inferred_path_uri()
        .ok_or_else(|| {
            io::Error::new(
                io::ErrorKind::InvalidData,
                format!("invalid app-server path: {}", path.display()),
            )
        })
}
