import os
import json
import requests
from flask import Flask, jsonify, render_template, request
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Initialize the Flask application
app = Flask(__name__)

# --- Reusable helper function to generate response using Ollama local API ---

def generate_with_ollama(prompt, format=None):
    """
    Helper function to generate response using Ollama local API with llama3.1:latest.
    """
    print("Generating response using Ollama...")
    url = "http://localhost:11434/api/generate"
    payload = {
        "model": "llama3.1:latest",
        "prompt": prompt,
        "stream": False
    }
    if format:
        payload["format"] = format
    
    response = requests.post(url, json=payload, timeout=120)
    response.raise_for_status()
    response_json = response.json()
    response_text = response_json.get("response", "")
    print("Raw Ollama response:")
    print(response_text)
    print("Ollama response received successfully")
    return response_text

def extract_json_array(response_text):
    """
    Safely extract the first valid JSON array from the model output.
    """
    if not response_text:
        return None
    
    start_idx = response_text.find('[')
    end_idx = response_text.rfind(']')
    
    if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
        array_str = response_text[start_idx:end_idx + 1]
        try:
            data = json.loads(array_str)
            if isinstance(data, list):
                return data
        except json.JSONDecodeError as e:
            print(f"JSONDecodeError parsing tips response substring: {e}")
            
    try:
        data = json.loads(response_text.strip())
        if isinstance(data, list):
            return data
    except json.JSONDecodeError as e:
        print(f"JSONDecodeError parsing entire tips response: {e}")
        
    return None



# --- Helper Functions ---

def load_data(filename):
    """
    Helper function to load data from JSON files located in the data directory.
    Returns the parsed JSON data, or an empty list if there's an error.
    """
    data_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')
    filepath = os.path.join(data_dir, filename)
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

