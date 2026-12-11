import json
import os
from datetime import datetime, timezone, timedelta
from threading import Lock

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
ALERT_HISTORY_FILE = os.path.join(DATA_DIR, "alert_history.json")
IST = timezone(timedelta(hours=5, minutes=30))

MONTH_ORDER = {
    "January": 1, "February": 2, "March": 3, "April": 4,
    "May": 5, "June": 6, "July": 7, "August": 8,
    "September": 9, "October": 10, "November": 11, "December": 12,
}

AGENT_THRESHOLDS = {
    "consumption_pct_increase": 15.0,
    "bill_pct_increase": 15.0,
    "appliance_pct_increase": 20.0,
}

_DATA_LOCK = Lock()
_ALERT_LOCK = Lock()
_MEMORY_DATA = {}


def load_data_file(filename):
    """Read a JSON dataset file from the data directory."""
    filepath = os.path.join(DATA_DIR, filename)
    try:
        if os.path.exists(filepath):
            with open(filepath, "r", encoding="utf-8") as f:
                return json.load(f)
        return []
    except Exception as exc:
        print(f"Error reading {filename}: {exc}")
        return []


def load_data(filename, refresh=False):
    """Load and cache static JSON datasets in memory."""
    with _DATA_LOCK:
        if refresh or filename not in _MEMORY_DATA:
            _MEMORY_DATA[filename] = load_data_file(filename)
        return _MEMORY_DATA[filename]


def parse_billing_period(period_str):
    """Parse 'Month YYYY' into (year, month_number) for chronological sorting."""
    if not period_str:
        return (0, 0)
    parts = period_str.split()
    if len(parts) == 2:
        month_num = MONTH_ORDER.get(parts[0], 0)
        try:
            year = int(parts[1])
        except ValueError:
            year = 0
        return (year, month_num)
    return (0, 0)


def split_user_bills(user_bills):
    """
    Separate completed monthly bills from partial month-to-date records,
    each sorted chronologically.
    """
    completed = []
    partial = []
    for bill in user_bills:
        is_partial = bool(bill.get("is_partial", False)) or bill.get("record_type") == "month_to_date"
        if is_partial:
            partial.append(bill)
        else:
            completed.append(bill)

    completed.sort(key=lambda b: parse_billing_period(b.get("billing_period", "")))
    partial.sort(key=lambda b: parse_billing_period(b.get("billing_period", "")))
    return completed, partial


def get_latest_two_completed_months(completed_bills):
    """Return (previous_period, latest_completed_period) from completed bills."""
    if len(completed_bills) < 2:
        return None, None
    sorted_bills = sorted(completed_bills, key=lambda b: parse_billing_period(b.get("billing_period", "")))
    return sorted_bills[-2].get("billing_period"), sorted_bills[-1].get("billing_period")


def get_highest_slab_reached(consumption_kwh, slabs):
    """Identify the highest tariff slab reached for a consumption level."""
    if not slabs:
        return None
    sorted_slabs = sorted(slabs, key=lambda s: s.get("min_kwh", 0))
    highest_slab = sorted_slabs[0]
    for slab in sorted_slabs:
        if consumption_kwh >= slab.get("min_kwh", 0):
            highest_slab = slab
    return highest_slab


