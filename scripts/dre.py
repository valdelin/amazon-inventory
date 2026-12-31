#!/usr/bin/env python3
"""dre.py — motor tributário e DRE operacional (portado do SSK).

Portado de julianocarlos/ASK (`src/lib/pricing/simples-nacional.ts` e
`consolidated-dre.ts`) para aritmética simples de Python:

- `simples_anexo_i(rbt12)` — alíquota efetiva do Simples Nacional, Anexo I
  (comércio), LC 123/2006 com as tabelas da LC 155/2016 (vigentes desde 01/2018),
  com repartição por tributo (maior resto) e ajustes de ICMS-ST / PIS-COFINS
  monofásico;
- `lucro_presumido_comercio()` — estimativa federal do Lucro Presumido para
  comércio: IRPJ 1,20% + CSLL 1,08% + PIS 0,65% + COFINS 3,00% = 5,93% (sem ICMS);
- `aliquota_efetiva(regime, rbt12, ...)` — despacha por regime;
- `dre_consolidado(...)` — faturamento bruto → impostos → comissões/FBA →
  CPV → insumos de expedição → margem de contribuição → custos fixos →
  resultado operacional e break-even de faturamento.

ESTIMATIVA: confirme a alíquota com o contador. ICMS-ST, PIS/COFINS monofásico,
sublimite estadual, início de atividade e exportação alteram o valor devido.
"""
from __future__ import annotations

TAX_DISCLAIMER = (
    "Estimativa baseada nas tabelas do Simples Nacional (Anexo I, comércio) / "
    "Lucro Presumido. Confirme a alíquota com seu contador; casos de ICMS-ST, "
    "monofásico, sublimite estadual e início de atividade alteram o valor."
)

_PPM = 1_000_000          # 1.000.000 = 100%
_REP_SCALE = 10_000       # 10.000 = 100,00% (repartição)
_COMPONENTS = ("irpj", "csll", "cofins", "pis", "cpp", "icms")

# Repartição (% do DAS) em centésimos de ponto percentual (soma 10.000 = 100%).
_REP_FAIXAS_1_2 = {"irpj": 550, "csll": 350, "cofins": 1274, "pis": 276,
                   "cpp": 4150, "icms": 3400}
_REP_FAIXAS_3_5 = {"irpj": 550, "csll": 350, "cofins": 1274, "pis": 276,
                   "cpp": 4200, "icms": 3350}
_REP_FAIXA_6 = {"irpj": 1350, "csll": 1000, "cofins": 2827, "pis": 613,
                "cpp": 4210, "icms": 0}

# Anexo I da LC 123/2006 (redação LC 155/2016) — Comércio.
# limite: R$ (teto da faixa, inclusivo); nominal_ppm: ppm; deducao: R$.
SIMPLES_ANEXO_I = (
    {"faixa": 1, "limite": 180_000.0, "nominal_ppm": 40_000, "deducao": 0.0,
     "reparticao": _REP_FAIXAS_1_2, "icms_fora_das": False},
    {"faixa": 2, "limite": 360_000.0, "nominal_ppm": 73_000, "deducao": 5_940.0,
     "reparticao": _REP_FAIXAS_1_2, "icms_fora_das": False},
    {"faixa": 3, "limite": 720_000.0, "nominal_ppm": 95_000, "deducao": 13_860.0,
     "reparticao": _REP_FAIXAS_3_5, "icms_fora_das": False},
    {"faixa": 4, "limite": 1_800_000.0, "nominal_ppm": 107_000, "deducao": 22_500.0,
     "reparticao": _REP_FAIXAS_3_5, "icms_fora_das": False},
    {"faixa": 5, "limite": 3_600_000.0, "nominal_ppm": 143_000, "deducao": 87_300.0,
     "reparticao": _REP_FAIXAS_3_5, "icms_fora_das": False},
    {"faixa": 6, "limite": 4_800_000.0, "nominal_ppm": 190_000, "deducao": 378_000.0,
     "reparticao": _REP_FAIXA_6, "icms_fora_das": True},
)


def _div_round(num: int, den: int) -> int:
    """Divisão inteira half-up (operandos não negativos)."""
    return (num * 2 + den) // (den * 2)


