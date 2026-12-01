"""Regression tests: adapter coverage must not suppress market/GoPlus screening."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from app.new_launches import scan_new_launches


class AllDiscoveredPoolsScreeningTests(unittest.TestCase):
    def test_unvalidated_dexes_and_networks_still_pass_market_filters_and_goplus(self):
        now = datetime.now(timezone.utc)
        cases = [
            ("bsc", "Pancakeswap Infinity", "0x" + "1" * 40),
            ("bsc", "Four.meme", "0x" + "2" * 40),
            ("eth", "Uniswap V3", "0x" + "3" * 40),
            ("base", "Aerodrome", "0x" + "4" * 40),
        ]
        pools_by_network = {}
        for network, dex, address in cases:
            pools_by_network.setdefault(network, []).append({
                "pool_id": f"{network}_{address}",
                "pool_address": "0x" + "a" * 40,
                "created_at": (now - timedelta(minutes=30)).isoformat(),
                "liquidity_usd": "50000",
                "volume_24h_usd": "25000",
                "txns_24h": {"buys": 40, "sells": 35},
                "base": {"symbol": "NEW", "name": "New Token", "address": address},
                "quote": {"symbol": "USDC", "address": "0x" + "b" * 40},
                "base_price_usd": "0.25",
                "quote_price_usd": "1",
                "dex": dex,
                "network": network,
            })

        # Complete basic token-risk fields, but deliberately no LP-holder proof:
        # candidates must be screened and remain review_required, never approved.
        goplus_payload = {
            "is_honeypot": "0", "cannot_buy": "0", "cannot_sell_all": "0",
            "is_blacklisted": "0", "malicious_address": "0", "is_open_source": "1",
            "is_in_dex": "1", "buy_tax": "0.01", "sell_tax": "0.01",
            "holder_count": "100",
        }

        with tempfile.TemporaryDirectory() as directory:
            cfg = {
                "_root": directory,
                "_env": {"goplus_enabled": True, "goplus_app_key": "", "goplus_app_secret": ""},
                "launches": {
                    "discovery_networks": ["bsc", "eth", "base"],
                    # Deliberately retain legacy alert allow-list: it must no longer
                    # prevent other networks/DEXs from receiving screening.
                    "networks": ["bsc"],
                    "alert_eligible_dexes": ["Pancakeswap V2 (BSC)"],
                    "discovery_max_pages": 1,
                    "quote_symbols": ["USDC"],
                    "min_pool_age_minutes": 5,
                    "max_pool_age_hours": 48,
                    "min_liquidity_usd": 25000,
                    "min_volume_24h_usd": 10000,
                    "min_txns_24h": 50,
                    "min_holder_count": 10,
                    "max_security_checks_per_cycle": 15,
                    "max_buy_sell_tax": 0.05,
                    "seen_state_file": "data/seen.json",
                    "review_state_file": "data/review.json",
                    "review_recheck_minutes": 30,
                },
            }
            diagnostics_path = Path(directory) / "pool_diagnostics.json"
            with patch("app.new_launches.fetch_discovery_pools",
                       side_effect=lambda network, max_pages: pools_by_network[network]), \
                 patch("app.new_launches.goplus_token_security", return_value=goplus_payload) as goplus, \
                 patch("app.new_launches.time.sleep"), \
                 patch("app.new_launches.POOL_DIAGNOSTICS_PATH", diagnostics_path):
                alerts = scan_new_launches(cfg)

            self.assertEqual(alerts, [])
            self.assertEqual(goplus.call_count, len(cases))
            payload = json.loads(diagnostics_path.read_text(encoding="utf-8"))
            self.assertEqual(len(payload["pools"]), len(cases))
            self.assertTrue(all(p["market_filter_result"] == "passed" for p in payload["pools"]))
            self.assertTrue(all(
                p["onchain_adapter_status"] == "not_validated_screen_only"
                for p in payload["pools"]
            ))
            self.assertTrue(all(
                p["screening_route"] == "market_filters_then_goplus_if_eligible"
                for p in payload["pools"]
            ))
            # Missing LP proof is still a security review outcome, not an approval.


if __name__ == "__main__":
    unittest.main()