def calculate_tiered_tariff(city, consumption_kwh, tariff_data=None):
    """
    Calculate progressive tiered electricity bill components using configured city slabs.

    Distinguishes:
    - energy_charges_inr (sum of slab-wise unit charges)
    - fixed_charge_inr
    - other_charges_inr (if configured)
    - estimated_total_inr
    Explicitly flags approximate estimates and missing tariff inputs.
    """
    if tariff_data is None:
        tariff_data = load_data("tariff.json")

    city_tariff = next(
        (t for t in tariff_data if t.get("city", "").lower() == (city or "").lower()),
        None,
    )

    missing_inputs = []
    if not city_tariff:
        missing_inputs.append("City tariff schedule not found in tariff.json")
        return {
            "city": city,
            "provider": "Local Utility (Unconfigured)",
            "consumption_kwh": round(float(consumption_kwh or 0.0), 2),
            "fixed_charge_inr": 0.0,
            "fixed_charge": 0.0,
            "energy_charges_inr": 0.0,
            "other_charges_inr": 0.0,
            "estimated_total_inr": 0.0,
            "effective_rate_inr": 0.0,
            "slab": None,
            "rate": 0.0,
            "slab_breakdown": [],
            "is_approximate": True,
            "missing_inputs": missing_inputs,
        }

    provider = city_tariff.get("provider", "Local Utility")
    slabs = sorted(city_tariff.get("slabs") or [], key=lambda s: s.get("min_kwh", 0))

    if "fixed_charge_inr" in city_tariff and city_tariff["fixed_charge_inr"] is not None:
        fixed_charge = float(city_tariff["fixed_charge_inr"])
    else:
        fixed_charge = 0.0
        missing_inputs.append("Fixed monthly charge")

    if "other_charges_inr" in city_tariff and city_tariff["other_charges_inr"] is not None:
        other_charges = float(city_tariff["other_charges_inr"])
    else:
        other_charges = 0.0
        missing_inputs.append("Electricity duty, fuel adjustment (PPAC) & taxes")

    if not slabs:
        missing_inputs.append("Tiered energy slabs")

    units_total = max(0.0, float(consumption_kwh or 0.0))
    slab_breakdown = []
    energy_charges = 0.0
    prev_upper = 0.0

    for idx, slab in enumerate(slabs):
        min_kwh = float(slab.get("min_kwh", 0))
        max_kwh = slab.get("max_kwh")
        rate_per_kwh = float(slab.get("rate_per_kwh", 0.0))

        # Use continuous boundary from previous slab upper limit so decimal kWh values are never lost
        lower_bound = 0.0 if idx == 0 else prev_upper
        if max_kwh is not None:
            upper_bound = float(max_kwh)
            units_in_slab = max(0.0, min(units_total, upper_bound) - lower_bound)
            prev_upper = upper_bound
            range_label = f"{int(min_kwh)}-{int(max_kwh)} kWh"
        else:
            units_in_slab = max(0.0, units_total - lower_bound)
            range_label = f"{int(min_kwh)}+ kWh"

        charge_inr = round(units_in_slab * rate_per_kwh, 2)
        energy_charges += charge_inr

        slab_breakdown.append({
            "range_label": range_label,
            "min_kwh": min_kwh,
            "max_kwh": max_kwh,
            "rate_per_kwh": rate_per_kwh,
            "units_billed": round(units_in_slab, 2),
            "charge_inr": charge_inr,
        })

    energy_charges = round(energy_charges, 2)
    estimated_total = round(energy_charges + fixed_charge + other_charges, 2)
    effective_rate = round(estimated_total / units_total, 2) if units_total > 0 else 0.0
    highest_slab = get_highest_slab_reached(units_total, slabs)
    marginal_rate = float(highest_slab.get("rate_per_kwh", 0.0)) if highest_slab else 0.0

    return {
        "city": city_tariff.get("city", city),
        "provider": provider,
        "consumption_kwh": round(units_total, 2),
        "fixed_charge_inr": round(fixed_charge, 2),
        "fixed_charge": round(fixed_charge, 2),
        "energy_charges_inr": energy_charges,
        "other_charges_inr": round(other_charges, 2),
        "estimated_total_inr": estimated_total,
        "effective_rate_inr": effective_rate,
        "slab": highest_slab,
        "rate": marginal_rate,
        "slab_breakdown": slab_breakdown,
        "is_approximate": len(missing_inputs) > 0,
        "missing_inputs": missing_inputs,
    }


def get_appliance_hours(appliance, billing_period=None):
    """Return daily usage hours for a given billing period, falling back to baseline hours."""
    if billing_period:
        monthly_map = appliance.get("monthly_daily_hours") or {}
        if billing_period in monthly_map:
            return float(monthly_map[billing_period]), True
    return float(appliance.get("daily_usage_hours", 0.0)), False


