# -*- coding: utf-8 -*-
"""Testes offline do caminho de settlements (sem rede / sem credenciais).

Rodar: .venv/bin/python -m unittest discover -s tests -v
"""
import logging
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import inventario as inv  # noqa: E402

SET_HEADER = ["settlement-id", "order-id", "order-item-code", "sku",
              "amount-type", "amount-description", "amount"]


def settlement_text(rows, delimiter="\t"):
    lines = [delimiter.join(SET_HEADER)]
    for r in rows:
        lines.append(delimiter.join(r))
    return "\n".join(lines) + "\n"


def orders_text(order_ids):
    header = ["amazon-order-id", "sku", "quantity", "item-price"]
    lines = ["\t".join(header)]
    for oid in order_ids:
        lines.append("\t".join([oid, "SKU-1", "1", "100.00"]))
    return "\n".join(lines) + "\n"


class FakeResp:
    def __init__(self, payload):
        self.payload = payload


class FakeReports:
    """Substitui sp_api Reports: registra chamadas e devolve páginas roteirizadas."""

    def __init__(self, pages=None, docs=None, deny=False, probe=None, mp_id="A2Q3Y263D00KWC"):
        self.pages = list(pages or [])
        self.docs = docs or {}
        self.deny = deny
        self.probe = probe if probe is not None else {"reports": []}
        self.marketplace_id = mp_id
        self.calls = []
        self.closed = False

    def get_reports(self, **kwargs):
        self.calls.append(dict(kwargs))
        if self.deny:
            raise RuntimeError("Unauthorized")
        if "nextToken" in kwargs or "processingStatuses" in kwargs:
            return FakeResp(self.pages.pop(0) if self.pages else {"reports": []})
        return FakeResp(self.probe)  # probe de diagnóstico (sem filtro de status)

    def get_report_document(self, doc_id):
        return FakeResp({"url": f"https://fake/{doc_id}"})

    def close(self):
        self.closed = True


class SettlementTestCase(unittest.TestCase):
    def run_fetch(self, fake, **kwargs):
        def fake_fetch_document(payload, _key):
            return fake.docs[payload["url"].rsplit("/", 1)[-1]]

        with mock.patch.object(inv, "Reports", lambda marketplace=None: fake), \
                mock.patch.object(inv, "Marketplaces") as mk, \
                mock.patch.object(inv, "fetch_document", fake_fetch_document), \
                mock.patch.object(inv.time, "sleep", lambda _s: None):
            mk.BR = type("M", (), {"marketplace_id": fake.marketplace_id})()
            return inv.fetch_settlement_texts(None, **kwargs)


class TestFilterSettlementRows(SettlementTestCase):
    def test_keeps_only_window_orders(self):
        text = settlement_text([
            ["S1", "ORD-1", "IT-1", "SKU-A", "Item", "Commission", "-14,99"],
            ["S1", "ORD-X", "IT-9", "SKU-Z", "Item", "Commission", "-99,00"],
        ])
        out = inv._filter_settlement_rows(text, {"ORD-1"})
        lines = out.strip().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("ORD-1", lines[1])
        self.assertNotIn("ORD-X", out)

    def test_returns_empty_when_no_window_order(self):
        text = settlement_text([
            ["S1", "ORD-X", "IT-9", "SKU-Z", "Item", "Commission", "-99,00"],
        ])
        self.assertEqual(inv._filter_settlement_rows(text, {"ORD-1"}), "")

    def test_roundtrip_preserves_quoted_commas(self):
        text = settlement_text([
            ["S1", "ORD-1", "IT-1", "SKU-A", "Item", "Flexible Customer Financing fee",
             "-7,50"],
        ])
        text = text.replace("Flexible Customer Financing fee",
                            '"Flexible Customer Financing fee, promo"')
        out = inv._filter_settlement_rows(text, {"ORD-1"})
        header, rows = inv.parse_flat_file(out)
        self.assertEqual(header, SET_HEADER)
        self.assertEqual(rows[0][5], "Flexible Customer Financing fee, promo")
        self.assertEqual(rows[0][6], "-7,50")

    def test_without_order_id_column_returns_empty(self):
        self.assertEqual(inv._filter_settlement_rows("a\tb\n1\t2\n", {"ORD-1"}), "")


