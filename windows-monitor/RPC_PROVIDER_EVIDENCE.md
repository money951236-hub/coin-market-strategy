# RPC provider identity evidence register

This file records public evidence used to review the labels in `chains.json`.
A provider label is not, by itself, proof that two RPC endpoints have independent
operators. Production quorum must remain conservative.

## Publicly supported provider identities

| Configured label | Public evidence | What the source supports | Limitation |
|---|---|---|---|
| `publicnode_allnodes` | https://www.publicnode.com/ | PublicNode's FAQ says PublicNode is powered by Allnodes. | Treat PublicNode endpoints under this single operator identity; do not count PublicNode and Allnodes as separate providers. |
| `polkachu` | https://www.polkachu.com/about_us ; https://www.polkachu.com/public_rpc | Polkachu describes its own validator/node infrastructure and public RPC service. | Endpoint ownership still needs to match the configured host. |
| `onfinality` | https://onfinality.io/en/about-us ; https://onfinality.io/en/api-service | OnFinality describes its managed blockchain infrastructure and RPC APIs. | Endpoint ownership still needs to match the configured host. |
| `ankr` | https://www.ankr.com/docs/rpc-service/overview/ | Ankr documents its own globally distributed node infrastructure and Web3 RPC service. | Endpoint ownership still needs to match the configured host. |
| `lavenderfive` | https://www.lavenderfive.com/api ; https://www.lavenderfive.com/tools | Lavender.Five describes its public RPC, API and node infrastructure. | Endpoint ownership still needs to match the configured host. |
| `dwellir` | https://www.dwellir.com/ ; https://www.dwellir.com/networks | Dwellir describes its multi-chain RPC and bare-metal node infrastructure. | Endpoint ownership still needs to match the configured host. |
| `alchemy` | https://www.alchemy.com/docs/chains | Alchemy documents its own chain APIs using standard JSON-RPC. | Endpoint ownership still needs to match the configured host. |

## Labels requiring further verification

- `qubelabs`: no authoritative endpoint-to-operator evidence recorded yet.
- `nodestake`: no authoritative endpoint-to-operator evidence recorded yet.
- `shazoes`: no authoritative endpoint-to-operator evidence recorded yet.
- `nodeshub`: no authoritative endpoint-to-operator evidence recorded yet.
- `drpc_gateway`: gateway/aggregator label; deliberately excluded from independent-operator quorum.

## Safety rule

Do not promote an endpoint to a verified independent operator solely because its
hostname differs from another endpoint. Require an official provider statement,
a documented endpoint listing, or other direct evidence tying that hostname to
the operator. If uncertain, keep the provider identity unknown and do not use it
to confirm a network halt.
