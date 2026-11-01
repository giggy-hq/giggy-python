# Changelog

## 0.2.1 — 2026-11-01

- Add client-scoped HTTP pooling and explicit connect/close/context-manager lifecycles.
- Preconnect before speech, retain idle connections for60seconds and issue non-billable health GETs every20seconds while connected.
- Preserve progressive streaming, unsigned artifact reads and no automatic paid-request replay.