class TestOrderIdsFromFlatFile(SettlementTestCase):
    def test_extracts_ids(self):
        ids = inv.order_ids_from_flat_file(orders_text(["ORD-1", "ORD-2"]))
        self.assertEqual(ids, {"ORD-1", "ORD-2"})

    def test_missing_column_returns_none(self):
        self.assertIsNone(inv.order_ids_from_flat_file("sku\tquantity\nA\t1\n"))


class TestFetchSettlementTexts(SettlementTestCase):
    def test_filters_docs_by_window_and_paginates_with_lowercase_token(self):
        d1 = settlement_text([
            ["S1", "ORD-1", "IT-1", "SKU-A", "Item", "Commission", "-14,99"],
            ["S1", "ORD-X", "IT-9", "SKU-Z", "Item", "Commission", "-99,00"],
        ])
        d2 = settlement_text([
            ["S2", "ORD-X", "IT-9", "SKU-Z", "Item", "Commission", "-99,00"],
        ])
        docs = {"D1": d1, "D2": d2}
        pages = [
            {"reports": [{"reportDocumentId": "D1", "processingStatus": "DONE"}],
             "nextToken": "tok-2"},
            {"reports": [{"reportDocumentId": "D2", "processingStatus": "DONE"}]},
        ]
        fake = FakeReports(pages=pages, docs=docs)
        texts = self.run_fetch(fake, order_text=orders_text(["ORD-1"]))
        self.assertEqual(len(texts), 1)
        self.assertIn("ORD-1", texts[0])
        self.assertNotIn("ORD-X", texts[0])
        # primeira página: filtros explícitos + marketplace (evita injeção estranha)
        first = fake.calls[0]
        self.assertEqual(first["reportTypes"], [inv.SETTLEMENT_TYPE])
        self.assertEqual(first["processingStatuses"], ["DONE"])
        self.assertEqual(first["marketplaceIds"], ["A2Q3Y263D00KWC"])
        # segunda página: SÓ nextToken (exigência da API)
        self.assertEqual(fake.calls[1], {"nextToken": "tok-2"})
        self.assertTrue(fake.closed)

    def test_empty_200_runs_diagnostic_probe(self):
        fake = FakeReports(pages=[{"reports": []}])
        with self.assertLogs("inventario", level="INFO") as cm:
            texts = self.run_fetch(fake, order_ids={"ORD-1"})
        self.assertEqual(texts, [])
        # chamada 1: filtrada; chamada 2: probe sem processingStatuses
        self.assertEqual(len(fake.calls), 2)
        self.assertIn("processingStatuses", fake.calls[0])
        self.assertNotIn("processingStatuses", fake.calls[1])
        self.assertEqual(fake.calls[1]["reportTypes"], [inv.SETTLEMENT_TYPE])
        joined = "\n".join(cm.output)
        self.assertIn("200 com lista vazia", joined)
        self.assertIn("Finance and Accounting", joined)

    def test_diagnostic_reports_statuses_found(self):
        fake = FakeReports(
            pages=[{"reports": []}],
            probe={"reports": [{"processingStatus": "NEW"},
                               {"processingStatus": "DONE",
                                "reportDocumentId": "D9"}]})
        with self.assertLogs("inventario", level="INFO") as cm:
            texts = self.run_fetch(fake, order_ids={"ORD-1"})
        self.assertEqual(texts, [])
        joined = "\n".join(cm.output)
        self.assertIn("sem filtro de status", joined)
        self.assertIn("NEW", joined)

    def test_403_returns_empty_with_role_hint(self):
        fake = FakeReports(deny=True)
        with self.assertLogs("inventario", level="WARNING") as cm:
            texts = self.run_fetch(fake, order_ids={"ORD-1"})
        self.assertEqual(texts, [])
        joined = "\n".join(cm.output)
        self.assertIn("Finance and Accounting", joined)
        self.assertIn("403" if "403" in joined else "negou acesso", joined)
        self.assertTrue(fake.closed)

    def test_without_order_ids_keeps_all_documents(self):
        d1 = settlement_text([
            ["S1", "ORD-1", "IT-1", "SKU-A", "Item", "Commission", "-14,99"]])
        fake = FakeReports(
            pages=[{"reports": [{"reportDocumentId": "D1"}]}], docs={"D1": d1})
        texts = self.run_fetch(fake)
        self.assertEqual(len(texts), 1)
        self.assertIn("ORD-1", texts[0])

    def test_pagination_with_empty_done_page_still_follows_token(self):
        fake = FakeReports(pages=[
            {"reports": [], "nextToken": "tok-2"},
            {"reports": [{"reportDocumentId": "D1"}]},
        ], docs={"D1": settlement_text([
            ["S1", "ORD-1", "IT-1", "SKU-A", "Item", "Commission", "-1,00"]])})
        texts = self.run_fetch(fake, order_ids={"ORD-1"})
        self.assertEqual(len(texts), 1)
        self.assertEqual(len(fake.calls), 2)


