# Rama DNS compatibility patch

This is `rama-dns` 0.3.0-alpha.4 from crates.io (archive SHA-256
`e340fef2799277e204260b17af01bc23604712092eacd6defe40167f304baed8`).
The upstream licenses come from the matching Rama commit,
`4733273a10a791762e2b7727850032b0c9b8536d`.

The workspace still uses Rama's alpha APIs and Rust 1.95. This adapter uses
Hickory 0.26.4 without raising the toolchain requirement or suppressing its
advisories. It keeps system configuration, fallback nameservers, absolute
queries, and record-type filtering. Resolver construction errors are returned
by lookups rather than panicking in an infallible Rama constructor.

Remove the patch when the network proxy moves to a compatible Rama release
with the fixed Hickory dependency.
