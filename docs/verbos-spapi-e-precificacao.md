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
```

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
