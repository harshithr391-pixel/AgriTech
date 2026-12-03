import asyncio
import json
import os
import re
import time
from datetime import datetime, timezone
from typing import List, Optional

import httpx
import uvicorn
from bson import ObjectId
from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from google import genai
from google.genai import types
from pydantic import BaseModel
from pymongo import MongoClient, ReturnDocument

load_dotenv()

app = FastAPI(title="AgriTech Smart Farming API", version="3.2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash").strip()
DATA_GOV_API_KEY = os.getenv(
    "DATA_GOV_API_KEY",
    "579b464db66ec23bdd000001cc291d62f61d40dc53fb4f79cf103d79",
).strip()
AGMARKNET_RESOURCE_URL = "https://api.data.gov.in/resource/9ef84268-d588-465a-a308-a864a43d0070"

market_cache = {"timestamp": 0.0, "records": []}

MONGO_URI = os.getenv("MONGO_URI") or os.getenv("MONGODB_URI") or ""
mongo_client = None
db = None

fallback_scans: List[dict] = [
    {
        "id": "seed-1",
        "crop_name": "Tomato",
        "disease_name": "Early Blight",
        "is_healthy": False,
        "confidence": 96.4,
        "pesticide": "Mancozeb 75% WP or Chlorothalonil",
        "dosage": "2.0 g per liter of water (foliar spray every 7-10 days)",
        "organic_remedy": "Neem oil (3 ml/L) + Trichoderma viride bio-fungicide",
        "symptoms": "Dark brown concentric rings on older lower leaves with yellow halos.",
        "preventive_measures": [
            "Remove infected lower leaves immediately",
            "Avoid overhead sprinkler irrigation",
            "Practice 2-year crop rotation with non-solanaceous crops",
        ],
        "timestamp": "2026-12-01T08:30:00Z",
    }
]

SEED_CROPS_INFO = [
    {
        "id": "crop-seed-1",
        "name": "Paddy (Sona Masoori)",
        "scientific_name": "Oryza sativa",
        "season": "Kharif (Monsoon)",
        "soil_type": "Clay Loam / Alluvial Soil",
        "water_req": "High (Standing Water / Frequent)",
        "duration": "125–135 days",
        "expected_yield": "22–26 Quintals / Acre",
        "notes": "Maintain 2–5 cm water depth during tillering; apply NPK 100:50:50 kg/ha.",
    },
    {
        "id": "crop-seed-2",
        "name": "Ragi (Finger Millet)",
        "scientific_name": "Eleusine coracana",
        "season": "Kharif (Monsoon)",
        "soil_type": "Red Loamy / Sandy Loam",
        "water_req": "Low (Rainfed / Drought Tolerant)",
        "duration": "110–120 days",
        "expected_yield": "12–16 Quintals / Acre",
        "notes": "Drought-resilient Karnataka staple; treat seeds with Azospirillum.",
    },
    {
        "id": "crop-seed-3",
        "name": "Tomato (Hybrid)",
        "scientific_name": "Solanum lycopersicum",
        "season": "Perennial / All-Season",
        "soil_type": "Well-Drained Sandy Loam (pH 6.0–7.0)",
        "water_req": "Moderate (450–650 mm)",
        "duration": "90–110 days",
        "expected_yield": "180–240 Quintals / Acre",
        "notes": "Stake plants at 30 days and use drip irrigation to prevent Early/Late Blight.",
    },
]

