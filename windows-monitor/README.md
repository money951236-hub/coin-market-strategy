# ChainPulse Windows — 블록 생성 감시 (개발 빌드)

## 현재 구현 범위
- Windows 데스크톱 UI, 10초 주기 폴링, CSV 기록, 중단 의심/복구 팝업.
- 현재 등록된 네트워크 설정을 이용합니다. BTC, ETH, TRX, XRP, NEAR, XLM, HBAR 등 추가 네트워크 어댑터가 포함되어 있습니다.
- RPC가 응답하지 않는 것은 블록 생성 중단과 별도로 표시합니다.
- 높이 변화가 일정 시간 없을 때만 중단 의심으로 표시합니다.
- 한 개 RPC만 등록된 네트워크는 단일 공급자 장애 가능성을 배제할 수 없어 "확정"으로 표시하지 않습니다.
- 감시 기록은 %LOCALAPPDATA%\ChainPulse\events.csv 에 저장됩니다.

## 네트워크 감시와 거래소 입출금 상태의 차이
- 거래소 공개 마켓 목록은 거래 페어/티커 목록이지, 해당 자산의 실제 입출금 네트워크 목록이 아닙니다.
- 업비트의 전체 입출금 네트워크 상태 조회는 인증 API(`/v1/status/wallet`)라 API 키가 필요합니다. 빗썸은 인증 없는 공개 멀티체인 API(`/public/assetsstatus/multichain/ALL`)를 사용하므로 키가 필요하지 않습니다.
- 따라서 공개 마켓 목록에서 티커가 확인되더라도 실제 체인 연결이 확인되지 않으면 네트워크 미매핑으로 남겨둡니다.

## 선택적 업비트 공식 상태 연동
- 업비트 API 키를 앱의 '업비트 API 설정'에서 선택적으로 등록하면 `/v1/status/wallet`을 60초 간격으로 조회합니다. API 키는 Windows 자격 증명 관리자에 저장하고 저장소나 채팅으로 전송하지 않습니다. 업비트 공식 문서상 이 API는 별도 권한 그룹 없이 호출 가능하며, 호출 PC의 공인 IP를 API 키 허용 목록에 등록해야 합니다. 이 기능은 읽기 전용으로 지갑/블록 상태를 조회하며 매매 기능은 없습니다.
- 업비트 공식 상태는 거래소가 제공하는 보조 신호입니다. `delayed`/`inactive`는 거래소 측 이상 상태로 경고하며, 외부 RPC 결과와 교차 확인해야 실제 체인 중단으로 판단할 수 있습니다.

- 빗썸은 공개 멀티체인 API(`/public/assetsstatus/multichain/ALL`)를 60초 간격으로 조회합니다. 응답의 `currency`, `net_type`, `deposit_status`, `withdrawal_status`를 사용해 자산별 네트워크와 입출금 가능 상태를 분리합니다. 이 공개 API는 API 키 없이 동작합니다.

- 업비트 응답의 공식 필드명 `block_elapsed_minutes`를 읽어 마지막 블록 갱신 후 경과한 분도 표시합니다. 네트워크 매핑은 식별자 `net_type`만 사용하며 티커나 표시용 이름으로 추측하지 않습니다. 코인 티커만으로 체인을 추정하지 않습니다.

## 중요한 커버리지 한계
이 초기 버전은 업비트·빗썸의 모든 상장 코인/모든 입출금 네트워크를 완전히 매핑한 버전이 아닙니다. 현재 JSON에 등록된 네트워크만 감시합니다. ERC-20 등 토큰은 토큰별로 별도 블록이 생성되지 않으므로 기반 체인(예: Ethereum)을 매핑해야 합니다. 같은 티커가 여러 네트워크에 존재하는 경우 네트워크별 등록이 필요합니다. 거래소의 상장 목록과 입출금 네트워크를 자동 수집·매핑하는 후속 작업이 필요합니다.

## 빌드
GitHub Actions의 "Build Windows installer" 워크플로를 실행하면 Windows용 단일 EXE가 Artifact로 생성됩니다. 이 워크플로 성공 전에는 실행 파일이 준비된 것이 아닙니다.

## 알림 동작
중단 의심이 처음 감지되면 팝업/시스템 알림음이 발생합니다. 감시 중에는 30초 간격으로 재알림합니다. 복구가 감지되면 별도 팝업이 표시됩니다. 앱이 실행 중이고 PC가 켜져 있으며 인터넷 연결이 유지되는 동안에만 동작합니다.


## 보조 RPC 후보 추가 (2026-12-14)
- Kava, Akash, Polygon PoS, Solana, Aptos, Algorand, Cardano, Polkadot, TRON, XRP Ledger, NEAR에 별도 운영 주체의 공개 RPC 후보를 추가했습니다.
- 후보 URL 등록은 가용성 검증 완료를 의미하지 않습니다. 다음 CI의 live RPC report에서 응답 여부와 높이를 확인하고, 실패 후보는 교체해야 합니다.
- 동일 사업자가 운영하는 서로 다른 도메인은 독립적인 장애 도메인으로 간주하지 않도록 추후 운영 주체 메타데이터를 보강해야 합니다.
- 현재 거래소별 전체 코인-네트워크 매핑은 미완성입니다. API 응답의 실제 네트워크 식별자와 체인 식별자를 검증하기 전에는 미매핑 상태로 유지합니다.


## 공식 거래소 API 문서 확인 (2026-12-14)
- 업비트 `/v1/status/wallet`은 JWT 인증이 필요합니다. 빗썸의 멀티체인 상태는 인증 없는 공개 API를 사용합니다.
- `currency`는 자산 티커, `net_type`은 실제 입출금 체인 식별자입니다. 동일 자산이 여러 네트워크에 존재하면 `currency + net_type` 조합별로 별도 항목을 유지합니다.
- `network_name`은 화면 표시용이며 네트워크 자동 매핑의 기준으로 사용하지 않습니다. 미확인 `net_type`은 미매핑 상태로 남깁니다.
- 거래소의 `block_state` 및 `block_elapsed_minutes`는 거래소가 제공하는 참고 신호이며, 외부 RPC 합의 결과와 독립적으로 표시합니다.


## Tezos RPC failover update (2026-12-14)
- Live probe recorded a timeout on `https://mainnet.api.tez.ie`; it has been removed from the active Tezos list.
- Added TezBeta (`https://rpc.tzbeta.net`) and SmartPy (`https://mainnet.smartpy.io`) alongside TzKT (`https://rpc.tzkt.io/mainnet`). Tezos documentation lists TezBeta, SmartPy, and TzKT as public mainnet RPC providers. These remain subject to our own CI probe and operational checks.
- 빗썸 공개 멀티체인 상태 API는 별도 인증 없이 조회하며, API 오류·응답 형식 오류는 체인 중단과 분리해 표시합니다.


