# Verbos novos da facade e rotina de preço (29/12/2026)

Tudo pela facade única `scripts/hermes_agent.py` (todos aceitam `--json`).
A implementação SP-API nova está em `scripts/spapi.py` (cliente HTTP leve, token
LWA do `.env`) e `scripts/preco.py` (regras puras: motor de preço mínimo do SSK +
decisão de preço). Testes offline em `tests/test_preco.py`.

## Verbos novos

```bash
./scripts/hermes_agent.py repasses [--desde AAAA-MM-DD] [--detalhe] [--grupos N]
    # financialEventGroups: datas e valores de repasse (Succeeded / Open)
    # --detalhe: composição por tipo (Principal, Commission, FBAPerUnitFulfillmentFee, ...)
    #            dos N repasses mais recentes (default 3)

./scripts/hermes_agent.py simular <SKU|ASIN> <preço> [--fbm] [--custo R$]
    # Product Fees (estimativa) + custo cadastrado → sobra antes de imposto/frete

./scripts/hermes_agent.py preco-minimo <SKU|ASIN> [--custo R$] [--imposto 12] [--margem 5] \
        [--frete 0] [--preparo 0] [--outros 0] [--comissao 15] [--fba-fee 6.05] [--fbm] [--preco-ref 75]
    # preço mínimo = (custo + extras + tarifa FBA) ÷ (1 − imposto − comissão − margem)
    # mesma fórmula do calculateMAP do SSK; sem --comissao/--fba-fee consulta Product Fees

./scripts/hermes_agent.py radar <SKU|ASIN>
    # nosso preço/mín/máx (Listings Items), ofertas e buy-box (Pricing v0), FOEP e
    # quem está com a oferta em destaque (FOEP batch 2022-05-01)

./scripts/hermes_agent.py precificar [--aplicar] [--forcar] [--sku SKU]... [--janela-min 20] [--passo 1.00]
    # rotina de preço — DRY-RUN por padrão; só --aplicar envia PATCH à Amazon

./scripts/hermes_agent.py envios [--atualizar] [--dias 400] [--todos]
    # envios FBA (Fulfillment Inbound v0 getShipments + getShipmentItems): shipment,
    # SKU, enviado/recebido. Lê cache/envios_fba.json; --atualizar busca da SP-API.

./scripts/hermes_agent.py custo [--sku SKU] [--preparo R$] [--frete R$]
    # custo total por SKU = aquisição (cache/cadastro_custo.csv) + preparo e frete
    # (cache/custo_config.json) + taxas do marketplace (Product Fees: comissão + FBA)
    #   → custo total, sobra e margem %  (+ coluna armaz/mês)

./scripts/hermes_agent.py dre [--mes AAAA-MM]
    # DRE do mês (portada do SSK consolidated-dre): faturamento → impostos →
    # comissões/FBA/outras taxas → CPV → preparo+frete → margem de contribuição
    # → custos fixos → resultado operacional e break-even de faturamento.

./scripts/hermes_agent.py cenario <SKU|ASIN> [preço] [--fbm] [--custo R$] [--imposto %]
    # cenário de preço: sobra por unidade, piso de equilíbrio, FOEP/buy-box e veredito.
```

## Custo do produto e envios (decisões 31/12/2026)

- **Custo de aquisição**: `cache/cadastro_custo.csv` (`SKU;custo`), extraído das
  **NFs de compra** em `~/Documents/ECOM/YOMI LOJA AMAZON BR/CONTADOR`:
  ELG 55.055 (mousepad 122×24,99), Camesa 319.304 (protetor 48×58,95),
  Camesa 325.619 (lixeira 100×48,02 + IPI → 51,14/un). Cesto (`V6-HHG6-18ZS`):
  **custo real R$ 35,00/un informado pelo dono** (31/12/2026) — a NF 221 ELEFANT
  dizia 3,50 e o boleto R$ 18.900,00 (31,50); nenhum dos dois é o custo real.
- **NF de remessa para a Amazon** = "Outras Saídas — Remessa para Depósito
  Temporário" (CFOP 5949): valor declarado é preço de venda, **frete e ICMS
  R$ 0,00** → **não entra no custo**; serve para conferir o que foi enviado.
