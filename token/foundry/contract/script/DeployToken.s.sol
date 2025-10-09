pragma solidity ^0.8.13;
import {Script, console} from "forge-std/Script.sol";
import {USDC} from "../src/USDC.sol";
import {USDT} from "../src/USDT.sol";
import {WPHRS} from "../src/WPHRS.sol";
import {WETH} from "../src/WETH.sol";
import {WBTC} from "../src/WBTC.sol";

contract DeployToken is Script {
    USDC public usdc;
    USDT public usdt;
    WPHRS public wphrs;
    WETH public weth;
    WBTC public wbtc;

    function run() external {
        uint256 deployerPrivateKey = vm.envUint("PRIVATE_KEY");
        vm.startBroadcast(deployerPrivateKey);
        address admin = tx.origin;
        console.log("admin address is", admin);

        wbtc = new WBTC();
        weth = new WETH();
        wphrs = new WPHRS();

        vm.stopBroadcast();
    }
}