SEED_MARKET_PRICES = [
    # --- 1. CEREALS & MILLETS ---
    {"crop": "Paddy (Rice)", "category": "Cereals & Millets", "variety": "Sona Masoori", "mandi": "Raichur APMC, Karnataka", "min_price": 2650, "max_price": 3100, "modal_price": 2900, "unit": "Quintal", "trend": "up"},
    {"crop": "Paddy (Basmati)", "category": "Cereals & Millets", "variety": "1121 Steam", "mandi": "Karnal Mandi, Haryana", "min_price": 3850, "max_price": 4450, "modal_price": 4180, "unit": "Quintal", "trend": "up"},
    {"crop": "Paddy (Common)", "category": "Cereals & Millets", "variety": "IR-64 Parboiled", "mandi": "Thanjavur Mandi, Tamil Nadu", "min_price": 2250, "max_price": 2540, "modal_price": 2380, "unit": "Quintal", "trend": "stable"},
    {"crop": "Wheat", "category": "Cereals & Millets", "variety": "Sharbati", "mandi": "Indore Mandi, Madhya Pradesh", "min_price": 2480, "max_price": 2820, "modal_price": 2640, "unit": "Quintal", "trend": "up"},
    {"crop": "Wheat", "category": "Cereals & Millets", "variety": "Lokwan Bold", "mandi": "Rajkot APMC, Gujarat", "min_price": 2420, "max_price": 2710, "modal_price": 2560, "unit": "Quintal", "trend": "stable"},
    {"crop": "Maize", "category": "Cereals & Millets", "variety": "Yellow Hybrid", "mandi": "Davangere APMC, Karnataka", "min_price": 2050, "max_price": 2350, "modal_price": 2210, "unit": "Quintal", "trend": "stable"},
    {"crop": "Barley (Jau)", "category": "Cereals & Millets", "variety": "Feed / Malting", "mandi": "Jaipur Mandi, Rajasthan", "min_price": 2020, "max_price": 2340, "modal_price": 2180, "unit": "Quintal", "trend": "up"},
    {"crop": "Jowar (Sorghum)", "category": "Cereals & Millets", "variety": "Maldandi White", "mandi": "Vijayapura APMC, Karnataka", "min_price": 3100, "max_price": 3650, "modal_price": 3380, "unit": "Quintal", "trend": "up"},
    {"crop": "Bajra (Pearl Millet)", "category": "Cereals & Millets", "variety": "Desi / Hybrid", "mandi": "Alwar Mandi, Rajasthan", "min_price": 2350, "max_price": 2680, "modal_price": 2520, "unit": "Quintal", "trend": "stable"},
    {"crop": "Ragi (Finger Millet)", "category": "Cereals & Millets", "variety": "Indaf-8", "mandi": "Tumakuru APMC, Karnataka", "min_price": 3400, "max_price": 3950, "modal_price": 3700, "unit": "Quintal", "trend": "up"},
    {"crop": "Foxtail Millet (Navane)", "category": "Cereals & Millets", "variety": "Unpolished Grain", "mandi": "Ballari APMC, Karnataka", "min_price": 3600, "max_price": 4300, "modal_price": 3950, "unit": "Quintal", "trend": "up"},
    {"crop": "Little Millet (Same)", "category": "Cereals & Millets", "variety": "Organic Grade", "mandi": "Dindigul Mandi, Tamil Nadu", "min_price": 3800, "max_price": 4500, "modal_price": 4150, "unit": "Quintal", "trend": "stable"},
    {"crop": "Kodo Millet (Arka)", "category": "Cereals & Millets", "variety": "Whole Grain", "mandi": "Mandla Mandi, Madhya Pradesh", "min_price": 3200, "max_price": 3850, "modal_price": 3520, "unit": "Quintal", "trend": "up"},
    {"crop": "Barnyard Millet (Sanwa)", "category": "Cereals & Millets", "variety": "Cleaned FAQ", "mandi": "Almora Mandi, Uttarakhand", "min_price": 3500, "max_price": 4100, "modal_price": 3800, "unit": "Quintal", "trend": "stable"},

    # --- 2. PULSES ---
    {"crop": "Tur / Arhar Dal", "category": "Pulses", "variety": "Red Gram Whole", "mandi": "Kalaburagi APMC, Karnataka", "min_price": 7400, "max_price": 8250, "modal_price": 7850, "unit": "Quintal", "trend": "up"},
    {"crop": "Bengal Gram (Chana)", "category": "Pulses", "variety": "Desi", "mandi": "Latur APMC, Maharashtra", "min_price": 5650, "max_price": 6200, "modal_price": 5940, "unit": "Quintal", "trend": "up"},
    {"crop": "Kabuli Chana (Chickpea)", "category": "Pulses", "variety": "Dollar Bold", "mandi": "Indore Mandi, Madhya Pradesh", "min_price": 8800, "max_price": 10400, "modal_price": 9650, "unit": "Quintal", "trend": "up"},
    {"crop": "Green Gram (Moong)", "category": "Pulses", "variety": "Chamki Whole", "mandi": "Gadag APMC, Karnataka", "min_price": 7600, "max_price": 8400, "modal_price": 8050, "unit": "Quintal", "trend": "stable"},
    {"crop": "Black Gram (Urad)", "category": "Pulses", "variety": "FAQ Bold", "mandi": "Bidar APMC, Karnataka", "min_price": 7100, "max_price": 7900, "modal_price": 7520, "unit": "Quintal", "trend": "down"},
    {"crop": "Lentil (Masur)", "category": "Pulses", "variety": "Red Bold", "mandi": "Sagar Mandi, Madhya Pradesh", "min_price": 6600, "max_price": 7250, "modal_price": 6980, "unit": "Quintal", "trend": "up"},
    {"crop": "Rajma (Kidney Beans)", "category": "Pulses", "variety": "Chitra / Jammu Red", "mandi": "Pune APMC, Maharashtra", "min_price": 8400, "max_price": 9800, "modal_price": 9100, "unit": "Quintal", "trend": "up"},
    {"crop": "Horse Gram (Kulthi)", "category": "Pulses", "variety": "Desi Brown", "mandi": "Hassan APMC, Karnataka", "min_price": 4600, "max_price": 5300, "modal_price": 4950, "unit": "Quintal", "trend": "stable"},
    {"crop": "Cowpea (Lobia)", "category": "Pulses", "variety": "White / Red", "mandi": "Mysuru APMC, Karnataka", "min_price": 5800, "max_price": 6600, "modal_price": 6200, "unit": "Quintal", "trend": "stable"},
    {"crop": "Dry Peas (Matar)", "category": "Pulses", "variety": "White / Green", "mandi": "Kanpur Mandi, Uttar Pradesh", "min_price": 4400, "max_price": 5100, "modal_price": 4750, "unit": "Quintal", "trend": "up"},

    # --- 3. VEGETABLES ---
    {"crop": "Tomato", "category": "Vegetables", "variety": "Hybrid (Nati/Hybrid)", "mandi": "Kolar APMC, Karnataka", "min_price": 1800, "max_price": 2450, "modal_price": 2150, "unit": "Quintal", "trend": "up"},
    {"crop": "Tomato", "category": "Vegetables", "variety": "Desi Local", "mandi": "Madanapalle APMC, Andhra Pradesh", "min_price": 1650, "max_price": 2250, "modal_price": 1950, "unit": "Quintal", "trend": "up"},
    {"crop": "Onion", "category": "Vegetables", "variety": "Nasik Red", "mandi": "Lasalgaon APMC, Maharashtra", "min_price": 2100, "max_price": 2850, "modal_price": 2500, "unit": "Quintal", "trend": "up"},
    {"crop": "Onion", "category": "Vegetables", "variety": "Bangalore Rose", "mandi": "Chikkaballapur APMC, Karnataka", "min_price": 2300, "max_price": 3100, "modal_price": 2700, "unit": "Quintal", "trend": "up"},
    {"crop": "Potato", "category": "Vegetables", "variety": "Jyoti", "mandi": "Hassan APMC, Karnataka", "min_price": 1500, "max_price": 1950, "modal_price": 1750, "unit": "Quintal", "trend": "stable"},
    {"crop": "Potato", "category": "Vegetables", "variety": "Kufri Bahar", "mandi": "Agra Mandi, Uttar Pradesh", "min_price": 1350, "max_price": 1780, "modal_price": 1580, "unit": "Quintal", "trend": "stable"},
    {"crop": "Brinjal (Eggplant)", "category": "Vegetables", "variety": "Purple Round / Bottle", "mandi": "Bengaluru APMC, Karnataka", "min_price": 1600, "max_price": 2300, "modal_price": 1950, "unit": "Quintal", "trend": "stable"},
    {"crop": "Cabbage", "category": "Vegetables", "variety": "Green Round", "mandi": "Belagavi APMC, Karnataka", "min_price": 900, "max_price": 1450, "modal_price": 1200, "unit": "Quintal", "trend": "down"},
    {"crop": "Cauliflower", "category": "Vegetables", "variety": "Snowball", "mandi": "Pune APMC, Maharashtra", "min_price": 1400, "max_price": 2100, "modal_price": 1780, "unit": "Quintal", "trend": "up"},
    {"crop": "Okra (Bhindi)", "category": "Vegetables", "variety": "Tender Green", "mandi": "Mysuru APMC, Karnataka", "min_price": 2400, "max_price": 3200, "modal_price": 2800, "unit": "Quintal", "trend": "up"},
    {"crop": "Carrot", "category": "Vegetables", "variety": "Ooty Red", "mandi": "Chikkaballapur APMC, Karnataka", "min_price": 2200, "max_price": 2900, "modal_price": 2550, "unit": "Quintal", "trend": "stable"},
    {"crop": "Capsicum (Bell Pepper)", "category": "Vegetables", "variety": "Green / Colored", "mandi": "Bengaluru APMC, Karnataka", "min_price": 2800, "max_price": 3900, "modal_price": 3350, "unit": "Quintal", "trend": "up"},
    {"crop": "French Beans", "category": "Vegetables", "variety": "Ring / Bush", "mandi": "Kolar APMC, Karnataka", "min_price": 3100, "max_price": 4200, "modal_price": 3650, "unit": "Quintal", "trend": "up"},
    {"crop": "Green Peas (Matar)", "category": "Vegetables", "variety": "Fresh Pod", "mandi": "Shimla Mandi, Himachal Pradesh", "min_price": 3500, "max_price": 4800, "modal_price": 4150, "unit": "Quintal", "trend": "up"},
    {"crop": "Bitter Gourd (Karela)", "category": "Vegetables", "variety": "Long Green", "mandi": "Nashik APMC, Maharashtra", "min_price": 2200, "max_price": 3000, "modal_price": 2600, "unit": "Quintal", "trend": "stable"},
    {"crop": "Bottle Gourd (Lauki)", "category": "Vegetables", "variety": "Hybrid Long", "mandi": "Ahmedabad APMC, Gujarat", "min_price": 1100, "max_price": 1650, "modal_price": 1380, "unit": "Quintal", "trend": "stable"},
    {"crop": "Ridge Gourd (Turai)", "category": "Vegetables", "variety": "Tender", "mandi": "Hyderabad Mandi, Telangana", "min_price": 1900, "max_price": 2600, "modal_price": 2250, "unit": "Quintal", "trend": "up"},
    {"crop": "Drumstick (Moringa)", "category": "Vegetables", "variety": "PKM-1", "mandi": "Oddanchatram, Tamil Nadu", "min_price": 3400, "max_price": 4900, "modal_price": 4100, "unit": "Quintal", "trend": "up"},
    {"crop": "Cucumber (Kheera)", "category": "Vegetables", "variety": "Green / Salad", "mandi": "Bengaluru APMC, Karnataka", "min_price": 1200, "max_price": 1800, "modal_price": 1500, "unit": "Quintal", "trend": "stable"},
    {"crop": "Beetroot", "category": "Vegetables", "variety": "Dark Red", "mandi": "Ooty Mandi, Tamil Nadu", "min_price": 1700, "max_price": 2300, "modal_price": 2000, "unit": "Quintal", "trend": "stable"},
    {"crop": "Radish (Mooli)", "category": "Vegetables", "variety": "White Long", "mandi": "Azadpur Mandi, Delhi", "min_price": 950, "max_price": 1450, "modal_price": 1200, "unit": "Quintal", "trend": "down"},
    {"crop": "Pumpkin (Kaddu)", "category": "Vegetables", "variety": "Red / Green", "mandi": "Bhubaneswar Mandi, Odisha", "min_price": 1000, "max_price": 1500, "modal_price": 1250, "unit": "Quintal", "trend": "stable"},
    {"crop": "Sweet Potato", "category": "Vegetables", "variety": "Red Skin", "mandi": "Belagavi APMC, Karnataka", "min_price": 1800, "max_price": 2400, "modal_price": 2100, "unit": "Quintal", "trend": "up"},
    {"crop": "Spinach / Leafy Greens", "category": "Vegetables", "variety": "Palak / Coriander", "mandi": "Bengaluru APMC, Karnataka", "min_price": 1400, "max_price": 2200, "modal_price": 1800, "unit": "Quintal", "trend": "up"},

    # --- 4. FRUITS ---
    {"crop": "Banana", "category": "Fruits", "variety": "Yelakki", "mandi": "Bengaluru APMC, Karnataka", "min_price": 3200, "max_price": 4100, "modal_price": 3650, "unit": "Quintal", "trend": "up"},
    {"crop": "Banana", "category": "Fruits", "variety": "Grand Naine (G9)", "mandi": "Jalgaon APMC, Maharashtra", "min_price": 1450, "max_price": 1950, "modal_price": 1700, "unit": "Quintal", "trend": "stable"},
    {"crop": "Mango", "category": "Fruits", "variety": "Alphonso / Badami", "mandi": "Ramanagara APMC, Karnataka", "min_price": 4500, "max_price": 6200, "modal_price": 5400, "unit": "Quintal", "trend": "up"},
    {"crop": "Mango", "category": "Fruits", "variety": "Banganapalli / Totapuri", "mandi": "Chittoor Mandi, Andhra Pradesh", "min_price": 2800, "max_price": 3900, "modal_price": 3350, "unit": "Quintal", "trend": "up"},
    {"crop": "Pomegranate", "category": "Fruits", "variety": "Bhagwa", "mandi": "Solapur APMC, Maharashtra", "min_price": 6500, "max_price": 8800, "modal_price": 7600, "unit": "Quintal", "trend": "up"},
    {"crop": "Grapes", "category": "Fruits", "variety": "Thompson Seedless", "mandi": "Vijayapura APMC, Karnataka", "min_price": 4200, "max_price": 5600, "modal_price": 4900, "unit": "Quintal", "trend": "stable"},
    {"crop": "Apple", "category": "Fruits", "variety": "Royal Delicious", "mandi": "Azadpur Mandi, Delhi", "min_price": 6800, "max_price": 9500, "modal_price": 8200, "unit": "Quintal", "trend": "up"},
    {"crop": "Orange / Mandarin", "category": "Fruits", "variety": "Nagpur Santra", "mandi": "Nagpur APMC, Maharashtra", "min_price": 3200, "max_price": 4400, "modal_price": 3800, "unit": "Quintal", "trend": "up"},
    {"crop": "Sweet Lime (Mosambi)", "category": "Fruits", "variety": "Nucellar", "mandi": "Anantapur APMC, Andhra Pradesh", "min_price": 2600, "max_price": 3500, "modal_price": 3050, "unit": "Quintal", "trend": "stable"},
    {"crop": "Papaya", "category": "Fruits", "variety": "Red Lady", "mandi": "Anantapur APMC, Andhra Pradesh", "min_price": 1300, "max_price": 1850, "modal_price": 1600, "unit": "Quintal", "trend": "stable"},
    {"crop": "Watermelon", "category": "Fruits", "variety": "Kiran / Striped", "mandi": "Kolar APMC, Karnataka", "min_price": 1100, "max_price": 1650, "modal_price": 1380, "unit": "Quintal", "trend": "up"},
    {"crop": "Guava", "category": "Fruits", "variety": "Allahabad Safeda / Taiwan", "mandi": "Prayagraj Mandi, Uttar Pradesh", "min_price": 2400, "max_price": 3300, "modal_price": 2850, "unit": "Quintal", "trend": "up"},
    {"crop": "Sapota (Chikoo)", "category": "Fruits", "variety": "Kalipatti", "mandi": "Dharwad APMC, Karnataka", "min_price": 2200, "max_price": 3000, "modal_price": 2600, "unit": "Quintal", "trend": "stable"},
    {"crop": "Pineapple", "category": "Fruits", "variety": "Vazhakulam Queen", "mandi": "Ernakulam Mandi, Kerala", "min_price": 2900, "max_price": 3700, "modal_price": 3300, "unit": "Quintal", "trend": "up"},
    {"crop": "Lemon / Acid Lime", "category": "Fruits", "variety": "Kagzi", "mandi": "Vijayapura APMC, Karnataka", "min_price": 3600, "max_price": 5200, "modal_price": 4400, "unit": "Quintal", "trend": "up"},

    # --- 5. OILSEEDS ---
    {"crop": "Groundnut", "category": "Oilseeds", "variety": "G20 Bold Pods", "mandi": "Challakere APMC, Karnataka", "min_price": 5800, "max_price": 6650, "modal_price": 6250, "unit": "Quintal", "trend": "up"},
    {"crop": "Soybean", "category": "Oilseeds", "variety": "Yellow JS-335", "mandi": "Ujjain Mandi, Madhya Pradesh", "min_price": 4450, "max_price": 4950, "modal_price": 4720, "unit": "Quintal", "trend": "stable"},
    {"crop": "Sunflower", "category": "Oilseeds", "variety": "Hybrid Seed", "mandi": "Koppal APMC, Karnataka", "min_price": 5400, "max_price": 6100, "modal_price": 5780, "unit": "Quintal", "trend": "up"},
    {"crop": "Mustard", "category": "Oilseeds", "variety": "Black Bold", "mandi": "Alwar Mandi, Rajasthan", "min_price": 5900, "max_price": 6550, "modal_price": 6240, "unit": "Quintal", "trend": "up"},
    {"crop": "Sesame (Til)", "category": "Oilseeds", "variety": "White Bold", "mandi": "Unjha APMC, Gujarat", "min_price": 11800, "max_price": 13600, "modal_price": 12700, "unit": "Quintal", "trend": "up"},
    {"crop": "Castor Seed", "category": "Oilseeds", "variety": "Hybrid", "mandi": "Patan APMC, Gujarat", "min_price": 5850, "max_price": 6350, "modal_price": 6100, "unit": "Quintal", "trend": "stable"},
    {"crop": "Copra (Dry Coconut)", "category": "Oilseeds", "variety": "Ball / Milling", "mandi": "Tiptur APMC, Karnataka", "min_price": 11200, "max_price": 12900, "modal_price": 12100, "unit": "Quintal", "trend": "up"},
    {"crop": "Safflower (Kusum)", "category": "Oilseeds", "variety": "FAQ", "mandi": "Gadag APMC, Karnataka", "min_price": 4900, "max_price": 5500, "modal_price": 5200, "unit": "Quintal", "trend": "stable"},

    # --- 6. SPICES & CONDIMENTS ---
    {"crop": "Green Chilli", "category": "Spices", "variety": "G4 / Bullet", "mandi": "Guntur Mandi, Andhra Pradesh", "min_price": 3200, "max_price": 4100, "modal_price": 3650, "unit": "Quintal", "trend": "up"},
    {"crop": "Dry Red Chilli", "category": "Spices", "variety": "Byadgi Dabbi", "mandi": "Byadgi APMC, Karnataka", "min_price": 16500, "max_price": 22500, "modal_price": 19500, "unit": "Quintal", "trend": "up"},
    {"crop": "Dry Red Chilli", "category": "Spices", "variety": "Teja S17", "mandi": "Guntur Mandi, Andhra Pradesh", "min_price": 14800, "max_price": 18200, "modal_price": 16500, "unit": "Quintal", "trend": "stable"},
    {"crop": "Turmeric", "category": "Spices", "variety": "Salem Finger", "mandi": "Erode Mandi, Tamil Nadu", "min_price": 13200, "max_price": 15400, "modal_price": 14300, "unit": "Quintal", "trend": "up"},
    {"crop": "Turmeric", "category": "Spices", "variety": "Nizamabad Bulb", "mandi": "Nizamabad Mandi, Telangana", "min_price": 12100, "max_price": 13900, "modal_price": 13000, "unit": "Quintal", "trend": "up"},
    {"crop": "Ginger (Fresh)", "category": "Spices", "variety": "Rio-de-Janeiro", "mandi": "Shivamogga APMC, Karnataka", "min_price": 4800, "max_price": 6200, "modal_price": 5500, "unit": "Quintal", "trend": "down"},
    {"crop": "Garlic", "category": "Spices", "variety": "Ooty / Riyawan", "mandi": "Mandsaur Mandi, Madhya Pradesh", "min_price": 8500, "max_price": 11500, "modal_price": 9900, "unit": "Quintal", "trend": "up"},
    {"crop": "Coriander Seed (Dhania)", "category": "Spices", "variety": "Eagle / Scooter", "mandi": "Kota Mandi, Rajasthan", "min_price": 6800, "max_price": 7900, "modal_price": 7350, "unit": "Quintal", "trend": "up"},
    {"crop": "Cumin (Jeera)", "category": "Spices", "variety": "Singapore Bold", "mandi": "Unjha APMC, Gujarat", "min_price": 23500, "max_price": 27200, "modal_price": 25400, "unit": "Quintal", "trend": "up"},
    {"crop": "Fennel (Saunf)", "category": "Spices", "variety": "Green Export", "mandi": "Unjha APMC, Gujarat", "min_price": 9200, "max_price": 11800, "modal_price": 10500, "unit": "Quintal", "trend": "stable"},
    {"crop": "Fenugreek (Methi)", "category": "Spices", "variety": "FAQ", "mandi": "Neemuch Mandi, Madhya Pradesh", "min_price": 5400, "max_price": 6200, "modal_price": 5800, "unit": "Quintal", "trend": "stable"},
    {"crop": "Black Pepper", "category": "Spices", "variety": "Malabar Garbled", "mandi": "Kochi Mandi, Kerala", "min_price": 61000, "max_price": 65500, "modal_price": 63200, "unit": "Quintal", "trend": "up"},
    {"crop": "Cardamom (Elaichi)", "category": "Spices", "variety": "8mm Bold Green", "mandi": "Vandanmedu Auction, Kerala", "min_price": 215000, "max_price": 248000, "modal_price": 232000, "unit": "Quintal", "trend": "up"},
    {"crop": "Tamarind (Imli)", "category": "Spices", "variety": "Chintapalli Flower", "mandi": "Hindupur APMC, Andhra Pradesh", "min_price": 8200, "max_price": 11400, "modal_price": 9800, "unit": "Quintal", "trend": "up"},

    # --- 7. DRY FRUITS & NUTS ---
    {"crop": "Cashew Nut (Raw)", "category": "Dry Fruits & Nuts", "variety": "Mangalore / Goa", "mandi": "Mangaluru APMC, Karnataka", "min_price": 12500, "max_price": 15200, "modal_price": 13900, "unit": "Quintal", "trend": "up"},
    {"crop": "Raisins (Kishmish)", "category": "Dry Fruits & Nuts", "variety": "Sangli Green", "mandi": "Sangli APMC, Maharashtra", "min_price": 14000, "max_price": 21000, "modal_price": 17500, "unit": "Quintal", "trend": "up"},
    {"crop": "Almond (Badam)", "category": "Dry Fruits & Nuts", "variety": "Kashmiri Kagzi", "mandi": "Srinagar Mandi, J&K", "min_price": 48000, "max_price": 58000, "modal_price": 53000, "unit": "Quintal", "trend": "stable"},
    {"crop": "Walnut (Akhrot)", "category": "Dry Fruits & Nuts", "variety": "In-Shell Medium", "mandi": "Anantnag Mandi, J&K", "min_price": 26000, "max_price": 34000, "modal_price": 30000, "unit": "Quintal", "trend": "stable"},

    # --- 8. CASH & PLANTATION CROPS ---
    {"crop": "Cotton", "category": "Cash & Plantation", "variety": "Long Staple (Shankar-6)", "mandi": "Rajkot APMC, Gujarat", "min_price": 6800, "max_price": 7450, "modal_price": 7150, "unit": "Quintal", "trend": "up"},
    {"crop": "Cotton", "category": "Cash & Plantation", "variety": "Bunny Brahma", "mandi": "Raichur APMC, Karnataka", "min_price": 6650, "max_price": 7300, "modal_price": 6980, "unit": "Quintal", "trend": "stable"},
    {"crop": "Arecanut (Supari)", "category": "Cash & Plantation", "variety": "Rashi Idi", "mandi": "Sirsi APMC, Karnataka", "min_price": 44000, "max_price": 49500, "modal_price": 46800, "unit": "Quintal", "trend": "up"},
    {"crop": "Arecanut (Supari)", "category": "Cash & Plantation", "variety": "Chali White", "mandi": "Puttur APMC, Karnataka", "min_price": 38500, "max_price": 43000, "modal_price": 40800, "unit": "Quintal", "trend": "stable"},
    {"crop": "Coffee Beans", "category": "Cash & Plantation", "variety": "Arabica Parchment", "mandi": "Chikkamagaluru, Karnataka", "min_price": 36000, "max_price": 41500, "modal_price": 38800, "unit": "Quintal", "trend": "up"},
    {"crop": "Coffee Beans", "category": "Cash & Plantation", "variety": "Robusta Cherry", "mandi": "Kodagu (Coorg), Karnataka", "min_price": 22500, "max_price": 26000, "modal_price": 24200, "unit": "Quintal", "trend": "up"},
    {"crop": "Sugarcane", "category": "Cash & Plantation", "variety": "CO-86032 (FRP)", "mandi": "Mandya APMC, Karnataka", "min_price": 315, "max_price": 355, "modal_price": 340, "unit": "Quintal", "trend": "stable"},
    {"crop": "Jute (Raw)", "category": "Cash & Plantation", "variety": "TD-5 Grade", "mandi": "Cooch Behar, West Bengal", "min_price": 5100, "max_price": 5650, "modal_price": 5380, "unit": "Quintal", "trend": "up"},
    {"crop": "Natural Rubber", "category": "Cash & Plantation", "variety": "RSS-4 Sheet", "mandi": "Kottayam Mandi, Kerala", "min_price": 17800, "max_price": 19200, "modal_price": 18500, "unit": "Quintal", "trend": "up"},
]

