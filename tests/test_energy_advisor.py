import json
import os
import re
import unittest
import zlib
from unittest.mock import patch

import requests

import app as energy_app
from services import energy_engine, weather_service


def extract_pdf_text_streams(pdf_bytes):
    """Decompress FlateDecode streams in PDF bytes to inspect rendered text."""
    chunks = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf_bytes, re.DOTALL):
        raw_stream = match.group(1)
        try:
            chunks.append(zlib.decompress(raw_stream).decode("latin-1", errors="ignore"))
        except zlib.error:
            chunks.append(raw_stream.decode("latin-1", errors="ignore"))
    return "\n".join(chunks)


class EnergyAdvisorTestCase(unittest.TestCase):
    def setUp(self):
        self.client = energy_app.app.test_client()
        energy_app.ANALYSIS_CACHE.clear()
        energy_app.AGENT_CACHE.clear()
        weather_service.clear_weather_cache()
        if os.path.exists(energy_engine.ALERT_HISTORY_FILE):
            os.remove(energy_engine.ALERT_HISTORY_FILE)

    def tearDown(self):
        weather_service.clear_weather_cache()
        if os.path.exists(energy_engine.ALERT_HISTORY_FILE):
            os.remove(energy_engine.ALERT_HISTORY_FILE)

    def test_01_index_and_users(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn("EnergyAdvisor", html)
        self.assertIn("Download PDF Report", html)
        self.assertIn("Live City Weather (Open-Meteo)", html)

        users_res = self.client.get("/api/users")
        self.assertEqual(users_res.status_code, 200)
        users = users_res.get_json()
        self.assertEqual([u["user_id"] for u in users], ["usr_001", "usr_002", "usr_003"])

    def test_02_analyze_quick_and_december_separation(self):
        for uid, expected_name in [("usr_001", "Priya"), ("usr_002", "Rahul"), ("usr_003", "Anita")]:
            res = self.client.get(f"/api/analyze/{uid}?quick=true")
            self.assertEqual(res.status_code, 200)
            data = res.get_json()
            self.assertEqual(data["user"]["name"], expected_name)
            self.assertTrue(data["is_synthetic_demo"])

            # Completed months: Jan-Nov 2026 (11 months)
            completed = data["completed_bills"]
            self.assertEqual(len(completed), 11)
            self.assertEqual(completed[-2]["billing_period"], "October 2026")
            self.assertEqual(completed[-1]["billing_period"], "November 2026")
            self.assertTrue(all(not b.get("is_partial") for b in completed))

            # Comparison must be Oct -> Nov (excluding Dec MTD)
            bc = data["bill_change"]
            self.assertEqual(bc["month_prev"], "October 2026")
            self.assertEqual(bc["month_curr"], "November 2026")

            # December MTD separated & clearly marked partial/estimated
            dec = data["december_mtd"]
            self.assertIsNotNone(dec)
            self.assertEqual(dec["billing_period"], "December 2026")
            self.assertTrue(dec["is_partial"])
            self.assertTrue(dec["is_estimated"])
            self.assertEqual(dec["as_of_date"], "2026-12-11")
            self.assertEqual(dec["days_elapsed"], 11)
            self.assertGreater(dec["projected_month_end_kwh"], dec["mtd_consumption_kwh"])

    def test_03_tiered_tariff_calculations(self):
        # Bangalore 325 kWh: 50*4.15 + 50*5.60 + 100*7.15 + 125*8.20 + 110 fixed = 2337.50
        t_blr = energy_engine.calculate_tiered_tariff("Bangalore", 325.0)
        self.assertEqual(t_blr["energy_charges_inr"], 2227.5)
        self.assertEqual(t_blr["fixed_charge_inr"], 110.0)
        self.assertEqual(t_blr["estimated_total_inr"], 2337.5)
        self.assertTrue(t_blr["is_approximate"])
        self.assertTrue(len(t_blr["missing_inputs"]) > 0)

        # Chennai 510 kWh: 100*0 + 100*2.25 + 300*4.50 + 10*6.60 + 50 fixed = 1691.0
        t_chn = energy_engine.calculate_tiered_tariff("Chennai", 510.0)
        self.assertEqual(t_chn["energy_charges_inr"], 1641.0)
        self.assertEqual(t_chn["fixed_charge_inr"], 50.0)
        self.assertEqual(t_chn["estimated_total_inr"], 1691.0)

        # Delhi 535 kWh: 200*3 + 200*4.5 + 135*6.5 + 150 fixed = 2527.5
        t_del = energy_engine.calculate_tiered_tariff("Delhi", 535.0)
        self.assertEqual(t_del["energy_charges_inr"], 2377.5)
        self.assertEqual(t_del["fixed_charge_inr"], 150.0)
        self.assertEqual(t_del["estimated_total_inr"], 2527.5)

    def test_04_ollama_success_and_fallback_on_analyze(self):
        mock_json = json.dumps({
            "explanation": "Priya's November bill rose modestly by 3.6% due to slightly higher geyser usage.",
            "tips": [
                "Set geyser thermostat to 50C.",
                "Use timer control on water heating.",
                "Maintain refrigerator coil ventilation."
            ]
        })
        with patch("app.generate_with_ollama", return_value=mock_json):
            res_ok = self.client.get("/api/analyze/usr_001")
            self.assertEqual(res_ok.status_code, 200)
            ok_data = res_ok.get_json()
            self.assertEqual(ok_data["ai_source"], "ollama")
            self.assertTrue(ok_data["llm_available"])
            self.assertIn("geyser", ok_data["explanation"].lower())

        energy_app.ANALYSIS_CACHE.clear()
        with patch("app.generate_with_ollama", side_effect=requests.exceptions.ConnectionError("Ollama down")):
            res = self.client.get("/api/analyze/usr_001")
            self.assertEqual(res.status_code, 200)
            data = res.get_json()
            self.assertEqual(data["ai_source"], "deterministic_fallback")
            self.assertFalse(data["llm_available"])
            self.assertIn("Priya", data["explanation"])
            self.assertEqual(len(data["tips"]), 3)

    def test_05_live_weather_success_cache_stale_and_unavailable(self):
        mock_open_meteo = {
            "current": {
                "time": "2026-12-11T19:30",
                "temperature_2m": 22.4,
                "relative_humidity_2m": 64,
                "apparent_temperature": 22.0,
                "weather_code": 2,
                "wind_speed_10m": 11.2,
            },
            "daily": {
                "time": ["2026-12-11", "2026-12-12", "2026-12-13"],
                "temperature_2m_max": [26.0, 27.0, 26.5],
                "temperature_2m_min": [16.0, 16.5, 17.0],
                "weather_code": [2, 1, 0],
            },
        }

        class FakeResp:
            def raise_for_status(self): pass
            def json(self): return mock_open_meteo

        with patch("services.weather_service.requests.get", return_value=FakeResp()) as mock_get:
            res1 = self.client.get("/api/weather/usr_001")
            self.assertEqual(res1.status_code, 200)
            w1 = res1.get_json()
            self.assertTrue(w1["available"])
            self.assertEqual(w1["status"], "live")
            self.assertEqual(w1["current"]["temperature_c"], 22.4)
            self.assertEqual(w1["current"]["condition"], "Partly Cloudy")
            self.assertEqual(len(w1["forecast"]), 3)
            self.assertEqual(mock_get.call_count, 1)

            # Second request uses cache
            res2 = self.client.get("/api/weather/usr_001")
            w2 = res2.get_json()
            self.assertTrue(w2["cache_hit"])
            self.assertEqual(mock_get.call_count, 1)

        # Force refresh failure -> stale cached entry
        with patch("services.weather_service.requests.get", side_effect=requests.exceptions.Timeout("timeout")):
            res3 = self.client.get("/api/weather/usr_001?refresh=true")
            w3 = res3.get_json()
            self.assertTrue(w3["available"])
            self.assertEqual(w3["status"], "stale")
            self.assertTrue(w3["is_stale"])

        # Failure with empty cache -> unavailable (no fake data)
        weather_service.clear_weather_cache()
        with patch("services.weather_service.requests.get", side_effect=requests.exceptions.ConnectionError("offline")):
            res4 = self.client.get("/api/weather/usr_002")
            self.assertEqual(res4.status_code, 200)
            w4 = res4.get_json()
            self.assertFalse(w4["available"])
            self.assertEqual(w4["status"], "unavailable")
            self.assertIsNone(w4["current"])

    def test_06_monitoring_agent_severities_and_deduplication(self):
        # Normal (Priya): Ollama must NOT be called
        with patch("app.generate_with_ollama") as mock_llm:
            res_p = self.client.get("/api/agent/usr_001")
            self.assertEqual(res_p.status_code, 200)
            p_data = res_p.get_json()
            self.assertEqual(p_data["status"], "ok")
            self.assertEqual(p_data["severity"], "Normal")
            self.assertFalse(p_data["anomaly_detected"])
            mock_llm.assert_not_called()

        # Moderate (Rahul) + deduplication across repeated calls
        with patch("app.generate_with_ollama", side_effect=requests.exceptions.ConnectionError("offline")):
            res_r1 = self.client.get("/api/agent/usr_002")
            res_r2 = self.client.get("/api/agent/usr_002?refresh=true")
            r1 = res_r1.get_json()
            r2 = res_r2.get_json()
            self.assertEqual(r1["status"], "alert")
            self.assertEqual(r1["severity"], "Moderate")
            self.assertEqual(r1["main_contributor"], "Air Conditioner")
            self.assertEqual(len(r2["alert_history"]), 1)

        # High (Anita) + isolation check
        with patch("app.generate_with_ollama", return_value="Heater usage surged in November; reduce runtime by 1-2 hours daily."):
            res_a = self.client.get("/api/agent/usr_003")
            a_data = res_a.get_json()
            self.assertEqual(a_data["status"], "alert")
            self.assertEqual(a_data["severity"], "High")
            self.assertEqual(a_data["main_contributor"], "Heater (Winter)")
            self.assertTrue(a_data["llm_used"])
            self.assertTrue(all(h["user_id"] == "usr_003" for h in a_data["alert_history"]))

    def test_07_chatbot_validation_and_fallback(self):
        bad_res = self.client.post("/api/chat", json={"user_id": "usr_001"})
        self.assertEqual(bad_res.status_code, 400)

        unknown_res = self.client.post("/api/chat", json={"user_id": "usr_999", "question": "Hi"})
        self.assertEqual(unknown_res.status_code, 404)

        with patch("app.generate_with_ollama", side_effect=requests.exceptions.ConnectionError("offline")), \
             patch("services.weather_service.requests.get", side_effect=requests.exceptions.ConnectionError("offline")):
            res = self.client.post("/api/chat", json={
                "user_id": "usr_003",
                "question": "Why did my electricity bill increase and what does the alert mean?"
            })
            self.assertEqual(res.status_code, 200)
            payload = res.get_json()
            self.assertEqual(payload["ai_source"], "deterministic_fallback")
            self.assertIn("High", payload["answer"])
            self.assertIn("Heater (Winter)", payload["answer"])

    def test_08_pdf_report_download_and_household_isolation(self):
        households = [
            ("usr_001", "Priya", ["Rahul", "Anita"]),
            ("usr_002", "Rahul", ["Priya", "Anita"]),
            ("usr_003", "Anita", ["Priya", "Rahul"]),
        ]
        with patch("app.generate_with_ollama", side_effect=requests.exceptions.ConnectionError("offline")), \
             patch("services.weather_service.requests.get", side_effect=requests.exceptions.ConnectionError("offline")):
            for uid, expected_name, other_names in households:
                res = self.client.get(f"/api/report/{uid}/pdf")
                self.assertEqual(res.status_code, 200)
                self.assertEqual(res.mimetype, "application/pdf")
                pdf_bytes = res.get_data()
                self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
                text_dump = extract_pdf_text_streams(pdf_bytes)
                self.assertIn(expected_name, text_dump)
                self.assertIn("December 2026", text_dump)
                for other in other_names:
                    self.assertNotIn(other, text_dump)


if __name__ == "__main__":
    unittest.main(verbosity=2)
