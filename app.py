from datetime import datetime, timezone, timedelta
from flask import Flask, Response, jsonify, render_template, request
from dotenv import load_dotenv
import requests

from services.weather_service import fetch_live_weather
from services.llm_service import generate_with_ollama, extract_combined_response
from services.energy_engine import (
    AGENT_THRESHOLDS,
    build_chat_fallback_answer,
    build_december_mtd_summary,
    build_deterministic_advisory,
    calculate_appliance_breakdown,
    calculate_tiered_tariff,
    get_historical_weather_comparison,
    get_latest_two_completed_months,
    load_alert_history,
    load_data,
    record_alert_event_if_new,
    split_user_bills,
)
from services.report_service import generate_household_pdf_report

load_dotenv()

app = Flask(__name__)

IST = timezone(timedelta(hours=5, minutes=30))

# In-memory caches for computed analysis and agent outputs
ANALYSIS_CACHE = {}
AGENT_CACHE = {}


def get_user_or_none(user_id):
    users = load_data("users.json")
    return next((u for u in users if u.get("user_id") == user_id), None)


def perform_analysis(user_id, quick=False):
    """
    Compute deterministic energy metrics, tariff breakdown, appliance usage,
    historical weather context, December MTD estimates, and optional Llama 3.1 advisory.
    """
    user = get_user_or_none(user_id)
    if not user:
        raise LookupError(f"User with ID {user_id} not found.")

    bills = load_data("bills.json")
    tariff_data = load_data("tariff.json")
    weather_data = load_data("weather.json")

    city = user.get("city", "Unknown")
    display_city = user.get("display_city") or city
    user_bills = [b for b in bills if b.get("user_id") == user_id]

    completed_bills, partial_bills = split_user_bills(user_bills)
    month_prev, month_curr = get_latest_two_completed_months(completed_bills)

    if not month_prev or not month_curr:
        raise ValueError("Not enough completed billing records found for this user.")

    bill_prev = next((b for b in completed_bills if b.get("billing_period") == month_prev), None)
    bill_curr = next((b for b in completed_bills if b.get("billing_period") == month_curr), None)

    if not bill_prev or not bill_curr:
        raise ValueError(f"Completed billing records for {month_prev} or {month_curr} were not found.")

    prev_kwh = float(bill_prev.get("consumption_kwh", 0.0))
    curr_kwh = float(bill_curr.get("consumption_kwh", 0.0))
    prev_amount = float(bill_prev.get("amount_inr", 0.0))
    curr_amount = float(bill_curr.get("amount_inr", 0.0))

    bill_change_val = curr_amount - prev_amount
    unit_change_val = curr_kwh - prev_kwh
    bill_pct_change = ((bill_change_val / prev_amount) * 100.0) if prev_amount > 0 else 0.0
    unit_pct_change = ((unit_change_val / prev_kwh) * 100.0) if prev_kwh > 0 else 0.0

    # Tiered tariff calculations (separate from supplied synthetic bill records)
    tariff_prev = calculate_tiered_tariff(city, prev_kwh, tariff_data=tariff_data)
    tariff_curr = calculate_tiered_tariff(city, curr_kwh, tariff_data=tariff_data)

    # Appliance breakdown for latest completed month vs previous completed month
    appliance_calc = calculate_appliance_breakdown(
        user,
        rate_curr=tariff_curr["rate"],
        billing_period=month_curr,
        prev_period=month_prev,
    )
    appliances_breakdown = appliance_calc["appliances_breakdown"]
    top_appliance_name = appliance_calc["top_appliance_name"]
    max_appliance_units = appliance_calc["max_appliance_units"]

    # Historical monthly weather context (strictly separate from live weather)
    weather_calc = get_historical_weather_comparison(city, month_prev, month_curr, weather_data=weather_data)

    # December 2026 Month-to-Date partial record & linear projection
    december_mtd = build_december_mtd_summary(partial_bills, city, tariff_data=tariff_data)

    bill_change_data = {
        "amount_change_inr": round(bill_change_val, 2),
        "consumption_change_kwh": round(unit_change_val, 2),
        "amount_pct_change": round(bill_pct_change, 2),
        "consumption_pct_change": round(unit_pct_change, 2),
        "curr_amount": round(curr_amount, 2),
        "prev_amount": round(prev_amount, 2),
        "curr_kwh": round(curr_kwh, 2),
        "prev_kwh": round(prev_kwh, 2),
        "top_consuming_appliance": top_appliance_name,
        "top_appliance_monthly_kwh": round(max_appliance_units, 2),
        "weather_temp_delta_c": weather_calc["temp_delta"],
        "weather_humidity_delta_pct": weather_calc["humidity_delta"],
        "tariff_provider": tariff_curr["provider"],
        "tariff_slab_rate_april": tariff_prev["rate"],
        "tariff_slab_rate_may": tariff_curr["rate"],
        "tariff_slab_rate_prev": tariff_prev["rate"],
        "tariff_slab_rate_curr": tariff_curr["rate"],
        "slab_crossed": tariff_prev["slab"] != tariff_curr["slab"],
        "month_prev": month_prev,
        "month_curr": month_curr,
    }

    weather_info = {
        "city": city,
        "display_city": display_city,
        "april": weather_calc["weather_prev"],  # Preserved for backward compatibility
        "may": weather_calc["weather_curr"],    # Preserved for backward compatibility
        "prev": weather_calc["weather_prev"],
        "curr": weather_calc["weather_curr"],
        "temp_delta_c": weather_calc["temp_delta"],
        "humidity_delta_pct": weather_calc["humidity_delta"],
    }

    tariff_analysis = {
        "provider": tariff_curr["provider"],
        "billing_period": month_curr,
        "consumption_kwh": tariff_curr["consumption_kwh"],
        "energy_charges_inr": tariff_curr["energy_charges_inr"],
        "fixed_charge_inr": tariff_curr["fixed_charge_inr"],
        "other_charges_inr": tariff_curr["other_charges_inr"],
        "estimated_total_inr": tariff_curr["estimated_total_inr"],
        "effective_rate_inr": tariff_curr["effective_rate_inr"],
        "highest_slab_rate_inr": tariff_curr["rate"],
        "slab_breakdown": tariff_curr["slab_breakdown"],
        "supplied_bill_inr": round(curr_amount, 2),
        "is_approximate": tariff_curr["is_approximate"],
        "missing_inputs": tariff_curr["missing_inputs"],
        "previous_period_estimate_inr": tariff_prev["estimated_total_inr"],
        "slab_crossed": tariff_prev["slab"] != tariff_curr["slab"],
    }

    explanation = ""
    tips = []
    ai_source = "none"
    llm_available = False

    if not quick:
        weather_prev = weather_calc["weather_prev"]
        weather_curr = weather_calc["weather_curr"]
        combined_prompt = (
            f"You are an expert Home Energy Advisor.\n"
            f"Analyze the household electricity data below (synthetic demonstration profile).\n"
            f"Do not invent any numbers; rely strictly on the provided values.\n\n"
            f"User: {user.get('name')} ({display_city})\n"
            f"Previous Completed Month ({month_prev}): Bill ₹{curr_amount if False else prev_amount:.2f}, Units {prev_kwh:.1f} kWh\n"
            f"Latest Completed Month ({month_curr}): Bill ₹{curr_amount:.2f}, Units {curr_kwh:.1f} kWh\n"
            f"Change: {unit_change_val:+.1f} kWh ({unit_pct_change:+.1f}%), Bill {bill_change_val:+.2f} INR ({bill_pct_change:+.1f}%)\n"
            f"Highest Consuming Appliance: {top_appliance_name} ({max_appliance_units:.1f} kWh/month)\n"
            f"Historical Monthly Weather: {month_prev} {weather_prev.get('avg_temp_c') if weather_prev else 'N/A'}°C "
            f"vs {month_curr} {weather_curr.get('avg_temp_c') if weather_curr else 'N/A'}°C\n"
            f"Tariff Provider: {tariff_curr['provider']}, Highest Active Slab: ₹{tariff_curr['rate']:.2f}/kWh\n\n"
            f"Return ONLY valid JSON with no markdown or extra text:\n"
            f'{{"explanation": "Explain the bill change in 2-3 concise sentences.", '
            f'"tips": ["Tip 1", "Tip 2", "Tip 3"]}}'
        )

        try:
            response_text = generate_with_ollama(combined_prompt, response_format="json")
            parsed_data = extract_combined_response(response_text)
            if parsed_data:
                explanation = (parsed_data.get("explanation") or "").strip()
                raw_tips = parsed_data.get("tips")
                if isinstance(raw_tips, list):
                    tips = [str(t).strip() for t in raw_tips if str(t).strip()][:3]
                if explanation and len(tips) >= 3:
                    ai_source = "ollama"
                    llm_available = True
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout, requests.exceptions.RequestException) as exc:
            print(f"[Analyze] Ollama unavailable, using deterministic fallback: {exc}")
        except Exception as exc:
            print(f"[Analyze] Unexpected error calling Ollama, using deterministic fallback: {exc}")

        if not explanation or len(tips) < 3:
            fallback_expl, fallback_tips = build_deterministic_advisory(
                user=user,
                month_prev=month_prev,
                month_curr=month_curr,
                bill_prev=bill_prev,
                bill_curr=bill_curr,
                bill_change_val=bill_change_val,
                bill_pct_change=bill_pct_change,
                unit_change_val=unit_change_val,
                unit_pct_change=unit_pct_change,
                top_appliance_name=top_appliance_name,
                max_appliance_units=max_appliance_units,
                weather_calc=weather_calc,
                tariff_prev=tariff_prev,
                tariff_curr=tariff_curr,
            )
            if not explanation:
                explanation = fallback_expl
            if len(tips) < 3:
                for t in fallback_tips:
                    if len(tips) < 3 and t not in tips:
                        tips.append(t)
            if ai_source != "ollama":
                ai_source = "deterministic_fallback"

    response_data = {
        "user": user,
        "is_synthetic_demo": True,
        "bills": completed_bills,
        "completed_bills": completed_bills,
        "december_mtd": december_mtd,
        "weather": weather_info,
        "appliances_breakdown": appliances_breakdown,
        "bill_change": bill_change_data,
        "tariff_analysis": tariff_analysis,
        "explanation": explanation,
        "tips": tips,
        "ai_source": ai_source,
        "llm_available": llm_available,
    }

    if not quick:
        ANALYSIS_CACHE[user_id] = response_data

    return response_data


