import os
import json
import requests
from flask import Flask, jsonify, render_template, request
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Initialize the Flask application
app = Flask(__name__)

# Load dataset tables once during application startup
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')

def load_data_file(filename):
    """
    Helper function to load data from JSON files located in the data directory.
    Returns the parsed JSON data, or an empty list if there's an error.
    """
    filepath = os.path.join(DATA_DIR, filename)
    try:
        if os.path.exists(filepath):
            with open(filepath, 'r', encoding='utf-8') as f:
                return json.load(f)
        else:
            print(f"Error: {filepath} does not exist.")
            return []
    except Exception as e:
        print(f"Error reading {filename}: {e}")
        return []

# Preloaded dataset caches
USERS_DATA = load_data_file('users.json')
BILLS_DATA = load_data_file('bills.json')
WEATHER_DATA = load_data_file('weather.json')
TARIFF_DATA = load_data_file('tariff.json')

# Cache for final analysis results
ANALYSIS_CACHE = {}

# Fine-grained calculation caches
APPLIANCE_CALCS_CACHE = {}
WEATHER_CALCS_CACHE = {}
TARIFF_CALCS_CACHE = {}

# --- Reusable helper function to generate response using Ollama local API ---

def generate_with_ollama(prompt, format=None):
    """
    Helper function to generate response using Ollama local API with llama3.1:latest.
    """
    print("Generating response using Ollama...")
    url = "http://127.0.0.1:11434/api/generate"
    payload = {
        "model": "llama3.1:latest",
        "prompt": prompt,
        "stream": False
    }
    if format:
        payload["format"] = format
    
    response = requests.post(url, json=payload, timeout=(0.5, 120.0))
    response.raise_for_status()
    response_json = response.json()
    response_text = response_json.get("response", "")
    print("Raw Ollama response:")
    print(response_text)
    print("Ollama response received successfully")
    return response_text

def extract_combined_response(response_text):
    """
    Safely extract the explanation and tips from the combined Ollama response.
    """
    if not response_text:
        return None
    
    start_idx = response_text.find('{')
    end_idx = response_text.rfind('}')
    
    if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
        json_str = response_text[start_idx:end_idx + 1]
        try:
            data = json.loads(json_str)
            if isinstance(data, dict) and "explanation" in data and "tips" in data:
                return data
        except json.JSONDecodeError as e:
            print(f"JSONDecodeError parsing response substring: {e}")
            
    try:
        data = json.loads(response_text.strip())
        if isinstance(data, dict) and "explanation" in data and "tips" in data:
            return data
    except json.JSONDecodeError as e:
        print(f"JSONDecodeError parsing entire response: {e}")
        
    return None



# --- Helper Functions ---

def load_data(filename):
    """
    Helper function to load data from JSON files located in the data directory.
    Returns the preloaded memory data to avoid repeated disk reads.
    """
    if filename == 'users.json':
        return USERS_DATA
    elif filename == 'bills.json':
        return BILLS_DATA
    elif filename == 'weather.json':
        return WEATHER_DATA
    elif filename == 'tariff.json':
        return TARIFF_DATA
    return load_data_file(filename)


def get_highest_slab_reached(consumption_kwh, slabs):
    """
    Helper to identify the highest tariff slab reached based on monthly consumption in kWh.
    """
    if not slabs:
        return None
    highest_slab = None
    for slab in slabs:
        min_val = slab.get("min_kwh", 0)
        # If consumption is at or above the slab's minimum, it has reached/passed this slab
        if consumption_kwh >= min_val:
            highest_slab = slab
    return highest_slab


