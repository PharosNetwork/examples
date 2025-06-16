pragma solidity ^0.8.13;
import {Script, console} from "forge-std/Script.sol";
import {USDC} from "../src/USDC.sol";
import {USDT} from "../src/USDT.sol";
import {WPHRS} from "../src/WPHRS.sol";
import {WETH} from "../src/WETH.sol";

contract DeployToken is Script {
    USDC public usdc;
    USDT public usdt;

    function run() external {
        uint256 deployerPrivateKey = vm.envUint("PRIVATE_KEY");
        vm.startBroadcast(deployerPrivateKey);
        address admin = tx.origin;
        console.log("admin address is", admin);

        address addr1 = address(0xAABB);
        address addr2 = address(0xCCDD);
        uint256 amount = 1000000000 ether;

        usdc = new USDC(admin, admin, admin);
        usdc.mint(addr1, amount);
        usdc.mint(addr2, amount);

        vm.stopBroadcast();
    }
}