def run_energy_monitoring_agent(user_id, force_refresh=False):
    """
    Deterministic threshold-based Energy Monitoring Agent.
    Pipeline: DETECTION -> REASONING -> DECISION -> ALERT.
    Invokes Ollama only when an anomaly is detected to enhance natural-language explanation.
    """
    if not force_refresh and user_id in AGENT_CACHE:
        cached = dict(AGENT_CACHE[user_id])
        cached["alert_history"] = load_alert_history(user_id=user_id)
        return cached

    user = get_user_or_none(user_id)
    if not user:
        raise LookupError(f"User with ID {user_id} not found.")

    bills = load_data("bills.json")
    tariff_data = load_data("tariff.json")
    user_bills = [b for b in bills if b.get("user_id") == user_id]
    completed_bills, _ = split_user_bills(user_bills)
    month_prev, month_curr = get_latest_two_completed_months(completed_bills)

    if not month_prev or not month_curr:
        return {
            "status": "ok",
            "anomaly_detected": False,
            "severity": "Normal",
            "message": "Not enough completed billing data for monitoring.",
            "alert_history": load_alert_history(user_id=user_id),
        }

    bill_prev = next((b for b in completed_bills if b.get("billing_period") == month_prev), None)
    bill_curr = next((b for b in completed_bills if b.get("billing_period") == month_curr), None)

    prev_kwh = float(bill_prev.get("consumption_kwh", 0.0))
    curr_kwh = float(bill_curr.get("consumption_kwh", 0.0))
    prev_amount = float(bill_prev.get("amount_inr", 0.0))
    curr_amount = float(bill_curr.get("amount_inr", 0.0))

    consumption_change_kwh = curr_kwh - prev_kwh
    consumption_pct_change = ((consumption_change_kwh / prev_kwh) * 100.0) if prev_kwh > 0 else 0.0

    bill_change_inr = curr_amount - prev_amount
    bill_pct_change = ((bill_change_inr / prev_amount) * 100.0) if prev_amount > 0 else 0.0

    city = user.get("city", "Unknown")
    tariff_curr = calculate_tiered_tariff(city, curr_kwh, tariff_data=tariff_data)

    appliance_calc = calculate_appliance_breakdown(
        user,
        rate_curr=tariff_curr["rate"],
        billing_period=month_curr,
        prev_period=month_prev,
    )
    appliances_breakdown = appliance_calc["appliances_breakdown"]
    top_appliance = appliance_calc["top_appliance_name"]
    top_appliance_kwh = appliance_calc["max_appliance_units"]

    # --- DETECTION: Evaluate configured prototype thresholds ---
    crossed_thresholds = []
    crossed_labels = []

    if consumption_pct_change >= AGENT_THRESHOLDS["consumption_pct_increase"]:
        crossed_thresholds.append({
            "type": "consumption_increase",
            "label": f"Household Consumption >= {AGENT_THRESHOLDS['consumption_pct_increase']:.0f}%",
            "description": (
                f"Household consumption increased by {consumption_pct_change:.1f}% "
                f"({consumption_change_kwh:+.1f} kWh) from {month_prev} to {month_curr}."
            ),
            "pct_change": round(consumption_pct_change, 1),
            "threshold_pct": AGENT_THRESHOLDS["consumption_pct_increase"],
        })
        crossed_labels.append(f"Consumption +{consumption_pct_change:.1f}% (>=15%)")

    if bill_pct_change >= AGENT_THRESHOLDS["bill_pct_increase"]:
        crossed_thresholds.append({
            "type": "bill_increase",
            "label": f"Electricity Bill >= {AGENT_THRESHOLDS['bill_pct_increase']:.0f}%",
            "description": (
                f"Bill amount increased by {bill_pct_change:.1f}% "
                f"(₹{bill_change_inr:+.0f}) from {month_prev} to {month_curr}."
            ),
            "pct_change": round(bill_pct_change, 1),
            "threshold_pct": AGENT_THRESHOLDS["bill_pct_increase"],
        })
        crossed_labels.append(f"Bill +{bill_pct_change:.1f}% (>=15%)")

    flagged_appliances = [
        app for app in appliances_breakdown
        if app.get("pct_change") is not None and app["pct_change"] >= AGENT_THRESHOLDS["appliance_pct_increase"]
    ]
    flagged_appliances.sort(key=lambda a: a.get("pct_change", 0), reverse=True)

    if flagged_appliances:
        lead_app = flagged_appliances[0]
        crossed_thresholds.append({
            "type": "appliance_increase",
            "label": f"Appliance Usage >= {AGENT_THRESHOLDS['appliance_pct_increase']:.0f}%",
            "description": (
                f"{lead_app['name']} usage surged by {lead_app['pct_change']:+.1f}% "
                f"({lead_app['prev_month_consumption_kwh']:.1f} -> {lead_app['estimated_monthly_consumption_kwh']:.1f} kWh)."
            ),
            "pct_change": round(lead_app["pct_change"], 1),
            "appliance": lead_app["name"],
            "threshold_pct": AGENT_THRESHOLDS["appliance_pct_increase"],
        })
        crossed_labels.append(f"{lead_app['name']} +{lead_app['pct_change']:.1f}% (>=20%)")

    observed_at = datetime.now(IST).strftime("%Y-%m-%d %H:%M IST")
    severity_rules = (
        "Normal: all metrics below thresholds (<15% household consumption/bill, <20% appliance). "
        "Moderate: threshold crossed with household consumption & bill changes <25%. "
        "High: household consumption or bill increase >=25%."
    )

    # --- DECISION: No anomaly ---
    if not crossed_thresholds:
        result = {
            "status": "ok",
            "anomaly_detected": False,
            "severity": "Normal",
            "severity_rule_summary": severity_rules,
            "pipeline": ["DETECTION", "REASONING", "DECISION"],
            "month_prev": month_prev,
            "month_curr": month_curr,
            "observation_date": observed_at,
            "consumption_pct_change": round(consumption_pct_change, 1),
            "bill_pct_change": round(bill_pct_change, 1),
            "crossed_thresholds": [],
            "crossed_threshold_labels": [],
            "main_contributor": top_appliance,
            "main_contributor_kwh": round(top_appliance_kwh, 1),
            "message": f"No anomaly detected for {month_prev} -> {month_curr}. Consumption ({consumption_pct_change:+.1f}%) and bill ({bill_pct_change:+.1f}%) are within configured thresholds.",
            "recommended_action": "Continue current usage schedule; no corrective intervention needed.",
            "llm_used": False,
            "alert_history": load_alert_history(user_id=user_id),
        }
        AGENT_CACHE[user_id] = result
        return result

    # --- REASONING & SEVERITY CLASSIFICATION ---
    if consumption_pct_change >= 25.0 or bill_pct_change >= 25.0:
        severity = "High"
    else:
        severity = "Moderate"

    # Prefer the top surging appliance if one crossed 20%, otherwise highest overall consumer
    if flagged_appliances:
        contributor_name = flagged_appliances[0]["name"]
        contributor_kwh = flagged_appliances[0]["estimated_monthly_consumption_kwh"]
    else:
        contributor_name = top_appliance
        contributor_kwh = top_appliance_kwh

    primary_alert = max(
        crossed_thresholds,
        key=lambda a: (0 if a["type"] == "appliance_increase" else 1, a.get("pct_change", 0)),
    )

    deterministic_action = (
        f"Audit {contributor_name} daily operating hours ({contributor_kwh:.1f} kWh/mo estimated) "
        f"and shift usage away from peak demand periods."
    )

    alert_result = {
        "status": "alert",
        "anomaly_detected": True,
        "severity": severity,
        "severity_rule_summary": severity_rules,
        "pipeline": ["DETECTION", "REASONING", "DECISION", "ALERT"],
        "month_prev": month_prev,
        "month_curr": month_curr,
        "observation_date": observed_at,
        "threshold_crossed": ", ".join(crossed_labels),
        "crossed_thresholds": crossed_thresholds,
        "crossed_threshold_labels": crossed_labels,
        "issue": primary_alert["description"],
        "main_contributor": contributor_name,
        "main_contributor_kwh": round(contributor_kwh, 1),
        "consumption_pct_change": round(consumption_pct_change, 1),
        "bill_pct_change": round(bill_pct_change, 1),
        "recommended_action": deterministic_action,
        "all_alerts": crossed_thresholds,
        "llm_used": False,
    }

    # --- Optional LLM Enhancement (only when anomaly detected) ---
    try:
        agent_prompt = (
            f"You are an energy monitoring agent. Summarize this anomaly concisely in 2 plain sentences "
            f"(no markdown, no invented numbers):\n"
            f"Household: {user.get('name')} ({user.get('display_city') or city}). "
            f"Period: {month_prev} -> {month_curr}. Severity: {severity}. "
            f"Consumption change: {consumption_pct_change:+.1f}%, Bill change: {bill_pct_change:+.1f}%. "
            f"Main contributor: {contributor_name} ({contributor_kwh:.1f} kWh/mo). "
            f"Thresholds crossed: {', '.join(crossed_labels)}. "
            f"Give one clear action to reduce usage."
        )
        llm_response = generate_with_ollama(agent_prompt)
        if llm_response and llm_response.strip():
            alert_result["llm_insight"] = llm_response.strip()
            alert_result["llm_used"] = True
    except Exception as exc:
        print(f"[Agent] Ollama unavailable for alert enhancement, using deterministic insight: {exc}")

    # Persist deduplicated alert history event for this household and comparison period
    history_event = {
        "user_id": user_id,
        "household_name": user.get("name"),
        "month_prev": month_prev,
        "month_curr": month_curr,
        "severity": severity,
        "primary_threshold": primary_alert["type"],
        "thresholds_crossed": crossed_labels,
        "consumption_pct_change": round(consumption_pct_change, 1),
        "bill_pct_change": round(bill_pct_change, 1),
        "main_contributor": contributor_name,
        "issue": primary_alert["description"],
        "recommended_action": deterministic_action,
        "observed_at": observed_at,
    }
    alert_result["alert_history"] = record_alert_event_if_new(history_event)
    AGENT_CACHE[user_id] = alert_result

    return alert_result


