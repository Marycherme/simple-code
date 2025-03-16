# Cross-Chain Bridge Event Listener Simulation

This repository, `simple-code`, contains a Python script that simulates a critical component of a cross-chain bridge: an event listener node. This node is responsible for watching a smart contract on a source blockchain, detecting specific events (like `TokensLocked`), and triggering a corresponding action (like `mintBridgedTokens`) on a destination blockchain.

This script is designed as an architectural example, showcasing separation of concerns, error handling, and interaction with blockchain networks using Python.

## Concept

A cross-chain bridge allows users to transfer assets or data from one blockchain (e.g., Ethereum Mainnet) to another (e.g., Polygon). A common mechanism for this is "lock-and-mint":

1.  **Lock**: A user deposits tokens (e.g., USDC) into a bridge smart contract on the source chain. The contract locks these tokens and emits an event, `TokensLocked`, containing details of the deposit.
2.  **Listen**: Off-chain nodes, often called validators or relayers, constantly monitor the source chain for this `TokensLocked` event.
3.  **Verify & Submit**: Upon detecting a valid event, a validator constructs, signs, and submits a new transaction to a contract on the destination chain.
4.  **Mint**: This transaction calls a function like `mintBridgedTokens`, which creates a pegged or wrapped version of the token (e.g., USDC.e) and sends it to the user's address on the destination chain.

This script simulates the role of the validator node (steps 2 and 3).

## Code Architecture

The script is structured into several distinct classes, each with a single responsibility, to promote modularity and testability.

```
+-----------------------+
|  BridgeEventListener  | (Orchestrator)
+-----------------------+
        |         ^
        | uses    | triggers
        v         |
+-----------------+     +----------------------+
| ChainConnector  |---->|    EventProcessor    |
| (Source Chain)  |     +----------------------+
+-----------------+     +----------------------+
| ChainConnector  |---->|  TransactionSubmitter|
| (Dest. Chain)   |     +----------------------+
+-----------------+           ^
                              | signs & submits tx
                              v
                        Destination Chain
```

-   `BridgeEventListener` (script.py): The main orchestrator. It contains the primary run loop, manages state (like which blocks have been processed), and coordinates the activities of the other components.

-   `ChainConnector` (script.py): A generic class to handle all direct interactions with a single blockchain via its RPC endpoint. It's responsible for connecting, fetching blocks, and retrieving event logs. Two instances of this class are created: one for the source chain and one for the destination chain.

-   `EventProcessor` (script.py): Takes raw event log data from the `ChainConnector` and decodes it into a structured, human-readable format using the contract's ABI. It validates the event structure.

-   `TransactionSubmitter` (script.py): Responsible for all aspects of creating and sending a transaction to the destination chain. This includes building the transaction payload, signing it with a private key, submitting it to the network, and waiting for confirmation.

## How it Works

The script follows a continuous polling-based loop:

1.  **Initialization**: The `BridgeEventListener` is instantiated with configuration parameters (RPC URLs, contract addresses, private keys) loaded from environment variables.
2.  **Connection**: It creates two `ChainConnector` instances to establish and verify connections to both the source and destination chains.
3.  **State Sync**: The listener gets the latest block number from the source chain to know where to start scanning.
4.  **Polling Loop**:
    a. The script checks the latest block number on the source chain.
    b. It requests all logs for the specified `TokensLocked` event from the bridge contract within a range of blocks (e.g., from `last_processed_block` to `latest_block`).
    c. For each raw log received, it uses the `EventProcessor` to decode it into a Python dictionary.
    d. It performs business logic checks on the parsed event:
        i. Is this event intended for the destination chain this listener is responsible for?
        ii. Have we already processed this event's unique `nonce`? (Prevents replay attacks).
    e. If the event is valid and new, it passes the data to the `TransactionSubmitter`.
    f. The `TransactionSubmitter` constructs a `mintBridgedTokens` transaction, signs it with the validator's private key, and broadcasts it to the destination chain.
    g. Upon successful transaction confirmation, the event's `nonce` is added to a `processed_nonces` set to prevent it from being processed again.
5.  **Wait & Repeat**: The script waits for a configured interval (e.g., 15 seconds) and starts the loop again from step 4a.

## Usage Example

### 1. Prerequisites

-   Python 3.8+
-   Access to RPC endpoints for two EVM-compatible blockchains (e.g., from Infura, Alchemy, or a local node). One will be the 'source' and the other the 'destination'.
-   A private key for an account on the destination chain with enough funds to pay for gas fees. **WARNING: Use a key from a test wallet for development purposes only.**

### 2. Setup

1.  **Clone the repository:**
    ```bash
    git clone https://github.com/your-username/simple-code.git
    cd simple-code
    ```

2.  **Create a virtual environment:**
    ```bash
    python3 -m venv venv
    source venv/bin/activate
    ```

3.  **Install dependencies:**
    ```bash
    pip install -r requirements.txt
    ```

4.  **Create a configuration file:**
    Create a file named `.env` in the root of the project and populate it with your specific details. **This file should not be committed to Git.**

    ```ini
    # -- Source Chain (e.g., Goerli Testnet) --
    SOURCE_CHAIN_RPC_URL="https://goerli.infura.io/v3/YOUR_INFURA_PROJECT_ID"
    SOURCE_BRIDGE_CONTRACT="0x..._address_of_bridge_on_goerli"

    # -- Destination Chain (e.g., Sepolia Testnet) --
    DESTINATION_CHAIN_RPC_URL="https://sepolia.infura.io/v3/YOUR_INFURA_PROJECT_ID"
    DESTINATION_MINT_CONTROLLER="0x..._address_of_mint_controller_on_sepolia"
    DESTINATION_CHAIN_ID=11155111

    # -- Validator Wallet --
    # WARNING: This is a private key. Use a temporary/burner wallet for testing.
    VALIDATOR_PRIVATE_KEY="0x..._your_private_key_for_the_sepolia_wallet"
    ```

### 3. Run the Script

Execute the script from your terminal:

```bash
python script.py
```

The script will start logging its activity to the console, such as connecting to the chains and scanning for blocks and events.

```
2023-10-27 10:30:00 - INFO - Successfully connected to SourceChain. Chain ID: 5
2023-10-27 10:30:01 - INFO - Successfully connected to DestinationChain. Chain ID: 11155111
2023-10-27 10:30:01 - INFO - Starting Cross-Chain Bridge Event Listener...
2023-10-27 10:30:16 - INFO - Scanning blocks from 9500101 to 9500201 on SourceChain
...
```