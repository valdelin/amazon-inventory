# -*- coding: utf-8 -*-
"""Testes offline das regras de precificação e do parse (sem rede, sem credenciais).

Rodar: .venv/bin/python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import preco  # noqa: E402
import spapi  # noqa: E402


class TestCalculateMap(unittest.TestCase):
    """Porta do calculateMAP do SSK — números conferidos à mão."""

    def test_smoke_ssk_sem_margem(self):
        # (40+8) / (1 - 0.05 - 0.10 - 0) = 48/0.85 = 56.47
        r = preco.calculate_map(40, fba_fee=8, tax_rate=0.05, amazon_fee_rate=0.10,
                                target_net_margin=0)
        self.assertEqual(r["min_price"], 56.47)
        self.assertFalse(r["applied_min_fee"])
        self.assertEqual(r["amazon_fee"], 5.65)
        self.assertEqual(r["tax_amount"], 2.82)
        self.assertAlmostEqual(r["net_profit"], 0.0, places=2)

    def test_margem_5_por_cento(self):
        # 48 / (1 - 0.05 - 0.10 - 0.05) = 60.00
        r = preco.calculate_map(40, fba_fee=8, tax_rate=0.05, amazon_fee_rate=0.10,
                                target_net_margin=0.05)
        self.assertEqual(r["min_price"], 60.0)
        self.assertEqual(r["net_profit"], 3.0)
        self.assertEqual(r["effective_margin"], 5.0)

    def test_custo_com_frete_soma_fixo(self):
        # (30 + 4 + 6) / (1 - 0.06 - 0.15 - 0.05) = 40 / 0.74 = 54.05
        r = preco.calculate_map(30, shipping_cost=4, fba_fee=6, tax_rate=0.06,
                                amazon_fee_rate=0.15, target_net_margin=0.05)
        self.assertEqual(r["min_price"], 54.05)
        self.assertEqual(r["shipping_cost"], 4.0)

    def test_piso_de_comissao(self):
        # custo 2, comissão 10% de 2.35 = 0.235 < piso 1.00 → piso entra:
        # (2 + 1) / (1 - 0.05 - 0) = 3.157 → 3.16
        r = preco.calculate_map(2, tax_rate=0.05, amazon_fee_rate=0.10,
                                target_net_margin=0, min_amazon_fee=1.0)
        self.assertTrue(r["applied_min_fee"])
        self.assertEqual(r["min_price"], 3.16)
        self.assertEqual(r["amazon_fee"], 1.0)

    def test_rejeita_custo_zero(self):
        with self.assertRaises(ValueError):
            preco.calculate_map(0, tax_rate=0.1, amazon_fee_rate=0.1)

    def test_rejeita_soma_maior_que_100(self):
        with self.assertRaises(ValueError):
            preco.calculate_map(10, tax_rate=0.5, amazon_fee_rate=0.4, target_net_margin=0.2)


class TestDecidir(unittest.TestCase):
    """Regra do dono: em destaque sobe R$1; fora, alvo é o FOEP; minimo/maximo; ignorar sem mínimo."""

    base = dict(nosso_preco=75.0, minimo=56.80, maximo=100.0, em_destaque=False,
                result_status="VALID_FOEP", foep=63.14, buyable=True)

    def test_sem_buyable_ignora(self):
        d = preco.decidir(**{**self.base, "buyable": False})
        self.assertEqual(d["acao"], "ignorar")
        self.assertIn("BUYABLE", d["motivo"])

    def test_sem_minimo_ignora(self):
        d = preco.decidir(**{**self.base, "minimo": None})
        self.assertEqual(d["acao"], "ignorar")
        self.assertIn("mínimo", d["motivo"])

    def test_em_destaque_sobe_um_real(self):
        d = preco.decidir(**{**self.base, "em_destaque": True})
        self.assertEqual(d["acao"], "aumentar")
        self.assertEqual(d["preco_alvo"], 76.0)

    def test_em_destaque_nao_passa_do_teto(self):
        d = preco.decidir(**{**self.base, "em_destaque": True, "nosso_preco": 100.0})
        self.assertEqual(d["acao"], "manter")
        d = preco.decidir(**{**self.base, "em_destaque": True, "nosso_preco": 99.5})
        self.assertEqual(d["acao"], "aumentar")
        self.assertEqual(d["preco_alvo"], 100.0)

    def test_fora_do_destaque_usa_foep_como_alvo(self):
        d = preco.decidir(**self.base)
        self.assertEqual(d["acao"], "baixar")
        self.assertEqual(d["preco_alvo"], 63.14)

    def test_foep_acima_do_nosso_preco_sobe(self):
        d = preco.decidir(**{**self.base, "foep": 80.0})
        self.assertEqual(d["acao"], "aumentar")
        self.assertEqual(d["preco_alvo"], 80.0)

    def test_foep_abaixo_do_minimo_nao_mexe(self):
        d = preco.decidir(**{**self.base, "minimo": 62.0, "foep": 49.26, "nosso_preco": 74.0})
        self.assertEqual(d["acao"], "manter")
        self.assertIn("abaixo do mínimo", d["motivo"])

    def test_foep_acima_do_maximo_corta_no_maximo(self):
        d = preco.decidir(**{**self.base, "maximo": 70.0, "foep": 88.0})
        self.assertEqual(d["acao"], "baixar")
        self.assertEqual(d["preco_alvo"], 70.0)

    def test_ja_no_alvo_nao_mexe(self):
        d = preco.decidir(**{**self.base, "nosso_preco": 63.14})
        self.assertEqual(d["acao"], "manter")

    def test_sem_elegibilidade_ignora(self):
        d = preco.decidir(**{**self.base, "result_status": "OFFER_NOT_FOUND"})
        self.assertEqual(d["acao"], "ignorar")

    def test_em_destaque_mesmo_sem_foep_valido_sobe(self):
        # em destaque não depende da FOEP: a regra é subir 1 real
        d = preco.decidir(**{**self.base, "em_destaque": True, "result_status": None, "foep": None})
        self.assertEqual(d["acao"], "aumentar")
        self.assertEqual(d["preco_alvo"], 76.0)


class TestFallbackUltimoDestaque(unittest.TestCase):
    """Destaque perdido sem FOEP-alvo (suprimido por preço alto / sem concorrente):
    volta ao último preço em que a oferta foi vista em destaque."""

    base = dict(nosso_preco=90.0, minimo=62.0, maximo=None, em_destaque=False,
                result_status="OFFER_NOT_ELIGIBLE", foep=None, buyable=True,
                ultimo_destaque=84.0)

    def test_volta_ao_ultimo_preco_em_destaque(self):
        d = preco.decidir(**self.base)
        self.assertEqual(d["acao"], "baixar")
        self.assertEqual(d["preco_alvo"], 84.0)
        self.assertIn("último preço", d["motivo"])

    def test_sem_memoria_ignora(self):
        d = preco.decidir(**{**self.base, "ultimo_destaque": None})
        self.assertEqual(d["acao"], "ignorar")

    def test_memoria_igual_ao_preco_atual_ignora(self):
        d = preco.decidir(**{**self.base, "ultimo_destaque": 90.0})
        self.assertEqual(d["acao"], "ignorar")

    def test_nao_baixa_abaixo_do_minimo(self):
        d = preco.decidir(**{**self.base, "minimo": 85.0, "ultimo_destaque": 80.0})
        self.assertEqual(d["acao"], "baixar")
        self.assertEqual(d["preco_alvo"], 85.0)

    def test_respeita_maximo(self):
        d = preco.decidir(**{**self.base, "maximo": 80.0, "ultimo_destaque": 84.0})
        self.assertEqual(d["acao"], "baixar")
        self.assertEqual(d["preco_alvo"], 80.0)

    def test_offer_not_found_nao_usa_fallback(self):
        # sem estoque (OFFER_NOT_FOUND) preço não resolve — não mexe
        d = preco.decidir(**{**self.base, "result_status": "OFFER_NOT_FOUND"})
        self.assertEqual(d["acao"], "ignorar")

    def test_no_competing_offers_sem_destaque_usa_fallback(self):
        d = preco.decidir(**{**self.base, "result_status": "NO_COMPETING_OFFERS"})
        self.assertEqual(d["acao"], "baixar")
        self.assertEqual(d["preco_alvo"], 84.0)

    def test_valid_foep_tem_prioridade_sobre_fallback(self):
        d = preco.decidir(**{**self.base, "result_status": "VALID_FOEP", "foep": 70.0})
        self.assertEqual(d["acao"], "baixar")
        self.assertEqual(d["preco_alvo"], 70.0)


class TestAggregateFinancialEvents(unittest.TestCase):
    def test_soma_receitas_taxas_e_reembolsos(self):
        events = {
            "ShipmentEventList": [{
                "ShipmentItemList": [{
                    "ItemChargeList": [
                        {"ChargeType": "Principal", "ChargeAmount": {"CurrencyCode": "BRL", "CurrencyAmount": 100.0}},
                        {"ChargeType": "ShippingCharge", "ChargeAmount": {"CurrencyCode": "BRL", "CurrencyAmount": 10.0}},
                    ],
                    "ItemFeeList": [
                        {"FeeType": "Commission", "FeeAmount": {"CurrencyCode": "BRL", "CurrencyAmount": -15.0}},
                        {"FeeType": "FBAPerUnitFulfillmentFee", "FeeAmount": {"CurrencyCode": "BRL", "CurrencyAmount": -8.0}},
                    ],
                }]
            }],
            "RefundEventList": [{
                "ShipmentItemAdjustmentList": [{
                    "ItemChargeAdjustmentList": [
                        {"ChargeType": "Principal", "ChargeAdjustment": {"CurrencyCode": "BRL", "CurrencyAmount": -20.0}},
                    ],
                    "ItemFeeAdjustmentList": [
                        {"FeeType": "Commission", "FeeAdjustment": {"CurrencyCode": "BRL", "CurrencyAmount": 3.0}},
                    ],
                }]
            }],
        }
        agg = spapi.aggregate_financial_events(events)
        self.assertEqual(agg["receitas"], {"Principal": 100.0, "ShippingCharge": 10.0})
        self.assertEqual(agg["taxas"], {"Commission": -15.0, "FBAPerUnitFulfillmentFee": -8.0})
        self.assertEqual(agg["reembolsos_cobranca"], {"Principal": -20.0})
        self.assertEqual(agg["reembolsos_taxa"], {"Commission": 3.0})
        self.assertEqual(agg["liquido"], 70.0)

    def test_vazio(self):
        agg = spapi.aggregate_financial_events({})
        self.assertEqual(agg["liquido"], 0.0)


class TestBaseUrl(unittest.TestCase):
    def test_producao_por_default(self):
        self.assertEqual(spapi.base_url({}), "https://sellingpartnerapi-na.amazon.com")

    def test_sandbox(self):
        self.assertEqual(spapi.base_url({"SP_API_ENVIRONMENT": "sandbox"}),
                         "https://sandbox.sellingpartnerapi-na.amazon.com")
        self.assertEqual(spapi.base_url({"SP_API_ENVIRONMENT": "SANDBOX"}),
                         "https://sandbox.sellingpartnerapi-na.amazon.com")


class TestScheduleValue(unittest.TestCase):
    def test_atributo_do_listings_item(self):
        attr = [{"schedule": [{"value_with_tax": 63.14}]}]
        self.assertEqual(spapi._schedule_value(attr), 63.14)

    def test_ausente_vira_none(self):
        self.assertIsNone(spapi._schedule_value(None))
        self.assertIsNone(spapi._schedule_value([]))
        self.assertIsNone(spapi._schedule_value([{"schedule": []}]))


if __name__ == "__main__":
    unittest.main()
