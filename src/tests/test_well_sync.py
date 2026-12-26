"""Tests for data_access.contracts.well_sync.

Run from `src/`:  python3 -m unittest tests.test_well_sync -v
Needs no web3 and no network.
"""

import json
import os
import unittest

from data_access.contracts.well_sync import TRANSFER_TOPIC, sync_added_liquidity

SYNC_TOPIC = "0x0799f64221d73b73cbd5264add83444053b0d18248dc7f07af23ffba034f8ebc"
SWAP_TOPIC = "0x" + "11" * 32

BEAN = "0xBEA0005B8599265D41256905A9B3073D397812E4"
WETH = "0x82aF49447D8a07e3bd95BD0d56f35241523fBab1"
WSTETH = "0x5979D7b546E38E414F7E9822514be443A4800529"
WEETH = "0x35751007a407ca6FEFfE80b3cB397736D2cf4dbe"
WBTC = "0x2f2a2543B76A4166549F7aaB2e75Bef0aefC5B0f"
USDC = "0xaf88d065e77c8cC2239327C5EDb3A432268e5831"
USDT = "0xFd086bC7CD5C481DCC9C85ebE478A1C0b69FCbb9"

WELL_TOKENS = {
    "0xbea00aa8130acad047e137ec68693c005f8736ce": [BEAN, WETH],
    "0xbea00bbe8b5da39a3f57824a1a13ec2a8848d74f": [BEAN, WSTETH],
    "0xbea00cc9f93e9a8ac0dfdff2d64ba38eb9c2e48c": [BEAN, WEETH],
    "0xbea00dde4b34acdcb1a30442bd2b39ca8be1b09c": [BEAN, WBTC],
    "0xbea00ee04d8289aed04f92ea122a96dc76a91bd7": [BEAN, USDC],
    "0xbea00ff437ca7e8354b174339643b4d1814bed33": [BEAN, USDT],
}
WELL = "0xbea00ee04d8289aed04f92ea122a96dc76a91bd7"
OTHER = "0x" + "ab" * 20


def _receipt(name):
    with open(os.path.join(os.path.dirname(__file__), "fixtures", name)) as f:
        return json.load(f)


def _syncs(receipt):
    return [log for log in receipt["logs"] if log["topics"][0] == SYNC_TOPIC]


def _transfer(index, token, to, value):
    pad = lambda a: "0x" + "00" * 12 + a[2:].lower()
    return {"address": token, "topics": [TRANSFER_TOPIC, pad(OTHER), pad(to)], "data": "0x%064x" % value, "logIndex": index}


def _event(index, address, topic):
    return {"address": address, "topics": [topic], "data": "0x", "logIndex": index}


class RealTransactionsTest(unittest.TestCase):
    def test_sunrise_adds_no_liquidity(self):
        receipt = _receipt("season_44490_sunrise_receipt.json")
        syncs = _syncs(receipt)
        self.assertEqual({log["address"].lower() for log in syncs}, set(WELL_TOKENS))
        for log in syncs:
            well = log["address"]
            self.assertFalse(sync_added_liquidity(receipt, well, WELL_TOKENS[well.lower()], log["logIndex"]), well)

    def test_bean_to_lp_convert_adds_liquidity(self):
        receipt = _receipt("bean_to_lp_convert_receipt.json")
        added = [
            log["address"].lower()
            for log in _syncs(receipt)
            if sync_added_liquidity(receipt, log["address"], WELL_TOKENS[log["address"].lower()], log["logIndex"])
        ]
        self.assertEqual(added, [WELL])


class RulesTest(unittest.TestCase):
    def check(self, logs, index=10):
        return sync_added_liquidity({"logs": logs + [_event(index, WELL, SYNC_TOPIC)]}, WELL, [BEAN, USDC], index)

    def test_token_sent_to_the_well(self):
        self.assertTrue(self.check([_transfer(1, USDC, WELL, 5)]))

    def test_unrelated_transfers(self):
        self.assertFalse(self.check([]))
        self.assertFalse(self.check([_transfer(1, USDC, OTHER, 5)]))
        self.assertFalse(self.check([_transfer(1, WETH, WELL, 5)]))
        self.assertFalse(self.check([_transfer(1, USDC, WELL, 0)]))
        self.assertFalse(self.check([_transfer(11, USDC, WELL, 5)]))

    def test_tokens_of_an_earlier_swap_do_not_count(self):
        swap = [_transfer(1, USDC, WELL, 5), _event(2, WELL, SWAP_TOPIC)]
        self.assertFalse(self.check(swap))
        self.assertTrue(self.check(swap + [_transfer(3, BEAN, WELL, 5)]))

    def test_lp_minted_by_the_sync_itself_does_not_reset(self):
        self.assertTrue(self.check([_transfer(1, BEAN, WELL, 5), _transfer(2, WELL, OTHER, 5)]))

    def test_bytes_values_as_returned_by_web3(self):
        log = _transfer(1, USDC, WELL, 5)
        log["topics"] = [bytes.fromhex(topic[2:]) for topic in log["topics"]]
        self.assertTrue(self.check([log]))


if __name__ == "__main__":
    unittest.main()
