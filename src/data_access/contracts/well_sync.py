"""Tells an LP addition through `Well.sync` from a plain update of a Well's reserves.

`sync` mints LP for whatever a Well holds above its stored reserves, and emits `Sync` in both cases. When LP is
added, one of the Well's tokens is sent to the Well first, in the same transaction (e.g. by Pipeline). When only the
reserves are updated, e.g. by each Sunrise, no token is sent, and any LP minted is rounding dust.

Has no web3 dependency, such that it can be tested without the bot's packages.
"""

TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
APPROVAL_TOPIC = "0x8c5be1e5ebec7d5bd14f71427d1e84f3dd0314c0f7b2291e5b200ac8c7c3b925"


def _hex(value) -> str:
    """Lowercase 0x-prefixed string of a str/bytes/HexBytes value."""
    if isinstance(value, str):
        return value.lower()
    return "0x" + bytes(value).hex()


def _to_int(value) -> int:
    if isinstance(value, int):
        return value
    text = _hex(value)
    return int(text, 16) if text != "0x" else 0


def sync_added_liquidity(receipt, well: str, tokens, sync_log_index: int) -> bool:
    """True if any of `tokens` was sent to `well` for the Sync at `sync_log_index` of `receipt`.

    Transfers preceding an earlier event of the same Well belong to that event (e.g. a Swap) and are not counted.
    """
    well = well.lower()
    tokens = {token.lower() for token in tokens}
    added = False
    for log in sorted(receipt["logs"], key=lambda entry: _to_int(entry["logIndex"])):
        if _to_int(log["logIndex"]) >= sync_log_index:
            break
        if len(log["topics"]) == 0:
            continue
        address = log["address"].lower()
        topic = _hex(log["topics"][0])
        if address == well and topic not in (TRANSFER_TOPIC, APPROVAL_TOPIC):
            added = False
        elif (
            address in tokens
            and topic == TRANSFER_TOPIC
            and len(log["topics"]) == 3
            and "0x" + _hex(log["topics"][2])[-40:] == well
            and _to_int(log["data"]) > 0
        ):
            added = True
    return added
