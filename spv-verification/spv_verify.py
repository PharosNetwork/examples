import json
import hashlib
import sys
import urllib.request
from typing import List, Optional, Tuple

DEFAULT_RPC_URL = "http://localhost:18100"

class ProofNode:
    def __init__(self, begin_offset: int, end_offset: int, proof_str: bytes):
        self.begin_offset = begin_offset
        self.end_offset = end_offset
        self.proof_str = proof_str

def get_hash(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()

def nibble_at_depth(key_hash: bytes, depth: int) -> int:
    """Slot index 0-15 at depth from key hash; depth 0 = low nibble of byte 0.
    
    Note: The nibble extraction order here (low nibble first when depth % 2 == 0)
    is a specific convention used by Pharos ComputeKeyHash, which differs from
    standard Ethereum implementations where the high nibble is typically processed first.
    """
    byte_index = depth // 2
    if byte_index >= len(key_hash):
        raise IndexError(f"depth {depth} out of range for key_hash len {len(key_hash)}")
    if depth % 2 == 0:
        return key_hash[byte_index] & 0x0F
    return (key_hash[byte_index] >> 4) & 0x0F

INTERNAL_NODE_HEADER = 3
INTERNAL_NODE_SLOT_SIZE = 32
INTERNAL_NODE_SLOTS = 16
INTERNAL_NODE_BODY_LEN = INTERNAL_NODE_HEADER + INTERNAL_NODE_SLOTS * INTERNAL_NODE_SLOT_SIZE
MSU_ROOT_NODE_LEN = 256 * INTERNAL_NODE_SLOT_SIZE
LEAF_NODE_TYPE = 1
PROOF_NODE_LEAF_LEN = 65

def is_all_zero(b: bytes) -> bool:
    return len(b) > 0 and b == b"\x00" * len(b)

def hash_internal_node_skip_empty(proof_str: bytes) -> Optional[bytes]:
    """Hash internal node: header + non-zero slots in order."""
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
    if len(proof_str) < PROOF_NODE_LEAF_LEN:
        return None
    return get_hash(proof_str[:PROOF_NODE_LEAF_LEN])

def is_existence_proof(proof_nodes: List[ProofNode], key: bytes) -> bool:
    if not proof_nodes:
        return False
    last = proof_nodes[-1].proof_str
    if len(last) < PROOF_NODE_LEAF_LEN or last[0] != LEAF_NODE_TYPE:
        return False
    return last[1:33] == get_hash(key)

def verify_proof(
    proof_nodes: List[ProofNode], key: bytes, value: bytes, root_hash: bytes
) -> bool:
    """Unified chain verification: handles both existence (leaf last) and
    non-existence (internal last with empty slot)."""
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
            start = node.begin_offset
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

def _proof_nodes_from_ap_list(ap_list: list) -> List[ProofNode]:
    return [
        ProofNode(
            int(ap.get("nextBeginOffset", 0)),
            int(ap.get("nextEndOffset", 0)),
            bytes.fromhex(ap["proofNode"][2:]),
        )
        for ap in ap_list
    ]

def verify_sibling_proofs(
    main_proof_nodes: List[ProofNode],
    sibling_list: list,
    root_hash: bytes,
) -> Tuple[bool, Optional[str]]:
    """Verify sibling leftmost-leaf proofs.
    Combined path = main_proof_nodes[:-1] + sibling.proofPath."""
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
    """Top-level SPV verification for one key (account or storage slot)."""
    chain_ok = verify_proof(proof_nodes, key, b"", root_hash)
    if not chain_ok:
        return False, f"{label}: main proof chain verification failed"
    exist = is_existence_proof(proof_nodes, key)
    if not exist and sibling_list:
        ok, err = verify_sibling_proofs(proof_nodes, sibling_list, root_hash)
        if not ok:
            return False, f"{label}: {err}"
    return True, None

def _fetch_state_root(rpc_url: str, block_number: str) -> Optional[str]:
    payload = json.dumps({
        "jsonrpc": "2.0", "id": 1,
        "method": "eth_getBlockByNumber",
        "params": [block_number, False],
    }).encode()
    try:
        req = urllib.request.Request(rpc_url, data=payload,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode())
            return data.get("result", {}).get("stateRoot")
    except Exception:
        return None

def verify_merkle_proof(
    resp_json: dict,
    address: Optional[str] = None,
    rpc_url: Optional[str] = None,
    block_number: Optional[str] = None,
) -> Tuple[bool, Optional[str]]:
    """Verify Merkle proof from JSON. Returns (True, None) on success."""
    if "result" not in resp_json:
        return False, "input missing 'result' field"
    result = resp_json["result"]

    # Resolve address
    if "address" in result and result["address"]:
        resolved_address = result["address"]
    elif address:
        resolved_address = address
        result["address"] = address
    else:
        return False, "'address' not found in JSON and not provided via --address."

    # Auto-compute stateRoot from MSU root node if not present
    if "stateRoot" not in result or not result["stateRoot"]:
        msu_root_hex = result["accountProof"][0]["proofNode"]
        msu_root_bytes = bytes.fromhex(msu_root_hex[2:])
        computed_state_root = "0x" + hashlib.sha256(msu_root_bytes).hexdigest()
        result["stateRoot"] = computed_state_root
        print(f"[info] stateRoot computed from MSU root: {computed_state_root}")

        if rpc_url and block_number:
            rpc_state_root = _fetch_state_root(rpc_url, block_number)
            if rpc_state_root:
                if rpc_state_root.lower() == computed_state_root.lower():
                    print(f"[info] stateRoot cross-check with RPC: matched")
                else:
                    return False, f"stateRoot mismatch: computed={computed_state_root}, RPC={rpc_state_root}"

    state_root_hex = bytes.fromhex(result["stateRoot"][2:])
    key = bytes.fromhex(resolved_address[2:])
    proof_nodes = _proof_nodes_from_ap_list(result["accountProof"])

    ok, err = verify_spv(proof_nodes, key, state_root_hex,
                         result.get("siblingLeftmostLeafProofs", []), "accountProof")
    if not ok:
        return False, err

    if "storageProof" not in result:
        return True, None

    storage_hash = bytes.fromhex(result["storageHash"][2:])
    for idx, sp in enumerate(result["storageProof"]):
        key = bytes.fromhex(result["address"][2:] + sp["key"][2:])
        proof_nodes = _proof_nodes_from_ap_list(sp["proof"])
        ok, err = verify_spv(proof_nodes, key, storage_hash,
                             sp.get("siblingLeftmostLeafProofs", []),
                             f"storageProof[{idx}]")
        if not ok:
            return False, err
    return True, None

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Verify Pharos SPV Merkle proof from JSON file.",
        epilog="Examples:\n"
               "  %(prog)s proof.json --no-rpc\n"
               "  %(prog)s proof.json --address 0xdead...dead --no-rpc\n"
               "  %(prog)s proof.json --block 0x1a --rpc-url http://127.0.0.1:18100\n",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("json_file", help="Path to the proof JSON file")
    parser.add_argument("--address", default=None,
                        help="Account address (0x-prefixed). Required when JSON lacks 'address'.")
    parser.add_argument("--block", default=None,
                        help="Block number (hex) for stateRoot cross-check via RPC.")
    parser.add_argument("--rpc-url", default=DEFAULT_RPC_URL,
                        help=f"RPC endpoint URL (default: {DEFAULT_RPC_URL}).")
    parser.add_argument("--no-rpc", action="store_true",
                        help="Disable RPC cross-check entirely.")
    args = parser.parse_args()

    with open(args.json_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    rpc_url = None if (args.no_rpc or not args.block) else args.rpc_url
    ok, err_msg = verify_merkle_proof(data, address=args.address,
                                       rpc_url=rpc_url, block_number=args.block)
    if ok:
        print("verify success")
    else:
        print(f"verify failed: {err_msg}", file=sys.stderr)
        sys.exit(1)
