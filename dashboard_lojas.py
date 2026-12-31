#!/usr/bin/env python3
"""dashboard_lojas.py — analytics das DUAS lojas Amazon (LLOD + YOMI) num HTML único.

Lê os caches de cada projeto (`cache/cache_*_*.json`) e o `cache/cadastro_custo.csv`
de cada loja, e gera um HTML estático (Chart.js via CDN) com:

- cards consolidados (faturamento, pedidos, unidades, ticket, lucro bruto estimado)
  e um card por loja;
- evolução mensal por loja (faturamento agrupado; pedidos agrupado);
- tabela mês a mês com as duas lojas e o total;
- top SKUs, taxas Amazon por tipo e estoque corrente — lado a lado por loja.

Nada é buscado na rede: só caches locais. Meses sem cache aparecem como "—"
(não é zero — é dado que não existe no cache).

Uso:
  .venv/bin/python dashboard_lojas.py [--out analytics_lojas.html]
        [--loja NOME=PASTA ...]
  (default: LLOD=esta pasta; YOMI=../amazon-inventory-yomi se existir)
"""
from __future__ import annotations

import argparse
import glob
import html as H
import json
from collections import defaultdict
from datetime import date
from pathlib import Path

from dashboard import (cache_month, consolidate, fee_breakdown, inventory_summary,
                       month_label, _brl, _esc)

ROOT = Path(__file__).resolve().parent
CORES = ["#38bdf8", "#f59e0b", "#34d399", "#a78bfa", "#f472b6"]


def lojas_padrao():
    """As duas lojas são pastas irmãs: amazon-inventory (LLOD) e amazon-inventory-yomi (YOMI).
    Independe de qual cópia do repo roda o script."""
    base = ROOT.parent
    padr = [("LLOD", base / "amazon-inventory"), ("YOMI", base / "amazon-inventory-yomi")]
    out = [(n, d) for n, d in padr if (d / "cache").is_dir()]
    return out or [(ROOT.name.replace("amazon-inventory", "").strip("-").upper() or "LOJA", ROOT)]


def _load_cadastro(pasta: Path) -> dict:
    p = pasta / "cache" / "cadastro_custo.csv"
    out = {}
    if p.is_file():
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or ";" not in line:
                continue
            sku, _, custo = line.partition(";")
            try:
                out[sku.strip()] = float(custo.strip().replace(",", "."))
            except ValueError:
                pass
    return out


def build_store(nome: str, pasta: Path):
    caches = sorted(glob.glob(str(pasta / "cache" / "cache_*_*.json")))
    months, data = consolidate(caches)
    if not data:
        return None
    keys = sorted(months)
    by_month = {k: {"total": round(months[k]["total"], 2),
                    "pedidos": months[k]["pedidos"],
                    "unidades": months[k]["unidades"]} for k in keys}
    total = sum(m["total"] for m in data)
    pedidos = sum(m["pedidos"] for m in data)
    unidades = sum(m["unidades"] for m in data)
    fees = fee_breakdown([s for m in data for s in m["settlements"]])

    # top SKUs por faturamento (agrega os meses)
    sku_agg = defaultdict(lambda: {"sku": "", "titulo": "", "unidades": 0, "pedidos": 0, "total": 0.0})
    for m in data:
        for p in m["products"]:
            key = (p[0] or p[1] or "").strip()
            a = sku_agg[key]
            a["sku"] = a["sku"] or p[0]
            a["titulo"] = a["titulo"] or p[2]
            a["unidades"] += int(p[3])
            a["pedidos"] += int(p[4])
            a["total"] += p[5]
    top10 = sorted(sku_agg.values(), key=lambda v: -v["total"])[:10]

    # custo/lucro: só nos meses que têm settlement (senão mistura periodos)
    cad = _load_cadastro(pasta)
    lucro = None
    meses_liq = []
    for k in keys:
        m = months[k]
        fe_m = fee_breakdown(m["settlements"]) if m["settlements"] else {}
        if not fe_m:
            continue
        custo_m = cob_m = 0.0
        for p in m["products"]:
            c = cad.get((p[0] or "").strip())
            if c is not None:
                custo_m += c * p[3]
                cob_m += p[5]
        lucro_m = m["total"] + sum(fe_m.values()) - custo_m
        meses_liq.append({"mes": k, "lucro": round(lucro_m, 2),
                          "cob_pct": round(100 * cob_m / m["total"], 1) if m["total"] else 0.0,
                          "custo": round(custo_m, 2)})
    if meses_liq:
        lucro = round(sum(x["lucro"] for x in meses_liq), 2)
    fat_lucro = sum(months[x["mes"]]["total"] for x in meses_liq)
    cob_lucro = (round(sum(months[x["mes"]]["total"] * x["cob_pct"] / 100 for x in meses_liq)
                       / fat_lucro * 100, 1) if fat_lucro else 0.0)

    estoque_top = []
    for k in reversed(keys):
        if months[k]["inv_rows"]:
            estoque_top = inventory_summary(months[k]["inv_rows"], months[k]["inv_header"])[:15]
            break

    return {
        "nome": nome, "pasta": str(pasta), "chaves": keys, "meses": by_month,
        "total": round(total, 2), "pedidos": pedidos, "unidades": unidades,
        "fees": fees, "top10": top10,
        "estoque_top": estoque_top,
        "lucro": lucro, "meses_liq": len(meses_liq),
        "cob_custo_pct": cob_lucro,
        "primeiro": keys[0], "ultimo": keys[-1],
    }


