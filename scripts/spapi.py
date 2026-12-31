#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""spapi.py — cliente HTTP leve da SP-API (LWA) usado pelos verbos novos do agente.

Somente leitura, exceto `patch_price` (PATCH de preço na Listings Items), que só é
chamado pelo verbo `precificar --aplicar`.

Credenciais vêm do `.env` do projeto (LWA_APP_ID, LWA_CLIENT_SECRET,
SP_API_REFRESH_TOKEN, SP_API_DEFAULT_MARKETPLACE). Nada de segredo é impresso.

Endpoints usados (todos NA, BR = A2Q3Y263D00KWC):
  - Sellers marketplaceParticipations (não traz sellerId no BR; descoberto via FOEP)
  - FBA Inventory getInventorySummaries
  - Product Pricing getFeaturedOfferExpectedPriceBatch (FOEP) — 0,033 req/s, até 40 SKUs
  - Product Pricing v0 getItemOffers
  - Product Fees getMyFeesEstimateForASIN
  - Listings Items v2021-08-01 getListingsItem / patchListingsItem (5 req/s burst 5)
  - Finances v0 financialEventGroups / financialEvents por grupo
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "cache"
IDENTITY_FILE = CACHE_DIR / "spapi_identidade.json"

BASE_URL = "https://sellingpartnerapi-na.amazon.com"
SANDBOX_URL = "https://sandbox.sellingpartnerapi-na.amazon.com"
TOKEN_URL = "https://api.amazon.com/auth/o2/token"
MARKETPLACE_IDS = {"BR": "A2Q3Y263D00KWC", "US": "ATVPDKIKX0DER", "MX": "A1AM78C64UM0Y8"}
USER_AGENT = "amazon-inventory-agent/1.0"
FOEP_URI = "/products/pricing/2022-05-01/offer/featuredOfferExpectedPrice"


def base_url(env: dict | None = None) -> str:
    """Host da SP-API: produção (default) ou sandbox (SP_API_ENVIRONMENT=sandbox).

    O sandbox da SP-API (host sandbox.sellingpartnerapi-na) é um mock: a chamada
    é igual à de produção, mas as respostas são estáticas (do modelo Swagger)
    ou dinâmicas conforme o suporte da API — nunca dados reais da loja.
    """
    e = env if env is not None else _read_env()
    modo = (e.get("SP_API_ENVIRONMENT") or os.environ.get("SP_API_ENVIRONMENT") or "production").strip().lower()
    return SANDBOX_URL if modo.startswith("sandbox") else BASE_URL


class SpApiError(RuntimeError):
    """Erro HTTP da SP-API (status, código e mensagem)."""

    def __init__(self, status: int, code: str | None = None,
                 message: str | None = None, raw: str | None = None):
        self.status = status
        self.code = code
        self.message = message
        self.raw = raw
        super().__init__(f"HTTP {status} {code or ''} {message or ''}".strip())


# ------------------------------------------------------------------ credenciais

def _read_env() -> dict:
    env: dict[str, str] = {}
    path = ROOT / ".env"
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            env[key.strip()] = value.strip().strip('"').strip("'")
    for key in ("LWA_APP_ID", "LWA_CLIENT_SECRET", "SP_API_REFRESH_TOKEN", "SP_API_DEFAULT_MARKETPLACE",
                "SP_API_ENVIRONMENT"):
        if not env.get(key) and os.environ.get(key):
            env[key] = os.environ[key]
    return env


def marketplace_id() -> str:
    code = (_read_env().get("SP_API_DEFAULT_MARKETPLACE") or "BR").upper()
    if code not in MARKETPLACE_IDS:
        raise SpApiError(0, "Config", f"marketplace inválido no .env: {code}")
    return MARKETPLACE_IDS[code]


_token_cache: dict = {"value": None, "expires": 0.0}


def token(force: bool = False) -> str:
    now = time.time()
    if not force and _token_cache["value"] and _token_cache["expires"] > now + 30:
        return _token_cache["value"]
    env = _read_env()
    for key in ("LWA_APP_ID", "LWA_CLIENT_SECRET", "SP_API_REFRESH_TOKEN"):
        if not env.get(key):
            raise SpApiError(0, "Config", f"falta {key} no .env")
    r = requests.post(TOKEN_URL, data={
        "grant_type": "refresh_token",
        "refresh_token": env["SP_API_REFRESH_TOKEN"],
        "client_id": env["LWA_APP_ID"],
        "client_secret": env["LWA_CLIENT_SECRET"],
    }, timeout=30)
    if r.status_code != 200:
        raise SpApiError(r.status_code, "lwa", r.text[:200])
    payload = r.json()
    _token_cache["value"] = payload["access_token"]
    _token_cache["expires"] = now + float(payload.get("expires_in", 3600))
    return _token_cache["value"]


