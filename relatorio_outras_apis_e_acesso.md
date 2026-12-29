# Outras APIs da Amazon e como obter acesso

## Contexto

Loja: vendedor **profissional FBA no Brasil** (marketplace `A2Q3Y263D00KWC`), marca no Amazon Brand Registry,
sistema já conectado via **SP-API** com papel de **Product Listing** para precisão de preços (FBA Inventory `getInventorySummaries`).

Este relatório responde: além da SP-API, quais outras APIs da Amazon existem, o que devolvem, quem pode
acessá-las e como conseguir o acesso — com as etapas que exigem aprovação manual da Amazon destacadas.
Tudo foi verificado nas fontes oficiais indicadas em [Fontes citadas](#fontes-citadas) (pesquisa de 2026-09-23).

---

## Outras APIs da Amazon

| API | O que devolve | Para que serve o vendedor FBA BR | Quem pode acessar / acesso | Link oficial |
|---|---|---|---|---|
| **Selling Partner API (SP-API)** | Pedidos, inventário, preços, relatórios, feeds, notificações | Base de todo o sistema atual | Qualquer vendedor profissional, via programa de desenvolvedor + papéis aprovados | https://developer-docs.amazon.com/sp-api/docs/ |
| **FBA Inventory API v1** (`getInventorySummaries`) | Resumo de inventário FBA (quantidade, condição, prioridade de reabastecimento) | Base da precisão de preços da loja | Papel **Product Listing** — já aprovado | https://developer-docs.amazon.com/sp-api/docs/get-fba-inventory-summaries |
| **Sales API v1** (`getOrderMetrics`) | Métricas de pedidos (unidades, vendas, pedidos) por intervalo | Dashboard de vendas sem precisar calcular a partir de pedidos | Papéis **Orders** + **Sales** (Sales sob o papel Orders/reporting) | https://developer-docs.amazon.com/sp-api/docs/sales-api |
| **Data Kiosk API v2024-11-13** | Consultas SQL assíncronas sobre dados, incluindo **Seller Sales and Traffic** | Alternativa ao Seller Central para vendas/trafego; a mesma fonte do "Seller Central Reports" | Papel **Brand Analytics** (ou Amazon Warehousing and Distribution) | https://developer-docs.amazon.com/sp-api/docs/data-kiosk-api |
| **Notifications API v1** | Webhooks via EventBridge/SQS (pedidos, alterações de oferta, STATUS de conta, etc.) | Receber mudanças sem polling | Papel específico por evento (mapa oficial notificação→papel) | https://developer-docs.amazon.com/sp-api/docs/role-mappings-for-types |
| **Fulfillment Outbound / MCF** | Enviar pedidos Multi-Channel Fulfillment (FBA fora da Amazon) | Um canal a mais para venda externa com estoque FBA | Papel **Amazon Fulfillment** | https://developer-docs.amazon.com/sp-api/docs/fulfillment-outbound-api |
| **Merchant Fulfillment API v0 / Shipping API v2** | Cotações e compra de envio próprio (Seller Fulfilled) | Só para quem vai migrar de FBA para envio próprio; doc oficial orienta usar a Shipping API v2 em integrações novas | Papel **Direct-to-Consumer Shipping Restricted**; disponibilidade no Brasil **não confirmada** na doc oficial | https://developer-docs.amazon.com/sp-api/docs/merchant-fulfillment-api ; https://developer-docs.shipping.amazon.com/ |
| **FBA Small and Light / Listings Items** | Criar/editar listagens, preço, remoção | Gestão de anúncios e preço (complementa o pipeline) | Papel **Listings/Product Listing** | https://developer-docs.amazon.com/sp-api/docs/listings-items-api |
| **Amazon Business B2B** | Preço B2B (cota de quantidade), notificação `B2B_ANY_OFFER_CHANGED`, relatório `FEE_DISCOUNTS_REPORT`, `getOrderMetrics` com `BUYER_TYPE` | Vender no Amazon Business (mercado B2B) | Vendedor com conta Marketplace B2B ativa; **suporte no Brasil não confirmado** na doc oficial | https://developer.amazonservices.com/grow/amazon-business-b2b-api ; https://developer-docs.amazon.com/sp-api/docs/report-type-values-amazon-business |
| **Amazon Advertising API** | Campanhas, métricas de anúncios, relatórios | Só se a loja anunciar; métricas de ads **não** alimentam inventário | Conta de vendas profissional; registro em advertising.amazon.com/API | https://advertising.amazon.com/API/docs/en-us/guides/onboarding/apply-for-access |
| **Amazon Marketing Stream** | Streams de eventos de campanha (quase em tempo real) | Para automação de campanhas; custo de infraestrutura AWS (SQS/Firehose/CloudWatch) | Mesmo acesso do Advertising API; templates oficiais no GitHub | https://advertising.amazon.com/API/docs/en-us/guides/amazon-marketing-stream/overview |
| **Amazon Marketing Cloud (AMC)** | Consultas anônimas em larga escala sobre audiência/campanhas | Só com DSP (ou parceiro autorizado) — não aplicável hoje | desde out/2024: anunciantes diretos do DSP e parceiros (com ou sem DSP) | https://advertising.amazon.com/resources/whats-new/expanding-amc-eligibility-to-advertisers-and-partners |
| **Brand Analytics** | Relatórios de marca (categorias, termos de busca, % de vendas da marca) | Insights de marca; **requer marca no Brand Registry** | Conta Professional + marca registrada + papel Brand Representative (na UI); via SP-API: papel **Brand Analytics** | https://sell.amazon.com/tools/amazon-brand-analytics |
| **Catalog Items API v2022-04-01** (`getCatalogItem` → `salesRanks`) | **Best Sellers Rank**, classificação por categoria | Confirmado: o BSR é acessível oficialmente pela SP-API | Mesmo acesso SP-API (papel Product Listing) | https://github.com/amzn/selling-partner-api-models/blob/main/models/catalog-items-api-model/catalogItems_2022-04-01.json |
| **Amazon E-commerce API ("Ceiba")** | Supostamente um novo padrão de API de produtos/pedidos | — | **Não confirmado**: o site oficial redireciona para 404 (`/sp-api/page/404`) e não há nenhum slug no índice `llms.txt` | https://developer-docs.amazon.com/ecommerce-api/ |
| **MWS (Marketplace Web Service)** | Antiga API de vendedores | Descontinuado em 31/12/2023 — substituído pela SP-API | — | https://developer-docs.amazon.com/sp-api/docs/mws-migration |
| **Amazon Pay** | Pagamentos via Amazon Pay para sites externos | Não devolve dados de venda Amazon; não aplicável | Merchant externo | https://pay.amazon.com/ |
| **Product Advertising API / Creators API** | Dados de produto para **afiliados/Associados** | Não aplicável a vendedor (dados de venda) | Conta de Associados com vendas qualificadas | https://webservices.amazon.com/paapi5/documentation/ |
| **Amazon Live** | Transmissões ao vivo de produtos | Não tem API de inventário; sem relevância para o sistema | Participação no programa | — |

---

## Como conseguir acesso

### Passos gerais (SP-API e dependências — fluxo oficial)

1. **Conta profissional de vendedor** — pré-requisito de todo o programa.
2. **Entrar no programa de desenvolvedor**: Seller Central → *Apps and Services* → *Develop Apps* →
   preencher o perfil (dados de contato, contorno de negócio).
3. **Registrar o aplicativo**: *Develop Apps* → *Add app client* — escolher os tipos de aplicação,
   informar URIs de redirecionamento etc. O app passa a ter um **Client ID e Client Secret (LWA)**.
4. **Autorizar o app para a conta**: em *Developer Central* → app → *Authorize*. Na autorização,
   a conta vendedor é o autorizador (gera o `refresh_token` guardado no `.env`).
5. **Credenciais visíveis** em Solution Provider Portal / Seller Central → *Develop Apps* →
   *Edit app* → *LWA credentials* (client id/secret).
6. **Chamar a API**: trocar o `refresh_token` por um `access_token` LWA e enviá-lo no header
   `x-amz-access-token`. Para dados sensíveis (pedidos com dados pessoais), usar o **Tokens API**
   para um Restricted Data Token (RDT).
7. **Notificações (SQS/EventBridge)**: criar a fila do SQS na mesma região da conta americana,
   seguir o template oficial de CloudFormation (política que concede à SP-API permissão de enviar
   à fila) e configurar o destino via Notifications API.

> Observação importante: hoje a SP-API **não exige credenciais AWS/IAM nem AssumeRole** para chamadas —
> a autenticação é só via LWA (o antigo fluxo de assinatura com IAM foi retirado do processo oficial).
> AWS só é necessária para o lado de **notificações** (filas SQS) e para armazenamento de documentos.

### Etapas com aprovação manual da Amazon (destaque)

| Etapa | Aprovação | Local |
|---|---|---|
| Entrada no programa de desenvolvedor | Sim (análise de perfil) | Seller Central → Develop Apps |
| Solicitar **papel** (ex.: Brand Analytics, Direct-to-Consumer Shipping) | Sim — descrever caso de uso, a Amazon avalia | Developer Profile → papéis |
| Autorizar app para a conta | Automática (self-authorization) | Developer Central → Authorize |
| Conta Amazon Business B2B | Verificação pela Amazon | Seller Central → B2B |
| Advertising API / Marketing Stream | Sim — inscrição separada | advertising.amazon.com/API |
| AMC | Sim — elegibilidade DSP/parceiro | gerência de conta Ads |
| Shipping API 2 (envio próprio) | Sim — papel restrito | Developer Profile |

### Papéis → notificações (mapa oficial já confirmado)

| Papel | Notificações liberadas |
|---|---|
| **Brand Analytics** (ou Amazon Warehousing and Distribution) | `DATA_KIOSK_QUERY_PROCESSING_FINISHED` |
| **Product Listing** | `FBA_INVENTORY_AVAILABILITY_CHANGES`, `LISTINGS_ITEM_STATUS_CHANGE`, relatórios FBA |
| **Amazon Fulfillment** | `FUFILLMENT_ORDER_STATUS`, MCF |
| **Orders/reporting** | `ORDERS_CHANGED`, `B2B_ANY_OFFER_CHANGED` |

Fonte: https://developer-docs.amazon.com/sp-api/docs/role-mappings-for-types

### Acesso à precisão de preços atual (o que já está liberado)

- FBA Inventory `getInventorySummaries` (papel **Product Listing**) — liberado.
- Catalog Items `getCatalogItem` → `salesRanks` (Best Sellers Rank) — liberado pela mesma conta.
- Sales API `getOrderMetrics` — depende do papel Orders/reporting já usado nos relatórios mensais.

### Papéis confirmados por teste real (2026-09-23)

Sondagem empírica com as credenciais da loja (mercado BR), chamadas síncronas/leves —
não gastam cota de relatório. Todas as chamadas passaram pela autenticação LWA normal.

| Endpoint testado | Papel exigido | Resultado |
|---|---|---|
| `Sellers.getMarketplaceParticipation` | Sellers | OK |
| `OrdersV0.getOrders` | Orders / reporting | OK |
| `Sales.getOrderMetrics` | Orders / reporting + Sales | OK |
| `Inventories.getInventorySummaryMarketplace` | Product Listing (FBA Inventory v1) | OK |
| `CatalogItems.getCatalogItem` (includedData=`salesRanks`) | Product Listing | OK |
| `Products.getProductPricingForSkus` (v0) | Pricing | OK |
| `Products.getCompetitivePricingForSkus` (v0) | Pricing | OK |
| `DataKiosk.createQuery` (Sales & Traffic) | Brand Analytics | OK |
| `FinancesV0.listFinancialEvents` | Finance | OK |
| `MerchantFulfillment.getEligibleShipmentServices` | DTC Shipping (restrito) | **403 — não concedido** |

Resumo: perfil com **Sellers, Orders/reporting, Sales, Product Listing, Pricing,
Finance, Brand Analytics e Amazon Fulfillment**. Único papel em falta:
**Direct-to-Consumer Shipping** (envio próprio / Merchant Fulfillment) — só relevante
se a loja um dia vender fora do FBA.

O Data Kiosk Sales & Traffic foi validado de ponta a ponta: `createQuery` → `getQuery`
(DONE) → `getDocument` (URL) → download `gzip` → linhas JSONL com dados reais
(ex.: 2026-09-01, preço médio R$ 119,55). O documento veio **sem criptografia**
(não exigiu decriptação com a chave privada neste caso).

---

## Resoluções dos itens não confirmados

1. **Data Kiosk "Seller Sales and Traffic" exige papel Brand Analytics?**
   Confirmado no mapa oficial: a notificação `DATA_KIOSK_QUERY_PROCESSING_FINISHED` exige **Brand Analytics**
   (ou Amazon Warehousing and Distribution). **Confirmado na prática**: a query de Sales & Traffic foi aceita
   (200 + `queryId`) e terminou com documento baixado — o papel está concedido ao app.
2. **FBA Inventory API v1 exige papel Product Listing?**
   Confirmado: `getInventorySummaries` requer aprovação do papel Product Listing no perfil do desenvolvedor.
   **Confirmado na prática**: `Inventories.getInventorySummaryMarketplace` respondeu OK.
3. **Existe mapa notificação→papel?**
   Confirmado: página oficial `role-mappings-for-types.md` lista o mapeamento.
4. **Merchant Fulfillment/Shipping disponível no Brasil?**
   **Não confirmado** — a doc oficial do Merchant Fulfillment e da Shipping API não lista explicitamente o
   Brasil; a Amazon orienta novas integrações a usarem a Shipping API v2.
5. **Best Sellers Rank acessível via API oficial?**
   Confirmado: `catalogItems_2022-04-01.json` (modelo oficial) contém `salesRanks` → `ItemSalesRanks`
   (`classificationRanks`, `displayGroupRanks`) retornado por `getCatalogItem`. **Não precisa de scraper.**

---

## O que NÃO se aplica a vendedor FBA BR

- **Vendor APIs** — exigem conta Vendor Central (Amazon é a compradora); vendedor FBA de terceiros não usa.
- **Amazon Pay** — pagamentos para sites externos; não retorna dados de venda da loja Amazon.
- **Amazon Live** — plataforma de live commerce; sem API relevante de inventário para o sistema.
- **Amazon Marketing Cloud** — exige DSP ou parceria de agência; sem DSP próprio não aplica.
- **Product Advertising API (PA-API)/Creators API** — API para afiliados/Associados; não para vendedor.
- **Advertising API** — só se a loja anunciar; não alimenta inventário (pode alimentar um painel futuro).
- **Amazon Business B2B** — só se ativar conta B2B; suporte a BR ainda não confirmado nas docs oficiais.

---

## Fontes citadas

Documentação oficial da SP-API (sufixo `.md` disponível):

- https://developer-docs.amazon.com/sp-api/llms.txt (índice completo, 975 linhas)
- https://developer-docs.amazon.com/sp-api/docs/connecting-to-the-selling-partner-api.md
- https://developer-docs.amazon.com/sp-api/docs/call-structure.md
- https://developer-docs.amazon.com/sp-api/docs/viewing-your-application-information-and-credentials.md
- https://developer-docs.amazon.com/sp-api/docs/registering-your-application.md
- https://developer-docs.amazon.com/sp-api/docs/register-as-a-private-developer.md
- https://developer-docs.amazon.com/sp-api/docs/self-authorization.md
- https://developer-docs.amazon.com/sp-api/docs/authorizing-selling-partner-api-applications.md
- https://developer-docs.amazon.com/sp-api/docs/roles-in-the-selling-partner-api.md
- https://developer-docs.amazon.com/sp-api/docs/role-mappings-for-types.md
- https://developer-docs.amazon.com/sp-api/docs/get-fba-inventory-summaries.md
- https://developer-docs.amazon.com/sp-api/docs/data-kiosk-api.md
- https://developer-docs.amazon.com/sp-api/docs/sales-api.md
- https://developer-docs.amazon.com/sp-api/docs/fulfillment-outbound-api.md
- https://developer-docs.amazon.com/sp-api/docs/merchant-fulfillment-api.md
- https://developer-docs.amazon.com/sp-api/docs/set-up-notifications-with-amazon-sqs.md
- https://developer-docs.amazon.com/sp-api/docs/report-type-values-amazon-business.md
- https://github.com/amzn/selling-partner-api-models/blob/main/models/catalog-items-api-model/catalogItems_2022-04-01.json

Outras fontes oficiais:

- https://developer.amazonservices.com/grow/amazon-business-b2b-api
- https://advertising.amazon.com/API/docs/en-us/guides/onboarding/apply-for-access
- https://advertising.amazon.com/API/docs/en-us/guides/amazon-marketing-stream/overview
- https://github.com/amzn/ads-advanced-tools-docs
- https://advertising.amazon.com/resources/whats-new/expanding-amc-eligibility-to-advertisers-and-partners
- https://sell.amazon.com/tools/amazon-brand-analytics
- https://developer-docs.amazon.com/ecommerce-api/ (redireciona para SP-API 404 — acesso público **não confirmado**)
- https://m.media-amazon.com/images/G/01/decassets/Amazon_Ads_API_onboarding_guide.pdf
- https://developer-docs.shipping.amazon.com/

---

*Pesquisa somente (sem alteração de código). Complementa `relatorio_sp_api.md`.*