def get_tariff_calculations(city, consumption_kwh):
    """
    Resolves the tariff information and highest slab rate reached for a city and consumption level.
    """
    key = (city.lower(), consumption_kwh)
    if key in TARIFF_CALCS_CACHE:
        return TARIFF_CALCS_CACHE[key]
    
    tariff = load_data('tariff.json')
    city_tariff = next((t for t in tariff if t.get("city", "").lower() == city.lower()), None)
    provider = city_tariff.get("provider", "Local Utility") if city_tariff else "Local Utility"
    fixed_charge = city_tariff.get("fixed_charge_inr", 0.0) if city_tariff else 0.0
    
    slabs = city_tariff.get("slabs", []) if city_tariff else []
    slab = get_highest_slab_reached(consumption_kwh, slabs)
    rate = slab.get("rate_per_kwh", 0.0) if slab else 0.0
    
    result = {
        "provider": provider,
        "fixed_charge": fixed_charge,
        "slab": slab,
        "rate": rate
    }
    TARIFF_CALCS_CACHE[key] = result
    return result


def get_appliance_breakdown(user_id, rate_june, user_appliances):
    """
    Calculates monthly cost and units consumed per appliance.
    """
    key = (user_id, rate_june)
    if key in APPLIANCE_CALCS_CACHE:
        return APPLIANCE_CALCS_CACHE[key]
    
    appliances_breakdown = []
    top_appliance_name = None
    max_appliance_units = -1.0

    for app in user_appliances:
        name = app.get("name", "Unknown Appliance")
        wattage = app.get("wattage", 0)
        hours = app.get("daily_usage_hours", 0.0)
        
        # Estimate monthly consumption in kWh
        est_units = (wattage * hours * 30) / 1000.0
        est_units_rounded = round(est_units, 2)
        
        # Formula: estimated_monthly_cost_inr = estimated_monthly_consumption_kwh * current_month_tariff_rate
        estimated_monthly_cost_inr = round(est_units_rounded * rate_june, 2)
        
        appliances_breakdown.append({
            "name": name,
            "wattage": wattage,
            "daily_usage_hours": hours,
            "estimated_monthly_consumption_kwh": est_units_rounded,
            "estimated_monthly_cost_inr": estimated_monthly_cost_inr
        })

        # Identify highest consuming appliance
        if est_units > max_appliance_units:
            max_appliance_units = est_units
            top_appliance_name = name
            
    result = (appliances_breakdown, top_appliance_name, max_appliance_units)
    APPLIANCE_CALCS_CACHE[key] = result
    return result


def get_weather_calculations(city, month_prev="May 2026", month_curr="June 2026"):
    """
    Retrieves weather records and calculates the temperature and humidity deltas.
    """
    key = (city.lower(), month_prev, month_curr)
    if key in WEATHER_CALCS_CACHE:
        return WEATHER_CALCS_CACHE[key]
    
    weather = load_data('weather.json')
    city_weather = next((w for w in weather if w.get("city", "").lower() == city.lower()), None)
    weather_prev = None
    weather_curr = None
    if city_weather:
        weather_history = city_weather.get("history", [])
        weather_prev = next((h for h in weather_history if h.get("month") == month_prev), None)
        weather_curr = next((h for h in weather_history if h.get("month") == month_curr), None)

    temp_delta = 0.0
    humidity_delta = 0.0
    cond_prev = "Unknown"
    cond_curr = "Unknown"

    if weather_prev and weather_curr:
        temp_delta = weather_curr.get("avg_temp_c", 0.0) - weather_prev.get("avg_temp_c", 0.0)
        humidity_delta = weather_curr.get("humidity_pct", 0) - weather_prev.get("humidity_pct", 0)
        cond_prev = weather_prev.get("weather_condition", "Unknown")
        cond_curr = weather_curr.get("weather_condition", "Unknown")
        
    result = {
        "weather_prev": weather_prev,
        "weather_curr": weather_curr,
        "temp_delta": temp_delta,
        "humidity_delta": humidity_delta,
        "cond_prev": cond_prev,
        "cond_curr": cond_curr
    }
    WEATHER_CALCS_CACHE[key] = result
    return result


# --- Routes ---

