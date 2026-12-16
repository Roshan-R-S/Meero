from pathlib import Path

from scripts.secret_scan import scan_file


def _write(tmp_path: Path, name: str, content: str) -> Path:
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return path


def test_python_generated_tokens_are_not_reported(tmp_path):
    path = _write(
        tmp_path,
        "generated.py",
        "import secrets\ntoken = secrets.token_urlsafe(32)\n",
    )

    assert scan_file(path) == []


def test_python_literal_secret_is_reported_without_echoing_value(tmp_path):
    value = "A9" + "z" * 22 + "_private"
    path = _write(tmp_path, "literal.py", f"api_key = {value!r}\n")

    findings = scan_file(path)

    assert any(name == "literal_secret_assignment" for name, _line, _preview in findings)
    assert all(value not in preview for _name, _line, preview in findings)


def test_environment_placeholder_is_not_reported(tmp_path):
    path = _write(tmp_path, ".env.example", "MEERO_API_KEY=change-this-local-key\n")

    assert scan_file(path) == []


def test_environment_literal_secret_is_reported(tmp_path):
    value = "Q7" + "v" * 22 + "-private"
    path = _write(tmp_path, ".env", f"SERVICE_TOKEN={value}\n")

    findings = scan_file(path)

    assert findings == [("literal_secret_assignment", 1, "SERVICE_TOKEN=<redacted>")]
