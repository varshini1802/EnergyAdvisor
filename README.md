# EnergyAdvisor ⚡

EnergyAdvisor is a modern, dark-themed dashboard application that assists users in tracking, analyzing, and optimizing their home energy consumption. It combines local data (user profiles, appliances, billing history, weather, and utility tariffs) with the Google Gemini API to deliver tailored insights and actionable energy-saving suggestions.

---

## Features

- **Dynamic Interactive Dashboard**: Single-page dark theme optimized for both desktop and mobile viewports.
- **Consumption Trend Graphing**: Integrated with Chart.js to display chronological history of energy usage.
- **Appliance Load Analyzer**: Computes the percentage of overall monthly load drawn by each device.
- **AI advisory Summary**: Provides detailed narratives explaining bill increases/decreases, weather impacts, and utility tariff slabs.
- **Personalized Recommendations**: Dynamically recommends exactly 3 actionable saving tips.
- **Graceful Fallback Mode**: If the Gemini API key is missing or calls fail, a programmatic rules-based engine automatically computes explanation structures and tips.

---

## Project Structure

```text
energy_advisor/
├── app.py              # Flask application entry point & API routes
├── requirements.txt    # Python dependencies
├── .env.example        # Environment variable template
├── README.md           # Project documentation
├── data/               # Mock datasets in JSON format
│   ├── users.json      # User profiles & appliance usage details
│   ├── bills.json      # Energy bills history
│   ├── weather.json    # Climate logs per city
│   └── tariff.json     # Tariff blocks per utility
└── templates/
    └── index.html      # Frontend HTML template (Dashboard UI)
```

---

## Setup Instructions

### Prerequisites
Ensure you have **Python 3.10+** and `pip` installed.

### 1. Clone or Open the Directory
Navigate to the root directory of the application:
```bash
cd energy_advisor
```

### 2. Install Dependencies
Install all backend library requirements:
```bash
pip install -r requirements.txt
```

### 3. Environment Variable Setup
The application uses a `.env` file to retrieve the Gemini API key.

1. Copy the sample environment file to create a `.env` file:
   - **On Windows Command Prompt / PowerShell:**
     ```powershell
     copy .env.example .env
     ```
   - **On Linux / macOS:**
     ```bash
     cp .env.example .env
     ```
2. Open the newly created `.env` file and insert your Google Gemini API Key:
   ```text
   GEMINI_API_KEY=your_api_key_here
   ```
   *Note: If the key is left blank or unset, the application will run in rule-based fallback mode, displaying detailed mock calculations.*

---

## Run Instructions

Start the local Flask development server:
```bash
python app.py
```

After launching, the terminal will indicate:
```text
 * Running on http://127.0.0.1:5000
```
Open [http://127.0.0.1:5000/](http://127.0.0.1:5000/) in any web browser to view the interactive dashboard.

---

## API Documentation

### `GET /`
Renders the index dashboard UI template.

### `GET /api/users`
Returns a list of all user records.
- **Response Format:** `Array<User>`

### `GET /api/analyze/<user_id>`
Executes the 3-step energy analysis pipeline.
- **Parameter:** `user_id` (e.g. `usr_001`, `usr_002`, `usr_003`)
- **Response Format:**
```json
{
  "user": { ... },
  "bills": [ ... ],
  "weather": { ... },
  "appliances_breakdown": [ ... ],
  "bill_change": { ... },
  "explanation": "Friendly advisory text detailing bill factors...",
  "tips": [
    "Tip 1...",
    "Tip 2...",
    "Tip 3..."
  ]
}
```
