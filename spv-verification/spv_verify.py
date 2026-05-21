import json
import hashlib
import sys
import urllib.request
import urllib.error
from typing import List, Optional, Tuple


DEFAULT_RPC_URL = "http://localhost:18100"


def _fetch_state_root(rpc_url: str, block_number: str = "latest") -> Optional[str]:
    """Fetch stateRoot from the RPC endpoint via eth_getBlockByNumber.
    Returns the stateRoot hex string (0x-prefixed) or None on failure."""
    payload = json.dumps({
        "jsonrpc": "2.0",
        "method": "eth_getBlockByNumber",
        "params": [block_number, False],
        "id": 1,
    }).encode("utf-8")
    req = urllib.request.Request(
        rpc_url,
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return body.get("result", {}).get("stateRoot")
    except (urllib.error.URLError, json.JSONDecodeError, KeyError, OSError) as e:
        print(f"[WARN] failed to fetch stateRoot from RPC: {e}", file=sys.stderr)
        return None


class ProofNode:
    def __init__(self, begin_offset: int, end_offset: int, proof_str: bytes):
        self.begin_offset = begin_offset
        self.end_offset = end_offset
        self.proof_str = proof_str


def get_hash(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def nibble_at_depth(key_hash: bytes, depth: int) -> int:
    """Slot index 0-15 at depth from key hash; depth 0 = low nibble of byte 0 (match C++ Nibbles)."""
    byte_index = depth // 2
    if byte_index >= len(key_hash):
        raise IndexError(f"depth {depth} out of range for key_hash len {len(key_hash)}")
    if depth % 2 == 0:
        return key_hash[byte_index] & 0x0F
    return (key_hash[byte_index] >> 4) & 0x0F


INTERNAL_NODE_HEADER = 3  # 1 byte type + 2 byte padding
INTERNAL_NODE_SLOT_SIZE = 32
INTERNAL_NODE_SLOTS = 16
INTERNAL_NODE_BODY_LEN = INTERNAL_NODE_HEADER + INTERNAL_NODE_SLOTS * INTERNAL_NODE_SLOT_SIZE
# MyGrid: first proof node is MSU root (256 slots of 32 bytes), aligned with C++ kMsuRootNodeLen
MSU_ROOT_NODE_LEN = 256 * INTERNAL_NODE_SLOT_SIZE
# Node type: match C++ NodeType enum (kInternalNode=0, kLeafNode=1)
LEAF_NODE_TYPE = 1
PROOF_NODE_LEAF_LEN = 65  # 1 byte type + 32 byte key hash + 32 byte value hash


def is_all_zero(b: bytes) -> bool:
    return len(b) > 0 and b == b"\x00" * len(b)


def hash_internal_node_skip_empty(proof_str: bytes) -> Optional[bytes]:
    """Hash internal node (3+16*32): header + non-zero slots in order. None if wrong length."""
    if len(proof_str) != INTERNAL_NODE_BODY_LEN:
        return None
    h = hashlib.sha256()
    h.update(proof_str[:INTERNAL_NODE_HEADER])
    for i in range(INTERNAL_NODE_SLOTS):
        start = INTERNAL_NODE_HEADER + i * INTERNAL_NODE_SLOT_SIZE
        slot = proof_str[start : start + INTERNAL_NODE_SLOT_SIZE]
        if not is_all_zero(slot):
            h.update(slot)
    return h.digest()


def leaf_hash(proof_str: bytes) -> Optional[bytes]:
    """Leaf hash: SHA256(proof_str[0:65]). None if too short."""
    if len(proof_str) < PROOF_NODE_LEAF_LEN:
        return None
    return get_hash(proof_str[:PROOF_NODE_LEAF_LEN])


def is_existence_proof(proof_nodes: List[ProofNode], key: bytes) -> bool:
    """Last proof node is leaf and its key_hash matches the given key. Matches C++ IsExistenceProof."""
    if not proof_nodes:
        return False
    last = proof_nodes[-1].proof_str
    if len(last) < PROOF_NODE_LEAF_LEN or last[0] != LEAF_NODE_TYPE:
        return False
    return last[1:33] == get_hash(key)


def msu_slot_offset_from_key(key: bytes) -> int:
    """Compute MSU slot offset from key using RouteRule::kKeyLastByte.
    MSU root has 256 slots (indexed 0-255), each 32 bytes.
    Slot index is the last byte of the key, offset = index * 32.
    """
    msu_slot_index = key[-1]  # Last byte of key, value 0-255
    return msu_slot_index * INTERNAL_NODE_SLOT_SIZE


def verify_proof(
    proof_nodes: List[ProofNode], key: bytes, value: bytes, root_hash: bytes
) -> bool:
    """Unified chain verification: handles both existence (leaf last) and
    non-existence (internal last with empty slot). Matches C++ VerifyProof."""
    if not proof_nodes:
        return False
    if len(proof_nodes[0].proof_str) != MSU_ROOT_NODE_LEN:
        return False

    key_hash = get_hash(key)
    last_idx = len(proof_nodes) - 1
    depth_last = last_idx - 1
    last_node = proof_nodes[last_idx]

    if len(last_node.proof_str) == INTERNAL_NODE_BODY_LEN:
        n_last = nibble_at_depth(key_hash, depth_last)
        start = INTERNAL_NODE_HEADER + n_last * INTERNAL_NODE_SLOT_SIZE
        slot_n = last_node.proof_str[start : start + INTERNAL_NODE_SLOT_SIZE]
        if not is_all_zero(slot_n):
            return False
        last_is_empty_root = all(
            is_all_zero(last_node.proof_str[
                INTERNAL_NODE_HEADER + j * INTERNAL_NODE_SLOT_SIZE
                : INTERNAL_NODE_HEADER + (j + 1) * INTERNAL_NODE_SLOT_SIZE])
            for j in range(INTERNAL_NODE_SLOTS))
        if last_is_empty_root:
            current_hash = b"\x00" * INTERNAL_NODE_SLOT_SIZE
        else:
            current_hash = hash_internal_node_skip_empty(last_node.proof_str)
            if current_hash is None:
                return False
    elif (len(last_node.proof_str) >= PROOF_NODE_LEAF_LEN
          and last_node.proof_str[0] == LEAF_NODE_TYPE):
        current_hash = leaf_hash(last_node.proof_str)
        if current_hash is None:
            return False
    else:
        return False

    for i in range(len(proof_nodes) - 2, -1, -1):
        node = proof_nodes[i]
        if i == 0:
            if len(node.proof_str) != MSU_ROOT_NODE_LEN:
                return False
            start = msu_slot_offset_from_key(key)
            assert start == node.begin_offset, (
                f"MSU slot mismatch: computed offset {start} (key[-1]={key[-1]:#x}) "
                f"!= begin_offset {node.begin_offset}"
            )
        else:
            if len(node.proof_str) != INTERNAL_NODE_BODY_LEN:
                return False
            trie_depth = i - 1
            n = nibble_at_depth(key_hash, trie_depth)
            start = INTERNAL_NODE_HEADER + n * INTERNAL_NODE_SLOT_SIZE
        H_n = node.proof_str[start : start + INTERNAL_NODE_SLOT_SIZE]
        if H_n != current_hash:
            return False
        if len(node.proof_str) == INTERNAL_NODE_BODY_LEN:
            current_hash = hash_internal_node_skip_empty(node.proof_str)
            if current_hash is None:
                return False
        else:
            current_hash = get_hash(node.proof_str)
    return current_hash == root_hash


def verify_spv_item(
    proof_nodes: List[ProofNode], key: bytes, value: bytes, root_hash: bytes
) -> Tuple[bool, bool]:
    """Returns (chain_ok, is_exist) for the main chain. Matches C++ VerifySPVItem."""
    chain_ok = verify_proof(proof_nodes, key, value, root_hash)
    is_exist = is_existence_proof(proof_nodes, key)
    return chain_ok, is_exist


def verify_sibling_proofs(
    main_proof_nodes: List[ProofNode],
    sibling_list: list,
    root_hash: bytes,
) -> Tuple[bool, Optional[str]]:
    """Verify sibling leftmost-leaf proofs. Matches C++ VerifySPV sibling loop.
    combined = main_proof_nodes[:-1] + sibling.proofPath, then verify_proof with leftmostLeafKey."""
    parent_nodes = main_proof_nodes[:-1] if main_proof_nodes else []
    for idx, sib in enumerate(sibling_list):
        proof_path = sib.get("proofPath", [])
        if not proof_path:
            continue
        sib_nodes = _proof_nodes_from_ap_list(proof_path)
        combined = parent_nodes + sib_nodes
        leaf_key = bytes.fromhex(sib["leftmostLeafKey"][2:])
        if not verify_proof(combined, leaf_key, b"", root_hash):
            return False, f"sibling[{idx}] proof chain verification failed"
        if not is_existence_proof(combined, leaf_key):
            return False, f"sibling[{idx}] must be an existence proof"
    return True, None


def verify_spv(
    proof_nodes: List[ProofNode],
    key: bytes,
    root_hash: bytes,
    sibling_list: list,
    label: str,
) -> Tuple[bool, Optional[str]]:
    """Main chain + sibling verification + result printing. Matches C++ VerifySPV per-item logic."""
    chain_ok, _ = verify_spv_item(proof_nodes, key, b"", root_hash)
    if not chain_ok:
        return False, f"{label} merkle chain verification failed"
    print(_verified_result_msg(proof_nodes, key, f"[{label}] "))
    if sibling_list:
        ok, err = verify_sibling_proofs(proof_nodes, sibling_list, root_hash)
        if not ok:
            return False, f"{label} {err}"
        print(f"[{label}] verified {len(sibling_list)} sibling proof(s)")
    return True, None


def _verified_result_msg(proof_nodes: List[ProofNode], key: bytes, prefix: str = "") -> str:
    is_exist = is_existence_proof(proof_nodes, key)
    if is_exist:
        msg = "existence"
    else:
        last = proof_nodes[-1].proof_str if proof_nodes else b""
        is_leaf = len(last) >= PROOF_NODE_LEAF_LEN and last[0] == LEAF_NODE_TYPE
        msg = "non-existence" + (" (key_hash mismatch)" if is_leaf else "")
    return f"{prefix}verified ({msg} proof)"


def _proof_nodes_from_ap_list(ap_list: list) -> List[ProofNode]:
    """Build ProofNode list from accountProof or storage proof list."""
    return [
        ProofNode(int(ap.get("nextBeginOffset", 0)), int(ap.get("nextEndOffset", 0)),
                 bytes.fromhex(ap["proofNode"][2:]))
        for ap in ap_list
    ]



def _check_hex(s: str, name: str) -> Optional[str]:
    """Return error message if s is not 0x-prefixed valid hex."""
    if not s.startswith("0x"):
        return f"'{name}' must start with 0x"
    try:
        hex_part = s[2:] if len(s) > 2 else ""
        if len(hex_part) % 2:
            hex_part = "0" + hex_part
        if hex_part:
            bytes.fromhex(hex_part)
    except ValueError:
        return f"'{name}' contains invalid hex"
    return None


def _validate_proof_list(proof_list: list, path: str) -> Optional[str]:
    """Validate proof list: each item has proofNode hex; lengths MSU/first, internal/mid, leaf or internal/last."""
    if not isinstance(proof_list, list) or len(proof_list) == 0:
        return f"{path} must be a non-empty array"
    n = len(proof_list)
    for i, item in enumerate(proof_list):
        p = f"{path}[{i}]"
        if not isinstance(item, dict):
            return f"{p} must be an object"
        if "proofNode" not in item:
            return f"{p} missing 'proofNode'"
        err = _check_hex(item["proofNode"], f"{p}.proofNode")
        if err:
            return err
        raw = item["proofNode"][2:] if item["proofNode"].startswith("0x") else item["proofNode"]
        n_bytes = len(bytes.fromhex(raw)) if raw else 0
        if i == n - 1:
            if n_bytes not in (PROOF_NODE_LEAF_LEN, INTERNAL_NODE_BODY_LEN):
                return f"{p}.proofNode must be leaf {PROOF_NODE_LEAF_LEN} or internal {INTERNAL_NODE_BODY_LEN} bytes, got {n_bytes}"
        elif i == 0:
            if n_bytes != MSU_ROOT_NODE_LEN:
                return f"{p}.proofNode must be MSU root {MSU_ROOT_NODE_LEN} bytes, got {n_bytes}"
        elif n_bytes != INTERNAL_NODE_BODY_LEN:
            return f"{p}.proofNode must be internal {INTERNAL_NODE_BODY_LEN} bytes, got {n_bytes}"
    return None


def _validate_result(result: dict) -> Optional[str]:
    """Validate result: required fields, hex, and proof node lengths.
    Note: stateRoot and address are optional — they can be auto-computed or supplied via CLI."""
    for key in ("accountProof", "nonce", "balance", "codeHash"):
        if key not in result:
            return f"result missing field '{key}'"
    if "storageProof" in result and "storageHash" not in result:
        return "result missing 'storageHash' when storageProof is present"
    hex_fields = ["nonce", "balance", "codeHash"]
    if "stateRoot" in result:
        hex_fields.append("stateRoot")
    if "address" in result:
        hex_fields.append("address")
    for key in hex_fields:
        err = _check_hex(result[key], key)
        if err:
            return err
    if "storageProof" in result:
        err = _check_hex(result["storageHash"], "storageHash")
        if err:
            return err
    err = _validate_proof_list(result["accountProof"], "accountProof")
    if err:
        return err
    for i, sp in enumerate(result.get("storageProof", [])):
        if not isinstance(sp, dict) or "key" not in sp or "proof" not in sp:
            return f"storageProof[{i}] must be object with 'key' and 'proof'"
        err = _check_hex(sp["key"], f"storageProof[{i}].key")
        if err:
            return err
        if sp.get("value") and sp["value"] != "0x":
            err = _check_hex(sp["value"], f"storageProof[{i}].value")
            if err:
                return err
        err = _validate_proof_list(sp["proof"], f"storageProof[{i}].proof")
        if err:
            return err
    return None


def verify_merkle_proof(
    resp_json: dict,
    address: Optional[str] = None,
    rpc_url: Optional[str] = None,
    block_number: Optional[str] = None,
) -> Tuple[bool, Optional[str]]:
    """
    Verify Merkle proof from JSON. Returns (True, None) on success,
    (False, error_message) on verification failure or format error.

    If the JSON does not contain 'stateRoot', it is computed as SHA256(MSU root node).
    If the JSON does not contain 'address', the address parameter must be provided.
    If rpc_url and block_number are provided, the computed stateRoot is cross-checked
    against the RPC block header at that block height.
    """
    if "result" not in resp_json:
        return False, "input missing 'result' field"
    result = resp_json["result"]
    err = _validate_result(result)
    if err is not None:
        return False, err

    try:
        # Resolve address: JSON field > CLI parameter > error
        if "address" in result and result["address"]:
            resolved_address = result["address"]
        elif address:
            resolved_address = address
            result["address"] = address
            print(f"[info] address not in JSON, using CLI argument: {address}")
        else:
            return False, (
                "'address' not found in JSON and not provided via --address. "
                "Cannot verify proof without the account address."
            )

        # Auto-compute stateRoot from MSU root node if not present in the JSON
        if "stateRoot" not in result or not result["stateRoot"]:
            msu_root_hex = result["accountProof"][0]["proofNode"]
            msu_root_bytes = bytes.fromhex(msu_root_hex[2:])
            computed_state_root = "0x" + hashlib.sha256(msu_root_bytes).hexdigest()
            result["stateRoot"] = computed_state_root
            print(f"[info] stateRoot not in JSON, computed from MSU root: {computed_state_root}")

            # Cross-check with RPC if available
            if rpc_url and block_number:
                rpc_state_root = _fetch_state_root(rpc_url, block_number)
                if rpc_state_root:
                    if rpc_state_root.lower() == computed_state_root.lower():
                        print(f"[info] stateRoot cross-check with RPC (block={block_number}): ✅ matched")
                    else:
                        return False, (
                            f"stateRoot mismatch: computed={computed_state_root}, "
                            f"RPC({rpc_url} block={block_number})={rpc_state_root}"
                        )
                else:
                    print(f"[warn] could not cross-check stateRoot with RPC (fetch failed)")

        state_root_hex = bytes.fromhex(result["stateRoot"][2:])
        key = bytes.fromhex(resolved_address[2:])
        proof_nodes = _proof_nodes_from_ap_list(result["accountProof"])
    except (ValueError, KeyError, TypeError) as e:
        return False, f"failed to parse account or accountProof: {e}"

    ok, err = verify_spv(proof_nodes, key, state_root_hex,
                         result.get("siblingLeftmostLeafProofs", []), "accountProof")
    if not ok:
        return False, err

    if "storageProof" not in result:
        return True, None

    try:
        storage_hash = bytes.fromhex(result["storageHash"][2:])
    except (ValueError, KeyError) as e:
        return False, f"failed to parse storageHash: {e}"

    for idx, sp in enumerate(result["storageProof"]):
        try:
            key = bytes.fromhex(result["address"][2:] + sp["key"][2:])
            proof_nodes = _proof_nodes_from_ap_list(sp["proof"])
        except (ValueError, KeyError, TypeError) as e:
            return False, f"failed to parse storageProof[{idx}]: {e}"
        ok, err = verify_spv(proof_nodes, key, storage_hash,
                             sp.get("siblingLeftmostLeafProofs", []),
                             f"storageProof[{idx}]")
        if not ok:
            return False, err
    return True, None


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Verify LETUS/AldabaNG SPV Merkle proof from JSON file.\n\n"
                    "The JSON file should contain the eth_getProof response. Fields handled:\n"
                    "  - stateRoot: auto-computed from MSU root (SHA256) if absent\n"
                    "  - address:   taken from JSON if present, otherwise --address is required\n"
                    "  - accountProof/storageProof: verified through DMM-Tree hash chain\n",
        epilog="Examples:\n"
               "  # Verify hash chain only (no RPC cross-check):\n"
               "  %(prog)s proof.json --no-rpc\n\n"
               "  # JSON missing 'address' — supply via CLI:\n"
               "  %(prog)s proof.json --address 0xdead...dead --no-rpc\n\n"
               "  # Cross-check stateRoot against local light node:\n"
               "  %(prog)s proof.json --address 0xdead...dead \\\n"
               "      --block 0x1a --rpc-url http://127.0.0.1:18100\n\n"
               "  # Cross-check stateRoot against atlantic (default RPC):\n"
               "  %(prog)s proof.json --block 0xee8e1d\n",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("json_file", help="Path to the proof JSON file")
    parser.add_argument(
        "--address",
        default=None,
        help="Account address (0x-prefixed hex). Required when the JSON "
             "does not contain an 'address' field.",
    )
    parser.add_argument(
        "--block",
        default=None,
        help="Block number (hex, e.g. 0xee8e1d) at which the proof was "
             "generated. Enables stateRoot cross-check via RPC.",
    )
    parser.add_argument(
        "--rpc-url",
        default=DEFAULT_RPC_URL,
        help="RPC endpoint URL for stateRoot cross-check "
             f"(default: {DEFAULT_RPC_URL}).",
    )
    parser.add_argument(
        "--no-rpc",
        action="store_true",
        help="Disable RPC cross-check entirely; compute stateRoot from "
             "MSU root only.",
    )
    args = parser.parse_args()

    if not args.no_rpc and not args.block:
        print("[warn] no --block specified, RPC cross-check skipped. "
              "Use --block <hex> to enable, or --no-rpc to silence this warning.",
              file=sys.stderr)

    try:
        with open(args.json_file, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        print(f"Error: file not found: {args.json_file}", file=sys.stderr)
        sys.exit(1)
    except json.JSONDecodeError as e:
        print(f"Error: invalid JSON: {e}", file=sys.stderr)
        sys.exit(1)

    rpc_url = None if (args.no_rpc or not args.block) else args.rpc_url
    ok, err_msg = verify_merkle_proof(data, address=args.address, rpc_url=rpc_url, block_number=args.block)
    if ok:
        print("verify success")
    else:
        print(f"verify failed: {err_msg}", file=sys.stderr)
        sys.exit(1)