## Celestia secondary RPC (2026-12-14)
- Added `https://rpc.celestia.pops.one` as a second Celestia mainnet CometBFT RPC. The endpoint is listed by Celestia's Mainnet Beta documentation as a community consensus endpoint. It is a community-operated endpoint without a production SLA; it must pass the live CI probe before being treated as currently reachable.


## MediBloc secondary RPC (2026-12-14)
- Added `https://medibloc-rpc.publicnode.com` as an additional Panacea mainnet CometBFT RPC. PublicNode lists this endpoint as MediBloc mainnet RPC; MediBloc's own mainnet repository continues to identify `https://rpc.gopanacea.org` as its RPC endpoint.
- This is an independently operated community provider, not a MediBloc-operated node. Live CI probing is informational and does not establish an uptime guarantee.


## Cronos POS fallback RPC and Stellar adapter preparation (2026-12-14)
- Added `https://cryptocom-rpc.polkachu.com` as a second Cronos POS mainnet CometBFT endpoint. The endpoint is listed for Cronos POS Mainnet by Cosmos Directory and CompareNodes; it is operated by Polkachu, separate from the existing PublicNode/Allnodes endpoint.
- Added a Stellar Soroban `getLatestLedger` adapter path and mocked unit tests. No mainnet Soroban URL is configured yet: Stellar's ecosystem infrastructure list says there is no SDF-hosted public mainnet RPC and points users to third-party providers. Do not treat the Horizon endpoint as a Soroban RPC endpoint.
- Sui Foundation's public mainnet GraphQL URL is documented but rate-limited; Hedera Hgraph REST requires an API key. These are not added as unauthenticated alternatives.


## Stellar mixed Horizon/Soroban monitoring (2026-12-14)
- Added `https://soroban-rpc.mainnet.stellar.gateway.fm` as a third-party Stellar mainnet Soroban JSON-RPC endpoint, using `getLatestLedger`.
- Kept `https://horizon.stellar.org` on the Horizon REST adapter. The two endpoint protocols are configured separately and both report the Stellar ledger sequence; they are not interchangeable APIs.
- The Soroban provider is a third-party endpoint, not operated by the Stellar Development Foundation. Provider availability and rate limits may change; CI live probing is the current connectivity check.


## Per-endpoint live RPC smoke checks (2026-12-14)
- The live smoke probe now uses `rpc_type_by_endpoint` when configured, so a mixed-protocol network such as Stellar is tested against the correct Horizon or Soroban adapter for each endpoint.


## Soroban getLatestLedger request format fix (2026-12-14)
- The live probe identified that the Soroban endpoint expects an object for `params`, not an array. The adapter now sends `params: {}`. A successful live endpoint response is still pending a fresh probe.

## Hedera Hgraph second-provider support (2026-12-14)
- Added Hgraph mainnet mirror REST endpoint `https://hedera.hgraph.com` alongside the public Hedera mirror node. The adapter requests `/api/v1/blocks?limit=1&order=desc` from both providers.
- Hgraph authentication uses the documented `X-API-KEY` request header. The optional key is entered in the app's Hedera settings and stored with Windows Credential Manager (keyring); it is not written to chains.json or committed.
- Without a Hgraph key, that endpoint is explicitly skipped and reported as an auth configuration issue; the public Hedera endpoint continues to be checked. A missing key is not treated as a chain halt.
- Source: Hgraph REST overview and endpoint authorization docs. This integration still requires a user-issued key and a live authenticated smoke test.

## Sui Ankr secondary GraphQL provider (2026-12-14)
- Added the Ankr Sui Mainnet GraphQL endpoint as an optional secondary provider. Its endpoint URL uses a runtime API-key placeholder and the key is read from Windows Credential Manager.
- The key is never written to the tracked config or CI. Error text redacts the key before reporting.
- Without a key, the Ankr endpoint is skipped as a credential configuration issue; the public Sui Foundation GraphQL endpoint remains active.
- Ankr documents this GraphQL endpoint as Premium-only. Users should confirm plan/price before creating or entering a key.
- Source: https://www.ankr.com/docs/rpc-service/chains/chains-api/sui/graphql/


## 거래소 블록 높이와 외부 RPC 비교 (2026-12-14)
- 업비트 공식 지갑 상태의 블록 높이/마지막 갱신 경과 정보가 있을 때, 동일한 명시적 `net_type`으로 매핑된 체인의 외부 RPC 합의 높이와 비교합니다. 빗썸 공개 멀티체인 API는 입금/출금 가능 여부만 제공하므로 블록 높이 비교에는 사용하지 않습니다.
- 외부 RPC가 최소 2곳에서 같은 높이에 합의하고, 그 관측이 2분 이내이며, 거래소의 블록 갱신 경과가 5분 이상이고 외부 높이가 더 높은 경우에만 "갱신 지연 후보" 참고 경고를 냅니다.
- RPC 응답 불일치, 한 곳만 응답, 오래된 관측, 거래소 높이 누락 시 비교 경고를 내지 않습니다. 이 신호만으로 체인 중단을 확정하지 않습니다.
- 업비트 문서는 입출금 상태 정보가 실제 상태보다 수 분 지연될 수 있다고 명시합니다. 빗썸 공개 멀티체인 API는 블록 높이가 아니라 네트워크별 입금/출금 플래그를 제공합니다.


## 빗썸 공개 멀티체인 API 실측 (2026-12-14)
- 인증 없는 `/public/assetsstatus/multichain/ALL` 호출이 HTTP 200, API 상태 코드 `0000`으로 응답했습니다.
- 실측 응답은 `data` 배열이며 542개 자산-네트워크 행을 반환했습니다. 각 행의 필드는 `currency`, `net_type`, `deposit_status`, `withdrawal_status`였습니다.
- `/public/network-info`도 인증 없이 조회해 HTTP 200, API 상태 코드 `0000`으로 확인했습니다. 이 API는 131개 네트워크의 `net_type`과 표시명 `net_name`을 반환합니다. 앱은 `net_name`을 화면 표시용으로만 사용하고, 체인 매핑은 계속 `net_type`의 명시적 매핑으로만 수행합니다.
- 현재 확인된 네트워크 매핑에는 `ARB_ETH`→Arbitrum One, `OP_ETH`→Optimism, `AVAX`→Avalanche C-Chain, `BSC`→BNB Smart Chain, `BASE_ETH`→Base, `DOT`→Polkadot Asset Hub 등이 포함됩니다. `DOT`은 Polkadot Relay Chain과 별도 등록했습니다. 두 Polkadot 네트워크는 같은 것으로 취급하지 않습니다.
- 현재 ChainPulse는 71개 네트워크 설정을 보유합니다. 빗썸의 131개 고유 net_type 중 68개를 정확한 식별자로 매핑했으며, 63개는 미지원 상태로 남겨둡니다. 이 수는 상장 코인 수가 아니라 네트워크 식별자 수입니다.
- 앱은 입금/출금 플래그를 각각 표시하고, 두 플래그 조합을 `working`, `withdraw_only`, `deposit_only`, `paused`로 변환합니다. 블록 높이나 블록 생성 상태로 해석하지 않습니다.
- 네트워크 매핑은 `net_type`만 사용합니다. 확인되지 않은 식별자는 미매핑으로 표시하며, 자산 티커나 네트워크 표시명으로 추측하지 않습니다.


