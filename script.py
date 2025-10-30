import os
import time
import json
import logging
from typing import Dict, Any, Optional, List

import requests
from web3 import Web3
from web3.middleware import geth_poa_middleware
from web3.types import LogReceipt
from dotenv import load_dotenv

# --- Configuration Loading ---
load_dotenv()

# --- Basic Logging Setup ---
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)

# --- MOCK CONSTANTS FOR SIMULATION ---
# In a real-world scenario, these would be fetched from a secure configuration service or environment variables.
# These ABIs are simplified for demonstration.
SOURCE_CHAIN_BRIDGE_ABI = json.dumps([
    {
        "anonymous": False, "name": "TokensLocked", "type": "event",
        "inputs": [
            {"indexed": True, "name": "token", "type": "address"},
            {"indexed": True, "name": "sender", "type": "address"},
            {"indexed": False, "name": "amount", "type": "uint256"},
            {"indexed": False, "name": "destinationChainId", "type": "uint256"},
            {"indexed": False, "name": "nonce", "type": "uint64"}
        ]
    }
])

DESTINATION_CHAIN_MINT_CONTROLLER_ABI = json.dumps([
    {
        "name": "mintBridgedTokens", "type": "function",
        "stateMutability": "nonpayable",
        "inputs": [
            {"name": "token", "type": "address"},
            {"name": "recipient", "type": "address"},
            {"name": "amount", "type": "uint256"},
            {"name": "sourceChainNonce", "type": "uint64"}
        ],
        "outputs": []
    }
])

class ChainConnector:
    """Encapsulates connection and interaction with a single blockchain."""

    def __init__(self, rpc_url: str, chain_name: str):
        """
        Initializes a connection to a blockchain via its RPC URL.

        Args:
            rpc_url (str): The HTTP RPC endpoint for the blockchain node.
            chain_name (str): A human-readable name for the chain (for logging).
        """
        if not rpc_url:
            raise ValueError(f"RPC URL for {chain_name} cannot be empty.")
        self.chain_name = chain_name
        try:
            self.w3 = Web3(Web3.HTTPProvider(rpc_url))
            # Inject middleware for PoA chains like Goerli, Sepolia, BSC, Polygon
            self.w3.middleware_onion.inject(geth_poa_middleware, layer=0)
            if not self.w3.is_connected():
                raise ConnectionError(f"Failed to connect to {self.chain_name} at {rpc_url}")
            logging.info(f"Successfully connected to {self.chain_name}. Chain ID: {self.w3.eth.chain_id}")
        except Exception as e:
            logging.error(f"Error connecting to {self.chain_name}: {e}")
            raise

    def get_latest_block_number(self) -> int:
        """Fetches the most recent block number from the connected chain."""
        try:
            return self.w3.eth.block_number
        except Exception as e:
            logging.error(f"Could not fetch latest block from {self.chain_name}: {e}")
            return 0

    def get_logs(self, from_block: int, to_block: int, address: str, topics: List[str]) -> List[LogReceipt]:
        """
        Fetches event logs within a specified block range.

        Args:
            from_block (int): The starting block number.
            to_block (int): The ending block number.
            address (str): The contract address to filter by.
            topics (List[str]): A list of topics to filter events (e.g., event signature hash).

        Returns:
            List[LogReceipt]: A list of event logs.
        """
        try:
            return self.w3.eth.get_logs({
                'fromBlock': from_block,
                'toBlock': to_block,
                'address': address,
                'topics': topics
            })
        except Exception as e:
            logging.error(f"Error fetching logs from {self.chain_name} between blocks {from_block}-{to_block}: {e}")
            return []

class EventProcessor:
    """Parses and validates raw event logs into a structured format."""

    def __init__(self, contract_abi: str):
        """
        Initializes the processor with the contract ABI for decoding logs.

        Args:
            contract_abi (str): The JSON string of the contract's ABI.
        """
        # We need a Web3 instance just for the contract object creation, no connection needed.
        self.contract = Web3().eth.contract(abi=json.loads(contract_abi))

    def process_log(self, log: LogReceipt) -> Optional[Dict[str, Any]]:
        """
        Decodes a single raw log into a structured dictionary.

        Args:
            log (LogReceipt): The raw log object from a get_logs call.

        Returns:
            Optional[Dict[str, Any]]: A dictionary with the parsed event data or None if parsing fails.
        """
        try:
            # The `process_log` method of the contract object is the correct way to parse logs.
            # Note: This has been deprecated in Web3.py v6 in favor of contract.events.EventName().process_log()
            # but is used here for compatibility with older patterns.
            # For a v6+ approach, you'd do: `self.contract.events.TokensLocked().process_log(log)`
            event_data = self.contract.events.TokensLocked().process_log(log)
            logging.info(f"Successfully processed event log from transaction: {event_data['transactionHash'].hex()}")
            return {
                'sender': event_data['args']['sender'],
                'amount': event_data['args']['amount'],
                'destinationChainId': event_data['args']['destinationChainId'],
                'nonce': event_data['args']['nonce'],
                'tx_hash': event_data['transactionHash'].hex()
            }
        except Exception as e:
            # This can happen if the ABI doesn't match the log's topics/data.
            logging.warning(f"Failed to process log {log['transactionHash'].hex()}: {e}")
            return None

