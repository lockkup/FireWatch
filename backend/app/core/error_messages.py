"""Stable, safe HTTP-error detail strings for API responses.

Every message here is a fixed, non-interpolated string -- never a raw
exception, a filesystem path, a database detail, or an environment
value. This mirrors app.core.security's own GENERIC_*_MESSAGE
constants for authentication/authorization; new endpoints that need a
stable safe detail add it here rather than inlining an ad hoc string.
"""

# Phase 5.3B1 -- Read-Only Backend AI Inference API Contract.
AI_MODEL_UNAVAILABLE_MESSAGE = "AI inference is not currently available."
AI_INFERENCE_INTERNAL_ERROR_MESSAGE = "AI inference failed due to an unexpected internal error."
