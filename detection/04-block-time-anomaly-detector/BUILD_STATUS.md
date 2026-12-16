# ChainPulse Windows build status

The Windows GitHub Actions workflow builds a single-file GUI executable with PyInstaller.

## Current implementation
- Windows desktop status table and popup notifications.
- Block-halt popup messages use actual line breaks so the warning details are readable.
- A separate exchange-market coverage window lists every discovered Upbit/Bithumb market and shows whether its exact network mapping is verified, ambiguous, unconfigured, or missing.
- The exchange-market coverage can be refreshed manually from the desktop UI; the public API requests run in a background thread so the monitor window remains responsive.
- Public Upbit and Bithumb market-list discovery without private account API keys.
- Exact exchange+market network mappings are read from config/asset_networks.json.
- Unknown and ambiguous markets remain unverified; ticker similarity is not treated as network proof.
- 33 network adapters are configured in config/chains.json; this is network-level support, not proof that every exchange-listed asset is mapped.
- Polling of independent networks runs concurrently (up to 12 workers) so one slow RPC does not serialize the entire monitoring cycle.
- The desktop table displays successful RPC count and whether successful endpoints report the same block height.
- Bitcoin and Ethereum mainnet tip monitoring are supported through public explorer/RPC APIs.
- Dogecoin monitoring reads the current height and block timestamp via Bitcoin-style JSON-RPC from two public endpoints; Upbit and Bithumb KRW-DOGE are mapped to Dogecoin mainnet.
- Hedera monitoring reads the latest block number and consensus timestamp from the public Hedera-operated Mirror Node REST API; Upbit and Bithumb KRW-HBAR are mapped to Hedera based on their official network information.
- VeChainThor monitoring reads the best block and timestamp from two public HTTPS nodes listed by official VeChain documentation; Upbit KRW-VET and KRW-VTHO are mapped to VeChainThor based on Upbit's official wallet status.
- Hive monitoring reads the latest head block and UTC block time from two public HTTPS API nodes listed by the official Hive developer portal.
- TRON monitoring cross-checks the latest FullNode block against the solidified block view using PublicNode's free, shared HTTP endpoints; the solidified view is expected to lag.
- XRP Ledger monitoring uses the latest validated ledger sequence from two public XRPL JSON-RPC servers; missing timestamps use the local observed-height clock.
- BNB Smart Chain, Base, and Kaia have been added as EVM networks with configured chain-ID checks and two public RPC endpoints each. BNB's exact Upbit and Bithumb markets are mapped to BNB Smart Chain based on official exchange network/listing information.
- Ethereum uses two keyless public JSON-RPC endpoints; PublicNode documents its HTTPS RPC as free and available without an account.
- Solana uses finalized produced-block height (`getBlockHeight`), not slot count, and has two public RPC endpoints configured (PublicNode and Solana's official shared endpoint). The official endpoint is rate-limited and has no SLA.
- Monitor state and alert JSON files are stored under the current Windows user's LocalAppData when frozen.

## Important limitations
- The reviewed mapping registry is intentionally incomplete. Only assets explicitly mapped in config/asset_networks.json are considered mapped.
- BTC and ETH native markets plus Upbit KRW/BTC/USDT BNB markets, Bithumb KRW-BNB, Upbit KRW-XRP, Upbit/Bithumb KRW-TRX, and 13 additional Upbit native-network markets, Upbit KRW-HIVE, six verified TRON token markets, and Upbit KRW-VET/KRW-VTHO and KRW-HBAR and Upbit/Bithumb KRW-DOGE plus Upbit KRW-DOT are explicitly mapped (38 exact market records total). Other ERC-20 assets and multi-network tokens still need per-market verification.
- Upbit's official wallet/block-status API requires authentication; Bithumb's wallet status is also a private API feature. The app does not silently use private exchange APIs. Official public exchange notices and wallet-status pages can verify selected mappings, but do not provide a complete machine-readable network registry through unauthenticated APIs.
- A market appearing in the exchange list does not mean its chain is covered.
- EVM RPC endpoints are checked with `eth_chainId` against the configured network ID before block data is accepted.
- Chains whose RPC does not expose a block timestamp use a local last-observed-height clock; a missing timestamp is no longer replaced with the current time, which could hide a stalled height.
- Algorand block polling now treats a missing round timestamp as unavailable and uses the same local round-change clock; it no longer substitutes the current time and masks a stalled round.
- Regression tests verify that elapsed time accumulates during a stalled height and resets when a new height is observed.
- RPC confidence is deliberately conservative: `high` is assigned only when at least two configured endpoints successfully return exactly the same block height in the same poll. A single successful endpoint or disagreeing heights remain `medium`; endpoint failures are shown separately. This is a same-poll height agreement check, not a cryptographic proof or a full validator quorum.
- Token, wrapped, and bridged mapping records are rejected unless a contract address is supplied.
- DigiByte was reviewed but not enabled: the documented NOWNodes Blockbook API requires an API key, and the public explorer page alone is not a stable documented JSON endpoint. ARK's official public relay is documented, but a second independently verified public mainnet endpoint has not yet been confirmed. Ardor's API documentation describes the status method, but the example endpoint is a local/test node rather than a validated public mainnet endpoint. These networks remain unmapped until reliable public endpoints are verified.
- Upbit KRW-DOT is mapped to a separate `polkadot_asset_hub` adapter, not the Polkadot relay-chain adapter. It uses Parity's public Asset Hub Sidecar REST endpoint and a no-key community HTTPS JSON-RPC endpoint as independent sources. The Sidecar path is fetched with GET `/blocks/head`; the second source uses `chain_getHeader`. Since Substrate headers do not carry a portable timestamp in this lightweight query, elapsed time is measured locally from observed height changes. Public endpoint uptime/rate limits remain outside our control.
- IOST Layer 1 has an official `getChainInfo` API and three documented mainnet seed-node HTTP URLs, but those URLs are plain HTTP rather than HTTPS. The alternative IOSTABC public RPC requires an API key. IOST Layer 2's documented HTTPS RPC is a distinct network (chain ID 182) and must not be used to monitor Upbit's native IOST Layer 1 asset. IOST remains unmapped pending secure, independently verified Layer 1 endpoints.
- IOTA mainnet's RPC method for the latest checkpoint is documented, but a stable, independently verified pair of public mainnet endpoints has not yet been established. IOTA remains unmapped.
- Latest verified Windows build: commit `f123beb0af4a3a0777de824f5a41f2fbbf1521e3`; GitHub Actions run `49789000539` completed successfully, including unit tests, PyInstaller build, and artifact upload. Artifact: `ChainPulse-Windows` (13,257,954 bytes; one-file `ChainPulse.exe`).
- The executable must still be exercised on a real Windows desktop and tested against live RPC conditions before general use; CI success does not prove every public endpoint is continuously available or that every exchange-listed asset is mapped.