SEED_EQUIPMENT = [
    {"id": "eq-1", "name": "Mahindra 575 DI Tractor (45 HP)", "category": "Tractor", "rate": "₹850 / hour", "location": "Mandya, Karnataka", "owner": "Ramesh Gowda", "contact": "+91 98450 11223", "available": True},
    {"id": "eq-2", "name": "Agri-Drone Sprayer (16L Tank)", "category": "Sprayer", "rate": "₹500 / acre", "location": "Tumakuru, Karnataka", "owner": "KisanTech Rentals", "contact": "+91 99001 44556", "available": True},
    {"id": "eq-3", "name": "6-Feet Heavy Duty Rotavator", "category": "Tillage", "rate": "₹600 / hour", "location": "Belagavi, Karnataka", "owner": "Suresh Patil", "contact": "+91 94480 77889", "available": True},
]

SEED_BUYER_LEADS = [
    {"id": "lead-1", "buyer_name": "FreshBasket Retail Pvt Ltd", "crop": "Tomato (Grade A)", "quantity": "5 Tons", "offered_price": "₹2,350 / Quintal", "location": "Bengaluru, Karnataka", "contact": "+91 80 4123 9900"},
    {"id": "lead-2", "buyer_name": "Deccan Agro Exports", "crop": "Sona Masoori Rice", "quantity": "20 Tons", "offered_price": "₹3,050 / Quintal", "location": "Hyderabad, Telangana", "contact": "+91 40 2345 6789"},
    {"id": "lead-3", "buyer_name": "SpiceRoute Processing", "crop": "G4 Green Chilli", "quantity": "3 Tons", "offered_price": "₹3,800 / Quintal", "location": "Guntur, Andhra Pradesh", "contact": "+91 863 221 4433"},
]

