"""The synthetic company is stable, priced, and has the shape the company view relies on."""

from __future__ import annotations

from collections import defaultdict

from app.lib.ledger.prices import PRICES, price_key
from app.lib.mock_admin.company import Company, CompanyConfig, build_company
from app.lib.shared.settings import config_for


def _monthly_usd(company: Company) -> dict[tuple[str, str], float]:
    totals: dict[tuple[str, str], float] = defaultdict(float)
    for record in company.records:
        rates = PRICES.models[record.model]
        dollars = (
            record.uncached_input * rates.input
            + record.cache_read * rates.cache_read
            + record.cache_write_5m * rates.cache_write_5m
            + record.cache_write_1h * rates.cache_write_1h
            + record.output * rates.output
        ) / 1_000_000
        totals[record.workspace_id, record.hour.strftime("%Y-%m")] += dollars
    return totals


class TestCompany:
    def test_same_seed_same_company(self, company: Company) -> None:
        again = build_company(config_for("app.lib.mock_admin.company", CompanyConfig))
        assert again == company

    def test_ids_use_the_real_prefixes(self, company: Company) -> None:
        assert all(w.id.startswith("wrkspc_") for w in company.workspaces)
        assert all(u.id.startswith("user_") for u in company.users)
        assert all(k.id.startswith("apikey_") for k in company.api_keys)
        assert len({u.id for u in company.users}) == len(company.users) == 16

    def test_every_model_is_priced(self, company: Company) -> None:
        assert all(price_key(model, PRICES) == model for model in {r.model for r in company.records})

    def test_claude_code_only_on_weekdays_in_work_hours(self, company: Company) -> None:
        code = [r for r in company.records if r.product == "claude_code"]
        assert code and all(r.hour.weekday() < 5 and 7 <= r.hour.hour < 17 for r in code)
        assert all(r.api_key_id is None and r.actor_id.startswith("user_") for r in code)

    def test_only_the_planted_spikes_go_over_budget(self, company: Company) -> None:
        names = {w.id: w for w in company.workspaces}
        over = {
            (names[workspace].name, month)
            for (workspace, month), usd in _monthly_usd(company).items()
            if usd > names[workspace].monthly_budget_usd
        }
        assert over == {("Data Science", "2026-09"), ("Growth", "2026-11")}

    def test_prompts_stay_under_every_long_context_threshold(self) -> None:
        config = config_for("app.lib.mock_admin.company", CompanyConfig)
        thresholds = [p.long_context.above_tokens for p in PRICES.models.values() if p.long_context is not None]
        for ranges in config.tokens_per_request.values():
            prompt = (
                ranges.uncached_input[1] + ranges.cache_read[1] + ranges.cache_write_5m[1] + ranges.cache_write_1h[1]
            )
            assert prompt <= min(thresholds)

    def test_no_real_looking_emails(self, company: Company) -> None:
        assert all(u.email.endswith("@example.com") for u in company.users)