def calculate_appliance_breakdown(user, rate_curr, billing_period=None, prev_period=None):
    """
    Compute appliance-wise monthly consumption (kWh), estimated cost (INR),
    and month-over-month appliance change when period-specific hours are available.
    """
    appliances = user.get("appliances") or []
    breakdown = []
    top_appliance = None
    max_units = -1.0
    highest_growth_appliance = None
    max_growth_pct = -999.0

    for app_item in appliances:
        name = app_item.get("name", "Unknown Appliance")
        wattage = float(app_item.get("wattage", 0))
        hours_curr, is_period_specific = get_appliance_hours(app_item, billing_period)
        est_units = round((wattage * hours_curr * 30.0) / 1000.0, 2)
        est_cost = round(est_units * rate_curr, 2)

        prev_units = None
        pct_change = None
        if prev_period:
            hours_prev, _ = get_appliance_hours(app_item, prev_period)
            prev_units = round((wattage * hours_prev * 30.0) / 1000.0, 2)
            if prev_units > 0:
                pct_change = round(((est_units - prev_units) / prev_units) * 100.0, 1)
            elif est_units > 0:
                pct_change = 100.0
            else:
                pct_change = 0.0

            if pct_change > max_growth_pct:
                max_growth_pct = pct_change
                highest_growth_appliance = {
                    "name": name,
                    "prev_kwh": prev_units,
                    "curr_kwh": est_units,
                    "pct_change": pct_change,
                }

        breakdown.append({
            "name": name,
            "wattage": int(wattage) if wattage.is_integer() else wattage,
            "daily_usage_hours": hours_curr,
            "baseline_daily_hours": float(app_item.get("daily_usage_hours", 0.0)),
            "is_period_specific": is_period_specific,
            "estimated_monthly_consumption_kwh": est_units,
            "estimated_monthly_cost_inr": est_cost,
            "prev_month_consumption_kwh": prev_units,
            "pct_change": pct_change,
        })

        if est_units > max_units:
            max_units = est_units
            top_appliance = name

    return {
        "appliances_breakdown": breakdown,
        "top_appliance_name": top_appliance,
        "max_appliance_units": round(max(0.0, max_units), 2),
        "highest_growth_appliance": highest_growth_appliance,
    }


def get_historical_weather_comparison(city, month_prev, month_curr, weather_data=None):
    """Retrieve historical monthly weather context for the two completed months."""
    if weather_data is None:
        weather_data = load_data("weather.json")

    city_weather = next(
        (w for w in weather_data if w.get("city", "").lower() == (city or "").lower()),
        None,
    )
    weather_prev = None
    weather_curr = None
    if city_weather:
        history = city_weather.get("history") or []
        weather_prev = next((h for h in history if h.get("month") == month_prev), None)
        weather_curr = next((h for h in history if h.get("month") == month_curr), None)

    temp_delta = 0.0
    humidity_delta = 0.0
    cond_prev = "Unknown"
    cond_curr = "Unknown"

    if weather_prev and weather_curr:
        temp_delta = float(weather_curr.get("avg_temp_c", 0.0)) - float(weather_prev.get("avg_temp_c", 0.0))
        humidity_delta = float(weather_curr.get("humidity_pct", 0)) - float(weather_prev.get("humidity_pct", 0))
        cond_prev = weather_prev.get("weather_condition", "Unknown")
        cond_curr = weather_curr.get("weather_condition", "Unknown")

    return {
        "weather_prev": weather_prev,
        "weather_curr": weather_curr,
        "temp_delta": round(temp_delta, 2),
        "humidity_delta": round(humidity_delta, 2),
        "cond_prev": cond_prev,
        "cond_curr": cond_curr,
    }


