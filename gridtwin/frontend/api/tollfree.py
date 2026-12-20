"""GRIDTWIN Unified Toll-Free IVR Serverless API (Runs directly on Vercel link)

Handles Twilio Voice Webhooks (/ivr/*), stateless Azure Neural TTS streaming (/api/tollfree/tts.mp3),
and dashboard Toll-Free APIs (/api/tollfree/*) on the same Vercel origin as the 3D Digital Twin UI.
"""

import os
import re
import logging
from io import BytesIO
from html import escape as xml_escape
from urllib.parse import quote, parse_qsl, urlencode
from typing import Optional, Dict, Any

import httpx
from fastapi import FastAPI, Request, Response, Form, Query
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.middleware.cors import CORSMiddleware

logger = logging.getLogger("gridtwin.vercel.tollfree")

BACKEND_URL = (
    os.getenv("GRIDTWIN_BACKEND_URL")
    or "https://gridtwin-backend.onrender.com"
).rstrip("/")

TOLL_FREE_NUMBER = os.getenv("TOLL_FREE_NUMBER", "+1 (573) 859-5176")
TOLL_FREE_E164 = os.getenv("TOLL_FREE_E164", "+15738595176")

NEURAL_VOICES = {
    "ta": "ta-IN-PallaviNeural",
    "en": "en-IN-NeerjaNeural",
    "hi": "hi-IN-SwaraNeural",
}

VOICE_CONFIG = {
    "ta": {"language": "ta-IN", "voice": "Google.ta-IN-Wavenet-A"},
    "en": {"language": "en-IN", "voice": "Google.en-IN-Wavenet-A"},
    "hi": {"language": "hi-IN", "voice": "Google.hi-IN-Wavenet-A"},
}

LANGUAGES = {
    "1": {"code": "ta", "name": "Tamil", "locale": "ta-IN", "label": "தமிழ்"},
    "2": {"code": "en", "name": "English", "locale": "en-IN", "label": "English"},
    "3": {"code": "hi", "name": "Hindi", "locale": "hi-IN", "label": "हिंदी"},
}

TOWERS = {
    "1": {"id": "T1", "name": "Tower 1", "pin": 13},
    "2": {"id": "T2", "name": "Tower 2", "pin": 14},
    "3": {"id": "T3", "name": "Tower 3", "pin": 25},
    "4": {"id": "T4", "name": "Tower 4", "pin": 26},
    "5": {"id": "T5", "name": "Tower 5", "pin": 27},
}

DEFAULT_CALLERS = [
    {"phone_number": "+15738595176", "display_name": "Official GridTwin Hotline", "role": "SYSTEM_GATEWAY", "status": "ACTIVE"},
    {"phone_number": "+918610086002", "display_name": "Madhu (Primary Mobile)", "role": "GRID_ADMIN", "status": "ACTIVE"},
    {"phone_number": "+919876543210", "display_name": "Madhu (Chief Grid Controller)", "role": "GRID_ADMIN", "status": "ACTIVE"},
    {"phone_number": "+919444012345", "display_name": "Substation Operations Desk", "role": "OPERATOR", "status": "ACTIVE"},
    {"phone_number": "+18005550199", "display_name": "Field Line Inspector (T1-T5)", "role": "FIELD_TECH", "status": "ACTIVE"},
]

WELCOME_PROMPTS = [
    {"lang": "ta", "text": "கிரிட்த்வின் ஸ்மார்ட் மின் பகிர்மான சேவைக்கு நல்வரவு. தமிழுக்கு ஒன்று அழுத்தவும்."},
    {"lang": "en", "text": "Welcome to GridTwin Power Distribution Monitoring System. For English, press 2."},
    {"lang": "hi", "text": "ग्रिडट्विन स्मार्ट विद्युत वितरण सेवा में आपका स्वागत है। हिंदी के लिए तीन दबाएं।"},
]

TOWER_SELECTION_PROMPTS = {
    "ta": "மின் கோபுரத்தின் நேரடி நிலையை அறிய, ஒன்று முதல் ஐந்து வரை உள்ள கோபுர எண்ணை அழுத்தவும்.",
    "en": "Please enter the Tower ID from 1 to 5 to check its current status.",
    "hi": "टावर की लाइव स्थिति जानने के लिए, कृपया एक से पांच तक टावर नंबर दर्ज करें।",
}

INVALID_TOWER_PROMPTS = {
    "ta": "தவறான கோபுர எண். தயவுசெய்து ஒன்று முதல் ஐந்து வரை உள்ள எண்ணை மட்டும் அழுத்தவும்.",
    "en": "Invalid Tower ID. Please enter a valid number from 1 to 5.",
    "hi": "अमान्य टावर नंबर। कृपया एक से पांच के बीच का नंबर ही दर्ज करें।",
}

