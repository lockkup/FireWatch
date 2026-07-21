class HotspotImportError(Exception):
    """Base class for Phase 2.3 hotspot persistence/import errors.

    Every message raised anywhere in this module hierarchy is guaranteed
    not to contain database credentials, a full connection string, or
    FIRMS_MAP_KEY -- see hotspot_import_service.py, which never passes a
    raw driver exception's text into any message constructed here.
    """


class HotspotValidationError(HotspotImportError):
    """Raised when a value about to be persisted fails length, range, or
    identity validation before it ever reaches the database (e.g. a
    string too long for its column, or a batch mixing more than one
    provider/source_dataset)."""


class HotspotPersistenceError(HotspotImportError):
    """Raised for an unexpected database failure during batch import.
    Never carries the original driver exception's raw text -- only a
    generic, safe description. The original exception remains available
    via __cause__ for internal diagnostics, never for display to a
    caller."""


class HotspotDedupConflictError(HotspotImportError):
    """Internal signal raised by HotspotRepository.add_hotspot when a
    concurrent transaction won a race on dedup_fingerprint between this
    transaction's select and its insert. Caught and handled by
    HotspotImportService -- never expected to propagate out of this
    package."""

    def __init__(self, dedup_fingerprint: str) -> None:
        super().__init__("dedup_fingerprint conflict detected during insert")
        self.dedup_fingerprint = dedup_fingerprint
