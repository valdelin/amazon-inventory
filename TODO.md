# TODO — amazon-inventory (agente Amazon)

Atualizado em **29/12/2026** (pesquisa na doc oficial da SP-API + sondagem de
acesso em leitura com as credenciais da loja). Legenda:

- `[x]` liberado e testado hoje (HTTP 200 na sondagem de 29/12/2026)
- `[ ]` liberado por doc/papel, falta testar/implementar no agente
- `[!]` bloqueado (403/404) ou depende de infraestrutura/decisão do dono

Sondagens usadas para o acesso: `~/.hermes/profiles/linus/cache/scratch/probe_capacidades*.py`
(não versionados — rodam somente leitura com o `.env` local).

> Próximas funcionalidades a importar do SSK estão em
> [docs/ROADMAP-importacao-ssk.md](docs/ROADMAP-importacao-ssk.md) (ondas W1–W5).

## Feito

- [x] Verbos novos da facade (29/12): `repasses`, `simular`, `preco-minimo`,
  `radar`, `precificar` — `scripts/spapi.py` + `scripts/preco.py` +
  26 testes (`tests/test_preco.py`) — ver `docs/verbos-spapi-e-precificacao.md`
- [x] Rotina `precificar` (regra do dono): em destaque sobe R$ 1,00 por ciclo;
  fora do destaque alvo é o FOEP; respeita mínimo e máximo da Amazon; ignora SKU
  sem mínimo e sem BUYABLE; FOEP abaixo do mínimo não mexe; destaque perdido sem
  FOEP-alvo (ex.: suprimido por preço alto / `NO_COMPETING_OFFER` /
  `OFFER_NOT_ELIGIBLE`) **volta ao último preço em que a oferta foi vista em
  destaque** (`ultimo_preco_destaque` em `cache/preco_estado.json`); janela de
  20 min; `--aplicar` envia PATCH e relê para conferir; auditoria em
  `~/.local/state/amazon-inventory/preco_auditoria.jsonl`
- [x] Correções de coleta/settlements de dez/2026 (janela, 403, diagnóstico,
  retry/DNS) — `634a874`
- [x] `envios` — envios FBA via Fulfillment Inbound v0 (`getShipments` +
  `getShipmentItems`; cache `cache/envios_fba.json`; `--atualizar` busca da API).
  Fluxo OK; `Fulfillment Inbound v2024-03-20` e `Shipment Invoicing BR` = 403.
- [x] `custo` — custo total por SKU = custo de aquisição (cadastro) + taxas do
  marketplace (Product Fees: comissão + FBA) → sobra/margem. NFs de remessa não
  entram no custo (frete/ICMS R$ 0; valor declarado é preço de venda).
- [x] `dashboard_lojas.py` — analytics das duas lojas (LLOD + YOMI) num HTML
  (`analytics_lojas.html`): consolidado + por loja, evolução mensal, tabela
  mês a mês, top SKUs, taxas e estoque. Também corrigido o sinal do `lucro`
  (settlement negativo somava em vez de descontar).
- [x] Custos Yomi completos — aquisição das NFs de compra (mousepad 24,99;
  protetor 58,95; lixeira 51,14 c/ IPI; cesto 35,00 informado pelo dono) +
  preparo 1,50/un (prep center SP) + frete por envio (Seller Central: lixeira
  96,33/100; cesto 217,08/600; protetor e mousepad 0,00) + comissão/FBA
  (Product Fees) + armazenagem mensal por volume (dimensões do catálogo ×
  R$ 75 ou 37,50/m³). Custo fixo mensal 150,00 (endereço fiscal SP) no lucro.
  `lucro` dez/2026: bruto R$ 3.200,13 → após fixos R$ 3.050,13 (cobertura 100%).
- [x] **W1 do roadmap SSK** — `dre` (DRE do mês: impostos Simples Anexo I LC 155
  via RBT12 / Lucro Presumido, comissões/FBA, CPV, MC, fixos, break-even),
  `cenario <SKU> [preço]` (sobra, piso, FOEP/buy-box, veredito) e
  `simular`/`preco-minimo` com imposto automático (`cache/impostos_config.json`);
  `scripts/dre.py` portado do SSK + 20 testes (67 OK).

## Pendências operacionais (dependem do dono)

- [ ] Ligar o timer de 20 min da rotina (`amazon-inventory-preco.timer`, unit de
      exemplo em `docs/verbos-spapi-e-precificacao.md`) e rodar a primeira vez
      `precificar --aplicar` — **nunca rodou: nenhuma escrita foi feita na Amazon**
- [ ] Primeira execução real confirmar o `op: merge` do PATCH preserva
      `minimum_seller_allowed_price`/`maximum_seller_allowed_price` (validado só
      em `VALIDATION_PREVIEW` com `op: replace`; o preview não aceita `merge`)

## Onda 1 — acesso testado em 29/12 (200 OK) → implementar na facade

- [x] liberado · [ ] implementar **`payouts`** — **Transfers API v2024-06-01**
  `listPayouts` (papel Finance and Accounting): valor BRL, período,
  `currentStatus: PAID`, conta/cartão, `SETTLEMENT_ID`
  — amostra: R$ 1.725,20 · período 03–17/12 · PAID · VISA_CREDIT · settlement 28192129391
