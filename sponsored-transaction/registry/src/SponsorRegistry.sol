// SPDX-License-Identifier: CC0-1.0
pragma solidity 0.8.30;

/// @title SponsorRegistry
/// @notice Canonical vault contract for sponsored transactions. A payer locks native balance here;
/// the protocol reads the vault slots during validation and debits `lockBalance` once per block
/// during settlement, without executing this contract's code.
/// @dev The storage layout is part of consensus. `vaults` MUST stay at slot 0 and `Vault` MUST
/// keep four full-slot fields in this order. The contract keeps no value derived from
/// `lockBalance`, because settlement changes it out of band. The contract has no owner, no
/// upgrade path, and no pause.
contract SponsorRegistry {
    struct Vault {
        uint256 lockBalance;
        uint256 maxGasPrice;
        uint256 withdrawPendingAmount;
        uint256 withdrawReadyBlock;
    }

    /// @dev Slot 0. Read and written directly by the protocol.
    mapping(address payer => Vault vault) internal vaults;

    uint256 public constant WITHDRAW_DELAY_BLOCKS = 256;
    uint256 internal constant PROBE_GAS = 30_000;
    bytes4 internal constant ERC165_ID = 0x01ffc9a7;
    bytes4 internal constant INVALID_ID = 0xffffffff;
    bytes4 internal constant ISPONSOR_ID = 0x1e0cf379;

    event Locked(address indexed payer, uint256 amount, uint256 newBalance);
    event MaxGasPriceSet(address indexed payer, uint256 maxGasPrice);
    event WithdrawRequested(address indexed payer, uint256 amount);
    event Claimed(address indexed payer, uint256 amount);

    error NothingToLock();
    error ZeroPayer();
    error WithdrawalPending();
    error NotSponsor();
    error NothingToWithdraw();
    error NotFullBalance();
    error NoWithdrawalPending();
    error WithdrawalNotReady();
    error TransferFailed();

    function lock() external payable {
        _lock(msg.sender);
    }

    function lockFor(address payer) external payable {
        if (payer == address(0)) revert ZeroPayer();
        _lock(payer);
    }

    function setMaxGasPrice(uint256 maxGasPrice) external {
        vaults[msg.sender].maxGasPrice = maxGasPrice;
        emit MaxGasPriceSet(msg.sender, maxGasPrice);
    }

    /// @notice Request withdrawal of the caller's whole locked balance. The payer stops being
    /// eligible for sponsorship from the next block. No funds move until `claim`.
    function withdraw(uint256 amount) external {
        Vault storage vault = vaults[msg.sender];
        if (vault.withdrawPendingAmount != 0) revert WithdrawalPending();
        if (vault.lockBalance == 0) revert NothingToWithdraw();
        if (amount != vault.lockBalance) revert NotFullBalance();
        vault.withdrawPendingAmount = amount;
        vault.withdrawReadyBlock = block.number + WITHDRAW_DELAY_BLOCKS;
        emit WithdrawRequested(msg.sender, amount);
    }

    /// @notice Complete a pending withdrawal. Pays `min(pending, lockBalance)`, since settlement
    /// may have debited the balance after the request.
    function claim() external {
        Vault storage vault = vaults[msg.sender];
        uint256 pending = vault.withdrawPendingAmount;
        if (pending == 0) revert NoWithdrawalPending();
        if (block.number < vault.withdrawReadyBlock) revert WithdrawalNotReady();

        uint256 amount = pending < vault.lockBalance ? pending : vault.lockBalance;
        vault.lockBalance -= amount;
        vault.withdrawPendingAmount = 0;
        vault.withdrawReadyBlock = 0;
        emit Claimed(msg.sender, amount);

        if (amount != 0) {
            (bool ok,) = msg.sender.call{value: amount}("");
            if (!ok) revert TransferFailed();
        }
    }

    function lockedBalanceOf(address payer) external view returns (uint256) {
        return vaults[payer].lockBalance;
    }

    function maxGasPriceOf(address payer) external view returns (uint256) {
        return vaults[payer].maxGasPrice;
    }

    function withdrawalOf(address payer) external view returns (uint256 amount, uint256 readyBlock) {
        Vault storage vault = vaults[payer];
        return (vault.withdrawPendingAmount, vault.withdrawReadyBlock);
    }

    function _lock(address payer) internal {
        if (msg.value == 0) revert NothingToLock();
        Vault storage vault = vaults[payer];
        if (vault.withdrawPendingAmount != 0) revert WithdrawalPending();
        if (payer.code.length != 0) {
            if (
                !_probe(payer, ERC165_ID, true) || !_probe(payer, INVALID_ID, false)
                    || !_probe(payer, ISPONSOR_ID, true)
            ) revert NotSponsor();
        }
        vault.lockBalance += msg.value;
        emit Locked(payer, msg.value, vault.lockBalance);
    }

    /// @dev ERC-165 probe: a STATICCALL with a 30,000 gas limit that must succeed and return
    /// exactly one canonical ABI boolean equal to `expected`.
    function _probe(address target, bytes4 interfaceId, bool expected) internal view returns (bool ok) {
        bytes memory input = abi.encodeWithSelector(ERC165_ID, interfaceId);
        uint256 want = expected ? 1 : 0;
        assembly ("memory-safe") {
            let success := staticcall(PROBE_GAS, target, add(input, 0x20), mload(input), 0, 0)
            if and(success, eq(returndatasize(), 0x20)) {
                returndatacopy(0, 0, 0x20)
                ok := eq(mload(0), want)
            }
        }
    }
}