- **Envios FBA pela SP-API**: `Fulfillment Inbound v0` funciona
  (`getShipments` + `getShipmentItems`) — 9 registros na Yomi: 4 CLOSED (mousepad
  122 em 10/12; protetor 48→54 em 14/10; cesto 600 em 25/11; lixeira 100→99 em
  14/12) e 5 CANCELLED (rascunhos do cesto em XCV9). **`Fulfillment Inbound
  v2024-03-20` e `Shipment Invoicing BR` dão 403** no papel atual.
  Pitfall: o `NextToken` do v0 devolve a **mesma página** — não paginar por ele;
  pegar a 1ª página e deduplicar por `ShipmentId`.
- **Taxas do marketplace no custo**: Product Fees no preço da listagem
  (ex.: Yomi 31/12 — cesto comissão 12% 6,72 + FBA 6,05 = 12,77; mousepad 15%
  6,90 + 5,85 = 12,75; protetor 15% 14,10 + 13,86 = 27,96; lixeira 12% 13,20 +
  17,86 = 31,06). No `lucro` e no dashboard as taxas vêm do **settlement real**
  do cache (quando existir).
- **Custo fixo mensal**: `custo_config.json` → `custo_fixo_mensal` (R$ 150,00
  na Yomi = endereço fiscal em SP, informado pelo dono 31/12/2026). Não é por
  unidade: entra no `lucro` como "custos fixos mensais" → **lucro após custos
  fixos**. Yomi dez/2026: lucro bruto 3.200,13 − 150,00 = **3.050,13**.
- **Preparo e frete (config por loja)**: `cache/custo_config.json`
  (`preparo_un`, `frete_un` = fallback por unidade, `custo_fixo_mensal`; default
  0; `--preparo`/`--frete` sobrescrevem na hora) entram no `custo` e no `lucro`.
  Yomi: **preparo R$ 1,50/un** (prep center SP, informado pelo dono 31/12/2026);
  o frete real vem por envio (`fretes_envio.json`, bullet abaixo) e `frete_un`
  fica 0,00 como fallback.
- **Frete por envio (transportadora parceira da Amazon)**: o Seller Central
  mostra "Tarifas (estimadas) → Custo da transportadora parceira" por envio, mas
  a SP-API não entrega: Inbound v0 não tem o campo (`getTransportContent` foi
  descontinuado) e Inbound v2024-03-20 (`transportationOptions`) dá 403 no app
  atual. Os valores são registrados em `cache/fretes_envio.json` (`shipmentId →
  valor`) e `fretes_por_sku()` rateia por unidade entre os itens do envio
  (`custo` e `lucro`). Registrados (Seller Central, 31/12/2026):
  FBA1B0ZP1MQ7 = R$ 96,33 (lixeira 100 un → R$ 0,9633/un);
  FBA19YL174FY = R$ 217,08 (cesto 600 un → R$ 0,3618/un);
  FBA19T3M71TC (protetor 48 un) e FBA19SVGGXK8 (mousepad 122 un) = R$ 0,00.
- **Armazenagem — não vem no Product Fees**: o `custo` tem a coluna
  `armaz/mês` = volume da **embalagem** (`catalog/2022-04-01` dimensions) × taxa
  BR da sellercentral 200612770 (R$ 75/m³/mês se volume < 0,01 m³; R$ 37,50/m³/mês
  se ≥ 0,01 m³; >365 dias: +R$ 525/m³). Yomi 31/12/2026: lixeira 0,02876 m³ →
  R$ 1,08/mês; cesto 0,01832 → R$ 0,69; protetor 0,01348 → R$ 0,51; mousepad
  0,00262 → R$ 0,20. Cache em `cache/dimensoes_sku.json`.
- **Outras taxas fora do estimate**: o settlement real da Yomi (dez/2026) mostra
  `Flexible Customer Financing fee` (parcelamento) −R$ 14,85 — só aparece no
  settlement (`taxas` / `lucro`), não na Product Fees.
