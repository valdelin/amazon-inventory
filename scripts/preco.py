#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""preco.py — regras puras de precificação (sem rede, testável offline).

1) Motor de preço mínimo = mesma fórmula do SSK (`calculateMAP` em
   src/lib/pricing/map-calculator.ts do repo ask):

       preço mínimo = custos fixos / (1 - (imposto% + comissão% + margem%))

   Custos fixos = custo de aquisição + frete/preparo/outros + tarifa FBA.
   Imposto, comissão e margem são percentuais sobre o preço de venda.
   Se a comissão percentual ficar abaixo de um piso fixo (`min_amazon_fee`),
   o piso entra no lugar da comissão e a fórmula vira
   (custos fixos + piso) / (1 - (imposto% + margem%)).

2) Decisão da rotina de preço (regra do dono da loja, 29/12/2026):
   - em destaque (featured offer nossa) → sobe R$ 1,00 por ciclo;
   - fora do destaque → alvo é o FOEP (preço em que a Amazon espera que a
     oferta vire destaque);
   - sempre respeitando mínimo e máximo configurados na Amazon;
   - SKU sem preço mínimo configurado na Amazon é IGNORADO;
   - SKU sem oferta comprável (BUYABLE) é IGNORADO;
   - se o FOEP ficar abaixo do mínimo → não mexe (impossível ficar em
     destaque respeitando o mínimo) e avisa.
