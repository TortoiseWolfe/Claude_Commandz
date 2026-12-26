"""test_secret_guard_authuser_link.py: a Gmail link's ?authuser= picks an account; it is not a secret (he-monday, 25 Dec).

Use when: you change which NAME=value pairs rule A of secret-guard reads as a literal secret. Every password and key here is made up,
and built from pieces so no scanner reads this file as a leak.
"""
import importlib.util
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "secret-guard.py"
_spec = importlib.util.spec_from_file_location("secret_guard_under_test_authuser", HOOK)
sg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sg)

LINK = "https://mail.google.com/mail/?authuser="
WHO = "jo.weaver@riverbend.test"
DRAFT = "#drafts?compose=1a2b3c4d5e6f7a8b"
PASSWORD = "Vq7r" + "Tm2x" + "Lp9s" + "Kd4w"
API_KEY = "sk_" + "live_" + "51Hq8wZr4Tn6Yb2Mc9Vx3Jd7"


@pytest.mark.parametrize("cmd", [
    f'echo "Gail: {LINK}{WHO}{DRAFT}"',
    f'echo "{LINK}{WHO}#all/1a2b2d6b6b697227 . "',
    f'new="{LINK}{WHO}{DRAFT}"',
    f"echo 'Draft: {LINK}{WHO}{DRAFT} (b) put it back'",
    f'echo "[the draft]({LINK}{WHO}{DRAFT})"',
    f'echo "{LINK}jo.weaver%40riverbend.test{DRAFT}"',
    f'echo "{LINK}0{DRAFT}"',
    f'echo "https://drive.google.com/drive/folders/abc?usp=sharing&authuser={WHO}"',
    f"python3 - <<'E'\nnew = (\"test sent: {LINK}{WHO}#all/1a2b\\n\"\n)\nE",
])
def test_a_gmail_link_is_not_a_secret(cmd):
    assert sg.find_secret(cmd) is None


@pytest.mark.parametrize("cmd", [
    "DB_PASSWORD=" + PASSWORD,
    "export STRIPE_SECRET_KEY=" + API_KEY,
    "authuser=" + PASSWORD,
    f"authuser={WHO}",  # not a link
    f'curl "{LINK}{PASSWORD}"',  # in the link, but not an account
    f'curl "{LINK}{WHO}.{PASSWORD}!x"',  # an address with more glued on
    f'curl "https://example.org/?myauthuser={PASSWORD}"',
    f'curl "https://example.org/?authuser_token={PASSWORD}"',
    f'echo "{LINK}{WHO}#password={PASSWORD}"',  # the rest of the link is still read
    f'curl "{LINK}{WHO}&token={PASSWORD}"',
    f'echo "{LINK}{WHO}{DRAFT}"; DB_PASSWORD={PASSWORD}',
    f'echo "{LINK}{API_KEY}"',
])
def test_a_made_up_password_or_key_is_still_refused(cmd):
    assert sg.find_secret(cmd) is not None