def request(method: str, path: str, params: dict | None = None, body: dict | None = None,
            *, timeout: int = 90, max_attempts: int = 5) -> dict:
    """Chamada HTTP autenticada (LWA). Retry com backoff em 429/5xx."""
    url = path if path.startswith("http") else f"{base_url()}{path}"
    headers = {"x-amz-access-token": token(), "Accept": "application/json",
               "User-Agent": USER_AGENT}
    if body is not None:
        headers["Content-Type"] = "application/json"
    delay, last = 2.0, None
    for attempt in range(1, max_attempts + 1):
        r = requests.request(method, url, params=params, json=body, headers=headers, timeout=timeout)
        if r.status_code == 429 or r.status_code >= 500:
            last = r
            if attempt == max_attempts:
                break
            time.sleep(delay)
            delay = min(delay * 2, 60)
            continue
        if r.status_code >= 400:
            code = message = None
            try:
                err = (r.json() or {}).get("errors", [{}])[0]
                code, message = err.get("code"), err.get("message")
            except Exception:
                pass
            raise SpApiError(r.status_code, code, message or r.text[:200])
        return r.json() if r.text.strip() else {}
    raise SpApiError(last.status_code if last else 0, "retry_exhausted",
                     (last.text[:200] if last else "sem resposta"))


# ------------------------------------------------------------------ helpers de parse

def _amount(money: dict | None) -> float:
    return float((money or {}).get("CurrencyAmount") or (money or {}).get("Amount") or 0.0)


def _schedule_value(attr) -> float | None:
    """Valor de um atributo de preço do Listings Items: schedule[].value_with_tax."""
    try:
        entry = attr[0]
        sch = entry.get("schedule") or []
        if not sch:
            return None
        val = sch[-1].get("value_with_tax", sch[-1].get("value"))
        return float(val) if val is not None else None
    except (IndexError, KeyError, TypeError, ValueError):
        return None


def _first_error(body: dict | None) -> str | None:
    errs = (body or {}).get("errors") or []
    if not errs:
        return None
    e = errs[0]
    return f"{e.get('code')}: {e.get('message')}"


# ------------------------------------------------------------------ identidade

def seller_id(refresh: bool = False) -> str:
    """SellerId (merchant token) da loja.

    A Sellers API não devolve o sellerId no BR (vem vazio); descobrimos pelo
    offerIdentifier.sellerId que a FOEP devolve em qualquer resposta e guardamos
    em cache/spapi_identidade.json (fora do git).
    """
    if not refresh and IDENTITY_FILE.is_file():
        try:
            cached = json.loads(IDENTITY_FILE.read_text(encoding="utf-8"))
            if cached.get("sellerId"):
                return cached["sellerId"]
        except Exception:
            pass
    skus = [it["sku"] for it in fba_inventory_summaries() if it.get("sku")][:10]
    if not skus:
        raise SpApiError(0, "identidade", "não foi possível descobrir o sellerId (sem SKUs no FBA)")
    for res in foep_batch(skus).values():
        if res.get("sellerId"):
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            IDENTITY_FILE.write_text(json.dumps({"sellerId": res["sellerId"]}, indent=1),
                                     encoding="utf-8")
            return res["sellerId"]
    raise SpApiError(0, "identidade", "FOEP não devolveu sellerId")


# ------------------------------------------------------------------ FBA inventário