if MONGO_URI:
    try:
        mongo_client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
        mongo_client.admin.command("ping")
        db = mongo_client["agritech_db"]
        print("Connected to MongoDB Atlas successfully.")
        if db["crops"].count_documents({}) == 0:
            db["crops"].insert_many([{k: v for k, v in item.items() if k != "id"} for item in SEED_CROPS_INFO])
        if db["equipment"].count_documents({}) == 0:
            db["equipment"].insert_many([dict(item) for item in SEED_EQUIPMENT])
        if db["buyer_leads"].count_documents({}) == 0:
            db["buyer_leads"].insert_many([dict(item) for item in SEED_BUYER_LEADS])
    except Exception as exc:
        print(f"MongoDB connection warning (using in-memory fallback): {exc}")
        db = None


def serialize_docs(cursor) -> List[dict]:
    items = []
    for doc in cursor:
        doc["id"] = str(doc.pop("_id", doc.get("id", "")))
        items.append(doc)
    return items


def clean_price(val) -> int:
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return 0


def classify_commodity(name: str) -> str:
    n = name.lower()
    if any(k in n for k in ["paddy", "rice", "wheat", "maize", "jowar", "bajra", "ragi", "barley", "millet", "sorghum", "oats"]):
        return "Cereals & Millets"
    if any(k in n for k in ["dal", "gram", "moong", "urad", "masur", "lentil", "peas", "rajma", "bean", "arhar", "tur", "cowpea", "kulthi"]):
        return "Pulses"
    if any(k in n for k in ["mango", "banana", "apple", "orange", "grape", "pomegranate", "papaya", "guava", "melon", "pineapple", "lemon", "lime", "sapota", "chikoo", "mosambi", "litchi", "jackfruit", "pear", "plum"]):
        return "Fruits"
    if any(k in n for k in ["groundnut", "soybean", "soya", "mustard", "sunflower", "sesame", "til", "castor", "copra", "coconut", "linseed", "safflower"]):
        return "Oilseeds"
    if any(k in n for k in ["chilli", "turmeric", "ginger", "garlic", "coriander", "cumin", "jeera", "fennel", "fenugreek", "methi", "pepper", "cardamom", "clove", "tamarind", "ajwain"]):
        return "Spices"
    if any(k in n for k in ["cashew", "almond", "walnut", "raisin", "pistachio"]):
        return "Dry Fruits & Nuts"
    if any(k in n for k in ["cotton", "arecanut", "coffee", "tea", "sugarcane", "jute", "rubber", "tobacco"]):
        return "Cash & Plantation"
    return "Vegetables"


