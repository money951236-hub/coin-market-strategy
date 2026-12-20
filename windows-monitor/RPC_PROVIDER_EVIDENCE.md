# RPC provider identity evidence register

This file records the exact provider identities accepted by the production
halt-confirmation audit. A label alone is never proof of operator identity:
the endpoint hostname must also match the documented provider domain.

## Accepted for independent-operator quorum

| Configured label | Accepted endpoint host | Public evidence |
|---|---|---|
| `publicnode_allnodes` | `*.publicnode.com` | PublicNode FAQ says PublicNode is powered by Allnodes: https://publicnode.com/ |
| `polkachu` | `*.polkachu.com` | Polkachu documents its own public RPC, API, gRPC and node infrastructure: https://www.polkachu.com/about_us |
| `ankr` | `rpc.ankr.com` | Ankr documents its RPC endpoint family at rpc.ankr.com: https://www.ankr.com/docs/api-reference/ |
| `onfinality` | `*.api.onfinality.io` | OnFinality publishes its supported RPC network endpoints: https://onfinality.io/en/networks |
| `lavenderfive` | `rpc.lavenderfive.com` | Lavender.Five publishes its RPC host and chain paths in its infrastructure docs: https://www.lavenderfive.com/tools/terra2/rpc |
| `qubelabs` | `axelar-rpc.qubelabs.io` | Axelar's official endpoint directory lists this exact Qubelabs RPC: https://docs.axelar.dev/infrastructure/network/endpoints |
| `dwellir` | `asset-hub-polkadot-rpc.n.dwellir.com` | Dwellir's public endpoint directory lists this exact Asset Hub endpoint: https://www.dwellir.com/public-rpc-endpoints |
| `nodestake` | `rpc.hippo.nodestake.org` | NodeStake's Hippo mainnet page lists its RPC endpoint: https://nodestake.org/networks/hippo/mainnet?tab=endpoints |
| `shazoes` | `hippo-mainnet-rpc.shazoes.xyz` | NodesHub's Hippo RPC monitoring directory attributes this endpoint to Shazoes: https://services.nodeshub.net/mainnet/hippo/rpc |
| `nodeshub` | `hippo.rpc.nodeshub.online` | NodesHub's Hippo mainnet endpoint page lists this exact RPC: https://services.nodeshub.net/mainnet/hippo |
| `alchemy` | `gensyn-mainnet.g.alchemy.com` | Alchemy's Gensyn RPC page lists this exact mainnet endpoint: https://www.alchemy.com/rpc/gensyn |

The runtime maps `publicnode_allnodes` to the operator identity `allnodes`.
It maps each other accepted label to its own operator identity. Two endpoints
from the same operator never count as two independent providers.

## Not accepted for halt-confirmation quorum

- `drpc_gateway`: gateway/aggregator, deliberately excluded.
- Any other configured label not listed in the accepted table remains
  unverified until authoritative evidence and an exact host mapping are added.
- Any unknown label, missing label, or hostname that does not match its
  accepted domain is treated as an unknown provider.

## Safety rule

Every configured endpoint must respond, every endpoint must map to a documented
provider identity, and every provider identity must be distinct before
independent-operator quorum can be considered verified. A strict responding
height majority is still required by the halt-confirmation logic.

This is intentionally conservative. Provider availability, hostname diversity,
or matching block heights alone do not prove independent infrastructure.

## Additional exact official endpoints

| Configured label | Accepted endpoint host | Public evidence |
|---|---|---|
| `celo_clabs` | `forno.celo.org` | Celo documentation identifies Forno as a cLabs-hosted node service: https://docs.celo.org/build/tools/dev-environments/hardhat |
| `polkadot_official` | `rpc.polkadot.io` | Polkadot Developer documentation uses this exact endpoint for Polkadot node access: https://docs.polkadot.com/reference/tools/py-substrate-interface/ |
| `trongrid` | `api.trongrid.io` | TronGrid documents this exact Mainnet URL and describes its hosted, load-balanced full-node service: https://www.trongrid.io/documents and https://www.trongrid.io/ |
| `sui_foundation` | `graphql.mainnet.sui.io` | Sui documentation publishes this exact Mainnet GraphQL RPC endpoint: https://docs.sui.io/develop/accessing-data/graphql/query-with-graphql |

These identities are exact-host matches. The Sui endpoint is identified even when
its paired credentialed Ankr endpoint is skipped; that network is not counted as
independence-verified unless every configured endpoint responds.
