# Amazon Inventory / Sales Reports (SP-API)

Scripts Python para coletar o inventário e o volume de vendas da sua loja na
Amazon via **SP-API** (Seller Partner API) e gerar planilhas XLSX.

| Script | O que faz |
|--------|-----------|
| `inventario.py` | Baixa inventário/vendas da Amazon e gera o relatório mensal XLSX |
| `evolucao.py`   | Lê todos os `relatorio_mensal_*.xlsx` e gera a evolução de vendas com gráficos |
| `dashboard.py`  | Lê os caches e gera `analytics.html` (dashboard Chart.js, sem servidor) |
| `dashboard_lojas.py` | Lê os caches de várias lojas (LLOD + YOMI) e gera `analytics_lojas.html` (consolidado, por loja) |
| `coleta_mensal.sh` | Roda `--mensal` + `dashboard.py` de forma agendada (systemd timer) |
| `coleta_diaria.sh`  | Coleta o mês corrente até hoje, todo dia 06:15 (timer systemd user `amazon-inventory-diario`) |
| `coleta_semanal.sh` | Regenera o dashboard (snapshot semanal, sem xlsx), seg 06:30 (timer `amazon-inventory-semanal`) |

## Requisitos

- Python 3.10+
- Aplicação registrada no [Developer Console SP-API](https://developer.amazonservices.com/) com permissão de vendedor
  - Papéis necessários mínimos: **Orders** (vendas) e **Reporting** (inventário/listagens)
  - Fluxo de autorização do vendedor para obter o refresh token (OAuth)

## Configuração

1. Clone o repo e copie o modelo de ambiente:

   ```bash
   cp .env.example .env
   ```

2. Preencha o `.env` com as credenciais do seu app SP-API:

   ```dotenv
   LWA_APP_ID=amzn1.application-oa2-client.SUBSTITUA
   LWA_CLIENT_SECRET=amzn1.oa2-cs.v1.SUBSTITUA
   SP_API_REFRESH_TOKEN=Atzr|SUBSTITUA
   SP_API_DEFAULT_MARKETPLACE=BR
   ```

   | Variável | Descrição |
   |----------|-----------|
   | `LWA_APP_ID` | Client ID do app (Developer Console SP-API) |
   | `LWA_CLIENT_SECRET` | Client Secret do app |
   | `SP_API_REFRESH_TOKEN` | Refresh token do vendedor autorizado (fluxo OAuth) |
   | `SP_API_DEFAULT_MARKETPLACE` | Marketplace padrão (default `BR`) |
   | `SP_API_PRIVATE_KEY` | (opcional) Caminho do PEM com chave privada EC |

3. Crie o venv e instale as dependências:

   ```bash
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```

> **Segurança**: o `.env` está no `.gitignore` — nunca versionar as credenciais.
> Relatórios gerados (`.xlsx`) e o cache também ficam fora do git.

## Relatório mensal de vendas (padrão)

Baixa o inventário atual + as vendas do mês e grava `relatorio_mensal_<mês>_<ano>.xlsx`:

```bash
.venv/bin/python inventario.py --mensal
```

- **Janela padrão**: 1º dia do mês atual até hoje
- **Janela personalizada**:

  ```bash
  .venv/bin/python inventario.py --mensal --start 2026-05-01 --end 2026-05-31
  ```

- **Salvar em outro arquivo**:

  ```bash
  .venv/bin/python inventario.py --mensal --out caminho/arquivo.xlsx
  ```

### Abas do relatório mensal

| Aba | Conteúdo |
|-----|----------|
| **Inventario** | Listagens ativas (SKU, ASIN, preço, estoque, status) |
| **AFN (completo)** | Todo o estoque FBA por SKU/status (disponível, inbound, reservado, inservível) |
| **Vendas Mensais** | Agregado por SKU (unidades, pedidos, bruto, desconto, líquido) + linha TOTAL |
| **Todas as Vendas** | Detalhe por pedido (id, data, valor, estado, pagamento) + colunas de taxas Amazon |
| **Instruções** | Guia de uso embutido na planilha |

> **Inventário completo**: a listagens (`GET_MERCHANT_LISTINGS_ALL_DATA`) pode
> omitir SKUs FBA sem oferta ativa. O `--mensal` também baixa o
> `GET_AFN_INVENTORY_DATA` (aba **AFN (completo)**), que traz **todos** os SKUs
> FBA por status. Exige o papel **Amazon Fulfillment**; sem ele, a aba não é
> criada e o relatório segue com a listagens.

## Taxas Amazon por venda (settlement)

As colunas de taxas na aba **Todas as Vendas** vêm do relatório de settlement
(`GET_V2_SETTLEMENT_REPORT_DATA_FLAT_FILE_V2`), que a Amazon gera sozinha
(~ a cada 2 semanas). Cada tipo de taxa vira uma coluna (Comissão, FBA por
unidade, Financing, chargeback, etc.) somada por ID do pedido, além de
**Total Taxas Amazon**.

- **Papel obrigatório**: `GET_V2_SETTLEMENT_REPORT_DATA_FLAT_FILE_V2` exige o papel
  **Finance and Accounting** no app (Developer Console) **e** na autorização do
  vendedor; depois de adicionar o papel é preciso **refazer a autorização** (novo
  refresh token). Sem o papel a API responde 403 (`Unauthorized`); nesse caso o
  `--mensal` avisa e segue sem taxas (não aborta a coleta do mês).
- **Janela**: cada documento de settlement é filtrado pelas linhas dos pedidos da
  janela coletada (`amazon-order-id` do relatório de pedidos) — o cache de um mês
  não carrega settlements de outros meses.
- **Diagnóstico quando volta vazio**: o log informa se o `getReports` filtrado deu
  403 (papel), ou se fez um probe sem filtro de status — distinguindo "lista 200
  vazia" (Amazon não gerou/reteve settlement para a conta nos últimos 90 dias) de
  "existem relatórios com outro status".
- **Sinal**: negativo = custo pago; positivo = devolução/ajuste (ex.: comissão devolvida).
- **Junção**: por `order-id` — pedidos com 2 SKUs somam as taxas dos itens na linha.
  Linhas de receita/imposto do pedido (`Principal`, `Tax`, `Shipping`, `GiftWrap`,
  `Promotion`) são ignoradas ao somar taxas.
- **Limite**: settlements ficam retidos ~90 dias na SP-API; meses antigos (>~3 meses)
  saem **sem** colunas de taxa. Os dados ficam no cache (`settlements`), então o
  `--update` reconstrói com as taxas salvas.
- **Fora do escopo**: armazenagem, assinatura e publicidade não são taxas por venda.

### Reconstruir sem rede (cache)

Os dados brutos do último `--mensal` ficam em `cache/`. Dá pra regenerar a
planilha sem acessar a Amazon:

```bash
.venv/bin/python inventario.py --update
```

## Histórico de meses antigos

Pedidos além de 30 dias usam a Orders API (pode demorar — pagina pedidos e itens):

```bash
.venv/bin/python inventario.py --historico --start 2024-11-01 --end 2024-11-30
```

O resultado também é cacheado em `cache/cache_historico_<aaaa-mm>.json` e gera
`relatorio_mensal_<mês>_<ano>.xlsx` na mesma pasta.

## Outros relatórios (--report)

| Atalho | Report type | Exige papel |
|--------|-------------|-------------|
| `listagens` | `GET_MERCHANT_LISTINGS_ALL_DATA` | Reporting |
| `pedidos` | `GET_FLAT_FILE_ALL_ORDERS_DATA_BY_ORDER_DATE_GENERAL` | Orders |
| `pedidos-update` | `..._BY_LAST_UPDATE_GENERAL` | Orders |
| `arquivado` | `GET_FLAT_FILE_ARCHIVED_ORDERS_DATA_BY_ORDER_DATE` | Orders |
| `myi` | `GET_FBA_MYI_UNSUPPRESSED_INVENTORY_DATA` | FBA (inventory) |
| `reservado` | `GET_RESERVED_INVENTORY_DATA` | FBA (inventory) |
| `afn` | `GET_AFN_INVENTORY_DATA` | Amazon Fulfillment |
| `saude` | `GET_FBA_INVENTORY_PLANNING_DATA` | Amazon Fulfillment |

Exemplos:

```bash
# Inventário listagens (padrão se nenhum --report)
.venv/bin/python inventario.py --report listagens

# Vendas com janela definida
.venv/bin/python inventario.py --report pedidos --start 2026-05-01 --end 2026-05-31

# Combinar relatórios em uma planilha
.venv/bin/python inventario.py --report listagens pedidos
```

> Relatórios FBA que exigem o papel **Amazon Fulfillment** retornam erro 403
> (`Unauthorized`). O erro inclui a dica de como adicionar o papel no Seller Central.

## Evolução de vendas com gráficos

Lê todos os `relatorio_mensal_*.xlsx` da pasta e gera `evolucao_de_vendas.xlsx`:

```bash
.venv/bin/python evolucao.py
```

A planilha contém:

- **Evolucao de Vendas** — série por mês (pedidos, unidades, total, variação %) + gráficos:
  - Total faturado por mês (colunas)
  - Pedidos (colunas) + unidades (linha) — combo
- **Faturamento Acumulado** — total acumulado mês a mês + gráfico de linha

Para incluir um novo mês: rode `inventario.py --mensal --start ... --end ...`
e depois `evolucao.py` de novo (ele lê o novo arquivo automaticamente).

## Dashboard de analytics

Lê os caches e gera um **dashboard HTML estático** (Chart.js, via CDN — não
precisa de servidor, abre direto no navegador):

```bash
.venv/bin/python dashboard.py --out analytics.html
```

Painéis incluídos:

- **Faturamento/pedidos/unidades/meses cobertos/ticket médio/best mês** (cards)
- **Evolução do faturamento** por mês (barras)
- **Pedidos × unidades** por mês (barras + linha)
- **Top 10 SKUs** por faturamento (barras horizontais)
- **Taxas Amazon por tipo** (soma dos settlements — negativos = custo)
- **Estoque/catálogo corrente** (top SKUs ativos por preço)

> Regra de estoque: o relatório de listagens (`GET_MERCHANT_LISTINGS_ALL_DATA`)
> **não traz a coluna `quantity`** (vem vazia). Quantidade real exige os
> relatórios FBA (`AFN`/`MYI`/`Reservado`), que no seu papel SP-API retornam
> 403 — então o dashboard mostra o **catálogo por preço** quando a quantidade
> não está disponível.

## Observações

- Pedidos **cancelados** são excluídos do resumo de vendas.
- Pedidos com 2 SKUs contam **1 vez** no total de pedidos.
- Valores em **BRL** (marketplace BR).
- O guia embutido também fica na aba **Instruções** dos relatórios mensais.

## Facade do agente e rotina de preço (`scripts/hermes_agent.py`)

Além dos relatórios, o projeto expõe uma **facade única** para o agente Amazon
(`scripts/hermes_agent.py`, verbos `status`, `meses`, `mes`, `skus`, `produto`,
`estoque`, `taxas`, `lucro`, `coletar`, `dashboard`). Em 29/12/2026 entraram

- `repasses` — repasses/pagamentos Amazon (`financialEventGroups`) + composição por tipo;
- `simular <SKU|ASIN> <preço>` — Product Fees + lucro com custo cadastrado;
- `preco-minimo <SKU|ASIN>` — preço mínimo viável (motor do SSK);
- `radar <SKU|ASIN>` — ofertas, buy-box e FOEP (destaque);
- `precificar [--aplicar]` — **rotina de preço**: em destaque sobe R$ 1,00; fora do
  destaque, alvo é o FOEP; respeita mínimo/máximo da Amazon; ignora SKU sem mínimo
  e sem BUYABLE. **Dry-run por padrão**; só `--aplicar` envia PATCH de preço.
- `lucro [--mes YYYY-MM]` — faturamento + taxas − custo (aquisição + preparo + frete) − custos fixos mensais (`custo_config.json`)
- `dre [--mes YYYY-MM]` — DRE do mês: impostos (Simples Anexo I / Lucro Presumido), comissões/FBA, CPV, margem de contribuição, fixos, break-even
- `cenario <SKU|ASIN> [preço]` — cenário de preço: sobra, piso de equilíbrio, FOEP/buy-box e veredito
- `envios [--atualizar]` — envios FBA (Fulfillment Inbound v0): shipment, SKU, enviado/recebido;
- `custo [--sku SKU]` — custo total por SKU: aquisição (cadastro) + preparo/frete (custo_config) + taxas do marketplace (Product Fees).

Detalhes, limites de API e timer de 20 min sugerido:
[docs/verbos-spapi-e-precificacao.md](docs/verbos-spapi-e-precificacao.md).
Backlog/roadmap de novas capacidades (pesquisa SP-API): [TODO.md](TODO.md).
Roadmap de importação do SSK: [docs/ROADMAP-importacao-ssk.md](docs/ROADMAP-importacao-ssk.md).