class TransactionSubmitter:
    """Handles the construction, signing, and submission of transactions."""

    def __init__(self, connector: ChainConnector, private_key: str, mint_controller_address: str, contract_abi: str):
        """
        Initializes the submitter.

        Args:
            connector (ChainConnector): The connector for the destination chain.
            private_key (str): The private key of the account that will sign transactions. **FOR DEMO ONLY**.
            mint_controller_address (str): The address of the destination chain's minting contract.
            contract_abi (str): The ABI of the minting contract.
        """
        if not private_key or not mint_controller_address:
            raise ValueError("Private key and mint controller address must be provided.")
        self.connector = connector
        self.w3 = connector.w3
        self.account = self.w3.eth.account.from_key(private_key)
        self.mint_controller_address = Web3.to_checksum_address(mint_controller_address)
        self.contract = self.w3.eth.contract(address=self.mint_controller_address, abi=json.loads(contract_abi))

    def submit_mint_transaction(self, event_data: Dict[str, Any]) -> Optional[str]:
        """
        Builds, signs, and sends a transaction to mint tokens on the destination chain.

        Args:
            event_data (Dict[str, Any]): Parsed data from the source chain's TokensLocked event.

        Returns:
            Optional[str]: The transaction hash if successful, otherwise None.
        """
        try:
            logging.info(f"Preparing to mint {event_data['amount']} tokens for {event_data['sender']} based on nonce {event_data['nonce']}.")
            
            # Build the transaction
            tx_params = {
                'from': self.account.address,
                'nonce': self.w3.eth.get_transaction_count(self.account.address),
                'gas': 200000, # A sensible default, can be estimated with `w3.eth.estimate_gas`
                'maxFeePerGas': self.w3.to_wei('50', 'gwei'), # EIP-1559 parameters
                'maxPriorityFeePerGas': self.w3.to_wei('2', 'gwei'),
                'chainId': self.w3.eth.chain_id,
            }

            # Call the `mintBridgedTokens` function
            transaction = self.contract.functions.mintBridgedTokens(
                Web3.to_checksum_address('0x' + '0' * 39 + '1'), # Mock token address on destination chain
                Web3.to_checksum_address(event_data['sender']),
                event_data['amount'],
                event_data['nonce']
            ).build_transaction(tx_params)

            # Sign the transaction
            signed_tx = self.w3.eth.account.sign_transaction(transaction, self.account.key)

            # Send the transaction
            tx_hash = self.w3.eth.send_raw_transaction(signed_tx.rawTransaction)
            logging.info(f"Submitted mint transaction to {self.connector.chain_name}. Hash: {tx_hash.hex()}")

            # Wait for confirmation (optional, but good practice)
            receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash, timeout=120)
            if receipt.status == 1:
                logging.info(f"Mint transaction {tx_hash.hex()} confirmed successfully!")
                return tx_hash.hex()
            else:
                logging.error(f"Mint transaction {tx_hash.hex()} failed! Receipt: {receipt}")
                return None

        except Exception as e:
            logging.error(f"Error submitting mint transaction for nonce {event_data['nonce']}: {e}")
            return None

