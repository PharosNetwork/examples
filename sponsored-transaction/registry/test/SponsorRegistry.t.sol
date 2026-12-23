// SPDX-License-Identifier: CC0-1.0
pragma solidity 0.8.30;

import {SponsorRegistry} from "../src/SponsorRegistry.sol";

interface Vm {
    function roll(uint256) external;
    function deal(address, uint256) external;
    function prank(address) external;
    function load(address, bytes32) external view returns (bytes32);
    function store(address, bytes32, bytes32) external;
}

contract GoodSponsor {
    function supportsInterface(bytes4 id) external pure returns (bool) {
        return id == 0x01ffc9a7 || id == 0x1e0cf379;
    }

    function lock(SponsorRegistry r) external payable {
        r.lock{value: msg.value}();
    }

    receive() external payable {}
}

contract NoErc165 {}

contract AcceptsAll {
    function supportsInterface(bytes4) external pure returns (bool) {
        return true;
    }
}

contract DirtyBool {
    function supportsInterface(bytes4 id) external pure returns (uint256) {
        return id == 0xffffffff ? 0 : 2;
    }
}

contract GasHog {
    // Needs well over 30,000 gas, so it succeeds only if the probe's gas cap is not applied.
    function supportsInterface(bytes4 id) external pure returns (bool) {
        uint256 x;
        for (uint256 i; i < 5000; i++) x += i;
        return x != 0 && id != 0xffffffff;
    }
}

contract SponsorRegistryTest {
    Vm constant vm = Vm(address(uint160(uint256(keccak256("hevm cheat code")))));
    SponsorRegistry r;
    address constant ALICE = address(0xA11CE);

    function setUp() public {
        r = new SponsorRegistry();
        vm.deal(ALICE, 100 ether);
    }

    function _slot(address payer, uint256 offset) internal pure returns (bytes32) {
        return bytes32(uint256(keccak256(abi.encode(payer, uint256(0)))) + offset);
    }

    function _fails(bytes memory call, uint256 value, address from) internal returns (bool) {
        vm.prank(from);
        (bool ok,) = address(r).call{value: value}(call);
        return !ok;
    }

    function testLockAndLayout() public {
        vm.prank(ALICE);
        r.lock{value: 3 ether}();
        vm.prank(ALICE);
        r.setMaxGasPrice(7 gwei);
        require(r.lockedBalanceOf(ALICE) == 3 ether, "balance");
        require(uint256(vm.load(address(r), _slot(ALICE, 0))) == 3 ether, "slot+0");
        require(uint256(vm.load(address(r), _slot(ALICE, 1))) == 7 gwei, "slot+1");
        require(address(r).balance == 3 ether, "native balance");
    }

    function testLockRejects() public {
        require(_fails(abi.encodeCall(r.lock, ()), 0, ALICE), "zero value");
        require(_fails(abi.encodeCall(r.lockFor, (address(0))), 1, ALICE), "zero payer");
        require(_fails(abi.encodeCall(r.lockFor, (address(new NoErc165()))), 1, ALICE), "no 165");
        require(_fails(abi.encodeCall(r.lockFor, (address(new AcceptsAll()))), 1, ALICE), "ffffffff");
        require(_fails(abi.encodeCall(r.lockFor, (address(new DirtyBool()))), 1, ALICE), "dirty bool");
        GasHog hog = new GasHog();
        require(hog.supportsInterface(0x1e0cf379), "hog answers with enough gas");
        require(_fails(abi.encodeCall(r.lockFor, (address(hog))), 1, ALICE), "gas cap");
    }

    function testContractSponsorLocks() public {
        GoodSponsor s = new GoodSponsor();
        vm.prank(ALICE);
        r.lockFor{value: 1 ether}(address(s));
        vm.deal(address(this), 1 ether);
        s.lock{value: 1 ether}(r);
        require(r.lockedBalanceOf(address(s)) == 2 ether, "contract payer balance");
    }

    function testWithdrawLifecycle() public {
        vm.prank(ALICE);
        r.lock{value: 5 ether}();
        require(_fails(abi.encodeCall(r.withdraw, (4 ether)), 0, ALICE), "partial");
        require(_fails(abi.encodeCall(r.claim, ()), 0, ALICE), "claim without request");

        vm.roll(1000);
        vm.prank(ALICE);
        r.withdraw(5 ether);
        (uint256 pending, uint256 ready) = r.withdrawalOf(ALICE);
        require(pending == 5 ether && ready == 1000 + r.WITHDRAW_DELAY_BLOCKS(), "pending");
        require(_fails(abi.encodeCall(r.lock, ()), 1, ALICE), "top-up while leaving");
        require(_fails(abi.encodeCall(r.withdraw, (5 ether)), 0, ALICE), "double request");

        vm.roll(ready - 1);
        require(_fails(abi.encodeCall(r.claim, ()), 0, ALICE), "claim too early");

        // Settlement debits 2 ether out of band, and the Registry's native balance with it.
        vm.store(address(r), _slot(ALICE, 0), bytes32(uint256(3 ether)));
        vm.deal(address(r), 3 ether);

        vm.roll(ready);
        uint256 before = ALICE.balance;
        vm.prank(ALICE);
        r.claim();
        require(ALICE.balance - before == 3 ether, "pays min(pending, balance)");
        (pending, ready) = r.withdrawalOf(ALICE);
        require(pending == 0 && ready == 0 && r.lockedBalanceOf(ALICE) == 0, "cleared");

        vm.prank(ALICE);
        r.lock{value: 1 ether}();
        require(r.lockedBalanceOf(ALICE) == 1 ether, "sponsoring again");
    }
}
