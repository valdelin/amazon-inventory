# Relatório — O que dá para coletar da Amazon via SP-API

Contexto: loja **Brasil** (`A2Q3Y263D00KWC`), vendedor FBA, aplicação com papéis
**Pricing, Finance, Orders/reporting, Amazon Fulfillment, Sellers** (Biblioteca
`python-amazon-sp-api` 2.1.23). Este relatório cobre apenas **informações que
podem ser coletadas** via SP-API; nada de envio/escrita é obrigatório.

> Fonte principal: documentação oficial da SP-API (as páginas usadas estão em
> "Fontes citadas" no fim). Sempre que a doc oficial não confirmou algo, o item
> está marcado como **não confirmado**.

---

## O que já coletamos hoje

`inventario.py` hoje busca: listagens (`GET_MERCHANT_LISTINGS_ALL_DATA`), pedidos
atuais e arquivados (`…ALL_ORDERS_DATA_BY_ORDER_DATE`/`…_GENERAL`,
`…BY_LAST_UPDATE_GENERAL`, `…ARCHIVED_ORDERS…`), inventário FBA
(`GET_AFN_INVENTORY_DATA`, `GET_FBA_MYI_UNSUPPRESSED_INVENTORY_DATA`,
`GET_RESERVED_INVENTORY_DATA`, `GET_FBA_INVENTORY_PLANNING_DATA`) e settlement
(`GET_V2_SETTLEMENT_REPORT_DATA_FLAT_FILE_V2`).

---

## Capacidades por área

### 1. Vendas & ordens

| Fonte / endpoint | Atualização | Papel / role | Uso prático |
| --- | --- | --- | --- |
| Relatórios de pedidos (3 categorias: pedido, rastreamento, pedido pendente) | Retidos 30 dias; atraso até 30 min; pedidos < 2 anos | Orders/reporting | Já utilizamos — daí em diante, preferir **Orders API** para detalhe por pedido |
| **Orders API v2026-01-01** (`getOrders`) | Em tempo real | Orders/reporting | Buscar pedido individual, PII (buyer, endereço) via **data elements**; v0 é deprecada (guia de migração oficial) |
| **Sales API v1** `getOrderMetrics` (`Sales_API.get_order_metrics`) | Em tempo real | Orders/reporting | Volume/vendas agregado por dia, semana, hora e por `BUYER_TYPE` (B2B vs B2C) sem baixar relatório |
| `GET_AMAZON_FULFILLED_SHIPMENTS_DATA_GENERAL` (FBA Sales) | Near real-time (≤1x/30min); p/ EU/JP/NA delay 1–3h (raro até 24h) | Pricing, Amazon Fulfillment, Inventory and Order Tracking | Pedidos com preço, transportadora, tracking; pedidos < 1 mês por relatório |
| **Data Kiosk API v2023-11-15** (GraphQL — `getBusinessReport`) | Diário (D-1) | **Brand Analytics** *(não confirmado)* | Volume de vendas e tráfego históricos (Seller Sales & Traffic), sem relatórios gigantes |

### 2. Financeiro & taxas

| Fonte / endpoint | Atualização | Papel / role | Uso prático |
| --- | --- | --- | --- |
| **Finances API v2024-06-19** (`listFinancialEvents…`) | Em tempo real | Finance | Eventos financeiros por pedido ou faixa de data **sem esperar o fechamento do statement**; retorna saldo, grupos e eventos por pedido |
| **Settlement** `GET_V2_SETTLEMENT_REPORT_DATA_FLAT_FILE_V2` | Automático (não pode ser solicitado/agendado) | Finance and Accounting + outros | Já utilizamos; `…FLAT_FILE` (XML) e `…FLAT_FILE_V2` clássicos estão **deprecados** — manter só o `_V2` |
| `GET_DATE_RANGE_FINANCIAL_HOLDS_DATA` (Deferred Transaction Report) | Recálculo periódico (pode variar) | Finance and Accounting | Transações diferidas (holds) por faixa de data; habilitação no Payments Report Repository do Seller Central |
| **Product Fees API v0** `getMyFeesEstimates` | Sob demanda | Pricing | Estimativa de taxa por ASIN/SKU (lote até 20); valores **não são garantidos** (doc explicitamente diz que estimativas de fee podem diferir) |
| `GET_FBA_ESTIMATED_FBA_FEES_TXT_DATA` (FBA Fee Preview) | Só sob demanda; atualizado ≥72h; máx. 1×/dia/vendedor | Pricing, Amazon Fulfillment | Taxa FBA estimada por SKU antes/depois de mexer no preço — útil para margem |
| **Transfers API** / **Seller Wallet API** | Em tempo real | Finance | Métodos de pagamento, paut de pagamento e saldo da carteira |