def build_december_mtd_summary(partial_bills, city, tariff_data=None):
    """
    Build an explicitly labeled summary for the December 2026 partial month-to-date record
    and a transparent linear daily-average month-end projection.
    """
    if not partial_bills:
        return None

    dec_bill = partial_bills[-1]
    mtd_kwh = float(dec_bill.get("consumption_kwh", 0.0))
    days_elapsed = int(dec_bill.get("days_elapsed", 11) or 11)
    days_in_month = int(dec_bill.get("days_in_month", 31) or 31)
    as_of_date = dec_bill.get("as_of_date", "2026-12-11")

    daily_avg_kwh = round(mtd_kwh / days_elapsed, 2) if days_elapsed > 0 else 0.0
    projected_kwh = round((mtd_kwh / days_elapsed) * days_in_month, 1) if days_elapsed > 0 else 0.0

    mtd_tariff = calculate_tiered_tariff(city, mtd_kwh, tariff_data=tariff_data)
    projected_tariff = calculate_tiered_tariff(city, projected_kwh, tariff_data=tariff_data)

    return {
        "bill_id": dec_bill.get("bill_id"),
        "billing_period": dec_bill.get("billing_period", "December 2026"),
        "as_of_date": as_of_date,
        "days_elapsed": days_elapsed,
        "days_in_month": days_in_month,
        "is_partial": True,
        "is_estimated": True,
        "is_synthetic": bool(dec_bill.get("is_synthetic", True)),
        "payment_status": dec_bill.get("payment_status", "Estimated (Month-to-Date)"),
        "mtd_consumption_kwh": round(mtd_kwh, 2),
        "daily_avg_kwh": daily_avg_kwh,
        "mtd_estimated_bill_inr": mtd_tariff["estimated_total_inr"],
        "mtd_tariff_breakdown": mtd_tariff,
        "projected_month_end_kwh": projected_kwh,
        "projected_month_end_bill_inr": projected_tariff["estimated_total_inr"],
        "projected_tariff_breakdown": projected_tariff,
        "estimation_method": (
            f"Linear daily-average projection: ({mtd_kwh:.1f} kWh / {days_elapsed} elapsed days) "
            f"x {days_in_month} days = {projected_kwh:.1f} kWh, priced via {projected_tariff['provider']} slabs."
        ),
        "note": "Partial month-to-date demonstration data; excluded from completed month-over-month comparisons.",
    }


def load_alert_history(user_id=None):
    """Load persisted alert history, optionally filtered to a single household."""
    with _ALERT_LOCK:
        if not os.path.exists(ALERT_HISTORY_FILE):
            records = []
        else:
            try:
                with open(ALERT_HISTORY_FILE, "r", encoding="utf-8") as f:
                    records = json.load(f)
                if not isinstance(records, list):
                    records = []
            except Exception:
                records = []

    if user_id:
        return [r for r in records if r.get("user_id") == user_id]
    return records


def record_alert_event_if_new(event):
    """
    Append an alert event to alert_history.json unless an identical observation
    for the same household, comparison period, severity, and primary threshold already exists.
    """
    dedup_key = (
        event.get("user_id"),
        event.get("month_prev"),
        event.get("month_curr"),
        event.get("severity"),
        event.get("primary_threshold"),
    )
    with _ALERT_LOCK:
        if os.path.exists(ALERT_HISTORY_FILE):
            try:
                with open(ALERT_HISTORY_FILE, "r", encoding="utf-8") as f:
                    records = json.load(f)
                if not isinstance(records, list):
                    records = []
            except Exception:
                records = []
        else:
            records = []

        for existing in records:
            existing_key = (
                existing.get("user_id"),
                existing.get("month_prev"),
                existing.get("month_curr"),
                existing.get("severity"),
                existing.get("primary_threshold"),
            )
            if existing_key == dedup_key:
                return [r for r in records if r.get("user_id") == event.get("user_id")]

        records.insert(0, event)
        # Keep history lightweight (max 50 entries overall)
        records = records[:50]
        try:
            with open(ALERT_HISTORY_FILE, "w", encoding="utf-8") as f:
                json.dump(records, f, indent=2)
        except Exception as exc:
            print(f"Warning: could not persist alert_history.json: {exc}")

        return [r for r in records if r.get("user_id") == event.get("user_id")]