- [x] liberado · [ ] implementar **`extrato`** — **Finances API v2024-06-19**
  `listTransactions` (Finance): lançamento por pedido com `ORDER_ID`,
  `SETTLEMENT_ID`, `SHIPMENT_ID`, contexto ASIN/SKU/qtd/`fulfillmentNetwork` e
  **breakdown** (Sales → Product Charges → …) — 105 transações em 01–08/12
  (substitui os settlements do cache, ao vivo e sem esperar fechamento)
- [x] liberado · [ ] implementar **`metricas`** — **Sales API v1** `getOrderMetrics`:
  unidades/pedidos/ticket/vendas por Dia·Semana·Mês e por `BUYER_TYPE` sem baixar relatório
- [x] liberado · [ ] implementar **`radar` + `competitiveSummary`** — **Product Pricing
  v2022-05-01** `getCompetitiveSummary` (0,033 req/s, até 20 ASINs):
  `featuredBuyingOptions` **segmentados** (CEP/membership/`glanceViewWeightPercentage`),
  `referencePrices`, `lowestPricedOffers`
  — atenção: corpo do lote é achatado `{uri, method, asin, marketplaceId, includedData}`
- [x] liberado · [ ] implementar **`catalogo`** (ou ampliar `produto`/`radar`) —
  **Catalog Items v2022-04-01** `includedData=salesRanks,dimensions`:
  Best Sellers Rank + categoria (ex.: #129 Mouse Pads) + peso/dimensões (conferir tarifa FBA)
- [x] liberado · [ ] implementar **`elegivel-fba <ASIN>`** — **FBA Inbound Eligibility v1**
  `itemPreview?program=INBOUND`: `isEligibleForProgram`
- [x] liberado · [ ] implementar **`simular` em lote** — **Product Fees v0**
  `getMyFeesEstimates` (até 20 ASINs por chamada)

## Onda 2 — papel concedido, doc confirma, falta testar/implementar

- [ ] **Data Kiosk** — Seller Sales & Traffic (GraphQL; papel Brand Analytics —
      validado em 23/09: query → DONE → documento JSONL): sessões, conversão,
      vendas por dia
- [ ] **Brand Analytics reports** — `GET_BRAND_ANALYTICS_SEARCH_QUERY_PERFORMANCE_REPORT`
      e afins (termos de busca, cliques, carrinho)
- [ ] **Fee Preview** — `GET_FBA_ESTIMATED_FBA_FEES_TXT_DATA` (tarifa FBA estimada por SKU)
- [ ] **Aging / remoção / stranded** — `GET_FBA_INVENTORY_AGED_DATA`,
      `GET_FBA_RECOMMENDED_REMOVAL_DATA`, stranded inventory
- [ ] **Devoluções** — `GET_FBA_FULFILLMENT_RETURNS_DATA` (motivo e ação por SKU)
- [ ] **Holds financeiros** — `GET_DATE_RANGE_FINANCIAL_HOLDS_DATA`
- [ ] **Orders API v2026-01-01** — migrar da v0 (deprecada; a lib `sp_api` usa v0)

## Onda 3 — depende de infraestrutura/decisão do dono

- [!] **Notifications (push)** — precisa de fila **SQS/EventBridge** (AWS).
      Situação atual na credencial: **`ANY_OFFER_CHANGED` já assinado** (marketplace BR,
      `destinationId 4787e517-d2eb-4d06-aa0c-66dc1fa060e8`, subscription
      `0058f016-…`); `GET /notifications/v1/destinations` → **403** (não vemos o destino).
      Não assinadas (404): `PRICING_HEALTH`, `FBA_INVENTORY_AVAILABILITY_CHANGES`,
      `REPORT_PROCESSING_FINISHED`, `ACCOUNT_STATUS_CHANGED`.
      Ganho: aviso em tempo real do destaque (substitui o polling de 20 min da rotina)
      e coleta sem chutar tempo de relatório
- [ ] **Shipment Invoicing API / Invoices API (Brasil)** — NF-e/fatura dos pedidos FBA BR

## Sem acesso / fora de escopo (não repetir a sondagem)

- [!] **Transfers `listExpectedPayouts`** (repasses futuros) — 403 (operação não
      liberada pelo papel Finance and Accounting atual; `listPayouts` funciona)
- [!] **Merchant Fulfillment / Shipping API v2 (DTC)** — 403 (só se sair do FBA)
- **Customer Feedback API** — não cobre o Brasil; **Advertising API** — só se anunciar;
  **Vendor / AMC / PA-API (afiliados)** — não se aplicam a vendedor FBA BR

## Referências (doc oficial)

- Finances v2024-06-19 `listTransactions`: https://developer-docs.amazon.com/sp-api/reference/listtransactions
- Transfers API v2024-06-01: https://developer-docs.amazon.com/sp-api/docs/transfers-api
- Sales API v1: https://developer-docs.amazon.com/sp-api/docs/sales-api
- Product Pricing v2022-05-01 `getCompetitiveSummary`: https://developer-docs.amazon.com/sp-api/reference/getcompetitivesummary
- Catalog Items v2022-04-01: https://developer-docs.amazon.com/sp-api/docs/catalog-items-api
- FBA Inbound Eligibility: https://developer-docs.amazon.com/sp-api/docs/fba-inbound-eligibility-api
- Notifications: https://developer-docs.amazon.com/sp-api/docs/notifications-api
- Data Kiosk: https://developer-docs.amazon.com/sp-api/docs/data-kiosk-api
- Relatórios por tipo: https://developer-docs.amazon.com/sp-api/docs/report-type-values
- Pesquisa completa anterior: `relatorio_sp_api.md`, `relatorio_outras_apis_e_acesso.md`