### 3. Inventário FBA

| Fonte / endpoint | Atualização | Papel / role | Uso prático |
| --- | --- | --- | --- |
| `GET_AFN_INVENTORY_DATA` | Diário (≤1x/4h) | Amazon Fulfillment | Já utilizamos (contagem disponível/afetado) |
| `GET_FBA_MYI_UNSUPPRESSED_INVENTORY_DATA` / …`_ALL` | Diário | Amazon Fulfillment | Detalhe por SKU (disponível, inbound, reservado, unfulfillable) |
| **FBA Inventory API v1** `getInventorySummaries` | Em tempo real, on-demand | **Product Listing** *(tutorial; role não confirmado na pág. roles)* | Inventário atual por granularidade/detalhe e locação — substitui polling do relatório |
| `GET_RESERVED_INVENTORY_DATA`, `GET_FBA_INVENTORY_PLANNING_DATA` | Varia por serviço | Amazon Fulfillment | Reservado e saúde do inventário (faltas, astral) — já utilizamos |
| **FBA Ageing / Aging reports** (aged inventory) | Diário | Amazon Fulfillment | Inventário por faixa de dias sem venda — base para decidir remoção/rotação |
| `GET_FBA_RECOMMENDED_REMOVAL_DATA` (+ Removal Order/Detail/Shipment) | Near real-time | Amazon Fulfillment | Remoções recomendadas e detalhe operacional de remoção |
| `GET_FBA_STRANDED_INVENTORY_*` (Recommended/UI) | Near real-time | Amazon Fulfillment | Inventário "stranded"/sem oferta, com recomendação de correção via Feed `POST_FLAT_FILE_INVLOADER_DATA` |
| **Fulfillment Inbound API v2024-03-20** | Em tempo real | Amazon Fulfillment | Criar/enviar/consultar inbound shipment programaticamente |

### 4. Catálogo & listagem

| Fonte / endpoint | Atualização | Papel / role | Uso prático |
| --- | --- | --- | --- |
| **Catalog Items API v2022-04-01** (`getCatalogItem`, `searchCatalogItems`) | — | Product Listing / Catalogo | Título, atributos, imagens, dimensões, pesos, etc. do catálogo por ASIN |
| **Product Type Definitions API** | — | Product Listing | Schema de atributos do tipo de produto (para saber o que preencher) |
| **Listings Items API** | Em tempo real | Product Listing | Ver detalhe/completude de cada SKU; acompanhar issues de listagem; PATCH de preço |
| `GET_MERCHANT_LISTINGS_ALL_DATA` | Diário | Inventory and Order Tracking | Já utilizamos (todas as listagens com preço e quantidade) |
| **Sellers API v1** (`getMarketplaceParticipation`) | Sob demanda | Sellers | Confirmar em quais marketplaces a loja participa + estado da conta |

### 5. Feedback & pós-venda

| Fonte / endpoint | Atualização | Papel / role | Uso prático |
| --- | --- | --- | --- |
| **Customer Feedback API** (insights de reviews/returns) | Semanal | — *(papel não mapeado)* | Análise de avaliações/devoluções, mas **não disponível no Brasil** (só US/UK/FR/IT/DE/ES/JP e conteudo em inglês) |
| **Solicitations API** | Em tempo real | Orders/reporting | Enviar solicitação de avaliação de produto/vendedor para um pedido |
| FBA Returns Reports (`GET_FBA_FULFILLMENT_RETURNS_DATA`, `…_DATA_BY_ACTION`…) | Near real-time | Amazon Fulfillment | Devoluções por SKU com motivo e ação |
| **Returns Reports** (categoria própria de reportType) | Varia | Orders/reporting | Relatórios de retorno em categorias específicas |

### 6. Envio/logística