## 빗썸 추가 EVM 네트워크 (2026-12-14)
- 빗썸 네트워크 카탈로그에서 식별된 KAIA, ETC, FLR, SGB, CFX, CORE, CRO를 각각 Kaia, Ethereum Classic, Flare, Songbird, Conflux eSpace, Core DAO, Cronos POS로 매핑했습니다.
- 각 체인은 공개 RPC 두 곳을 설정하고 CI에서 실제 블록 높이 응답을 검사합니다. 등록 URL 자체가 성공적인 운영 가용성을 보장하지 않으며, 실패 endpoint는 live report에서 별도로 확인합니다.


## 추가 Ethereum L2 네트워크 (2026-12-14)
- 빗썸 네트워크 식별자 LINEA, SCROLL_ETH, ZK_ETH, TAIKO_ETH, MANTA_ETH를 각각 Linea, Scroll, zkSync Era, Taiko, Manta Pacific으로 매핑했습니다.
- 각 네트워크는 공개 EVM RPC 두 곳을 설정했으며, 실제 응답 여부는 최신 CI live report에서 확인합니다.


## 추가 EVM 네트워크 (2026-12-14)
- 빗썸 네트워크 식별자 BERA, S, HYPE, FRAX, RON을 각각 Berachain, Sonic, HyperEVM, Fraxtal, Ronin으로 매핑했습니다.
- 각 네트워크는 공식 또는 공개 RPC 두 곳을 사용하도록 설정하고, CI에서 실제 블록 높이 응답을 검증합니다.


## 추가 EVM 네트워크 매핑 (2026-12-14)
- REI, ETHW, META, MTL_ETH를 각각 REI Network, EthereumPoW, Metadium, Metal L2로 등록했습니다.
- 각 RPC URL은 해당 네트워크 문서 또는 공식 네트워크 안내에서 확인한 엔드포인트입니다. 현재 이 4개 네트워크는 공개 RPC 공급자 1곳만 설정되어 있어, 중단 의심 알림의 신뢰도가 2곳 이상 합의된 네트워크보다 낮습니다. 공급자 장애와 체인 중단을 구분하기 위해 UI에서도 단일 RPC 응답임을 명시합니다.


## 추가 네트워크 (2026-12-14)
- Osmosis(OSMO): 공식 RPC와 PublicNode CometBFT RPC를 함께 등록했습니다.
- IoTeX(IOTX): IoTeX Foundation 공개 EVM RPC와 Fastblocks RPC를 등록했습니다. 이전 Ankr 주소는 403 응답, OnFinality 주소는 블록 높이 지연이 커 검사에서 제외했습니다.
- Zircuit(ZRC_ETH): 공식 통합 RPC 한 곳만 등록했습니다. dRPC 대체 주소는 400 응답으로 제외했으며, 현재 단일 공급자 신뢰도입니다.
- MegaETH(MEGA_ETH): MegaETH 공식 RPC와 dRPC RPC를 등록했습니다.
- 이들 주소는 공개 문서에서 확인한 메인넷 주소이며, 실제 응답/블록 높이 합의 여부는 CI 실시간 검사 결과로 별도 확인합니다. 네트워크별 RPC가 둘 이상 응답하더라도 동일 운영 주체 또는 동일 백엔드일 가능성을 완전히 배제할 수 없으므로, 다중 RPC는 운영 독립성의 절대 보증이 아닙니다.


## EVM 네트워크 식별자 분리 (2026-12-14)
- Sei EVM(`SEIEVM`)은 기존 Cosmos 기반 Sei(`SEI`)와 별도 네트워크 설정으로 분리했습니다. EVM RPC는 Sei Foundation 및 PublicNode 주소를 사용합니다.
- World Chain(`WLD_ETH`)과 BOB(`BOB`)을 각각 독립된 EVM 네트워크로 등록했습니다.
- 같은 프로젝트 이름이라도 합의/실행 네트워크가 다르면 별도 감시 대상으로 유지합니다.

## RPC 블록 높이 불일치 검사
- CI 실시간 보고서는 단순 HTTP/RPC 응답 성공 외에 네트워크별 블록 높이 합의 상태도 기록합니다.
- 두 곳 이상이 1블록 이내로 일치하면 `quorum`, 한 곳만 응답하면 `single`, 복수 응답 높이가 크게 벌어지면 `divergent`로 분류합니다.
- 연결은 되지만 오래된 블록 높이를 반환하는 RPC를 정상적인 독립 확인자로 오인하지 않도록 하는 진단 기능입니다. 이 검사는 CI 스냅샷이며 연속적인 체인 생존 보증은 아닙니다.


## 추가 네트워크 (2026-12-14)
- Chiliz Chain(`CHZ`): 공식 문서에 공개된 Ankr 및 PublicNode EVM RPC를 등록했습니다.
- MANTRA Chain(`MANTRA`): 공식 문서의 메인넷 EVM RPC를 등록했습니다. 현재 공식 단일 공급자이므로 단일 RPC 신뢰도로 분류됩니다.
- Allora(`ALLO`): 공식 문서의 mainnet CometBFT RPC를 등록했습니다. 현재 단일 공급자입니다.
- Babylon Genesis(`BABY`): PublicNode와 Polkachu의 CometBFT RPC를 등록했습니다.
- 테스트넷 주소는 메인넷 감시에 사용하지 않으며, 빗썸 net_type 식별자 기준으로만 매핑합니다.

## 추가 Substrate/EVM 네트워크
- Astar(`ASTR`): 공식 Astar EVM RPC 및 1RPC를 등록했습니다.
- Kusama(`KSM`): PublicNode와 Polkadot RPC를 등록했습니다.
- Avail(`AVAIL`): PublicNode와 OnFinality의 Substrate RPC를 등록했습니다.
- Polymesh(`POLYX`): Polymesh 공식 HTTP RPC를 등록했습니다. 현재 공식 단일 RPC이므로 단일 공급자 신뢰도입니다.
- Kusama는 Polkadot Asset Hub와 다른 relay-chain이며, Astar의 EVM 블록 높이는 Astar 메인넷 실행 계층을 기준으로 감시합니다.

