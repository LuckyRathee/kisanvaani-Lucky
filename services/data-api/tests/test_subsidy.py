"""The drip subsidy calculator. No database needed: the circular's text is
copied here as the PDF reads (Circular 2026/DRIP/11)."""
import pytest

from app.subsidy import CantRead, read_rates, work_out

CIRCULAR_2026 = """1. Subsidy rates
Farmer category Subsidy (% of unit cost)
Small and marginal (up to 5 acres) 55%
Other farmers 45%
The unit cost used to calculate subsidy is capped at Rs 60,000 per acre.
Example: a marginal farmer installing drip on 2 acres gets 55% × Rs 60,000 × 2 = Rs 66,000.
2. Area limit
Subsidy is given for up to 5 acres per farmer, once every 7 years for the same land."""


def test_reads_the_rates():
    assert read_rates(CIRCULAR_2026) == {"small_marginal_pct": 55, "other_pct": 45,
                                         "unit_cost_cap_per_acre": 60000, "max_acres": 5}


def test_circulars_own_example():
    # "a marginal farmer installing drip on 2 acres gets ... Rs 66,000"
    assert work_out(read_rates(CIRCULAR_2026), "marginal", 2.0)["max_subsidy_rs"] == 66000


def test_small_farmer_3_acres():
    # eval Q026: F0023 is a small farmer with 3 acres
    out = work_out(read_rates(CIRCULAR_2026), "small", 3.0)
    assert (out["subsidy_pct"], out["unit_cost_cap_per_acre"], out["max_subsidy_rs"]) == (55, 60000, 99000)


def test_other_farmers_get_the_lower_rate():
    out = work_out(read_rates(CIRCULAR_2026), "other", 4.0)
    assert (out["subsidy_pct"], out["max_subsidy_rs"]) == (45, 108000)


def test_area_never_more_than_land_or_limit():
    rates = read_rates(CIRCULAR_2026)
    assert work_out(rates, "marginal", 1.2, acres=3)["acres_counted"] == 1.2     # asked for more than they hold
    assert work_out(rates, "other", 9.0)["acres_counted"] == 5                    # the circular's 5-acre limit
    assert work_out(rates, "marginal", 2.0, acres=1)["max_subsidy_rs"] == 33000   # part of the land


def test_old_circular_text_is_not_mistaken_for_complete():
    # the 2025 scan as OCR reads it has no area line in this form: refuse, don't guess
    with pytest.raises(CantRead):
        read_rates("Small and marginal (up to 5 acres) 45%\nOther farmers | . 35%")