def normalize_crop_doc(doc: dict) -> dict:
    doc_id = str(doc.get("_id", doc.get("id", "")))
    name = (
        doc.get("name")
        or doc.get("crop_name")
        or doc.get("crop")
        or doc.get("title")
        or "Unnamed Crop"
    )
    scientific = (
        doc.get("scientific_name")
        or doc.get("botanical_name")
        or doc.get("variety")
        or doc.get("category")
        or ""
    )
    season = doc.get("season") or doc.get("growing_season") or "All-Season"
    soil = doc.get("soil_type") or doc.get("soil") or doc.get("ideal_soil") or "Loamy Soil"
    water = doc.get("water_req") or doc.get("water") or doc.get("irrigation") or "Moderate"
    duration = doc.get("duration") or doc.get("harvest_days") or doc.get("growth_period") or "90–120 days"
    expected_yield = doc.get("expected_yield") or doc.get("yield") or "Standard Yield"
    notes = (
        doc.get("notes")
        or doc.get("description")
        or doc.get("fertilizer")
        or doc.get("tips")
        or ""
    )
    return {
        "id": doc_id,
        "name": str(name),
        "scientific_name": str(scientific),
        "season": str(season),
        "soil_type": str(soil),
        "water_req": str(water),
        "duration": str(duration),
        "expected_yield": str(expected_yield),
        "notes": str(notes),
    }


