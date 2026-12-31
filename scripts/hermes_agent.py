#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""hermes_agent.py — interface ÚNICA do agente Amazon (por loja: LLOD / Yomi)

LEITURA por padrão. Não existe comando que escreva na SP-API (preço, listagem,
remessa, anúncio), com UMA exceção: `precificar --aplicar` envia PATCH de preço
na Listings Items (rotina de preço). Sem --aplicar, `precificar` é só plano.
O comando `coletar` baixa relatórios (GET_...) e grava em cache/.

Verbos
------
  status                  cobertura dos caches, último mês, log do timer diário
  meses [--n 12]          série mensal: pedidos, unidades, faturamento, ticket
  mes [AAAA-MM]           resumo de um mês (default: último com cache)
  skus [--mes AAAA-MM]    ranking de SKUs/ASINs do mês
  produto <SKU|ASIN>      detalhe de um produto + série mês a mês
  estoque [--mes AAAA-MM] estoque FBA (AFN) do cache + listagens ativas
  taxas [--mes AAAA-MM]   taxas Amazon por tipo (settlements do cache)
  lucro [--mes AAAA-MM]   margem bruta estimada (usa custo cadastrado)
  dre [--mes AAAA-MM]     DRE do mês: impostos, taxas, CPV, MC, fixos, break-even
  cenario <SKU|ASIN> [preço] [--fbm]  cenário de preço: sobra, piso, FOEP e veredito
  repasses [--desde D] [--detalhe]   repasses Amazon (financialEventGroups + composição)
  simular <SKU|ASIN> <preço> [--fbm]   taxas estimadas (Product Fees) + lucro (custo cadastrado)
  preco-minimo <SKU|ASIN> [--custo R$] [--imposto %] [--margem %]   preço mínimo (motor SSK)
  radar <SKU|ASIN>        ofertas, buy-box e FOEP (destaque) do ASIN
  precificar [--aplicar]  rotina de preço: em destaque sobe R$1; fora, alvo FOEP
  envios [--atualizar]    envios FBA (Fulfillment Inbound v0): SKUs enviados/recebidos
  custo [--sku SKU]       custo total por SKU: aquisição + taxas do marketplace
  coletar [--start D --end D] [--timeout-min N]   (rede, leitura) baixa o mês e regenera o dashboard
  dashboard               regenera analytics.html

Global: --json (saída JSON de máquina)

