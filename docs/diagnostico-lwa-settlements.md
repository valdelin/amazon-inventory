# Diagnóstico — coleta Amazon parada (dez/2026)

## Problema A — 401 `invalid_client` na LWA (bloqueia toda a coleta)

Verificado em 2026-12-29 com o `.env` de `~/Work/amazon-inventory` (sem imprimir segredos):

- `POST https://api.amazon.com/auth/o2/token` com `grant_type=refresh_token` →
  HTTP 401 `{"error":"invalid_client","error_description":"Client authentication failed"}`.
- Mesma chamada com `grant_type=client_credentials` → mesmo 401.
- Formato das credenciais está plausível (client id `amzn1.application-oa2-client…`
  61 chars; secret `amzn1.oa2-cs…` 80 chars; refresh `Atzr|…` 332 chars; sem espaços).

Conclusão: o par **Client ID + Client Secret** do app não é aceito pela LWA.
Como o `invalid_client` acontece antes de olhar o refresh token, é o Client Secret
(ou o Client ID) que divergiu — hipótese principal: **Client Secret rotacionado**
no Developer Console. O refresh token só entra na jogada depois que a autenticação
do cliente passar.

**Ação do dono**: Seller Central → Apps e Serviços → Desenvolva Apps → app →
"Credenciais LWA" (View credentials). Conferir o Client ID (deve ser idêntico ao
`LWA_APP_ID`) e copiar o Client Secret atual; substituir `LWA_CLIENT_SECRET` em
`~/Work/amazon-inventory/.env` (o `.env` é do dono). Depois rodar
`./scripts/hermes_agent.py coletar`.

## Problema B — settlements vazios em todos os caches

Como o 401 bloqueia qualquer chamada autenticada, a causa não pôde ser confirmada
em rede em 2026-12-29. O que a documentação oficial + o código dizem:

- `GET_V2_SETTLEMENT_REPORT_DATA_FLAT_FILE_V2` não pode ser pedido/agendado; a
  Amazon gera sozinho e você lista com `getReports`. Exige o papel
  **Finance and Accounting** (regiões NA/EU/FE, só Seller Central sellers).
  Sem o papel a API responde **403** (`Unauthorized`).
- O app já tinha Finance comprovado por teste em 2026-09-23
  (`FinancesV0.listFinancialEvents` OK — ver `relatorio_outras_apis_e_acesso.md`),
  mas o cache de setembro foi gerado em 2026-09-22. Se o papel foi adicionado
  depois, a autorização do vendedor precisa ser **refeita** (novo refresh token).
- A retenção é de ~90 dias (default `createdSince` = 90 dias atrás).

O que foi corrigido/robustecido no código (com testes offline em
`tests/test_settlements.py`):

1. **Janela**: cada documento de settlement é filtrado pelas linhas dos pedidos
   da janela coletada (`amazon-order-id` do relatório de pedidos). Antes o cache
   de um mês guardava todos os settlements disponíveis (até 90 dias), somando
   taxas de outros meses em `taxas`/`lucro`/dashboard.
2. **Parâmetros**: `getReports` passa `marketplaceIds` explícito (evita a injeção
   do client `sp_api` que manda 4 variantes de marketplace em GET) e segue
   `nextToken` mesmo em página sem documentos.
3. **403 não derruba a coleta**: sem papel, loga aviso com o papel exigido e
   segue sem settlements (mesma resiliência do AFN).
4. **Diagnóstico**: quando volta vazio, faz um probe `getReports` sem filtro de
   status e loga: existe relatório com outro status, ou 200 lista vazia (então
   não é papel — é ausência de relatório gerado/retenido), ou 403 (papel).
5. **Taxas corretas**: linhas de receita/imposto do pedido (`Principal`, `Tax`,
   `Shipping`, `GiftWrap`, `Promotion`) não são mais somadas como se fossem taxa.
6. **Facade**: `coletar`/`dashboard` propagam o código de saída real (antes
   `coletar` falhava e saía com rc=0).

**Ação do dono (junto com o problema A)**: no Developer Console/app confirmar os
papéis **Finance and Accounting** e **Amazon Fulfillment**; se algum foi
adicionado depois da autorização, reautorizar o app no Seller Central (novo
refresh token no `.env`) e rodar `coletar`.