## 추가 네트워크
- MEVerse(`MEV`): MEVerse 메인넷 EVM RPC와 Thirdweb RPC를 등록했습니다. RouteMe 공개 주소는 실시간 검사에서 429 rate limit을 반환해 제외했습니다.
- eCash(`XEC`): eCash Chronik/Esplora 호환 공개 API를 이용해 블록 높이를 감시합니다.
- 두 네트워크 모두 실제 CI 응답과 블록 높이 검사에 통과하기 전까지 최종 지원으로 간주하지 않습니다.

## 추가 Cosmos 계열 네트워크
- dYdX Chain(`DYDX`): PublicNode 및 Polkachu CometBFT RPC를 등록했습니다.
- Pocket Network(`POKT`): Pocket 공식 문서의 Sauron RPC 한 곳을 등록했습니다. Blockval 주소는 TLS 인증서의 호스트명 불일치가 확인되어 제외했으며, 현재 단일 공급자입니다.
- XPLA(`XPLA`): XPLA 공식 문서의 dimension mainnet CometBFT RPC를 등록했습니다. 현재 단일 공급자입니다.

## RPC 상태 기반 엔드포인트 정리
- Tezos의 SmartPy RPC는 CI에서 503을 반환해 제거하고, Tezos 문서에 등재된 Octez mainnet RPC(`https://tezos-mainnet.octez.io`)로 교체했습니다.
- Pocket의 보조 RPC는 TLS 호스트명 불일치로 제거했습니다. 단일 RPC만 남은 네트워크는 quorum으로 간주하지 않습니다.


## Shentu(CTK) 네트워크 매핑 추가 (2026-12-14)
- 빗썸의 정확한 `net_type=CTK`를 Shentu 메인넷(`shentu-2.2`)으로 명시 매핑했습니다. CTK 티커가 아니라 네트워크 식별자와 체인 메타데이터를 기준으로 연결합니다.
- 공개 CometBFT RPC 후보로 Anonstake와 Panthea를 등록했습니다. 두 공급자의 운영 독립성 및 지속 가용성은 보장되지 않으므로 CI 실측 결과를 확인해야 합니다.
- 빗썸 네트워크 식별자 매핑은 기존 68개에서 69개로 증가하며, 미매핑은 63개에서 62개로 감소합니다. 네트워크 설정 수는 71개에서 72개가 됩니다.


## VeChainThor(VET) 네트워크 매핑 추가 (2026-12-14)
- 빗썸의 정확한 `net_type=VET`를 VeChainThor 메인넷으로 연결했습니다.
- VeChain은 일반 EVM JSON-RPC 대신 공식 문서가 안내하는 Thor REST API를 사용하므로 전용 `vechain_rest` 어댑터로 `/blocks/best`의 블록 번호를 읽습니다.
- VeChain 공식 메인넷 노드와 VeThor 공개 노드를 등록했습니다. 실제 두 엔드포인트의 가용성과 높이 일치는 이번 CI 결과로 확인하며, 단순 등록만으로 2중 검증을 보장하지 않습니다.
- 설정 네트워크 수는 72개에서 73개, 빗썸 매핑은 69/131에서 70/131로 변경됩니다.


## Dogecoin 및 Bitcoin Cash 추가 (2026-12-14)
- 빗썸의 정확한 네트워크 식별자 `DOGE`, `BCH`를 각각 Dogecoin Mainnet과 Bitcoin Cash Mainnet으로 매핑했습니다.
- Dogecoin은 JSON-RPC `getblockcount` 공개 노드 2곳과 BlockCypher REST 높이 조회를 사용합니다. BlockCypher는 별도 응답 형식으로 처리합니다.
- Bitcoin Cash는 Bitcore, BiggestFan BCHN, Blockchair의 서로 다른 REST 응답 형식을 전용 어댑터로 처리합니다.
- 공개 엔드포인트 후보와 응답 필드의 근거는 OpenChainBench의 실측 공개 엔드포인트 목록에 기반합니다. 등록은 현재 가용성 보증이 아니며, 다음 CI live probe에서 실제 응답과 높이 합의를 확인해야 합니다.
- 도지코인 및 비트코인캐시 공식 문서의 블록 조회 방식과 별개로, 외부 RPC가 실패해도 체인 중단으로 단정하지 않습니다.


## Qtum 추가 (2026-12-14)
- 빗썸의 명시적 네트워크 식별자 `QTUM`을 Qtum Mainnet에 매핑했습니다.
- Qtum 공식 문서가 안내하는 qtum.info Mainnet API의 `/info` 응답에서 `height`를 읽는 전용 어댑터를 추가했습니다.
- 현재 공개 문서에서 확인된 무인증 높이 조회처는 qtum.info 1곳뿐이므로, 이 설정은 단일 RPC 상태로 표시됩니다. RPC 1곳만으로 중단을 확정하지 않습니다.
- NOWNodes의 Qtum RPC/Blockbook API는 API 키 인증이 요구되므로 기본 공개 RPC 목록에는 포함하지 않았습니다.


## 추가 네트워크 (2026-12-14)
- WAXP: WAX Antelope 메인넷의 `/v1/chain/get_info` 응답에서 `head_block_num`을 읽으며, Greymass·EOSUSA·WAX Sweden 공개 RPC 3곳을 사용합니다.
- STEEM: Steem 공식 `condenser_api.get_dynamic_global_properties` 응답의 `head_block_number`를 읽습니다. 공개 RPC 1곳만 등록했으므로 단일 제공자 상태입니다.
- THETA: Theta 공식 문서에 안내된 Ethereum 호환 메인넷 RPC의 `eth_blockNumber`를 사용합니다. 공개 호스팅 RPC 1곳이므로 단일 제공자 상태입니다.
- 빗썸의 정확한 `net_type` 식별자만 매핑하며 티커를 근거로 네트워크를 추측하지 않습니다.


## Waves 추가 (2026-12-14)
- 빗썸의 정확한 `WAVES` 네트워크 식별자를 Waves Mainnet에 연결했습니다.
- Waves 공식 공개 노드 풀 `nodes.wavesnodes.com`의 `/blocks/height` 응답을 읽습니다.
- 기본 공개 엔드포인트는 1곳이므로 단일 제공자 상태로 취급합니다. 공식 문서가 공개 노드의 응답 캐시와 요청 제한 가능성을 안내하므로 단일 조회 실패는 체인 중단으로 확정하지 않습니다.

