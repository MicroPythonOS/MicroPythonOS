"""
Unit tests for the Nostr Wallet Connect balance staying exact to the sat.

A wallet sends its balance in millisats. The ESP32's floats have about 7
digits, so dividing a large balance by 1000 as a float was some sats off.
The desktop's floats have about 16 digits; the longest balance here is too
long for those as well, so a float division fails these tests there too.

Usage:
    python3 scripts/test_runner.py tests/test_nostr_nwc_balance.py
"""

import json
import sys
import unittest

sys.path.append("apps/com_micropythonos_nostr")
from nostr_service import NostrManager

LONG_SATS = 1234567890123456789


class _FakeEvent:
    kind = None


class _BareManager(NostrManager):
    def __init__(self, balance):
        self._balance = balance
        self._last_nwc_error = None
        self._polls_since_last_event = 0
        self._nwc_balance_cb = self._got
        self._nwc_notification_cb = None
        self.got = []

    def _got(self, balance):
        self.got.append(balance)

    def _nwc_decrypt(self, event):
        return json.dumps({"result_type": "get_balance", "result": {"balance": self._balance}})


class TestNwcBalance(unittest.TestCase):
    def _sats(self, msat):
        mgr = _BareManager(msat)
        mgr._process_nwc_event(_FakeEvent())
        self.assertEqual(len(mgr.got), 1)
        return mgr.got[0]

    def test_whole_sats(self):
        for sats in (0, 1, 21, 16777217, 82023741, 2100000000000000, LONG_SATS):
            self.assertEqual(self._sats(sats * 1000), sats)

    def test_rounds_to_the_nearest_sat(self):
        for msat, sats in ((499, 0), (501, 1), (1499, 1), (1501, 2), (21400, 21), (21600, 22)):
            self.assertEqual(self._sats(msat), sats)
        self.assertEqual(self._sats(LONG_SATS * 1000 + 499), LONG_SATS)
        self.assertEqual(self._sats(LONG_SATS * 1000 + 501), LONG_SATS + 1)

    def test_half_sats_round_like_round(self):
        for msat in (500, 1500, 2500, 3500, 21500, 22500):
            self.assertEqual(self._sats(msat), round(msat / 1000))

    def test_balance_sent_as_text(self):
        self.assertEqual(self._sats("21000"), 21)


if __name__ == "__main__":
    unittest.main()
