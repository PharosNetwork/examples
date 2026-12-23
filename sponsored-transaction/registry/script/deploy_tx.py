#!/usr/bin/env python3
"""Builds the keyless deployment transaction for the canonical SponsorRegistry.

Follows the method used by EIP-2935, EIP-4788, EIP-7002 and EIP-7251: a pre-EIP-155 legacy
contract-creation transaction with a fixed, hand-picked signature. Nobody knows the private key of
the recovered sender, so the transaction can only ever deploy this initcode, at the same address,
on any EVM chain that accepts unprotected transactions.

Usage: python3 script/deploy_tx.py [path/to/SponsorRegistry.json]
Requires: pycryptodome (keccak only). secp256k1 recovery is implemented below.
"""
import json
import sys
from pathlib import Path

from Crypto.Hash import keccak

GAS_PRICE = 1_000_000_000_000  # 1000 gwei, as in EIP-4788 / EIP-7002
GAS_LIMIT = int(sys.argv[2], 0) if len(sys.argv) > 2 else 0x7a120  # 500,000
V, R, S = 27, 0x539, 0x5353535353535353535353535353535353535353535353535353535353535353


def keccak256(data: bytes) -> bytes:
    h = keccak.new(digest_bits=256)
    h.update(data)
    return h.digest()


def rlp(item) -> bytes:
    if isinstance(item, list):
        body = b"".join(rlp(x) for x in item)
        return _len_prefix(len(body), 0xC0) + body
    if isinstance(item, int):
        item = item.to_bytes((item.bit_length() + 7) // 8, "big") if item else b""
    if len(item) == 1 and item[0] < 0x80:
        return item
    return _len_prefix(len(item), 0x80) + item


def _len_prefix(length: int, offset: int) -> bytes:
    if length < 56:
        return bytes([offset + length])
    lb = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([offset + 55 + len(lb)]) + lb


# secp256k1 public-key recovery
P = 2**256 - 2**32 - 977
N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
G = (
    0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
    0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8,
)


def _add(a, b):
    if a is None:
        return b
    if b is None:
        return a
    if a[0] == b[0] and (a[1] + b[1]) % P == 0:
        return None
    if a == b:
        lam = 3 * a[0] * a[0] * pow(2 * a[1], -1, P) % P
    else:
        lam = (b[1] - a[1]) * pow(b[0] - a[0], -1, P) % P
    x = (lam * lam - a[0] - b[0]) % P
    return x, (lam * (a[0] - x) - a[1]) % P


def _mul(point, k):
    result = None
    while k:
        if k & 1:
            result = _add(result, point)
        point = _add(point, point)
        k >>= 1
    return result


def recover(digest: bytes, v: int, r: int, s: int) -> bytes:
    assert v in (27, 28) and 0 < r < N and 0 < s <= N // 2
    y_sq = (pow(r, 3, P) + 7) % P
    y = pow(y_sq, (P + 1) // 4, P)
    assert y * y % P == y_sq, "r is not the x-coordinate of a curve point"
    if y % 2 != v - 27:
        y = P - y
    z = int.from_bytes(digest, "big")
    r_inv = pow(r, -1, N)
    q = _add(_mul((r, y), s * r_inv % N), _mul(G, (-z * r_inv) % N))
    return keccak256(q[0].to_bytes(32, "big") + q[1].to_bytes(32, "big"))[-20:]


def main() -> None:
    here = Path(__file__).resolve().parent.parent
    artifact = Path(sys.argv[1]) if len(sys.argv) > 1 else here / "out/SponsorRegistry.sol/SponsorRegistry.json"
    compiled = json.loads(artifact.read_text())
    initcode = bytes.fromhex(compiled["bytecode"]["object"].removeprefix("0x"))
    runtime = bytes.fromhex(compiled["deployedBytecode"]["object"].removeprefix("0x"))

    unsigned = [0, GAS_PRICE, GAS_LIMIT, b"", 0, initcode]
    sender = recover(keccak256(rlp(unsigned)), V, R, S)
    raw = rlp(unsigned + [V, R, S])
    address = keccak256(rlp([sender, 0]))[-20:]

    print(json.dumps({
        "type": "0x0",
        "nonce": "0x0",
        "to": None,
        "gas": hex(GAS_LIMIT),
        "gasPrice": hex(GAS_PRICE),
        "value": "0x0",
        "v": hex(V),
        "r": hex(R),
        "s": hex(S),
        "initcode_keccak256": "0x" + keccak256(initcode).hex(),
        "runtime_keccak256": "0x" + keccak256(runtime).hex(),
        "runtime_size": len(runtime),
        "sender": "0x" + sender.hex(),
        "address": "0x" + address.hex(),
        "tx_hash": "0x" + keccak256(raw).hex(),
        "raw": "0x" + raw.hex(),
        "initcode": "0x" + initcode.hex(),
        "runtime": "0x" + runtime.hex(),
    }, indent=2))


if __name__ == "__main__":
    main()
