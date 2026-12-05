"""The spray rule, on the real weather feeds."""
import json
from pathlib import Path

from app.spray import spray_window

WEATHER = Path(__file__).resolve().parents[3] / "data-pack" / "feeds" / "weather"


def check(district, date):
    feed = json.loads((WEATHER / f"{district}.json").read_text())
    return spray_window(feed["forecast"], date, feed["district"], f"feeds/weather/{district}.json")


def test_indore_tomorrow_is_fine():                     # Q040
    r = check("indore", "2026-12-02")
    assert r["spray_ok"] is True and r["reasons"] == []


def test_nashik_tomorrow_is_not():                      # Q041: 80% rain
    r = check("nashik", "2026-12-02")
    assert r["spray_ok"] is False
    assert any("rain 80%" in p and "85%" in p for p in r["reasons"])   # the day's chance, and the worst 3-hour block
    assert r["next_suitable_date"] == "2026-12-04"       # 3 Dec is 60%, 4 Dec is dry


def test_wind_alone_stops_spraying():
    r = check("nalgonda", "2026-12-07")                 # wind over 15 km/h that day
    assert r["spray_ok"] is False and any("wind" in p for p in r["reasons"])


def test_wind_exactly_at_the_limit_is_allowed():
    r = check("nashik", "2026-12-05")                   # 15 km/h is not above 15
    assert r["spray_ok"] is True


def test_unknown_day():
    assert check("indore", "2027-01-01")["spray_ok"] is None