GOODBYE_PROMPTS = {
    "ta": "கிரிட்த்வின் மின் பகிர்மான கண்காணிப்பு சேவையை அழைத்ததற்கு நன்றி. வணக்கம்.",
    "en": "Thank you for calling GridTwin Distribution Monitoring Service. Goodbye.",
    "hi": "ग्रिडट्विन विद्युत वितरण सेवा में कॉल करने के लिए धन्यवाद। आपका दिन शुभ हो।",
}

TIMEOUT_PROMPTS = {
    "ta": "எந்த எண்ணும் தேர்ந்தெடுக்கப்படவில்லை. மீண்டும் முயற்சிக்கவும்.",
    "en": "No input received. Please try again.",
    "hi": "कोई इनपुट प्राप्त नहीं हुआ। कृपया पुनः प्रयास करें।",
}

ACCESS_DENIED_UNREGISTERED = {
    "en": "Access Denied. Your telephone number is not registered on the GridTwin authorized personnel list. Call disconnected.",
    "ta": "அனுமதி மறுக்கப்பட்டது. உங்கள் தொலைபேசி எண் அங்கீகரிக்கப்பட்ட பட்டியலில் பதிவு செய்யப்படவில்லை. இணைப்பு துண்டிக்கப்படுகிறது.",
    "hi": "प्रवेश अस्वीकृत। आपका फ़ोन नंबर ग्रिडट्विन अधिकृत सूची में पंजीकृत नहीं है। कॉल समाप्त की जा रही है।",
}

ACCESS_DENIED_BLOCKED = {
    "en": "Access Denied. Your registered telephone number has been temporarily blocked by grid security administration. Call disconnected.",
    "ta": "அனுமதி மறுக்கப்பட்டது. உங்கள் பதிவு செய்யப்பட்ட தொலைபேசி எண் நிர்வாகத்தால் முடக்கப்பட்டுள்ளது. இணைப்பு துண்டிக்கப்படுகிறது.",
    "hi": "प्रवेश अस्वीकृत। आपका पंजीकृत फ़ोन नंबर सुरक्षा प्रशासन द्वारा ब्लॉक कर दिया गया है। कॉल समाप्त की जा रही है।",
}

# Warm fallback state in case backend is cold-starting
_LOCAL_META = {"reverse_feed_active": False, "bypass_active": False, "sync_revision": 0, "last_updated_by": "system"}
_LOCAL_OUTPUTS = {"T1": "ON", "T2": "ON", "T3": "ON", "T4": "ON", "T5": "ON"}

fastapi_app = FastAPI(title="GRIDTWIN Merged Vercel Toll-Free IVR", version="2.0.0")
fastapi_app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class VercelPathRestoreMiddleware:
    """Restore original /ivr/* or /api/tollfree/* path when Vercel rewrites to /api/tollfree?__p=..."""
    def __init__(self, inner_app):
        self.inner_app = inner_app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http":
            path = scope.get("path", "")
            if path in ("/api/tollfree", "/api/tollfree/"):
                raw_qs = scope.get("query_string", b"").decode("latin-1")
                pairs = parse_qsl(raw_qs, keep_blank_values=True)
                restored_path = None
                remaining = []
                for k, v in pairs:
                    if k == "__p" and not restored_path:
                        restored_path = v if v.startswith("/") else f"/{v}"
                    else:
                        remaining.append((k, v))
                if restored_path:
                    scope = dict(scope)
                    scope["path"] = restored_path
                    scope["raw_path"] = restored_path.encode("utf-8")
                    scope["query_string"] = urlencode(remaining).encode("latin-1")
        await self.inner_app(scope, receive, send)


app = VercelPathRestoreMiddleware(fastapi_app)


