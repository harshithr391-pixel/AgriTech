import json
import os
import re
import time
from datetime import datetime, timezone
from typing import List, Optional

import httpx
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from google import genai
from google.genai import types
from pydantic import BaseModel
from pymongo import MongoClient

load_dotenv()

app = FastAPI(title="AgriTech Smart Farming API", version="2.4.0")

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

# Cache live mandi prices for 30 minutes to keep frontend loads fast
market_cache = {"timestamp": 0.0, "records": []}

# --- Database Setup (MongoDB Atlas with In-Memory Fallback) ---
MONGO_URI = os.getenv("MONGO_URI") or os.getenv("MONGODB_URI") or ""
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

SEED_MARKET_PRICES = [
    # --- CEREALS & MILLETS ---
    {"crop": "Paddy (Rice)", "category": "Cereals", "variety": "Sona Masoori", "mandi": "Raichur APMC, Karnataka", "min_price": 2650, "max_price": 3100, "modal_price": 2900, "unit": "Quintal", "trend": "up"},
    {"crop": "Paddy (Basmati)", "category": "Cereals", "variety": "1121 Steam", "mandi": "Karnal Mandi, Haryana", "min_price": 3850, "max_price": 4450, "modal_price": 4180, "unit": "Quintal", "trend": "up"},
    {"crop": "Wheat", "category": "Cereals", "variety": "Sharbati", "mandi": "Indore Mandi, Madhya Pradesh", "min_price": 2480, "max_price": 2820, "modal_price": 2640, "unit": "Quintal", "trend": "up"},
    {"crop": "Maize", "category": "Cereals", "variety": "Yellow Hybrid", "mandi": "Davangere APMC, Karnataka", "min_price": 2050, "max_price": 2350, "modal_price": 2210, "unit": "Quintal", "trend": "stable"},
    {"crop": "Jowar (Sorghum)", "category": "Cereals", "variety": "Maldandi", "mandi": "Vijayapura APMC, Karnataka", "min_price": 3100, "max_price": 3650, "modal_price": 3380, "unit": "Quintal", "trend": "up"},
    {"crop": "Bajra (Pearl Millet)", "category": "Cereals", "variety": "Hybrid", "mandi": "Jaipur Mandi, Rajasthan", "min_price": 2350, "max_price": 2680, "modal_price": 2520, "unit": "Quintal", "trend": "stable"},
    {"crop": "Ragi (Finger Millet)", "category": "Cereals", "variety": "Indaf-8", "mandi": "Tumakuru APMC, Karnataka", "min_price": 3400, "max_price": 3950, "modal_price": 3700, "unit": "Quintal", "trend": "up"},

    # --- PULSES ---
    {"crop": "Tur / Arhar Dal", "category": "Pulses", "variety": "Red Gram", "mandi": "Kalaburagi APMC, Karnataka", "min_price": 7400, "max_price": 8250, "modal_price": 7850, "unit": "Quintal", "trend": "up"},
    {"crop": "Bengal Gram (Chana)", "category": "Pulses", "variety": "Desi", "mandi": "Latur APMC, Maharashtra", "min_price": 5650, "max_price": 6200, "modal_price": 5940, "unit": "Quintal", "trend": "up"},
    {"crop": "Green Gram (Moong)", "category": "Pulses", "variety": "Whole", "mandi": "Gadag APMC, Karnataka", "min_price": 7600, "max_price": 8400, "modal_price": 8050, "unit": "Quintal", "trend": "stable"},
    {"crop": "Black Gram (Urad)", "category": "Pulses", "variety": "FAQ", "mandi": "Bidar APMC, Karnataka", "min_price": 7100, "max_price": 7900, "modal_price": 7520, "unit": "Quintal", "trend": "down"},
    {"crop": "Lentil (Masur)", "category": "Pulses", "variety": "Bold", "mandi": "Sagar Mandi, Madhya Pradesh", "min_price": 6600, "max_price": 7250, "modal_price": 6980, "unit": "Quintal", "trend": "up"},

    # --- VEGETABLES ---
    {"crop": "Tomato", "category": "Vegetables", "variety": "Hybrid", "mandi": "Kolar APMC, Karnataka", "min_price": 1800, "max_price": 2450, "modal_price": 2150, "unit": "Quintal", "trend": "up"},
    {"crop": "Onion", "category": "Vegetables", "variety": "Nasik Red", "mandi": "Lasalgaon APMC, Maharashtra", "min_price": 2100, "max_price": 2850, "modal_price": 2500, "unit": "Quintal", "trend": "up"},
    {"crop": "Potato", "category": "Vegetables", "variety": "Jyoti", "mandi": "Hassan APMC, Karnataka", "min_price": 1500, "max_price": 1950, "modal_price": 1750, "unit": "Quintal", "trend": "stable"},
    {"crop": "Brinjal", "category": "Vegetables", "variety": "Purple Round", "mandi": "Bengaluru APMC, Karnataka", "min_price": 1600, "max_price": 2300, "modal_price": 1950, "unit": "Quintal", "trend": "stable"},
    {"crop": "Cabbage", "category": "Vegetables", "variety": "Green", "mandi": "Belagavi APMC, Karnataka", "min_price": 900, "max_price": 1450, "modal_price": 1200, "unit": "Quintal", "trend": "down"},
    {"crop": "Cauliflower", "category": "Vegetables", "variety": "Snowball", "mandi": "Pune APMC, Maharashtra", "min_price": 1400, "max_price": 2100, "modal_price": 1780, "unit": "Quintal", "trend": "up"},
    {"crop": "Okra (Bhindi)", "category": "Vegetables", "variety": "Hybrid", "mandi": "Mysuru APMC, Karnataka", "min_price": 2400, "max_price": 3200, "modal_price": 2800, "unit": "Quintal", "trend": "up"},
    {"crop": "Carrot", "category": "Vegetables", "variety": "Ooty Red", "mandi": "Chikkaballapur APMC, Karnataka", "min_price": 2200, "max_price": 2900, "modal_price": 2550, "unit": "Quintal", "trend": "stable"},

    # --- FRUITS ---
    {"crop": "Banana", "category": "Fruits", "variety": "Yelakki", "mandi": "Bengaluru APMC, Karnataka", "min_price": 3200, "max_price": 4100, "modal_price": 3650, "unit": "Quintal", "trend": "up"},
    {"crop": "Mango", "category": "Fruits", "variety": "Alphonso / Badami", "mandi": "Ramanagara APMC, Karnataka", "min_price": 4500, "max_price": 6200, "modal_price": 5400, "unit": "Quintal", "trend": "up"},
    {"crop": "Pomegranate", "category": "Fruits", "variety": "Bhagwa", "mandi": "Solapur APMC, Maharashtra", "min_price": 6500, "max_price": 8800, "modal_price": 7600, "unit": "Quintal", "trend": "up"},
    {"crop": "Grapes", "category": "Fruits", "variety": "Thompson Seedless", "mandi": "Vijayapura APMC, Karnataka", "min_price": 4200, "max_price": 5600, "modal_price": 4900, "unit": "Quintal", "trend": "stable"},
    {"crop": "Papaya", "category": "Fruits", "variety": "Red Lady", "mandi": "Anantapur APMC, Andhra Pradesh", "min_price": 1300, "max_price": 1850, "modal_price": 1600, "unit": "Quintal", "trend": "stable"},

    # --- OILSEEDS ---
    {"crop": "Groundnut", "category": "Oilseeds", "variety": "G20 Bold", "mandi": "Challakere APMC, Karnataka", "min_price": 5800, "max_price": 6650, "modal_price": 6250, "unit": "Quintal", "trend": "up"},
    {"crop": "Soybean", "category": "Oilseeds", "variety": "Yellow", "mandi": "Ujjain Mandi, Madhya Pradesh", "min_price": 4450, "max_price": 4950, "modal_price": 4720, "unit": "Quintal", "trend": "stable"},
    {"crop": "Sunflower", "category": "Oilseeds", "variety": "Hybrid", "mandi": "Koppal APMC, Karnataka", "min_price": 5400, "max_price": 6100, "modal_price": 5780, "unit": "Quintal", "trend": "up"},
    {"crop": "Mustard", "category": "Oilseeds", "variety": "Black Bold", "mandi": "Alwar Mandi, Rajasthan", "min_price": 5900, "max_price": 6550, "modal_price": 6240, "unit": "Quintal", "trend": "up"},

    # --- SPICES ---
    {"crop": "Green Chilli", "category": "Spices", "variety": "G4", "mandi": "Guntur Mandi, Andhra Pradesh", "min_price": 3200, "max_price": 4100, "modal_price": 3650, "unit": "Quintal", "trend": "up"},
    {"crop": "Dry Red Chilli", "category": "Spices", "variety": "Byadgi Dabbi", "mandi": "Byadgi APMC, Karnataka", "min_price": 16500, "max_price": 22500, "modal_price": 19500, "unit": "Quintal", "trend": "up"},
    {"crop": "Turmeric", "category": "Spices", "variety": "Salem Finger", "mandi": "Erode Mandi, Tamil Nadu", "min_price": 13200, "max_price": 15400, "modal_price": 14300, "unit": "Quintal", "trend": "up"},
    {"crop": "Ginger (Fresh)", "category": "Spices", "variety": "Rio-de-Janeiro", "mandi": "Shivamogga APMC, Karnataka", "min_price": 4800, "max_price": 6200, "modal_price": 5500, "unit": "Quintal", "trend": "down"},
    {"crop": "Garlic", "category": "Spices", "variety": "Ooty / Desi", "mandi": "Mandsaur Mandi, Madhya Pradesh", "min_price": 8500, "max_price": 11500, "modal_price": 9900, "unit": "Quintal", "trend": "up"},

    # --- CASH & PLANTATION CROPS ---
    {"crop": "Cotton", "category": "Cash Crops", "variety": "Long Staple", "mandi": "Rajkot APMC, Gujarat", "min_price": 6800, "max_price": 7450, "modal_price": 7150, "unit": "Quintal", "trend": "up"},
    {"crop": "Arecanut (Supari)", "category": "Cash Crops", "variety": "Rashi Idi", "mandi": "Sirsi APMC, Karnataka", "min_price": 44000, "max_price": 49500, "modal_price": 46800, "unit": "Quintal", "trend": "up"},
    {"crop": "Sugarcane", "category": "Cash Crops", "variety": "CO-86032 (FRP)", "mandi": "Mandya APMC, Karnataka", "min_price": 315, "max_price": 355, "modal_price": 340, "unit": "Quintal", "trend": "stable"},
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
        if db["market_prices"].count_documents({}) == 0:
            db["market_prices"].insert_many([dict(item) for item in SEED_MARKET_PRICES])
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
        "api_mode": "vertexai" if use_vertex else "ai-studio",
    }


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
import asyncio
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
    limit: int = Query(200, ge=1, le=500),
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
                    "limit": 100,
                }
                if state:
                    params["filters[state]"] = state
                async with httpx.AsyncClient(timeout=12.0) as client:
                    resp = await client.get(AGMARKNET_RESOURCE_URL, params=params)
                    data = resp.json()
                    raw_records = data.get("records") or []
                    formatted = []
                    for r in raw_records:
                        formatted.append({
                            "crop": r.get("commodity", "Unknown"),
                            "category": "Live Agmarknet",
                            "variety": r.get("variety", "Standard"),
                            "mandi": f"{r.get('market', '')}, {r.get('state', '')}".strip(", "),
                            "min_price": clean_price(r.get("min_price")),
                            "max_price": clean_price(r.get("max_price")),
                            "modal_price": clean_price(r.get("modal_price")),
                            "unit": "Quintal",
                            "trend": "up",
                            "arrival_date": r.get("arrival_date", ""),
                        })
                    if formatted:
                        market_cache["records"] = formatted
                        market_cache["timestamp"] = now
            except Exception as exc:
                print(f"Live Agmarknet API warning: {exc}")
        live_items = market_cache["records"]

    combined = live_items + [dict(item) for item in SEED_MARKET_PRICES]

    if crop:
        combined = [i for i in combined if crop.lower() in i["crop"].lower() or crop.lower() in i["mandi"].lower()]
    if category and category.lower() != "all":
        combined = [i for i in combined if i.get("category", "").lower() == category.lower()]
    if state and state.lower() != "all":
        combined = [i for i in combined if state.lower() in i["mandi"].lower()]

    return combined[:limit]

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
                    "current": "temperature_2m,relative_humidity_2m,wind_speed_10m,precipitation,weather_code",
                    "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                    "timezone": "auto",
                },
            )
            w_data = weather_resp.json()
            current = w_data.get("current", {})
            daily = w_data.get("daily", {})

            temp = current.get("temperature_2m", 28.0)
            humidity = current.get("relative_humidity_2m", 60)
            wind = current.get("wind_speed_10m", 10.0)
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
                "humidity_percent": humidity,
                "wind_kmh": wind,
                "rain_probability": rain_prob,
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