| Fonte / endpoint | Atualização | Papel / role | Uso prático |
| --- | --- | --- | --- |
| **Shipment Invoicing API** (pedidos FBA BR) | Em tempo real | Orders/reporting | Faturas de remessa FBA **da loja Brasil** e envio de nota fiscal |
| **Invoices API (Brasil)** | Sob demanda | — | Documentos fiscais/notas — **exclusivo para o Brasil** |
| **Merchant Fulfillment API v0** (Buy Shipping) | Em tempo real | Amazon Fulfillment | Comprar etiqueta de pedidos seller-fulfilled (Prime e não-Prime); a própria doc orienta usar **Shipping API v2** (docs externas) em integrações novas |
| **Tracking API** | Em tempo real | — | Rastrear remessa de canal externo (subcódigos de milestone) |

### 7. Monitoramento (Notifications)

| Fonte / endpoint | Atualização | Papel / role | Uso prático |
| --- | --- | --- | --- |
| **Notifications API** (SQS ou EventBridge) | Push em tempo real | Papel por notificação *(role-mappings-for-types)* | Substitui polling: receber aviso quando algo muda, com filtro via **CEL** (`filterExpression`) |
| `ORDER_CHANGE` | Push | — | Mudança de status/valor de pedido (dá para filtrar por ordem, status etc.) |
| `FBA_INVENTORY_AVAILABILITY_CHANGES` | Push | — | Quantidade disponível mudou (evita polling do relatório de inventário) |
| `REPORT_PROCESSING_FINISHED` | Push | — | Avisa quando um relatório que você pediu ficou `DONE`/`FATAL` — ideal para as nossas rotinas de relatório |
| `PRICING_HEALTH`, `ITEM_SALES_EVENT_CHANGE`, `FEED_PROCESSING_FINISHED`, `ACCOUNT_STATUS_CHANGED` (NORMAL/AT_RISK/DEACTIVATED), `FULFILLMENT_ORDER_STATUS`, … | Push | — | 23 tipos no total; ver lista completa em "Fontes citadas" |
| **Data Kiosk Query Processing Finished** (`DATA_KIOSK_QUERY_PROCESSING_FINISHED`) | Push | — | Avisa que a query GraphQL do Data Kiosk terminou |

---

## Top recomendações (para o nosso contexto BR/FBA)

1. **Notifications API (SQS) — `ORDER_CHANGE`, `FBA_INVENTORY_AVAILABILITY_CHANGES`, `REPORT_PROCESSING_FINISHED`**: trocar polling por push; a mais barata e de maior impacto agora (a lib já dá suporte a `subscribe`).
2. **Sales API v1 `getOrderMetrics`**: volume/vendas por dia agregado em uma chamada, sem baixar relatório — perfeito para `evolucao.py`.
3. **Data Kiosk API (Seller Sales & Traffic)**: histórico diário de vendas e tráfego via GraphQL; **exige papel Brand Analytics — não confirmado na doc capturada; nosso app ainda não tem o papel** (solicitar no Seller Central).
4. **Finances API v2024-06-19**: lançamentos por pedido/faixa de data sem esperar fechamento — enriquecer a conferência de comissões e taxas por pedido.
5. **FBA Inventory API v1 `getInventorySummaries`**: contagem atual on-demand (disponível, inbound, reservado, unfulfillable) — dar menos dependência do relatório diário AFN.
6. **FBA Fee Preview `GET_FBA_ESTIMATED_FBA_FEES_TXT_DATA`**: estimar taxa FBA por SKU (1×/dia) para otimizar preço e cortar SKU sem margem.
7. **Shipment Invoicing API / Invoices API (Brasil)**: gestão de fatura/nota fiscal dos pedidos FBA BR — específico da nossa loja.
8. **FBA Aging + Recommended Removal reports**: envelhecimento de estoque e remoções — fechar o ciclo de "giro de inventário" (trimestre fechado).

---

## Afirmações pendentes de confirmação ("não confirmado")

- **Data Kiosk / Seller Sales & Traffic exige papel Brand Analytics**: a doc do Data Kiosk usada não explicita o papel obrigatório; conhecimento de campo indica Brand Analytics, mas **não confirmado na fonte oficial capturada**. Nosso app não tem esse papel — precisa ser solicitado antes de valer a pena.
- **Role do FBA Inventory API v1** aparece como *Product Listing* no tutorial oficial, mas não foi confirmado na página de roles/report types.
- **Mapeamento notificação → papel**: a página oficial `role-mappings-for-types` existe, mas não foi lida integralmente; as notificações acima não têm papel marcado com segurança.
- **Merchant Fulfillment / Shipping API no Brasil**: a doc não confirma a disponibilidade do recurso de etiquetas para o marketplace BR; a própria doc recomenda Shipping API v2 (documentação externa) para integrações novas.
- **Sales Rank / Best Sellers**: não foi identificado documento oficial único expondo Best Sellers Rank pelo catálogo; a Catalog Items API devolve dados de catálogo, não rank — **não confirmado** como dado oficial acessível.
- **Customer Feedback API**: confirmado que NÃO cobre Brasil (US/UK/FR/IT/DE/ES/JP apenas) — item de "pós-venda" fica mais fraco para a nossa loja.