- **`lucro` corrigido**: settlement é negativo = custo; o cálculo agora **soma**
  a taxa (antes subtraía e somava o custo em dobro). Yomi dez/2026 (4 custos
  cadastrados, cobertura 100%, com preparo 1,50/un e frete): lucro bruto
  R$ 3.200,13 → **após custos fixos (R$ 150) R$ 3.050,13**.

## Impostos e DRE (W1 — importado do SSK, 31/12/2026)

- **Config por loja**: `cache/impostos_config.json` — `regime` (`simples` =
  Anexo I comércio LC 155, default; `presumido` = federal 5,93%), `rbt12`
  explícito (ou somado dos 12 meses anteriores dos caches, com aviso quando
  faltam meses), `imposto_pct` para alíquota fixa, `icms_st` (remove a parcela de
  ICMS do DAS), `monofasico` (remove PIS+COFINS).
- **Simples Anexo I** (`scripts/dre.py`, portado de `simples-nacional.ts`):
  faixas efetivas — 4,00% até 180k; 5,65% em 360k; 7,58% em 720k; 8,45% em
  1 mi; 9,94% em 2 mi; 9,55% em 4 mi (6ª faixa, ICMS fora do DAS). Repartição
  por tributo pelo método do maior resto.
- **Lucro Presumido (comércio)**: IRPJ 1,20% + CSLL 1,08% + PIS 0,65% + COFINS
  3,00% = **5,93%** (ICMS não incluído).
- **`dre`**: faturamento → impostos → comissão Amazon → FBA → outras taxas
  (settlement) → CPV → insumos (preparo + frete) → margem de contribuição →
  custos fixos (`custo_config`) → resultado operacional → **break-even de
  faturamento** (fixos ÷ %MC).
  - Yomi dez/2026 (4% porque não há RBT12 nos caches → avisa): impostos 315,53;
    MC 2.884,60 (36,57%); resultado 2.734,60 (34,67%); break-even 410,19.
  - LLOD dez/2026: Simples 5,87% (RBT12 10/12 meses) → impostos 1.010,97; CPV 0
    porque os SKUs vendidos não têm custo cadastrado (avisa).
- **`cenario`**: sobra por unidade a um preço, **piso de equilíbrio**
  ((custo + FBA) ÷ (1 − comissão% − imposto%)), FOEP/buy-box do ASIN e veredito
  nos moldes do `scenario-verdict.ts`. Ex.: lixeira a 110 → sobra 20,94 (19,0%),
  piso 85,07, FOEP 135,62 (destaque NOSSA); cesto a 56 → sobra 4,13 (7,4%),
  piso 51,08, NO_COMPETING_OFFER.
- **`simular` e `preco-minimo`** passaram a usar o imposto automático
  (`--imposto` sobrescreve).
- **Estimativa** — confirme a alíquota com o contador (ICMS-ST, monofásico,
  sublimite estadual, início de atividade alteram o valor).

## Dashboard das duas lojas (`dashboard_lojas.py`)

`dashboard.py` gera `analytics.html` de UMA loja. `dashboard_lojas.py` (raiz do
repo) lê os caches de **várias** lojas e gera `analytics_lojas.html`:
cards consolidados + por loja, evolução mensal por loja (faturamento e
pedidos), tabela mês a mês com total, top SKUs, taxas por tipo e estoque por
loja. Default: `LLOD` = esta pasta, `YOMI` = `../amazon-inventory-yomi`;
`--loja NOME=PASTA` para qualquer outra. Só lê caches locais; mês sem cache
aparece como "—" (não é zero); lucro estimado só considera meses com settlement.

`cache/precificacao_config.json` (opcional, fora do git) guarda os defaults do
`preco-minimo`: `{"imposto_pct": 12, "margem_pct": 5}`.

## Rotina `precificar` — regra do dono (decisões de 29/12/2026)

- **ofertas em destaque (nossa)** → sobe **R$ 1,00**; se continuar em destaque depois
  de 20 min, sobe mais R$ 1,00 (um passo por ciclo);
- **fora do destaque** → alvo é o **FOEP** (preço em que a Amazon espera que a oferta
  vire destaque), vindo do `getFeaturedOfferExpectedPriceBatch`;
