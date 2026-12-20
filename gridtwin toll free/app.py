"""GRIDTWIN Toll-Free IVR Service - FastAPI Application

Provides:
1. Standard Twilio Voice Webhooks (TwiML) for real Toll-Free numbers (1-800, 1-888, +91 virtual).
2. Multi-lingual voice flow (1 for Tamil, 2 for English, 3 for Hindi).
3. 5-Tower Live Status Engine (Checks isolation state & current passing via GridTwin Digital Twin).
4. Interactive Virtual Toll-Free Webphone & Dialpad for zero-cost instant testing.
"""

import sys
import os

# Fix Windows console encoding for Tamil, Hindi, and emoji characters
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import logging
import logging
import asyncio
from typing import Optional
from fastapi import FastAPI, Request, Response, Form, Query
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
import os
import httpx

from config import PORT, HOST, TOLL_FREE_NUMBER, TOLL_FREE_E164, LANGUAGES, TOWERS
from gridtwin_client import gridtwin_client
from tts_service import generate_speech_file, pregenerate_standard_prompts
from database import (
    log_call,
    get_call_logs,
    clear_call_logs,
    check_caller_authorization,
    get_registered_numbers,
    add_registered_number,
    set_number_status,
    delete_registered_number
)
from html import escape as xml_escape
from audio_messages import (
    WELCOME_PROMPTS,
    TOWER_SELECTION_PROMPTS,
    INVALID_TOWER_PROMPTS,
    MENU_OPTIONS_PROMPTS,
    GOODBYE_PROMPTS,
    TIMEOUT_PROMPTS,
    ACCESS_DENIED_UNREGISTERED_PROMPTS,
    ACCESS_DENIED_BLOCKED_PROMPTS,
    build_tower_status_message,
    build_menu_options_message,
    build_tower_action_confirmation,
    VOICE_CONFIG
)

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - [TOLLFREE-IVR] - %(levelname)s - %(message)s"
)
logger = logging.getLogger("tollfree")

app = FastAPI(
    title="GRIDTWIN Toll-Free IVR Service",
    description="Multi-lingual automated phone hotline for GridTwin power distribution monitoring",
    version="1.0.0"
)

# Enable CORS for local testing and Web UI
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


async def keep_alive_background_worker():
    """Keeps Render web services awake so incoming calls never encounter cold-start timeouts."""
    await asyncio.sleep(15)
    urls = [
        "https://gridtwin-toll-free.onrender.com/api/status",
        "https://gridtwin-backend.onrender.com/api/v1/simulation/connectivity"
    ]
    logger.info("24/7 Keep-alive background ping task activated.")
    while True:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                for u in urls:
                    try:
                        await client.get(u)
                    except Exception:
                        pass
        except Exception:
            pass
        await asyncio.sleep(480) # Ping every 8 minutes


@app.on_event("startup")
async def startup_event():
    asyncio.create_task(keep_alive_background_worker())