def render(stores: list[dict]) -> str:
    nomes = [s["nome"] for s in stores]
    todas_chaves = sorted({k for s in stores for k in s["chaves"]})
    labels = [month_label(k) for k in todas_chaves]

    series = {}
    for s in stores:
        series[s["nome"]] = {
            "total": [s["meses"].get(k, {}).get("total") for k in todas_chaves],
            "pedidos": [s["meses"].get(k, {}).get("pedidos") for k in todas_chaves],
        }
    total_by_month = []
    for i, k in enumerate(todas_chaves):
        vals = [series[n]["total"][i] for n in nomes if series[n]["total"][i] is not None]
        total_by_month.append(round(sum(vals), 2) if vals else None)

    fat_total = sum(s["total"] for s in stores)
    ped_total = sum(s["pedidos"] for s in stores)
    uni_total = sum(s["unidades"] for s in stores)
    lucros = [s["lucro"] for s in stores if s["lucro"] is not None]
    lucro_total = round(sum(lucros), 2) if lucros else None

    cards = [("Faturamento (total)", _brl(fat_total),
              f"{ped_total} pedidos · {uni_total} unidades"),
             ("Ticket médio", _brl(fat_total / ped_total if ped_total else 0), "por pedido")]
    if lucro_total is not None:
        cards.append(("Lucro bruto estimado", _brl(lucro_total),
                      "faturamento + taxas − custo (só SKUs com custo)"))
    cards.append(("Meses cobertos", str(len(todas_chaves)),
                  f"{month_label(todas_chaves[0])} → {month_label(todas_chaves[-1])}" if todas_chaves else "-"))

    def loja_card(s: dict) -> str:
        extra = f"lucro est. {_brl(s['lucro'])} · custo cobre {s['cob_custo_pct']}%" if s["lucro"] is not None \
            else "sem custo/taxas para lucro estimado"
        return (f"<div class='card loja'><h3>{_esc(s['nome'])}</h3>"
                f"<p class='num'>{_brl(s['total'])}</p>"
                f"<p class='sub'>{s['pedidos']} pedidos · {s['unidades']} un · "
                f"{len(s['chaves'])} meses</p><p class='sub'>{_esc(extra)}</p></div>")

    tr_meses = []
    for i, k in enumerate(todas_chaves):
        tds = [f"<td>{_esc(month_label(k))}</td>"]
        for n in nomes:
            m = stores[nomes.index(n)]["meses"].get(k)
            tds.append(f"<td class='num'>{_brl(m['total']) if m else '—'}</td>"
                       f"<td class='num'>{m['pedidos'] if m else '—'}</td>"
                       f"<td class='num'>{m['unidades'] if m else '—'}</td>")
        tds.append(f"<td class='num'>{_brl(total_by_month[i]) if total_by_month[i] is not None else '—'}</td>")
        tr_meses.append("<tr>" + "".join(tds) + "</tr>")
    cab_meses = ("<tr><th>Mês</th>" +
                 "".join(f"<th colspan='3' class='centro'>{_esc(n)}</th>" for n in nomes) +
                 "<th class='num'>Total R$</th></tr>")
    sub_cab = ("<tr><th></th>" + "".join("<th class='num'>R$</th><th class='num'>pedidos</th>"
                                         "<th class='num'>unid.</th>" for _ in nomes) + "<th></th></tr>")

    def top_table(s: dict) -> str:
        rows = "".join(f"<tr><td>{_esc(t['sku'])}</td><td>{_esc(t['titulo'][:42])}</td>"
                       f"<td class='num'>{t['unidades']}</td>"
                       f"<td class='num'>{_brl(t['total'])}</td></tr>" for t in s["top10"]) \
            or "<tr><td colspan=4>sem vendas no cache</td></tr>"
        return (f"<div class='panel'><h2>Top SKUs — {_esc(s['nome'])}</h2>"
                f"<table><tr><th>SKU</th><th>Produto</th><th class='num'>un.</th>"
                f"<th class='num'>Total</th></tr>{rows}</table></div>")

    def fee_panel(s: dict) -> str:
        if not s["fees"]:
            return f"<div class='panel'><h2>Taxas Amazon — {_esc(s['nome'])}</h2><p class='hint'>sem settlements no cache</p></div>"
        return (f"<div class='panel'><h2>Taxas Amazon — {_esc(s['nome'])}</h2>"
                f"<p class='hint'>soma do settlement por tipo (negativo = custo)</p>"
                f"<div class='chartbox'><canvas id='fees-{_esc(s['nome'])}'></canvas></div></div>")

    def estoque_panel(s: dict) -> str:
        if not s["estoque_top"]:
            return ""
        return (f"<div class='panel'><h2>Estoque corrente — {_esc(s['nome'])}</h2>"
                f"<p class='hint'>top SKUs por valor (listagens do último cache)</p>"
                f"<div class='chartbox'><canvas id='est-{_esc(s['nome'])}'></canvas></div></div>")

    js = {
        "labels": labels,
        "nomes": nomes,
        "series": series,
        "total": total_by_month,
        "cores": CORES[:len(nomes)],
        "stores": {s["nome"]: {"fees": s["fees"],
                               "estoque": [[e["sku"], e["valor"]] for e in s["estoque_top"]]} for s in stores},
    }
    js_s = json.dumps(js, ensure_ascii=False)

    cards_html = "".join(f"<div class='card'><h3>{_esc(t)}</h3><p class='num'>{v}</p>"
                         f"<p class='sub'>{_esc(sub)}</p></div>" for t, v, sub in cards)
    lojas_html = "".join(loja_card(s) for s in stores)

    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>Amazon — Analytics das lojas</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"></script>