- **sempre** respeitando o **mínimo** e o **máximo** configurados na Amazon
  (`minimum_seller_allowed_price` / `maximum_seller_allowed_price` do Listings Items);
- **SKU sem preço mínimo configurado** → ignorado;
- **SKU sem oferta comprável (BUYABLE ausente — sem estoque)** → ignorado;
- **FOEP abaixo do mínimo** → não mexe e avisa (impossível ficar em destaque
  respeitando o mínimo);
- **destaque perdido sem FOEP-alvo** (ex.: suprimido por preço alto, ou
  `NO_COMPETING_OFFER` / `OFFER_NOT_ELIGIBLE` com a oferta fora do destaque) →
  **volta ao último preço em que a oferta foi vista em destaque**
  (`ultimo_preco_destaque`, guardado em `cache/preco_estado.json` a cada ciclo em
  que o destaque é nosso), respeitando mínimo e máximo. É a referência para o
  caso sem teto máximo configurado: subir sem teto e ser suprimido → o próprio
  ciclo seguinte devolve o preço ao último ponto em destaque. Se nunca houve
  destaque observado, não mexe (`ignorar`). `OFFER_NOT_FOUND` (sem estoque) não
  usa o fallback — preço não resolve;
- janela de 20 min por SKU (estado em `cache/preco_estado.json`); `--forcar` ignora;
- `--aplicar` envia `PATCH /listings/2021-08-01/items/{sellerId}/{sku}` com
  `op: merge` em `/attributes/purchasable_offer` (manda our_price + mínimo + máximo),
  depois **relê a listagem** para conferir e grava a linha em
  `~/.local/state/amazon-inventory/preco_auditoria.jsonl`.
- dry-run não envia nada à Amazon nem grava ação/auditoria; o único efeito local
  é a memória de observação `ultimo_preco_destaque` quando o destaque é nosso.

### Identidade do vendedor

A Sellers API não devolve `sellerId` no BR. Ele é descoberto pelo
`offerIdentifier.sellerId` que o FOEP devolve e fica em `cache/spapi_identidade.json`.

### Limites de API (doc oficial)

| Operação | Limite |
|---|---|
| `getFeaturedOfferExpectedPriceBatch` (FOEP) | 0,033 req/s (≈2/min, burst 1), até 40 SKUs/chamada |
| `patchListingsItem` | 5 req/s, burst 5 |
| `getListingsItem` | 5 req/s, burst 10 |

Pitfall: o PATCH é **PATCH** (o POST devolve 403); e `VALIDATION_PREVIEW` só aceita
`op: "replace"` (com `merge` a Amazon responde 400).

### Ambiente sandbox (SP_API_ENVIRONMENT=sandbox)

O código fala com produção por padrão; com `SP_API_ENVIRONMENT=sandbox` no `.env`
o host vira `https://sandbox.sellingpartnerapi-na.amazon.com` (NA cobre o BR).
O sandbox da SP-API é um **mock**: chamada igual à de produção, resposta
estática (dos `x-amzn-api-sandbox` do Swagger) ou dinâmica conforme a API —
**nunca dado real da loja**. Limite do sandbox: 5 req/s, burst 15.
A lib `python-amazon-sp-api` (usada por `inventario.py`) lê `AWS_ENV=SANDBOX`
(import time) — para `coletar`/`inventario.py` em sandbox exporte `AWS_ENV=SANDBOX`.

### Timer de 20 min (sugerido — não instalado)

```ini
# ~/.config/systemd/user/amazon-inventory-preco.service
[Unit]
Description=Amazon inventory - rotina de preco (precificar --aplicar)

[Service]
Type=oneshot
WorkingDirectory=/home/valdelin/Work/amazon-inventory
ExecStart=/home/valdelin/Work/amazon-inventory/scripts/hermes_agent.py precificar --aplicar

# ~/.config/systemd/user/amazon-inventory-preco.timer
[Unit]
Description=Rotina de preco a cada 20 min

[Timer]
OnCalendar=*:0/20
Persistent=false

[Install]
WantedBy=timers.target
# systemctl --user enable --now amazon-inventory-preco.timer
```

Comece pelo dry-run (`precificar` sem `--aplicar`) e só depois ligue o `--aplicar`.