def fba_inventory_summaries(days_back: int = 60) -> list[dict]:
    """Estoque FBA por SKU (FBA Inventory v1 getInventorySummaries), paginando."""
    mkt = marketplace_id()
    start = (datetime.now(timezone.utc) - timedelta(days=days_back)).strftime("%Y-%m-%dT%H:%M:%SZ")
    out: list[dict] = []
    next_token = None
    for _ in range(20):
        params = {"details": "true", "granularityType": "Marketplace", "granularityId": mkt,
                  "marketplaceIds": mkt, "startDateTime": start}
        if next_token:
            params["nextToken"] = next_token
        data = request("GET", "/fba/inventory/v1/summaries", params=params)
        payload = data.get("payload") or {}
        for it in payload.get("inventorySummaries", []):
            det = it.get("inventoryDetails") or {}
            out.append({
                "sku": it.get("sellerSku"),
                "asin": it.get("asin"),
                "fnsku": it.get("fnSku"),
                "nome": it.get("productName"),
                "fulfillable": int(det.get("fulfillableQuantity") or 0),
                "inbound": int(det.get("inboundReceivingQuantity") or 0)
                           + int(det.get("inboundWorkingQuantity") or 0)
                           + int(det.get("inboundShippedQuantity") or 0),
                "total": int(it.get("totalQuantity") or 0),
                "atualizado": it.get("lastUpdatedTime"),
            })
        next_token = (data.get("pagination") or payload.get("pagination") or {}).get("nextToken")
        if not next_token:
            break
    return out


# ------------------------------------------------------------------ FOEP / destaque

def foep_batch(skus: list[str], *, chunk: int = 40, chunk_sleep: float = 31.0) -> dict:
    """FOEP por SKU: quem está em destaque, qual preço alvo (FOEP) para virar destaque.

    Limite oficial: 0,033 req/s (≈2 chamadas/min, burst 1) e até 40 SKUs por chamada.
    Devolve {sku: {status_fOEP, foep, destaque_seller, destaque_fulfillment,
                   destaque_preco, sellerId, asin, erros}}.
    """
    mkt = marketplace_id()
    resultado: dict = {}
    for i in range(0, len(skus), chunk):
        chunk_skus = skus[i:i + chunk]
        body = {"requests": [{"uri": FOEP_URI, "method": "GET", "marketplaceId": mkt,
                              "sku": s} for s in chunk_skus]}
        data = request("POST", "/batches/products/pricing/2022-05-01/offer/featuredOfferExpectedPrice",
                       body=body, timeout=120)
        for resp in data.get("responses", []):
            sku = (resp.get("request") or {}).get("sku")
            b = resp.get("body") or {}
            oi = b.get("offerIdentifier") or {}
            results = b.get("featuredOfferExpectedPriceResults") or []
            res = results[0] if results else {}
            cur = res.get("currentFeaturedOffer") or {}
            cur_oi = cur.get("offerIdentifier") or {}
            foep_price = ((res.get("featuredOfferExpectedPrice") or {}).get("listingPrice") or {}).get("amount")
            resultado[sku] = {
                "sku": sku,
                "asin": oi.get("asin"),
                "sellerId": oi.get("sellerId"),
                "result_status": res.get("resultStatus") or _first_error(b),
                "foep": float(foep_price) if foep_price is not None else None,
                "destaque_seller": cur_oi.get("sellerId"),
                "destaque_fulfillment": cur_oi.get("fulfillmentType"),
                "destaque_preco": ((cur.get("price") or {}).get("listingPrice") or {}).get("amount"),
                "erros": b.get("errors"),
            }
        if i + chunk < len(skus):
            time.sleep(chunk_sleep)
    return resultado


# ------------------------------------------------------------------ Listings Items

def listing_item(seller_id_: str, sku: str) -> dict:
    """Listagem por SKU: preço atual, mínimo/máximo permitidos e se está BUYABLE."""
    mkt = marketplace_id()
    data = request("GET", f"/listings/2021-08-01/items/{seller_id_}/{sku}",
                   params={"marketplaceIds": mkt, "includedData": "summaries,attributes"})
    s0 = (data.get("summaries") or [{}])[0]
    po_entries = (data.get("attributes") or {}).get("purchasable_offer") or []
    entry = next((e for e in po_entries if e.get("marketplace_id") in (None, mkt)),
                 po_entries[0] if po_entries else {})
    status = s0.get("status") or []
    return {
        "sku": data.get("sku", sku),
        "asin": s0.get("asin"),
        "product_type": s0.get("productType"),
        "status": status,
        "buyable": "BUYABLE" in status,
        "item_name": s0.get("itemName"),
        "our_price": _schedule_value(entry.get("our_price")),
        "min_allowed": _schedule_value(entry.get("minimum_seller_allowed_price")),
        "max_allowed": _schedule_value(entry.get("maximum_seller_allowed_price")),
    }