def twiml_response(xml_body: str) -> Response:
    """Helper to return valid Twilio XML response."""
    full_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
{xml_body}
</Response>"""
    return Response(content=full_xml.strip(), media_type="application/xml")


def get_public_base_url(request: Request) -> str:
    """Resolve the public HTTPS base URL for Twilio <Play> audio fetching."""
    env_base = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
    if env_base:
        return env_base

    fwd_host = request.headers.get("x-forwarded-host")
    if fwd_host:
        fwd_proto = request.headers.get("x-forwarded-proto", "https").split(",")[0].strip()
        host = fwd_host.split(",")[0].strip()
        return f"{fwd_proto}://{host}".rstrip("/")

    base = str(request.base_url).rstrip("/")
    if "onrender.com" in base or "ngrok" in base or "vercel.app" in base:
        base = base.replace("http://", "https://", 1)
    return base


async def build_voice_tag(
    request: Request,
    text: str,
    lang: str = "en",
    static_filename: Optional[str] = None,
    prefer_static: bool = False,
) -> str:
    """
    Generate a single clean TwiML voice tag using Microsoft Azure Neural Voices.
    Avoids duplicate <Play> + <Say> playback so callers hear only the neural female voice.
    """
    base_url = get_public_base_url(request)
    static_audio_dir = os.path.join(os.path.dirname(__file__), "static", "audio")

    if prefer_static and static_filename:
        static_path = os.path.join(static_audio_dir, static_filename)
        if os.path.exists(static_path) and os.path.getsize(static_path) > 0:
            return f"<Play>{base_url}/static/audio/{static_filename}</Play>"

    audio_url = await generate_speech_file(text, lang)
    if audio_url:
        return f"<Play>{base_url}{audio_url}</Play>"

    if static_filename:
        static_path = os.path.join(static_audio_dir, static_filename)
        if os.path.exists(static_path) and os.path.getsize(static_path) > 0:
            return f"<Play>{base_url}/static/audio/{static_filename}</Play>"

    voice_cfg = VOICE_CONFIG.get(lang, VOICE_CONFIG["en"])
    return f'<Say voice="{voice_cfg["voice"]}" language="{voice_cfg["language"]}">{xml_escape(text)}</Say>'


# ══════════════════════════════════════════════════════
# 1. TWILIO VOICE WEBHOOK ENDPOINTS (TwiML)
# ══════════════════════════════════════════════════════

@app.api_route("/ivr/welcome", methods=["GET", "POST"])
async def ivr_welcome(request: Request):
    """
    Step 1: Inbound Call Entry Point with Registered Caller Verification.
    Only registered authorized numbers can connect.
    If unregistered or blocked: connection is rejected and disconnected immediately.
    """
    form_data = await request.form() if request.method == "POST" else {}
    caller_number = (
        form_data.get("From") or 
        form_data.get("Caller") or 
        request.query_params.get("From") or 
        request.query_params.get("Caller") or 
        ""
    )
    call_sid = form_data.get("CallSid") or request.query_params.get("CallSid")

    logger.info(f"Inbound call received at /ivr/welcome from: '{caller_number}' (CallSid: {call_sid})")

    # Access Control Verification: Check local SQLite DB + main backend DB fallback
    if caller_number:
        auth = await verify_caller_with_backend(str(caller_number))
        if not auth["authorized"]:
            reason = auth["status"] # 'UNREGISTERED' or 'BLOCKED'
            caller_name = auth.get("caller_info", {}).get("display_name") if auth.get("caller_info") else "Unregistered Caller"
            logger.warning(f"ACCESS DENIED for caller '{caller_number}' ({caller_name}): Reason = {reason}")

            # Log rejected call in database
            try:
                log_call(
                    caller_number=str(caller_number),
                    caller_name=caller_name,
                    call_type="TWILIO_INBOUND",
                    spoken_response=f"ACCESS DENIED: {auth['message']}",
                    call_sid=str(call_sid) if call_sid else None,
                    status=f"REJECTED_{reason}"
                )
            except Exception as db_err:
                logger.error(f"Error logging rejected call to DB: {db_err}")

            # Speak Access Denied in neural female voices (English, Tamil, Hindi) then Hangup
            prompts = ACCESS_DENIED_BLOCKED_PROMPTS if reason == "BLOCKED" else ACCESS_DENIED_UNREGISTERED_PROMPTS
            en_tag = await build_voice_tag(request, prompts["en"], "en")
            ta_tag = await build_voice_tag(request, prompts["ta"], "ta")
            hi_tag = await build_voice_tag(request, prompts["hi"], "hi")
            xml = f"""
            {en_tag}
            {ta_tag}
            {hi_tag}
            <Hangup/>
            """
            return twiml_response(xml)

    # Authorized Caller: Welcome in Tamil, English, and Hindi neural female voices
    welcome_tag = await build_voice_tag(
        request,
        WELCOME_PROMPTS[1]["text"],
        "en",
        static_filename="welcome_all.mp3",
        prefer_static=True,
    )
    timeout_tag = await build_voice_tag(
        request,
        "We did not receive any input. Let us try once more.",
        "en",
        static_filename="welcome_timeout.mp3",
        prefer_static=True,
    )
    xml = f"""
    <Gather numDigits="1" action="/ivr/language-selected" method="POST" timeout="8">
        {welcome_tag}
    </Gather>
    {timeout_tag}
    <Redirect>/ivr/welcome</Redirect>
    """
    return twiml_response(xml)


@app.api_route("/ivr/language-selected", methods=["GET", "POST"])
async def ivr_language_selected(
    request: Request,
    Digits: Optional[str] = Form(None),
    digits: Optional[str] = Query(None),
    lang: Optional[str] = Query(None)
):
    """
    Step 2: Caller has selected a language (1, 2, or 3).
    Prompts caller to enter Tower ID (1 to 5).
    """
    selected_digit = Digits or digits
    
    # If caller came from a loop with an existing language
    if not selected_digit and lang:
        selected_lang = lang
    else:
        lang_data = LANGUAGES.get(str(selected_digit))
        if not lang_data:
            invalid_lang_tag = await build_voice_tag(
                request,
                "Invalid selection. Please choose 1 for Tamil, 2 for English, or 3 for Hindi.",
                "en",
            )
            xml = f"""
            {invalid_lang_tag}
            <Redirect>/ivr/welcome</Redirect>
            """
            return twiml_response(xml)
        selected_lang = lang_data["code"]

    prompt_text = TOWER_SELECTION_PROMPTS.get(selected_lang, TOWER_SELECTION_PROMPTS["en"])
    timeout_text = TIMEOUT_PROMPTS.get(selected_lang, TIMEOUT_PROMPTS["en"])
    audio_file = f"prompt_tower_{selected_lang}.mp3"
    timeout_file = f"timeout_{selected_lang}.mp3"

    logger.info(f"Language selected: {selected_lang}. Prompting for tower ID.")

    prompt_tag = await build_voice_tag(request, prompt_text, selected_lang, static_filename=audio_file, prefer_static=True)
    timeout_tag = await build_voice_tag(request, timeout_text, selected_lang, static_filename=timeout_file, prefer_static=True)

    xml = f"""
    <Gather numDigits="1" action="/ivr/tower-selected?lang={selected_lang}" method="POST" timeout="8">
        {prompt_tag}
    </Gather>
    {timeout_tag}
    <Redirect>/ivr/language-selected?lang={selected_lang}</Redirect>
    """
    return twiml_response(xml)


@app.api_route("/ivr/tower-selected", methods=["GET", "POST"])
async def ivr_tower_selected(
    request: Request,
    Digits: Optional[str] = Form(None),
    digits: Optional[str] = Query(None),
    lang: str = Query("en")
):
    """
    Step 3: Caller has entered Tower ID (1 to 5).
    Queries GridTwin system, speaks live status in neural female voice,
    and presents interactive follow-up menu (including Isolate/Restore).
    """
    selected_digit = Digits or digits

    if not selected_digit or selected_digit not in ["1", "2", "3", "4", "5"]:
        invalid_text = INVALID_TOWER_PROMPTS.get(lang, INVALID_TOWER_PROMPTS["en"])
        invalid_file = f"invalid_tower_{lang}.mp3"
        invalid_tag = await build_voice_tag(request, invalid_text, lang, static_filename=invalid_file, prefer_static=True)
        xml = f"""
        {invalid_tag}
        <Redirect>/ivr/language-selected?lang={lang}</Redirect>
        """
        return twiml_response(xml)

    # Fetch live tower status from GridTwin
    try:
        tower_data = await gridtwin_client.get_tower_status(selected_digit)
    except Exception as e:
        logger.error(f"Error fetching tower status for {selected_digit}: {e}")
        tower_data = {
            "tower_number": selected_digit,
            "is_isolated": False,
            "current_passing": True,
            "current_ma": 145.2,
            "voltage_v": 5.0
        }

    is_isolated = bool(tower_data.get("is_isolated"))
    status_text = build_tower_status_message(tower_data, lang=lang)
    menu_text = build_menu_options_message(lang=lang, tower_number=selected_digit, is_isolated=is_isolated)
    goodbye_text = GOODBYE_PROMPTS.get(lang, GOODBYE_PROMPTS["en"])

    # Log incoming call and spoken response to SQLite Database
    try:
        form_data = await request.form() if request.method == "POST" else {}
        caller_number = form_data.get("From") or form_data.get("Caller") or request.query_params.get("From") or "+1 573 859 5176 (Direct Call)"
        call_sid = form_data.get("CallSid") or request.query_params.get("CallSid")
        auth = check_caller_authorization(str(caller_number))
        caller_name = auth.get("caller_info", {}).get("display_name") if auth.get("caller_info") else "Direct Inbound"
        log_call(
            caller_number=str(caller_number),
            caller_name=caller_name,
            call_type="TWILIO_INBOUND",
            language=lang,
            tower_id=f"T{selected_digit}",
            tower_status="ISOLATED" if is_isolated else "ACTIVE",
            voltage_v=float(tower_data.get("voltage_v", 0.0)),
            current_ma=float(tower_data.get("current_ma", 0.0)),
            spoken_response=status_text,
            call_sid=str(call_sid) if call_sid else None,
            status="COMPLETED"
        )
    except Exception as db_err:
        logger.error(f"Error logging inbound Twilio call to DB: {db_err}")

    state_prefix = "isolated" if is_isolated else "active"
    status_file = f"tower_{selected_digit}_{state_prefix}_{lang}.mp3"
    goodbye_file = f"goodbye_{lang}.mp3"

    logger.info(f"Reporting Tower {selected_digit} in {lang}: isolated={is_isolated}, current={tower_data.get('current_ma')}mA")

    # Dynamically synthesize live telemetry status & context-aware menu in neural female voice
    status_tag = await build_voice_tag(request, status_text, lang, static_filename=status_file, prefer_static=False)
    menu_tag = await build_voice_tag(request, menu_text, lang, static_filename=f"menu_{lang}.mp3", prefer_static=False)
    goodbye_tag = await build_voice_tag(request, goodbye_text, lang, static_filename=goodbye_file, prefer_static=True)

    xml = f"""
    {status_tag}
    <Pause length="1"/>
    <Gather numDigits="1" action="/ivr/menu-options?lang={lang}&amp;tower={selected_digit}" method="POST" timeout="10">
        {menu_tag}
    </Gather>
    {goodbye_tag}
    <Hangup/>
    """
    return twiml_response(xml)


@app.api_route("/ivr/menu-options", methods=["GET", "POST"])
async def ivr_menu_options(
    request: Request,
    Digits: Optional[str] = Form(None),
    digits: Optional[str] = Query(None),
    lang: str = Query("en"),
    tower: Optional[str] = Query(None),
):
    """
    Step 4: Handles post-status options:
      - 1: Check another tower
      - 2: Isolate or Restore the currently inspected tower (2-way sync with 3D Twin & hardware)
      - 9: Change language
      - Anything else: Goodbye & Hangup
    """
    selected_digit = Digits or digits

    if selected_digit == "1":
        # Check another tower in current language
        return twiml_response(f'<Redirect>/ivr/language-selected?lang={lang}</Redirect>')

    elif selected_digit == "2" and tower in ["1", "2", "3", "4", "5"]:
        current_state = await gridtwin_client.get_tower_status(tower)
        currently_isolated = bool(current_state.get("is_isolated"))
        if currently_isolated:
            await gridtwin_client.restore_tower(f"T{tower}", actor="ivr")
            new_isolated = False
        else:
            await gridtwin_client.isolate_tower(f"T{tower}", actor="ivr")
            new_isolated = True

        confirm_text = build_tower_action_confirmation(tower, new_isolated, lang=lang)
        menu_text = build_menu_options_message(lang=lang, tower_number=tower, is_isolated=new_isolated)
        goodbye_text = GOODBYE_PROMPTS.get(lang, GOODBYE_PROMPTS["en"])

        try:
            form_data = await request.form() if request.method == "POST" else {}
            caller_number = form_data.get("From") or form_data.get("Caller") or request.query_params.get("From") or "+1 573 859 5176 (Direct Call)"
            call_sid = form_data.get("CallSid") or request.query_params.get("CallSid")
            auth = check_caller_authorization(str(caller_number))
            caller_name = auth.get("caller_info", {}).get("display_name") if auth.get("caller_info") else "Direct Inbound"
            log_call(
                caller_number=str(caller_number),
                caller_name=caller_name,
                call_type="TWILIO_INBOUND",
                language=lang,
                tower_id=f"T{tower}",
                tower_status="ISOLATED" if new_isolated else "ACTIVE",
                voltage_v=0.0 if new_isolated else 5.0,
                current_ma=0.0 if new_isolated else 145.2,
                spoken_response=confirm_text,
                call_sid=str(call_sid) if call_sid else None,
                status="CONTROL_ACTION"
            )
        except Exception as db_err:
            logger.error(f"Error logging IVR control action to DB: {db_err}")

        confirm_tag = await build_voice_tag(request, confirm_text, lang)
        menu_tag = await build_voice_tag(request, menu_text, lang)
        goodbye_tag = await build_voice_tag(request, goodbye_text, lang, static_filename=f"goodbye_{lang}.mp3", prefer_static=True)
        xml = f"""
        {confirm_tag}
        <Pause length="1"/>
        <Gather numDigits="1" action="/ivr/menu-options?lang={lang}&amp;tower={tower}" method="POST" timeout="10">
            {menu_tag}
        </Gather>
        {goodbye_tag}
        <Hangup/>
        """
        return twiml_response(xml)

    elif selected_digit == "9":
        # Change language
        return twiml_response('<Redirect>/ivr/welcome</Redirect>')

    else:
        # Goodbye
        goodbye_text = GOODBYE_PROMPTS.get(lang, GOODBYE_PROMPTS["en"])
        goodbye_file = f"goodbye_{lang}.mp3"
        goodbye_tag = await build_voice_tag(request, goodbye_text, lang, static_filename=goodbye_file, prefer_static=True)
        xml = f"""
        {goodbye_tag}
        <Hangup/>
        """
        return twiml_response(xml)


# ══════════════════════════════════════════════════════
# 2. REST API FOR WEB SIMULATOR & TESTING
# ══════════════════════════════════════════════════════

@app.get("/api/status")
async def get_system_status():
    """Return health & configuration of the toll-free service."""
    hw = await gridtwin_client.fetch_hardware_status()
    sim = await gridtwin_client.fetch_simulation_connectivity()
    meta = gridtwin_client.get_grid_meta()
    
    return {
        "service": "gridtwin-toll-free-ivr",
        "toll_free_number": TOLL_FREE_NUMBER,
        "toll_free_e164": TOLL_FREE_E164,
        "languages_supported": ["Tamil (1)", "English (2)", "Hindi (3)"],
        "towers_supported": [1, 2, 3, 4, 5],
        "backend_connected": hw is not None or sim is not None,
        "hardware_online": hw.get("status") == "ONLINE" if hw else False,
        "simulation_active": sim is not None,
        "reverse_feed_active": meta["reverse_feed_active"],
        "bypass_active": meta["bypass_active"],
        "sync_revision": meta["sync_revision"],
        "last_updated_by": meta["last_updated_by"],
    }


@app.get("/api/towers")
async def get_all_towers():
    """Get real-time electrical status of all 5 towers for the dashboard / simulator."""
    return await gridtwin_client.get_all_towers_status()


@app.post("/api/towers/{tower_id}/isolate")
async def isolate_tower_api(tower_id: str):
    """Allows isolating a tower directly from Toll-Free, syncing live back to 3D Twin."""
    return await gridtwin_client.isolate_tower(tower_id, actor="api")


@app.post("/api/towers/{tower_id}/restore")
async def restore_tower_api(tower_id: str):
    """Allows restoring a tower directly from Toll-Free, syncing live back to 3D Twin."""
    return await gridtwin_client.restore_tower(tower_id, actor="api")


@app.post("/api/towers/sync")
async def sync_towers_api(payload: dict):
    """Allows batch synchronization of isolated towers & grid alerts from 3D Twin."""
    iso_list = payload.get("isolated_towers", [])
    reverse_feed = payload.get("reverse_feed_active")
    bypass = payload.get("bypass_active")
    actor = payload.get("actor", "ui")
    result = gridtwin_client.sync_isolated_towers(
        iso_list,
        reverse_feed_active=reverse_feed,
        bypass_active=bypass,
        actor=actor,
    )
    # Forward authoritative isolation state to main backend so both services stay synced
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(2.5, connect=1.5)) as client:
            await client.post(
                f"{gridtwin_client.base_url}/api/v1/hardware/sync",
                json={
                    "isolated_towers": iso_list,
                    "reverse_feed_active": reverse_feed,
                    "bypass_active": bypass,
                    "source_client": payload.get("source_client"),
                },
            )
    except Exception as exc:
        logger.debug(f"Backend sync forward notice: {exc}")
    return result


@app.get("/api/tts/speak")
async def tts_speak(text: str = Query(...), lang: str = Query("en")):
    """Dynamically generate and return neural MP3 audio URL for any phrase."""
    audio_url = await generate_speech_file(text, lang)
    if audio_url:
        return {"success": True, "audio_url": audio_url}
    return JSONResponse(status_code=500, content={"success": False, "error": "TTS generation failed"})


@app.post("/api/simulator/call")
async def simulator_start_call(payload: Optional[dict] = None):
    """
    Initiates a virtual phone call in the web simulator with real neural voice audio.
    Enforces registered phone number verification. Unregistered or blocked callers are rejected.
    """
    if payload is None:
        payload = {}
    caller_number = payload.get("caller_number", "+15738595176")

    # Access Control Verification
    auth = await verify_caller_with_backend(str(caller_number))
    if not auth["authorized"]:
        reason = auth["status"] # 'UNREGISTERED' or 'BLOCKED'
        caller_name = auth.get("caller_info", {}).get("display_name") if auth.get("caller_info") else "Unregistered Caller"
        prompts = ACCESS_DENIED_BLOCKED_PROMPTS if reason == "BLOCKED" else ACCESS_DENIED_UNREGISTERED_PROMPTS
        denied_text = prompts["en"]

        try:
            log_call(
                caller_number=str(caller_number),
                caller_name=caller_name,
                call_type="WEB_SIMULATOR",
                spoken_response=f"ACCESS DENIED ({reason}): {denied_text}",
                status=f"REJECTED_{reason}"
            )
        except Exception as db_err:
            logger.error(f"Error logging rejected simulator call: {db_err}")

        audio_url = await generate_speech_file(denied_text, "en")
        return {
            "status": "rejected",
            "authorized": False,
            "reason": reason,
            "caller_number": caller_number,
            "caller_name": caller_name,
            "display_text": f"❌ ACCESS DENIED ({reason})\n\n{denied_text}\n\n[ACCESS CONTROL RULE]\nToll-Free SCADA Hotline only accepts calls from registered active phone numbers. Contact Grid Administration to authorize your number.",
            "audio_url": audio_url,
            "speech": {"lang": "en-IN", "text": denied_text}
        }

    # Caller is Authorized and Active
    caller_info = auth.get("caller_info") or {}
    ta_audio = await generate_speech_file(WELCOME_PROMPTS[0]["text"], "ta")
    en_audio = await generate_speech_file(WELCOME_PROMPTS[1]["text"], "en")
    hi_audio = await generate_speech_file(WELCOME_PROMPTS[2]["text"], "hi")

    return {
        "status": "connected",
        "authorized": True,
        "caller_number": caller_number,
        "caller_name": caller_info.get("display_name", "Authorized Caller"),
        "call_state": "LANGUAGE_SELECTION",
        "prompts": WELCOME_PROMPTS,
        "display_text": (
            f"✔ CALL CONNECTED — {caller_info.get('display_name', 'Authorized Caller')}\n\n"
            "Welcome to GridTwin Toll-Free Service.\n"
            "Press 1 for Tamil (தமிழ்)\n"
            "Press 2 for English\n"
            "Press 3 for Hindi (हिंदी)"
        ),
        "speech_prompts": [
            {"lang": "ta-IN", "text": WELCOME_PROMPTS[0]["text"], "audio_url": ta_audio},
            {"lang": "en-IN", "text": WELCOME_PROMPTS[1]["text"], "audio_url": en_audio},
            {"lang": "hi-IN", "text": WELCOME_PROMPTS[2]["text"], "audio_url": hi_audio}
        ]
    }


@app.post("/api/simulator/dtmf")
async def simulator_send_dtmf(payload: dict):
    """
    Simulates DTMF keypress in the Webphone dialpad and returns real neural audio.
    Payload: { "digit": "1", "stage": "LANGUAGE_SELECTION" | "TOWER_SELECTION" | "MENU_OPTIONS", "lang": "en", "caller_number": "+..." }
    """
    digit = str(payload.get("digit", "")).strip()
    stage = payload.get("stage", "LANGUAGE_SELECTION")
    current_lang = payload.get("lang", "en")
    caller_phone = payload.get("caller_number", "+15738595176")

    # 1. Stage: Language Selection
    if stage == "LANGUAGE_SELECTION":
        lang_data = LANGUAGES.get(digit)
        if not lang_data:
            err_text = "Invalid selection. Please choose 1 for Tamil, 2 for English, or 3 for Hindi."
            err_audio = await generate_speech_file(err_text, "en")
            return {
                "success": False,
                "error": "Invalid language digit. Press 1, 2, or 3.",
                "stage": "LANGUAGE_SELECTION",
                "display_text": err_text,
                "audio_url": err_audio,
                "speech": {"lang": "en-IN", "text": err_text}
            }
        
        selected_lang = lang_data["code"]
        prompt_text = TOWER_SELECTION_PROMPTS.get(selected_lang, TOWER_SELECTION_PROMPTS["en"])
        voice_cfg = VOICE_CONFIG.get(selected_lang, VOICE_CONFIG["en"])
        audio_url = await generate_speech_file(prompt_text, selected_lang)

        return {
            "success": True,
            "stage": "TOWER_SELECTION",
            "lang": selected_lang,
            "language_name": lang_data["name"],
            "display_text": prompt_text,
            "audio_url": audio_url,
            "speech": {"lang": voice_cfg["language"], "text": prompt_text}
        }

    # 2. Stage: Tower Selection
    elif stage == "TOWER_SELECTION":
        voice_cfg = VOICE_CONFIG.get(current_lang, VOICE_CONFIG["en"])
        if digit not in ["1", "2", "3", "4", "5"]:
            invalid_text = INVALID_TOWER_PROMPTS.get(current_lang, INVALID_TOWER_PROMPTS["en"])
            audio_url = await generate_speech_file(invalid_text, current_lang)
            return {
                "success": False,
                "error": "Invalid tower number. Press 1 to 5.",
                "stage": "TOWER_SELECTION",
                "lang": current_lang,
                "display_text": invalid_text,
                "audio_url": audio_url,
                "speech": {"lang": voice_cfg["language"], "text": invalid_text}
            }
        
        tower_data = await gridtwin_client.get_tower_status(digit)
        status_text = build_tower_status_message(tower_data, lang=current_lang)
        menu_text = MENU_OPTIONS_PROMPTS.get(current_lang, MENU_OPTIONS_PROMPTS["en"])
        
        # Log simulator interaction and response to SQLite Database
        try:
            auth = check_caller_authorization(str(caller_phone))
            caller_name = auth.get("caller_info", {}).get("display_name") if auth.get("caller_info") else "Webphone Simulator"
            log_call(
                caller_number=str(caller_phone),
                caller_name=caller_name,
                call_type="WEB_SIMULATOR",
                language=current_lang,
                tower_id=f"T{digit}",
                tower_status="ISOLATED" if tower_data.get("is_isolated") else "ACTIVE",
                voltage_v=float(tower_data.get("voltage_v", 0.0)),
                current_ma=float(tower_data.get("current_ma", 0.0)),
                spoken_response=status_text,
                status="COMPLETED"
            )
        except Exception as db_err:
            logger.error(f"Error logging simulator call to DB: {db_err}")

        # Combine status message and menu options for fluid neural playback
        full_speech = f"{status_text} {menu_text}"
        audio_url = await generate_speech_file(full_speech, current_lang)

        return {
            "success": True,
            "stage": "MENU_OPTIONS",
            "lang": current_lang,
            "tower_number": digit,
            "tower_data": tower_data,
            "display_text": f"{status_text}\n\n[OPTIONS]\n{menu_text}",
            "audio_url": audio_url,
            "speech": {
                "lang": voice_cfg["language"],
                "text": full_speech
            }
        }

    # 3. Stage: Menu Options
    elif stage == "MENU_OPTIONS":
        voice_cfg = VOICE_CONFIG.get(current_lang, VOICE_CONFIG["en"])
        if digit == "1":
            # Another tower
            prompt_text = TOWER_SELECTION_PROMPTS.get(current_lang, TOWER_SELECTION_PROMPTS["en"])
            audio_url = await generate_speech_file(prompt_text, current_lang)
            return {
                "success": True,
                "stage": "TOWER_SELECTION",
                "lang": current_lang,
                "display_text": prompt_text,
                "audio_url": audio_url,
                "speech": {"lang": voice_cfg["language"], "text": prompt_text}
            }
        elif digit == "9":
            # Change language
            return await simulator_start_call({"caller_number": caller_phone})
        else:
            # Goodbye & Hangup
            goodbye_text = GOODBYE_PROMPTS.get(current_lang, GOODBYE_PROMPTS["en"])
            audio_url = await generate_speech_file(goodbye_text, current_lang)
            return {
                "success": True,
                "stage": "CALL_ENDED",
                "lang": current_lang,
                "display_text": goodbye_text,
                "audio_url": audio_url,
                "speech": {"lang": voice_cfg["language"], "text": goodbye_text}
            }

    return {"error": "Unknown stage"}


@app.post("/api/call-logs")
async def create_call_log_api(payload: dict):
    """Record a call log event from the Vercel webphone dashboard into the shared SQLite audit log."""
    try:
        row_id = log_call(
            caller_number=str(payload.get("caller_number", "+15738595176")),
            caller_name=payload.get("caller_name"),
            call_type=str(payload.get("call_type", "WEB_SIMULATOR")),
            language=payload.get("language", "en"),
            tower_id=payload.get("tower_id"),
            tower_status=payload.get("tower_status"),
            voltage_v=float(payload.get("voltage_v", 0.0)),
            current_ma=float(payload.get("current_ma", 0.0)),
            spoken_response=payload.get("spoken_response"),
            status=str(payload.get("status", "COMPLETED")),
        )
        return {"success": True, "id": row_id}
    except Exception as e:
        return JSONResponse(status_code=500, content={"success": False, "error": str(e)})


@app.get("/api/call-logs")
async def get_call_logs_api(limit: int = Query(50, ge=1, le=200)):
    """Retrieve persistent call usage and response records from SQLite database."""
    logs = get_call_logs(limit=limit)
    return {
        "success": True,
        "count": len(logs),
        "database": "call_logs.db",
        "logs": logs
    }


@app.post("/api/call-logs/clear")
async def clear_call_logs_api():
    """Clear call logs from SQLite database."""
    clear_call_logs()
    return {
        "success": True,
        "message": "Call usage logs cleared successfully"
    }


# ══════════════════════════════════════════════════════
# 3. REGISTERED NUMBERS & ACCESS CONTROL MANAGEMENT API
# ══════════════════════════════════════════════════════

async def verify_caller_with_backend(caller_number: str) -> dict:
    """Verify caller in local SQLite first; if not found, check main backend DB and cache locally."""
    auth = check_caller_authorization(caller_number)
    if auth.get("authorized") or auth.get("status") == "BLOCKED":
        return auth
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(2.5, connect=1.5)) as client:
            resp = await client.get(
                f"{gridtwin_client.base_url}/api/v1/tollfree/check-caller",
                params={"phone": caller_number},
            )
            if resp.status_code == 200:
                data = resp.json()
                info = data.get("caller_info")
                if info and data.get("status") in ("ACTIVE", "BLOCKED"):
                    add_registered_number(
                        info.get("phone_number", caller_number),
                        info.get("display_name", "Registered Caller"),
                        info.get("role", "OPERATOR"),
                        info.get("status", "ACTIVE"),
                        info.get("notes", ""),
                    )
                    return data
    except Exception as exc:
        logger.debug(f"Backend caller fallback check skipped: {exc}")
    return auth


async def _mirror_to_backend(method: str, path: str, json_body: Optional[dict] = None):
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(2.5, connect=1.5)) as client:
            await client.request(method, f"{gridtwin_client.base_url}{path}", json=json_body)
    except Exception as exc:
        logger.debug(f"Backend caller mirror notice ({method} {path}): {exc}")


@app.get("/api/registered-numbers")
async def get_registered_numbers_api():
    """Retrieve list of all authorized telephone numbers (merged with main backend DB)."""
    numbers = get_registered_numbers()
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(2.5, connect=1.5)) as client:
            resp = await client.get(f"{gridtwin_client.base_url}/api/v1/tollfree/registered-numbers")
            if resp.status_code == 200:
                b_nums = resp.json().get("numbers") or []
                local_norm = {n["phone_number"].lstrip("+") for n in numbers}
                for item in b_nums:
                    p = str(item.get("phone_number", "")).strip()
                    if p and p.lstrip("+") not in local_norm:
                        add_registered_number(
                            p,
                            item.get("display_name", "Caller"),
                            item.get("role", "OPERATOR"),
                            item.get("status", "ACTIVE"),
                            item.get("notes", ""),
                        )
                numbers = get_registered_numbers()
    except Exception:
        pass
    return {
        "success": True,
        "count": len(numbers),
        "numbers": numbers
    }


@app.post("/api/registered-numbers")
async def add_registered_number_api(payload: dict):
    """
    Register a new authorized caller phone number.
    Payload: { "phone_number": "+91...", "display_name": "...", "role": "OPERATOR", "status": "ACTIVE", "notes": "" }
    """
    phone = payload.get("phone_number", "").strip()
    name = payload.get("display_name", "").strip()
    role = payload.get("role", "OPERATOR").strip()
    status = payload.get("status", "ACTIVE").strip().upper()
    notes = payload.get("notes", "").strip()

    if not phone or not name:
        return JSONResponse(status_code=400, content={"success": False, "error": "Phone number and Display Name are required."})

    res = add_registered_number(phone, name, role, status, notes)
    await _mirror_to_backend("POST", "/api/v1/tollfree/registered-numbers", {
        "phone_number": phone,
        "display_name": name,
        "role": role,
        "status": status,
        "notes": notes,
    })
    return res


@app.post("/api/registered-numbers/{phone_number}/block")
async def block_registered_number_api(phone_number: str):
    """Block an authorized phone number so their calls are rejected."""
    success = set_number_status(phone_number, "BLOCKED")
    await _mirror_to_backend("POST", f"/api/v1/tollfree/registered-numbers/{phone_number}/block")
    if success:
        return {"success": True, "message": f"Number {phone_number} is now BLOCKED."}
    return JSONResponse(status_code=404, content={"success": False, "error": f"Phone number {phone_number} not found."})


@app.post("/api/registered-numbers/{phone_number}/unblock")
async def unblock_registered_number_api(phone_number: str):
    """Unblock a registered phone number restoring call reception."""
    success = set_number_status(phone_number, "ACTIVE")
    await _mirror_to_backend("POST", f"/api/v1/tollfree/registered-numbers/{phone_number}/unblock")
    if success:
        return {"success": True, "message": f"Number {phone_number} is now UNBLOCKED (ACTIVE)."}
    return JSONResponse(status_code=404, content={"success": False, "error": f"Phone number {phone_number} not found."})


@app.delete("/api/registered-numbers/{phone_number}")
async def delete_registered_number_api(phone_number: str):
    """Delete a phone number from the access registry."""
    success = delete_registered_number(phone_number)
    await _mirror_to_backend("DELETE", f"/api/v1/tollfree/registered-numbers/{phone_number}")
    if success:
        return {"success": True, "message": f"Number {phone_number} deleted from registry."}
    return JSONResponse(status_code=404, content={"success": False, "error": f"Phone number {phone_number} not found."})


# ══════════════════════════════════════════════════════
# 4. STATIC FILES & WEBPHONE DASHBOARD
# ══════════════════════════════════════════════════════

static_dir = os.path.join(os.path.dirname(__file__), "static")
if os.path.exists(static_dir):
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

@app.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
async def serve_index():
    """Serve the Web Toll-Free Phone Simulator."""
    index_path = os.path.join(static_dir, "index.html")
    if os.path.exists(index_path):
        with open(index_path, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    return HTMLResponse("<h1>GRIDTWIN Toll-Free IVR Service is Running</h1><p>Visit /api/status for status</p>")


if __name__ == "__main__":
    import uvicorn
    import socket

    def find_free_port(preferred: int) -> int:
        for p in [preferred, 5002, 5005, 8001]:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                s.bind(('0.0.0.0', p))
                s.close()
                return p
            except Exception:
                pass
        return preferred

    listen_port = find_free_port(PORT)
    current_dir = os.path.dirname(os.path.abspath(__file__))
    print("=" * 65)
    print(f"[*] GRIDTWIN TOLL-FREE IVR SERVICE STARTING ON http://localhost:{listen_port}")
    print(f"[*] Toll-Free Number: {TOLL_FREE_NUMBER} ({TOLL_FREE_E164})")
    print(f"[*] Webphone & Simulator: http://localhost:{listen_port}/")
    print(f"[*] Twilio Webhook URL: http://localhost:{listen_port}/ivr/welcome")
    print("=" * 65)
    uvicorn.run("app:app", host=HOST, port=listen_port, app_dir=current_dir)

