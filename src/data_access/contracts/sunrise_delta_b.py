"""The time-weighted deltaB a Sunrise actually used, read from the Sunrise receipt.

Beanstalk emits each Well's time-weighted deltaB in a `WellOracle` event *before*
`LibMinting.checkForMaxDeltaB` clips it to 1% of the Bean supply. Sunrise then adds the clipped
values. The subgraph's `Season.deltaB` is the sum of the raw events, so it can differ wildly from
what Sunrise used: at Season 44444 the raw sum was -1,820,026, while Sunrise used -601,854 (the Soil
it issued). At Season 44131 the raw sum was +46,079,512,079, while Sunrise used -31,973.

This module recomputes the effective deltaB the way the protocol does:
    cap = floor(BEAN.totalSupply() / 100), read at the moment of the captures
    effective = sum over Wells of clamp(raw, -cap, +cap)
The cap is applied per Well, before the Wells are added, never to the sum.

The arithmetic (`sunrise_delta_b`) is pure and has no web3 dependency, so it can be tested on its own.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional

WELL_ORACLE_TOPIC = "0x2ab2d756e544b5e9ca643a3a5fee76f2081c2b0a4d450f9775bf68a9c0b6dae4"  # WellOracle(uint32,address,int256,bytes)
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"  # Transfer(address,address,uint256)
ZERO_TOPIC = "0x" + "00" * 32
MAX_DELTA_B_DENOMINATOR = 100  # LibMinting.MAX_DELTA_B_DENOMINATOR


def _hex(value) -> str:
    """Lower-case 0x-prefixed hex of a str, bytes or HexBytes value."""
    if isinstance(value, (bytes, bytearray)):
        return "0x" + bytes(value).hex()
    value = str(value).lower()
    return value if value.startswith("0x") else "0x" + value


def _int256(word: str) -> int:
    value = int(word, 16)
    return value - (1 << 256) if value >= 1 << 255 else value


def max_delta_b(bean_supply: int) -> int:
    """LibMinting.checkForMaxDeltaB: the largest |deltaB| one Well can contribute."""
    return bean_supply // MAX_DELTA_B_DENOMINATOR


def cap_delta_b(raw: int, bean_supply: int) -> int:
    """Clip one Well's deltaB exactly as LibMinting.checkForMaxDeltaB does."""
    cap = max_delta_b(bean_supply)
    return max(-cap, min(cap, raw))


@dataclass
class WellDeltaB:
    well: str  # lower-case address
    raw: int  # WellOracle.deltaB, 6 decimals
    effective: int  # after the per-Well cap

    @property
    def clipped(self) -> bool:
        return self.raw != self.effective


@dataclass
class SunriseDeltaB:
    season: int
    bean_supply: int  # BEAN.totalSupply() when the Wells were captured
    wells: List[WellDeltaB] = field(default_factory=list)

    @property
    def cap(self) -> int:
        return max_delta_b(self.bean_supply)

    @property
    def raw_total(self) -> int:
        return sum(w.raw for w in self.wells)

    @property
    def effective_total(self) -> int:
        return sum(w.effective for w in self.wells)

    @property
    def clipped_wells(self) -> List[WellDeltaB]:
        return [w for w in self.wells if w.clipped]

    @property
    def implausible_wells(self) -> List[WellDeltaB]:
        """Wells whose raw deltaB exceeds the whole Bean supply: a failed oracle, not a measurement."""
        return [w for w in self.wells if abs(w.raw) > self.bean_supply]


def well_oracle_logs(receipt, beanstalk_addr: str) -> List[dict]:
    """The WellOracle logs of a receipt, in log order, as dicts {season, well, raw, log_index}."""
    beanstalk_addr = beanstalk_addr.lower()
    out = []
    for log in receipt["logs"]:
        topics = [_hex(t) for t in log["topics"]]
        if not topics or topics[0] != WELL_ORACLE_TOPIC or str(log["address"]).lower() != beanstalk_addr:
            continue
        data = _hex(log["data"])[2:]
        out.append(
            {
                "season": int(topics[1], 16),
                "well": "0x" + data[24:64],
                "raw": _int256(data[64:128]),
                "log_index": int(log["logIndex"]) if not isinstance(log["logIndex"], str) else int(log["logIndex"], 16),
            }
        )
    return out


def bean_supply_change(transfer_logs, before_log_index: int) -> int:
    """Net BEAN minted minus burned by `transfer_logs` with a log index below `before_log_index`."""
    change = 0
    for log in transfer_logs:
        log_index = int(log["logIndex"]) if not isinstance(log["logIndex"], str) else int(log["logIndex"], 16)
        if log_index >= before_log_index:
            continue
        topics = [_hex(t) for t in log["topics"]]
        if topics[0] != TRANSFER_TOPIC:
            continue
        value = int(_hex(log["data"])[2:66], 16)
        if topics[1] == ZERO_TOPIC:
            change += value
        elif topics[2] == ZERO_TOPIC:
            change -= value
    return change


def sunrise_delta_b(oracle_logs: List[dict], bean_supply: int) -> SunriseDeltaB:
    """Effective deltaB of a Sunrise from its WellOracle logs and the Bean supply at capture."""
    if not oracle_logs:
        raise ValueError("Sunrise receipt has no WellOracle logs")
    seasons = {log["season"] for log in oracle_logs}
    if len(seasons) != 1:
        raise ValueError(f"WellOracle logs span several Seasons: {sorted(seasons)}")
    result = SunriseDeltaB(season=seasons.pop(), bean_supply=bean_supply)
    for log in oracle_logs:
        result.wells.append(WellDeltaB(log["well"], log["raw"], cap_delta_b(log["raw"], bean_supply)))
    return result


def get_sunrise_delta_b(web3, receipt, beanstalk_addr: str, bean_addr: str) -> Optional[SunriseDeltaB]:
    """Read the Bean supply at capture from the chain and return the Sunrise's effective deltaB.

    Supply at capture = totalSupply at the end of the previous block, plus BEAN minted and minus
    BEAN burned earlier in the same block (earlier transactions, or earlier in the Sunrise
    transaction itself, e.g. a Sow bundled before `gm`). Requires state at block N-1, which any
    full node serves for a recent Sunrise.
    """
    oracle_logs = well_oracle_logs(receipt, beanstalk_addr)
    if not oracle_logs:
        return None
    block = int(receipt["blockNumber"])
    bean = web3.eth.contract(
        address=web3.to_checksum_address(bean_addr),
        abi=[
            {
                "inputs": [],
                "name": "totalSupply",
                "outputs": [{"type": "uint256"}],
                "stateMutability": "view",
                "type": "function",
            }
        ],
    )
    supply = bean.functions.totalSupply().call(block_identifier=block - 1)
    transfers = web3.eth.get_logs(
        {
            "fromBlock": block,
            "toBlock": block,
            "address": web3.to_checksum_address(bean_addr),
            "topics": [TRANSFER_TOPIC],
        }
    )
    supply += bean_supply_change(transfers, min(log["log_index"] for log in oracle_logs))
    return sunrise_delta_b(oracle_logs, supply)