def resolve_crops_collection():
    if db is None or mongo_client is None:
        return None
    explicit_db = os.getenv("MONGO_DB_NAME", "").strip()
    explicit_col = os.getenv("MONGO_CROPS_COLLECTION", "").strip()
    if explicit_db and explicit_col:
        return mongo_client[explicit_db][explicit_col]

    default_col = db["crops"]
    if default_col.count_documents({}) > 3:
        return default_col

    try:
        for db_name in mongo_client.list_database_names():
            if db_name in ("admin", "local", "config"):
                continue
            candidate_db = mongo_client[db_name]
            for col_name in candidate_db.list_collection_names():
                if any(k in col_name.lower() for k in ("crop", "plant", "agri")):
                    col = candidate_db[col_name]
                    if col.count_documents({}) > 3:
                        return col
    except Exception as exc:
        print(f"Collection discovery warning: {exc}")

    return default_col


class CropInfoCreate(BaseModel):
    name: str
    scientific_name: Optional[str] = ""
    season: str
    soil_type: str
    water_req: Optional[str] = "Moderate (450–650 mm)"
    duration: Optional[str] = "100–120 days"
    expected_yield: Optional[str] = "15–20 Quintals / Acre"
    notes: Optional[str] = ""


class EquipmentCreate(BaseModel):
    name: str
    category: str
    rate: str
    location: str
    owner: str
    contact: str


class BuyerLeadCreate(BaseModel):
    buyer_name: str
    crop: str
    quantity: str
    offered_price: str
    location: str
    contact: str


@app.api_route("/", methods=["GET", "HEAD"])
def health_check():
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    use_vertex = os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "false").lower() == "true"
    return {
        "status": "AgriTech API Running",
        "database": "connected" if db is not None else "in-memory",
        "gemini_configured": bool(api_key),
        "gemini_model": GEMINI_MODEL,
        "live_mandi_api": bool(DATA_GOV_API_KEY),
        "catalog_commodities": len(SEED_MARKET_PRICES),
        "api_mode": "vertexai" if use_vertex else "ai-studio",
    }


@app.get("/crops")
def get_crops_info():
    col = resolve_crops_collection()
    if col is not None:
        try:
            if col.count_documents({}) == 0:
                col.insert_many([{k: v for k, v in item.items() if k != "id"} for item in SEED_CROPS_INFO])
            docs = list(col.find().sort("_id", -1))
            return [normalize_crop_doc(doc) for doc in docs]
        except Exception as exc:
            print(f"MongoDB /crops read warning: {exc}")
    return SEED_CROPS_INFO


@app.post("/crops")
def create_crop_info(crop: CropInfoCreate):
    record = crop.model_dump()
    record["created_at"] = datetime.now(timezone.utc).isoformat()
    col = resolve_crops_collection()
    if col is not None:
        try:
            res = col.insert_one(dict(record))
            record["_id"] = res.inserted_id
            return normalize_crop_doc(record)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Database insert failed: {exc}")
    record["id"] = f"crop-mem-{len(SEED_CROPS_INFO) + 1}"
    SEED_CROPS_INFO.insert(0, record)
    return record