- WAX의 최소 경보 기준은 초당 블록 생성 특성을 고려하되, 오탐 방지를 위해 최소 60초로 설정했습니다.


## IOST 및 aelf 추가 (2026-12-14)
- IOST: 공식 IOST 문서의 `/getChainInfo` 응답에서 `head_block`을 읽습니다. 문서에 게시된 US·한국·영국 메인넷 노드 주소 3개를 사용합니다.
- ELF: aelf Main Chain의 공개 풀노드 `aelf-public-node.aelf.io`에서 공식 Web API `/api/blockChain/blockHeight`를 조회합니다. dApp sidechain 주소는 ELF 메인체인과 혼동하지 않도록 제외했습니다.
- 두 네트워크 모두 정확한 빗썸 `net_type` 식별자로만 매핑합니다.
- IOST와 aelf는 현재 공개 문서에서 안내된 블록 조회 방식으로 구성했으며, CI 실시간 검사에서 실제 응답 여부를 추가 검증합니다.

## STEEM RPC 보강 (2026-12-14)
- 기존 api.steemit.com이 CI에서 HTTP 403을 반환해 기본 목록에서 제외했습니다.
- Steem Developer 문서의 공개 노드 목록을 참고해 HTTPS 공개 노드 5곳으로 교체했습니다. 노드별 응답 차이는 높이 합의 검사로 처리하며, 단일 노드 실패는 중단 판정으로 사용하지 않습니다.


## CKB·Hive·Ontology 추가 (2026-12-14)
- CKB: Nervos 공식 문서의 공개 메인넷 RPC 두 곳에서 `get_tip_block_number`를 조회합니다.
- Hive: Hive 개발자 포털에 게시된 공개 API 노드들에서 `condenser_api.get_dynamic_global_properties`의 `head_block_number`를 조회합니다.
- Ontology: Ontology 공식 문서의 메인넷 공개 노드 4곳에서 `getblockcount`를 조회합니다.
- 세 체인은 거래소의 정확한 `net_type` 식별자만으로 연결하며, CI에서 RPC 응답을 실시간 확인합니다.

- CI 갱신: CKB·Hive·Ontology 3개 네트워크의 RPC 어댑터 단위 테스트 및 실시간 연결 검사를 추가했습니다.


## Zilliqa 2 Mainnet 추가 (2026-12-14)
- 빗썸 `ZIL` 네트워크 식별자를 Zilliqa 2 Mainnet에 정확히 연결했습니다.
- Zilliqa 공식 문서의 메인넷 RPC 두 곳과 EVM 호환 `eth_blockNumber` API를 사용합니다.
- 현재 Zilliqa 공식 안내에는 기존 ZIL의 Ethereum 이전 일정도 공지되어 있으므로, 거래소가 실제로 어떤 네트워크로 입출금을 지원하는지 별도 확인이 필요합니다. 이 감시 항목은 현재 공식 Zilliqa 2 Mainnet을 가리킵니다.

- CI 트리거: Zilliqa 2 Mainnet RPC 어댑터 단위 테스트 및 실시간 검사를 추가했습니다.


## Zilliqa 2 예정된 최종 블록 처리
- 공식 Zilliqa 마이그레이션 공지에 따라 최종 높이 `42,940,800`을 `terminal_height`로 기록했습니다.
- 해당 높이에 도달하면 ChainPulse는 `예정된 동결`로 표시하고 블록 중단 경보를 발생시키지 않습니다.
- 최종 높이 전의 정체는 기존 다중 RPC 확인 및 중단 의심 판정을 유지합니다.
- 공식 일정은 변경될 수 있으므로 배포 전 공식 마이그레이션 페이지를 재확인해야 합니다.


## NEO N3 및 MultiversX 네트워크 추가 (2026-12-14)
- 빗썸의 정확한 `NEO` 식별자를 Neo N3 메인넷에 연결했습니다. Neo 공식 RPC 문서의 `getblockcount` 메서드를 사용하며, 공개 RPC 후보 3곳을 등록했습니다.
- 빗썸의 정확한 `EGLD` 식별자를 MultiversX 메인넷에 연결했습니다. 메타체인의 `erd_highest_final_nonce`를 최종 확정 하이퍼블록 높이로 조회합니다. 메타체인 높이는 모든 샤드의 개별 높이를 대신하지 않으므로, 현재는 네트워크 공통 finality 신호로만 표시합니다.
- 두 네트워크 모두 CI live probe에서 실제 응답을 확인하기 전까지는 현재 연결 가능 여부를 확정하지 않습니다.


- CI rebuild trigger: NEO N3 and MultiversX adapters added; verify the latest live RPC report before treating them as available.

- Adapter registry test includes NEO N3 and MultiversX RPC types.


## Arweave·Filecoin·Stacks 추가 (2026-12-14)
- Arweave: 공식 노드 HTTP API `/info`의 `height`를 조회합니다. 단일 공개 게이트웨이이므로 단일 제공자 신뢰도로 표시합니다.
- Filecoin: Glif 공개 Lotus JSON-RPC의 `Filecoin.ChainHead` 응답 `Height`를 조회합니다. 단일 공개 RPC이므로 단일 제공자 신뢰도로 표시합니다.
- Stacks: Hiro 메인넷 노드의 `/v2/info` 응답 `stacks_tip_height`를 조회합니다. 단일 공개 API이므로 단일 제공자 신뢰도로 표시합니다.
- 빗썸의 정확한 `AR`, `FIL`, `STX` 네트워크 식별자만 각 체인에 연결합니다. 티커·표시명으로 네트워크를 추측하지 않습니다.
- CI에서 단위 테스트와 실제 공개 RPC 응답을 검증한 뒤 실행 파일을 배포합니다.

- CI trigger: run adapter tests and live RPC checks for the 91-network build.

- Bittensor Finney Mainnet: official Bittensor documentation identifies Finney as mainnet and describes Subtensor as Substrate-based with a 12-second block target. HTTP JSON-RPC at the documented public endpoint hostname is included only subject to live CI verification; if it does not answer, the mapping will be withheld.

- CI trigger for the 92-network Bittensor build.


## Terra Phoenix Mainnet 추가 (2026-12-14)
- 빗썸의 정확한 `net_type=LUNA2`를 Terra Phoenix Mainnet(`phoenix-1`)에 연결했습니다. 구 Terra Classic과 혼동하지 않도록 별도 체인 ID를 사용합니다.
- CometBFT `/status`에서 최신 블록 높이를 읽으며, PublicNode의 Terra RPC를 등록했습니다. 공개 제공자 1곳만 설정했으므로 단일 제공자 상태이고, RPC 응답 실패만으로 체인 중단을 판정하지 않습니다.
- 공식 Terra 문서는 `phoenix-1`을 메인넷으로 명시하고, PublicNode는 HTTPS CometBFT RPC를 안내합니다.

