#!/usr/bin/env python3
"""
SendSure — a plain-language send companion for Solana.

Most people don't lose crypto to hackers. They lose it to a paste:
the wrong address, a program address, a token account for a different
token, a fee they didn't know about. SendSure checks a send *before*
it happens and explains it the way a careful friend would:

  1. Who are you actually sending to?  (wallet / program / token
     account / mint / brand-new address — classified live on-chain)
  2. What will actually arrive?  (Token-2022 transfer-fee preview,
     fiat value via CoinGecko, one-time account-creation cost)
  3. A shareable send card (terminal + standalone HTML) with a
     Solana Pay QR code your wallet app can scan.
  4. After sending: paste the transaction signature and get a
     plain-language confirmation of what actually moved.

SendSure is READ-ONLY. It never asks for, stores, or uses a private
key or seed phrase. It cannot sign or send anything — it checks and
prepares the send; your own wallet app does the sending.

Built for the Superteam Earn x CoinGecko "Long Tail" hackathon,
Consumer Apps track. Python 3.9+, standard library only.
Prices by CoinGecko (https://www.coingecko.com).
"""

import argparse
import base64
import hashlib
import html
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation, ROUND_CEILING

VERSION = "1.0.0"
USER_AGENT = f"sendsure/{VERSION} (read-only send checker)"

# --------------------------------------------------------------------------
# Constants: well-known Solana program ids
# --------------------------------------------------------------------------

SYSTEM_PROGRAM = "11111111111111111111111111111111"
TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
ATA_PROGRAM = "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL"
LAMPORTS_PER_SOL = 1_000_000_000

KNOWN_PROGRAMS = {
    SYSTEM_PROGRAM: "the System Program (Solana itself)",
    TOKEN_PROGRAM: "the SPL Token program",
    TOKEN_2022_PROGRAM: "the Token-2022 program",
    ATA_PROGRAM: "the Associated Token Account program",
    "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr": "the Memo program",
    "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4": "the Jupiter swap program",
    "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8": "the Raydium trading program",
    "whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc": "the Orca trading program",
    "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P": "the pump.fun program",
    "metaqbxxUerdq28cj1RbAWkYQm3ybzjb6a8bt518x1s": "the Metaplex metadata program",
    "ComputeBudget111111111111111111111111111111": "the Compute Budget program",
    "AddressLookupTab1e1111111111111111111111111": "the Address Lookup Table program",
    "Stake11111111111111111111111111111111111111": "the Stake program",
    "Vote111111111111111111111111111111111111111": "the Vote program",
    "BPFLoaderUpgradeab1e11111111111111111111111": "the program loader",
    "BPFLoader2111111111111111111111111111111111": "the program loader",
}