def patch_price(seller_id_: str, sku: str, product_type: str, price: float,
                *, minimum: float | None = None, maximum: float | None = None) -> dict:
    """ESCREVE NA AMAZON: PATCH de preço na Listings Items (5 req/s burst 5).

    Vai com op `merge` no atributo `purchasable_offer` (padrão da SSK) e manda
    mínimo/máximo junto para o merge não perder o que já está configurado.
    Só é chamado por `precificar --aplicar`.
    """
    mkt = marketplace_id()
    offer: dict = {
        "marketplace_id": mkt,
        "currency": "BRL",
        "audience": "ALL",
        "our_price": [{"schedule": [{"value_with_tax": round(float(price), 2)}]}],
    }
    if minimum is not None:
        offer["minimum_seller_allowed_price"] = [{"schedule": [{"value_with_tax": round(float(minimum), 2)}]}]
    if maximum is not None:
        offer["maximum_seller_allowed_price"] = [{"schedule": [{"value_with_tax": round(float(maximum), 2)}]}]
    body = {"productType": product_type,
            "patches": [{"op": "merge", "path": "/attributes/purchasable_offer", "value": [offer]}]}
    data = request("PATCH", f"/listings/2021-08-01/items/{seller_id_}/{sku}",
                   params={"marketplaceIds": mkt, "includedData": "issues"}, body=body)
    return {"status": data.get("status"), "submissionId": data.get("submissionId"),
            "issues": data.get("issues") or []}


# ------------------------------------------------------------------ Pricing / Fees

def item_offers(asin: str) -> dict:
    """Ofertas do ASIN (Pricing v0 getItemOffers): quem ganha o buy-box e preços."""
    mkt = marketplace_id()
    data = request("GET", f"/products/pricing/v0/items/{asin}/offers",
                   params={"MarketplaceId": mkt, "ItemCondition": "New", "CustomerType": "Consumer"})
    pl = data.get("payload") or {}
    summary = pl.get("Summary") or {}

    def price_of(entry: dict | None) -> float | None:
        if not entry:
            return None
        landed = (entry.get("LandedPrice") or {}).get("Amount")
        if landed is None:
            landed = (entry.get("ListingPrice") or {}).get("Amount")
        return float(landed) if landed is not None else None

    offers = []
    for o in pl.get("Offers") or []:
        offers.append({
            "preco": float((o.get("ListingPrice") or {}).get("Amount") or 0.0),
            "fba": bool(o.get("IsFulfilledByAmazon")),
            "buybox": bool(o.get("IsBuyBoxWinner")),
            "condicao": o.get("SubCondition"),
        })
    buybox_vals = [v for v in (price_of(e) for e in (summary.get("BuyBoxPrices") or [])) if v is not None]
    menor_vals = [v for v in (price_of(e) for e in (summary.get("LowestPrices") or [])) if v is not None]
    return {
        "total_ofertas": summary.get("TotalOfferCount"),
        "buybox": min(buybox_vals) if buybox_vals else None,
        "menor": min(menor_vals) if menor_vals else None,
        "ofertas": offers,
        "numero_ofertas": summary.get("NumberOfOffers"),
    }


def fees_estimate(asin: str, price: float, *, is_fba: bool = True) -> dict:
    """Estimativa de taxas (Product Fees getMyFeesEstimateForASIN) para um preço."""
    mkt = marketplace_id()
    body = {"FeesEstimateRequest": {
        "MarketplaceId": mkt,
        "IsAmazonFulfilled": bool(is_fba),
        "PriceToEstimateFees": {"ListingPrice": {"CurrencyCode": "BRL", "Amount": float(price)},
                                 "Shipping": {"CurrencyCode": "BRL", "Amount": 0}},
        "Identifier": "hermes_agent",
    }}
    data = request("POST", f"/products/fees/v0/items/{asin}/feesEstimate", body=body, timeout=90)
    result = ((data.get("payload") or {}).get("FeesEstimateResult")) or {}
    fe = result.get("FeesEstimate") or {}
    referral, outros, detalhes = 0.0, 0.0, []
    for d in fe.get("FeeDetailList") or []:
        t = d.get("FeeType")
        v = float(((d.get("FinalFee") or {}).get("Amount") or (d.get("FeeAmount") or {}).get("Amount") or 0.0))
        detalhes.append({"tipo": t, "valor": v})
        if t == "ReferralFee":
            referral += v
        else:
            outros += v
    return {
        "asin": asin,
        "preco_consultado": float(price),
        "fba": bool(is_fba),
        "status": result.get("Status"),
        "total": float(((fe.get("TotalFeesEstimate") or {}).get("Amount") or 0.0)),
        "comissao": round(referral, 2),
        "outras": round(outros, 2),
        "detalhes": detalhes,
        "estimado_em": fe.get("TimeOfFeesEstimation"),
    }


