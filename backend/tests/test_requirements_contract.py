from pathlib import Path

REQUIREMENTS_PATH = Path(__file__).resolve().parent.parent / "requirements.txt"


def _read_requirements() -> list[str]:
    return REQUIREMENTS_PATH.read_text(encoding="utf-8").splitlines()


def test_cryptography_is_declared_in_the_authoritative_requirements_file():
    # PyMySQL needs `cryptography` to authenticate against MySQL 8.4's
    # default caching_sha2_password/sha256_password plugins -- this is
    # backend/requirements.txt, the project's one production dependency
    # file (there is no separate dev/test requirements file).
    lines = [line.strip() for line in _read_requirements()]
    assert any(line.startswith("cryptography==") for line in lines)


def test_cryptography_declaration_is_pinned_exactly_like_its_neighbors():
    lines = [line.strip() for line in _read_requirements() if line.strip()]
    for line in lines:
        assert "==" in line, f"expected an exact pin, got: {line!r}"
