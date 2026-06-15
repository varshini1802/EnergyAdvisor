# EnergyAdvisor - AI-Powered Home Energy Advisory System

## Project Overview

EnergyAdvisor is a web-based Home Energy Advisory System that helps users understand electricity bill changes and receive personalized energy-saving recommendations.

The system analyzes billing history, appliance usage, weather conditions, and electricity tariff information to explain fluctuations in energy consumption and provide actionable conservation tips.

An integrated AI chatbot allows users to ask energy-related questions and receive personalized guidance based on their household energy profile.

---

## Features

* Electricity bill analysis and comparison
* Appliance-wise energy consumption estimation
* Appliance-wise cost estimation in Indian Rupees (₹)
* Weather impact analysis
* Tariff slab analysis
* AI-generated bill explanations
* Personalized energy-saving recommendations
* Interactive AI chatbot
* Energy usage visualizations using Chart.js
* Fully local AI inference using Ollama and Llama 3.1

---

## Technology Stack

### Frontend

* HTML
* CSS
* JavaScript
* Chart.js

### Backend

* Python
* Flask

### AI Model

* Llama 3.1 (Local Large Language Model)

### Local LLM Runtime

* Ollama

### Data Storage

* JSON Files

---

## Project Structure

```text
energy_advisor/
│
├── app.py
├── requirements.txt
├── README.md
│
├── data/
│   ├── users.json
│   ├── bills.json
│   ├── weather.json
│   └── tariff.json
│
└── templates/
    └── index.html
```

---

## How the System Works

1. User selects a household profile.
2. The application analyzes:

   * Billing history
   * Appliance usage
   * Weather conditions
   * Electricity tariff slabs
3. The backend creates contextual prompts.
4. Prompts are sent to the local Llama 3.1 model through Ollama.
5. The model generates:

   * Bill explanations
   * Personalized energy-saving recommendations
   * Chatbot responses
6. Results are displayed through an interactive dashboard.

---

## AI Concepts Used

* Generative AI
* Large Language Models (LLMs)
* Prompt Engineering
* Context-Aware Personalization
* Conversational AI
* Agentic Analysis Workflow

---

## Installation

### 1. Clone the Repository

```bash
git clone <your-repository-url>
cd energy_advisor
```

### 2. Create Virtual Environment

```bash
python -m venv .venv
```

### 3. Activate Virtual Environment

#### Windows

```bash
.venv\Scripts\activate
```

#### Linux / macOS

```bash
source .venv/bin/activate
```

### 4. Install Dependencies

```bash
pip install -r requirements.txt
```

---

## Install Ollama

Download and install Ollama from:

https://ollama.com

---

## Download Llama 3.1 Model

```bash
ollama pull llama3.1
```

Verify installation:

```bash
ollama list
```

---

## Start Ollama

```bash
ollama serve
```

If you receive:

```text
address already in use
```

Ollama is already running.

---

## Run the Application

```bash
python app.py
```

Open:

```text
http://127.0.0.1:5000
```

---

## Sample Users

### Priya - Bangalore

* Air Conditioner
* Refrigerator
* Geyser

### Rahul - Chennai

* Air Conditioner
* Refrigerator
* Washing Machine

### Anita - Delhi

* Geyser
* Refrigerator
* Washing Machine

---

## Expected Output

The system provides:

* Electricity bill explanations
* Appliance-wise energy usage analysis
* Appliance-wise cost estimates
* Personalized energy-saving recommendations
* AI-powered energy consultation through chatbot interaction

---

## Future Scope

* Smart meter integration
* Real-time energy monitoring
* Mobile application deployment
* Electricity bill forecasting
* Renewable energy recommendations
* Retrieval-Augmented Generation (RAG) integration

---

## Project Domain

Energy & Utilities

### Sub-domain

Customer Energy Advisor

### AI Focus

LLM Personalization

### Business Function

Customer Engagement

---

## Author

Developed as an individual AI/ML project for academic and learning purposes.
