import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import dre  # noqa: E402


class TestSimplesAnexoI(unittest.TestCase):
    def test_faixa_1_4pct(self):
        r = dre.simples_anexo_i(120_000)
        self.assertTrue(r["ok"])
        self.assertEqual(r["faixa"], 1)
        self.assertAlmostEqual(r["aliquota"], 0.04, places=6)

    def test_faixa_2_limite_inclusivo(self):
        r = dre.simples_anexo_i(360_000)
        self.assertEqual(r["faixa"], 2)
        self.assertAlmostEqual(r["aliquota"], (360_000 * 0.073 - 5_940) / 360_000, places=6)

    def test_faixa_3_logo_acima_de_360k(self):
        r = dre.simples_anexo_i(360_001)
        self.assertEqual(r["faixa"], 3)
        esperado = (360_001 * 0.095 - 13_860) / 360_001
        self.assertAlmostEqual(r["aliquota"], esperado, places=5)

    def test_faixa_4_1mm(self):
        r = dre.simples_anexo_i(1_000_000)
        self.assertEqual(r["faixa"], 4)
        self.assertAlmostEqual(r["aliquota"], (1_000_000 * 0.107 - 22_500) / 1_000_000, places=6)

    def test_faixa_5_2mm(self):
        r = dre.simples_anexo_i(2_000_000)
        self.assertEqual(r["faixa"], 5)
        self.assertAlmostEqual(r["aliquota"], (2_000_000 * 0.143 - 87_300) / 2_000_000, places=6)

    def test_faixa_6_icms_fora_do_das(self):
        r = dre.simples_anexo_i(4_000_000)
        self.assertEqual(r["faixa"], 6)
        self.assertTrue(r["icms_fora_das"])
        self.assertEqual(r["breakdown"]["icms"], 0.0)
        self.assertTrue(any("ICMS" in x for x in r["avisos"]))

    def test_acima_do_limite(self):
        r = dre.simples_anexo_i(5_000_000)
        self.assertFalse(r["ok"])
        self.assertEqual(r["motivo"], "acima_do_limite_simples")

    def test_inicio_atividade_usa_faixa1(self):
        r = dre.simples_anexo_i(0)
        self.assertEqual(r["faixa"], 1)
        self.assertAlmostEqual(r["aliquota"], 0.04, places=6)
        self.assertTrue(any("Início de atividade" in x for x in r["avisos"]))

    def test_breakdown_soma_aliquota(self):
        for rbt in (100_000, 300_000, 500_000, 1_000_000, 2_000_000, 4_000_000):
            r = dre.simples_anexo_i(rbt)
            self.assertAlmostEqual(sum(r["breakdown"].values()), r["aliquota"], places=5)

    def test_icms_st_remove_parcela(self):
        base = dre.simples_anexo_i(500_000)
        st = dre.simples_anexo_i(500_000, icms_st=True)
        self.assertAlmostEqual(st["aliquota_ajustada"],
                               base["aliquota"] - base["breakdown"]["icms"], places=6)

    def test_monofasico_remove_pis_cofins(self):
        base = dre.simples_anexo_i(500_000)
        mono = dre.simples_anexo_i(500_000, monofasico=True)
        self.assertAlmostEqual(mono["aliquota_ajustada"],
                               base["aliquota"] - base["breakdown"]["pis"] - base["breakdown"]["cofins"],
                               places=6)


class TestLucroPresumido(unittest.TestCase):
    def test_total_593(self):
        r = dre.lucro_presumido_comercio()
        self.assertAlmostEqual(r["aliquota"], 0.0593, places=6)
        self.assertAlmostEqual(sum(r["breakdown"].values()), 0.0593, places=6)

    def test_adicional_irpj(self):
        r = dre.lucro_presumido_comercio(adicional_irpj=True)
        self.assertAlmostEqual(r["adicional_irpj_marginal"], 0.008, places=6)


class TestAliquotaEfetiva(unittest.TestCase):
    def test_regime_simples(self):
        r = dre.aliquota_efetiva("simples", 1_000_000)
        self.assertTrue(r["ok"])
        self.assertAlmostEqual(r["aliquota"], (1_000_000 * 0.107 - 22_500) / 1_000_000, places=6)

    def test_regime_presumido(self):
        r = dre.aliquota_efetiva("presumido")
        self.assertTrue(r["ok"])
        self.assertAlmostEqual(r["aliquota"], 0.0593, places=6)

    def test_regime_desconhecido(self):
        r = dre.aliquota_efetiva("xyz")
        self.assertFalse(r["ok"])
        self.assertEqual(r["motivo"], "regime_desconhecido")


class TestDreConsolidado(unittest.TestCase):
    def test_calculo(self):
        r = dre.dre_consolidado(faturamento=1000, impostos=40, comissao_amazon=120, fba=100,
                                outras_taxas_amazon=0, cpv=400, insumos_expedicao=50,
                                custos_fixos=150)
        self.assertEqual(r["receita_liquida"], 960)
        self.assertEqual(r["margem_contribuicao"], 290)
        self.assertAlmostEqual(r["margem_contribuicao_pct"], 29.0, places=2)
        self.assertEqual(r["resultado_operacional"], 140)
        self.assertAlmostEqual(r["break_even_faturamento"], round(150 / 0.29, 2), places=2)
        self.assertTrue(r["lucrativo"])

    def test_negativo_levanta(self):
        with self.assertRaises(ValueError):
            dre.dre_consolidado(faturamento=-1, impostos=0, comissao_amazon=0, fba=0, cpv=0)

    def test_sem_margem_sem_break_even(self):
        r = dre.dre_consolidado(faturamento=1000, impostos=0, comissao_amazon=0, fba=0,
                                cpv=1200, custos_fixos=50)
        self.assertFalse(r["lucrativo"])
        self.assertIsNone(r["break_even_faturamento"])

    def test_outras_taxas_saem_da_margem(self):
        r = dre.dre_consolidado(faturamento=1000, impostos=0, comissao_amazon=100, fba=50,
                                outras_taxas_amazon=15, cpv=300, insumos_expedicao=35,
                                custos_fixos=0)
        self.assertEqual(r["margem_contribuicao"], 500)


if __name__ == "__main__":
    unittest.main()