def build_deterministic_advisory(
    user,
    month_prev,
    month_curr,
    bill_prev,
    bill_curr,
    bill_change_val,
    bill_pct_change,
    unit_change_val,
    unit_pct_change,
    top_appliance_name,
    max_appliance_units,
    weather_calc,
    tariff_prev,
    tariff_curr,
):
    """Generate deterministic fallback explanation and 3 actionable recommendations."""
    city = user.get("display_city") or user.get("city", "Unknown")
    weather_prev = weather_calc.get("weather_prev")
    weather_curr = weather_calc.get("weather_curr")
    temp_delta = weather_calc.get("temp_delta", 0.0)
    cond_prev = weather_calc.get("cond_prev", "Unknown")
    cond_curr = weather_calc.get("cond_curr", "Unknown")

    direction = "increased" if bill_change_val >= 0 else "decreased"
    change_abs = abs(bill_change_val)
    prev_temp = weather_prev.get("avg_temp_c") if weather_prev else "N/A"
    curr_temp = weather_curr.get("avg_temp_c") if weather_curr else "N/A"

    explanation_blocks = [
        f"Hello {user.get('name')}! For the latest completed period ({month_curr}), your electricity bill {direction} by "
        f"₹{change_abs:,.2f} ({bill_pct_change:+.1f}%) compared to {month_prev}. Consumption moved from "
        f"{bill_prev.get('consumption_kwh')} kWh to {bill_curr.get('consumption_kwh')} kWh ({unit_change_val:+.1f} kWh, {unit_pct_change:+.1f}%).",

        f"Across your household appliances, {top_appliance_name} is the largest contributor at an estimated "
        f"{max_appliance_units:.1f} kWh/month. Managing its daily operating schedule offers the largest reduction lever.",

        f"Historical weather in {city} shifted from '{cond_prev}' ({prev_temp}°C) in {month_prev} to '{cond_curr}' ({curr_temp}°C) "
        f"in {month_curr} ({temp_delta:+.1f}°C), influencing heating/cooling demand. Under {tariff_curr['provider']}, "
        f"your highest active slab rate is ₹{tariff_curr['rate']:.2f}/kWh with a fixed charge of ₹{tariff_curr['fixed_charge_inr']:.2f}.",
    ]
    explanation = "\n\n".join(explanation_blocks)

    tips = []
    if top_appliance_name and "Air Conditioner" in top_appliance_name:
        tips.append("Set your Air Conditioner to 24–25°C paired with ceiling fans to circulate cooled air and trim compressor runtime.")
    elif top_appliance_name and "Heater" in top_appliance_name:
        tips.append("Reduce electric room heater hours by sealing window/door drafts and using a thermostat cutoff or timer.")
    elif top_appliance_name and "Refrigerator" in top_appliance_name:
        tips.append("Keep 3 inches of clearance behind the refrigerator coils and verify door gasket seals to reduce compressor cycling.")
    else:
        tips.append(f"Schedule and limit daily operating hours of your {top_appliance_name or 'primary appliance'} to curb peak kWh draw.")

    if temp_delta > 0:
        tips.append(f"With {city} warming by {temp_delta:+.1f}°C between {month_prev} and {month_curr}, close sun-facing curtains during midday hours.")
    elif temp_delta < 0:
        tips.append(f"With {city} cooling by {abs(temp_delta):.1f}°C in {month_curr}, rely on natural daytime warmth and targeted heating instead of continuous room heating.")
    else:
        tips.append("Use natural cross-ventilation during mild morning and evening hours to minimize continuous appliance runtime.")

    target_kwh = int(round(float(bill_curr.get("consumption_kwh", 200)) * 0.9))
    tips.append(
        f"Aim to reduce monthly consumption by ~10% (below {target_kwh} kWh) to minimize units billed in your top ₹{tariff_curr['rate']:.2f}/kWh tariff slab."
    )

    return explanation, tips


