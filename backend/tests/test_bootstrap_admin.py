import traceback

import pytest

from scripts import bootstrap_admin


def test_invalid_bootstrap_does_not_disclose_password(monkeypatch):
    answers = iter(["admin@example.com", "Admin"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    monkeypatch.setattr(bootstrap_admin, "getpass", lambda _: "shortsecret")

    with pytest.raises(SystemExit) as result:
        bootstrap_admin.main()

    output = "".join(traceback.format_exception(result.value))
    assert "shortsecret" not in output
    assert "12–72 characters" in output