<style>
  :root {{ --bg:#0f1420; --card:#161d2e; --fg:#e6ecf5; --mut:#8b96ab; --acc:#38bdf8; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:var(--bg); color:var(--fg);
         font:14px/1.5 system-ui,Segoe UI,Roboto,sans-serif; padding:24px; }}
  h1 {{ font-size:20px; margin:0 0 4px; }}
  .muted {{ color:var(--mut); font-size:12px; margin-bottom:16px; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(190px,1fr)); gap:12px; }}
  .card {{ background:var(--card); border:1px solid #22304b; border-radius:10px; padding:14px; }}
  .card.loja {{ border-color:#3a4d73; }}
  .card h3 {{ margin:0 0 6px; font-size:12px; color:var(--mut); font-weight:600;
             text-transform:uppercase; letter-spacing:.5px; }}
  .num {{ font-size:22px; font-weight:700; margin:0; }}
  .sub {{ margin:4px 0 0; font-size:11px; color:var(--mut); }}
  .panels {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(420px,1fr)); gap:12px; margin-top:16px; }}
  .panel {{ background:var(--card); border:1px solid #22304b; border-radius:10px; padding:14px; min-width:0; }}
  .panel h2 {{ margin:0 0 8px; font-size:14px; }}
  .panel p.hint {{ margin:0 0 8px; font-size:11px; color:var(--mut); }}
  .chartbox {{ position:relative; height:300px; }}
  canvas {{ max-height:100%; }}
  table {{ width:100%; border-collapse:collapse; font-size:12px; }}
  th,td {{ text-align:left; padding:5px 8px; border-bottom:1px solid #22304b; }}
  th {{ color:var(--mut); font-weight:600; }}
  td.num,th.num {{ text-align:right; tabular-nums; }}
  th.centro {{ text-align:center; }}
  .two-col {{ display:grid; grid-template-columns:1fr 1fr; gap:12px; margin-top:16px; }}
  @media (max-width:900px){{ .two-col {{ grid-template-columns:1fr; }} }}
</style>
</head>
<body>
<h1>Amazon — Analytics das lojas ({_esc(' + '.join(nomes))})</h1>
<p class="muted">Gerado em {date.today().isoformat()} · caches locais de cada projeto
 (meses sem cache aparecem como “—”, não é zero) · valores brutos de itens (sem taxas/frete)</p>

<div class="grid">{cards_html}</div>
<div class="grid" style="margin-top:12px">{lojas_html}</div>

<div class="panels">
  <div class="panel"><h2>Faturamento por mês — por loja</h2>
    <p class="hint">R$ de vendas (itens, líquido de desconto) · barra cinza = total das lojas</p>
    <div class="chartbox"><canvas id="c-fat"></canvas></div></div>
  <div class="panel"><h2>Pedidos por mês — por loja</h2>
    <p class="hint">nº de pedidos (itens não cancelados)</p>
    <div class="chartbox"><canvas id="c-ped"></canvas></div></div>
</div>

<div class="panel" style="margin-top:16px">
  <h2>Mês a mês — as duas lojas</h2>
  <table>{cab_meses}{sub_cab}{''.join(tr_meses)}</table>
</div>

<div class="two-col">{''.join(top_table(s) for s in stores)}</div>

<div class="panels">{''.join(fee_panel(s) for s in stores)}</div>
<div class="panels">{''.join(estoque_panel(s) for s in stores)}</div>

<script>
const D = {js_s};
const cores = D.cores;

new Chart(document.getElementById('c-fat'), {{
  data: {{ labels: D.labels, datasets: [
    ...D.nomes.map((n, i) => ({{ label: n, data: D.series[n].total, backgroundColor: cores[i] }})),
    {{ label: 'Total', data: D.total, type: 'line', borderColor: '#94a3b8', borderDash: [5,4],
       pointRadius: 0, fill: false, tension: .25 }}
  ] }},
  options: {{ responsive: true, maintainAspectRatio: false,
    scales: {{ y: {{ ticks: {{ callback: v => 'R$ ' + v.toLocaleString('pt-BR') }} }} }} }}
}});

new Chart(document.getElementById('c-ped'), {{
  data: {{ labels: D.labels, datasets: D.nomes.map((n, i) => (
    {{ label: n, data: D.series[n].pedidos, backgroundColor: cores[i] }})) }},
  options: {{ responsive: true, maintainAspectRatio: false, scales: {{ y: {{ beginAtZero: true }} }} }}
}});

for (const n of D.nomes) {{
  const fees = D.stores[n].fees || {{}};
  const el = document.getElementById('fees-' + n);
  if (el && Object.keys(fees).length) {{
    new Chart(el, {{
      type: 'bar',
      data: {{ labels: Object.keys(fees), datasets: [{{ label: n, data: Object.values(fees), backgroundColor: cores[D.nomes.indexOf(n)] }}] }},
      options: {{ indexAxis: 'y', responsive: true, maintainAspectRatio: false,
        plugins: {{ legend: {{ display: false }} }},
        scales: {{ x: {{ ticks: {{ callback: v => 'R$ ' + v.toLocaleString('pt-BR') }} }} }} }}
    }});
  }}
  const est = D.stores[n].estoque || [];
  const el2 = document.getElementById('est-' + n);
  if (el2 && est.length) {{
    new Chart(el2, {{
      type: 'bar',
      data: {{ labels: est.map(r => r[0]), datasets: [{{ label: 'Valor em estoque (R$)', data: est.map(r => r[1]), backgroundColor: cores[D.nomes.indexOf(n)] }}] }},
      options: {{ indexAxis: 'y', responsive: true, maintainAspectRatio: false,
        plugins: {{ legend: {{ display: false }} }},
        scales: {{ x: {{ ticks: {{ callback: v => 'R$ ' + v.toLocaleString('pt-BR') }} }} }} }}
    }});
  }}
}}
</script>
</body>
</html>"""


def main():
    ap = argparse.ArgumentParser(description="Analytics das duas lojas Amazon num HTML só")
    ap.add_argument("--out", default="analytics_lojas.html")
    ap.add_argument("--loja", action="append", default=None,
                    help="NOME=PASTA (repetível; default: LLOD=este repo, YOMI=../amazon-inventory-yomi)")
    args = ap.parse_args()
    pares = []
    if args.loja:
        for item in args.loja:
            nome, _, pasta = item.partition("=")
            pares.append((nome.strip().upper(), Path(pasta).expanduser().resolve()))
    else:
        pares = lojas_padrao()

    stores = []
    for nome, pasta in pares:
        s = build_store(nome, pasta)
        if s is None:
            print(f"AVISO: {nome}: sem caches em {pasta}/cache — ignorada")
            continue
        stores.append(s)
    if not stores:
        print("Nenhuma loja com cache encontrada.")
        return 1

    out = Path(args.out)
    out.write_text(render(stores), encoding="utf-8")
    print(out)
    for s in stores:
        print(f"  {s['nome']}: {s['primeiro']}→{s['ultimo']} ({len(s['chaves'])} meses) · "
              f"R$ {s['total']:,.2f} · {s['pedidos']} pedidos"
              + (f" · lucro est. R$ {s['lucro']:,.2f} (custo cobre {s['cob_custo_pct']}%)" if s['lucro'] is not None else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
