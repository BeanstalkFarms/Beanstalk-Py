"""Tests for data_access.contracts.sunrise_delta_b.

Run from `src/`:  python3 -m unittest tests.test_sunrise_delta_b -v
Needs no web3 and no network: the RPC wrapper is exercised with a stub.
"""

import json
import os
import unittest

from data_access.contracts.sunrise_delta_b import (
    TRANSFER_TOPIC,
    ZERO_TOPIC,
    bean_supply_change,
    cap_delta_b,
    get_sunrise_delta_b,
    max_delta_b,
    sunrise_delta_b,
    well_oracle_logs,
)

BEANSTALK = "0xD1A0060ba708BC4BCD3DA6C37EFa8deDF015FB70"
BEAN = "0xBEA0005B8599265D41256905A9B3073D397812E4"
USDC_WELL = "0xbea00ee04d8289aed04f92ea122a96dc76a91bd7"
WSTETH_WELL = "0xbea00bbe8b5da39a3f57824a1a13ec2a8848d74f"
WETH_WELL = "0xbea00aa8130acad047e137ec68693c005f8736ce"

# BEAN.totalSupply() read by LibMinting.checkForMaxDeltaB during the Season 44131 Sunrise (call trace).
SUPPLY_44131 = 47_582_398_462_048

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "season_44131_sunrise_receipt.json")


def _receipt():
    with open(FIXTURE) as f:
        return json.load(f)


def _transfer(log_index, frm, to, value):
    pad = lambda a: "0x" + "00" * 12 + a[2:].lower()
    return {
        "address": BEAN,
        "topics": [TRANSFER_TOPIC, ZERO_TOPIC if frm is None else pad(frm), ZERO_TOPIC if to is None else pad(to)],
        "data": "0x%064x" % value,
        "logIndex": log_index,
    }


class CapTest(unittest.TestCase):
    def test_cap_is_floor_of_one_percent(self):
        self.assertEqual(max_delta_b(SUPPLY_44131), 475_823_984_620)
        self.assertEqual(max_delta_b(199), 1)
        self.assertEqual(max_delta_b(99), 0)

    def test_cap_is_symmetric_and_exact_at_the_boundary(self):
        cap = max_delta_b(SUPPLY_44131)
        for raw, expected in [
            (0, 0),
            (cap, cap),
            (cap + 1, cap),
            (-cap, -cap),
            (-cap - 1, -cap),
            (12_345, 12_345),
            (-12_345, -12_345),
            (46_080_522_504_022_713, cap),
            (-978_451_642_881, -cap),
        ]:
            self.assertEqual(cap_delta_b(raw, SUPPLY_44131), expected, raw)


class Season44131Test(unittest.TestCase):
    """The Sunrise that the bot reported as '+46,079,512,079 TWA deltaB'."""

    def setUp(self):
        self.logs = well_oracle_logs(_receipt(), BEANSTALK)
        self.result = sunrise_delta_b(self.logs, SUPPLY_44131)

    def test_decodes_six_wells_in_log_order(self):
        self.assertEqual([log["log_index"] for log in self.logs], [1, 2, 3, 4, 5, 6])
        self.assertEqual({log["season"] for log in self.logs}, {44131})
        raw = {log["well"]: log["raw"] for log in self.logs}
        self.assertEqual(raw[WETH_WELL], -31_973_427_817)
        self.assertEqual(raw[WSTETH_WELL], -978_451_642_881)
        self.assertEqual(raw[USDC_WELL], 46_080_522_504_022_713)

    def test_raw_sum_is_the_posted_headline(self):
        self.assertEqual(self.result.raw_total, 46_079_512_078_952_015)
        self.assertEqual(round(self.result.raw_total / 1e6), 46_079_512_079)

    def test_effective_sum_is_what_sunrise_used(self):
        self.assertEqual(self.result.effective_total, -31_973_427_817)
        # Below peg, Soil equals -deltaB at this Season (Soil event in the same receipt).
        soil_topic = "0x120fa8f6031fee45346a5c55083305b3840521c041af94971694219f7c26db8b"
        soil = [int(l["data"][2:66], 16) for l in _receipt()["logs"] if l["topics"][0] == soil_topic]
        self.assertEqual(soil, [-self.result.effective_total])

    def test_flags_the_failed_oracle_and_the_clipped_wells(self):
        self.assertEqual([w.well for w in self.result.implausible_wells], [USDC_WELL])
        self.assertEqual({w.well for w in self.result.clipped_wells}, {USDC_WELL, WSTETH_WELL})
        usdc = next(w for w in self.result.wells if w.well == USDC_WELL)
        self.assertEqual(usdc.effective, 475_823_984_620)

    def test_cap_is_per_well_not_on_the_sum(self):
        capped_sum = max(-max_delta_b(SUPPLY_44131), min(max_delta_b(SUPPLY_44131), self.result.raw_total))
        self.assertNotEqual(capped_sum, self.result.effective_total)