@app.put("/crops/{crop_id}")
def update_crop_info(crop_id: str, crop: CropInfoCreate):
    updates = crop.model_dump()
    updates["updated_at"] = datetime.now(timezone.utc).isoformat()
    col = resolve_crops_collection()
    if col is not None:
        try:
            query = {"_id": ObjectId(crop_id)} if ObjectId.is_valid(crop_id) else {"_id": crop_id}
            existing = col.find_one(query)
            if existing is None:
                raise HTTPException(status_code=404, detail="Crop document not found.")

            # Keep legacy alias fields synchronized if the original document used them
            if "crop_name" in existing:
                updates["crop_name"] = updates["name"]
            if "crop" in existing:
                updates["crop"] = updates["name"]
            if "soil" in existing:
                updates["soil"] = updates["soil_type"]
            if "ideal_soil" in existing:
                updates["ideal_soil"] = updates["soil_type"]
            if "water" in existing:
                updates["water"] = updates["water_req"]
            if "yield" in existing:
                updates["yield"] = updates["expected_yield"]
            if "description" in existing:
                updates["description"] = updates["notes"]

            updated_doc = col.find_one_and_update(
                query,
                {"$set": updates},
                return_document=ReturnDocument.AFTER,
            )
            return normalize_crop_doc(updated_doc)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Database update failed: {exc}")

    for item in SEED_CROPS_INFO:
        if item.get("id") == crop_id:
            item.update(updates)
            return item
    raise HTTPException(status_code=404, detail="Crop not found.")


@app.delete("/crops/{crop_id}")
def delete_crop_info(crop_id: str):
    col = resolve_crops_collection()
    if col is not None:
        try:
            query = {"_id": ObjectId(crop_id)} if ObjectId.is_valid(crop_id) else {"_id": crop_id}
            col.delete_one(query)
            return {"deleted": True, "id": crop_id}
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Database delete failed: {exc}")
    SEED_CROPS_INFO[:] = [c for c in SEED_CROPS_INFO if c.get("id") != crop_id]
    return {"deleted": True, "id": crop_id}