# --- Routes ---

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/users", methods=["GET"])
def get_users():
    try:
        users = load_data("users.json")
        return jsonify(users)
    except Exception as exc:
        return jsonify({"error": f"Failed to retrieve users: {str(exc)}"}), 500


@app.route("/api/weather/<user_id>", methods=["GET"])
def get_live_weather(user_id):
    user = get_user_or_none(user_id)
    if not user:
        return jsonify({"error": f"User with ID {user_id} not found."}), 404

    force_refresh = request.args.get("refresh", "false").lower() == "true"
    city = user.get("city", "")
    weather_payload = fetch_live_weather(city, force_refresh=force_refresh)
    weather_payload["user_id"] = user_id
    return jsonify(weather_payload), 200


@app.route("/api/analyze/<user_id>", methods=["GET"])
def analyze_energy(user_id):
    try:
        quick = request.args.get("quick", "false").lower() == "true"
        refresh = request.args.get("refresh", "false").lower() == "true"

        if not quick and not refresh and user_id in ANALYSIS_CACHE:
            return jsonify(ANALYSIS_CACHE[user_id])

        data = perform_analysis(user_id, quick=quick)
        return jsonify(data)
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": f"An error occurred during energy analysis: {str(exc)}"}), 500


@app.route("/api/agent/<user_id>", methods=["GET"])
def energy_monitoring_agent(user_id):
    try:
        force_refresh = request.args.get("refresh", "false").lower() == "true"
        result = run_energy_monitoring_agent(user_id, force_refresh=force_refresh)
        return jsonify(result)
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"status": "error", "message": f"Agent error: {str(exc)}"}), 500