# ------------------------------------------------------------------ Fulfillment Inbound (envios FBA)

def catalog_dimensions(asin: str) -> dict:
    """Dimensões do catálogo (2022-04-01): item/package em cm, volume m³ da embalagem
    e armazenagem mensal FBA BR (tabela sellercentral 200612770: R$ 75/m³/mês se
    volume < 0,01 m³; R$ 37,50/m³/mês caso contrário; >365 dias: +R$ 525/m³).
    """
    mkt = marketplace_id()
    r = request("GET", f"/catalog/2022-04-01/items/{asin}",
                params={"marketplaceIds": mkt, "includedData": "dimensions"}, timeout=60)
    out: dict = {"asin": asin}

    def _cm(m):
        if not m:
            return None
        v = float(m.get("value") or 0)
        u = (m.get("unit") or "").lower()
        if u.startswith("inch"):
            v *= 2.54
        elif u.startswith("millimeter"):
            v /= 10
        elif u.startswith("feet") or u.startswith("foot"):
            v *= 30.48
        return round(v, 2)

    for x in r.get("dimensions") or []:
        for esc in ("item", "package"):
            v = x.get(esc) or {}
            L, W, H = _cm(v.get("length")), _cm(v.get("width")), _cm(v.get("height"))
            if not (L and W and H):
                continue
            vol = round(L * W * H / 1_000_000, 5)
            taxa = 75.0 if vol < 0.01 else 37.5
            out[esc] = {"cm": [L, W, H], "volume_m3": vol, "taxa_m3": taxa,
                        "armazenagem_mes": round(vol * taxa, 2)}
    p = out.get("package") or out.get("item")
    if p:
        out["volume_m3"] = p["volume_m3"]
        out["taxa_m3"] = p["taxa_m3"]
        out["armazenagem_mes"] = p["armazenagem_mes"]
    return out