@app.post("/analyze-leaf")
async def analyze_leaf(file: UploadFile = File(...)):
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise HTTPException(
            status_code=500,
            detail="GEMINI_API_KEY is missing in Render Environment Variables.",
        )

    image_bytes = await file.read()
    if not image_bytes:
        raise HTTPException(status_code=400, detail="Uploaded image file is empty.")

    mime_type = file.content_type or "image/jpeg"
    if not mime_type.startswith("image/"):
        mime_type = "image/jpeg"

    prompt = """
    You are an expert agricultural plant pathologist for Indian farmers.
    Analyze this crop leaf photo and return ONLY a valid JSON object with these exact keys:
    {
      "crop_name": "Identified crop name (e.g. Tomato, Rice, Potato, Cotton, or Unknown Crop)",
      "disease_name": "Specific disease name, or 'Healthy Leaf' if no disease is visible",
      "is_healthy": true or false,
      "confidence": numeric confidence percentage between 70 and 99.9,
      "symptoms": "Clear 1-2 sentence description of visible leaf symptoms",
      "pesticide": "Recommended chemical fungicide/pesticide active ingredient (or 'None required' if healthy)",
      "dosage": "Exact mixing dosage per liter of water and spray interval",
      "organic_remedy": "Practical organic or bio-control treatment",
      "preventive_measures": ["Tip 1", "Tip 2", "Tip 3"]
    }
    """

    use_vertex = os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "false").lower() == "true"
    client = genai.Client(api_key=api_key, vertexai=use_vertex)

    candidate_models = [GEMINI_MODEL, GEMINI_MODEL, "gemini-3.5-flash-lite"]
    response = None
    last_exc = None

    for attempt, model_name in enumerate(candidate_models):
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=[
                    types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
                    prompt,
                ],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.2,
                ),
            )
            if response and response.text:
                break
        except Exception as exc:
            last_exc = exc
            err_str = str(exc)
            if ("503" in err_str or "UNAVAILABLE" in err_str or "429" in err_str) and attempt < len(candidate_models) - 1:
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
            raise HTTPException(
                status_code=500,
                detail=f"Gemini Vision analysis failed: {exc}",
            )

    if not response or not response.text:
        raise HTTPException(
            status_code=500,
            detail=f"Gemini Vision analysis failed after retries: {last_exc}",
        )

    raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", response.text.strip())

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to parse AI response as JSON: {exc}",
        )

    result = {
        "crop_name": parsed.get("crop_name", "Crop Leaf"),
        "disease_name": parsed.get("disease_name", "Analysis Complete"),
        "is_healthy": bool(parsed.get("is_healthy", False)),
        "confidence": float(parsed.get("confidence", 92.0)),
        "symptoms": parsed.get("symptoms", "Visible leaf pattern analyzed."),
        "pesticide": parsed.get("pesticide", "Consult local Krishi Vigyan Kendra"),
        "dosage": parsed.get("dosage", "Follow label instructions"),
        "organic_remedy": parsed.get("organic_remedy", "Neem oil foliar spray (3 ml/L)"),
        "preventive_measures": parsed.get(
            "preventive_measures",
            ["Maintain field sanitation", "Ensure proper drainage"],
        ),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    if db is not None:
        try:
            inserted = db["leaf_scans"].insert_one(dict(result))
            result["id"] = str(inserted.inserted_id)
        except Exception:
            result["id"] = f"mem-{len(fallback_scans) + 1}"
            fallback_scans.insert(0, result)
    else:
        result["id"] = f"mem-{len(fallback_scans) + 1}"
        fallback_scans.insert(0, result)

    return result


@app.get("/scan-history")
def get_scan_history(limit: int = Query(5, ge=1, le=50)):
    if db is not None:
        try:
            docs = serialize_docs(
                db["leaf_scans"].find().sort("timestamp", -1).limit(limit)
            )
            if docs:
                return docs
        except Exception:
            pass
    return fallback_scans[:limit]


@app.get("/market-prices")
async def get_market_prices(
    limit: int = Query(500, ge=1, le=1000),
    crop: Optional[str] = None,
    category: Optional[str] = None,
    state: Optional[str] = None,
):
    live_items = []
    if DATA_GOV_API_KEY:
        now = time.time()
        if not market_cache["records"] or (now - market_cache["timestamp"] > 1800):
            try:
                params = {
                    "api-key": DATA_GOV_API_KEY,
                    "format": "json",
                    "limit": 400,
                }
                headers = {
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
                    "Accept": "application/json",
                }
                transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0")
                async with httpx.AsyncClient(
                    transport=transport,
                    timeout=10.0,
                    verify=False,
                    follow_redirects=True,
                ) as client:
                    resp = await client.get(
                        AGMARKNET_RESOURCE_URL, params=params, headers=headers
                    )
                    data = resp.json()
                    raw_records = data.get("records") or []
                    formatted = []
                    for r in raw_records:
                        comm = r.get("commodity", "Unknown")
                        formatted.append({
                            "crop": comm,
                            "category": classify_commodity(comm),
                            "variety": r.get("variety", "FAQ / Standard"),
                            "mandi": f"{r.get('market', '')}, {r.get('district', '')}, {r.get('state', '')}".replace(", ,", ",").strip(", "),
                            "min_price": clean_price(r.get("min_price")),
                            "max_price": clean_price(r.get("max_price")),
                            "modal_price": clean_price(r.get("modal_price")),
                            "unit": "Quintal",
                            "trend": "up",
                            "is_live": True,
                            "arrival_date": r.get("arrival_date", ""),
                        })
                    if formatted:
                        market_cache["records"] = formatted
                        market_cache["timestamp"] = now
            except Exception as exc:
                print(f"Agmarknet server-side fetch skipped (browser fallback active): {type(exc).__name__}")
        live_items = market_cache["records"]

    catalog_items = [{**item, "is_live": False} for item in SEED_MARKET_PRICES]
    combined = live_items + catalog_items

    if crop:
        q = crop.lower()
        combined = [
            i for i in combined
            if q in i["crop"].lower()
            or q in i["mandi"].lower()
            or q in i.get("variety", "").lower()
        ]
    if category and category.lower() != "all":
        if category.lower() == "live":
            combined = [i for i in combined if i.get("is_live")]
        else:
            combined = [i for i in combined if i.get("category", "").lower() == category.lower()]
    if state and state.lower() != "all":
        combined = [i for i in combined if state.lower() in i["mandi"].lower()]

    return combined[:limit]


def describe_weather_code(code: int) -> str:
    if code == 0:
        return "Clear Sunny Sky"
    if code in (1, 2):
        return "Partly Cloudy"
    if code == 3:
        return "Overcast Clouds"
    if code in (45, 48):
        return "Misty / Foggy"
    if code in (51, 53, 55, 56, 57):
        return "Light Drizzle"
    if code in (61, 63, 65, 66, 67, 80, 81, 82):
        return "Rain Showers"
    if code in (95, 96, 99):
        return "Thunderstorm"
    return "Fair Weather"


@app.get("/weather")
async def get_weather(
    city: str = Query("Bengaluru"),
    lat: Optional[float] = None,
    lon: Optional[float] = None,
):
    resolved_city = city
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            if lat is None or lon is None:
                geo_resp = await client.get(
                    "https://geocoding-api.open-meteo.com/v1/search",
                    params={"name": city, "count": 1, "language": "en", "format": "json"},
                )
                geo_data = geo_resp.json()
                results = geo_data.get("results") or []
                if not results:
                    raise HTTPException(status_code=404, detail=f"City '{city}' not found.")
                lat = results[0]["latitude"]
                lon = results[0]["longitude"]
                resolved_city = f"{results[0]['name']}, {results[0].get('admin1', results[0].get('country', ''))}".strip(", ")

            weather_resp = await client.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": "temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,precipitation,weather_code,is_day",
                    "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                    "timezone": "auto",
                },
            )
            w_data = weather_resp.json()
            current = w_data.get("current", {})
            daily = w_data.get("daily", {})

            temp = current.get("temperature_2m", 28.0)
            feels_like = current.get("apparent_temperature", temp)
            humidity = current.get("relative_humidity_2m", 60)
            wind = current.get("wind_speed_10m", 10.0)
            weather_code = int(current.get("weather_code", 1))
            is_day = int(current.get("is_day", 1))
            rain_prob = (daily.get("precipitation_probability_max") or [15])[0]

            if rain_prob >= 50 or current.get("precipitation", 0) > 0:
                advisory = "Hold pesticide/fertilizer spraying: high rain probability will wash away foliar sprays."
            elif wind > 18:
                advisory = "Caution: High wind speed causes spray drift. Wait for calm early morning or evening hours."
            elif temp > 34:
                advisory = "High heat alert: Spray fungicides or nutrients before 9:30 AM or after 4:30 PM to prevent leaf scorch."
            else:
                advisory = "Ideal spraying window: Low wind and moderate temperature ensure maximum foliar absorption."

            return {
                "city": resolved_city,
                "latitude": lat,
                "longitude": lon,
                "temperature_c": temp,
                "feels_like_c": feels_like,
                "humidity_percent": humidity,
                "wind_kmh": wind,
                "rain_probability": rain_prob,
                "weather_code": weather_code,
                "is_day": is_day,
                "condition_text": describe_weather_code(weather_code),
                "temp_max": (daily.get("temperature_2m_max") or [temp + 2])[0],
                "temp_min": (daily.get("temperature_2m_min") or [temp - 5])[0],
                "spray_advisory": advisory,
            }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Weather fetch failed: {exc}")


@app.get("/equipment")
def get_equipment():
    if db is not None:
        try:
            docs = serialize_docs(db["equipment"].find())
            if docs:
                return docs
        except Exception:
            pass
    return SEED_EQUIPMENT


@app.post("/equipment")
def add_equipment(item: EquipmentCreate):
    record = item.model_dump()
    record["available"] = True
    if db is not None:
        try:
            res = db["equipment"].insert_one(dict(record))
            record["id"] = str(res.inserted_id)
            return record
        except Exception:
            pass
    record["id"] = f"eq-{len(SEED_EQUIPMENT) + 1}"
    SEED_EQUIPMENT.insert(0, record)
    return record


@app.get("/buyer-leads")
def get_buyer_leads():
    if db is not None:
        try:
            docs = serialize_docs(db["buyer_leads"].find())
            if docs:
                return docs
        except Exception:
            pass
    return SEED_BUYER_LEADS


@app.post("/buyer-leads")
def add_buyer_lead(lead: BuyerLeadCreate):
    record = lead.model_dump()
    if db is not None:
        try:
            res = db["buyer_leads"].insert_one(dict(record))
            record["id"] = str(res.inserted_id)
            return record
        except Exception:
            pass
    record["id"] = f"lead-{len(SEED_BUYER_LEADS) + 1}"
    SEED_BUYER_LEADS.insert(0, record)
    return record


if __name__ == "__main__":
    port = int(os.getenv("PORT", 8000))
    uvicorn.run("main:app", host="0.0.0.0", port=port, reload=False)