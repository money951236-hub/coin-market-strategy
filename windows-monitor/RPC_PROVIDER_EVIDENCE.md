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

The runtime maps `publicnode_allnodes` to the operator identity `allnodes`.
It maps each other accepted label to its own operator identity. Two endpoints
from the same operator never count as two independent providers.

## Not accepted for halt-confirmation quorum

- `drpc_gateway`: gateway/aggregator, deliberately excluded.
- `qubelabs`, `dwellir`, `nodestake`, `shazoes`, `nodeshub`, and
  `alchemy`: configured labels remain unverified by the production audit
  until authoritative evidence and an exact host mapping are added.
- Any unknown label, missing label, or hostname that does not match its
  accepted domain is treated as an unknown provider.

## Safety rule

Every configured endpoint must respond, every endpoint must map to a documented
provider identity, and every provider identity must be distinct before
independent-operator quorum can be considered verified. A strict responding
height majority is still required by the halt-confirmation logic.

This is intentionally conservative. Provider availability, hostname diversity,
or matching block heights alone do not prove independent infrastructure.