@app.route("/api/chat", methods=["POST"])
def chat():
    """
    Reactive household-specific chatbot powered by Llama 3.1 with deterministic fallback.
    Receives concise backend-computed metrics rather than raw JSON tables.
    """
    try:
        data = request.get_json(silent=True) or {}
        user_id = (data.get("user_id") or "").strip()
        question = (data.get("question") or "").strip()

        if not user_id or not question:
            return jsonify({"error": "Missing user_id or question."}), 400
        if len(question) > 600:
            return jsonify({"error": "Question exceeds 600 characters."}), 400

        user = get_user_or_none(user_id)
        if not user:
            return jsonify({"error": f"User with ID {user_id} not found."}), 404

        # Reuse cached analysis if present; otherwise run quick deterministic analysis
        analysis = ANALYSIS_CACHE.get(user_id) or perform_analysis(user_id, quick=True)
        bc = analysis["bill_change"]
        dec = analysis.get("december_mtd")
        tariff_curr = analysis["tariff_analysis"]
        appliances = analysis["appliances_breakdown"]
        weather_hist = analysis["weather"]
        live_weather = fetch_live_weather(user.get("city", ""))
        agent = AGENT_CACHE.get(user_id) or run_energy_monitoring_agent(user_id)

        # Ensure deterministic tips are available for fallback even when quick=True
        tips = analysis.get("tips") or []
        if not tips:
            _, tips = build_deterministic_advisory(
                user=user,
                month_prev=bc["month_prev"],
                month_curr=bc["month_curr"],
                bill_prev={"consumption_kwh": bc["prev_kwh"], "amount_inr": bc["prev_amount"]},
                bill_curr={"consumption_kwh": bc["curr_kwh"], "amount_inr": bc["curr_amount"]},
                bill_change_val=bc["amount_change_inr"],
                bill_pct_change=bc["amount_pct_change"],
                unit_change_val=bc["consumption_change_kwh"],
                unit_pct_change=bc["consumption_pct_change"],
                top_appliance_name=bc["top_consuming_appliance"],
                max_appliance_units=bc["top_appliance_monthly_kwh"],
                weather_calc={
                    "weather_prev": weather_hist.get("prev"),
                    "weather_curr": weather_hist.get("curr"),
                    "temp_delta": weather_hist.get("temp_delta_c", 0.0),
                    "cond_prev": (weather_hist.get("prev") or {}).get("weather_condition", "Unknown"),
                    "cond_curr": (weather_hist.get("curr") or {}).get("weather_condition", "Unknown"),
                },
                tariff_prev={"rate": bc["tariff_slab_rate_prev"], "fixed_charge_inr": tariff_curr["fixed_charge_inr"]},
                tariff_curr={"provider": tariff_curr["provider"], "rate": tariff_curr["highest_slab_rate_inr"], "fixed_charge_inr": tariff_curr["fixed_charge_inr"]},
            )

        wp = weather_hist.get("prev") or {}
        wc = weather_hist.get("curr") or {}
        weather_curr_text = f"{wc.get('avg_temp_c', 'N/A')}°C, {wc.get('humidity_pct', 'N/A')}% ({wc.get('weather_condition', 'N/A')})"

        appliance_summary = "; ".join(
            f"{a['name']}: {a['estimated_monthly_consumption_kwh']} kWh (est. ₹{a['estimated_monthly_cost_inr']:.0f})"
            for a in sorted(appliances, key=lambda x: x["estimated_monthly_consumption_kwh"], reverse=True)
        )

        if live_weather.get("available") and live_weather.get("current"):
            lc = live_weather["current"]
            live_weather_line = (
                f"{lc.get('temperature_c')}°C (feels like {lc.get('feels_like_c')}°C), {lc.get('condition')}, "
                f"humidity {lc.get('humidity_pct')}%, wind {lc.get('wind_speed_kmh')} km/h (updated {live_weather.get('last_updated')})"
            )
        else:
            live_weather_line = f"Unavailable ({live_weather.get('error', 'offline')})"

        dec_line = (
            f"Dec 2026 MTD (as of {dec['as_of_date']}, {dec['days_elapsed']}/{dec['days_in_month']} days): "
            f"{dec['mtd_consumption_kwh']} kWh ({dec['daily_avg_kwh']} kWh/day); projected month-end "
            f"{dec['projected_month_end_kwh']} kWh, approx tariff est. ₹{dec['projected_month_end_bill_inr']:.2f}."
            if dec
            else "No partial-month data."
        )

        agent_line = (
            f"ALERT ({agent.get('severity')}): {agent.get('issue')} Contributor: {agent.get('main_contributor')}."
            if agent.get("status") == "alert"
            else f"Normal: {agent.get('message')}"
        )

        context_prompt = (
            f"You are EnergyAdvisor, a reactive home energy assistant. Answer ONLY using the verified figures below; "
            f"never invent consumption kWh or bill INR values. Keep answers concise (2-4 sentences).\n\n"
            f"Household: {user.get('name')} in {user.get('display_city') or user.get('city')} (Synthetic Demo Profile)\n"
            f"Completed Comparison ({bc['month_prev']} -> {bc['month_curr']}): "
            f"{bc['prev_kwh']} kWh (₹{bc['prev_amount']:.2f}) -> {bc['curr_kwh']} kWh (₹{bc['curr_amount']:.2f}); "
            f"Change: {bc['consumption_pct_change']:+.1f}% kWh, {bc['amount_pct_change']:+.1f}% bill.\n"
            f"{dec_line}\n"
            f"Appliances ({bc['month_curr']}): {appliance_summary}\n"
            f"Tariff ({tariff_curr['provider']}): Energy ₹{tariff_curr['energy_charges_inr']:.2f} + Fixed ₹{tariff_curr['fixed_charge_inr']:.2f} = "
            f"Est. ₹{tariff_curr['estimated_total_inr']:.2f} (top slab ₹{tariff_curr['highest_slab_rate_inr']:.2f}/kWh).\n"
            f"Historical Monthly Weather: {bc['month_prev']} {wp.get('avg_temp_c', 'N/A')}°C -> {bc['month_curr']} {weather_curr_text}.\n"
            f"Live Weather Now: {live_weather_line}\n"
            f"Monitoring Agent: {agent_line}\n\n"
            f"User Question: {question}"
        )

        context_bundle = {
            "user": user,
            "bill_change": bc,
            "appliances_breakdown": appliances,
            "december_mtd": dec,
            "live_weather": live_weather,
            "agent": agent,
            "tariff_curr": {**tariff_curr, "rate": tariff_curr["highest_slab_rate_inr"]},
            "weather_curr_text": weather_curr_text,
            "tips": tips,
        }

        try:
            answer = generate_with_ollama(context_prompt)
            if answer and answer.strip():
                return jsonify({
                    "answer": answer.strip(),
                    "ai_source": "ollama",
                    "llm_available": True,
                })
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout, requests.exceptions.RequestException) as exc:
            print(f"[Chat] Ollama unavailable, using deterministic fallback: {exc}")
        except Exception as exc:
            print(f"[Chat] Unexpected error calling Ollama, using deterministic fallback: {exc}")

        fallback_answer = build_chat_fallback_answer(question, context_bundle)
        return jsonify({
            "answer": fallback_answer,
            "ai_source": "deterministic_fallback",
            "llm_available": False,
        })

    except Exception as exc:
        return jsonify({"error": f"An error occurred during chat: {str(exc)}"}), 500


@app.route("/api/report/<user_id>/pdf", methods=["GET"])
def download_household_pdf(user_id):
    """Generate and return a downloadable single-household PDF energy report."""
    user = get_user_or_none(user_id)
    if not user:
        return jsonify({"error": f"User with ID {user_id} not found."}), 404

    try:
        analysis_data = ANALYSIS_CACHE.get(user_id) or perform_analysis(user_id, quick=False)
        agent_data = AGENT_CACHE.get(user_id) or run_energy_monitoring_agent(user_id)
        live_weather_data = fetch_live_weather(user.get("city", ""))

        pdf_bytes = generate_household_pdf_report(analysis_data, agent_data, live_weather_data)
        safe_name = "".join(c for c in user.get("name", "Household") if c.isalnum()) or "Household"
        filename = f"EnergyAdvisor_{safe_name}_Report.pdf"

        return Response(
            pdf_bytes,
            mimetype="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store",
            },
        )
    except Exception as exc:
        return jsonify({"error": f"Failed to generate PDF report: {str(exc)}"}), 500


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