"""
from __future__ import annotations

EPS = 0.005
PASSO_DEFAULT = 1.0

# Status de FOEP sem preço-alvo em que baixar o preço pode recuperar o destaque
# (oferta inelegível naquele preço / destaque suprimido / sem concorrente elegível).
# OFFER_NOT_FOUND (sem estoque) e ASIN_NOT_ELIGIBLE ficam de fora: preço não resolve.
_STATUS_COM_FALLBACK = {"OFFER_NOT_ELIGIBLE", "NO_COMPETING_OFFER", "NO_COMPETING_OFFERS"}


def round2(v: float) -> float:
    """Arredonda para centavos (half-up, como dinheiro)."""
    return round(float(v) + 1e-9, 2)


def calculate_map(product_cost: float, *, shipping_cost: float = 0.0, fba_fee: float = 0.0,
                  tax_rate: float = 0.0, amazon_fee_rate: float = 0.0,
                  target_net_margin: float = 0.0, min_amazon_fee: float = 0.0) -> dict:
    """Preço mínimo viável (porta fiel do calculateMAP do SSK)."""
    product_cost = float(product_cost)
    shipping_cost = float(shipping_cost)
    fba_fee = float(fba_fee)
    tax_rate = float(tax_rate)
    amazon_fee_rate = float(amazon_fee_rate)
    target_net_margin = float(target_net_margin)
    min_amazon_fee = float(min_amazon_fee)

    if product_cost <= 0:
        raise ValueError("O custo de aquisição do produto deve ser maior que zero.")
    if shipping_cost < 0 or fba_fee < 0:
        raise ValueError("Custos de frete ou FBA não podem ser negativos.")
    if tax_rate < 0 or amazon_fee_rate < 0 or target_net_margin < 0:
        raise ValueError("Alíquota fiscal, comissão e margem de lucro não podem ser negativas.")

    total_direct = product_cost + shipping_cost + fba_fee
    var_sum = tax_rate + amazon_fee_rate + target_net_margin
    if var_sum >= 1:
        raise ValueError(
            f"Inviabilidade matemática: imposto ({tax_rate*100:.1f}%) + comissão "
            f"({amazon_fee_rate*100:.1f}%) + margem ({target_net_margin*100:.1f}%) "
            f"= {var_sum*100:.1f}% da receita.")

    raw = total_direct / (1 - var_sum)
    fee = raw * amazon_fee_rate
    applied_min_fee = False
    if min_amazon_fee > 0 and fee < min_amazon_fee:
        applied_min_fee = True
        denom2 = 1 - (tax_rate + target_net_margin)
        if denom2 <= 0:
            raise ValueError("Inviabilidade matemática com tarifa fixa: imposto + margem >= 100%.")
        raw = (total_direct + min_amazon_fee) / denom2
        fee = min_amazon_fee

    min_price = round2(raw)
    gross_revenue = min_price
    amazon_fee = round2(min_amazon_fee if applied_min_fee else max(gross_revenue * amazon_fee_rate, min_amazon_fee))
    tax_amount = round2(gross_revenue * tax_rate)
    net_profit = round2(gross_revenue - product_cost - shipping_cost - fba_fee - amazon_fee - tax_amount)
    effective_margin = round2((net_profit / gross_revenue) * 100) if gross_revenue else 0.0

    return {
        "min_price": min_price,
        "gross_revenue": gross_revenue,
        "product_cost": round2(product_cost),
        "shipping_cost": round2(shipping_cost),
        "fba_fee": round2(fba_fee),
        "amazon_fee": amazon_fee,
        "tax_amount": tax_amount,
        "net_profit": net_profit,
        "effective_margin": effective_margin,
        "applied_min_fee": applied_min_fee,
        "variable_rate_sum": round(var_sum, 6),
    }


def decidir(*, nosso_preco: float | None, minimo: float | None, maximo: float | None,
            em_destaque: bool, result_status: str | None, foep: float | None,
            buyable: bool = True, passo: float = PASSO_DEFAULT,
            eps: float = EPS, ultimo_destaque: float | None = None) -> dict:
    """Decide a ação para UM SKU.

    Devolve {"acao": "aumentar"|"baixar"|"manter"|"ignorar",
             "preco_alvo": float|None, "motivo": str}.
    Ordem das regras: buyable → mínimo configurado → preço atual → destaque
    (sobe R$ 1) → FOEP (alvo) → recuperação sem FOEP: volta ao último preço em
    que a oferta foi vista em destaque (`ultimo_destaque`, quando o destaque foi
    suprimido por preço alto / sem concorrente) → respeita mínimo/máximo.
    """
    if not buyable:
        return {"acao": "ignorar", "preco_alvo": None,
                "motivo": "oferta não comprável (BUYABLE ausente — sem estoque?)"}
    if minimo is None:
        return {"acao": "ignorar", "preco_alvo": None,
                "motivo": "SKU sem preço mínimo configurado na Amazon"}
    if nosso_preco is None:
        return {"acao": "ignorar", "preco_alvo": None, "motivo": "SKU sem preço atual na listagem"}

    if em_destaque:
        if maximo is not None and nosso_preco >= maximo - eps:
            return {"acao": "manter", "preco_alvo": round2(nosso_preco),
                    "motivo": "em destaque, mas já no teto máximo configurado na Amazon"}
        alvo = round2(nosso_preco + passo)
        if maximo is not None and alvo > maximo:
            alvo = round2(maximo)
        return {"acao": "aumentar", "preco_alvo": alvo,
                "motivo": f"em destaque: sobe R$ {passo:.2f}; se continuar em destaque após "
                          f"o próximo ciclo, sobe de novo"}

    if result_status == "VALID_FOEP" and foep is not None:
        if foep < minimo - eps:
            return {"acao": "manter", "preco_alvo": round2(nosso_preco),
                    "motivo": f"FOEP R$ {foep:.2f} abaixo do mínimo R$ {minimo:.2f} — "
                              f"impossível ficar em destaque respeitando o mínimo"}
        alvo = round2(foep)
        if maximo is not None and alvo > maximo:
            alvo = round2(maximo)
        if abs(alvo - nosso_preco) <= eps:
            return {"acao": "manter", "preco_alvo": round2(nosso_preco),
                    "motivo": f"já no preço-alvo FOEP (R$ {foep:.2f})"}
        acao = "baixar" if alvo < nosso_preco else "aumentar"
        return {"acao": acao, "preco_alvo": alvo,
                "motivo": f"fora do destaque: alvo FOEP R$ {alvo:.2f}"}

    # Sem alvo de FOEP: ou o destaque foi suprimido (preço alto / sem concorrente
    # elegível), ou a oferta nem é elegível. Se já vimos a oferta em destaque a um
    # preço menor, volta para lá — é o único ponto de referência que temos.
    if result_status in _STATUS_COM_FALLBACK:
        if ultimo_destaque is not None and ultimo_destaque < nosso_preco - eps:
            alvo = round2(ultimo_destaque)
            if alvo < minimo - eps:
                alvo = round2(minimo)
            if maximo is not None and alvo > maximo:
                alvo = round2(maximo)
            if abs(alvo - nosso_preco) > eps:
                return {"acao": "baixar", "preco_alvo": alvo,
                        "motivo": f"destaque perdido sem FOEP ({result_status}) — volta ao último "
                                  f"preço em que a oferta estava em destaque (R$ {alvo:.2f})"}
        return {"acao": "ignorar", "preco_alvo": None,
                "motivo": f"sem elegibilidade a destaque ({result_status})"}
    if result_status == "VALID_FOEP" and foep is None:
        return {"acao": "ignorar", "preco_alvo": None,
                "motivo": "FOEP ausente para o SKU (VALID_FOEP sem preço)"}
    return {"acao": "ignorar", "preco_alvo": None,
            "motivo": f"sem elegibilidade a destaque ({result_status or 'sem resposta da FOEP'})"}