def _allocate_breakdown(effective_ppm: int, reparticao: dict) -> dict:
    """Distribui a alíquota efetiva (ppm) entre tributos pelo método do maior resto."""
    shares, rems = {}, []
    allocated = 0
    for key in _COMPONENTS:
        raw = effective_ppm * reparticao[key]
        shares[key] = raw // _REP_SCALE
        allocated += shares[key]
        rems.append((raw % _REP_SCALE, key))
    leftover = effective_ppm - allocated
    for _rem, key in sorted(rems, reverse=True):
        if leftover <= 0:
            break
        shares[key] += 1
        leftover -= 1
    return shares


def simples_anexo_i(rbt12: float | None, *, icms_st: bool = False,
                    monofasico: bool = False) -> dict:
    """Alíquota efetiva do Simples Nacional — Anexo I (comércio).

    Fórmula: (RBT12 × alíquota nominal − parcela a deduzir) / RBT12.
    `icms_st` remove a parcela de ICMS (retido por substituição);
    `monofasico` remove PIS+COFINS (monofásico).
    """
    rbt12 = float(rbt12 or 0.0)
    avisos = []
    if rbt12 <= 0:
        faixa = SIMPLES_ANEXO_I[0]
        eff_ppm = faixa["nominal_ppm"]
        avisos.append(
            "Início de atividade: sem RBT12 aplicou-se a 1ª faixa (4%). Pela regra do "
            "Simples, nos primeiros meses o RBT12 é proporcionalizado (média da receita "
            "dos meses de atividade × 12); a alíquota pode mudar conforme o faturamento "
            "cresce.")
        rbt12_cents = 0
    else:
        encontrado = next((f for f in SIMPLES_ANEXO_I if rbt12 <= f["limite"]), None)
        if encontrado is None:
            return {"ok": False, "motivo": "acima_do_limite_simples",
                    "rbt12": rbt12,
                    "avisos": ["RBT12 acima de R$ 4.800.000,00 — fora do Simples Nacional."],
                    "disclaimer": TAX_DISCLAIMER}
        faixa = encontrado
        rbt12_cents = int(round(rbt12 * 100))
        deducao_cents = int(round(faixa["deducao"] * 100))
        num = rbt12_cents * faixa["nominal_ppm"] - deducao_cents * _PPM
        eff_ppm = _div_round(num, rbt12_cents) if rbt12_cents else 0

    shares = _allocate_breakdown(eff_ppm, faixa["reparticao"])
    adj_ppm = eff_ppm
    if faixa["icms_fora_das"]:
        avisos.append("6ª faixa: o ICMS é recolhido fora do DAS (regime normal da UF) "
                      "e não está incluído nesta alíquota.")
    if icms_st:
        if shares["icms"] > 0:
            adj_ppm -= shares["icms"]
            avisos.append("ICMS-ST: parcela de ICMS removida (imposto já retido por "
                          "substituição tributária).")
        else:
            avisos.append("ICMS-ST informado, mas não há parcela de ICMS no DAS nesta faixa.")
    if monofasico:
        adj_ppm -= shares["pis"] + shares["cofins"]
        avisos.append("PIS/COFINS monofásico: parcelas de PIS e COFINS removidas "
                      "(tributados na indústria/importador).")

    return {
        "ok": True,
        "regime": "simples",
        "rbt12": rbt12,
        "faixa": faixa["faixa"],
        "aliquota_nominal": faixa["nominal_ppm"] / _PPM,
        "deducao": faixa["deducao"],
        "aliquota": eff_ppm / _PPM,
        "aliquota_ajustada": adj_ppm / _PPM,
        "breakdown": {k: shares[k] / _PPM for k in _COMPONENTS},
        "icms_fora_das": faixa["icms_fora_das"],
        "avisos": avisos,
        "disclaimer": TAX_DISCLAIMER,
    }


