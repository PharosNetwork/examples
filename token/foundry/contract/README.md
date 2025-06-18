

### Deploy

```shell
forge script script/DeployToken.s.sol:DeployToken --private-key $PRIVATE_KEY --rpc-url $RPC_ENDPOINT --broadcast --slow
```

forge verify-contract 0x3019B247381c850ab53Dc0EE53bCe7A07Ea9155f WPHRS \
--verifier-url https://api.socialsscan.io/pharos-testnet/v1/explorer/command_api/contract \
--verifier blockscout
