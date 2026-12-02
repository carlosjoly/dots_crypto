import unittest

from app.alerts import format_message


class AlertFormattingTests(unittest.TestCase):
    def setUp(self):
        self.alert = {
            "agent": "Test Agent — Formatação geral",
            "symbol": "ETHUSDT",
            "timeframe": "15m",
            "price": 2251.94,
            "signal": "configuração potencial de alta",
            "reason": (
                "Tendência SMA20>SMA50, RSI=56.3; volume relativo 1.19; referência técnica, não recomendação. "
                "Invalidação indicativa: 2246.9495; objetivo ilustrativo: 2259.4258."
            ),
            "change_pct": 0.047,
            "relative_volume": 1.19,
            "rsi": 56.3,
            "atr": 3.32701348,
            "confidence": "não calibrada",
            "risk_note": "Estratégia experimental, ainda sem validação por backtest. Spread, custos, liquidez e contexto de mercado precisam ser verificados.",
            "candle_time_utc": "2026-10-31 16:14:59.999000+00:00",
        }

    def test_uses_real_line_breaks_and_brazilian_numbers(self):
        message = format_message(self.alert)
        self.assertIn("\n\nAtivo: ETH/USDT", message)
        self.assertNotIn("\\n", message)
        self.assertIn("Preço de referência: US$ 2.251,94", message)
        self.assertIn("- Variação: +0,047%.", message)
        self.assertIn("- RSI: 56,3.", message)
        self.assertIn("- Volume relativo: 1,19x.", message)
        self.assertEqual(message.count("Volume relativo:"), 1)
        self.assertEqual(message.lower().count("volume relativo"), 1)
        self.assertIn("- ATR: 3,33.", message)
        self.assertIn("- Invalidação: US$ 2.246,95.", message)
        self.assertIn("- Objetivo ilustrativo: US$ 2.259,43.", message)
        self.assertIn("Período: 15 minutos", message)
        self.assertIn("risco: informativo", message)
        self.assertTrue(message.endswith("Alerta: informativo"))
        self.assertNotIn("precisam ser verificados", message)

    def test_reasons_and_technical_references_are_separate(self):
        message = format_message(self.alert)
        reasons, references = message.split("Referências técnicas:", 1)
        self.assertIn("- Tendência SMA 20 acima da SMA 50.", reasons)
        self.assertIn("- RSI: 56,3.", reasons)
        self.assertIn("- Volume relativo: 1,19x.", reasons)
        self.assertNotIn("Invalidação indicativa", reasons)
        self.assertNotIn("objetivo ilustrativo", reasons.lower())
        self.assertIn("- Invalidação: US$ 2.246,95.", references)
        self.assertIn("- Objetivo ilustrativo: US$ 2.259,43.", references)

    def test_converts_utc_to_brasilia_and_removes_microseconds(self):
        message = format_message(self.alert)
        self.assertIn("31/10/2026 às 13:14:59 (UTC-3)", message)
        self.assertNotIn("999000", message)

    def test_includes_observed_spread_and_order_book_snapshot(self):
        alert = dict(
            self.alert, spread_pct=0.01234, best_bid=2251.8, best_ask=2252.08,
            market_filter_max_spread_pct=0.25,
            market_filter_snapshot_utc="2026-10-31T16:14:59+00:00",
        )
        message = format_message(alert)
        self.assertIn("Spread observado: 0,01234%.", message)
        self.assertIn("Melhor bid/ask na coleta: US$ 2.251,80000000 / US$ 2.252,08000000.", message)
        self.assertIn("Limite do filtro de spread: 0,25000%.", message)
        self.assertIn("31/10/2026 às 13:14:59 (UTC-3)", message)
        self.assertEqual(message.count("Spread observado:"), 1)

    def test_unclassified_alert_defaults_to_experimental(self):
        message = format_message(self.alert)
        self.assertIn("STATUS: EXPERIMENTAL — NÃO APROVADO PARA EXECUÇÃO.", message)

    def test_experimental_alert_is_visibly_not_approved_for_execution(self):
        alert = dict(
            self.alert, validation_status="experimental", execution_eligible=False
        )
        message = format_message(alert)
        self.assertIn("STATUS: EXPERIMENTAL — NÃO APROVADO PARA EXECUÇÃO.", message)

    def test_bot_b_uses_compact_message_and_explicit_unvalidated_status(self):
        alert = dict(
            self.alert,
            agent="Bot B — Quedas expressivas",
            signal="movimento de baixa",
            change_pct=-2.14,
            relative_volume=2.3,
            validation_status="experimental",
            execution_eligible=False,
        )
        message = format_message(alert)
        self.assertEqual(
            message,
            "DOT CRIPTO | BOT B\n\n"
            "ETH/USDT · 15m\n"
            "SINAL: QUEDA EXPRESSIVA\n"
            "Variação: -2,140% · Volume: 2,30x\n"
            "Preço: US$ 2.251,94\n\n"
            "Calibração: NÃO CALIBRADA\n"
            "Eficácia: N/A (não comprovada)\n"
            "Aprovação: NÃO APROVADA\n\n"
            "risco: informativo\\n"
            "Alerta: informativo"
        )
        self.assertNotIn("\\n", message)
        self.assertIn("risco: informativo", message)
        self.assertTrue(message.endswith("Alerta: informativo"))
        self.assertNotIn("Horário da coleta:", message)

    def test_bot_b_uses_na_when_metrics_are_missing(self):
        alert = dict(
            self.alert,
            agent="Bot B — Quedas expressivas",
            change_pct=None,
            relative_volume=None,
        )
        message = format_message(alert)
        self.assertIn("Variação: N/D · Volume: N/Ax", message)
        self.assertIn("Eficácia: N/A (não comprovada)", message)
        self.assertIn("Aprovação: NÃO APROVADA", message)
        self.assertIn("risco: informativo", message)
        self.assertTrue(message.endswith("Alerta: informativo"))

    def test_does_not_mutate_original_alert(self):
        original = dict(self.alert)
        format_message(self.alert)
        self.assertEqual(self.alert, original)


if __name__ == "__main__":
    unittest.main()
