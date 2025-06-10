// SPDX-License-Identifier: MIT
pragma solidity ^0.8.13;
import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {ERC20} from "@openzeppelin/contracts/token/ERC20/ERC20.sol";

contract WPHRS is ERC20, AccessControl {
    bytes32 public constant MINTER_ROLE = keccak256("MINTER_ROLE");
    bytes32 public constant BURNER_ROLE = keccak256("BURNER_ROLE");
    
    constructor(address admin, address minter, address burner) ERC20("Wrapped PHRS", "WPHRS") { 
        _grantRole(MINTER_ROLE, minter);
        _grantRole(BURNER_ROLE, burner); 
        _grantRole(DEFAULT_ADMIN_ROLE, admin); 
    } 
        
    function decimals() public pure override returns (uint8) { return 18; } 
    function mint(address to, uint256 amount) public onlyRole(MINTER_ROLE) { _mint(to, amount); }
    function burn(address from, uint256 amount) public onlyRole(BURNER_ROLE) { _burn(from, amount); }
}