- CI trigger: validate Terra Phoenix LUNA2 integration, live RPC, and Windows executable.


## IOTA Mainnet 및 Terra RPC 보강 (2026-12-14)
- 빗썸의 정확한 `net_type=IOTA`를 IOTA Mainnet에 매핑했습니다. IOTA의 진행 지표는 일반적인 블록 높이가 아니라 **최종 실행 체크포인트 번호**입니다. 따라서 화면/알림은 체크포인트 진행으로 표시해야 하며 블록 높이와 동일시하지 않습니다.
- IOTA JSON-RPC `iota_getLatestCheckpointSequenceNumber`를 사용합니다. 등록한 `https://api.mainnet.iota.cafe`는 커뮤니티 공개 노드이며, 공식 IOTA 문서는 노드가 체크포인트를 저장하고 JSON-RPC를 제공한다고 설명합니다. 공개 RPC 한 곳만으로 합의 검증을 했다고 표시하지 않습니다.
- Terra Phoenix는 PublicNode 외에 Polkachu와 LavenderFive의 공개 RPC를 추가하여 복수 제공자 교차 확인을 시도합니다. 제공자 간 높이가 다르면 중단이 아니라 높이 불일치로 분류합니다.

- CI trigger: validate IOTA checkpoint RPC and multi-provider Terra height comparison.


## 94개 빌드 검증 수정
- IOTA 체크포인트 어댑터 자체 테스트 2개는 통과했으나, 전체 설정 검증 테스트의 지원 RPC 유형 목록에 `iota_checkpoint`가 누락되어 CI가 중단됐습니다. 지원 목록을 갱신해 재검증합니다.
- IOTA 메인넷은 블록이 아닌 실행된 체크포인트를 사용하므로 화면에서 체크포인트 진행으로 분류합니다. 공식 RPC 스펙은 `iota_getLatestCheckpointSequenceNumber`가 최신 실행 체크포인트 번호를 반환한다고 명시합니다.

- CI trigger: rerun 94-network build after adding IOTA adapter to supported RPC types.


## 95개 네트워크 후보: Starknet 및 Terra RPC 다중 제공자 (2026-12-14)
- 빗썸의 정확한 `net_type=STRK`를 Starknet Mainnet에 매핑했습니다. `starknet_blockNumber` JSON-RPC 메서드로 L2 블록 번호를 읽습니다.
- Starknet 공식 사이트는 공개 RPC 서비스 목록을 제공하고, Starknet.js 문서는 Zan과 Lava의 공개 Mainnet RPC를 안내합니다. PublicNode의 Starknet RPC 페이지는 실제 활성 노드와 최신 높이를 표시합니다.
- Terra Phoenix는 공개 RPC 3곳(PublicNode, Polkachu, LavenderFive)을 설정했습니다. 이들 제공자는 별도 운영 주체이므로 높이 합의를 교차 확인할 수 있습니다. 제공자 높이 차이는 체인 중단이 아니라 지연/불일치로 취급합니다.
- IOTA는 블록이 아닌 실행 체크포인트를 감시하며, 별도 `iota_checkpoint` 표시를 유지합니다.

- CI trigger: validate Starknet STRK mapping and Terra three-provider height quorum.


## 96개 네트워크 후보: TON Mainnet (2026-12-14)
- 빗썸의 정확한 `net_type=TON` 식별자를 TON Mainnet에 매핑했습니다.
- TON은 shard chain들과 이를 참조하는 masterchain 구조이므로, 최신 masterchain block의 `last.seqno`를 진행 지표로 사용합니다. 이는 모든 shard의 블록 수를 합산한 값이 아닙니다.
- JSON-RPC `getMasterchainInfo`를 사용하며 TON Center, OnFinality, Tatum 공개 RPC 3곳을 설정했습니다. TON Center는 API 키 없이도 요청을 허용하지만 1 request/second 제한을 둡니다. ChainPulse의 기본 점검 주기는 이보다 낮은 빈도입니다.
- RPC 응답은 CI에서 실시간 검증합니다. RPC 응답 실패는 네트워크 정지 판정과 구분합니다.

- CI trigger: validate TON masterchain seqno adapter, exact TON network mapping, and all 96 configured networks.


## 100개 네트워크 후보 추가 (2026-12-14)
- 빗썸의 정확한 `net_type` 식별자 `FCT2`, `BSV`, `XPR`, `VAULTA`를 각각 FirmaChain, Bitcoin SV, XPR Network, Vaulta에 연결했습니다.
- FirmaChain은 Tendermint `/status`, Bitcoin SV는 `getblockcount`, XPR/Vaulta는 Antelope `/v1/chain/get_info`의 `head_block_num`을 읽습니다.
- 공개 엔드포인트는 공식 문서/운영자 안내에 근거해 등록했습니다. 실제 응답 여부와 높이 비교는 CI 라이브 점검 보고서로 확인해야 합니다.
- Vaulta는 이번 후보 중 공개 RPC를 1곳만 등록했으므로 독립 공급자 합의가 아닌 단일 공급자 신호로 취급합니다.
- QuarkChain은 여러 shard별 높이를 따로 확인해야 하므로 단일 높이로 잘못 단순화하지 않고 미매핑 상태로 유지합니다.


## Casper 및 Mina 모니터링 후보 추가 (2026-12-14)
- 빗썸의 정확한 `CSPR` 식별자는 Casper Mainnet에, `MINA`는 Mina Mainnet에 연결했습니다.
- Casper는 공식 Mainnet JSON-RPC의 `chain_get_block` 응답에서 Version1/Version2 블록 헤더 높이를 읽습니다.
- Mina는 Mainnet GraphQL의 `networkID`가 반드시 `mina:mainnet`인지 확인한 다음 `daemonStatus.blockchainLength`를 읽습니다. Devnet 응답은 거부합니다.
- 두 체인 모두 공개 엔드포인트를 1곳만 등록했으므로 라이브 보고서에 단일 공급자 신호로 표시됩니다. 독립 노드 합의가 아닙니다.
- 실제 응답 및 실행 파일 생성은 CI 라이브 RPC 검사와 빌드가 끝난 후에만 완료로 간주합니다.