def inbound_shipments(days_back: int = 400) -> list[dict]:
    """Envios FBA (Fulfillment Inbound v0): getShipments + getShipmentItems por envio.

    Leitura. Obs.: o NextToken do v0 repete a mesma página (não paginar por ele) —
    pega a 1ª página e deduplica por ShipmentId; itens idem (só 1ª página).
    Status CLOSED = envio realizado; CANCELLED = rascunho/cancelado (não conta).
    """
    mkt = marketplace_id()
    status = ("WORKING,READY_TO_SHIP,IN_TRANSIT,DELIVERED,CHECKED_IN,RECEIVING,"
              "CLOSED,CANCELLED")
    agora = datetime.now(timezone.utc)
    r = request("GET", "/fba/inbound/v0/shipments", params={
        "MarketplaceId": mkt, "QueryType": "DATE_RANGE",
        "LastUpdatedAfter": (agora - timedelta(days=days_back)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "LastUpdatedBefore": (agora + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "ShipmentStatusList": status, "PageSize": 50}, timeout=60)
    data = (r.get("payload") or {}).get("ShipmentData") or []
    envios, vistos = [], set()
    for s in sorted(data, key=lambda x: x.get("ShipmentName") or ""):
        sid = s.get("ShipmentId")
        if not sid or sid in vistos:
            continue
        vistos.add(sid)
        it = request("GET", f"/fba/inbound/v0/shipments/{sid}/items",
                     params={"MarketplaceId": mkt, "PageSize": 50}, timeout=60)
        por: dict = {}
        for i in (it.get("payload") or {}).get("ItemData") or []:
            k = i.get("SellerSKU")
            if not k:
                continue
            e = por.setdefault(k, {"sku": k, "enviado": 0, "recebido": 0,
                                   "fnsku": i.get("FulfillmentNetworkSKU")})
            e["enviado"] += int(i.get("QuantityShipped") or 0)
            e["recebido"] += int(i.get("QuantityReceived") or 0)
        envios.append({"shipmentId": sid, "nome": s.get("ShipmentName"),
                       "status": s.get("ShipmentStatus"),
                       "fc": s.get("DestinationFulfillmentCenterId"),
                       "itens": sorted(por.values(), key=lambda x: x["sku"])})
    return envios


# ------------------------------------------------------------------ Finances

def financial_event_groups(since_iso: str, max_pages: int = 20) -> list[dict]:
    """Grupos financeiros (repasses) a partir de `since_iso` (ISO UTC)."""
    out: list[dict] = []
    next_token = None
    for _ in range(max_pages):
        params: dict = {"MaxResultsPerPage": 100, "FinancialEventGroupStartedAfter": since_iso}
        if next_token:
            params["NextToken"] = next_token
        data = request("GET", "/finances/v0/financialEventGroups", params=params)
        pl = data.get("payload") or {}
        for g in pl.get("FinancialEventGroupList") or []:
            out.append({
                "id": g.get("FinancialEventGroupId"),
                "status": g.get("ProcessingStatus"),
                "total": _amount(g.get("OriginalTotal")),
                "moeda": (g.get("OriginalTotal") or {}).get("CurrencyCode"),
                "data_repasse": g.get("FundTransferDate"),
                "status_repasse": g.get("FundTransferStatus"),
                "account_tail": g.get("AccountTail"),
                "saldo_inicial": _amount(g.get("BeginningBalance")),
            })
        next_token = pl.get("NextToken")
        if not next_token:
            break
    return out


def financial_events_by_group(group_id: str, max_pages: int = 25) -> dict:
    """Eventos financeiros de um grupo (financialEventGroups/{id}/financialEvents)."""
    events: dict = {"ShipmentEventList": [], "RefundEventList": []}
    next_token = None
    for _ in range(max_pages):
        params: dict = {"MaxResultsPerPage": 100}
        if next_token:
            params["NextToken"] = next_token
        data = request("GET", f"/finances/v0/financialEventGroups/{group_id}/financialEvents",
                       params=params)
        fe = (data.get("payload") or {}).get("FinancialEvents") or {}
        for k, v in fe.items():
            if isinstance(v, list):
                events.setdefault(k, []).extend(v)
        next_token = data.get("NextToken") or (data.get("payload") or {}).get("NextToken")
        if not next_token:
            break
    return events


def aggregate_financial_events(events: dict) -> dict:
    """Soma um conjunto de FinancialEvents por tipo (receitas, taxas, reembolsos)."""
    from collections import defaultdict

    receitas: dict = defaultdict(float)
    taxas: dict = defaultdict(float)
    reembolsos_charge: dict = defaultdict(float)
    reembolsos_fee: dict = defaultdict(float)

    for ev in events.get("ShipmentEventList") or []:
        for it in ev.get("ShipmentItemList") or []:
            for c in it.get("ItemChargeList") or []:
                receitas[c.get("ChargeType")] += _amount(c.get("ChargeAmount"))
            for f in it.get("ItemFeeList") or []:
                taxas[f.get("FeeType")] += _amount(f.get("FeeAmount"))
            for p in it.get("PromotionList") or []:
                reembolsos_charge[f"Promo:{p.get('PromotionType')}"] += _amount(p.get("PromotionAmount"))
    for ev in events.get("RefundEventList") or []:
        for it in ev.get("ShipmentItemAdjustmentList") or []:
            for c in it.get("ItemChargeAdjustmentList") or []:
                reembolsos_charge[c.get("ChargeType")] += _amount(c.get("ChargeAdjustment"))
            for f in it.get("ItemFeeAdjustmentList") or []:
                reembolsos_fee[f.get("FeeType")] += _amount(f.get("FeeAdjustment"))
            for p in it.get("PromotionAdjustmentList") or []:
                reembolsos_charge[f"Promo:{p.get('PromotionType')}"] += _amount(p.get("PromotionAmount"))

    def clean(d: dict) -> dict:
        return {k: round(v, 2) for k, v in sorted(d.items(), key=lambda kv: -abs(kv[1])) if abs(v) >= 0.005}

    receitas_c, taxas_c = clean(receitas), clean(taxas)
    rch, rf = clean(reembolsos_charge), clean(reembolsos_fee)
    liquido = round(sum(receitas_c.values()) + sum(taxas_c.values())
                    + sum(rch.values()) + sum(rf.values()), 2)
    return {"receitas": receitas_c, "taxas": taxas_c,
            "reembolsos_cobranca": rch, "reembolsos_taxa": rf, "liquido": liquido}
