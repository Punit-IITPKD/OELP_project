---
name: Saved-model Python compatibility
description: Prevent dependency drift from breaking deserialization of protected OELP model artifacts.
---

Run Python tests and model-loading checks with the same pinned Python runtime used by the app. The ambient shell interpreter may resolve a different package set than the application's locked environment; do not change or retrain saved models to work around that mismatch.

**Why:** A test run using ambient packages could not deserialize a saved spending-model artifact, while the runtime's pinned dependency set loaded it and passed the full suite.

**How to apply:** Before model-backed tests, confirm the interpreter and key package versions match the app runtime and use a disposable local database for integration tests.
