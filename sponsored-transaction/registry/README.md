# Canonical SponsorRegistry

Reference contract for the Sponsored Transactions EIP draft (`TX_TYPE 0x53`). It holds the native
balance payers lock to fund sponsored gas. The protocol reads the vault slots when it validates a
sponsored transaction, and debits `lockBalance` once per block during settlement.

This is the EIP's canonical registry. Its address is the Ethereum value of
`SPONSOR_REGISTRY_ADDRESS` and the default the EIP recommends for other chains. It has no owner, no
upgrade path, and no pause, and it is compiled for the `paris` EVM so that it deploys on chains
without `PUSH0`. Chains that cannot use it may run their own registry if it meets the EIP's
registry requirements; Pharos does this with an upgradeable registry and a governed withdrawal
delay.

| Field | Value |
| --- | --- |
| Address | `0xd0D3FDD3135Cd9D726A17024942922c079D24581` |
| Deployer (keyless) | `0x459546D8485aa456A608c896f879D845CD96A430` |
| Deployment tx hash | `0x85c21918a502187c5c779b13622ff7f714d1f2648609dbbf80df0d962fb949ad` |
| Initcode keccak256 | `0x20f8ac99192331b66d38296cee91aacf75a670e313dd9cdf0131c4922dcb5be4` |
| Runtime keccak256 | `0x43826846cd5b3a384519b1c8a3fb6444dae22c408a9fcee5faccacca06759a1a` |
| Gas used | 427,958 (limit 500,000) |

## Layout

```text
src/SponsorRegistry.sol      the contract
test/SponsorRegistry.t.sol   storage layout, ERC-165 probes, withdraw/claim lifecycle
script/deploy_tx.py          rebuilds the keyless deployment transaction from the build output
deployment.json              output of deploy_tx.py: address, signed transaction, initcode, runtime
foundry.toml                 pinned compiler settings; changing any of them changes the address
```

## Build and test

```shell
forge build
forge test
```

The tests use raw cheatcodes and need no libraries.

## Reproduce the address

```shell
forge build
python3 script/deploy_tx.py > deployment.json   # needs pycryptodome
git diff --exit-code deployment.json             # no diff means the address is reproduced
```

The deployment follows EIP-2935, EIP-4788, EIP-7002, and EIP-7251: a pre-EIP-155 contract creation
with a fixed signature (`v = 27`, `r = 0x539`, `s = 0x5353…53`). Nobody holds the sender's key, so
the transaction can only deploy this code, at the same address, on any chain that accepts it.

Any edit to `src/SponsorRegistry.sol` that changes the bytecode, or to `foundry.toml`, changes the
address. Comments do not, because metadata is disabled. After such a change, regenerate
`deployment.json` and update the EIP.

## Deploy

1. Send `gas * gasPrice` = 0.5 native token to the deployer address.
2. Broadcast `raw` from `deployment.json`, for example
   `cast publish --rpc-url $RPC $(jq -r .raw deployment.json)`.
   The node must accept unprotected (pre-EIP-155) transactions; for geth, use
   `--rpc.allow-unprotected-txs`.
3. Check that `cast code --rpc-url $RPC 0xd0D3FDD3135Cd9D726A17024942922c079D24581` equals
   `runtime` in `deployment.json`.
