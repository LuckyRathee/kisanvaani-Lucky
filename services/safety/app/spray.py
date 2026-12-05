"""Is it safe to spray on a given day? A rule in code, from the cooperative's
safety policy (pesticide_safety_policy.md, section 3):

    don't spray if rain is 50% or more likely within 6 hours,
    or if the wind is above 15 km/h.

The feed gives one rain chance per day and, for some days, one per 3 hours.
We don't know what time the farmer will spray, so a day fails if the daily
chance or any 3-hour block is 50% or more.
"""

RAIN_LIMIT_PCT = 50
WIND_LIMIT_KMPH = 15
POLICY = "pesticide_safety_policy.md"


def day_problems(day: dict) -> list[str]:
    problems = []
    blocks = day.get("hourly_rain_probability_pct") or []
    worst_rain = max([day["rain_probability_pct"], *blocks])
    if worst_rain >= RAIN_LIMIT_PCT:
        peak = f", up to {worst_rain}% in some hours" if worst_rain > day["rain_probability_pct"] else ""
        problems.append(f"rain {day['rain_probability_pct']}% likely{peak} (limit {RAIN_LIMIT_PCT}%)")
    if day["wind_kmph"] > WIND_LIMIT_KMPH:
        problems.append(f"wind {day['wind_kmph']} km/h (limit {WIND_LIMIT_KMPH} km/h)")
    return problems


def spray_window(forecast: list[dict], date: str, district: str, source: str) -> dict:
    days = {d["date"]: d for d in forecast}
    if date not in days:
        return {"date": date, "spray_ok": None, "reasons": ["no forecast for that day"], "facts": []}
    day = days[date]
    problems = day_problems(day)
    next_ok = next((d["date"] for d in forecast if d["date"] > date and not day_problems(d)), None)
    key = f"{district}|{date}"
    facts = [
        {"name": "spray_ok", "value": "no" if problems else "yes", "source": POLICY, "row": key},
        {"name": "rain_probability_pct", "value": day["rain_probability_pct"], "unit": "%", "source": source, "row": key, "as_of": date},
        {"name": "wind_kmph", "value": day["wind_kmph"], "unit": "km/h", "source": source, "row": key, "as_of": date},
        {"name": "rain_limit_pct", "value": RAIN_LIMIT_PCT, "unit": "%", "source": POLICY, "row": "section 3"},
        {"name": "wind_limit_kmph", "value": WIND_LIMIT_KMPH, "unit": "km/h", "source": POLICY, "row": "section 3"},
    ]
    if day.get("hourly_rain_probability_pct"):
        facts.append({"name": "highest_3_hour_rain_pct", "value": max(day["hourly_rain_probability_pct"]),
                      "unit": "%", "source": source, "row": key, "as_of": date})
    if problems and next_ok:
        facts.append({"name": "next_suitable_date", "value": next_ok, "source": source, "row": f"{district}|{next_ok}"})
    return {"date": date, "spray_ok": not problems, "reasons": problems, "next_suitable_date": next_ok if problems else None,
            "facts": facts}