class SupplyAtCaptureTest(unittest.TestCase):
    def test_counts_only_mints_and_burns_before_the_captures(self):
        logs = [
            _transfer(3, None, "0x1111111111111111111111111111111111111111", 500),  # earlier mint
            _transfer(4, "0x2222222222222222222222222222222222222222", None, 200),  # earlier burn (Sow)
            _transfer(5, "0x2222222222222222222222222222222222222222", "0x3333333333333333333333333333333333333333", 7),
            _transfer(9, None, "0x1111111111111111111111111111111111111111", 10_000),  # incentive, after
        ]
        self.assertEqual(bean_supply_change(logs, before_log_index=6), 300)
        self.assertEqual(bean_supply_change(logs, before_log_index=3), 0)

    def test_rpc_wrapper_reads_previous_block_and_same_block_changes(self):
        receipt = _receipt()
        receipt["blockNumber"] = int(receipt["blockNumber"], 16)
        calls = {}

        class _Call:
            def call(self, block_identifier):
                calls["block"] = block_identifier
                return SUPPLY_44131 - 1_000

        class _Functions:
            def totalSupply(self):
                return _Call()

        class _Contract:
            functions = _Functions()

        class _Eth:
            def contract(self, address, abi):
                calls["address"] = address
                return _Contract()

            def get_logs(self, params):
                calls["logs"] = params
                # 1,000 BEAN minted earlier in the block (log index 0, before the first WellOracle at 1).
                return [_transfer(0, None, "0x1111111111111111111111111111111111111111", 1_000)]

        class _Web3:
            eth = _Eth()

            @staticmethod
            def to_checksum_address(a):
                return a

        result = get_sunrise_delta_b(_Web3(), receipt, BEANSTALK, BEAN)
        self.assertEqual(calls["block"], 532_496_737)
        self.assertEqual(calls["logs"]["fromBlock"], 532_496_738)
        self.assertEqual(result.bean_supply, SUPPLY_44131)
        self.assertEqual(result.effective_total, -31_973_427_817)


class EdgeCaseTest(unittest.TestCase):
    def test_zero_and_all_zero_wells(self):
        logs = [{"season": 1, "well": WETH_WELL, "raw": 0, "log_index": 1}]
        self.assertEqual(sunrise_delta_b(logs, 10**12).effective_total, 0)

    def test_rejects_missing_or_mixed_seasons(self):
        with self.assertRaises(ValueError):
            sunrise_delta_b([], 10**12)
        with self.assertRaises(ValueError):
            sunrise_delta_b(
                [
                    {"season": 1, "well": WETH_WELL, "raw": 1, "log_index": 1},
                    {"season": 2, "well": USDC_WELL, "raw": 1, "log_index": 2},
                ],
                10**12,
            )

    def test_ignores_logs_from_other_contracts(self):
        receipt = _receipt()
        for log in receipt["logs"]:
            log["address"] = "0x0000000000000000000000000000000000000001"
        self.assertEqual(well_oracle_logs(receipt, BEANSTALK), [])

    def test_accepts_bytes_topics_and_int_log_index(self):
        receipt = _receipt()
        for log in receipt["logs"]:
            log["topics"] = [bytes.fromhex(t[2:]) for t in log["topics"]]
            log["data"] = bytes.fromhex(log["data"][2:])
            log["logIndex"] = int(log["logIndex"], 16)
        result = sunrise_delta_b(well_oracle_logs(receipt, BEANSTALK), SUPPLY_44131)
        self.assertEqual(result.effective_total, -31_973_427_817)


if __name__ == "__main__":
    unittest.main()