@app.route('/api/analyze/<user_id>', methods=['GET'])
def analyze_energy(user_id):
    """
    Route: GET /api/analyze/<user_id>
    Main endpoint executing the 3-step agent energy advisory pipeline.
    """
    try:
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

        # Get bills associated with this user
        user_bills = [b for b in bills if b.get("user_id") == user_id]
        
        # We need to compare May 2026 vs April 2026 bills
        bill_april = next((b for b in user_bills if b.get("billing_period") == "April 2026"), None)
        bill_may = next((b for b in user_bills if b.get("billing_period") == "May 2026"), None)

        if not bill_april or not bill_may:
            return jsonify({"error": "Billing records for April 2026 or May 2026 were not found for this user."}), 400

        # --- Step 1: Bill Analysis ---
        
        # 1. Compare May vs April
        # 2. Calculate bill amount change
        bill_change_val = bill_may.get("amount_inr", 0.0) - bill_april.get("amount_inr", 0.0)
        
        # 3. Calculate unit consumption change
        unit_change_val = bill_may.get("consumption_kwh", 0.0) - bill_april.get("consumption_kwh", 0.0)
        
        # 4. Calculate percentage increase/decrease
        april_amount = bill_april.get("amount_inr", 0.0)
        bill_pct_change = ((bill_change_val / april_amount) * 100) if april_amount > 0 else 0.0
        
        april_kwh = bill_april.get("consumption_kwh", 0.0)
        unit_pct_change = ((unit_change_val / april_kwh) * 100) if april_kwh > 0 else 0.0

        # Identify utility tariff slab impact (needed early for appliance cost calculations)
        city_tariff = next((t for t in tariff if t.get("city", "").lower() == city.lower()), None)
        provider = city_tariff.get("provider", "Local Utility") if city_tariff else "Local Utility"
        fixed_charge = city_tariff.get("fixed_charge_inr", 0.0) if city_tariff else 0.0
        
        slabs = city_tariff.get("slabs", []) if city_tariff else []
        slab_april = get_highest_slab_reached(bill_april.get("consumption_kwh", 0.0), slabs)
        slab_may = get_highest_slab_reached(bill_may.get("consumption_kwh", 0.0), slabs)

        rate_april = slab_april.get("rate_per_kwh", 0.0) if slab_april else 0.0
        rate_may = slab_may.get("rate_per_kwh", 0.0) if slab_may else 0.0

        # 5. Estimate appliance monthly consumption using formula:
        # units = (wattage * hours_per_day * 30) / 1000
        appliances_breakdown = []
        top_appliance_name = None
        max_appliance_units = -1.0

        for app in user.get("appliances", []):
            name = app.get("name", "Unknown Appliance")
            wattage = app.get("wattage", 0)
            hours = app.get("daily_usage_hours", 0.0)
            
            # Estimate monthly consumption in kWh
            est_units = (wattage * hours * 30) / 1000.0
            est_units_rounded = round(est_units, 2)
            
            # Formula: estimated_monthly_cost_inr = estimated_monthly_consumption_kwh * current_month_tariff_rate
            estimated_monthly_cost_inr = round(est_units_rounded * rate_may, 2)
            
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

        # 6. Calculate weather delta
        city_weather = next((w for w in weather if w.get("city", "").lower() == city.lower()), None)
        weather_april = None
        weather_may = None
        if city_weather:
            weather_history = city_weather.get("history", [])
            weather_april = next((h for h in weather_history if h.get("month") == "April 2026"), None)
            weather_may = next((h for h in weather_history if h.get("month") == "May 2026"), None)

        temp_delta = 0.0
        humidity_delta = 0.0
        cond_april = "Unknown"
        cond_may = "Unknown"

        if weather_april and weather_may:
            temp_delta = weather_may.get("avg_temp_c", 0.0) - weather_april.get("avg_temp_c", 0.0)
            humidity_delta = weather_may.get("humidity_pct", 0) - weather_april.get("humidity_pct", 0)
            cond_april = weather_april.get("weather_condition", "Unknown")
            cond_may = weather_may.get("weather_condition", "Unknown")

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
            "tariff_slab_rate_april": rate_april,
            "tariff_slab_rate_may": rate_may,
            "slab_crossed": (slab_april != slab_may)
        }

        # Pack weather object for API response
        weather_info = {
            "city": city,
            "april": weather_april,
            "may": weather_may,
            "temp_delta_c": round(temp_delta, 2),
            "humidity_delta_pct": round(humidity_delta, 2)
        }

        # --- Step 2: LLM Explanation & Step 3: Savings Advisor ---
        
        explanation = ""
        tips = []
        connection_error = False

        # 1. Attempt Explanation Generation
        try:
            # Prepare the prompt for the bill explanation
            appliances_str = ", ".join([f"{a['name']} ({a['estimated_monthly_consumption_kwh']:.1f} kWh)" for a in appliances_breakdown])
            explanation_prompt = (
                f"You are a friendly, helpful energy advisor. Write a friendly energy analysis explanation for {user.get('name')} in {city}.\n\n"
                f"Metrics:\n"
                f"- April 2026: {bill_april.get('consumption_kwh')} kWh consumed, costing {bill_april.get('amount_inr')} INR (Highest rate: {rate_april} INR/kWh)\n"
                f"- May 2026: {bill_may.get('consumption_kwh')} kWh consumed, costing {bill_may.get('amount_inr')} INR (Highest rate: {rate_may} INR/kWh)\n"
                f"- Bill difference: {bill_change_val:+.2f} INR ({bill_pct_change:+.2f}%)\n"
                f"- Consumption difference: {unit_change_val:+.2f} kWh ({unit_pct_change:+.2f}%)\n"
                f"- Weather: April was '{cond_april}' ({weather_april.get('avg_temp_c', 0)}°C), May is '{cond_may}' ({weather_may.get('avg_temp_c', 0)}°C). Temp delta: {temp_delta:+.1f}°C\n"
                f"- Utility: Provider is {provider}, fixed charge is {fixed_charge} INR.\n"
                f"- Household appliances: {appliances_str}\n"
                f"- Top consumer: {top_appliance_name} ({max_appliance_units:.1f} kWh)\n\n"
                f"Generate a concise, engaging paragraph addressing:\n"
                f"1. The bill increase or decrease amount and percentage.\n"
                f"2. The appliance impact (mentioning the top appliance: {top_appliance_name}).\n"
                f"3. How the weather transition in {city} (temp delta of {temp_delta:+.1f}°C) drove change in usage (e.g. higher temps leading to more air cooling).\n"
                f"4. The tariff slab impact (mentioning if they remained in a high rate slab of {rate_may} INR/kWh or crossed into a new one).\n\n"
                f"Keep the tone warm, clear, and action-oriented. Do not include markdown headers or greetings."
            )

            explanation = generate_with_ollama(explanation_prompt)
        except requests.exceptions.ConnectionError as e:
            print(f"ConnectionError occurred while generating explanation using Ollama: {e}")
            explanation = "Local LLM unavailable. Please start Ollama."
            tips = ["Local LLM unavailable. Please start Ollama."]
            connection_error = True
        except requests.exceptions.Timeout as e:
            print(f"Timeout error occurred while generating explanation using Ollama: {e}")
            explanation = "Local LLM unavailable. Please start Ollama."
            tips = ["Local LLM unavailable. Please start Ollama."]
            connection_error = True
        except Exception as e:
            print(f"Generic Exception occurred while generating explanation using Ollama: {e}")

        # 2. Attempt Tips Generation (only if no connection error was encountered)
        if not connection_error:
            try:
                # Prepare the prompt for the savings recommendations
                tips_prompt = (
                    f"Based on the energy analysis for {user.get('name')} in {city}:\n"
                    f"- Top Consuming Appliance: {top_appliance_name} ({max_appliance_units:.1f} kWh/month)\n"
                    f"- Other appliances: {appliances_str}\n"
                    f"- Weather shift: May is {cond_may} ({weather_may.get('avg_temp_c')}°C) compared to April {cond_april} ({weather_april.get('avg_temp_c')}°C)\n"
                    f"- Bill change: {bill_change_val:+.2f} INR\n\n"
                    f"Provide exactly 3 personalized, concrete, and actionable energy-saving tips for this user.\n"
                    f"Return ONLY a JSON array of strings containing exactly 3 elements. Example format:\n"
                    f"[\"Tip 1\", \"Tip 2\", \"Tip 3\"]\n"
                    f"Do not write markdown formatting (like ```json), introduction, or explanations outside the JSON."
                )

                tips_response = generate_with_ollama(tips_prompt, format="json")
                
                # Safe JSON array extraction
                tips_data = extract_json_array(tips_response)
                if tips_data and isinstance(tips_data, list):
                    tips = tips_data[:3]
                    while len(tips) < 3:
                        tips.append("Switch off lights and electronics when leaving a room to cut background idle consumption.")
                else:
                    print("JSON parsing error: extract_json_array failed to find a valid JSON array or return list from Ollama response.")
            except requests.exceptions.ConnectionError as e:
                print(f"ConnectionError occurred while generating savings tips using Ollama: {e}")
                explanation = "Local LLM unavailable. Please start Ollama."
                tips = ["Local LLM unavailable. Please start Ollama."]
                connection_error = True
            except requests.exceptions.Timeout as e:
                print(f"Timeout error occurred while generating savings tips using Ollama: {e}")
                explanation = "Local LLM unavailable. Please start Ollama."
                tips = ["Local LLM unavailable. Please start Ollama."]
                connection_error = True
            except Exception as e:
                print(f"Generic Exception occurred while generating savings tips using Ollama: {e}")

        # --- Rule-Based Fallback ---
        if not connection_error:
            # Generate programmatic explanation if it wasn't successfully produced
            if not explanation:
                direction = "increased" if bill_change_val > 0 else "decreased"
                change_abs = abs(bill_change_val)
                unit_change_abs = abs(unit_change_val)
                
                explanation_blocks = [
                    f"Hello {user.get('name')}! Your monthly energy bill has {direction} by {change_abs:.2f} INR ({abs(bill_pct_change):.2f}%) "
                    f"compared to April 2026. Your consumption shifted from {bill_april.get('consumption_kwh')} kWh to {bill_may.get('consumption_kwh')} kWh, "
                    f"resulting in a change of {unit_change_val:+.2f} kWh ({unit_pct_change:+.2f}%).",
                    
                    f"Based on your home appliances, the {top_appliance_name} is your highest consuming device, "
                    f"accounting for an estimated {max_appliance_units:.1f} kWh this month. Servicing or managing the hours "
                    f"of this appliance will yield the highest impact on your bill.",
                    
                    f"In terms of climate, {city} shifted from '{cond_april}' in April ({weather_april.get('avg_temp_c')}°C) "
                    f"to '{cond_may}' in May ({weather_may.get('avg_temp_c')}°C). The temperature difference of {temp_delta:+.1f}°C "
                    f"corresponds to a higher cooling/power requirement, influencing overall daily usage.",
                    
                    f"Regarding tariffs, under your provider {provider}, your May consumption of {bill_may.get('consumption_kwh')} kWh "
                    f"fell into the rate slab charging {rate_may:.2f} INR/kWh. "
                    + (f"This is a higher rate than April's slab of {rate_april:.2f} INR/kWh due to crossing the slab boundaries." if rate_may > rate_april else "You remained in the same rate slab as last month.")
                    + f" Your billing details also include a fixed charge of {fixed_charge:.2f} INR."
                ]
                explanation = "\n\n".join(explanation_blocks)

            # Generate programmatic tips if they weren't successfully produced
            if not tips:
                tips = []
                
                # Tip 1 (Appliance-specific)
                if "Air Conditioner" in top_appliance_name:
                    tips.append("Run your Air Conditioner at 24°C instead of lower settings and use ceiling fans to distribute cool air efficiently, reducing its power draw by up to 18%.")
                elif "Heater" in top_appliance_name:
                    tips.append("Lower your heater thermostat by a few degrees and seal drafts around windows and doors to maintain indoor warmth naturally.")
                elif "Refrigerator" in top_appliance_name:
                    tips.append("Ensure your refrigerator has at least 3 inches of ventilation space around it and check that the door seals are tight to prevent cool air leakage.")
                else:
                    tips.append(f"Limit the daily usage hours of your {top_appliance_name} or use smart plug timers to prevent it from drawing standby power.")
                
                # Tip 2 (Weather-specific)
                if temp_delta > 0:
                    tips.append(f"With {city} experiencing a {temp_delta:+.1f}°C temperature rise, keep curtains or shades closed during the hottest daytime hours to block solar heat from entering your home.")
                else:
                    tips.append("Take advantage of the cooler outdoor air in the early mornings and late evenings by opening windows for cross-ventilation instead of using electrical cooling.")

                # Tip 3 (Tariff-specific)
                target_consumption = int(bill_may.get("consumption_kwh", 200) * 0.9)
                tips.append(f"Try to reduce your usage by 10% next month (targeting under {target_consumption} kWh) to fall into a lower tariff pricing slab and save significantly on cost per unit.")

        # Return full formatted JSON response
        return jsonify({
            "user": user,
            "bills": user_bills,
            "weather": weather_info,
            "appliances_breakdown": appliances_breakdown,
            "bill_change": bill_change_data,
            "explanation": explanation,
            "tips": tips
        })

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


if __name__ == '__main__':
    # Start the Flask dev server on port 5000
    app.run(host='127.0.0.1', port=5000, debug=True)