class TestParseSettlementFees(unittest.TestCase):
    def test_ignores_revenue_and_tax_rows(self):
        text = settlement_text([
            ["S1", "ORD-1", "IT-1", "SKU-A", "Item", "Principal", "119,90"],
            ["S1", "ORD-1", "IT-1", "SKU-A", "Item", "Tax", "-18,30"],
            ["S1", "ORD-1", "IT-1", "SKU-A", "Item", "Shipping", "0,00"],
            ["S1", "ORD-1", "IT-1", "SKU-A", "ItemFees", "Commission", "-14,99"],
            ["S1", "ORD-1", "IT-1", "SKU-A", "ItemFees",
             "FBAPerUnitFulfillmentFee", "-7.50"],
        ])
        fees = inv.parse_settlement_fees([text])
        self.assertEqual(fees, {"ORD-1": {"Commission": -14.99,
                                          "FBAPerUnitFulfillmentFee": -7.5}})

    def test_dedupes_same_line_across_documents(self):
        row = ["S1", "ORD-1", "IT-1", "SKU-A", "ItemFees", "Commission", "-14,99"]
        text = settlement_text([row])
        fees = inv.parse_settlement_fees([text, text])
        self.assertEqual(fees, {"ORD-1": {"Commission": -14.99}})

    def test_skips_rows_without_sku_or_order(self):
        text = settlement_text([
            ["S1", "", "", "", "Order", "Commission", "-1,00"],
            ["S1", "ORD-1", "IT-1", "", "ItemFees", "Commission", "-2,00"],
            ["S1", "ORD-1", "IT-1", "SKU-A", "ItemFees", "Commission", "-3,00"],
        ])
        fees = inv.parse_settlement_fees([text])
        self.assertEqual(fees, {"ORD-1": {"Commission": -3.0}})


class TestFacadeFeesAggregation(unittest.TestCase):
    def test_fees_of_sums_parsed_fees(self):
        import importlib
        ha = importlib.import_module("scripts.hermes_agent")
        text = settlement_text([
            ["S1", "ORD-1", "IT-1", "SKU-A", "Item", "Principal", "119,90"],
            ["S1", "ORD-1", "IT-1", "SKU-A", "ItemFees", "Commission", "-14,99"],
            ["S1", "ORD-2", "IT-2", "SKU-B", "ItemFees", "Commission", "-5,01"],
        ])
        got = ha.fees_of({"settlements": [text]})
        self.assertEqual(got, {"Commission": -20.0})


if __name__ == "__main__":
    logging.basicConfig(level=logging.CRITICAL)
    unittest.main()
