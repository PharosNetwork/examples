pragma solidity ^0.8.13;
import {Script, console} from "forge-std/Script.sol";
import {WPHRS} from "../src/WPHRS.sol";

contract DeployToken is Script {
    WPHRS public wphrs;

    function run() external {
        uint256 deployerPrivateKey = vm.envUint("PRIVATE_KEY");
        vm.startBroadcast(deployerPrivateKey);
        address admin = tx.origin;
        console.log("admin address is", admin);

        address addr = address(0xAB);
        uint256 amount = 100 ether;

        wphrs = new WPHRS(admin, admin, admin);

        wphrs.mint(admin, amount);

        vm.stopBroadcast();
    }
}
