from datetime import datetime, timezone, timedelta
from fpdf import FPDF
from fpdf.enums import XPos, YPos

IST = timezone(timedelta(hours=5, minutes=30))


def pdf_safe(value):
    """Normalize text for built-in PDF Helvetica font without encoding errors."""
    if value is None:
        return "N/A"
    text = str(value)
    replacements = {
        "₹": "INR ",
        "→": "->",
        "←": "<-",
        "▲": "+",
        "▼": "-",
        "—": "-",
        "–": "-",
        "°": " deg ",
        "✓": "[OK]",
        "⚠": "[ALERT]",
        "💡": "",
        "•": "-",
        "×": "x",
        "≥": ">=",
        "≤": "<=",
    }
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    return text.encode("latin-1", "replace").decode("latin-1")


class EnergyReportPDF(FPDF):
    def header(self):
        self.set_x(self.l_margin)
        self.set_font("Helvetica", "B", 13)
        self.set_text_color(30, 64, 175)
        self.cell(0, 7, "EnergyAdvisor - Household Energy Report", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_font("Helvetica", "", 8.5)
        self.set_text_color(100, 116, 139)
        self.cell(
            0,
            5,
            "Synthetic Demonstration Dataset | Local AI Prototype (Python + Ollama / Llama 3.1)",
            new_x=XPos.LMARGIN,
            new_y=YPos.NEXT,
        )
        self.set_draw_color(203, 213, 225)
        self.line(10, self.get_y() + 1, 200, self.get_y() + 1)
        self.ln(4)

    def footer(self):
        self.set_y(-13)
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(120, 120, 120)
        self.cell(
            0,
            8,
            f"EnergyAdvisor Conference Prototype | Page {self.page_no()}",
            align="C",
        )


def _section_heading(pdf, title):
    pdf.ln(2)
    pdf.set_x(pdf.l_margin)
    pdf.set_font("Helvetica", "B", 11)
    pdf.set_fill_color(241, 245, 249)
    pdf.set_text_color(15, 23, 42)
    pdf.cell(0, 7, pdf_safe(title), new_x=XPos.LMARGIN, new_y=YPos.NEXT, fill=True)
    pdf.ln(1.5)


def _kv_line(pdf, label, value):
    pdf.set_x(pdf.l_margin)
    pdf.set_font("Helvetica", "B", 9)
    pdf.set_text_color(51, 65, 85)
    label_w = 52
    pdf.cell(label_w, 5.5, pdf_safe(label + ":"), new_x=XPos.RIGHT, new_y=YPos.TOP)
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(15, 23, 42)
    remaining_w = max(40.0, pdf.w - pdf.r_margin - pdf.get_x())
    pdf.multi_cell(remaining_w, 5.5, pdf_safe(value), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_x(pdf.l_margin)


def generate_household_pdf_report(analysis_data, agent_data, live_weather_data):
    """
    Generate a single-household PDF report bytes buffer using verified backend data.
    Contains only the selected household's data.
    """
    pdf = EnergyReportPDF()
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.add_page()

    user = analysis_data.get("user") or {}
    bc = analysis_data.get("bill_change") or {}
    dec = analysis_data.get("december_mtd")
    completed_bills = analysis_data.get("completed_bills") or []
    appliances = analysis_data.get("appliances_breakdown") or []
    weather_hist = analysis_data.get("weather") or {}
    tariff = analysis_data.get("tariff_analysis") or {}
    explanation = analysis_data.get("explanation") or ""
    tips = analysis_data.get("tips") or []

    generated_at = datetime.now(IST).strftime("%Y-%m-%d %H:%M IST")
    display_city = user.get("display_city") or user.get("city", "Unknown")

    # 1. Profile & Reporting Period
    _section_heading(pdf, "1. Household Demo Profile & Reporting Period")
    _kv_line(pdf, "Household Profile", f"{user.get('name', 'Unknown')} ({user.get('user_id', '')}) - Synthetic Demo Profile")
    _kv_line(pdf, "City", display_city)
    _kv_line(pdf, "Comparison Period", f"{bc.get('month_prev', 'N/A')} -> {bc.get('month_curr', 'N/A')} (Completed Months)")
    if dec:
        _kv_line(
            pdf,
            "Current Partial Month",
            f"{dec.get('billing_period')} Month-to-Date as of {dec.get('as_of_date')} ({dec.get('days_elapsed')}/{dec.get('days_in_month')} days)",
        )
    _kv_line(pdf, "Report Generated", generated_at)

    # 2. Completed Bill & Consumption Comparison
    _section_heading(pdf, "2. Completed Monthly Comparison")
    _kv_line(
        pdf,
        f"Latest ({bc.get('month_curr', 'Curr')})",
        f"INR {bc.get('curr_amount', 0):,.2f} | {bc.get('curr_kwh', 0)} kWh",
    )
    _kv_line(
        pdf,
        f"Previous ({bc.get('month_prev', 'Prev')})",
        f"INR {bc.get('prev_amount', 0):,.2f} | {bc.get('prev_kwh', 0)} kWh",
    )
    _kv_line(
        pdf,
        "Consumption Change",
        f"{bc.get('consumption_change_kwh', 0):+.2f} kWh ({bc.get('consumption_pct_change', 0):+.2f}%)",
    )
    _kv_line(
        pdf,
        "Bill Change",
        f"INR {bc.get('amount_change_inr', 0):+,.2f} ({bc.get('amount_pct_change', 0):+.2f}%)",
    )

    if dec:
        _section_heading(pdf, "3. December 2026 Month-to-Date & Estimate (Partial Period)")
        _kv_line(
            pdf,
            "Month-to-Date Usage",
            f"{dec.get('mtd_consumption_kwh', 0)} kWh ({dec.get('daily_avg_kwh', 0)} kWh/day over {dec.get('days_elapsed')} days)",
        )
        _kv_line(
            pdf,
            "Est. Month-End Usage",
            f"{dec.get('projected_month_end_kwh', 0)} kWh (Estimated Projection)",
        )
        _kv_line(
            pdf,
            "Est. Month-End Bill",
            f"INR {dec.get('projected_month_end_bill_inr', 0):,.2f} (Tariff Estimate, Approximate)",
        )
        _kv_line(pdf, "Estimation Method", dec.get("estimation_method", ""))

    # 4. Monthly Consumption Summary Table
    _section_heading(pdf, "4. Monthly Consumption Summary (Jan-Nov Completed + Dec MTD)")
    pdf.set_x(pdf.l_margin)
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.set_fill_color(226, 232, 240)
    col_w = [48, 36, 42, 64]
    headers = ["Billing Period", "Consumption (kWh)", "Bill Amount (INR)", "Status / Record Type"]
    for w, h in zip(col_w, headers):
        pdf.cell(w, 6.5, h, border=1, fill=True)
    pdf.ln()

    pdf.set_font("Helvetica", "", 8.5)
    for b in completed_bills:
        pdf.set_x(pdf.l_margin)
        pdf.cell(col_w[0], 5.8, pdf_safe(b.get("billing_period", "")), border=1)
        pdf.cell(col_w[1], 5.8, pdf_safe(f"{b.get('consumption_kwh', 0):.1f}"), border=1, align="R")
        amt = b.get("amount_inr")
        amt_str = f"INR {amt:,.2f}" if amt is not None else "N/A"
        pdf.cell(col_w[2], 5.8, pdf_safe(amt_str), border=1, align="R")
        pdf.cell(col_w[3], 5.8, pdf_safe(f"{b.get('payment_status', '')} (Completed Demo)"), border=1)
        pdf.ln()

    if dec:
        pdf.set_x(pdf.l_margin)
        pdf.set_font("Helvetica", "I", 8.5)
        pdf.cell(col_w[0], 5.8, pdf_safe(f"{dec.get('billing_period')} (MTD)"), border=1)
        pdf.cell(col_w[1], 5.8, pdf_safe(f"{dec.get('mtd_consumption_kwh', 0):.1f}"), border=1, align="R")
        pdf.cell(col_w[2], 5.8, pdf_safe(f"~INR {dec.get('mtd_estimated_bill_inr', 0):,.2f}"), border=1, align="R")
        pdf.cell(col_w[3], 5.8, pdf_safe("Partial MTD Estimate (Not Final Bill)"), border=1)
        pdf.ln()

    # 5. Appliance-wise Consumption & Estimated Cost
    _section_heading(pdf, "5. Appliance-wise Consumption & Estimated Cost")
    pdf.set_x(pdf.l_margin)
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.set_fill_color(226, 232, 240)
    app_w = [54, 24, 26, 32, 32, 22]
    app_headers = ["Appliance", "Wattage", "Hrs/Day", "Est. kWh/Mo", "Est. Cost/Mo", "MoM %"]
    for w, h in zip(app_w, app_headers):
        pdf.cell(w, 6.5, h, border=1, fill=True)
    pdf.ln()

    pdf.set_font("Helvetica", "", 8.5)
    sorted_apps = sorted(appliances, key=lambda a: a.get("estimated_monthly_consumption_kwh", 0), reverse=True)
    for app in sorted_apps:
        pdf.set_x(pdf.l_margin)
        pct = app.get("pct_change")
        pct_str = f"{pct:+.1f}%" if pct is not None else "N/A"
        pdf.cell(app_w[0], 5.8, pdf_safe(app.get("name", "")), border=1)
        pdf.cell(app_w[1], 5.8, pdf_safe(f"{app.get('wattage', 0)} W"), border=1, align="R")
        pdf.cell(app_w[2], 5.8, pdf_safe(f"{app.get('daily_usage_hours', 0):.1f}"), border=1, align="R")
        pdf.cell(app_w[3], 5.8, pdf_safe(f"{app.get('estimated_monthly_consumption_kwh', 0):.1f}"), border=1, align="R")
        pdf.cell(app_w[4], 5.8, pdf_safe(f"INR {app.get('estimated_monthly_cost_inr', 0):,.2f}"), border=1, align="R")
        pdf.cell(app_w[5], 5.8, pdf_safe(pct_str), border=1, align="R")
        pdf.ln()

    # 6. Weather Context
    _section_heading(pdf, "6. Weather Context (Historical Monthly vs Live)")
    wp = weather_hist.get("april") or {}
    wc = weather_hist.get("may") or {}
    _kv_line(
        pdf,
        f"Historical ({bc.get('month_prev')})",
        f"{wp.get('avg_temp_c', 'N/A')} deg C, {wp.get('humidity_pct', 'N/A')}% humidity ({wp.get('weather_condition', 'N/A')})",
    )
    _kv_line(
        pdf,
        f"Historical ({bc.get('month_curr')})",
        f"{wc.get('avg_temp_c', 'N/A')} deg C, {wc.get('humidity_pct', 'N/A')}% humidity ({wc.get('weather_condition', 'N/A')})",
    )
    if live_weather_data and live_weather_data.get("available") and live_weather_data.get("current"):
        cur = live_weather_data["current"]
        stale_tag = " [Stale Cached]" if live_weather_data.get("is_stale") else " [Live]"
        _kv_line(
            pdf,
            "Current Live Weather",
            f"{cur.get('temperature_c')} deg C (feels like {cur.get('feels_like_c')} deg C), "
            f"{cur.get('condition')}, Humidity {cur.get('humidity_pct')}%, Wind {cur.get('wind_speed_kmh')} km/h{stale_tag}",
        )
        _kv_line(pdf, "Weather Timestamp", live_weather_data.get("last_updated", "N/A"))
    else:
        err = (live_weather_data or {}).get("error") or "Live weather service unavailable."
        _kv_line(pdf, "Current Live Weather", f"Unavailable ({err})")

    # 7. Tariff Information
    _section_heading(pdf, "7. Tariff Analysis & Tiered Estimation")
    _kv_line(pdf, "Utility Provider", tariff.get("provider", bc.get("tariff_provider", "N/A")))
    _kv_line(pdf, "Energy Charges (Slabs)", f"INR {tariff.get('energy_charges_inr', 0):,.2f}")
    _kv_line(pdf, "Fixed Charges", f"INR {tariff.get('fixed_charge_inr', 0):,.2f}")
    _kv_line(pdf, "Other Configured Charges", f"INR {tariff.get('other_charges_inr', 0):,.2f}")
    _kv_line(
        pdf,
        "Estimated Tariff Total",
        f"INR {tariff.get('estimated_total_inr', 0):,.2f} (vs Supplied Demo Bill: INR {bc.get('curr_amount', 0):,.2f})",
    )
    if tariff.get("is_approximate"):
        missing = ", ".join(tariff.get("missing_inputs") or [])
        _kv_line(pdf, "Approximation Note", f"Approximate estimate; unconfigured inputs: {missing}")

    # 8. AI Explanation & Recommendations
    _section_heading(pdf, "8. AI Advisory Summary & Recommendations")
    ai_source = analysis_data.get("ai_source", "deterministic_fallback")
    _kv_line(pdf, "Advisory Source", "Ollama / Llama 3.1" if ai_source == "ollama" else "Deterministic Rule-Based Fallback")
    pdf.set_x(pdf.l_margin)
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(30, 41, 59)
    pdf.multi_cell(pdf.epw, 5, pdf_safe(explanation), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(1.5)
    for idx, tip in enumerate(tips, start=1):
        pdf.set_x(pdf.l_margin)
        pdf.multi_cell(pdf.epw, 5, pdf_safe(f"{idx}. {tip}"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    # 9. Energy Monitoring Agent Findings
    _section_heading(pdf, "9. Energy Monitoring Agent Findings")
    if agent_data and agent_data.get("status") == "alert":
        _kv_line(pdf, "Agent Status", f"ALERT ({agent_data.get('severity', 'Moderate')} Severity)")
        _kv_line(pdf, "Observation Period", f"{agent_data.get('month_prev')} -> {agent_data.get('month_curr')}")
        _kv_line(pdf, "Thresholds Crossed", ", ".join(agent_data.get("crossed_threshold_labels") or []))
        _kv_line(pdf, "Detected Issue", agent_data.get("issue", ""))
        _kv_line(pdf, "Main Contributor", f"{agent_data.get('main_contributor')} ({agent_data.get('main_contributor_kwh')} kWh/mo)")
        _kv_line(pdf, "Recommended Action", agent_data.get("recommended_action", ""))
        if agent_data.get("llm_insight"):
            _kv_line(pdf, "LLM Explanation", agent_data.get("llm_insight"))
    else:
        _kv_line(pdf, "Agent Status", "Normal (No threshold anomaly detected)")
        _kv_line(pdf, "Observation Period", f"{(agent_data or {}).get('month_prev', bc.get('month_prev'))} -> {(agent_data or {}).get('month_curr', bc.get('month_curr'))}")
        _kv_line(pdf, "Summary", (agent_data or {}).get("message", "Consumption and bill changes are within configured thresholds."))

    raw = pdf.output()
    return bytes(raw)