O JSON é a fonte da verdade; o texto é só para leitura humana.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import logging
import os
import re
import subprocess
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Re-exec com o venv DESTE projeto (LLOD → amazon-inventory/.venv; Yomi →
# amazon-inventory-yomi/.venv): o shebang env python3 sozinho pegaria o python do
# sistema, que não tem openpyxl/cryptography.
_VENV_PY = ROOT / ".venv" / "bin" / "python"
if _VENV_PY.is_file() and Path(sys.prefix).resolve() != (ROOT / ".venv").resolve():
    os.execv(str(_VENV_PY), [str(_VENV_PY), __file__, *sys.argv[1:]])

sys.path.insert(0, str(ROOT))

import inventario as inv  # noqa: E402
import dashboard as dsh  # noqa: E402
import spapi  # noqa: E402
import preco  # noqa: E402
import dre  # noqa: E402

logging.getLogger().setLevel(logging.WARNING)
LOG_DIR = Path.home() / ".local/state" / ROOT.name


def _env_val(chave: str) -> str | None:
    """Valor de uma chave NÃO-secreta do .env do projeto (nome da loja)."""
    try:
        for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith(chave + "="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return None


LOJA_NOME = _env_val("AMAZON_LOJA_NOME") or "LLOD"
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho",
         "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]
FILE_RE = re.compile(r"cache_(mensal|historico)_(\d{4})-?(\d{2})\.json$")


# ---------------------------------------------------------------- helpers

def brl(v) -> str:
    s = f"{float(v):,.2f}".replace(",", "x").replace(".", ",").replace("x", ".")
    return f"R$ {s}"


def num(v) -> str:
    return f"{int(v):,}".replace(",", ".")


def label(key: str) -> str:
    y, m = key.split("-")
    return f"{MESES[int(m) - 1].title()}/{y}"


def index() -> dict:
    """{YYYY-MM: {'mensal': Path, 'historico': Path}} ordenado."""
    out: dict = {}
    for p in sorted((ROOT / "cache").glob("cache_*.json")):
        m = FILE_RE.search(p.name)
        if not m:
            continue
        kind, y, mo = m.groups()
        out.setdefault(f"{y}-{mo}", {})[kind] = p
    return dict(sorted(out.items()))


def norm_month(arg: str | None, idx: dict | None = None) -> str:
    idx = idx if idx is not None else index()
    if not arg or arg == "atual":
        return date.today().strftime("%Y-%m")
    if arg == "ultimo":
        return list(idx)[-1] if idx else date.today().strftime("%Y-%m")
    m = re.fullmatch(r"(\d{4})-?(\d{2})", arg.strip())
    if not m:
        raise SystemExit(f"mês inválido: {arg!r} (use AAAA-MM, 'atual' ou 'ultimo')")
    return f"{m.group(1)}-{m.group(2)}"


def load_month(key: str, idx: dict | None = None) -> dict:
    idx = idx if idx is not None else index()
    if key not in idx:
        raise SystemExit(
            f"Sem cache para {label(key)} (esperado cache/cache_mensal_{key.replace('-', '')}.json "
            f"ou cache_historico_{key.replace('-', '')}.json).\n"
            f"Rodou 'coletar' para baixar o mês? Cobertura atual: {list(idx)[0]} a {list(idx)[-1]}.")
    e = idx[key]
    path = e.get("mensal") or e.get("historico")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if "rows" in payload:
        header, rows = payload["header"], payload["rows"]
    else:
        header, rows = inv.parse_flat_file(payload["pedidos"])
    summary = inv.summarise_orders(header, rows)
    return {"key": key, "kind": "mensal" if e.get("mensal") else "historico",
            "path": str(path), "start": payload.get("start"), "end": payload.get("end"),
            "summary": summary, "payload": payload}


def products_of(m: dict) -> list:
    """[{'sku','asin','titulo','unidades','pedidos','total'}] ordenado por faturamento."""
    return [
        {"sku": p[0], "asin": p[1], "titulo": p[2], "unidades": p[3],
         "pedidos": p[4], "total": p[5]}
        for p in m["summary"]["products"]
    ]


def fees_of(payload: dict) -> dict:
    texts = payload.get("settlements") or []
    if not texts:
        return {}
    totals: dict = {}
    for _oid, f in inv.parse_settlement_fees(texts).items():
        for tipo, valor in f.items():
            totals[tipo] = totals.get(tipo, 0.0) + valor
    return dict(sorted(totals.items(), key=lambda kv: -abs(kv[1])))


def afn_of(payload: dict) -> dict | None:
    """{'skus': {sku: {...}}, 'total': n, 'com_estoque': n, 'unidades': n}"""
    text = payload.get("afn")
    if not text:
        return None
    header, rows = inv.parse_flat_file(text)
    ix = {n: i for i, n in enumerate(header)}
    i_sku, i_asin = ix.get("seller-sku"), ix.get("asin")
    i_qty, i_cond = ix.get("Quantity Available"), ix.get("Warehouse-Condition-code")
    skus: dict = {}
    for r in rows:
        sku = inv._cell(r, i_sku).strip()
        if not sku:
            continue
        s = skus.setdefault(sku, {"sku": sku, "asin": inv._cell(r, i_asin).strip(),
                                  "sellable": 0, "unsellable": 0})
        try:
            q = int(float(inv._cell(r, i_qty) or 0))
        except ValueError:
            q = 0
        cond = (inv._cell(r, i_cond) or "").strip().upper()
        if cond == "SELLABLE":
            s["sellable"] += q
        else:
            s["unsellable"] += q
    for s in skus.values():
        s["total"] = s["sellable"] + s["unsellable"]
    return {"skus": skus, "total_skus": len(skus),
            "com_estoque": sum(1 for s in skus.values() if s["sellable"] > 0),
            "unidades": sum(s["sellable"] for s in skus.values())}


def listings_of(payload: dict) -> list:
    text = payload.get("inventario")
    if not text:
        return []
    header, rows = inv.parse_flat_file(text)
    ix = {n: i for i, n in enumerate(header)}
    out = []
    for r in rows:
        out.append({
            "sku": inv._cell(r, ix.get("seller-sku")).strip(),
            "asin": inv._cell(r, ix.get("asin1") or ix.get("asin")).strip(),
            "nome": inv._cell(r, ix.get("item-name")).strip(),
            "preco": inv._to_float(inv._cell(r, ix.get("price"))),
            "canal": inv._cell(r, ix.get("fulfillment-channel")).strip(),
            "status": inv._cell(r, ix.get("status")).strip(),
        })
    return out


def parse_day(s: str) -> date:
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise SystemExit(f"data inválida: {s!r} (use AAAA-MM-DD)")


def month_closed(key: str, end: str | None) -> bool:
    y, mo = map(int, key.split("-"))
    nxt = date(y + (mo == 12), 1 if mo == 12 else mo + 1, 1)
    return bool(end) and date.fromisoformat(end) >= date.fromordinal(nxt.toordinal() - 1)


# ---------------------------------------------------------------- verbs

def v_status(a):
    idx = index()
    if not idx:
        return {"erro": "nenhum cache em cache/"}
    keys = list(idx)
    latest = keys[-1]
    m = load_month(latest, idx)
    today = date.today()
    cur = today.strftime("%Y-%m")
    logf = LOG_DIR / "diario.log"
    last_log = logf.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-1:] \
        if logf.is_file() else []
    try:
        en = subprocess.run(["systemctl", "--user", "is-enabled", f"{ROOT.name}-diario.timer"],
                            capture_output=True, text=True).stdout.strip()
    except Exception:
        en = ""
    s = m["summary"]
    out = {
        "hoje": today.isoformat(),
        "cobertura": {"primeiro": keys[0], "ultimo": keys[-1], "meses": len(keys),
                      "com_mensal": [k for k in keys if "mensal" in idx[k]]},
        "ultimo_cache": {"mes": latest, "start": m["start"], "end": m["end"],
                         "tipo": m["kind"], "arquivo": m["path"]},
        "mes_corrente": {"mes": cur,
                         "coletado": cur in idx,
                         "aviso": None if cur in idx else
                         f"sem coleta de {label(cur)} — rode `coletar` para baixar até hoje"},
        "timer_diario": {"habilitado": en, "ultima_linha_log": last_log[0] if last_log else None},
        "ultimo_mes": {"pedidos": s["pedidos"], "unidades": s["unidades"], "total": s["total"],
                       "fechado": month_closed(latest, m["end"])},
    }
    print(f"Loja Amazon ({LOJA_NOME}) — estado dos dados em {today.isoformat()}")
    print(f"  ambiente  : {'sandbox (mock)' if spapi.base_url() != spapi.BASE_URL else 'produção'}")
    print(f"  cobertura : {keys[0]} → {keys[-1]}  ({len(keys)} meses; "
          f"{len(out['cobertura']['com_mensal'])} com cache mensal)")
    print(f"  último    : {label(latest)} ({m['start']} a {m['end']}) — cache {m['kind']}"
          + (" — FECHADO" if out["ultimo_mes"]["fechado"] else " — PARCIAL"))
    print(f"  vendas    : {num(s['pedidos'])} pedidos, {num(s['unidades'])} unidades, {brl(s['total'])}")
    if cur in idx:
        print(f"  mês atual : {label(cur)} coletado")
    else:
        print(f"  mês atual : SEM COLETA de {label(cur)} — rode `coletar`")
    print(f"  timer     : {ROOT.name}-diario {en or '?'} | log: {last_log[0] if last_log else '(vazio)'}")
    return out


def v_meses(a):
    idx = index()
    keys = list(idx)[-a.n:] if a.n else list(idx)
    rows = []
    for k in keys:
        m = load_month(k, idx)
        s = m["summary"]
        rows.append({"mes": k, "rotulo": label(k), "inicio": m["start"], "fim": m["end"],
                     "tipo": m["kind"], "pedidos": s["pedidos"], "unidades": s["unidades"],
                     "total": s["total"],
                     "ticket_medio": round(s["total"] / s["pedidos"], 2) if s["pedidos"] else 0.0,
                     "fechado": month_closed(k, m["end"])})
    print(f"{'mês':<9} {'período':<25} {'pedidos':>8} {'unid.':>8} {'faturamento':>14} {'ticket':>9}")
    for r in rows:
        flag = "" if r["fechado"] else " *"
        print(f"{r['mes']:<9} {r['inicio']} a {r['fim']:<12} {r['pedidos']:>8} {r['unidades']:>8}"
              f" {brl(r['total']):>14} {brl(r['ticket_medio']):>9}{flag}")
    print("* mês parcial (coleta até o fim listado; mês fechado = 1º ao último dia)")
    return {"meses": rows}


def v_mes(a):
    idx = index()
    key = norm_month(a.mes, idx)
    m = load_month(key, idx)
    s = m["summary"]
    prods = products_of(m)
    fe = fees_of(m["payload"])
    out = {"mes": key, "rotulo": label(key), "inicio": m["start"], "fim": m["end"],
           "fechado": month_closed(key, m["end"]),
           "pedidos": s["pedidos"], "unidades": s["unidades"], "faturamento": s["total"],
           "ticket_medio": round(s["total"] / s["pedidos"], 2) if s["pedidos"] else 0.0,
           "top_produtos": prods[:5],
           "taxas_total": round(sum(fe.values()), 2) if fe else None,
           "taxas_por_tipo": fe or None}
    print(f"{label(key)} — {m['start']} a {m['end']}"
          + ("" if out["fechado"] else "  (PARCIAL)"))
    print(f"  pedidos: {num(s['pedidos'])} | unidades: {num(s['unidades'])} | "
          f"faturamento: {brl(s['total'])} | ticket médio: {brl(out['ticket_medio'])}")
    if prods:
        print("  top produtos:")
        for p in prods[:5]:
            print(f"    {p['sku']:<16} {num(p['unidades']):>6} un  {brl(p['total']):>13}  {p['titulo'][:52]}")
    if fe:
        print(f"  taxas Amazon (settlement): {brl(out['taxas_total'])}")
    else:
        print("  taxas Amazon: sem dados de settlement no cache deste mês")
    return out


def v_skus(a):
    idx = index()
    key = norm_month(a.mes, idx)
    m = load_month(key, idx)
    prods = products_of(m)[:a.top]
    print(f"Top {len(prods)} SKUs/ASINs — {label(key)} ({m['start']} a {m['end']})")
    print(f"{'#':>2} {'SKU':<16} {'ASIN':<12} {'un.':>6} {'ped.':>5} {'total':>13}  título")
    for i, p in enumerate(prods, 1):
        print(f"{i:>2} {p['sku']:<16} {p['asin']:<12} {p['unidades']:>6} {p['pedidos']:>5}"
              f" {brl(p['total']):>13}  {p['titulo'][:48]}")
    return {"mes": key, "skus": prods}


def v_produto(a):
    idx = index()
    q = a.busca.strip()
    ser = []
    achado = None
    for k in idx:
        m = load_month(k, idx)
        for p in products_of(m):
            if p["sku"].upper() == q.upper() or p["asin"].upper() == q.upper():
                ser.append({"mes": k, **p})
                achado = achado or p
    if not achado:
        raise SystemExit(f"Nada encontrado para {q!r} em nenhum mês do cache.")
    last = load_month(list(idx)[-1], idx)
    lst = [l for l in listings_of(last["payload"]) if l["sku"].upper() == achado["sku"].upper()][:1]
    afn = afn_of(last["payload"])
    est = None
    if afn:
        sk = afn["skus"].get(achado["sku"], {})
        est = {"sellable": sk.get("sellable", 0), "unsellable": sk.get("unsellable", 0),
               "asof": last["end"] or last["key"]}
    out = {"busca": q, "sku": achado["sku"], "asin": achado["asin"], "titulo": achado["titulo"],
           "listagem": lst[0] if lst else None, "estoque": est,
           "serie": [{"mes": s["mes"], "unidades": s["unidades"], "pedidos": s["pedidos"],
                      "total": s["total"]} for s in ser],
           "total_periodo": {"unidades": sum(s["unidades"] for s in ser),
                             "total": round(sum(s["total"] for s in ser), 2)}}
    print(f"{achado['sku']} ({achado['asin']}) — {achado['titulo'][:70]}")
    if lst:
        l = lst[0]
        print(f"  listagem: {brl(l['preco'])} | canal {l['canal']} | status {l['status']}")
    if est:
        print(f"  estoque FBA ({est['asof']}): {est['sellable']} vendável, {est['unsellable']} inservível")
    print("  série mensal:")
    for s in ser:
        print(f"    {s['mes']}  {s['unidades']:>4} un  {brl(s['total']):>12}")
    print(f"  total no período: {num(out['total_periodo']['unidades'])} un / {brl(out['total_periodo']['total'])}")
    return out


def v_estoque(a):
    idx = index()
    key = norm_month(a.mes, idx) if a.mes else None
    if key:
        m = load_month(key, idx)
    else:
        cand = [k for k in reversed(list(idx)) if "mensal" in idx[k]]
        key = cand[0] if cand else list(idx)[-1]
        m = load_month(key, idx)
    afn = afn_of(m["payload"])
    lst = listings_of(m["payload"])
    if not afn:
        return {"mes": key, "erro": "este cache não tem relatório AFN (estoque FBA)"}
    vend = {p["sku"]: p for p in products_of(m)}
    linhas = []
    for sku, s in sorted(afn["skus"].items(), key=lambda kv: (-kv[1]["sellable"], kv[0])):
        v = vend.get(sku)
        linhas.append({"sku": sku, "asin": s["asin"], "sellable": s["sellable"],
                       "unsellable": s["unsellable"], "vendidas_mes": v["unidades"] if v else 0,
                       "faturamento_mes": v["total"] if v else 0.0})
    out = {"mes": key, "asof": m["end"], "total_skus": afn["total_skus"],
           "com_estoque": afn["com_estoque"], "unidades": afn["unidades"],
           "parados": sum(1 for l in linhas if l["sellable"] > 0 and l["vendidas_mes"] == 0),
           "listagens_ativas": sum(1 for l in lst if l["status"].lower() == "active"),
           "total_listagens": len(lst), "linhas": linhas}
    print(f"Estoque FBA (AFN) — snapshot do cache de {label(key)} (até {m['end']})")
    print(f"  {afn['total_skus']} SKUs no AFN | {afn['com_estoque']} com estoque | "
          f"{num(afn['unidades'])} unidades vendáveis | {out['parados']} sem venda no mês")
    print(f"  listagens: {out['listagens_ativas']} ativas de {out['total_listagens']}")
    print(f"  {'SKU':<16} {'ASIN':<12} {'vendável':>8} {'inserv.':>7} {'vendas mês':>10}")
    for l in linhas[:a.top]:
        print(f"  {l['sku']:<16} {l['asin']:<12} {l['sellable']:>8} {l['unsellable']:>7}"
              f" {l['vendidas_mes']:>10}")
    if len(linhas) > a.top:
        print(f"  ... +{len(linhas) - a.top} SKUs (use --top N para ver mais)")
    return out


def v_taxas(a):
    idx = index()
    key = norm_month(a.mes if a.mes else "ultimo", idx)
    m = load_month(key, idx)
    fe = fees_of(m["payload"])
    if not fe:
        out = {"mes": key, "taxas": None,
               "aviso": "cache deste mês sem settlements; `coletar` busca "
                        "GET_V2_SETTLEMENT_REPORT_DATA_FLAT_FILE_V2 (exige o papel "
                        "'Finance and Accounting' no app e autorização vigente)"}
        print(f"{label(key)}: sem dados de taxa no cache (settlements vazios).")
        print("  exige o papel 'Finance and Accounting' no app (Developer Console) e "
              "autorização vigente; relatórios ficam retidos ~90 dias.")
        print("  rode `coletar` para tentar baixar — o log diz se foi 403 (papel) ou lista vazia.")
        return out
    tot = sum(fe.values())
    print(f"Taxas Amazon por tipo — {label(key)} (negativo = custo, positivo = crédito)")
    for t, v in fe.items():
        print(f"  {t:<44} {brl(v):>13}")
    print(f"  {'TOTAL':<44} {brl(tot):>13}")
    return {"mes": key, "taxas": fe, "total": round(tot, 2)}


def fretes_por_sku():
    """Frete por unidade por SKU, a partir de cache/envios_fba.json + cache/fretes_envio.json
    (valor por envio; rateado por unidade entre os itens do envio). Envios CANCELLED ficam fora."""
    ev = ROOT / "cache" / "envios_fba.json"
    fr = ROOT / "cache" / "fretes_envio.json"
    if not (ev.is_file() and fr.is_file()):
        return {}
    try:
        envios = json.loads(ev.read_text(encoding="utf-8")).get("envios") or []
        fretes = json.loads(fr.read_text(encoding="utf-8")).get("fretes") or {}
    except ValueError:
        return {}
    tot_un: dict = {}
    tot_fr: dict = {}
    for e in envios:
        if e.get("status") != "CLOSED":
            continue
        f = fretes.get(e.get("shipmentId"))
        if not f:
            continue
        valor = float(f.get("valor") if isinstance(f, dict) else f)
        itens = e.get("itens") or []
        unidades = sum(int(i.get("enviado") or 0) for i in itens)
        if unidades <= 0:
            continue
        for i in itens:
            u = int(i.get("enviado") or 0)
            sku = i.get("sku")
            tot_un[sku] = tot_un.get(sku, 0) + u
            tot_fr[sku] = tot_fr.get(sku, 0.0) + valor * u / unidades
    return {s: round(tot_fr[s] / tot_un[s], 4) for s in tot_un if tot_un[s]}


def _custos_extras():
    """Custos por unidade além do cadastro + custo fixo mensal (cache/custo_config.json
    {"preparo_un": 1.5, "frete_un": 0.0, "custo_fixo_mensal": 0.0}; opcional, default 0)."""
    p = ROOT / "cache" / "custo_config.json"
    out = {"preparo_un": 0.0, "frete_un": 0.0, "custo_fixo_mensal": 0.0}
    if p.is_file():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            out["preparo_un"] = float(d.get("preparo_un") or 0.0)
            out["frete_un"] = float(d.get("frete_un") or 0.0)
            out["custo_fixo_mensal"] = float(d.get("custo_fixo_mensal") or 0.0)
        except (ValueError, TypeError, OSError):
            pass
    return out


def v_lucro(a):
    idx = index()
    key = norm_month(a.mes if a.mes else "ultimo", idx)
    m = load_month(key, idx)
    s = m["summary"]
    prods = products_of(m)
    cad = inv.load_cadastro()
    extras = _custos_extras()
    prep_un = extras["preparo_un"]
    frete_cfg = extras["frete_un"]
    frete_map = fretes_por_sku()
    fe = fees_of(m["payload"])
    costo_total = 0.0
    cobertos = 0.0
    sem_custo = []
    for p in prods:
        c = cad.get(p["sku"])
        if c is None:
            sem_custo.append(p["sku"])
            continue
        costo_total += (c + prep_un + frete_map.get(p["sku"], frete_cfg)) * p["unidades"]
        cobertos += p["total"]
    taxas = sum(fe.values()) if fe else None
    fixo = extras.get("custo_fixo_mensal", 0.0)
    lucro_bruto = round(s["total"] + (taxas or 0.0) - costo_total, 2)
    out = {
        "mes": key, "faturamento": s["total"], "taxas": round(taxas, 2) if taxas is not None else None,
        "custo_produtos_cadastrados": round(costo_total, 2),
        "cobertura_custo": {"percentual_faturamento": round(100 * cobertos / s["total"], 1) if s["total"] else 0,
                            "skus_com_custo": len(cad), "skus_vendidos": len(prods),
                            "sem_custo": sem_custo[:20]},
        "lucro_bruto_estimado": lucro_bruto,
        "custos_fixos_mensais": fixo,
        "lucro_apos_custos_fixos": round(lucro_bruto - fixo, 2) if fixo else lucro_bruto,
        "avisos": [],
    }
    if taxas is None:
        out["avisos"].append("sem dados de taxas (settlements) neste cache — lucro superestimado")
    if cobertos < s["total"]:
        out["avisos"].append(f"só {out['cobertura_custo']['percentual_faturamento']}% do faturamento tem custo cadastrado")
    print(f"Lucro bruto estimado — {label(key)}")
    print(f"  faturamento: {brl(s['total'])}")
    print(f"  taxas Amazon: {'sem dados' if taxas is None else brl(taxas)}")
    print(f"  custo (SKUs cadastrados): {brl(costo_total)}  "
          f"(cobre {out['cobertura_custo']['percentual_faturamento']}% do faturamento)")
    print(f"  → lucro bruto estimado: {brl(lucro_bruto)}")
    if fixo:
        print(f"  custos fixos mensais: {brl(fixo)}  (endereço fiscal SP — custo_config.json)")
        print(f"  → lucro após custos fixos: {brl(out['lucro_apos_custos_fixos'])}")
    for w in out["avisos"]:
        print(f"  AVISO: {w}")
    if sem_custo:
        print(f"  SKUs sem custo cadastrado: {', '.join(sem_custo[:8])}"
              + (f" (+{len(sem_custo) - 8})" if len(sem_custo) > 8 else ""))
    return out


def v_dre(a):
    """DRE do mês (portada do SSK consolidated-dre): faturamento → impostos →
    comissões/FBA → CPV → insumos → margem de contribuição → fixos → resultado."""
    idx = index()
    if not idx:
        raise SystemExit("nenhum cache em cache/ — rode `coletar`")
    key = norm_month(a.mes if a.mes else "ultimo", idx)
    m = load_month(key, idx)
    s = m["summary"]
    prods = products_of(m)
    cad = inv.load_cadastro()
    extras = _custos_extras()
    frete_map = fretes_por_sku()
    aliq = _aliquota_do_mes(key, idx)
    if not aliq.get("ok"):
        raise SystemExit("imposto não calculado: "
                         + "; ".join(aliq.get("avisos") or [str(aliq.get("motivo"))]))
    taxa = aliq.get("aliquota_ajustada", aliq.get("aliquota", 0.0))
    faturamento = float(s["total"])
    impostos = round(faturamento * taxa, 2)
    fe = fees_of(m["payload"])
    comissao = fba = outras = 0.0
    for tipo, val in fe.items():
        low = tipo.lower()
        if "commission" in low:
            comissao += -val
        elif "fulfillment" in low or "fba" in low:
            fba += -val
        else:
            outras += -val
    cpv = insumos = cobertos = 0.0
    sem_custo = []
    for p in prods:
        c = cad.get(p["sku"])
        if c is None:
            sem_custo.append(p["sku"])
            continue
        u = p["unidades"]
        cpv += c * u
        insumos += (extras["preparo_un"] + frete_map.get(p["sku"], extras["frete_un"])) * u
        cobertos += p["total"]
    fixos = extras.get("custo_fixo_mensal", 0.0)
    r = dre.dre_consolidado(faturamento=faturamento, impostos=impostos,
                            comissao_amazon=comissao, fba=fba, outras_taxas_amazon=outras,
                            cpv=cpv, insumos_expedicao=insumos, custos_fixos=fixos)
    avisos = list(aliq.get("avisos") or [])
    if not fe:
        avisos.append("sem settlements no cache: comissões/FBA = 0 — imposto, CPV e margem são estimativa")
    if faturamento and cobertos < faturamento:
        avisos.append(f"só {round(100 * cobertos / faturamento, 1)}% do faturamento tem custo "
                      "cadastrado — CPV e insumos subestimados")
    out = {"mes": key,
           "aliquota": {"regime": aliq.get("regime"), "valor": round(taxa, 4),
                        "faixa": aliq.get("faixa"), "rbt12": aliq.get("rbt12"),
                        "fonte": aliq.get("fonte"), "breakdown": aliq.get("breakdown")},
           "dre": r, "sem_custo": sem_custo[:20], "avisos": avisos}
    rot_imp = f"(-) impostos ({aliq.get('regime') or '?'} {round(taxa * 100, 2)}%)"
    print(f"DRE estimada — {label(key)}")
    print(f"  {'faturamento bruto':<44} {brl(faturamento):>14}")
    print(f"  {rot_imp:<44} {brl(-impostos):>14}")
    print(f"  {'(-) comissões Amazon':<44} {brl(-comissao):>14}")
    print(f"  {'(-) tarifas FBA':<44} {brl(-fba):>14}")
    print(f"  {'(-) outras taxas Amazon':<44} {brl(-outras):>14}")
    print(f"  {'(-) CPV (aquisição dos produtos vendidos)':<44} {brl(-r['cpv']):>14}")
    print(f"  {'(-) insumos de expedição (preparo + frete)':<44} {brl(-r['insumos_expedicao']):>14}")
    print(f"  {'(=) margem de contribuição':<44} {brl(r['margem_contribuicao']):>14}"
          f"  ({r['margem_contribuicao_pct']}%)")
    print(f"  {'(-) custos fixos mensais':<44} {brl(-r['custos_fixos']):>14}")
    print(f"  {'(=) resultado operacional':<44} {brl(r['resultado_operacional']):>14}"
          f"  ({r['resultado_pct']}%)")
    if r.get("break_even_faturamento") is not None:
        print(f"  break-even de faturamento: {brl(r['break_even_faturamento'])}")
    else:
        print("  break-even: não calculável (margem de contribuição <= 0)")
    print(f"  fonte do imposto: {aliq.get('fonte')}")
    for w in avisos:
        print(f"  AVISO: {w}")
    print(f"  {dre.TAX_DISCLAIMER}")
    return out


def v_cenario(a):
    """Cenário de preço (SSK scenario-verdict / unit-cost-scenario): sobra por
    unidade a um preço, piso de equilíbrio, FOEP/buy-box e veredito."""
    sku, asin, nome = _resolve_produto(a.produto)
    if not asin:
        raise SystemExit(f"não achei ASIN para {a.produto!r} — passe o ASIN")
    idx = index()
    key = norm_month("ultimo", idx) if idx else None
    aliq = _aliquota_do_mes(key, idx)
    taxa = aliq.get("aliquota_ajustada", aliq.get("aliquota", 0.0)) if aliq.get("ok") else 0.0
    if getattr(a, "imposto", None) is not None:
        taxa = _parse_pct(a.imposto, "--imposto")
    cad = inv.load_cadastro()
    custo = a.custo if getattr(a, "custo", None) is not None else (cad.get(sku) if sku else None)
    if custo is None:
        raise SystemExit("sem custo para este SKU: cadastre em cache/cadastro_custo.csv ou passe --custo")
    extras = _custos_extras()
    frete_map = fretes_por_sku()
    prep = extras["preparo_un"]
    fr = frete_map.get(sku, extras["frete_un"])
    custo_total = round(custo + prep + fr, 2)
    try:
        sid = spapi.seller_id()
        listing = spapi.listing_item(sid, sku) if sku else None
    except spapi.SpApiError:
        sid, listing = None, None
    preco = None
    if a.preco:
        try:
            preco = float(str(a.preco).replace(",", "."))
        except ValueError:
            raise SystemExit(f"preço inválido: {a.preco!r}")
    if preco is None and listing:
        preco = listing.get("our_price")
    if not preco or preco <= 0:
        raise SystemExit("preço não informado e listagem sem preço atual — passe: cenario SKU 79.90")
    preco = float(preco)
    try:
        fees = spapi.fees_estimate(asin, preco, is_fba=not a.fbm)
    except spapi.SpApiError as exc:
        raise SystemExit(f"SP-API: {exc}")
    impostos = round(preco * taxa, 2)
    sobra = round(preco - fees["total"] - custo_total - impostos, 2)
    margem = round(100 * sobra / preco, 1)
    com_rate = fees["comissao"] / preco if preco else 0.0
    den = 1 - com_rate - taxa
    piso = round((custo_total + fees["outras"]) / den, 2) if den > 0 else None
    foep = None
    if sku:
        try:
            foep = spapi.foep_batch([sku]).get(sku)
        except spapi.SpApiError:
            foep = None
    meta = _preco_config().get("margem_pct")
    meta = float(meta) if meta is not None else None
    if sobra < 0:
        veredito = f"Não vale com este custo: prejuízo de {brl(abs(sobra))} por unidade."
    elif sobra == 0:
        veredito = "Não vale com este custo: não sobra nada por unidade."
    elif meta is not None and margem < meta:
        veredito = (f"Dá lucro, mas abaixo da sua meta: sobra {brl(sobra)} por unidade "
                    f"(margem {margem}%, meta {meta}%).")
    else:
        veredito = f"Os números fecham: sobra {brl(sobra)} por unidade (margem {margem}%)."
    bb = None
    if foep:
        bb = {"foep": foep.get("foep"), "destaque_seller": foep.get("destaque_seller"),
              "destaque_preco": foep.get("destaque_preco"),
              "destaque_nosso": bool(sid and foep.get("destaque_seller") == sid),
              "status": foep.get("result_status")}
        if foep.get("foep") is not None:
            bb["acima_do_foep"] = preco > float(foep["foep"])
    out = {"sku": sku, "asin": asin, "nome": nome, "preco": preco,
           "canal": "FBM" if a.fbm else "FBA",
           "custo_aquisicao": custo, "preparo": prep, "frete": fr,
           "custo_total": custo_total, "fees": fees,
           "imposto_pct": round(taxa * 100, 2), "impostos": impostos,
           "sobra": sobra, "margem_pct": margem, "piso_equilibrio": piso,
           "foep": bb, "veredito": veredito,
           "preco_atual": listing.get("our_price") if listing else None,
           "avisos": list(aliq.get("avisos") or [])}
    print(f"Cenário — {sku or asin} ({asin}){(' ' + nome[:50]) if nome else ''}")
    print(f"  preço a testar: {brl(preco)} [{out['canal']}]"
          f" | preço atual da listagem: {brl(out['preco_atual']) if out['preco_atual'] is not None else '—'}")
    print(f"  custo: aquisição {brl(custo)} + preparo {brl(prep)} + frete {brl(fr)} = {brl(custo_total)}")
    print(f"  taxas (Product Fees): comissão {brl(fees['comissao'])} ({round(com_rate*100,1)}%)"
          f" + FBA {brl(fees['outras'])} = {brl(fees['total'])}")
    print(f"  imposto ({round(taxa*100,2)}% — {aliq.get('regime')}): {brl(impostos)}")
    print(f"  → sobra {brl(sobra)} por unidade (margem {margem}%)")
    if piso is not None:
        print(f"  piso de equilíbrio (sobra zero): {brl(piso)}")
    if bb:
        dest = "NOSSA" if bb["destaque_nosso"] else (bb.get("destaque_seller") or "—")
        print(f"  buy box: destaque {dest}"
              + (f" a {brl(bb['destaque_preco'])}" if bb.get("destaque_preco") else "")
              + f" | FOEP: {brl(bb['foep']) if bb.get('foep') is not None else '—'}"
              f" ({bb.get('status')})")
        if bb.get("acima_do_foep"):
            print(f"  AVISO: preço acima do FOEP ({brl(bb['foep'])}) — tende a não ficar em destaque")
    print(f"  veredito: {veredito}")
    for w in out["avisos"]:
        print(f"  AVISO: {w}")
    return out


def v_coletar(a):
    if bool(a.start) != bool(a.end):
        raise SystemExit("--start e --end vão juntos (ou nenhum: janela padrão = 1º do mês até hoje)")
    py = str(ROOT / ".venv/bin/python")
    cmd = [py, "inventario.py", "--mensal"]
    if a.start:
        cmd += ["--start", a.start, "--end", a.end]
    if a.timeout_min:
        cmd += ["--timeout-min", str(a.timeout_min)]
    print("Rodando (rede, leitura):", " ".join(cmd), flush=True)
    t0 = time.time()
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    cauda = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()
    print("\n".join(cauda[-12:]))
    out = {"comando": cmd, "rc": r.returncode, "segundos": round(time.time() - t0),
           "saida": cauda[-3:]}
    if r.returncode == 0:
        d = subprocess.run([py, "dashboard.py", "--out", "analytics.html"], cwd=ROOT,
                           capture_output=True, text=True)
        print(f"dashboard.py rc={d.returncode} → analytics.html")
        out["dashboard_rc"] = d.returncode
        linhas = [l for l in cauda if l.strip()]
        for l in linhas:
            pass
    return out


def v_dashboard(a):
    py = str(ROOT / ".venv/bin/python")
    r = subprocess.run([py, "dashboard.py", "--out", "analytics.html"], cwd=ROOT,
                       capture_output=True, text=True)
    print(r.stdout.strip() or r.stderr.strip())
    print(f"arquivo: {ROOT / 'analytics.html'}")
    return {"rc": r.returncode, "arquivo": str(ROOT / "analytics.html")}


# ---------------------------------------------------------------- verbos SP-API (novos)

ESTADO_PATH = ROOT / "cache/preco_estado.json"
AUDIT_PATH = LOG_DIR / "preco_auditoria.jsonl"


def _resolve_produto(busca: str) -> tuple[str | None, str | None, str | None]:
    """(sku, asin, nome) a partir de SKU ou ASIN; olha o último cache de listagens."""
    q = busca.strip()
    idx = index()
    if idx:
        last = load_month(list(idx)[-1], idx)
        for l in listings_of(last["payload"]):
            if l["sku"].upper() == q.upper() or l["asin"].upper() == q.upper():
                return l["sku"], l["asin"], l["nome"] or None
    if re.fullmatch(r"[A-Z0-9]{10}", q.upper()):
        return None, q.upper(), None
    return None, None, None


def _parse_pct(text, nome: str) -> float:
    try:
        v = float(str(text).replace("%", "").replace(",", ".")) / 100.0
    except ValueError:
        raise SystemExit(f"{nome} inválido: {text!r} (use número, ex.: 12 para 12%)")
    if v < 0 or v >= 1:
        raise SystemExit(f"{nome} fora de 0–99%: {text!r}")
    return v


def _preco_config() -> dict:
    p = ROOT / "cache/precificacao_config.json"
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _impostos_config() -> dict:
    """Config de imposto da loja: cache/impostos_config.json
    {"regime": "simples"|"presumido", "rbt12": null|R$, "imposto_pct": null|%,
     "icms_st": false, "monofasico": false}.
    """
    p = ROOT / "cache" / "impostos_config.json"
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _mes_anterior(key: str, n: int) -> str:
    y, m = int(key[:4]), int(key[5:7])
    total = y * 12 + (m - 1) - n
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def _rbt12_do_mes(key: str, idx: dict) -> tuple:
    """RBT12 de `key` = soma das vendas dos 12 meses ANTERIORES (caches disponíveis).
    Devolve (valor, nº de meses com cache)."""
    total, meses = 0.0, 0
    for i in range(1, 13):
        k2 = _mes_anterior(key, i)
        if k2 in idx:
            total += load_month(k2, idx)["summary"]["total"]
            meses += 1
    return round(total, 2), meses


def _aliquota_do_mes(key: str | None, idx: dict) -> dict:
    """Alíquota efetiva de imposto do mês (impostos_config.json; senão Simples +
    RBT12 calculado dos caches). Devolve dict com 'ok', 'aliquota'/'aliquota_ajustada',
    'breakdown', 'fonte' e 'avisos'."""
    cfg = _impostos_config()
    if cfg.get("imposto_pct") is not None:
        pct = float(cfg["imposto_pct"]) / 100.0
        return {"ok": True, "regime": "manual", "aliquota": pct, "aliquota_ajustada": pct,
                "breakdown": {}, "fonte": "cache/impostos_config.json (imposto_pct)",
                "avisos": ["alíquota fixa definida em impostos_config.json (imposto_pct)"]}
    avisos: list[str] = []
    if cfg.get("rbt12") is not None:
        rbt12, meses = float(cfg["rbt12"]), 12
        fonte_rbt = "rbt12 de cache/impostos_config.json"
    elif key:
        rbt12, meses = _rbt12_do_mes(key, idx)
        fonte_rbt = f"RBT12 dos caches ({meses}/12 meses)"
        if meses < 12:
            avisos.append(f"RBT12 aproximado: {meses} de 12 meses de cache antes de {key} "
                          "— informe rbt12 em cache/impostos_config.json para precisão")
    else:
        rbt12, meses, fonte_rbt = 0.0, 0, "sem cache"
    regime = (cfg.get("regime") or "simples").lower()
    res = dre.aliquota_efetiva(regime, rbt12,
                               icms_st=bool(cfg.get("icms_st")),
                               monofasico=bool(cfg.get("monofasico")),
                               adicional_irpj=bool(cfg.get("adicional_irpj")))
    res["rbt12"] = rbt12
    res["meses_cache_rbt12"] = meses
    res["fonte"] = fonte_rbt + (" · " + ("cache/impostos_config.json" if cfg else
                                         "padrão (Simples Anexo I)"))
    res["avisos"] = list(res.get("avisos") or []) + avisos
    return res


def v_repasses(a):
    """Repasses (financialEventGroups) + composição por tipo (--detalhe). Somente leitura."""
    desde = a.desde or (date.today() - timedelta(days=90)).isoformat()
    since_iso = desde + "T00:00:00Z" if re.fullmatch(r"\d{4}-\d{2}-\d{2}", desde) else desde
    try:
        grupos = spapi.financial_event_groups(since_iso)
    except spapi.SpApiError as exc:
        raise SystemExit(f"SP-API: {exc}")
    grupos.sort(key=lambda g: (g.get("data_repasse") or ""), reverse=True)
    if a.limite:
        grupos = grupos[:a.limite]
    transferidos = [g for g in grupos if g.get("status_repasse") == "Succeeded"]
    abertos = [g for g in grupos if g.get("status") == "Open"]
    out = {
        "desde": since_iso,
        "grupos": grupos,
        "resumo": {"n_grupos": len(grupos), "n_transferidos": len(transferidos),
                   "transferido": round(sum(g["total"] for g in transferidos), 2),
                   "n_abertos": len(abertos),
                   "em_processamento": round(sum(g["total"] for g in abertos), 2)},
        "detalhe": None,
    }
    print(f"Repasses Amazon — grupos desde {desde[:10]} ({len(grupos)} grupo(s))")
    print(f"  {'data do repasse':<17} {'repasse':<10} {'grupo':<9} {'valor':>14}")
    for g in grupos:
        data = (g.get("data_repasse") or "—")[:16].replace("T", " ")
        print(f"  {data:<17} {(g.get('status_repasse') or '—'):<10} "
              f"{(g.get('status') or '—'):<9} {brl(g['total']):>14}")
    print(f"  transferido: {brl(out['resumo']['transferido'])} em "
          f"{out['resumo']['n_transferidos']} repasse(s)")
    if abertos:
        print(f"  em processamento (Open): {brl(out['resumo']['em_processamento'])} em "
              f"{out['resumo']['n_abertos']} grupo(s)")
    if a.detalhe:
        alvo = transferidos[:max(1, a.grupos)]
        merged: dict = {"ShipmentEventList": [], "RefundEventList": []}
        por_grupo = []
        for g in alvo:
            try:
                fe = spapi.financial_events_by_group(g["id"])
            except spapi.SpApiError as exc:
                print(f"  AVISO: grupo {g['id'][:12]}…: {exc}")
                continue
            for k, v in fe.items():
                if isinstance(v, list):
                    merged.setdefault(k, []).extend(v)
            agg_g = spapi.aggregate_financial_events(fe)
            por_grupo.append({"grupo": g["id"], "data_repasse": g.get("data_repasse"),
                              "total_grupo": g["total"], "liquido_eventos": agg_g["liquido"]})
        agg = spapi.aggregate_financial_events(merged)
        out["detalhe"] = {"grupos": por_grupo, **agg}
        rot = {"Principal": "Venda do produto", "ShippingCharge": "Frete cobrado",
               "GiftWrap": "Embalagem", "Tax": "Imposto da venda",
               "Commission": "Comissão Amazon", "FBAPerUnitFulfillmentFee": "Tarifa FBA",
               "AmazonForAllFee": "Taxa Amazon For All", "ShippingChargeback": "Devolução de frete",
               "TechnologyFee": "Taxa de tecnologia"}
        print(f"  detalhe — composição dos {len(alvo)} repasse(s) mais recente(s):")
        for k, v in agg["receitas"].items():
            print(f"    + {rot.get(k, k):<34} {brl(v):>13}")
        for k, v in agg["taxas"].items():
            print(f"    - {rot.get(k, k):<34} {brl(v):>13}")
        for k, v in agg["reembolsos_cobranca"].items():
            print(f"    ~ {rot.get(k, k):<34} {brl(v):>13}")
        for k, v in agg["reembolsos_taxa"].items():
            print(f"    ~ {rot.get(k, k) + ' (reemb.)':<34} {brl(v):>13}")
        print(f"    = líquido dos eventos: {brl(agg['liquido'])}")
    return out


def v_simular(a):
    """Simula taxas (Product Fees) para um preço + lucro com o custo cadastrado."""
    try:
        preco_num = float(str(a.preco).replace(",", "."))
    except ValueError:
        raise SystemExit(f"preço inválido: {a.preco!r}")
    if preco_num <= 0:
        raise SystemExit("preço deve ser maior que zero")
    sku, asin, nome = _resolve_produto(a.produto)
    if not asin:
        raise SystemExit(f"não achei ASIN para {a.produto!r} — passe o ASIN")
    try:
        fees = spapi.fees_estimate(asin, preco_num, is_fba=not a.fbm)
    except spapi.SpApiError as exc:
        raise SystemExit(f"SP-API: {exc}")
    custo = a.custo if a.custo is not None else (inv.load_cadastro().get(sku) if sku else None)
    canal = "FBM" if a.fbm else "FBA"
    lucro = margem = None
    if custo:
        lucro = round(preco_num - fees["total"] - float(custo), 2)
        margem = round(100 * lucro / preco_num, 1) if preco_num else None
    imposto_val = taxa = None
    if getattr(a, "imposto", None) is not None:
        taxa = _parse_pct(a.imposto, "--imposto")
    else:
        idx_ = index()
        al_ = _aliquota_do_mes(norm_month("ultimo", idx_) if idx_ else None, idx_) if idx_ else None
        if al_ and al_.get("ok"):
            taxa = al_.get("aliquota_ajustada", al_.get("aliquota"))
    if taxa is not None:
        imposto_val = round(preco_num * taxa, 2)
    lucro_apos = (round(lucro - imposto_val, 2)
                  if (lucro is not None and imposto_val is not None) else None)
    out = {"sku": sku, "asin": asin, "nome": nome, "preco": preco_num, "canal": canal,
           "taxas": fees, "custo": custo, "lucro_bruto_antes_imposto": lucro,
           "margem_pct": margem,
           "imposto_pct": round(taxa * 100, 2) if taxa is not None else None,
           "imposto_valor": imposto_val, "lucro_apos_imposto": lucro_apos,
           "margem_apos_imposto_pct": round(100 * lucro_apos / preco_num, 1)
           if lucro_apos is not None else None,
           "avisos": ["taxas são estimativa da Amazon (Product Fees) — não é cobrança garantida"]}
    if not custo:
        out["avisos"].append("custo não cadastrado para o SKU — lucro não calculado "
                             "(use --custo ou cache/cadastro_custo.csv)")
    print(f"Simulação — {sku or asin} ({asin}) a {brl(preco_num)} [{canal}]")
    print(f"  taxas Amazon (estimativa): {brl(fees['total'])}")
    for d in fees["detalhes"]:
        print(f"      {d['tipo']:<22} {brl(d['valor']):>12}")
    if custo:
        print(f"  custo: {brl(custo)}")
        print(f"  → sobra antes de imposto e frete de compra: {brl(lucro)} ({margem}% do preço)")
        if out.get("imposto_valor") is not None:
            print(f"  imposto ({out['imposto_pct']}%): {brl(out['imposto_valor'])}")
            print(f"  → sobra após imposto: {brl(out['lucro_apos_imposto'])} "
                  f"({out['margem_apos_imposto_pct']}% do preço)")
    else:
        print("  custo: não cadastrado → lucro não calculado")
    for w in out["avisos"]:
        print(f"  AVISO: {w}")
    return out


def v_preco_minimo(a):
    """Preço mínimo viável (motor do SSK): custos fixos ÷ (1 − imposto − comissão − margem)."""
    sku, asin, nome = _resolve_produto(a.produto)
    cfg = _preco_config()
    custo = a.custo if a.custo is not None else (inv.load_cadastro().get(sku) if sku else None)
    if not custo:
        raise SystemExit("sem custo: passe --custo R$ ou cadastre o SKU em cache/cadastro_custo.csv")
    imposto_avisos: list[str] = []
    if a.imposto is not None:
        imposto = _parse_pct(a.imposto, "--imposto")
        imposto_fonte = "--imposto"
    elif cfg.get("imposto_pct") is not None:
        imposto = _parse_pct(cfg["imposto_pct"], "imposto_pct (config)")
        imposto_fonte = "precificacao_config.json"
    else:
        idx_ = index()
        al_ = _aliquota_do_mes(norm_month("ultimo", idx_) if idx_ else None, idx_)
        if not al_.get("ok"):
            raise SystemExit('falta o imposto: passe --imposto 12 (12%) ou crie '
                             'cache/impostos_config.json ({"regime": "simples"|"presumido"})')
        imposto = al_.get("aliquota_ajustada", al_.get("aliquota"))
        imposto_fonte = al_.get("fonte") or "impostos_config.json"
        imposto_avisos.extend(al_.get("avisos") or [])
    if a.margem is not None:
        margem = _parse_pct(a.margem, "--margem")
    elif cfg.get("margem_pct") is not None:
        margem = _parse_pct(cfg["margem_pct"], "margem_pct (config)")
    else:
        raise SystemExit('falta a margem: passe --margem 5 (5%) ou crie '
                         'cache/precificacao_config.json com {"margem_pct": 5}')
    frete_extra = float(a.frete or 0) + float(a.preparo or 0) + float(a.outros or 0)
    is_fba = not a.fbm

    listing = None
    if sku or not asin:
        try:
            sid = spapi.seller_id()
            if sku:
                listing = spapi.listing_item(sid, sku)
        except spapi.SpApiError:
            listing = None
    if not asin and listing:
        asin = listing.get("asin")
    ref = a.preco_ref if a.preco_ref is not None else (listing.get("our_price") if listing else None)

    comissao_rate = _parse_pct(a.comissao, "--comissao") if a.comissao is not None else None
    fba_fee = a.fba_fee
    fees_ref = None
    if (comissao_rate is None or (fba_fee is None and is_fba)) and asin and ref:
        try:
            fees_ref = spapi.fees_estimate(asin, ref, is_fba=is_fba)
        except spapi.SpApiError as exc:
            raise SystemExit(f"SP-API (fees): {exc}")
        if comissao_rate is None:
            comissao_rate = fees_ref["comissao"] / ref if ref else 0.0
        if fba_fee is None:
            fba_fee = fees_ref["outras"]
    if fba_fee is None:
        fba_fee = 0.0
    if comissao_rate is None:
        raise SystemExit("sem como derivar a comissão: passe --comissao 15 (15%) ou --preco-ref")

    iteracoes: list = []
    res = None
    try:
        for _ in range(3):
            res = preco.calculate_map(custo, shipping_cost=frete_extra, fba_fee=fba_fee,
                                      tax_rate=imposto, amazon_fee_rate=comissao_rate,
                                      target_net_margin=margem)
            iteracoes.append(res["min_price"])
            if fees_ref is None or (a.comissao is not None and a.fba_fee is not None):
                break
            try:
                nova = spapi.fees_estimate(asin, res["min_price"], is_fba=is_fba)
            except spapi.SpApiError:
                break
            nova_rate = nova["comissao"] / res["min_price"] if res["min_price"] else comissao_rate
            novo_fba = nova["outras"]
            mudou = abs(nova_rate - comissao_rate) > 0.001 or abs(novo_fba - fba_fee) > 0.01
            if a.comissao is None:
                comissao_rate = nova_rate
            if a.fba_fee is None:
                fba_fee = novo_fba
            if not mudou:
                break
    except ValueError as exc:
        raise SystemExit(f"preço mínimo impossível: {exc}")

    avisos = [f"estimativa: comissão/FBA vêm do Product Fees (não garantidos); imposto "
              f"{round(imposto * 100, 2)}% ({imposto_fonte}) e margem escolhidos"]
    avisos.extend(imposto_avisos)
    if listing and listing.get("min_allowed") is not None and res["min_price"] < listing["min_allowed"]:
        avisos.append(f"preço mínimo {brl(res['min_price'])} fica ABAIXO do mínimo configurado na "
                      f"Amazon ({brl(listing['min_allowed'])})")
    if listing and listing.get("max_allowed") is not None and res["min_price"] > listing["max_allowed"]:
        avisos.append(f"preço mínimo {brl(res['min_price'])} fica ACIMA do máximo configurado na "
                      f"Amazon ({brl(listing['max_allowed'])})")
    out = {"sku": sku, "asin": asin, "nome": nome, "canal": "FBM" if a.fbm else "FBA",
           "custo": custo, "frete_extras": frete_extra,
           "imposto_pct": round(imposto * 100, 2), "margem_pct": round(margem * 100, 2),
           "comissao_pct": round(comissao_rate * 100, 2), "fba_fee": round(fba_fee, 2),
           "preco_minimo": res["min_price"], "dre": res, "iteracoes": iteracoes,
           "amazon_min": listing.get("min_allowed") if listing else None,
           "amazon_max": listing.get("max_allowed") if listing else None,
           "preco_atual": listing.get("our_price") if listing else None,
           "avisos": avisos}
    print(f"Preço mínimo — {sku or asin} ({asin}) [{out['canal']}]")
    print(f"  custo de aquisição: {brl(custo)} | frete/preparo/outros: {brl(frete_extra)}")
    print(f"  comissão: {out['comissao_pct']}% ({brl(res['amazon_fee'])}) | tarifa FBA: {brl(fba_fee)}")
    print(f"  imposto: {out['imposto_pct']}% | margem de segurança: {out['margem_pct']}%")
    print(f"  → PREÇO MÍNIMO: {brl(res['min_price'])}  "
          f"(lucro no mínimo: {brl(res['net_profit'])}, {res['effective_margin']}% de margem)")
    if listing:
        mn = brl(listing['min_allowed']) if listing.get('min_allowed') is not None else '—'
        mx = brl(listing['max_allowed']) if listing.get('max_allowed') is not None else '—'
        pr = brl(listing['our_price']) if listing.get('our_price') is not None else '—'
        print(f"  Amazon: mínimo configurado {mn} | máximo {mx} | preço atual {pr}")
    for w in avisos:
        print(f"  AVISO: {w}")
    return out


def v_radar(a):
    """Ofertas, buy-box e FOEP (destaque) de um ASIN/SKU. Somente leitura."""
    sku, asin, nome = _resolve_produto(a.produto)
    if not asin:
        raise SystemExit(f"não achei ASIN para {a.produto!r} — passe o ASIN")
    try:
        sid = spapi.seller_id()
        listing = spapi.listing_item(sid, sku) if sku else None
        ofertas = spapi.item_offers(asin)
        foep = spapi.foep_batch([sku]).get(sku) if sku else None
    except spapi.SpApiError as exc:
        raise SystemExit(f"SP-API: {exc}")
    em_destaque = bool(foep and foep.get("destaque_seller") and foep.get("destaque_seller") == sid)
    out = {"sku": sku, "asin": asin, "nome": nome, "listagem": listing,
           "ofertas": ofertas, "foep": foep, "em_destaque": em_destaque}
    print(f"Radar — {sku or asin} ({asin}){(' ' + nome[:60]) if nome else ''}")
    if listing:
        print(f"  nosso preço: {brl(listing['our_price']) if listing.get('our_price') is not None else '—'}"
              f" | mínimo Amazon: {brl(listing['min_allowed']) if listing.get('min_allowed') is not None else '—'}"
              f" | máximo: {brl(listing['max_allowed']) if listing.get('max_allowed') is not None else '—'}"
              f" | {'BUYABLE' if listing.get('buyable') else 'não BUYABLE'}")
    if foep:
        print(f"  oferta em destaque: {('NOSSA' if em_destaque else (foep.get('destaque_seller') or '—'))}"
              f" {('(' + (foep.get('destaque_fulfillment') or '?') + ')') if foep.get('destaque_fulfillment') else ''}"
              f" {'a ' + brl(foep['destaque_preco']) if foep.get('destaque_preco') else ''}")
        print(f"  FOEP (alvo para virar destaque): "
              f"{brl(foep['foep']) if foep.get('foep') is not None else '—'}"
              f" | status FOEP: {foep.get('result_status')}")
    print(f"  ofertas novas: {ofertas.get('total_ofertas')} | menor: "
          f"{brl(ofertas['menor']) if ofertas.get('menor') is not None else '—'}"
          f" | buy-box: {brl(ofertas['buybox']) if ofertas.get('buybox') is not None else '—'}")
    if ofertas.get("ofertas"):
        print("  ofertas: " + " · ".join(
            f"{brl(o['preco'])}{' (FBA)' if o['fba'] else ' (FBM)'}{' [buy-box]' if o['buybox'] else ''}"
            for o in ofertas["ofertas"][:10]))
    return out


# ---------------------------------------------------------------- envios e custo

ENVIOS_PATH = ROOT / "cache" / "envios_fba.json"


def v_envios(a):
    """Envios FBA (Fulfillment Inbound v0): lista envios SKU/quantidade.
    Usa o cache local; `--atualizar` busca da SP-API (leitura) e regrava o cache.
    """
    if a.atualizar or not ENVIOS_PATH.is_file():
        try:
            envios = spapi.inbound_shipments(days_back=a.dias)
        except spapi.SpApiError as exc:
            raise SystemExit(f"SP-API: {exc}")
        ENVIOS_PATH.parent.mkdir(parents=True, exist_ok=True)
        ENVIOS_PATH.write_text(json.dumps({"fonte": "Fulfillment Inbound v0 getShipments",
                                           "envios": envios}, ensure_ascii=False, indent=1),
                               encoding="utf-8")
        fonte = "SP-API"
    else:
        envios = json.loads(ENVIOS_PATH.read_text(encoding="utf-8")).get("envios") or []
        fonte = "cache"
    mostrar = envios if a.todos else [e for e in envios if e.get("status") == "CLOSED"]
    out = {"fonte": fonte, "total": len(envios),
           "closed": sum(1 for e in envios if e.get("status") == "CLOSED"),
           "envios": mostrar}
    print(f"Envios FBA — {out['closed']} CLOSED de {out['total']} registros ({fonte})"
          + ("" if a.todos else "; --todos mostra os cancelados"))
    for e in mostrar:
        it = "; ".join(f"{i['sku']} {i['enviado']}→{i['recebido']}" for i in e["itens"])
        print(f"  {e['shipmentId']} | {e['nome']} | {e['status']} | {it}")
    return out


def v_custo(a):
    """Custo total por SKU = custo de aquisição (cadastro) + taxas do marketplace
    (Product Fees no preço da listagem: comissão + FBA/outras) → sobra e margem.
    """
    idx = index()
    if not idx:
        raise SystemExit("nenhum cache em cache/ — rode `coletar`")
    key = list(idx)[-1]
    last = load_month(key, idx)
    listings = listings_of(last["payload"])
    cad = inv.load_cadastro()
    alvo = {s.upper() for s in a.sku} if a.sku else None
    dim_path = ROOT / "cache" / "dimensoes_sku.json"
    dims: dict = {}
    if dim_path.is_file():
        try:
            dims = json.loads(dim_path.read_text(encoding="utf-8")).get("dims") or {}
        except ValueError:
            dims = {}
    extras = _custos_extras()
    prep_un = extras["preparo_un"] if getattr(a, "preparo", None) is None else float(a.preparo)
    frete_cfg = extras["frete_un"] if getattr(a, "frete", None) is None else float(a.frete)
    frete_map = fretes_por_sku()
    linhas = []
    for l in listings:
        sku = l["sku"]
        if alvo and sku.upper() not in alvo:
            continue
        if str(l.get("status") or "").lower() != "active":
            continue
        preco = float(l.get("preco") or 0.0)
        custo = cad.get(sku)
        fr_u = frete_map.get(sku, frete_cfg)
        linha = {"sku": sku, "asin": l.get("asin"), "nome": (l.get("nome") or "")[:60],
                 "preco": preco, "custo_aquisicao": custo,
                 "preparo": prep_un, "frete": fr_u}
        if custo is not None and l.get("asin"):
            try:
                f = spapi.fees_estimate(l["asin"], preco, is_fba=True)
                linha.update({"comissao": f["comissao"], "fba": f["outras"],
                              "taxas_marketplace": f["total"],
                              "custo_total": round(custo + prep_un + fr_u + f["total"], 2),
                              "sobra": round(preco - custo - prep_un - fr_u - f["total"], 2),
                              "margem_pct": round(100 * (preco - custo - prep_un - fr_u
                                                         - f["total"]) / preco, 1)
                              if preco else None})
            except spapi.SpApiError as exc:
                linha["erro_taxas"] = str(exc)
        if l.get("asin"):
            d = dims.get(sku) or dims.get(l["asin"])
            if not d:
                try:
                    d = spapi.catalog_dimensions(l["asin"])
                    dims[l["asin"]] = d
                except spapi.SpApiError as exc:
                    linha["erro_dims"] = str(exc)
                    d = None
            if d:
                p = d.get("package") or d.get("item") or {}
                vol = d.get("volume_m3", p.get("volume_m3"))
                armz_mes = d.get("armazenagem_mes", p.get("armazenagem_mes"))
                if armz_mes is not None:
                    linha["volume_m3"] = vol
                    linha["armazenagem_mes"] = armz_mes
        linhas.append(linha)
    if dims:
        try:
            dim_path.write_text(json.dumps(
                {"fonte": "catalog/2022-04-01 dimensions + tabela BR 200612770", "dims": dims},
                ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass
    out = {"mes_referencia_preco": key, "linhas": linhas}
    print(f"Custo total por SKU — aquisição + preparo + frete + taxas do marketplace "
          f"(preço da listagem de {key})")
    print(f"  {'SKU':<16} {'preço':>9} {'aquisição':>10} {'prep':>6} {'frete':>6} {'comissão':>9} "
          f"{'FBA':>7} {'armaz/mês':>9} {'custo total':>11} {'sobra':>9} {'margem':>7}")
    for x in linhas:
        if x.get("custo_aquisicao") is None:
            print(f"  {x['sku']:<16} {brl(x['preco']):>9}  sem custo cadastrado")
            continue
        if "erro_taxas" in x:
            print(f"  {x['sku']:<16} ERRO taxas: {x['erro_taxas']}")
            continue
        if x.get("custo_total") is None:
            print(f"  {x['sku']:<16} {brl(x['preco']):>9}  sem ASIN para Product Fees")
            continue
        armz = brl(x["armazenagem_mes"]) if x.get("armazenagem_mes") is not None else "-"
        print(f"  {x['sku']:<16} {brl(x['preco']):>9} {brl(x['custo_aquisicao']):>10} "
              f"{brl(x['preparo']):>6} {brl(x['frete']):>6} {brl(x['comissao']):>9} "
              f"{brl(x['fba']):>7} {armz:>9} {brl(x['custo_total']):>11} "
              f"{brl(x['sobra']):>9} {x['margem_pct']}%")
    print("\nOBS: armazenagem/mês = volume da embalagem (catálogo) × R$ 75/m³ (<0,01 m³) ou "
          "R$ 37,50/m³ (≥0,01 m³) — tabela BR 200612770; >365 dias: +R$ 525/m³. "
          "Parcelamento (Flexible Customer Financing fee) e outras taxas por pedido só "
          "aparecem no settlement real (`taxas` / `lucro`).")
    return out


# ---------------------------------------------------------------- rotina de preço

def _load_estado_preco() -> dict:
    if ESTADO_PATH.is_file():
        try:
            return json.loads(ESTADO_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _save_estado_preco(estado: dict) -> None:
    ESTADO_PATH.parent.mkdir(parents=True, exist_ok=True)
    ESTADO_PATH.write_text(json.dumps(estado, ensure_ascii=False, indent=1), encoding="utf-8")


def _auditar_preco(linha: dict) -> None:
    AUDIT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with AUDIT_PATH.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(linha, ensure_ascii=False, default=str) + "\n")


def v_precificar(a):
    """Rotina de preço (regra do dono, decisões 29/12):
    em destaque → sobe R$ 1,00 por ciclo; fora do destaque → alvo é o FOEP;
    respeita mínimo e máximo da Amazon; ignora SKU sem mínimo e sem BUYABLE.
    DRY-RUN por padrão; `--aplicar` envia PATCH de preço.
    """
    try:
        sid = spapi.seller_id()
    except spapi.SpApiError as exc:
        raise SystemExit(f"SP-API: {exc}")

    universo: dict = {}
    idx = index()
    if idx:
        last = load_month(list(idx)[-1], idx)
        for l in listings_of(last["payload"]):
            if l["sku"]:
                universo[l["sku"]] = {"asin": l["asin"], "nome": l["nome"]}
    try:
        for s in spapi.fba_inventory_summaries():
            if s["sku"]:
                universo.setdefault(s["sku"], {"asin": s["asin"], "nome": s["nome"]})
    except spapi.SpApiError as exc:
        print(f"AVISO: sem FBA inventory ({exc}) — usando só o cache de listagens")
    if a.sku:
        universo = {s: universo.get(s, {"asin": None, "nome": None}) for s in dict.fromkeys(a.sku)}
    if not universo:
        raise SystemExit("nenhum SKU para avaliar (cache de listagens vazio e --sku não informado)")

    avaliados: list[dict] = []
    ignorados: list[dict] = []
    for sku, meta in sorted(universo.items()):
        try:
            lst = spapi.listing_item(sid, sku)
        except spapi.SpApiError as exc:
            ignorados.append({"sku": sku, "asin": meta.get("asin"),
                              "motivo": f"erro ao ler listagem: {exc}"})
            continue
        if lst.get("min_allowed") is None:
            ignorados.append({"sku": sku, "asin": lst.get("asin") or meta.get("asin"),
                              "motivo": "SKU sem preço mínimo configurado na Amazon"})
            continue
        if not lst.get("buyable"):
            ignorados.append({"sku": sku, "asin": lst.get("asin") or meta.get("asin"),
                              "motivo": "oferta não comprável (BUYABLE ausente — sem estoque?)"})
            continue
        avaliados.append({**lst, "nome": meta.get("nome") or lst.get("item_name")})

    foep_res: dict = {}
    if avaliados:
        try:
            foep_res = spapi.foep_batch([c["sku"] for c in avaliados])
        except spapi.SpApiError as exc:
            print(f"AVISO: FOEP falhou ({exc}) — sem decisão para os {len(avaliados)} SKUs")

    estado = _load_estado_preco()
    agora = datetime.now().astimezone()
    plano: list[dict] = []
    observado = False

    for c in avaliados:
        sku = c["sku"]
        fr = foep_res.get(sku) or {}
        em_destaque = bool(fr.get("destaque_seller")) and fr.get("destaque_seller") == sid
        est_sku = dict(estado.get(sku) or {})
        ultimo_destaque = est_sku.get("ultimo_preco_destaque")
        if em_destaque and c.get("our_price") is not None:
            # Memória: é neste preço que a oferta estava em destaque. Se o destaque
            # sumir sem FOEP-alvo (suprimido por preço alto), a decisão volta para cá.
            est_sku["ultimo_preco_destaque"] = c["our_price"]
            est_sku["ultimo_destaque_em"] = agora.isoformat()
            estado[sku] = est_sku
            observado = True
            ultimo_destaque = c["our_price"]
        d = preco.decidir(nosso_preco=c.get("our_price"), minimo=c.get("min_allowed"),
                          maximo=c.get("max_allowed"), em_destaque=em_destaque,
                          result_status=fr.get("result_status"), foep=fr.get("foep"),
                          buyable=c.get("buyable"), passo=a.passo,
                          ultimo_destaque=ultimo_destaque)
        acao, alvo, motivo = d["acao"], d["preco_alvo"], d["motivo"]

        if a.janela_min and acao in ("aumentar", "baixar") and not a.forcar:
            ult = estado.get(sku) or {}
            if ult.get("ultima_acao"):
                try:
                    dt = datetime.fromisoformat(ult["ultima_acao"])
                    if (agora - dt).total_seconds() < a.janela_min * 60:
                        acao = "manter"
                        motivo = (f"janela de {a.janela_min} min não vencida "
                                  f"(última ação {dt.strftime('%d/%m %H:%M')})")
                except ValueError:
                    pass

        item = {"sku": sku, "asin": c.get("asin"),
                "nome": (c.get("nome") or c.get("item_name") or "")[:70],
                "acao": acao, "preco_atual": c.get("our_price"), "preco_alvo": alvo,
                "motivo": motivo, "em_destaque": em_destaque,
                "result_status": fr.get("result_status"), "foep": fr.get("foep"),
                "minimo": c.get("min_allowed"), "maximo": c.get("max_allowed"),
                "destaque_preco": fr.get("destaque_preco"),
                "ultimo_preco_destaque": ultimo_destaque}

        if a.aplicar and acao in ("aumentar", "baixar") and alvo is not None:
            try:
                res = spapi.patch_price(sid, sku, c.get("product_type"), alvo,
                                        minimum=c.get("min_allowed"), maximum=c.get("max_allowed"))
                conferido = None
                for _ in range(3):
                    time.sleep(2)
                    conferido = spapi.listing_item(sid, sku).get("our_price")
                    if conferido is not None and abs(conferido - alvo) <= 0.005:
                        break
                ok = conferido is not None and abs(conferido - alvo) <= 0.005
                item.update({"enviado": res, "conferido": conferido, "confirmado": ok})
                novo = dict(estado.get(sku) or {})
                novo.update({"ultima_acao": agora.isoformat(), "acao": acao,
                             "preco_anterior": c.get("our_price"), "preco_novo": alvo,
                             "resultado": res.get("status"), "confirmado": ok})
                estado[sku] = novo
                _auditar_preco({"quando": agora.isoformat(), "modo": "aplicar", **item})
            except spapi.SpApiError as exc:
                item["erro"] = str(exc)
                _auditar_preco({"quando": agora.isoformat(), "modo": "aplicar", "sku": sku,
                                "acao": acao, "preco_atual": c.get("our_price"),
                                "preco_alvo": alvo, "erro": str(exc)})
        plano.append(item)

    if a.aplicar or observado:
        _save_estado_preco(estado)

    acoes = [p for p in plano if p["acao"] in ("aumentar", "baixar")]
    mantidos = [p for p in plano if p["acao"] == "manter"]
    out = {"modo": "aplicar" if a.aplicar else "dry-run", "quando": agora.isoformat(),
           "janela_min": a.janela_min, "passo": a.passo,
           "resumo": {"avaliados": len(plano), "acoes": len(acoes), "mantidos": len(mantidos),
                      "ignorados": len(ignorados),
                      "em_destaque": sum(1 for p in plano if p["em_destaque"])},
           "acoes": acoes, "mantidos": mantidos, "ignorados": ignorados, "plano": plano}

    titulo = "APLICAR (envia PATCH à Amazon)" if a.aplicar else "DRY-RUN (nada enviado à Amazon)"
    print(f"Precificação — rotina — modo {titulo} — {agora.strftime('%d/%m/%Y %H:%M')}")
    print(f"  avaliados: {len(plano)} | ações: {len(acoes)} | mantidos: {len(mantidos)} | "
          f"ignorados: {len(ignorados)}")
    if plano:
        print(f"  {'SKU':<16} {'atual':>9} {'alvo':>9} {'ação':<8} {'destaque':<8} "
              f"{'FOEP':>8} {'mín':>8} {'máx':>8}  motivo")
        for p in plano:
            alvo_txt = brl(p["preco_alvo"]) if p["preco_alvo"] is not None else "—"
            foep_txt = brl(p["foep"]) if p["foep"] is not None else "—"
            max_txt = brl(p["maximo"]) if p["maximo"] is not None else "—"
            print(f"  {p['sku']:<16} {brl(p['preco_atual']):>9} {alvo_txt:>9} {p['acao']:<8} "
                  f"{('sim' if p['em_destaque'] else 'não'):<8} {foep_txt:>8} "
                  f"{brl(p['minimo']):>8} {max_txt:>8}  {p['motivo']}")
    if ignorados:
        from collections import Counter
        for motivo, n in Counter(i["motivo"] for i in ignorados).items():
            print(f"  ignorados: {n} SKU(s) — {motivo}")
    for p in acoes:
        if p.get("enviado"):
            print(f"  enviado {p['sku']} → R$ {p['preco_alvo']:.2f}: status "
                  f"{p['enviado'].get('status')} "
                  f"(confirmação: {'ok' if p.get('confirmado') else 'NÃO confirmada'})")
        elif p.get("erro"):
            print(f"  ERRO {p['sku']}: {p['erro']}")
    return out


# ---------------------------------------------------------------- CLI

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="hermes_agent.py",
                                description="Agente Amazon — interface única (leitura; escrita só em precificar --aplicar)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help_txt):
        sp = sub.add_parser(name, help=help_txt)
        sp.set_defaults(fn=fn)
        sp.add_argument("--json", action="store_true", help="saída JSON")
        return sp

    add("status", v_status, "estado dos dados (cobertura, último mês, timer)")
    sp = add("meses", v_meses, "série mensal")
    sp.add_argument("--n", type=int, default=12)
    sp = add("mes", v_mes, "resumo de um mês")
    sp.add_argument("mes", nargs="?", default=None)
    sp = add("skus", v_skus, "ranking de SKUs/ASINs do mês")
    sp.add_argument("--mes", default=None)
    sp.add_argument("--top", type=int, default=10)
    sp = add("produto", v_produto, "detalhe de um SKU ou ASIN")
    sp.add_argument("busca")
    sp = add("estoque", v_estoque, "estoque FBA (AFN) + listagens")
    sp.add_argument("--mes", default=None)
    sp.add_argument("--top", type=int, default=20)
    sp = add("taxas", v_taxas, "taxas Amazon por tipo (settlements)")
    sp.add_argument("--mes", default=None)
    sp = add("lucro", v_lucro, "margem bruta estimada (custo cadastrado)")
    sp.add_argument("--mes", default=None)
    sp = add("repasses", v_repasses, "repasses Amazon (financialEventGroups) + composição")
    sp.add_argument("--desde", default=None, help="AAAA-MM-DD (default: 90 dias atrás)")
    sp.add_argument("--limite", type=int, default=None)
    sp.add_argument("--detalhe", action="store_true")
    sp.add_argument("--grupos", type=int, default=3)
    sp = add("simular", v_simular, "simula taxas (Product Fees) e lucro para um preço")
    sp.add_argument("produto")
    sp.add_argument("preco")
    sp.add_argument("--fbm", action="store_true")
    sp.add_argument("--custo", type=float, default=None)
    sp.add_argument("--imposto", type=float, default=None,
                    help="alíquota em %% (default: impostos_config / RBT12 dos caches)")
    sp = add("dre", v_dre, "DRE do mês (portada do SSK): impostos, taxas, CPV, MC, fixos, break-even")
    sp.add_argument("--mes", default=None, help="AAAA-MM (default: último cache)")
    sp = add("cenario", v_cenario, "cenário de preço: sobra, piso, FOEP/buy-box e veredito")
    sp.add_argument("produto")
    sp.add_argument("preco", nargs="?", default=None)
    sp.add_argument("--fbm", action="store_true")
    sp.add_argument("--custo", type=float, default=None)
    sp.add_argument("--imposto", type=float, default=None,
                    help="alíquota em %% (sobrescreve impostos_config)")
    sp = add("preco-minimo", v_preco_minimo, "preço mínimo viável (motor do SSK)")
    sp.add_argument("produto")
    sp.add_argument("--custo", type=float, default=None)
    sp.add_argument("--imposto", default=None, help="por cento (ex.: 12)")
    sp.add_argument("--margem", default=None, help="por cento (ex.: 5)")
    sp.add_argument("--frete", type=float, default=0.0)
    sp.add_argument("--preparo", type=float, default=0.0)
    sp.add_argument("--outros", type=float, default=0.0)
    sp.add_argument("--comissao", default=None, help="%% (ex.: 15); sem isso, deriva do Product Fees")
    sp.add_argument("--fba-fee", "--fba", dest="fba_fee", type=float, default=None,
                    help="tarifa FBA em R$; sem isso, consulta Product Fees")
    sp.add_argument("--fbm", action="store_true")
    sp.add_argument("--preco-ref", type=float, default=None,
                    help="preço de referência para consultar taxas (default: preço atual da listagem)")
    sp = add("radar", v_radar, "ofertas, buy-box e FOEP (destaque) do ASIN")
    sp.add_argument("produto")
    sp = add("precificar", v_precificar, "rotina de preço (dry-run por padrão; --aplicar envia)")
    sp.add_argument("--aplicar", action="store_true", help="envia PATCH de preço à Amazon")
    sp.add_argument("--forcar", action="store_true", help="ignora a janela de 20 min")
    sp.add_argument("--sku", action="append", default=None, help="restringe a SKUs (repetível)")
    sp.add_argument("--janela-min", type=int, default=20)
    sp.add_argument("--passo", type=float, default=1.0)
    sp = add("envios", v_envios, "envios FBA (Fulfillment Inbound v0): SKUs/quantidades")
    sp.add_argument("--atualizar", action="store_true", help="busca da SP-API e regrava o cache")
    sp.add_argument("--dias", type=int, default=400)
    sp.add_argument("--todos", action="store_true", help="inclui CANCELLED/rascunhos")
    sp = add("custo", v_custo, "custo total por SKU: aquisição + taxas do marketplace")
    sp.add_argument("--sku", action="append", default=None)
    sp.add_argument("--preparo", type=float, default=None,
                    help="custo de preparo por unidade (default: cache/custo_config.json)")
    sp.add_argument("--frete", type=float, default=None,
                    help="frete por unidade até a Amazon (default: cache/custo_config.json)")
    sp = add("coletar", v_coletar, "baixa o mês da Amazon (rede, leitura) e regenera o dashboard")
    sp.add_argument("--start", default=None)
    sp.add_argument("--end", default=None)
    sp.add_argument("--timeout-min", type=int, default=30)
    add("dashboard", v_dashboard, "regenera analytics.html")
    return p


def main():
    args = build_parser().parse_args()
    if getattr(args, "json", False):
        # em --json a saída padrão é SÓ o JSON (o texto humano é descartado)
        with contextlib.redirect_stdout(io.StringIO()):
            out = args.fn(args)
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    else:
        out = args.fn(args)
    # verbos que chamam subprocesso (coletar/dashboard) propagam o rc real
    if isinstance(out, dict) and isinstance(out.get("rc"), int) and out["rc"] != 0:
        return out["rc"]
    return 0


if __name__ == "__main__":
    sys.exit(main())
