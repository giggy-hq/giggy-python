# Changelog

## 0.2.3 — 2026-12-25

- Correct the README: Batch and Fast transcription both use credits and accept recordings from 0.5 seconds to 12 hours.
- Point repository links to the giggy-hq organization.
- No code changes.

## 0.2.1 — 2026-11-01

- Add client-scoped HTTP pooling and explicit connect/close/context-manager lifecycles.
- Preconnect before speech, retain idle connections for60seconds and issue non-billable health GETs every20seconds while connected.
- Preserve progressive streaming, unsigned artifact reads and no automatic paid-request replay.
