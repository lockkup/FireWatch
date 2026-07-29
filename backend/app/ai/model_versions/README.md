# AI Model Versions

This directory holds locally trained, versioned FireWatch AI model
artifacts produced by `scripts/train_fire_model.py` (Phase 5.2A --
Offline Binary AI Training and Evaluation Pipeline Foundation).

Each successful training run creates exactly one immutable subdirectory
here:

```text
backend/app/ai/model_versions/<model-version>/
    model.joblib
    manifest.json
    metrics.json
```

A model version is never overwritten. Generated model-version
directories are ignored by Git (see the repository root `.gitignore`) --
only this `README.md` is tracked.

`model.joblib` is a trusted local application artifact produced only by
this repository's own training pipeline. It must never be loaded from a
user upload or any other untrusted external source -- see
`backend/app/ai/model_loader.py` for the only trusted loading path.

No real model version is committed to this repository. Every model
version here is produced from a real, reviewed FireWatch training
dataset by a project maintainer running `scripts/train_fire_model.py`
locally, never by an automated test (automated tests use only synthetic
CSV fixtures written to a temporary directory).