def lucro_presumido_comercio(*, adicional_irpj: bool = False) -> dict:
    """Estimativa federal do Lucro Presumido (comércio): 5,93% no total, sem ICMS.

    IRPJ 15% × presunção 8% = 1,20%; CSLL 9% × 12% = 1,08%; PIS cumulativo 0,65%;
    COFINS cumulativo 3,00%.
    """
    irpj, csll, pis, cofins = 0.012, 0.0108, 0.0065, 0.03
    total = round(irpj + csll + pis + cofins, 6)
    avisos = [
        "ICMS não incluído: depende da UF, de substituição tributária e de créditos.",
        "Adicional de IRPJ (10% sobre o lucro presumido acima de R$ 20.000/mês) não "
        "incluído no total; equivale a 0,8% sobre a receita mensal que exceder R$ 250.000.",
    ]
    out = {
        "ok": True,
        "regime": "presumido",
        "aliquota": total,
        "aliquota_ajustada": total,
        "breakdown": {"irpj": irpj, "csll": csll, "pis": pis, "cofins": cofins},
        "avisos": avisos,
        "disclaimer": TAX_DISCLAIMER,
    }
    if adicional_irpj:
        out["adicional_irpj_marginal"] = 0.008
        avisos.append("Adicional de IRPJ sinalizado: some 0,8% sobre a parcela da "
                      "receita mensal acima de R$ 250.000.")
    return out


def aliquota_efetiva(regime: str, rbt12: float | None = None, *,
                     icms_st: bool = False, monofasico: bool = False,
                     adicional_irpj: bool = False) -> dict:
    """Alíquota por regime: 'simples' (Anexo I) ou 'presumido' (federal, comércio)."""
    r = (regime or "").strip().lower()
    if r in ("simples", "simples_nacional", "sn"):
        return simples_anexo_i(rbt12, icms_st=icms_st, monofasico=monofasico)
    if r in ("presumido", "lucro_presumido", "lp"):
        return lucro_presumido_comercio(adicional_irpj=adicional_irpj)
    return {"ok": False, "motivo": "regime_desconhecido",
            "avisos": [f"regime de imposto desconhecido: {regime!r} "
                       "(use 'simples' ou 'presumido')"],
            "disclaimer": TAX_DISCLAIMER}


def dre_consolidado(*, faturamento: float, impostos: float, comissao_amazon: float,
                    fba: float, outras_taxas_amazon: float = 0.0, cpv: float,
                    insumos_expedicao: float = 0.0, custos_fixos: float = 0.0) -> dict:
    """DRE operacional do mês (portada de consolidated-dre.ts, em R$).

    faturamento → (-) impostos → (-) comissões → (-) FBA → (-) outras taxas
    → (-) CPV → (-) insumos de expedição → (=) margem de contribuição
    → (-) custos fixos → (=) resultado operacional e break-even de faturamento.
    """
    for nome, val in (("faturamento", faturamento), ("impostos", impostos),
                      ("comissao_amazon", comissao_amazon), ("fba", fba),
                      ("outras_taxas_amazon", outras_taxas_amazon), ("cpv", cpv),
                      ("insumos_expedicao", insumos_expedicao),
                      ("custos_fixos", custos_fixos)):
        if val < 0:
            raise ValueError(f"{nome} não pode ser negativo")
    receita_liquida = round(faturamento - impostos, 2)
    mc = round(receita_liquida - comissao_amazon - fba - outras_taxas_amazon
               - cpv - insumos_expedicao, 2)
    mc_pct = round(mc / faturamento, 6) if faturamento else None
    resultado = round(mc - custos_fixos, 2)
    break_even = round(custos_fixos / mc_pct, 2) if mc_pct and mc_pct > 0 else None
    return {
        "faturamento_bruto": round(faturamento, 2),
        "impostos": round(impostos, 2),
        "receita_liquida": receita_liquida,
        "comissao_amazon": round(comissao_amazon, 2),
        "fba": round(fba, 2),
        "outras_taxas_amazon": round(outras_taxas_amazon, 2),
        "cpv": round(cpv, 2),
        "insumos_expedicao": round(insumos_expedicao, 2),
        "margem_contribuicao": mc,
        "margem_contribuicao_pct": round(mc_pct * 100, 2) if mc_pct is not None else None,
        "custos_fixos": round(custos_fixos, 2),
        "resultado_operacional": resultado,
        "resultado_pct": round(100 * resultado / faturamento, 2) if faturamento else None,
        "break_even_faturamento": break_even,
        "lucrativo": resultado >= 0,
    }