def build_chat_fallback_answer(question, context_bundle):
    """
    Deterministic household-specific fallback for the reactive chatbot when Ollama is unavailable.
    Uses only verified backend calculations.
    """
    q = (question or "").lower()
    user = context_bundle["user"]
    name = user.get("name", "User")
    city = user.get("display_city") or user.get("city", "your city")
    bc = context_bundle["bill_change"]
    appliances = context_bundle["appliances_breakdown"]
    sorted_apps = sorted(appliances, key=lambda a: a["estimated_monthly_consumption_kwh"], reverse=True)
    top_app = sorted_apps[0] if sorted_apps else None
    dec = context_bundle.get("december_mtd")
    live_weather = context_bundle.get("live_weather") or {}
    agent = context_bundle.get("agent") or {}
    tariff_curr = context_bundle.get("tariff_curr") or {}

    if any(k in q for k in ["weather", "temperature", "humidity", "rain", "forecast", "climate"]):
        if live_weather.get("available") and live_weather.get("current"):
            cur = live_weather["current"]
            return (
                f"Current live weather in {city} (updated {live_weather.get('last_updated')}): "
                f"{cur.get('temperature_c')}°C (feels like {cur.get('feels_like_c')}°C), "
                f"{cur.get('condition')}, humidity {cur.get('humidity_pct')}%, wind {cur.get('wind_speed_kmh')} km/h."
            )
        return (
            f"Live weather for {city} is currently unavailable ({live_weather.get('error', 'service unreachable')}). "
            f"For reference, historical {bc['month_curr']} weather was {context_bundle['weather_curr_text']}."
        )

    if any(k in q for k in ["alert", "agent", "anomaly", "monitor", "threshold", "spike"]):
        if agent.get("status") == "alert":
            return (
                f"The Energy Monitoring Agent raised a {agent.get('severity')} severity alert for {agent.get('month_prev')} → {agent.get('month_curr')}: "
                f"{agent.get('issue')} Main contributor: {agent.get('main_contributor')} ({agent.get('main_contributor_kwh')} kWh/mo). "
                f"Recommended action: {agent.get('recommended_action')}"
            )
        return (
            f"The Energy Monitoring Agent status for {name} ({bc['month_prev']} → {bc['month_curr']}) is Normal: "
            f"consumption changed by {bc['consumption_pct_change']:+.1f}% and bill by {bc['amount_pct_change']:+.1f}%, "
            f"both within the configured 15% household alert thresholds."
        )

    if any(k in q for k in ["december", "month-to-date", "mtd", "partial", "projected", "estimate"]):
        if dec:
            return (
                f"For {name}, December 2026 (as of {dec['as_of_date']}, {dec['days_elapsed']} of {dec['days_in_month']} days) "
                f"shows {dec['mtd_consumption_kwh']} kWh month-to-date ({dec['daily_avg_kwh']} kWh/day). "
                f"Using linear daily-average projection, estimated month-end usage is {dec['projected_month_end_kwh']} kWh "
                f"with an approximate tariff estimate of ₹{dec['projected_month_end_bill_inr']:,.2f}."
            )

    if any(k in q for k in ["cost", "appliance", "consume", "highest", "most", "breakdown", "device"]):
        if sorted_apps:
            summary_parts = [
                f"{a['name']}: {a['estimated_monthly_consumption_kwh']} kWh (est. ₹{a['estimated_monthly_cost_inr']:,.0f}/mo)"
                for a in sorted_apps[:4]
            ]
            return (
                f"For {name} in {bc['month_curr']}, {top_app['name']} consumes the most at {top_app['estimated_monthly_consumption_kwh']} kWh/month "
                f"(estimated ₹{top_app['estimated_monthly_cost_inr']:,.2f} at ₹{tariff_curr.get('rate', 0):.2f}/kWh). "
                f"Top appliances: " + "; ".join(summary_parts) + "."
            )

    if any(k in q for k in ["tip", "save", "reduce", "saving", "opportunity", "opportunities", "lower"]):
        tips = context_bundle.get("tips") or []
        if tips:
            return "Top energy-saving opportunities for " + name + ": " + " ".join(f"{i+1}) {t}" for i, t in enumerate(tips[:3]))

    if any(k in q for k in ["tariff", "slab", "rate", "fixed", "charge"]):
        return (
            f"Under {tariff_curr.get('provider', 'your utility')}, your {bc['month_curr']} usage ({bc['curr_kwh']} kWh) "
            f"reaches the ₹{tariff_curr.get('rate', 0):.2f}/kWh slab. Base slab energy charges are ₹{tariff_curr.get('energy_charges_inr', 0):,.2f} "
            f"plus ₹{tariff_curr.get('fixed_charge_inr', 0):,.2f} fixed charge = ₹{tariff_curr.get('estimated_total_inr', 0):,.2f} "
            f"(approximate; utility taxes/surcharges are not configured)."
        )

    # Default / bill comparison & why bill changed
    direction = "increased" if bc["amount_change_inr"] >= 0 else "decreased"
    return (
        f"For {name} ({city}), your latest completed bill in {bc['month_curr']} was ₹{bc['curr_amount']:,.2f} ({bc['curr_kwh']} kWh), "
        f"which {direction} by ₹{abs(bc['amount_change_inr']):,.2f} ({bc['amount_pct_change']:+.1f}%) compared to {bc['month_prev']} "
        f"(₹{bc['prev_amount']:,.2f}, {bc['prev_kwh']} kWh). The main consuming appliance is {bc['top_consuming_appliance']} "
        f"({bc['top_appliance_monthly_kwh']} kWh/mo), and historical weather shifted by {bc['weather_temp_delta_c']:+.1f}°C."
    )