@app.route('/')
def index():
    """
    Route: GET /
    Renders the main index.html frontend page.
    """
    return render_template('index.html')

@app.route('/api/users', methods=['GET'])
def get_users():
    """
    Route: GET /api/users
    Loads and returns all users available in the dataset.
    """
    try:
        users = load_data('users.json')
        return jsonify(users)
    except Exception as e:
        return jsonify({"error": f"Failed to retrieve users: {str(e)}"}), 500


def perform_analysis(user_id, quick=False):
    """
    Computes energy metrics, appliance loads, weather updates, and generates AI tips/explanations.
    """
    # Load necessary dataset tables
    users = load_data('users.json')
    bills = load_data('bills.json')

    # Find the specific user profile
    user = next((u for u in users if u.get("user_id") == user_id), None)
    if not user:
        raise ValueError(f"User with ID {user_id} not found.")

    city = user.get("city", "Unknown")

    # Get bills associated with this user
    user_bills = [b for b in bills if b.get("user_id") == user_id]
    
    # We need to compare June 2026 vs May 2026 bills
    bill_may = next((b for b in user_bills if b.get("billing_period") == "May 2026"), None)
    bill_june = next((b for b in user_bills if b.get("billing_period") == "June 2026"), None)

    if not bill_may or not bill_june:
        raise ValueError("Billing records for May 2026 or June 2026 were not found for this user.")

    # --- Step 1: Bill Analysis ---
    
    # 1. Compare June vs May
    # 2. Calculate bill amount change
    bill_change_val = bill_june.get("amount_inr", 0.0) - bill_may.get("amount_inr", 0.0)
    
    # 3. Calculate unit consumption change
    unit_change_val = bill_june.get("consumption_kwh", 0.0) - bill_may.get("consumption_kwh", 0.0)
    
    # 4. Calculate percentage increase/decrease
    may_amount = bill_may.get("amount_inr", 0.0)
    bill_pct_change = ((bill_change_val / may_amount) * 100) if may_amount > 0 else 0.0
    
    may_kwh = bill_may.get("consumption_kwh", 0.0)
    unit_pct_change = ((unit_change_val / may_kwh) * 100) if may_kwh > 0 else 0.0

    # Resolve tariffs using cache
    tariff_may = get_tariff_calculations(city, bill_may.get("consumption_kwh", 0.0))
    tariff_june = get_tariff_calculations(city, bill_june.get("consumption_kwh", 0.0))

    provider = tariff_june["provider"]
    fixed_charge = tariff_june["fixed_charge"]
    rate_may = tariff_may["rate"]
    rate_june = tariff_june["rate"]

    # 5. Estimate appliance monthly consumption using cached helper
    appliances_breakdown, top_appliance_name, max_appliance_units = get_appliance_breakdown(
        user_id, rate_june, user.get("appliances", [])
    )

    # 6. Calculate weather delta using cached helper
    weather_info_calc = get_weather_calculations(city, "May 2026", "June 2026")
    weather_may = weather_info_calc["weather_prev"]
    weather_june = weather_info_calc["weather_curr"]
    temp_delta = weather_info_calc["temp_delta"]
    humidity_delta = weather_info_calc["humidity_delta"]
    cond_may = weather_info_calc["cond_prev"]
    cond_june = weather_info_calc["cond_curr"]

    # Construct structural bill_change data dictionary
    bill_change_data = {
        "amount_change_inr": round(bill_change_val, 2),
        "consumption_change_kwh": round(unit_change_val, 2),
        "amount_pct_change": round(bill_pct_change, 2),
        "consumption_pct_change": round(unit_pct_change, 2),
        "top_consuming_appliance": top_appliance_name,
        "top_appliance_monthly_kwh": round(max_appliance_units, 2),
        "weather_temp_delta_c": round(temp_delta, 2),
        "weather_humidity_delta_pct": round(humidity_delta, 2),
        "tariff_provider": provider,
        "tariff_slab_rate_april": rate_may,  # Key name kept for API compatibility with UI
        "tariff_slab_rate_may": rate_june,   # Key name kept for API compatibility with UI
        "slab_crossed": (tariff_may["slab"] != tariff_june["slab"])
    }

    # Pack weather object for API response
    weather_info = {
        "city": city,
        "april": weather_may,  # Key name kept for API compatibility with UI
        "may": weather_june,   # Key name kept for API compatibility with UI
        "temp_delta_c": round(temp_delta, 2),
        "humidity_delta_pct": round(humidity_delta, 2)
    }

    # --- Step 2 & 3: Combined LLM Advisor ---
    
    explanation = ""
    tips = []
    connection_error = False

    if not quick:
        try:
            combined_prompt = f"""
            You are an expert Home Energy Advisor.

            Analyze the household electricity data below.

            User: {user.get('name')}
            City: {city}

            Previous Month (May 2026)
            Bill: ₹{bill_may.get('amount_inr')}
            Units: {bill_may.get('consumption_kwh')} kWh

            Current Month (June 2026)
            Bill: ₹{bill_june.get('amount_inr')}
            Units: {bill_june.get('consumption_kwh')} kWh

            Highest Energy Consuming Appliance:
            {top_appliance_name}

            Estimated Monthly Consumption:
            {max_appliance_units:.1f} kWh

            Weather:
            May: {weather_may.get('avg_temp_c')}°C
            June: {weather_june.get('avg_temp_c')}°C

            Return ONLY valid JSON.

            {{
                "explanation":"Explain the bill change in a maximum of 3 simple sentences.",
                "tips":[
                    "Tip 1",
                    "Tip 2",
                    "Tip 3"
                ]
            }}

            Do not include markdown.
            Do not include code blocks.
            Do not include any extra text.
            """

            # Single Ollama request
            response_text = generate_with_ollama(combined_prompt, format="json")
            parsed_data = extract_combined_response(response_text)
            
            if parsed_data:
                explanation = parsed_data.get("explanation", "").strip()
                tips = parsed_data.get("tips", [])
                if not isinstance(tips, list):
                    tips = []
            else:
                print("JSON parsing error: extract_combined_response failed to find a valid JSON object.")
        except requests.exceptions.ConnectionError as e:
            print(f"ConnectionError occurred while generating energy analysis using Ollama: {e}")
            explanation = "Local LLM unavailable. Please start Ollama."
            tips = ["Local LLM unavailable. Please start Ollama."]
            connection_error = True
        except requests.exceptions.Timeout as e:
            print(f"Timeout error occurred while generating energy analysis using Ollama: {e}")
            explanation = "Local LLM unavailable. Please start Ollama."
            tips = ["Local LLM unavailable. Please start Ollama."]
            connection_error = True
        except Exception as e:
            print(f"Generic Exception occurred while generating energy analysis using Ollama: {e}")

        # --- Rule-Based Fallback ---
        if not connection_error:
            # Generate programmatic explanation if it wasn't successfully produced
            if not explanation:
                direction = "increased" if bill_change_val > 0 else "decreased"
                change_abs = abs(bill_change_val)
                
                explanation_blocks = [
                    f"Hello {user.get('name')}! Your monthly energy bill has {direction} by {change_abs:.2f} INR ({abs(bill_pct_change):.2f}%) "
                    f"compared to May 2026. Your consumption shifted from {bill_may.get('consumption_kwh')} kWh to {bill_june.get('consumption_kwh')} kWh, "
                    f"resulting in a change of {unit_change_val:+.2f} kWh ({unit_pct_change:+.2f}%).",
                    
                    f"Based on your home appliances, the {top_appliance_name} is your highest consuming device, "
                    f"accounting for an estimated {max_appliance_units:.1f} kWh this month. Servicing or managing the hours "
                    f"of this appliance will yield the highest impact on your bill.",
                    
                    f"In terms of climate, {city} shifted from '{cond_may}' in May ({weather_may.get('avg_temp_c')}°C) "
                    f"to '{cond_june}' in June ({weather_june.get('avg_temp_c')}°C). The temperature difference of {temp_delta:+.1f}°C "
                    f"corresponds to a higher cooling/power requirement, influencing overall daily usage.",
                    
                    f"Regarding tariffs, under your provider {provider}, your June consumption of {bill_june.get('consumption_kwh')} kWh "
                    f"fell into the rate slab charging {rate_june:.2f} INR/kWh. "
                    + (f"This is a higher rate than May's slab of {rate_may:.2f} INR/kWh due to crossing the slab boundaries." if rate_june > rate_may else "You remained in the same rate slab as last month.")
                    + f" Your billing details also include a fixed charge of {fixed_charge:.2f} INR."
                ]
                explanation = "\n\n".join(explanation_blocks)

            # Generate programmatic tips if they weren't successfully produced
            if not tips or len(tips) < 3:
                if not isinstance(tips, list):
                    tips = []
                tips = tips[:3]
                
                # Tip 1 (Appliance-specific)
                if len(tips) < 1:
                    if "Air Conditioner" in top_appliance_name:
                        tips.append("Run your Air Conditioner at 24°C instead of lower settings and use ceiling fans to distribute cool air efficiently, reducing its power draw by up to 18%.")
                    elif "Heater" in top_appliance_name:
                        tips.append("Lower your heater thermostat by a few degrees and seal drafts around windows and doors to maintain indoor warmth naturally.")
                    elif "Refrigerator" in top_appliance_name:
                        tips.append("Ensure your refrigerator has at least 3 inches of ventilation space around it and check that the door seals are tight to prevent cool air leakage.")
                    else:
                        tips.append(f"Limit the daily usage hours of your {top_appliance_name} or use smart plug timers to prevent it from drawing standby power.")
                
                # Tip 2 (Weather-specific)
                if len(tips) < 2:
                    if temp_delta > 0:
                        tips.append(f"With {city} experiencing a {temp_delta:+.1f}°C temperature rise, keep curtains or shades closed during the hottest daytime hours to block solar heat from entering your home.")
                    else:
                        tips.append("Take advantage of the cooler outdoor air in the early mornings and late evenings by opening windows for cross-ventilation instead of using electrical cooling.")

                # Tip 3 (Tariff-specific)
                if len(tips) < 3:
                    target_consumption = int(bill_june.get("consumption_kwh", 200) * 0.9)
                    tips.append(f"Try to reduce your usage by 10% next month (targeting under {target_consumption} kWh) to fall into a lower tariff pricing slab and save significantly on cost per unit.")

    response_data = {
        "user": user,
        "bills": user_bills,
        "weather": weather_info,
        "appliances_breakdown": appliances_breakdown,
        "bill_change": bill_change_data,
        "explanation": explanation,
        "tips": tips
    }

    if not quick:
        ANALYSIS_CACHE[user_id] = response_data

    return response_data


