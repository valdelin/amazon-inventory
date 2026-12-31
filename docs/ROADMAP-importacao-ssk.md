# Roadmap — importar do SSK para os agentes Amazon (LLOD + YOMI)

Data: 31/12/2026 · Fonte: `~/Work/ask-develop` (`julianocarlos/ASK`, branch main).
Objetivo: levar para a facade `scripts/hermes_agent.py`, os caches e os dashboards
as capacidades do SSK que ainda não existem nos agentes `@amazon` (LLOD) e
`@amazon-yomi`.

> **Status 31/12/2026: W1 concluída** — 1.1 DRE (`dre`), 1.2 cenário (`cenario`),
> 1.4 impostos automáticos (`cache/impostos_config.json`) — commit `5d15e06`.

## O que já veio do SSK (base atual)

| SSK | Nos agentes |
|---|---|
| `lib/pricing/map-calculator.ts` — motor de preço mínimo | `preco-minimo` / `simular` |
| `lib/amazon/radar-offers.ts` — FOEP, ofertas, buy box | `radar`, `precificar` (rotina 20 min + fallback `ultimo_preco_destaque`) |
| `orders/results-analytics.tsx` + `lib/pricing/results-timeseries.ts` | base do `dashboard_lojas.py` (evolução, top SKUs, taxa) |
| `lib/pricing/consolidated-dre.ts` (parte) | `lucro` = faturamento + settlement − custo (aquisição + preparo + frete) − custo fixo |
| `lib/amazon/patch-listing-price.ts` + `fees` | `precificar --aplicar` (PATCH) e `custo` (Product Fees + armazenagem) |

## Onda 1 — Inteligência de preço e margem (P/M · tudo com SP-API de leitura já autorizada)

| # | Item | Origem SSK | O que entrega nos agentes | Esforço |
|---|---|---|---|---|
| 1.1 | **DRE do mês** ✅ | `pricing/consolidated-dre.ts`, `tax-engine.ts`, `simples-nacional.ts` | Verbo `dre [--mes]`: faturamento bruto → impostos (Simples Anexo/alíquota efetiva via RBT12; ou Lucro Presumido) → comissão + FBA → CPV (aquisição + preparo + frete) → margem de contribuição → custos fixos (`custo_config.json`) → resultado e **break-even**. Hoje o `lucro` só dá o bruto sem imposto. | P/M |
| 1.2 | **Simulador de cenário de preço / buy-box** ✅ | `simulator/buybox-simulator.ts`, `repricer-live-model.ts`, `pricing/unit-cost-scenario.ts`, `scenario-verdict.ts` | Verbo `cenario <SKU> <preço>`: sobra a esse preço, break-even, alvo FOEP, veredito ("subir / manter / descer"). Reusa `radar` + `simular`. | P |
| 1.3 | **DRE por SKU (cascata do resultado)** | `pricing/dre-engine.ts`, `result-cascade.ts`, `product-results.ts`, `unit-profit.ts` | `lucro --por-sku`: cascata de cada SKU (faturamento → taxas → custo → contribuição) e ranking de lucro. Responde "qual SKU dá lucro de verdade?". | P |
| 1.4 | **Impostos automáticos** ✅ | `pricing/simples-nacional.ts`, `tax-engine.ts` | `simular`/`preco-minimo`/`dre` passam a usar regime de imposto configurado (Simples Nacional por anexo + RBT12; Lucro Presumido) em vez de `--imposto` manual. | P/M |
| 1.5 | **Série diária e "quanto sobrou por R$ 100"** | `orders/results-analytics.tsx`, `results-timeseries.ts`, `orders/quanto-sobrou.tsx` | No dashboard das lojas: gráfico diário do mês com troca de métrica (vendas/pedidos/unidades/ticket) e a quebra "a cada R$ 100 vendidos: custo, taxa, sobra". | P |
| 1.6 | **Payback por SKU** | `pricing/batch-payback.ts` | Verbo `payback`: quanto falta recuperar do investimento (compra × vendas) por SKU e em dias. | P |

## Onda 2 — Estoque e compras (P/M · FBA Inventory + caches)

