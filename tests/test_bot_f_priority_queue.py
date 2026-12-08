"""Bot F work-priority tests; prioritization must not weaken approval gates."""
import unittest
from datetime import datetime, timedelta, timezone

from app.new_launches import _candidate_priority_key, _market_eligibility


class BotFPriorityQueueTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.cfg = {"launches": {
            "min_pool_age_minutes": 5,
            "max_pool_age_hours": 48,
            "min_liquidity_usd": 25000,
            "min_volume_24h_usd": 10000,
            "min_txns_24h": 50,
        }}
        self.adapters = {"bsc"}
        self.dexes = {"pancakeswap v2 (bsc)"}

    def pool(self, **overrides):
        result = {
            "pool_id": "pool",
            "created_at": (self.now - timedelta(minutes=30)).isoformat(),
            "liquidity_usd": 50000,
            "volume_24h_usd": 20000,
            "txns_24h": {"buys": 30, "sells": 25},
            "dex": "Other DEX",
        }
        result.update(overrides)
        return result

    def test_validated_adapter_is_prioritized_without_changing_market_gates(self):
        bsc_pool = self.pool(dex="Pancakeswap V2 (BSC)", liquidity_usd=30000)
        other_pool = self.pool(dex="Other DEX", liquidity_usd=90000)
        self.assertTrue(_market_eligibility(bsc_pool, self.cfg, self.now)[0])
        self.assertTrue(_market_eligibility(other_pool, self.cfg, self.now)[0])
        bsc_key = _candidate_priority_key(
            bsc_pool, "bsc", self.cfg, self.adapters, self.dexes, self.now
        )
        other_key = _candidate_priority_key(
            other_pool, "base", self.cfg, self.adapters, self.dexes, self.now
        )
        self.assertLess(bsc_key, other_key)

    def test_market_rejected_pool_never_outranks_market_eligible_pool(self):
        eligible = self.pool()
        rejected = self.pool(liquidity_usd=0, dex="Pancakeswap V2 (BSC)")
        self.assertTrue(_market_eligibility(eligible, self.cfg, self.now)[0])
        self.assertFalse(_market_eligibility(rejected, self.cfg, self.now)[0])
        eligible_key = _candidate_priority_key(
            eligible, "base", self.cfg, self.adapters, self.dexes, self.now
        )
        rejected_key = _candidate_priority_key(
            rejected, "bsc", self.cfg, self.adapters, self.dexes, self.now
        )
        self.assertLess(eligible_key, rejected_key)

    def test_missing_volume_or_transactions_never_counts_as_market_eligible(self):
        incomplete = self.pool(volume_24h_usd=None, txns_24h=None)
        eligible, _ = _market_eligibility(incomplete, self.cfg, self.now)
        self.assertFalse(eligible)


if __name__ == "__main__":
    unittest.main()