## Bifrost Network BFC 추가 후보 (2026-12-14)
- 빗썸의 정확한 `BFC` 식별자를 Bifrost Network Mainnet에 연결했습니다. Bifrost Network 공식 문서는 Mainnet Chain ID 3068과 두 공개 RPC를 안내합니다.
- Bifrost Network의 네이티브 토큰은 BFC이며, 별개의 Bifrost Polkadot parachain 토큰 BNC와 혼동하지 않습니다.
- 두 RPC의 EVM `eth_blockNumber` 응답 및 높이 일치 여부는 CI 라이브 검사로 확인합니다.


## EVM mainnet 확장 후보 5개 추가 (2026-12-14)
- 빗썸의 정확한 식별자 `MON`, `SOMI`, `XPL`, `0G`, `MERL_BTC`를 각각 Monad, Somnia Global L1, Plasma, 0G Aristotle, Merlin Chain에 연결했습니다.
- EVM 표준 `eth_blockNumber`로 최신 높이를 조회합니다.
- Monad는 공식 문서에 기재된 3개 공개 RPC를 사용합니다. Somnia, Plasma, 0G, Merlin은 이번 단계에서 확인한 공개 Mainnet RPC를 각각 1개씩 등록했으며 단일 공급자 신호로 취급합니다.
- 실제 응답/체인 높이와 실행 파일 생성 여부는 CI 라이브 검사 후 보고합니다.


## Initia, Vana, MAP Protocol, Verona 추가 후보 (2026-12-14)
- 빗썸의 정확한 `INIT`, `VANA`, `MAPO`, `VERONA` 식별자를 각각 Initia Mainnet, Vana Mainnet, MAP Protocol Mainnet, Verona Mainnet(XION)으로 연결했습니다.
- Initia와 Verona는 CometBFT/Tendermint `/status`, Vana와 MAP Protocol은 EVM `eth_blockNumber`를 조회합니다.
- 각 체인은 2~3개 공개 RPC를 등록했으며, 실제 높이 응답과 일치 여부는 CI 보고서로 확인합니다.


## Enjin Relaychain 및 ARK 추가 후보 (2026-12-14)
- 빗썸의 정확한 `ENJ` 식별자는 ENJ가 네이티브 토큰인 Enjin Relaychain Mainnet으로 연결했습니다. Enjin 공식 문서의 Relaychain RPC를 사용합니다.
- 빗썸의 `ARK` 식별자는 ARK Mainnet으로 연결했습니다. ARK 공개 API `/blockchain` 응답의 `data.block.height`를 읽습니다.
- Enjin은 공식 RPC 1곳, ARK는 공개 API 1곳이므로 단일 공급자 신호로 취급합니다. 실제 응답 검증은 CI 보고서에서 확인합니다.

- Vana 공개 노드는 검증 과정에서 비공식 대체 주소 2곳의 응답이 불안정해 제외하고, 공식 공개 Mainnet RPC `https://rpc.vana.org`만 남겼습니다.


## Ardor 및 Sia 추가 후보 (2026-12-14)
- 빗썸의 정확한 `ARDR` 식별자는 Ardor Mainnet에, `SC`는 Sia Mainnet에 연결했습니다.
- Ardor는 공개 노드의 `getBlockchainStatus`에서 `numberOfBlocks - 1`을 높이로 계산하고 Testnet 응답은 거부합니다.
- Sia는 SiaScan의 공개 Explorer API `/explorer/tip`에서 최신 체인 높이를 조회합니다.
- 두 네트워크의 실제 공개 API 응답 여부는 CI 라이브 점검에서 확인합니다. 응답이 없거나 응답 형식이 다르면 실행 파일에 포함하더라도 미응답으로 분리하고, 중단 경보로 오인하지 않습니다.


## Robinhood Chain, HPP 및 LumiWave 추가 후보 (2026-12-14)
- 빗썸의 정확한 `ROBINHOOD`, `HPP`, `LWP` 식별자를 각각 Robinhood Chain Mainnet, HPP Mainnet, LumiWave Protocol Mainnet에 연결했습니다.
- Robinhood Chain과 HPP는 EVM `eth_blockNumber`, LumiWave는 CometBFT/Tendermint `/status`로 높이를 확인합니다.
- Robinhood는 공식 공개 RPC와 OnFinality 공개 RPC를 사용합니다. HPP와 LumiWave는 공개 Mainnet RPC 1곳을 사용하므로 단일 공급자 신호입니다.


## Katana, Stable, Ritual, Pharos 추가 후보 (2026-12-14)
- 빗썸의 정확한 `KAT`, `STABLE_USDT`, `RITUAL`, `PROS` 식별자를 각각 Katana Mainnet, Stable Mainnet, Ritual Mainnet, Pharos Mainnet에 연결했습니다.
- 네트워크별 공식 문서의 Chain ID와 공개 RPC 안내를 기준으로 등록했으며, EVM `eth_blockNumber`를 조회합니다.
- Katana, Stable, Pharos는 복수 공개 RPC를, Ritual은 공식 공개 RPC 1곳을 사용합니다. 실제 연결과 높이 일치는 CI 보고서로 확인합니다.


## QuarkChain QKC 루트 체인 및 8개 샤드 분리 감시
- 빗썸의 정확한 `net_type=QKC`를 QuarkChain Root Chain에 연결했습니다. 티커만으로 네트워크를 추측하지 않습니다.
- 공식 개발자 API 문서에 따라 루트 체인은 JSON-RPC `getRootBlockByHeight`(높이 인자를 생략하면 최신 높이)로 조회합니다. 루트 RPC는 공식 Explorer가 게시한 fullnode 두 곳입니다.
- Shard 0~7은 각각 별도 EVM RPC와 별도 ChainPulse 항목으로 추가했습니다. 공식 문서의 Chain ID는 100001~100008입니다. 샤드 높이를 서로 합산하거나 루트 높이와 직접 비교하지 않습니다.
- 루트 RPC 2곳은 높이 교차확인을 시도하고, 샤드별 RPC는 각 1곳뿐이므로 단일 제공자 신뢰도로 취급합니다. RPC 실패만으로 체인 중단을 확정하지 않습니다.
- 샤드 구조는 변경될 수 있으므로 CI 라이브 RPC 결과를 확인하고, 공식 Explorer의 샤드 목록이 바뀌면 설정도 갱신해야 합니다.


## Ardor 공개 API 검증 결과 갱신
- 초기 후보 주소 `ardor.tools`는 CI에서 응답하지 않아 제외했습니다.
- 이후 Jelurida 공식 공개 노드 `https://ardor.jelurida.com`의 `/nxt?requestType=getBlockchainStatus` 응답을 확인해 ARDR 감시를 다시 추가했습니다.
- `numberOfBlocks - 1`을 최신 높이로 사용하며, 현재 CI 라이브 검사에서 응답이 확인된 경우에만 사용합니다.


