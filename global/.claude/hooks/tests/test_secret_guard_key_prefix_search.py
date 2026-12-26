"""test_secret_guard_key_prefix_search.py: a search for a line that starts with a key's prefix holds no key (harmonic-egg, 26 Dec).

Use when: you change which NAME=value pairs rule A of secret-guard reads as a literal secret. Every password and key here is made up,
and built from pieces so no scanner reads this file as a leak.
"""
import importlib.util
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "secret-guard.py"
_spec = importlib.util.spec_from_file_location("secret_guard_under_test_prefix", HOOK)
sg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sg)

NAME = "STRIPE_SECRET_KEY="
FILE = "~/.config/studio/stripe.env"
TAIL = "51Hq8wZr4Tn6Yb2Mc9Vx3Jd7"
PASSWORD = "Vq7r" + "Tm2x" + "Lp9s" + "Kd4w"


@pytest.mark.parametrize("cmd", [
    f"grep -o '^{NAME}.\\?rk_live_' {FILE}",
    f"grep -c '^{NAME}rk_live_' {FILE}",
    f"grep -c '^{NAME}sk_test_' {FILE}",
    f"grep -q \"^{NAME}.\\?pk_live_\" {FILE}",
    f"grep -c '^{NAME}\"\\?sk_test_' {FILE}",
    f"grep -c '^{NAME}rk_live_' {FILE}; echo done",
    f"python3 - <<'E'\nblock = \"grep -o '^{NAME}.\\\\?rk_live_' {FILE}\"\nE",  # the runbook text that was refused
])
def test_a_search_for_a_key_prefix_holds_no_key(cmd):
    assert sg.find_secret(cmd) is None


@pytest.mark.parametrize("cmd", [
    f"grep '^{NAME}rk_live_{TAIL}' {FILE}",  # a whole key in the pattern
    f"grep '^{NAME}.\\?rk_live_{TAIL}' {FILE}",
    f"grep '^{NAME}rk_live_{TAIL[:6]}' {FILE}",  # any part of one
    f"grep '^{NAME}{PASSWORD}' {FILE}",
    f"grep '^{NAME}.\\?{PASSWORD}' {FILE}",
    f"grep '^DB_PASSWORD={PASSWORD}' {FILE}",
    f"{NAME}rk_live_{TAIL}",
    f"{NAME}sk_live_{TAIL}",
    f"{NAME}rk_live_",  # not a search: no ^ before the name
    f"grep -c '^{NAME}rk_live_' {FILE}; DB_PASSWORD={PASSWORD}",
    f"echo 'x^{NAME}rk_live_{TAIL}'",
    # security review of c8d70a94: bash joins what is glued to the closing quote into the same word
    f"grep '^{NAME}rk_live_'{TAIL} {FILE}",
    f"grep '^{NAME}rk_live_'\"{TAIL}\" {FILE}",
    f"grep '^{NAME}rk_live_''{TAIL}' {FILE}",
    f"grep '^{NAME}rk_live_|{TAIL}' {FILE}",
    f"grep '^{NAME}rk_live_'\\\n{TAIL} {FILE}",
    f"grep \"^{NAME}rk_live_\"$'{TAIL}' {FILE}",
    f"echo x^{NAME}rk_live_",
])
def test_a_made_up_password_or_key_is_still_refused(cmd):
    assert sg.find_secret(cmd) is not None