---

## Fontes citadas

Todas as páginas são da documentação oficial da SP-API (adicionar `.md` ao final de qualquer URL de docs para a versão markdown; índice em `https://developer-docs.amazon.com/sp-api/llms.txt`).

**Visão geral / roles**
- https://developer-docs.amazon.com/sp-api/docs/roles-in-the-selling-partner-api.md
- https://developer-docs.amazon.com/sp-api/docs/role-mappings.md
- https://developer-docs.amazon.com/sp-api/docs/role-mappings-for-types.md

**Report types**
- https://developer-docs.amazon.com/sp-api/docs/report-type-values.md
- https://developer-docs.amazon.com/sp-api/docs/report-type-values-order.md
- https://developer-docs.amazon.com/sp-api/docs/report-type-values-payment.md
- https://developer-docs.amazon.com/sp-api/docs/report-type-values-fba.md
- https://developer-docs.amazon.com/sp-api/docs/report-type-values-inventory.md
- https://developer-docs.amazon.com/sp-api/docs/report-type-values-analytics.md
- https://developer-docs.amazon.com/sp-api/docs/report-type-values-settlement.md
- https://developer-docs.amazon.com/sp-api/docs/report-type-values-returns.md

**Vendas & ordens**
- https://developer-docs.amazon.com/sp-api/docs/orders-api.md
- https://developer-docs.amazon.com/sp-api/docs/orders-api-migration-guide.md
- https://developer-docs.amazon.com/sp-api/docs/sales-api.md
- https://developer-docs.amazon.com/sp-api/docs/receive-sales-performance-information.md

**Financeiro**
- https://developer-docs.amazon.com/sp-api/docs/finances-api.md
- https://developer-docs.amazon.com/sp-api/docs/finances-api-v2024-06-19-reference.md
- https://developer-docs.amazon.com/sp-api/docs/product-fees-api.md
- https://developer-docs.amazon.com/sp-api/docs/transfers-api.md

**Inventário FBA**
- https://developer-docs.amazon.com/sp-api/docs/fba-inventory-api.md
- https://developer-docs.amazon.com/sp-api/docs/get-fba-inventory-summaries.md
- https://developer-docs.amazon.com/sp-api/docs/fulfillment-inbound-api.md
- https://developer-docs.amazon.com/sp-api/docs/fulfillment-outbound-api.md

**Catálogo & listagem**
- https://developer-docs.amazon.com/sp-api/docs/catalog-items-api.md
- https://developer-docs.amazon.com/sp-api/docs/listings-items-api.md
- https://developer-docs.amazon.com/sp-api/docs/product-type-definitions-api.md
- https://developer-docs.amazon.com/sp-api/docs/sellers-api.md

**Feedback & pós-venda**
- https://developer-docs.amazon.com/sp-api/docs/customer-feedback-api.md
- https://developer-docs.amazon.com/sp-api/docs/solicitations-api.md

**Envio / logística (Brasil)**
- https://developer-docs.amazon.com/sp-api/docs/shipment-invoicing-api.md
- https://developer-docs.amazon.com/sp-api/docs/invoices-api.md
- https://developer-docs.amazon.com/sp-api/docs/merchant-fulfillment-api.md
- https://developer-docs.amazon.com/sp-api/docs/tracking-api.md

**Monitoramento**
- https://developer-docs.amazon.com/sp-api/docs/notifications-api.md
- https://developer-docs.amazon.com/sp-api/docs/notification-type-values.md
- https://developer-docs.amazon.com/sp-api/docs/filter-notification-subscriptions.md
- https://developer-docs.amazon.com/sp-api/docs/set-up-notifications-with-amazon-sqs.md
- https://developer-docs.amazon.com/sp-api/docs/data-kiosk-api.md
- https://developer-docs.amazon.com/sp-api/docs/data-kiosk-notification.md
- https://developer-docs.amazon.com/sp-api/docs/schedule-data-kiosk-queries.md
- https://developer-docs.amazon.com/sp-api/docs/request-and-filter-data-with-graphql.md