@app.route('/api/analyze/<user_id>', methods=['GET'])
def analyze_energy(user_id):
    """
    Route: GET /api/analyze/<user_id>
    Main endpoint executing the 3-step agent energy advisory pipeline.
    """
    try:
        quick = request.args.get('quick', 'false').lower() == 'true'

        # If not quick, attempt to return from analysis cache
        if not quick and user_id in ANALYSIS_CACHE:
            return jsonify(ANALYSIS_CACHE[user_id])

        data = perform_analysis(user_id, quick=quick)
        return jsonify(data)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"error": f"An error occurred during energy analysis: {str(e)}"}), 500


@app.route('/api/chat', methods=['POST'])
def chat():
    """
    Route: POST /api/chat
    Endpoint for the EnergyAdvisor AI Chat.
    """
    try:
        data = request.get_json() or {}
        user_id = data.get("user_id")
        question = data.get("question")

        if not user_id or not question:
            return jsonify({"error": "Missing user_id or question."}), 400

        # Load necessary dataset tables
        users = load_data('users.json')
        bills = load_data('bills.json')
        weather = load_data('weather.json')
        tariff = load_data('tariff.json')

        # Find the specific user profile
        user = next((u for u in users if u.get("user_id") == user_id), None)
        if not user:
            return jsonify({"error": f"User with ID {user_id} not found."}), 404

        city = user.get("city", "Unknown")
        user_bills = [b for b in bills if b.get("user_id") == user_id]

        # Find weather info
        city_weather = next((w for w in weather if w.get("city", "").lower() == city.lower()), None)

        # Find tariff info
        city_tariff = next((t for t in tariff if t.get("city", "").lower() == city.lower()), None)

        try:
            # Construct context-aware prompt
            context_prompt = (
                f"You are EnergyAdvisor, a helpful and expert AI assistant. "
                f"Below is the current data context for the user '{user.get('name')}' in the city of '{city}':\n\n"
                f"User Profile: {json.dumps(user, indent=2)}\n\n"
                f"Bill History: {json.dumps(user_bills, indent=2)}\n\n"
                f"Weather Data: {json.dumps(city_weather, indent=2)}\n\n"
                f"Tariff Data: {json.dumps(city_tariff, indent=2)}\n\n"
                f"Instructions:\n"
                f"Answer the user's question concisely (ideally in 2-3 sentences), using the context provided when relevant. "
                f"Do not make up facts. Keep the answer warm, clear, and actionable.\n\n"
                f"User's Question: {question}"
            )

            answer = generate_with_ollama(context_prompt)
            if not answer or not answer.strip():
                print("Ollama returned an empty response. Retrying once...")
                answer = generate_with_ollama(context_prompt)
                if not answer or not answer.strip():
                    print("Ollama returned an empty response on retry. Using fallback answer.")
                    answer = "I'm here to help, but I'm currently unable to generate a response. Please ask me another question about your energy consumption."
            
            return jsonify({"answer": answer})
        except requests.exceptions.ConnectionError as e:
            print(f"ConnectionError in chat route: {e}")
            return jsonify({"answer": "Local LLM unavailable. Please start Ollama."})
        except requests.exceptions.Timeout as e:
            print(f"Timeout error in chat route: {e}")
            return jsonify({"answer": "Local LLM unavailable. Please start Ollama."})
        except Exception as e:
            print(f"Generic exception in chat route: {e}")
            return jsonify({"answer": "I'm sorry, I encountered an issue while communicating with the local LLM. Please try again in a moment."}), 500
    except Exception as e:
        return jsonify({"error": f"An error occurred during chat: {str(e)}"}), 500



    import threading
    import time
    
    def worker():
        # Short sleep to allow Flask server to initialize fully
        time.sleep(1.0)
        print("[EnergyAdvisor Cache Pre-Warming] Starting background cache pre-warm...")
        demo_users = ["usr_001", "usr_002", "usr_003"]
        for user_id in demo_users:
            try:
                print(f"[EnergyAdvisor Cache Pre-Warming] Warming cache for {user_id}...")
                perform_analysis(user_id, quick=False)
                print(f"[EnergyAdvisor Cache Pre-Warming] Successfully cached {user_id}.")
            except Exception as e:
                print(f"[EnergyAdvisor Cache Pre-Warming] Error warming {user_id}: {e}")
        print("[EnergyAdvisor Cache Pre-Warming] Cache pre-warming complete.")
        
    threading.Thread(target=worker, daemon=True).start()


if __name__ == '__main__':
    import os
    # Avoid duplicate execution when Flask auto-reloader runs
    app.run(host='127.0.0.1', port=5000, debug=True)
        
    # Start the Flask dev server on port 5000
    app.run(host='127.0.0.1', port=5000, debug=True)