class BridgeEventListener:
    """Main class orchestrating the listening, processing, and submission process."""

    def __init__(self, config: Dict[str, Any]):
        """
        Initializes the entire bridge listening service.

        Args:
            config (Dict[str, Any]): A dictionary containing all necessary configuration.
        """
        self.config = config
        self.source_connector = ChainConnector(config['source_rpc'], 'SourceChain')
        self.dest_connector = ChainConnector(config['dest_rpc'], 'DestinationChain')
        
        self.event_processor = EventProcessor(SOURCE_CHAIN_BRIDGE_ABI)
        self.tx_submitter = TransactionSubmitter(
            connector=self.dest_connector,
            private_key=config['validator_pk'],
            mint_controller_address=config['dest_contract_address'],
            contract_abi=DESTINATION_CHAIN_MINT_CONTROLLER_ABI
        )

        self.source_bridge_address = Web3.to_checksum_address(config['source_contract_address'])
        self.target_destination_chain_id = config['target_dest_chain_id']

        # In-memory store for processed nonces to prevent replays. In production, this would be a persistent DB.
        self.processed_nonces = set()

        # Calculate the event topic hash for 'TokensLocked'
        self.event_topic = Web3.keccak(text="TokensLocked(address,address,uint256,uint256,uint64)").hex()

    def run(self):
        """Starts the main event listening loop."""
        logging.info("Starting Cross-Chain Bridge Event Listener...")
        last_processed_block = self.source_connector.get_latest_block_number() - 1

        while True:
            try:
                latest_block = self.source_connector.get_latest_block_number()
                if latest_block <= last_processed_block:
                    logging.info("No new blocks to process. Waiting...")
                    time.sleep(self.config['poll_interval_seconds'])
                    continue

                # To avoid requesting too many blocks at once, process in chunks
                from_block = last_processed_block + 1
                to_block = min(latest_block, from_block + self.config['block_chunk_size'])

                logging.info(f"Scanning blocks from {from_block} to {to_block} on {self.source_connector.chain_name}")

                logs = self.source_connector.get_logs(
                    from_block=from_block,
                    to_block=to_block,
                    address=self.source_bridge_address,
                    topics=[self.event_topic]
                )

                for log in logs:
                    parsed_event = self.event_processor.process_log(log)
                    if not parsed_event:
                        continue
                    
                    # --- Core Business Logic ---
                    # 1. Check if event is for our target destination chain
                    if parsed_event['destinationChainId'] != self.target_destination_chain_id:
                        logging.info(f"Skipping event with nonce {parsed_event['nonce']} for another destination chain.")
                        continue

                    # 2. Check for replay attacks using a nonce
                    if parsed_event['nonce'] in self.processed_nonces:
                        logging.warning(f"Skipping already processed nonce: {parsed_event['nonce']}")
                        continue

                    # 3. Process the event by submitting a transaction to the destination chain
                    tx_hash = self.tx_submitter.submit_mint_transaction(parsed_event)
                    if tx_hash:
                        self.processed_nonces.add(parsed_event['nonce'])
                        logging.info(f"Successfully processed and bridged event with nonce {parsed_event['nonce']}")

                last_processed_block = to_block

            except Exception as e:
                logging.error(f"An unexpected error occurred in the main loop: {e}")
                time.sleep(self.config['poll_interval_seconds'] * 2) # Longer sleep on error

            time.sleep(self.config['poll_interval_seconds'])


if __name__ == '__main__':
    # --- Main Execution ---
    # This configuration should be loaded from a secure source in a real application
    # The private key is for demonstration only. DO NOT HARDCODE PRIVATE KEYS IN PRODUCTION.
    app_config = {
        "source_rpc": os.getenv("SOURCE_CHAIN_RPC_URL"),
        "dest_rpc": os.getenv("DESTINATION_CHAIN_RPC_URL"),
        "source_contract_address": os.getenv("SOURCE_BRIDGE_CONTRACT"), # Contract emitting 'TokensLocked'
        "dest_contract_address": os.getenv("DESTINATION_MINT_CONTROLLER"), # Contract with 'mintBridgedTokens'
        "validator_pk": os.getenv("VALIDATOR_PRIVATE_KEY"), # **NEVER COMMIT THIS**
        "target_dest_chain_id": int(os.getenv("DESTINATION_CHAIN_ID", 0)), # e.g., 11155111 for Sepolia
        "poll_interval_seconds": 15,
        "block_chunk_size": 100
    }

    # Basic validation
    for key, value in app_config.items():
        if value is None and key != 'validator_pk': # PK can be None if just observing
             logging.error(f"Missing required configuration: {key}. Please set it in your .env file.")
             exit(1)
    if not app_config.get('validator_pk'):
        logging.error("VALIDATOR_PRIVATE_KEY is not set. The script cannot submit transactions.")
        exit(1)

    try:
        listener = BridgeEventListener(app_config)
        listener.run()
    except (ValueError, ConnectionError) as e:
        logging.error(f"Initialization failed: {e}")
        exit(1)
    except KeyboardInterrupt:
        logging.info("Shutting down listener.")
        exit(0)

# @-internal-utility-start
def is_api_key_valid_6033(api_key: str):
    """Checks if the API key format is valid. Added on 2025-10-30 11:35:00"""
    import re
    return bool(re.match(r'^[a-zA-Z0-9]{32}$', api_key))
# @-internal-utility-end