| # | Item | Origem SSK | O que entrega nos agentes | Esforço |
|---|---|---|---|---|
| 2.1 | **Reposição / ponto de pedido** | `inventory/replenishment.ts`, `replenishment-data.ts` | Verbo `reposicao`: dias de cobertura por SKU (vendas 7/30/90 + estoque AFN + lead time) e sugestão de quantidade de compra, com alerta. | M |
| 2.2 | **Custo médio ponderado e histórico de custos** | `inventory/sku-average-cost.ts`, `quick-purchase.ts`, `cost-review.ts`, `purchase-source.ts` | `cadastro_custo.csv` passa a aceitar mais de uma compra (data, qtd, custo) por SKU → custo médio ponderado e `custo --hist`. Hoje é um custo único. | M |
| 2.3 | **Recalcular mínimo/máximo sugeridos** | `inventory/min-price-recalculation.ts` | `preco`-minimo já calcula o piso; gerar **sugestão de `min_allowed`/`max_allowed`** por SKU (usar na rotina como trava). Escrita segue só via `precificar --aplicar`. | P/M |
| 2.4 | **Planilha de fornecedor / estoque** | `mining/spreadsheet-*.ts`, `csv-parser.ts`, `stock-import.ts`, `stock-template.ts` | Ler planilha do fornecedor (Camesa/Elefante) e estimar taxas + lucro por linha; importar estoque próprio (se houver FBM). | M/G |

## Onda 3 — Radar de oportunidades (M/G · depende de fonte de dados de mercado)

| # | Item | Origem SSK | O que entrega nos agentes | Esforço |
|---|---|---|---|---|
| 3.1 | **Radar de oportunidades (score)** | `mining/opportunity-finder.ts`, `buybox-radar-engine.ts`, `radar-assessment.ts`, `radar-fee-scenario.ts`, `radar-filters.ts` | Minerar ASINs candidatos (demanda, concorrência, margem estimada) e ranquear. Exige fonte externa (Keepa ou planilhas de fornecedor). | M/G |
| 3.2 | **Demanda/categorias BR (Keepa)** | `lib/keepa/*`, `lib/market/category-demand.ts`, `keepa-service.ts` | Enriquecer o radar com demanda por categoria. Requer chave Keepa + orçamento de tokens. | G |
| 3.3 | **Filtros salvos do radar** | `mining/radar-saved-filters.ts` | Salvar/reusar filtros (categoria, preço, margem). | P |

## Onda 4 — Operação de repricing e alertas (P/M)

| # | Item | Origem SSK | O que entrega nos agentes | Esforço |
|---|---|---|---|---|
| 4.1 | **Guardrails do `precificar`** | `repricer/circuit-breaker.ts`, `automatic-repricing-gate.ts`, `cockpit-model.ts` | Trava por margem mínima (não descer abaixo de custo + taxas + margem), circuit breaker (parar em erro/403/queda de buy box), modo "sugerir" × "aplicar". Antes da 1ª execução real do timer. | M |
| 4.2 | **Cockpit/fila de repricing** | `repricer/cockpit-model.ts`, `assisted-dispatch.ts` | Verbo `precificar --status`: fila, última decisão por SKU, pausar/ativar SKU (estado em arquivo). | P |
| 4.3 | **Auditoria de mudanças de preço** | `src/app/audit` | Verbo `auditoria [--dias 30]` lendo `preco_auditoria.jsonl` + card no dashboard. | P |
| 4.4 | **Alertas proativos (cron Hermes)** | `lib/amazon/notifications.ts` | Avisos no bot: preço no mínimo, perdeu buy box, estoque < X dias, envio atrasado. Usa `cronjob_manage`. | P |
| 4.5 | **EAN → ASIN (catálogo)** | `lib/amazon/catalog-ean.ts` | Verbo `buscar-ean 789…` (catalog searchItems) para cadastrar produto novo. | P |

## Bloqueadores e pré-requisitos

- **Fulfillment Inbound v2024-03-20** e **Shipment Invoicing BR** dão 403 no app atual —
  destravar papel no Developer Console para custo de envio automático e notas de remessa.
- **Frete da transportadora parceira** hoje é manual (Seller Central → `cache/fretes_envio.json`).
- **Keepa** (Onda 3) exige chave e orçamento.
- **Escrita na Amazon**: a única permitida segue `precificar --aplicar` (PATCH de preço);
  tudo novo nasce dry-run/leitura.

## Fora do escopo (não importar)

Multi-tenant/auth/entitlements/Stripe, landing/e-mails transacionais, sync de pedidos
(já temos `coletar`), rate-limiter/pacer (retry atual resolve), SEO/admin.

## Ordem sugerida

1. **W1** — 1.1 (DRE do mês), 1.4 (impostos), 1.2 (cenário de preço) → margem confiável.
2. **W2** — 1.3 (DRE por SKU), 1.5 (diário + quanto sobrou), 1.6 (payback), 4.3 (auditoria).
3. **W3** — 2.1 (reposição), 2.2 (custo médio), 2.3 (mín/máx sugeridos).
4. **W4** — 4.1 (guardrails), 4.2 (cockpit), 4.4 (alertas), 4.5 (EAN→ASIN).
5. **W5** — 3.x (radar de oportunidades: só com fonte de dados definida).