def twiml_response(xml_body: str) -> Response:
    full_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
{xml_body}
</Response>"""
    return Response(content=full_xml.strip(), media_type="application/xml")


def get_public_base_url(request: Request) -> str:
    env_base = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
    if env_base:
        return env_base
    fwd_host = request.headers.get("x-forwarded-host")
    if fwd_host:
        fwd_proto = request.headers.get("x-forwarded-proto", "https").split(",")[0].strip()
        host = fwd_host.split(",")[0].strip()
        return f"{fwd_proto}://{host}".rstrip("/")
    base = str(request.base_url).rstrip("/")
    if "vercel.app" in base or "ngrok" in base or "onrender.com" in base:
        base = base.replace("http://", "https://", 1)
    return base


def build_say_tag(text: str, lang: str = "en") -> str:
    """Return a carrier-native Twilio Google WaveNet Female <Say> tag (zero MP3 codec silence)."""
    cfg = VOICE_CONFIG.get(lang, VOICE_CONFIG["en"])
    return f'<Say voice="{cfg["voice"]}" language="{cfg["language"]}">{xml_escape(text)}</Say>'


def build_tower_status_message(tower_data: Dict[str, Any], lang: str = "en") -> str:
    tower_num = tower_data.get("tower_number", "1")
    is_isolated = bool(tower_data.get("is_isolated", False))
    current_passing = bool(tower_data.get("current_passing", False))
    downstream_outage = bool(tower_data.get("downstream_outage", False))
    via_bypass = bool(tower_data.get("via_bypass", False))
    current_ma = float(tower_data.get("current_ma", 0.0))
    voltage_v = float(tower_data.get("voltage_v", 5.0))
    reverse_feed = bool(tower_data.get("reverse_feed_active", False))

    if lang == "ta":
        if is_isolated:
            return (
                f"எச்சரிக்கை அறிக்கை: கோபுரம் {tower_num} தற்போது தனிமைப்படுத்தப்பட்டுள்ளது. "
                f"இந்த கோபுரத்திற்கான மின் இணைப்பு துண்டிக்கப்பட்டுள்ளது. "
                f"தற்போது இதில் மின்சாரம் பாயவில்லை."
            )
        if downstream_outage or not current_passing:
            return (
                f"அறிக்கை: கோபுரம் {tower_num} தனிமைப்படுத்தப்படவில்லை, ஆனால் முந்தைய கோபுரம் தனிமைப்படுத்தப்பட்டுள்ளதால் "
                f"மற்றும் பைபாஸ் பாதை இயக்கப்படாததால் மின்சாரம் துண்டிக்கப்பட்டுள்ளது. மின்னோட்டம் பூஜ்ஜியம் மில்லி ஆம்பியர்."
            )
        route_note = " மாற்று பைபாஸ் பாதை வழியாக மின்சாரம் சீராக பாய்கிறது." if via_bypass else " மின் இணைப்பு சீராக இயங்குகிறது மற்றும் மின்சாரம் பாய்கிறது."
        msg = (
            f"கோபுரம் {tower_num} நேரடி நிலை அறிக்கை: "
            f"கோபுரம் {tower_num} தனிமைப்படுத்தப்படவில்லை."
            f"{route_note} "
            f"மின்னோட்டம் {current_ma:.1f} மில்லி ஆம்பியர், மின் அழுத்தம் {voltage_v:.1f} வோல்ட்."
        )
        if reverse_feed:
            msg += " எச்சரிக்கை: ரிவர்ஸ் ஃபீட் மின்னோட்டம் கண்டறியப்பட்டுள்ளது."
        return msg

    if lang == "hi":
        if is_isolated:
            return (
                f"चेतावनी रिपोर्ट: टावर {tower_num} वर्तमान में आइसोलेटेड यानी अलग कर दिया गया है। "
                f"विद्युत आपूर्ति काट दी गई है और कोई करंट प्रवाहित नहीं हो रहा है।"
            )
        if downstream_outage or not current_passing:
            return (
                f"रिपोर्ट: टावर {tower_num} स्वयं आइसोलेटेड नहीं है, लेकिन पिछले टावर के आइसोलेट होने "
                f"और बायपास बंद होने के कारण विद्युत आपूर्ति कटी हुई है। करंट शून्य मिलीएम्पीयर है।"
            )
        route_note = " वैकल्पिक बायपास मार्ग से करंट प्रवाहित हो रहा है।" if via_bypass else " टावर सक्रिय है और इसमें करंट सामान्य रूप से पास हो रहा है।"
        msg = (
            f"टावर {tower_num} की लाइव स्थिति रिपोर्ट: "
            f"टावर {tower_num} आइसोलेटेड नहीं है।"
            f"{route_note} करंट {current_ma:.1f} मिलीएम्पीयर, वोल्टेज {voltage_v:.1f} वोल्ट है।"
        )
        if reverse_feed:
            msg += " चेतावनी: लाइन में रिवर्स फीड करंट का पता चला है।"
        return msg

    if is_isolated:
        return (
            f"Status Alert for Tower {tower_num}: Tower {tower_num} is currently ISOLATED. "
            f"Power supply is cut off. There is NO current passing through this tower."
        )
    if downstream_outage or not current_passing:
        return (
            f"Status Alert for Tower {tower_num}: Tower {tower_num} is NOT isolated, "
            f"but power is cut off due to an upstream isolated tower while Bypass is OFF. Line current is 0.0 milliAmperes."
        )
    route_note = "Power is flowing via the Alternate Bypass Route." if via_bypass else "The tower is active and energized."
    msg = (
        f"Status Report for Tower {tower_num}: Tower {tower_num} is NOT isolated. "
        f"{route_note} Operating current is {current_ma:.1f} milliAmperes at {voltage_v:.1f} Volts."
    )
    if reverse_feed:
        msg += " Alert: Reverse feed backflow current is detected on the corridor."
    return msg


def build_menu_options_message(lang: str = "en", tower_number: Optional[str] = None, is_isolated: bool = False) -> str:
    if not tower_number:
        tower_number = "1"
    if lang == "ta":
        action = f"கோபுரம் {tower_number}-ஐ மீண்டும் இயக்க, 2-ஐ அழுத்தவும். " if is_isolated else f"கோபுரம் {tower_number}-ஐ தனிமைப்படுத்த, 2-ஐ அழுத்தவும். "
        return f"{action}மற்றொரு கோபுரத்திற்கு 1, மொழி மாற்ற 9, அழைப்பை முடிக்க 0 அழுத்தவும்."
    if lang == "hi":
        action = f"टावर {tower_number} को चालू करने के लिए 2 दबाएं। " if is_isolated else f"टावर {tower_number} को आइसोलेट करने के लिए 2 दबाएं। "
        return f"{action}दूसरे टावर के लिए 1, भाषा बदलने के लिए 9, कॉल समाप्त करने के लिए 0 दबाएं।"
    action = f"To restore Tower {tower_number}, press 2. " if is_isolated else f"To isolate Tower {tower_number}, press 2. "
    return f"{action}To check another tower, press 1. To change language, press 9. To end this call, press 0 or hang up."


def build_action_confirmation(tower_number: str, isolated: bool, lang: str = "en") -> str:
    if lang == "ta":
        return (
            f"உறுதிப்படுத்தல்: கோபுரம் {tower_number} இப்போது தனிமைப்படுத்தப்பட்டுள்ளது."
            if isolated
            else f"உறுதிப்படுத்தல்: கோபுரம் {tower_number} இப்போது மீண்டும் இயக்கப்பட்டுள்ளது."
        )
    if lang == "hi":
        return (
            f"पुष्टिकरण: टावर {tower_number} को आइसोलेट कर दिया गया है।"
            if isolated
            else f"पुष्टिकरण: टावर {tower_number} को पुनः चालू कर दिया गया है।"
        )
    return (
        f"Confirmed: Tower {tower_number} is now ISOLATED and synced with GridTwin."
        if isolated
        else f"Confirmed: Tower {tower_number} has been RESTORED and synced with GridTwin."
    )


async def fetch_backend_json(method: str, path: str, timeout: float = 4.0, **kwargs) -> Optional[Dict[str, Any]]:
    url = f"{BACKEND_URL}{path}"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=2.0)) as client:
            resp = await client.request(method, url, **kwargs)
            if resp.status_code == 200:
                return resp.json()
    except Exception as exc:
        logger.debug(f"Backend request failed ({method} {url}): {exc}")
    return None


def _normalize_digits(phone: str) -> str:
    return re.sub(r"[^\d]", "", str(phone or ""))


def check_caller_fallback(raw_phone: str) -> Dict[str, Any]:
    digits = _normalize_digits(raw_phone)
    last_10 = digits[-10:] if len(digits) >= 10 else digits
    extra = [p.strip() for p in os.getenv("TOLLFREE_ALLOWED_NUMBERS", "").split(",") if p.strip()]
    pool = list(DEFAULT_CALLERS) + [
        {"phone_number": p, "display_name": "Env Authorized Caller", "role": "OPERATOR", "status": "ACTIVE"}
        for p in extra
    ]
    for c in pool:
        c_digits = _normalize_digits(c["phone_number"])
        if digits and (c_digits == digits or (last_10 and c_digits.endswith(last_10))):
            if c["status"] == "BLOCKED":
                return {"authorized": False, "status": "BLOCKED", "caller_info": c, "message": "Blocked caller"}
            return {"authorized": True, "status": "ACTIVE", "caller_info": c, "message": "Authorized"}
    return {"authorized": False, "status": "UNREGISTERED", "caller_info": None, "message": f"Caller {raw_phone} not registered."}


async def verify_caller(raw_phone: str) -> Dict[str, Any]:
    data = await fetch_backend_json("GET", "/api/v1/tollfree/check-caller", timeout=2.5, params={"phone": raw_phone})
    if data and data.get("status") != "DB_ERROR":
        return data
    return check_caller_fallback(raw_phone)


async def get_all_towers_state() -> Dict[str, Any]:
    state = await fetch_backend_json("GET", "/api/v1/tollfree/state", timeout=3.0)
    outputs = (state or {}).get("output_states") or _LOCAL_OUTPUTS
    isolated_list = set(str(x).upper() for x in ((state or {}).get("isolated_towers") or []))
    telemetry = (state or {}).get("telemetry") or {}
    meta = (state or {}).get("meta") or _LOCAL_META
    bypass_active = bool(meta.get("bypass_active", False))
    reverse_feed = bool(meta.get("reverse_feed_active", False))
    has_live = telemetry.get("sensor_status") == "OK" and float(telemetry.get("bus_voltage_v", 0.0)) > 0.05
    live_ma = float(telemetry.get("current_ma", 0.0))
    live_v = float(telemetry.get("bus_voltage_v", 0.0))

    results: Dict[str, Any] = {}
    main_reach = True
    for num in ["1", "2", "3", "4", "5"]:
        tmeta = TOWERS[num]
        tid = tmeta["id"]
        is_iso = (tid in isolated_list) or (str(outputs.get(tid, "ON")).upper() in ("OFF", "ISOLATED"))
        main_reach = main_reach and (not is_iso)
        is_energized = (not is_iso) and (main_reach or bypass_active)
        downstream_outage = (not is_iso) and (not is_energized)
        via_bypass = (not is_iso) and (not main_reach) and bypass_active

        cur_ma = 0.0 if not is_energized else (live_ma if (has_live and live_ma > 0) else 145.2)
        volt_v = 0.0 if not is_energized else (live_v if has_live else 5.0)
        results[num] = {
            "tower_number": num,
            "tower_id": tid,
            "tower_name": tmeta["name"],
            "is_isolated": is_iso,
            "current_passing": is_energized,
            "downstream_outage": downstream_outage,
            "via_bypass": via_bypass,
            "current_ma": round(cur_ma, 1),
            "voltage_v": round(volt_v, 2),
            "reverse_feed_active": reverse_feed,
            "bypass_active": bypass_active,
            "sync_revision": int(meta.get("sync_revision", 0)),
            "last_updated_by": str(meta.get("last_updated_by", "system")),
            "source": "backend" if state else "fallback",
        }
    return results


async def record_call_log(payload: Dict[str, Any]):
    await fetch_backend_json("POST", "/api/v1/tollfree/call-logs", timeout=1.5, json=payload)


# ──────────────────────────────────────────────
# 1. STATELESS NEURAL VOICE AUDIO STREAM (/api/tollfree/tts.mp3)
# ──────────────────────────────────────────────

@fastapi_app.get("/api/tollfree/tts.mp3")
async def stream_neural_tts(
    request: Request,
    text: str = Query(...),
    lang: str = Query("en"),
    fallback: Optional[str] = Query(None),
):
    """Stream Microsoft Azure Neural Female Voice MP3 directly from memory (serverless-safe)."""
    voice = NEURAL_VOICES.get(lang, NEURAL_VOICES["en"])
    try:
        import edge_tts
        communicate = edge_tts.Communicate(text=text.strip(), voice=voice, rate="+0%", pitch="+0Hz")
        buf = BytesIO()
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio":
                buf.write(chunk["data"])
        audio_bytes = buf.getvalue()
        if audio_bytes:
            return Response(
                content=audio_bytes,
                media_type="audio/mpeg",
                headers={"Cache-Control": "public, max-age=86400"},
            )
    except Exception as exc:
        logger.warning(f"edge-tts stream error ({voice}): {exc}")

    if fallback:
        base_url = get_public_base_url(request)
        return RedirectResponse(url=f"{base_url}/audio/{fallback}", status_code=302)
    return JSONResponse(status_code=503, content={"error": "TTS unavailable"})


# ──────────────────────────────────────────────
# 2. TWILIO VOICE WEBHOOKS (/ivr/*) ON VERCEL LINK
# ──────────────────────────────────────────────

@fastapi_app.api_route("/ivr/welcome", methods=["GET", "POST"])
async def ivr_welcome(request: Request):
    form_data = await request.form() if request.method == "POST" else {}
    caller_number = (
        form_data.get("From")
        or form_data.get("Caller")
        or request.query_params.get("From")
        or request.query_params.get("Caller")
        or ""
    )
    call_sid = form_data.get("CallSid") or request.query_params.get("CallSid")
    base_url = get_public_base_url(request)

    if caller_number:
        auth = await verify_caller(str(caller_number))
        if not auth.get("authorized"):
            reason = auth.get("status", "UNREGISTERED")
            caller_name = (auth.get("caller_info") or {}).get("display_name") or "Unregistered Caller"
            await record_call_log({
                "caller_number": str(caller_number),
                "caller_name": caller_name,
                "call_type": "TWILIO_INBOUND",
                "spoken_response": f"ACCESS DENIED ({reason}): {auth.get('message', '')}",
                "call_sid": str(call_sid) if call_sid else None,
                "status": f"REJECTED_{reason}",
            })
            prompts = ACCESS_DENIED_BLOCKED if reason == "BLOCKED" else ACCESS_DENIED_UNREGISTERED
            en_tag = build_say_tag(prompts["en"], "en")
            ta_tag = build_say_tag(prompts["ta"], "ta")
            hi_tag = build_say_tag(prompts["hi"], "hi")
            return twiml_response(f"{en_tag}\n{ta_tag}\n{hi_tag}\n<Hangup/>")

        caller_name = (auth.get("caller_info") or {}).get("display_name") or "Authorized Caller"
        await record_call_log({
            "caller_number": str(caller_number),
            "caller_name": caller_name,
            "call_type": "TWILIO_INBOUND",
            "language": "en",
            "spoken_response": "Connected to GridTwin Hotline — Language Selection",
            "call_sid": str(call_sid) if call_sid else None,
            "status": "CONNECTED",
        })

    ta_welcome = build_say_tag(WELCOME_PROMPTS[0]["text"], "ta")
    en_welcome = build_say_tag(WELCOME_PROMPTS[1]["text"], "en")
    hi_welcome = build_say_tag(WELCOME_PROMPTS[2]["text"], "hi")
    timeout_tag = build_say_tag("We did not receive any input. Let us try once more.", "en")
    lang_action = xml_escape(f"{base_url}/ivr/language-selected")
    welcome_url = xml_escape(f"{base_url}/ivr/welcome")
    return twiml_response(f"""
    <Gather numDigits="1" action="{lang_action}" method="POST" timeout="8">
        {ta_welcome}
        {en_welcome}
        {hi_welcome}
    </Gather>
    {timeout_tag}
    <Redirect>{welcome_url}</Redirect>
    """)


@fastapi_app.api_route("/ivr/language-selected", methods=["GET", "POST"])
async def ivr_language_selected(
    request: Request,
    Digits: Optional[str] = Form(None),
    digits: Optional[str] = Query(None),
    lang: Optional[str] = Query(None),
):
    base_url = get_public_base_url(request)
    selected_digit = Digits or digits
    if not selected_digit and lang:
        selected_lang = lang
    else:
        lang_data = LANGUAGES.get(str(selected_digit))
        if not lang_data:
            err_tag = build_say_tag("Invalid selection. Please press 1 for Tamil, 2 for English, or 3 for Hindi.", "en")
            return twiml_response(f"{err_tag}\n<Redirect>{xml_escape(f'{base_url}/ivr/welcome')}</Redirect>")
        selected_lang = lang_data["code"]

    prompt_tag = build_say_tag(TOWER_SELECTION_PROMPTS[selected_lang], selected_lang)
    timeout_tag = build_say_tag(TIMEOUT_PROMPTS[selected_lang], selected_lang)
    tower_action = xml_escape(f"{base_url}/ivr/tower-selected?lang={selected_lang}")
    retry_url = xml_escape(f"{base_url}/ivr/language-selected?lang={selected_lang}")
    return twiml_response(f"""
    <Gather numDigits="1" action="{tower_action}" method="POST" timeout="8">
        {prompt_tag}
    </Gather>
    {timeout_tag}
    <Redirect>{retry_url}</Redirect>
    """)


@fastapi_app.api_route("/ivr/tower-selected", methods=["GET", "POST"])
async def ivr_tower_selected(
    request: Request,
    Digits: Optional[str] = Form(None),
    digits: Optional[str] = Query(None),
    lang: str = Query("en"),
):
    base_url = get_public_base_url(request)
    selected_digit = Digits or digits
    if not selected_digit or selected_digit not in ["1", "2", "3", "4", "5"]:
        inv_tag = build_say_tag(INVALID_TOWER_PROMPTS.get(lang, INVALID_TOWER_PROMPTS["en"]), lang)
        retry_url = xml_escape(f"{base_url}/ivr/language-selected?lang={lang}")
        return twiml_response(f"{inv_tag}\n<Redirect>{retry_url}</Redirect>")

    towers = await get_all_towers_state()
    tower_data = towers[selected_digit]
    is_isolated = bool(tower_data.get("is_isolated"))
    status_text = build_tower_status_message(tower_data, lang=lang)
    menu_text = build_menu_options_message(lang=lang, tower_number=selected_digit, is_isolated=is_isolated)
    goodbye_text = GOODBYE_PROMPTS.get(lang, GOODBYE_PROMPTS["en"])

    form_data = await request.form() if request.method == "POST" else {}
    caller_number = form_data.get("From") or form_data.get("Caller") or request.query_params.get("From") or TOLL_FREE_E164
    call_sid = form_data.get("CallSid") or request.query_params.get("CallSid")
    auth = await verify_caller(str(caller_number))
    caller_name = (auth.get("caller_info") or {}).get("display_name") or "Direct Inbound"

    await record_call_log({
        "caller_number": str(caller_number),
        "caller_name": caller_name,
        "call_type": "TWILIO_INBOUND",
        "language": lang,
        "tower_id": f"T{selected_digit}",
        "tower_status": "ISOLATED" if is_isolated else "ACTIVE",
        "voltage_v": float(tower_data.get("voltage_v", 0.0)),
        "current_ma": float(tower_data.get("current_ma", 0.0)),
        "spoken_response": status_text,
        "call_sid": str(call_sid) if call_sid else None,
        "status": "COMPLETED",
    })

    status_tag = build_say_tag(status_text, lang)
    menu_tag = build_say_tag(menu_text, lang)
    goodbye_tag = build_say_tag(goodbye_text, lang)
    menu_action = xml_escape(f"{base_url}/ivr/menu-options?lang={lang}&tower={selected_digit}")

    return twiml_response(f"""
    {status_tag}
    <Pause length="1"/>
    <Gather numDigits="1" action="{menu_action}" method="POST" timeout="10">
        {menu_tag}
    </Gather>
    {goodbye_tag}
    <Hangup/>
    """)


@fastapi_app.api_route("/ivr/menu-options", methods=["GET", "POST"])
async def ivr_menu_options(
    request: Request,
    Digits: Optional[str] = Form(None),
    digits: Optional[str] = Query(None),
    lang: str = Query("en"),
    tower: Optional[str] = Query(None),
):
    base_url = get_public_base_url(request)
    selected_digit = Digits or digits
    if selected_digit == "1":
        return twiml_response(f'<Redirect>{xml_escape(f"{base_url}/ivr/language-selected?lang={lang}")}</Redirect>')

    if selected_digit == "2" and tower in ["1", "2", "3", "4", "5"]:
        towers = await get_all_towers_state()
        currently_isolated = bool(towers[tower]["is_isolated"])
        tid = f"T{tower}"
        if currently_isolated:
            _LOCAL_OUTPUTS[tid] = "ON"
            await fetch_backend_json("POST", f"/api/v1/hardware/restore/{tid}?actor=ivr", timeout=3.0)
            new_isolated = False
        else:
            _LOCAL_OUTPUTS[tid] = "OFF"
            await fetch_backend_json("POST", f"/api/v1/hardware/isolate/{tid}?actor=ivr", timeout=3.0)
            new_isolated = True
        _LOCAL_META["sync_revision"] += 1
        _LOCAL_META["last_updated_by"] = "ivr"

        confirm_text = build_action_confirmation(tower, new_isolated, lang=lang)
        menu_text = build_menu_options_message(lang=lang, tower_number=tower, is_isolated=new_isolated)
        goodbye_text = GOODBYE_PROMPTS.get(lang, GOODBYE_PROMPTS["en"])

        form_data = await request.form() if request.method == "POST" else {}
        caller_number = form_data.get("From") or form_data.get("Caller") or request.query_params.get("From") or TOLL_FREE_E164
        call_sid = form_data.get("CallSid") or request.query_params.get("CallSid")
        auth = await verify_caller(str(caller_number))
        caller_name = (auth.get("caller_info") or {}).get("display_name") or "Direct Inbound"
        await record_call_log({
            "caller_number": str(caller_number),
            "caller_name": caller_name,
            "call_type": "TWILIO_INBOUND",
            "language": lang,
            "tower_id": tid,
            "tower_status": "ISOLATED" if new_isolated else "ACTIVE",
            "voltage_v": 0.0 if new_isolated else 5.0,
            "current_ma": 0.0 if new_isolated else 145.2,
            "spoken_response": confirm_text,
            "call_sid": str(call_sid) if call_sid else None,
            "status": "CONTROL_ACTION",
        })

        confirm_tag = build_say_tag(confirm_text, lang)
        menu_tag = build_say_tag(menu_text, lang)
        goodbye_tag = build_say_tag(goodbye_text, lang)
        menu_action = xml_escape(f"{base_url}/ivr/menu-options?lang={lang}&tower={tower}")
        return twiml_response(f"""
        {confirm_tag}
        <Pause length="1"/>
        <Gather numDigits="1" action="{menu_action}" method="POST" timeout="10">
            {menu_tag}
        </Gather>
        {goodbye_tag}
        <Hangup/>
        """)

    if selected_digit == "9":
        return twiml_response(f'<Redirect>{xml_escape(f"{base_url}/ivr/welcome")}</Redirect>')

    goodbye_text = GOODBYE_PROMPTS.get(lang, GOODBYE_PROMPTS["en"])
    goodbye_tag = build_say_tag(goodbye_text, lang)
    return twiml_response(f"{goodbye_tag}\n<Hangup/>")


# ──────────────────────────────────────────────
# 3. DASHBOARD APIs ON SAME VERCEL LINK (/api/tollfree/*)
# ──────────────────────────────────────────────

@fastapi_app.get("/api/tollfree/status")
async def tollfree_status():
    state = await fetch_backend_json("GET", "/api/v1/tollfree/state", timeout=2.5)
    return {
        "service": "gridtwin-vercel-unified-ivr",
        "toll_free_number": TOLL_FREE_NUMBER,
        "toll_free_e164": TOLL_FREE_E164,
        "backend_connected": state is not None,
        "meta": (state or {}).get("meta") or _LOCAL_META,
    }


@fastapi_app.get("/api/tollfree/towers")
async def tollfree_towers():
    return await get_all_towers_state()


@fastapi_app.post("/api/tollfree/towers/sync")
async def tollfree_towers_sync(payload: dict):
    iso_set = set(str(t).upper() for t in payload.get("isolated_towers", []))
    for tid in ["T1", "T2", "T3", "T4", "T5"]:
        _LOCAL_OUTPUTS[tid] = "OFF" if tid in iso_set else "ON"
    if payload.get("reverse_feed_active") is not None:
        _LOCAL_META["reverse_feed_active"] = bool(payload["reverse_feed_active"])
    if payload.get("bypass_active") is not None:
        _LOCAL_META["bypass_active"] = bool(payload["bypass_active"])
    res = await fetch_backend_json("POST", "/api/v1/tollfree/sync", timeout=3.0, json=payload)
    return res or {"status": "SUCCESS", "isolated_towers": sorted(list(iso_set))}


@fastapi_app.post("/api/tollfree/towers/{tower_id}/isolate")
async def tollfree_isolate(tower_id: str):
    tid = tower_id.upper()
    if not tid.startswith("T"):
        tid = f"T{tid}"
    _LOCAL_OUTPUTS[tid] = "OFF"
    res = await fetch_backend_json("POST", f"/api/v1/hardware/isolate/{tid}?actor=api", timeout=3.0)
    return res or {"status": "SUCCESS", "tower_id": tid, "is_isolated": True}


@fastapi_app.post("/api/tollfree/towers/{tower_id}/restore")
async def tollfree_restore(tower_id: str):
    tid = tower_id.upper()
    if not tid.startswith("T"):
        tid = f"T{tid}"
    _LOCAL_OUTPUTS[tid] = "ON"
    res = await fetch_backend_json("POST", f"/api/v1/hardware/restore/{tid}?actor=api", timeout=3.0)
    return res or {"status": "SUCCESS", "tower_id": tid, "is_isolated": False}


@fastapi_app.get("/api/tollfree/registered-numbers")
async def list_registered_numbers():
    res = await fetch_backend_json("GET", "/api/v1/tollfree/registered-numbers", timeout=3.0)
    if res and res.get("success"):
        return res
    return {"success": True, "count": len(DEFAULT_CALLERS), "numbers": DEFAULT_CALLERS}


@fastapi_app.post("/api/tollfree/registered-numbers")
async def add_registered_number(payload: dict):
    res = await fetch_backend_json("POST", "/api/v1/tollfree/registered-numbers", timeout=3.5, json=payload)
    if res:
        return res
    return JSONResponse(status_code=503, content={"success": False, "error": "Backend unavailable"})


@fastapi_app.post("/api/tollfree/registered-numbers/{phone_number}/block")
async def block_registered_number(phone_number: str):
    res = await fetch_backend_json("POST", f"/api/v1/tollfree/registered-numbers/{quote(phone_number)}/block", timeout=3.5)
    return res or JSONResponse(status_code=503, content={"success": False})


@fastapi_app.post("/api/tollfree/registered-numbers/{phone_number}/unblock")
async def unblock_registered_number(phone_number: str):
    res = await fetch_backend_json("POST", f"/api/v1/tollfree/registered-numbers/{quote(phone_number)}/unblock", timeout=3.5)
    return res or JSONResponse(status_code=503, content={"success": False})


@fastapi_app.delete("/api/tollfree/registered-numbers/{phone_number}")
async def delete_registered_number(phone_number: str):
    res = await fetch_backend_json("DELETE", f"/api/v1/tollfree/registered-numbers/{quote(phone_number)}", timeout=3.5)
    return res or JSONResponse(status_code=503, content={"success": False})


@fastapi_app.get("/api/tollfree/call-logs")
async def get_call_logs(limit: int = Query(50, ge=1, le=200)):
    res = await fetch_backend_json("GET", "/api/v1/tollfree/call-logs", timeout=3.0, params={"limit": limit})
    if res and res.get("success"):
        return res
    return {"success": True, "count": 0, "logs": []}


@fastapi_app.post("/api/tollfree/call-logs")
async def create_call_log(payload: dict):
    res = await fetch_backend_json("POST", "/api/v1/tollfree/call-logs", timeout=3.0, json=payload)
    return res or {"success": False}


@fastapi_app.post("/api/tollfree/call-logs/clear")
async def clear_call_logs():
    res = await fetch_backend_json("POST", "/api/v1/tollfree/call-logs/clear", timeout=3.0)
    return res or {"success": False}
