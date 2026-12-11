"""squad_1 may send as its own plus-tags (real squad mail arrives as squad_N+g13@...); nothing else widens."""

from __future__ import annotations

import pytest

from anchorline.config import is_authorised_address
from anchorline.email.inbox import keep_in_full, sender_check

PASS = {"dkim": "pass", "spf": "pass", "dmarc": "pass"}


@pytest.mark.parametrize("addr", ["squad_1@pg27.mesaschool.co", "SQUAD_1@PG27.MESASCHOOL.CO",
                                  "squad_1+g13@pg27.mesaschool.co", "squad_1+g14@pg27.mesaschool.co"])
def test_squad_address_and_its_plus_tags_accepted(addr):
    assert is_authorised_address(addr)
    assert sender_check({"from": f"Squad <{addr}>", "authentication": PASS}) == (True, "authenticated")
    assert keep_in_full(addr)


@pytest.mark.parametrize("addr", ["squad_2+g13@pg27.mesaschool.co", "squad_10@pg27.mesaschool.co",
                                  "squad_1x@pg27.mesaschool.co", "xsquad_1@pg27.mesaschool.co",
                                  "squad_1+g13@pg27.mesaschool.co.evil.com", "squad_1@mesaschool.co",
                                  "squad_1+g13@evil.com", "squad_1@pg27.mesaschool.co@evil.com", ""])
def test_everything_else_rejected(addr):
    assert not is_authorised_address(addr)
    assert sender_check({"from": addr, "authentication": PASS})[0] is False


def test_plus_tag_still_needs_aligned_dkim():
    a = "squad_1+g13@pg27.mesaschool.co"
    assert sender_check({"from": a, "authentication": {**PASS, "dkim": "unaligned"}}) == (False, "dkim_unaligned")
    assert sender_check({"from": a, "authentication": {**PASS, "spf": "fail"}}) == (False, "spf_fail")
    assert sender_check({"from": a, "authentication": None}) == (False, "no_authentication_results")