# Token registry: symbol -> (mint, CoinGecko id, display name).
# Mints verified on-chain; CoinGecko ids verified against the live API.
# Any other token works too: paste its mint address instead of a symbol.
TOKEN_REGISTRY = {
    "SOL": (None, "solana", "Solana"),
    "USDC": ("EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "usd-coin", "USD Coin"),
    "USDT": ("Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB", "tether", "Tether USD"),
    "PYUSD": ("2b1kV6DkPAnxd5ixfnxCpjxmKwqjjaYmCZfHsFu24GXo", "paypal-usd", "PayPal USD"),
    "USDG": ("2u1tszSeqZ3qBWF3uNGPFc8TzMk2tdiwknnRMWGWjGWH", "global-dollar", "Global Dollar"),
    "BONK": ("DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263", "bonk", "Bonk"),
    "JUP": ("JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN", "jupiter-exchange-solana", "Jupiter"),
    "WIF": ("EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm", "dogwifcoin", "dogwifhat"),
    "POPCAT": ("7GCihgDB8fe6KNjn2MYtkzZcRjQy3t9GHdC8uHYmW2hr", "popcat", "Popcat"),
}
MINT_TO_SYMBOL = {v[0]: k for k, v in TOKEN_REGISTRY.items() if v[0]}

FIAT_SYMBOLS = {"USD": "$", "IDR": "Rp", "EUR": "€"}

# --------------------------------------------------------------------------
# Base58 + program-derived addresses (for associated token accounts)
# --------------------------------------------------------------------------

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def b58encode(raw: bytes) -> str:
    if not raw:
        return ""
    n = int.from_bytes(raw, "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = _B58[r] + out
    pad = len(raw) - len(raw.lstrip(b"\0"))
    return "1" * pad + out


def b58decode(text: str) -> bytes:
    n = 0
    for ch in text:
        idx = _B58.find(ch)
        if idx < 0:
            raise ValueError(f"not base58: {ch!r}")
        n = n * 58 + idx
    body = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    pad = len(text) - len(text.lstrip("1"))
    return b"\0" * pad + body


_CURVE_P = 2**255 - 19
_CURVE_D = (-121665 * pow(121666, _CURVE_P - 2, _CURVE_P)) % _CURVE_P


def _is_on_curve(raw: bytes) -> bool:
    """True if the 32 bytes decode to a valid ed25519 point."""
    y = int.from_bytes(raw, "little") & ((1 << 255) - 1)
    if y >= _CURVE_P:
        return False
    yy = (y * y) % _CURVE_P
    u = (yy - 1) % _CURVE_P
    v = (_CURVE_D * yy + 1) % _CURVE_P
    x2 = u * pow(v, _CURVE_P - 2, _CURVE_P) % _CURVE_P
    return pow(x2, (_CURVE_P - 1) // 2, _CURVE_P) in (0, 1)


def find_program_address(seeds, program_id: bytes) -> bytes:
    for bump in range(255, -1, -1):
        digest = hashlib.sha256(
            b"".join(seeds) + bytes([bump]) + program_id + b"ProgramDerivedAddress"
        ).digest()
        if not _is_on_curve(digest):
            return digest
    raise ValueError("could not derive program address")


def associated_token_address(wallet: str, mint: str, token_program: str) -> str:
    addr = find_program_address(
        [b58decode(wallet), b58decode(token_program), b58decode(mint)],
        b58decode(ATA_PROGRAM),
    )
    return b58encode(addr)


def short(addr: str) -> str:
    return f"{addr[:4]}…{addr[-4:]}" if len(addr) > 12 else addr


# --------------------------------------------------------------------------
# HTTP helpers
# --------------------------------------------------------------------------

class FetchError(Exception):
    pass


def http_get_json(url, headers=None, timeout=20):
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - surfaced as FetchError
        raise FetchError(f"{url.split('/')[2]}: {exc}") from exc


class SolanaRPC:
    """Minimal read-only JSON-RPC client with endpoint fallback.

    Free public endpoints rate-limit aggressively, so calls are kept
    few (getMultipleAccounts batches account reads into one call),
    paced, and retried against the next endpoint on failure.
    Set SOLANA_RPC_URL to use your own endpoint.
    """

    DEFAULT_ENDPOINTS = [
        "https://api.mainnet-beta.solana.com",
        "https://solana-rpc.publicnode.com",
    ]

    def __init__(self):
        custom = os.environ.get("SOLANA_RPC_URL", "").strip()
        self.endpoints = [custom] if custom else list(self.DEFAULT_ENDPOINTS)
        self._preferred = 0
        self._last_call = 0.0

    def call(self, method, params):
        last_exc = None
        order = list(range(self._preferred, len(self.endpoints))) + list(
            range(0, self._preferred)
        )
        for idx in order:
            url = self.endpoints[idx]
            for attempt in range(2):
                # pace calls a little; public endpoints 429 fast
                wait = 0.6 - (time.time() - self._last_call)
                if wait > 0:
                    time.sleep(wait)
                try:
                    req = urllib.request.Request(
                        url,
                        data=json.dumps(
                            {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
                        ).encode(),
                        headers={"Content-Type": "application/json",
                                 "User-Agent": USER_AGENT},
                    )
                    self._last_call = time.time()
                    with urllib.request.urlopen(req, timeout=25) as resp:
                        out = json.loads(resp.read().decode("utf-8"))
                    if "error" in out:
                        raise FetchError(f"RPC error: {out['error'].get('message', out['error'])}")
                    self._preferred = idx
                    return out["result"]
                except Exception as exc:  # noqa: BLE001
                    last_exc = exc
                    time.sleep(1.5 * (attempt + 1))
        raise FetchError(
            "Could not reach a Solana RPC endpoint "
            f"({', '.join(e.split('/')[2] for e in self.endpoints)}). "
            f"Last error: {last_exc}. "
            "Try again in a minute, or set SOLANA_RPC_URL to your own endpoint."
        )

    def get_multiple_accounts(self, addresses):
        result = self.call(
            "getMultipleAccounts", [addresses, {"encoding": "base64"}]
        )
        accounts = []
        for value in result["value"]:
            if value is None:
                accounts.append(None)
            else:
                accounts.append(
                    {
                        "owner": value["owner"],
                        "executable": value["executable"],
                        "lamports": value["lamports"],
                        "data": base64.b64decode(value["data"][0]),
                    }
                )
        return accounts


# --------------------------------------------------------------------------
# Prices: CoinGecko first (attribution required), DexScreener fallback
# --------------------------------------------------------------------------

def coingecko_price(cg_id=None, mint=None, fiat="USD"):
    """Return (price_in_fiat, price_usd) or (None, None).

    Keyless public endpoint by default; if COINGECKO_API_KEY is set
    (e.g. the complimentary hackathon Analyst key), the Pro endpoint
    is used and only raises rate limits. The key is read from the
    environment only — never stored or printed.
    """
    fiat = fiat.lower()
    key = os.environ.get("COINGECKO_API_KEY", "").strip()
    bases = []
    if key:
        bases.append(("https://pro-api.coingecko.com/api/v3",
                      {"x-cg-pro-api-key": key}))
    bases.append(("https://api.coingecko.com/api/v3", {}))
    for base, headers in bases:
        try:
            if cg_id:
                data = http_get_json(
                    f"{base}/simple/price?ids={cg_id}&vs_currencies=usd,{fiat}",
                    headers=headers,
                )
                row = data.get(cg_id) or {}
                if row.get("usd") is not None:
                    return row.get(fiat), row.get("usd")
            elif mint:
                data = http_get_json(
                    f"{base}/coins/solana/contract/{mint}", headers=headers
                )
                prices = (data.get("market_data") or {}).get("current_price") or {}
                if prices.get("usd") is not None:
                    return prices.get(fiat), prices.get("usd")
        except FetchError:
            continue
    return None, None


def dexscreener_price_usd(mint):
    """Fallback USD price from the deepest Solana pair, or None."""
    try:
        data = http_get_json(f"https://api.dexscreener.com/latest/dex/tokens/{mint}")
    except FetchError:
        return None, None
    pairs = [p for p in (data.get("pairs") or []) if p.get("chainId") == "solana"]
    if not pairs:
        return None, None
    best = max(pairs, key=lambda p: (p.get("liquidity") or {}).get("usd") or 0)
    try:
        return float(best["priceUsd"]), (best.get("baseToken") or {}).get("symbol")
    except (KeyError, TypeError, ValueError):
        return None, None


# --------------------------------------------------------------------------
# Token mint parsing (classic SPL + Token-2022 extensions)
# --------------------------------------------------------------------------

# Token-2022 extension type ids we explain to the user.
EXT_TRANSFER_FEE_CONFIG = 1
EXT_DEFAULT_ACCOUNT_STATE = 6
EXT_NON_TRANSFERABLE = 9
EXT_INTEREST_BEARING = 10
EXT_PERMANENT_DELEGATE = 12
EXT_TRANSFER_HOOK = 14
EXT_TOKEN_METADATA = 19


def parse_mint(account):
    """Parse a mint account dict {owner, data}. Returns dict or None."""
    if account is None:
        return None
    raw = account["data"]
    if len(raw) < 82:
        return None
    info = {
        "program": account["owner"],
        "is_token_2022": account["owner"] == TOKEN_2022_PROGRAM,
        "decimals": raw[44],
        "supply_raw": int.from_bytes(raw[36:44], "little"),
        "extensions": {},
        "transfer_fee": None,
        "non_transferable": False,
        "permanent_delegate": None,
        "transfer_hook": False,
        "default_frozen": False,
        "interest_bearing": False,
        "metadata_name": None,
        "metadata_symbol": None,
    }
    if not info["is_token_2022"] or len(raw) <= 166:
        return info
    # Token-2022 mints with extensions are padded to 165 bytes; the
    # account-type byte sits at offset 165 and TLV entries start at 166.
    off = 166
    while off + 4 <= len(raw):
        ext_type = int.from_bytes(raw[off:off + 2], "little")
        ext_len = int.from_bytes(raw[off + 2:off + 4], "little")
        if ext_type == 0 and ext_len == 0:
            break
        value = raw[off + 4:off + 4 + ext_len]
        info["extensions"][ext_type] = value
        off += 4 + ext_len

    fee_raw = info["extensions"].get(EXT_TRANSFER_FEE_CONFIG)
    if fee_raw is not None and len(fee_raw) >= 108:
        def _fee(o):
            return {
                "epoch": int.from_bytes(fee_raw[o:o + 8], "little"),
                "max_fee_raw": int.from_bytes(fee_raw[o + 8:o + 16], "little"),
                "bps": int.from_bytes(fee_raw[o + 16:o + 18], "little"),
            }
        info["transfer_fee"] = {"older": _fee(72), "newer": _fee(90)}
    info["non_transferable"] = EXT_NON_TRANSFERABLE in info["extensions"]
    delegate = info["extensions"].get(EXT_PERMANENT_DELEGATE)
    if delegate is not None and len(delegate) >= 32 and any(delegate[:32]):
        info["permanent_delegate"] = b58encode(delegate[:32])
    info["transfer_hook"] = EXT_TRANSFER_HOOK in info["extensions"]
    state = info["extensions"].get(EXT_DEFAULT_ACCOUNT_STATE)
    if state:
        info["default_frozen"] = state[0] == 2
    info["interest_bearing"] = EXT_INTEREST_BEARING in info["extensions"]
    meta = info["extensions"].get(EXT_TOKEN_METADATA)
    if meta is not None and len(meta) > 64:
        # update_authority(32) + mint(32) + name(len u32 + utf8) + symbol(...)
        try:
            pos = 64
            for field in ("metadata_name", "metadata_symbol"):
                size = int.from_bytes(meta[pos:pos + 4], "little")
                pos += 4
                info[field] = meta[pos:pos + size].decode("utf-8", "replace")
                pos += size
        except Exception:  # noqa: BLE001 - metadata is decoration only
            pass
    return info


def active_transfer_fee(mint_info, current_epoch):
    """The fee schedule in force now: (bps, max_fee_raw) or None."""
    cfg = mint_info.get("transfer_fee") if mint_info else None
    if not cfg:
        return None
    newer, older = cfg["newer"], cfg["older"]
    chosen = newer if newer["epoch"] <= current_epoch else older
    return chosen["bps"], chosen["max_fee_raw"]


def transfer_fee_raw(amount_raw, bps, max_fee_raw):
    """Token-2022 fee: ceil(amount * bps / 10000), capped at max fee."""
    if bps == 0 or amount_raw == 0:
        return 0
    fee = -(-amount_raw * bps // 10000)  # ceil
    return min(fee, max_fee_raw)


def parse_token_account(account):
    """Parse a token account's mint/owner/amount/state, or None."""
    if account is None:
        return None
    raw = account["data"]
    if len(raw) < 165:
        return None
    return {
        "mint": b58encode(raw[0:32]),
        "owner": b58encode(raw[32:64]),
        "amount_raw": int.from_bytes(raw[64:72], "little"),
        "state": raw[108],  # 0 uninitialized, 1 initialized, 2 frozen
    }


# --------------------------------------------------------------------------
# QR code encoder (byte mode, error-correction level M, versions 1-10)
#
# Implemented from the QR specification (ISO/IEC 18004) in pure Python
# so SendSure stays dependency-free. Verified during development by
# decoding the output with a reference QR decoder (zxing-cpp) across
# versions 1-10, including full-capacity payloads.
# --------------------------------------------------------------------------

_QR_EC_M = {  # version -> (ec codewords per block, [(blocks, data cw each)])
    1: (10, [(1, 16)]),
    2: (16, [(1, 28)]),
    3: (26, [(1, 44)]),
    4: (18, [(2, 32)]),
    5: (24, [(2, 43)]),
    6: (16, [(4, 27)]),
    7: (18, [(4, 31)]),
    8: (22, [(2, 38), (2, 39)]),
    9: (22, [(3, 36), (2, 37)]),
    10: (26, [(4, 43), (1, 44)]),
}
_QR_REMAINDER_BITS = {1: 0, 2: 7, 3: 7, 4: 7, 5: 7, 6: 7, 7: 0, 8: 0, 9: 0, 10: 0}
_QR_ALIGNMENT = {
    1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34],
    7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50],
}

_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a, b):
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree):
    poly = [1]
    for i in range(degree):
        poly = _poly_mul(poly, [1, _GF_EXP[i]])
    return poly


def _poly_mul(p, q):
    out = [0] * (len(p) + len(q) - 1)
    for i, a in enumerate(p):
        for j, b in enumerate(q):
            out[i + j] ^= _gf_mul(a, b)
    return out


def _rs_encode(data, ec_len):
    gen = _rs_generator(ec_len)
    result = [0] * ec_len
    for byte in data:
        factor = byte ^ result.pop(0)
        result.append(0)
        for i in range(ec_len):
            result[i] ^= _gf_mul(gen[i + 1], factor)
    return result


def _qr_data_codewords(payload: bytes, version: int):
    ec_len, groups = _QR_EC_M[version]
    total_data = sum(count * size for count, size in groups)
    bits = []

    def push(value, length):
        for i in range(length - 1, -1, -1):
            bits.append((value >> i) & 1)

    push(0b0100, 4)  # byte mode
    push(len(payload), 8 if version <= 9 else 16)
    for byte in payload:
        push(byte, 8)
    capacity = total_data * 8
    bits.extend([0] * min(4, capacity - len(bits)))  # terminator
    while len(bits) % 8:
        bits.append(0)
    pad = [0xEC, 0x11]
    i = 0
    while len(bits) < capacity:
        push(pad[i % 2], 8)
        i += 1
    codewords = []
    for i in range(0, len(bits), 8):
        byte = 0
        for bit in bits[i:i + 8]:
            byte = (byte << 1) | bit
        codewords.append(byte)
    return codewords


def _qr_final_bits(payload: bytes, version: int):
    ec_len, groups = _QR_EC_M[version]
    data = _qr_data_codewords(payload, version)
    blocks, pos = [], 0
    for count, size in groups:
        for _ in range(count):
            block = data[pos:pos + size]
            pos += size
            blocks.append((block, _rs_encode(block, ec_len)))
    out = []
    for i in range(max(len(b) for b, _ in blocks)):
        for block, _ in blocks:
            if i < len(block):
                out.append(block[i])
    for i in range(ec_len):
        for _, ec in blocks:
            out.append(ec[i])
    bits = []
    for byte in out:
        for i in range(7, -1, -1):
            bits.append((byte >> i) & 1)
    bits.extend([0] * _QR_REMAINDER_BITS[version])
    return bits


def _qr_format_bits(mask: int) -> int:
    data = (0b00 << 3) | mask  # EC level M indicator = 00
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    return ((data << 10) | rem) ^ 0x5412


def _qr_version_bits(version: int) -> int:
    rem = version
    for _ in range(12):
        rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
    return (version << 12) | rem


def _qr_mask_bit(mask, row, col):
    if mask == 0:
        return (row + col) % 2 == 0
    if mask == 1:
        return row % 2 == 0
    if mask == 2:
        return col % 3 == 0
    if mask == 3:
        return (row + col) % 3 == 0
    if mask == 4:
        return (row // 2 + col // 3) % 2 == 0
    if mask == 5:
        return (row * col) % 2 + (row * col) % 3 == 0
    if mask == 6:
        return ((row * col) % 2 + (row * col) % 3) % 2 == 0
    return ((row + col) % 2 + (row * col) % 3) % 2 == 0


def _qr_penalty(grid, size):
    penalty = 0
    lines = list(grid) + [[grid[r][c] for r in range(size)] for c in range(size)]
    # Rule 1: runs of >=5 same-colour modules
    for line in lines:
        run_color, run_len = line[0], 1
        for cell in line[1:]:
            if cell == run_color:
                run_len += 1
            else:
                if run_len >= 5:
                    penalty += 3 + (run_len - 5)
                run_color, run_len = cell, 1
        if run_len >= 5:
            penalty += 3 + (run_len - 5)
    # Rule 2: 2x2 blocks
    for r in range(size - 1):
        for c in range(size - 1):
            if grid[r][c] == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1]:
                penalty += 3
    # Rule 3: finder-like patterns with a 4-module light run beside them
    patterns = ([1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0],
                [0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1])
    for line in lines:
        for i in range(size - 10):
            if line[i:i + 11] in patterns:
                penalty += 40
    # Rule 4: dark-module proportion
    dark = sum(sum(row) for row in grid)
    total = size * size
    k = (abs(dark * 20 - total * 10) + total - 1) // total - 1
    penalty += max(k, 0) * 10
    return penalty


def qr_matrix(text: str):
    """Encode text as a QR matrix (list of rows of 0/1), EC level M."""
    payload = text.encode("utf-8")
    version = None
    for v in range(1, 11):
        ec_len, groups = _QR_EC_M[v]
        total_data = sum(count * size for count, size in groups)
        header_bits = 4 + (8 if v <= 9 else 16)
        if header_bits + len(payload) * 8 <= total_data * 8:
            version = v
            break
    if version is None:
        raise ValueError("text too long for QR version 10-M")
    size = version * 4 + 17
    grid = [[0] * size for _ in range(size)]
    function = [[False] * size for _ in range(size)]

    def set_fn(row, col, value):
        if 0 <= row < size and 0 <= col < size:
            grid[row][col] = value
            function[row][col] = True

    # Finder patterns + separators
    for top, left in ((0, 0), (0, size - 7), (size - 7, 0)):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if not (0 <= r < size and 0 <= c < size):
                    continue
                if dr in (-1, 7) or dc in (-1, 7):
                    set_fn(r, c, 0)
                elif dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4):
                    set_fn(r, c, 1)
                else:
                    set_fn(r, c, 0)
    # Timing patterns
    for i in range(8, size - 8):
        set_fn(6, i, 1 if i % 2 == 0 else 0)
        set_fn(i, 6, 1 if i % 2 == 0 else 0)
    # Alignment patterns (skip only the three finder-corner positions;
    # patterns centred on a timing line are still drawn)
    centers = _QR_ALIGNMENT[version]
    for r in centers:
        for c in centers:
            if (r, c) in ((centers[0], centers[0]),
                          (centers[0], centers[-1]),
                          (centers[-1], centers[0])):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    set_fn(r + dr, c + dc,
                           1 if max(abs(dr), abs(dc)) != 1 else 0)
    # Reserve format-information areas (filled after mask choice)
    for i in range(9):
        if not function[8][i]:
            set_fn(8, i, 0)
        if not function[i][8]:
            set_fn(i, 8, 0)
    for i in range(8):
        set_fn(8, size - 1 - i, 0)
        set_fn(size - 1 - i, 8, 0)
    set_fn(size - 8, 8, 1)  # dark module
    # Version information (versions >= 7)
    if version >= 7:
        vbits = _qr_version_bits(version)
        for i in range(18):
            bit = (vbits >> i) & 1
            set_fn(i // 3, size - 11 + i % 3, bit)
            set_fn(size - 11 + i % 3, i // 3, bit)

    # Place data bits in the zigzag, then try every mask
    bits = _qr_final_bits(payload, version)
    positions = []
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for c in (col, col - 1):
                if not function[r][c]:
                    positions.append((r, c))
        upward = not upward
        col -= 2
    for (r, c), bit in zip(positions, bits):
        grid[r][c] = bit

    def apply_format(mask):
        fbits = _qr_format_bits(mask)
        # First copy: around the top-left finder
        coords1 = ([(8, i) for i in range(6)] + [(8, 7), (8, 8), (7, 8)]
                   + [(i, 8) for i in range(5, -1, -1)])
        # Second copy: split along the other two finders
        coords2 = ([(size - 1 - i, 8) for i in range(7)]
                   + [(8, size - 8 + i) for i in range(8)])
        for i, (r, c) in enumerate(coords1):
            grid[r][c] = (fbits >> (14 - i)) & 1
        for i, (r, c) in enumerate(coords2):
            grid[r][c] = (fbits >> (14 - i)) & 1
        grid[size - 8][8] = 1  # dark module (part of second copy area)

    best = None
    for mask in range(8):
        trial = [row[:] for row in grid]
        for r in range(size):
            for c in range(size):
                if not function[r][c] and _qr_mask_bit(mask, r, c):
                    trial[r][c] ^= 1
        saved = grid
        grid = trial
        apply_format(mask)
        score = _qr_penalty(grid, size)
        if best is None or score < best[0]:
            best = (score, [row[:] for row in grid])
        grid = saved
    return best[1]


def qr_svg(text: str, module_px=8, quiet=4) -> str:
    """Render a QR code as a standalone inline SVG string."""
    matrix = qr_matrix(text)
    size = len(matrix)
    dim = (size + quiet * 2) * module_px
    path = []
    for r, row in enumerate(matrix):
        c = 0
        while c < size:
            if row[c]:
                start = c
                while c < size and row[c]:
                    c += 1
                x = (start + quiet) * module_px
                y = (r + quiet) * module_px
                w = (c - start) * module_px
                path.append(f"M{x} {y}h{w}v{module_px}h{-w}z")
            else:
                c += 1
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{dim}" height="{dim}" '
        f'viewBox="0 0 {dim} {dim}" role="img" aria-label="Solana Pay QR code">'
        f'<rect width="{dim}" height="{dim}" fill="#ffffff"/>'
        f'<path d="{"".join(path)}" fill="#111111"/></svg>'
    )


# --------------------------------------------------------------------------
# Formatting helpers
# --------------------------------------------------------------------------

def fmt_amount(value: Decimal, max_dp=6) -> str:
    """Human number: thousands separators, trimmed trailing zeros."""
    text = f"{value:,.{max_dp}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text if text else "0"


def fmt_fiat(value, fiat="USD") -> str:
    if value is None:
        return ""
    symbol = FIAT_SYMBOLS.get(fiat.upper(), fiat.upper() + " ")
    dec = Decimal(str(value))
    if fiat.upper() == "IDR":
        # Indonesian convention: dot thousands separator, no decimals
        whole = int(dec.to_integral_value())
        return f"{symbol}{whole:,}".replace(",", ".")
    if abs(dec) < Decimal("0.01") and dec != 0:
        return f"{symbol}{fmt_amount(dec, 4)}"
    return f"{symbol}{fmt_amount(dec, 2)}"


def raw_to_ui(raw: int, decimals: int) -> Decimal:
    return Decimal(raw) / (Decimal(10) ** decimals)


# --------------------------------------------------------------------------
# The check: classify the recipient, preview what arrives
# --------------------------------------------------------------------------

STOP, CAREFUL, INFO = "stop", "careful", "info"


class SendCheck:
    def __init__(self):
        self.recipient = ""
        self.recipient_kind = ""       # wallet/program/token-account/mint/new/...
        self.recipient_label = ""      # plain-language description
        self.symbol = ""
        self.token_name = ""
        self.mint = None               # None = native SOL
        self.decimals = 9
        self.amount = Decimal(0)       # token units being sent (gross)
        self.fee_amount = Decimal(0)   # token units taken by transfer fee
        self.net_amount = Decimal(0)   # token units that arrive
        self.fiat = "USD"
        self.price_fiat = None         # per token
        self.price_source = None       # "CoinGecko" / "DexScreener"
        self.warnings = []             # [(level, text)]
        self.notes = []                # plain facts worth showing
        self.solana_pay_url = None
        self.checked_at = datetime.now(timezone.utc)

    @property
    def verdict(self):
        levels = {level for level, _ in self.warnings}
        if STOP in levels:
            return STOP
        if CAREFUL in levels:
            return CAREFUL
        return "clear"

    def warn(self, level, text):
        self.warnings.append((level, text))


def validate_address(text):
    """Return (address, error_message). Exactly one is set."""
    text = text.strip()
    if text.lower().startswith("0x"):
        return None, ("That looks like an Ethereum-style address (it starts "
                      "with 0x). Solana addresses don't look like that — "
                      "ask the recipient for their Solana address.")
    try:
        raw = b58decode(text)
    except ValueError:
        return None, ("That address contains characters Solana addresses "
                      "never use. Check for a copy-paste mistake.")
    if len(raw) == 64:
        return None, ("That looks like a transaction signature, not an "
                      "address. To see what that transaction did, run:\n"
                      f"  python3 sendsure.py confirm {text}")
    if len(raw) != 32:
        return None, (f"That doesn't decode to a Solana address "
                      f"({len(raw)} bytes; addresses are 32). "
                      "Check for missing or extra characters.")
    return text, None


def run_check(rpc, recipient, symbol, mint, cg_id, token_name,
              amount, fiat):
    """amount: Decimal in token units (gross). Returns SendCheck."""
    check = SendCheck()
    check.recipient = recipient
    check.symbol = symbol
    check.token_name = token_name
    check.mint = mint
    check.amount = amount
    check.fiat = fiat

    # One batched account read: recipient + mint (if token send).
    to_fetch = [recipient] + ([mint] if mint else [])
    accounts = rpc.get_multiple_accounts(to_fetch)
    recip_acct = accounts[0]
    mint_acct = accounts[1] if mint else None

    mint_info = None
    if mint:
        if mint_acct is None or mint_acct["owner"] not in (TOKEN_PROGRAM, TOKEN_2022_PROGRAM):
            raise FetchError(
                f"{short(mint)} is not a token mint on Solana mainnet. "
                "Check the mint address, or use a symbol like USDC."
            )
        mint_info = parse_mint(mint_acct)
        check.decimals = mint_info["decimals"]
        if mint_info.get("metadata_symbol") and symbol == short(mint):
            check.symbol = mint_info["metadata_symbol"]
        if mint_info.get("metadata_name") and not token_name:
            check.token_name = mint_info["metadata_name"]
        symbol = check.symbol  # warnings below use the resolved symbol

    amount_raw = int((amount * (Decimal(10) ** check.decimals)).to_integral_value(
        rounding=ROUND_CEILING))
    if Decimal(amount_raw) != amount * (Decimal(10) ** check.decimals):
        check.warn(CAREFUL,
                   f"{fmt_amount(amount)} {symbol} has more decimal places "
                   f"than this token supports ({check.decimals}); your wallet "
                   "will round it.")

    # --- Who are you sending to? -------------------------------------
    ata_address = None
    if recip_acct is None:
        check.recipient_kind = "new"
        check.recipient_label = "a brand-new address (never used before)"
        check.warn(CAREFUL,
                   "This address has never been used on Solana. That can be "
                   "completely fine — everyone's first receive looks like "
                   "this — but it also means a typo would send your money "
                   "to nobody. Compare every character with the address "
                   "the recipient gave you.")
        if mint:
            ata_address = associated_token_address(
                recipient, mint, mint_info["program"])
    elif recip_acct["executable"] or recipient in KNOWN_PROGRAMS:
        check.recipient_kind = "program"
        name = KNOWN_PROGRAMS.get(recipient, "a Solana program")
        check.recipient_label = name
        check.warn(STOP,
                   f"STOP — this is {name}, not a person's wallet. Money "
                   "sent to a program address is usually gone for good. "
                   "You almost certainly pasted the wrong address.")
    elif recip_acct["owner"] in (TOKEN_PROGRAM, TOKEN_2022_PROGRAM):
        raw = recip_acct["data"]
        is_mint = (len(raw) == 82) or (
            recip_acct["owner"] == TOKEN_2022_PROGRAM
            and len(raw) > 165 and raw[165] == 1)
        if is_mint:
            check.recipient_kind = "mint"
            which = MINT_TO_SYMBOL.get(recipient, "a token")
            check.recipient_label = f"the {which} token itself (its mint)"
            check.warn(STOP,
                       "STOP — this address IS the token itself, not a "
                       "person. Sending here destroys the money. Ask the "
                       "recipient for their wallet address instead.")
        elif len(raw) >= 165:
            ta = parse_token_account(recip_acct)
            check.recipient_kind = "token-account"
            held = MINT_TO_SYMBOL.get(ta["mint"], short(ta["mint"]))
            check.recipient_label = (
                f"a {held} token account belonging to wallet {short(ta['owner'])}")
            if mint is None:
                check.warn(STOP,
                           "STOP — this is a token account, not a wallet. "
                           "SOL sent here gets stuck inside it. Send SOL to "
                           f"the owner's wallet instead: {ta['owner']}")
            elif ta["mint"] != mint:
                check.warn(STOP,
                           f"STOP — this account can only hold {held}, but "
                           f"you're sending {symbol}. Your wallet would "
                           "probably reject it, but don't risk it. Send to "
                           f"the owner's wallet instead: {ta['owner']}")
            else:
                check.warn(CAREFUL,
                           f"This is a {held} token account, not the wallet "
                           "itself. The money will arrive, but the usual "
                           "address to share is the wallet: "
                           f"{ta['owner']} — double-check this is really "
                           "where they want it.")
                if ta["state"] == 2:
                    check.warn(STOP,
                               "STOP — this token account is frozen by the "
                               "token issuer. It cannot receive anything.")
        else:
            check.recipient_kind = "token-program-account"
            check.recipient_label = "an account owned by the token program"
            check.warn(CAREFUL,
                       "This isn't a normal wallet — it's an account owned "
                       "by the token program. Confirm with the recipient "
                       "before sending.")
    elif recip_acct["owner"] == SYSTEM_PROGRAM:
        check.recipient_kind = "wallet"
        check.recipient_label = "a normal Solana wallet"
        if mint:
            ata_address = associated_token_address(
                recipient, mint, mint_info["program"])
    else:
        owner_name = KNOWN_PROGRAMS.get(recip_acct["owner"])
        check.recipient_kind = "program-owned"
        check.recipient_label = (
            f"an account controlled by {owner_name}" if owner_name
            else "an account controlled by a program")
        check.warn(STOP,
                   "STOP — this address is controlled by a program"
                   + (f" ({owner_name})" if owner_name else "")
                   + ", not by a person. Money sent here may be locked "
                   "or lost. If someone gave you this address, ask them "
                   "to double-check it.")

    # --- Recipient's token account (first-receive cost) ---------------
    if ata_address:
        ata_acct = rpc.get_multiple_accounts([ata_address])[0]
        if ata_acct is None:
            rent = rpc.call("getMinimumBalanceForRentExemption", [165])
            rent_sol = raw_to_ui(rent, 9)
            check.notes.append(
                f"First time receiving {symbol}: this wallet doesn't have a "
                f"{symbol} account yet, so your wallet will create one. "
                f"That costs a one-time ~{fmt_amount(rent_sol, 6)} SOL "
                "account deposit on top of the send — normal, and only "
                "the first time.")
            if mint_info and mint_info["default_frozen"]:
                check.warn(CAREFUL,
                           f"New {symbol} accounts start frozen by the "
                           "issuer and must be unfrozen before the money "
                           "can move. The recipient may need to contact "
                           "the issuer.")
        else:
            ta = parse_token_account(ata_acct)
            if ta and ta["state"] == 2:
                check.warn(STOP,
                           f"STOP — the recipient's {symbol} account is "
                           "frozen by the token issuer. It cannot receive "
                           "anything right now.")
            else:
                check.notes.append(
                    f"This wallet already holds {symbol} — no account-"
                    "creation cost.")

    # --- SOL-to-new-account minimum ------------------------------------
    if mint is None and check.recipient_kind == "new":
        rent0 = rpc.call("getMinimumBalanceForRentExemption", [0])
        min_sol = raw_to_ui(rent0, 9)
        if amount < min_sol:
            check.warn(STOP,
                       f"STOP — {fmt_amount(amount)} SOL is too small to "
                       f"open a brand-new account (minimum "
                       f"{fmt_amount(min_sol, 6)} SOL). The transfer would "
                       "fail. Send at least the minimum, or check the "
                       "address again.")

    # --- What will actually arrive? ------------------------------------
    check.net_amount = amount
    if mint_info is not None:
        if mint_info["non_transferable"]:
            check.warn(STOP,
                       f"STOP — {symbol} is a non-transferable token. It "
                       "cannot be sent from wallet to wallet at all.")
        fee_cfg = mint_info.get("transfer_fee")
        if fee_cfg:
            epoch = rpc.call("getEpochInfo", [])["epoch"]
            bps, max_fee_raw = active_transfer_fee(mint_info, epoch)
            fee_raw = transfer_fee_raw(amount_raw, bps, max_fee_raw)
            check.fee_amount = raw_to_ui(fee_raw, check.decimals)
            check.net_amount = amount - check.fee_amount
            if bps > 0:
                pct = fmt_amount(Decimal(bps) / 100, 2)
                check.warn(CAREFUL,
                           f"This token takes a {pct}% fee on every "
                           f"transfer. You send {fmt_amount(amount)} "
                           f"{symbol}, the fee is "
                           f"{fmt_amount(check.fee_amount)} {symbol}, and "
                           f"{fmt_amount(check.net_amount)} {symbol} "
                           "actually arrives. Make sure that's the deal "
                           "you meant.")
            else:
                check.notes.append(
                    "This token has a transfer-fee setting, but it's "
                    "currently 0% — the full amount arrives.")
        else:
            check.notes.append(
                f"No transfer fee on {symbol} — the full amount arrives.")
        if mint_info["permanent_delegate"]:
            check.warn(CAREFUL,
                       f"The issuer of {symbol} keeps a permanent right to "
                       "move this token out of any account (a "
                       "\"permanent delegate\"). Regulated stablecoins do "
                       "this for compliance; just know the power exists.")
        if mint_info["transfer_hook"]:
            check.notes.append(
                f"{symbol} runs extra issuer code on every transfer (a "
                "\"transfer hook\"). Some wallets and exchanges don't "
                "support that yet — if the recipient plans to deposit "
                "it somewhere, they should check first.")
        if mint_info["interest_bearing"]:
            check.notes.append(
                f"{symbol} is interest-bearing: balances grow over time, "
                "so the received amount's displayed value will drift "
                "upwards.")

    # --- Fiat value ------------------------------------------------------
    price_fiat, price_usd = coingecko_price(cg_id=cg_id, mint=mint, fiat=fiat)
    if price_usd is not None:
        check.price_source = "CoinGecko"
        check.price_fiat = price_fiat if price_fiat is not None else (
            price_usd if fiat == "USD" else None)
    elif mint:
        usd, _sym = dexscreener_price_usd(mint)
        if usd is not None:
            check.price_source = "DexScreener"
            check.price_fiat = usd if fiat == "USD" else None
            if fiat != "USD":
                check.notes.append(
                    "Only a USD price was available for this token, so "
                    f"values are shown in USD, not {fiat}.")

    # --- Solana Pay link (never for a STOP verdict) ----------------------
    if check.verdict != STOP:
        plain_amount = format(amount.normalize(), "f")
        params = {"amount": plain_amount}
        if mint:
            params["spl-token"] = mint
        params["label"] = "SendSure"
        params["message"] = f"Sending {fmt_amount(amount)} {symbol}"
        query = urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
        url = f"solana:{recipient}?{query}"
        if len(url) > 200:  # keep the QR comfortably scannable
            params.pop("message")
            query = urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
            url = f"solana:{recipient}?{query}"
        check.solana_pay_url = url

    return check


def fiat_value(check, token_amount):
    if check.price_fiat is None:
        return None
    return float(token_amount) * check.price_fiat


# --------------------------------------------------------------------------
# Rendering: terminal card + standalone HTML card
# --------------------------------------------------------------------------

VERDICT_HEADLINES = {
    "clear": "Looks good — this send checks out.",
    CAREFUL: "You can send this, but read the notes first.",
    STOP: "Do not send. Something is wrong with this address.",
}
VERDICT_ICONS = {"clear": "✓", CAREFUL: "!", STOP: "✕"}
LEVEL_ICONS = {STOP: "✕", CAREFUL: "!", INFO: "i"}


def _wrap(text, width, indent=""):
    words, lines, current = text.split(), [], indent
    for word in words:
        if len(current) + len(word) + 1 > width and current.strip():
            lines.append(current)
            current = indent + word
        else:
            current = current + (" " if current.strip() else "") + word
    if current.strip():
        lines.append(current)
    return lines


def render_terminal(check: SendCheck, use_color=False) -> str:
    width = 68
    verdict = check.verdict
    colors = {"clear": "\033[32m", CAREFUL: "\033[33m", STOP: "\033[31m"}
    bold, reset = ("\033[1m", "\033[0m") if use_color else ("", "")
    vc = colors[verdict] if use_color else ""
    out = []
    bar = "─" * width
    out.append(bar)
    out.append(f"  SendSure — check before you send")
    out.append(bar)
    out.append(f"  {vc}{bold}{VERDICT_ICONS[verdict]}  {VERDICT_HEADLINES[verdict]}{reset}")
    out.append("")
    out.append(f"  To:        {check.recipient}")
    out.append(f"             ({check.recipient_label})")
    token_desc = check.symbol + (f" — {check.token_name}" if check.token_name else "")
    out.append(f"  Token:     {token_desc}")
    gross_fiat = fiat_value(check, check.amount)
    gross_line = f"  You send:  {fmt_amount(check.amount)} {check.symbol}"
    if gross_fiat is not None:
        gross_line += f"   ≈ {fmt_fiat(gross_fiat, check.fiat)}"
    out.append(gross_line)
    if verdict == STOP:
        out.append("  Arrives:   — do not send (see below)")
    elif check.fee_amount > 0:
        out.append(f"  Fee:       {fmt_amount(check.fee_amount)} {check.symbol} "
                   "(taken by the token itself)")
        net_fiat = fiat_value(check, check.net_amount)
        net_line = f"  Arrives:   {fmt_amount(check.net_amount)} {check.symbol}"
        if net_fiat is not None:
            net_line += f"   ≈ {fmt_fiat(net_fiat, check.fiat)}"
        out.append(net_line)
    else:
        out.append(f"  Arrives:   {fmt_amount(check.net_amount)} {check.symbol} "
                   "(full amount)")
    out.append("")
    for level, text in check.warnings:
        icon = LEVEL_ICONS[level]
        color = colors[level] if use_color else ""
        lines = _wrap(text, width - 6, indent="     ")
        out.append(f"  {color}{bold}{icon}{reset}  {lines[0].strip()}")
        out.extend(lines[1:])
        out.append("")
    for note in check.notes:
        lines = _wrap(note, width - 6, indent="     ")
        out.append(f"  i  {lines[0].strip()}")
        out.extend(lines[1:])
        out.append("")
    if check.solana_pay_url:
        out.append("  Solana Pay link (open it in a Solana wallet app, or")
        out.append("  scan the QR code on the HTML card):")
        out.extend(_wrap(check.solana_pay_url, width - 4, indent="    "))
        out.append("")
    elif verdict == STOP:
        out.append("  SendSure won't make a payment link or QR code for a")
        out.append("  dangerous address. Fix the address and check again.")
        out.append("")
    stamp = check.checked_at.strftime("%d %b %Y %H:%M UTC")
    footer = f"Checked {stamp} · read-only: SendSure cannot move money"
    if check.price_source == "CoinGecko":
        footer += " · Prices by CoinGecko"
    elif check.price_source:
        footer += f" · Price via {check.price_source}"
    out.append(f"  {footer}")
    out.append(bar)
    return "\n".join(out)


def render_html_card(check: SendCheck) -> str:
    verdict = check.verdict
    palette = {
        "clear": ("#0b7a55", "#e6f4ee", "✓"),
        CAREFUL: ("#9a6a00", "#fdf3d7", "!"),
        STOP: ("#b3261e", "#fdecea", "✕"),
    }
    accent, banner_bg, icon = palette[verdict]
    esc = html.escape
    gross_fiat = fiat_value(check, check.amount)
    net_fiat = fiat_value(check, check.net_amount)

    def fiat_span(value):
        if value is None:
            return ""
        return f' <span class="fiat">≈ {esc(fmt_fiat(value, check.fiat))}</span>'

    rows = [
        ("To", f'<span class="addr">{esc(check.recipient)}</span>'
               f'<div class="sub">{esc(check.recipient_label)}</div>'),
        ("Token", esc(check.symbol)
                  + (f' <span class="sub">— {esc(check.token_name)}</span>'
                     if check.token_name else "")),
        ("You send", f"{esc(fmt_amount(check.amount))} {esc(check.symbol)}"
                     + fiat_span(gross_fiat)),
    ]
    if check.fee_amount > 0:
        rows.append(("Token fee",
                     f"{esc(fmt_amount(check.fee_amount))} {esc(check.symbol)}"))
    if verdict == STOP:
        rows.append(("They receive", "— do not send"))
    else:
        rows.append(("They receive",
                     f"<strong>{esc(fmt_amount(check.net_amount))} "
                     f"{esc(check.symbol)}</strong>" + fiat_span(net_fiat)))
    rows_html = "\n".join(
        f'<div class="row"><div class="k">{esc(k)}</div>'
        f'<div class="v">{v}</div></div>' for k, v in rows)

    warnings_html = ""
    for level, text in check.warnings:
        color = {"stop": "#b3261e", "careful": "#9a6a00", "info": "#555"}[level]
        warnings_html += (
            f'<div class="warn" style="border-left-color:{color}">'
            f'<span class="warn-icon" style="color:{color}">'
            f'{LEVEL_ICONS[level]}</span><p>{esc(text)}</p></div>')
    notes_html = "".join(
        f'<div class="note"><span class="warn-icon">i</span><p>{esc(n)}</p></div>'
        for n in check.notes)

    if check.solana_pay_url:
        qr_block = f"""
    <div class="qr">{qr_svg(check.solana_pay_url, module_px=7)}</div>
    <p class="qr-caption">Scan with a Solana wallet app to send exactly this.<br>
    Or open the link: <a href="{esc(check.solana_pay_url)}">{esc(check.solana_pay_url)}</a></p>"""
    else:
        qr_block = """
    <div class="no-qr">✕</div>
    <p class="qr-caption">No payment QR code for a dangerous address.<br>
    Fix the address and run SendSure again.</p>"""

    stamp = check.checked_at.strftime("%d %b %Y %H:%M UTC")
    attribution = ""
    if check.price_source == "CoinGecko":
        attribution = ' · Prices by <a href="https://www.coingecko.com">CoinGecko</a>'
    elif check.price_source:
        attribution = f" · Price via {esc(check.price_source)}"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SendSure — {esc(fmt_amount(check.amount))} {esc(check.symbol)} to {esc(short(check.recipient))}</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; padding: 24px 16px; background: #f4f5f3;
         font-family: -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
         color: #1a1d1a; }}
  .card {{ max-width: 460px; margin: 0 auto; background: #fff; border-radius: 20px;
           box-shadow: 0 8px 32px rgba(0,0,0,.10); overflow: hidden; }}
  .head {{ padding: 20px 24px 4px; display: flex; align-items: center; gap: 10px; }}
  .logo {{ width: 34px; height: 34px; border-radius: 10px; background: #0b7a55;
           color: #fff; font-size: 19px; display: flex; align-items: center;
           justify-content: center; font-weight: 700; }}
  .brand {{ font-size: 20px; font-weight: 700; letter-spacing: -.02em; }}
  .tag {{ font-size: 13px; color: #6b726b; }}
  .banner {{ margin: 16px 24px 0; padding: 14px 16px; border-radius: 14px;
             background: {banner_bg}; color: {accent}; font-weight: 650;
             font-size: 16px; display: flex; gap: 10px; align-items: baseline; }}
  .banner .icon {{ font-size: 18px; }}
  .amount {{ text-align: center; padding: 22px 24px 6px; }}
  .amount .big {{ font-size: 40px; font-weight: 750; letter-spacing: -.03em; }}
  .amount .fiat {{ font-size: 17px; color: #6b726b; }}
  .rows {{ padding: 14px 24px 4px; }}
  .row {{ display: flex; justify-content: space-between; gap: 18px;
          padding: 10px 0; border-top: 1px solid #eceeec; }}
  .row .k {{ color: #6b726b; font-size: 14px; white-space: nowrap; }}
  .row .v {{ text-align: right; font-size: 15px; word-break: break-all; }}
  .addr {{ font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 13px; }}
  .sub {{ color: #6b726b; font-size: 13px; }}
  .fiat {{ color: #6b726b; }}
  .warn, .note {{ margin: 12px 24px 0; padding: 12px 14px; border-radius: 12px;
                  background: #fafafa; border-left: 4px solid #ccc;
                  display: flex; gap: 10px; }}
  .note {{ border-left-color: #c9cdc9; }}
  .warn p, .note p {{ margin: 0; font-size: 14.5px; line-height: 1.45; }}
  .warn-icon {{ font-weight: 800; }}
  .qr {{ display: flex; justify-content: center; padding: 20px 24px 4px; }}
  .no-qr {{ text-align: center; font-size: 64px; color: #b3261e; padding: 18px 0 0; }}
  .qr-caption {{ text-align: center; color: #6b726b; font-size: 13.5px;
                 line-height: 1.5; padding: 6px 28px 0; word-break: break-all; }}
  .qr-caption a {{ color: #0b7a55; }}
  .foot {{ padding: 18px 24px 22px; text-align: center; color: #8a908a;
           font-size: 12.5px; line-height: 1.6; }}
</style>
</head>
<body>
<div class="card">
  <div class="head">
    <div class="logo">✓</div>
    <div>
      <div class="brand">SendSure</div>
      <div class="tag">Check before you send</div>
    </div>
  </div>
  <div class="banner"><span class="icon">{icon}</span>
    <span>{esc(VERDICT_HEADLINES[verdict])}</span></div>
  <div class="amount">
    <div class="big">{esc(fmt_amount(check.amount))} {esc(check.symbol)}</div>
    {f'<div class="fiat">≈ {esc(fmt_fiat(gross_fiat, check.fiat))}</div>' if gross_fiat is not None else ''}
  </div>
  <div class="rows">
{rows_html}
  </div>
{warnings_html}
{notes_html}
{qr_block}
  <div class="foot">
    Checked {stamp}{attribution}<br>
    SendSure is read-only — it cannot move money or ask for your keys.
    Your wallet app does the sending.
  </div>
</div>
</body>
</html>
"""


# --------------------------------------------------------------------------
# After sending: plain-language transaction confirmation
# --------------------------------------------------------------------------

def _account_keys(tx):
    message = tx["transaction"]["message"]
    keys = [k["pubkey"] if isinstance(k, dict) else k
            for k in message["accountKeys"]]
    loaded = (tx.get("meta") or {}).get("loadedAddresses") or {}
    keys += loaded.get("writable") or []
    keys += loaded.get("readonly") or []
    return keys


def _token_balance_map(meta, keys, field):
    """accountIndex -> (owner, mint, ui amount Decimal, decimals)"""
    out = {}
    for entry in meta.get(field) or []:
        idx = entry["accountIndex"]
        ui = entry["uiTokenAmount"]
        out[idx] = (entry.get("owner"), entry.get("mint"),
                    Decimal(ui["amount"]) / (Decimal(10) ** ui["decimals"]),
                    ui["decimals"])
    return out


def confirm_transaction(rpc, signature, fiat="USD"):
    tx = rpc.call("getTransaction", [
        signature,
        {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0},
    ])
    if tx is None:
        return ("That transaction wasn't found. It may still be on its way, "
                "or the signature has a typo. Wait a few seconds and try "
                "again — Solana usually confirms in under a second.")
    meta = tx["meta"]
    keys = _account_keys(tx)
    fee_sol = raw_to_ui(meta["fee"], 9)
    when = ""
    if tx.get("blockTime"):
        dt = datetime.fromtimestamp(tx["blockTime"], tz=timezone.utc)
        wib = dt.astimezone(timezone(timedelta(hours=7)))
        when = (f" on {dt.strftime('%d %b %Y at %H:%M UTC')} "
                f"({wib.strftime('%H:%M')} WIB)")

    lines = []
    if meta.get("err"):
        lines.append(f"✕  This transaction FAILED{when}.")
        lines.append("   No money moved. The network fee is still paid:")
        lines.append(f"   {fmt_amount(fee_sol, 6)} SOL.")
        return "\n".join(lines)

    lines.append(f"✓  Done — this transaction succeeded{when}.")
    lines.append("")

    pre_tok = _token_balance_map(meta, keys, "preTokenBalances")
    post_tok = _token_balance_map(meta, keys, "postTokenBalances")
    # token account address -> (owner, mint) for naming transfer parties
    acct_info = {}
    for idx, (owner, mint, _amt, _dec) in list(pre_tok.items()) + list(post_tok.items()):
        if idx < len(keys):
            acct_info[keys[idx]] = (owner, mint)

    def party_name(token_account):
        owner, mint = acct_info.get(token_account, (None, None))
        if owner:
            return f"wallet {short(owner)}"
        return short(token_account)

    transfers = []

    def walk(instructions):
        for ix in instructions or []:
            parsed = ix.get("parsed")
            if isinstance(parsed, dict):
                kind = parsed.get("type")
                info = parsed.get("info") or {}
                if kind in ("transfer", "transferChecked") and "destination" in info:
                    if ix.get("program") == "system" or "lamports" in info:
                        amt = raw_to_ui(info["lamports"], 9)
                        transfers.append(
                            f"• {short(info['source'])} sent "
                            f"{fmt_amount(amt, 6)} SOL to {short(info['destination'])}")
                    else:
                        mint = info.get("mint") or acct_info.get(
                            info["destination"], (None, None))[1]
                        if "tokenAmount" in info:
                            amt = Decimal(info["tokenAmount"]["uiAmountString"])
                        elif "amount" in info and mint:
                            decimals = next(
                                (d for _o, m, _a, d in
                                 list(pre_tok.values()) + list(post_tok.values())
                                 if m == mint), None)
                            amt = (Decimal(info["amount"]) / (Decimal(10) ** decimals)
                                   if decimals is not None else None)
                        else:
                            amt = None
                        symbol = MINT_TO_SYMBOL.get(mint, short(mint) if mint else "tokens")
                        amount_text = (f"{fmt_amount(amt)} {symbol}"
                                       if amt is not None else symbol)
                        transfers.append(
                            f"• {party_name(info['source'])} sent "
                            f"{amount_text} to {party_name(info['destination'])}")
            walk(ix.get("innerInstructions") if isinstance(ix, dict) else None)

    walk(tx["transaction"]["message"]["instructions"])
    for inner in meta.get("innerInstructions") or []:
        walk(inner.get("instructions"))

    # De-duplicate while keeping order (inner ixs can repeat outer ones
    # in some RPC responses when both are walked).
    seen, unique = set(), []
    for line in transfers:
        if line not in seen:
            seen.add(line)
            unique.append(line)
    transfers = unique

    if transfers:
        lines.append("What moved:")
        lines.extend("  " + t for t in transfers)
    else:
        # Complex transaction (swap, program call...): summarise the
        # balance changes in plain words instead of guessing.
        lines.append("This wasn't a simple send, so here's what changed:")
        changes = []
        for idx in sorted(set(pre_tok) | set(post_tok)):
            pre = pre_tok.get(idx, (None, None, Decimal(0), 0))
            post = post_tok.get(idx, (None, None, Decimal(0), 0))
            owner = post[0] or pre[0]
            mint = post[1] or pre[1]
            delta = post[2] - pre[2]
            if delta != 0:
                symbol = MINT_TO_SYMBOL.get(mint, short(mint) if mint else "?")
                sign = "+" if delta > 0 else "−"
                changes.append(
                    f"• wallet {short(owner) if owner else '?'}: "
                    f"{sign}{fmt_amount(abs(delta))} {symbol}")
        pre_sol, post_sol = meta["preBalances"], meta["postBalances"]
        for idx, key in enumerate(keys):
            if idx < len(pre_sol) and idx < len(post_sol):
                delta = post_sol[idx] - pre_sol[idx]
                # skip the fee payer's fee-only change; reported below
                if delta != 0 and not (idx == 0 and delta == -meta["fee"]):
                    sign = "+" if delta > 0 else "−"
                    changes.append(
                        f"• {short(key)}: {sign}"
                        f"{fmt_amount(abs(raw_to_ui(delta, 9)), 6)} SOL")
        lines.extend("  " + c for c in changes[:12])
        if len(changes) > 12:
            lines.append(f"  …and {len(changes) - 12} smaller changes.")

    price_fiat, _usd = coingecko_price(cg_id="solana", fiat=fiat)
    fee_line = f"Network fee: {fmt_amount(fee_sol, 6)} SOL"
    if price_fiat is not None:
        fee_line += f" (≈ {fmt_fiat(float(fee_sol) * price_fiat, fiat)})"
    lines.append("")
    lines.append(fee_line + " — paid by the sender's wallet.")
    if price_fiat is not None:
        lines.append("Prices by CoinGecko.")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def resolve_token(token_arg):
    """Return (symbol, mint_or_None, cg_id_or_None, display_name)."""
    upper = token_arg.strip().upper()
    if upper in TOKEN_REGISTRY:
        mint, cg_id, name = TOKEN_REGISTRY[upper]
        return upper, mint, cg_id, name
    address, error = validate_address(token_arg.strip())
    if error:
        raise FetchError(
            f"Unknown token {token_arg!r}. Use a symbol "
            f"({', '.join(TOKEN_REGISTRY)}) or paste the token's mint address.")
    return short(address), address, None, ""


def cmd_check(args):
    recipient, error = validate_address(args.address)
    if error:
        print(error)
        return 2
    symbol, mint, cg_id, token_name = resolve_token(args.token)
    fiat = args.fiat.upper()

    if args.fiat_amount is not None:
        price_fiat, _ = coingecko_price(cg_id=cg_id, mint=mint, fiat=fiat)
        if price_fiat is None:
            print(f"Couldn't get a {fiat} price for {symbol} right now, so "
                  "the fiat amount can't be converted. Try --amount with "
                  "a token amount instead.")
            return 1
        amount = (Decimal(str(args.fiat_amount)) / Decimal(str(price_fiat)))
        # round to 6dp for display sanity; exactness re-checked in run_check
        amount = amount.quantize(Decimal("0.000001"))
        print(f"{fmt_fiat(args.fiat_amount, fiat)} ≈ {fmt_amount(amount)} "
              f"{symbol} at the current price (CoinGecko).\n")
    else:
        try:
            amount = Decimal(str(args.amount).replace(",", ""))
        except InvalidOperation:
            print(f"Couldn't read the amount {args.amount!r}. "
                  "Example: --amount 50")
            return 2
    if amount <= 0:
        print("The amount has to be more than zero.")
        return 2

    rpc = SolanaRPC()
    check = run_check(rpc, recipient, symbol, mint, cg_id, token_name,
                      amount, fiat)
    print(render_terminal(check, use_color=sys.stdout.isatty() and not args.no_color))
    if not args.no_card:
        with open(args.card, "w", encoding="utf-8") as fh:
            fh.write(render_html_card(check))
        print(f"\nShareable card saved to {args.card} — open it in a "
              "browser, or send the file to the recipient so they can "
              "confirm the address and amount.")
    return 0 if check.verdict != STOP else 3


def cmd_confirm(args):
    signature = args.signature.strip()
    try:
        raw = b58decode(signature)
    except ValueError:
        raw = b""
    if len(raw) != 64:
        print("That doesn't look like a transaction signature "
              "(they're 87-88 characters). Copy it from your wallet "
              "app's activity screen.")
        return 2
    rpc = SolanaRPC()
    print(confirm_transaction(rpc, signature, fiat=args.fiat.upper()))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="sendsure.py",
        description="SendSure — check a Solana send before it happens, "
                    "in plain language. Read-only: it never asks for "
                    "keys and cannot move money.")
    parser.add_argument("--version", action="version",
                        version=f"SendSure {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser(
        "check", help="check a send: who it's to, what arrives, send card")
    p_check.add_argument("address", help="recipient's Solana address")
    p_check.add_argument("--token", default="SOL",
                         help="symbol (SOL, USDC, USDT, PYUSD, USDG, BONK, "
                              "JUP, WIF, POPCAT) or a mint address "
                              "(default: SOL)")
    amount_group = p_check.add_mutually_exclusive_group(required=True)
    amount_group.add_argument("--amount", help="amount in token units, e.g. 50")
    amount_group.add_argument("--fiat-amount", type=float,
                              help="amount in your currency, e.g. 500000 "
                                   "with --fiat IDR")
    p_check.add_argument("--fiat", default="USD",
                         help="currency for values: USD, IDR, EUR (default USD)")
    p_check.add_argument("--card", default="sendsure-card.html",
                         help="where to save the HTML send card "
                              "(default: sendsure-card.html)")
    p_check.add_argument("--no-card", action="store_true",
                         help="don't write the HTML card")
    p_check.add_argument("--no-color", action="store_true")
    p_check.set_defaults(func=cmd_check)

    p_confirm = sub.add_parser(
        "confirm", help="explain a finished transaction in plain language")
    p_confirm.add_argument("signature", help="transaction signature")
    p_confirm.add_argument("--fiat", default="USD",
                           help="currency for the fee value (default USD)")
    p_confirm.set_defaults(func=cmd_confirm)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except FetchError as exc:
        print(f"SendSure couldn't finish the check: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