## peaq, DATA Network, Hippo Protocol, Gensyn 추가 후보 (2026-12-14)
- 빗썸의 정확한 `PEAQ`, `DATA`, `HP`, `GENSYN` 식별자를 각각 peaq Mainnet, DATA Network Mainnet, Hippo Protocol Mainnet, Gensyn Mainnet에 연결했습니다.
- peaq, DATA, Gensyn은 EVM `eth_blockNumber`, Hippo는 CometBFT/Tendermint `/status`를 조회합니다.
- DATA와 Hippo는 복수 공개 RPC를 등록했고, peaq와 Gensyn은 이번 단계에서 확인한 공개 RPC 1곳을 사용합니다. 라이브 연결 성공과 높이 일치 여부는 CI 보고서에서 확인합니다.


## Stratis/Xertra EVM 및 Arc 추가 후보 (2026-12-14)
- 빗썸의 정확한 `STRAX` 식별자는 2025년 거래소 네트워크 업그레이드와 Stratis EVM 메인넷 사양을 대조해 Stratis/Xertra EVM Mainnet(Chain ID 105105)에 연결했습니다.
- `ARC`는 Arc Mainnet(Chain ID 5042)에 연결했습니다.
- 두 네트워크 모두 EVM `eth_blockNumber`를 사용하며, 각 2~3개 공개 RPC의 실제 응답과 체인 높이는 CI에서 확인합니다.


## 공개 RPC 목록 정리 (2026-12-14)
- 라이브 점검에서 429/403, DNS 실패 또는 연결 시간 초과가 확인된 중복 공개 RPC 5개를 제거했습니다.
- 각 네트워크의 나머지 정상 응답 노드는 유지했으며, 단일 노드만 남은 네트워크는 낮은 신뢰도 신호로 분류합니다. 한 제공자의 장애를 체인 중단으로 오인하지 않도록 합니다.


## ICP 네트워크 범위 지정 모니터 추가 (2026-12-14)
- ICP 전체를 단일 체인 높이로 취급하지 않습니다. 공식 시스템 캐니스터 문서상 ICP Ledger(`ryjl3-tyaaa-aaaaa-aaaba-cai`)는 NNS 서브넷(`tdb26-…-eqe`)에서 실행됩니다.
- 따라서 빗썸의 `ICP` 식별자는 전체 Internet Computer가 아니라 ICP Ledger가 위치한 NNS 서브넷의 공개 Dashboard API 블록 높이를 감시합니다.
- 이 값은 공식 IC Dashboard의 서브넷별 block-heights API에서 읽는 지표입니다. 단일 API 공급자이며 일반 RPC 노드 합의가 아니므로 낮은 신뢰도 상태로 표시합니다.

## Ardor ARDR 및 Canton CC 추가
- 빗썸의 정확한 `net_type=ARDR`는 Ardor Mainnet의 `getBlockchainStatus` API에 연결합니다. 응답의 `numberOfBlocks - 1`을 최신 높이로 사용하고 testnet 응답은 거부합니다.
- Canton(CC)은 기존 Super Validator Scan 주소 3곳에서 HTTP 403이 확인되어 제외했으나, 이후 Canton Nodes가 제공하는 별도 무료 공개 API `https://api.cantonnodes.com/v0/round-of-latest-data`를 확인해 최신 데이터 라운드 지표로 다시 연결했습니다.
- LUK(Luniverse)는 고객별 private chain 환경이라 공개 공통 RPC가 확인되지 않았고, PCI(PayProtocol)는 공개 설명서상 Hyperledger Fabric 기반의 허가형 체인이므로 일반 공개 RPC로 추측 매핑하지 않습니다. ICP는 IC Dashboard의 NNS Subnet block-height 시계열을 사용하며, 이는 ICP 전체 서브넷이 아닌 거래소 ICP ledger가 위치한 NNS subnet 진행도입니다.

- ICP Dashboard 응답은 `block_height`의 [시각, 높이] 시계열 쌍으로 제공되므로, 각 쌍의 두 번째 값을 읽도록 파서를 보완했습니다.

- Astar의 라이브 검사에서 1RPC가 시간 초과되어, Astar 공식 문서에 안내된 OnFinality 공개 RPC로 교체했습니다.

## Canton CC public progress monitoring
- 빗썸의 정확한 `net_type=CC`는 Canton Nodes가 공개 제공하는 Scan API `GET /v0/round-of-latest-data`를 사용합니다.
- 반환값 `round`를 최신 데이터 라운드 진행 지표로 저장합니다. 이는 일반적인 블록 높이가 아니며, 단일 공개 제공자 기반이므로 quorum 신뢰도가 아닌 단일 제공자 신뢰도로 표시해야 합니다.
- 무료 공개 API는 요청 제한이 있을 수 있으므로 HTTP 오류는 체인 정지로 판정하지 않습니다. 공개 API가 실패하면 별도 RPC 접근이 확보될 때까지 상태는 연결 오류로 분리합니다.

- World Chain은 라이브 검사에서 dRPC가 HTTP 400을 반환해 제외하고, 공식 Alchemy 공개 Mainnet RPC 1곳만 유지합니다. 따라서 단일 공급자 신호로 표시합니다.

## PayProtocol PCI mainnet
- Bithumb exact `net_type=PCI` is mapped to PayProtocol Hyperledger Fabric mainnet, not to an EVM token network.
- Candidate public explorer progress endpoint: `https://scan.payprotocol.io/blockheight`. The adapter accepts only a numeric block height response (plain text or recognized JSON field); HTML/error payloads remain endpoint errors and never count as healthy.
- This is a single explorer data source. Its reachability and parseable height are not proof of block production; actual halt detection requires observing height changes over time.

## Luniverse LUK 개인별 RPC 설정
- 빗썸의 정확한 `net_type=LUK`는 Luniverse Mainnet으로 매핑합니다. 루니버스 공식 문서에 따라 메인넷 RPC는 사용자별 Environment ID가 포함된 `https://luniverse-mainnet.luniverse.io/{EnvironmentID}` 형식을 사용합니다.
- 프로그램 상단의 `Luniverse 설정`에서 Console의 Mainnet Node Dashboard에 표시된 RPC URL 끝의 Environment ID만 입력합니다. 값은 Windows 자격 증명 관리자에 저장되며 GitHub나 평문 설정 파일에 기록하지 않습니다.
- 감시를 다시 시작하면 `eth_chainId`가 256인지 확인한 뒤 `eth_blockNumber`를 조회합니다. ID가 없거나 체인 ID가 다르면 감시 연결 오류로 표시하며 체인 중단으로 판정하지 않습니다.
