"""GRIDTWIN Toll-Free IVR Service - Multi-Lingual Message Engine

Provides voice text & prompts for:
1. Tamil (தமிழ்)
2. English
3. Hindi (हिंदी)

Handles DTMF prompts, live tower status reporting (isolated/normal, current passing/cut off),
and call navigation.
"""

from typing import Dict, Any, Optional

# Multi-lingual voice configurations for Twilio TwiML <Say>
VOICE_CONFIG = {
    "ta": {
        "language": "ta-IN",
        "voice": "Google.ta-IN-Standard-A",
    },
    "en": {
        "language": "en-IN",
        "voice": "Google.en-IN-Standard-A",
    },
    "hi": {
        "language": "hi-IN",
        "voice": "Google.hi-IN-Standard-A",
    }
}

# Initial Welcome Greeting: asks caller to select language
# 1 for Tamil, 2 for English, 3 for Hindi
WELCOME_PROMPTS = [
    {
        "lang": "ta",
        "text": "கிரிட்த்வின் ஸ்மார்ட் மின் பகிர்மான சேவைக்கு நல்வரவு. தமிழுக்கு ஒன்று அழுத்தவும்.",
    },
    {
        "lang": "en",
        "text": "Welcome to GridTwin Power Distribution Monitoring System. For English, press 2.",
    },
    {
        "lang": "hi",
        "text": "ग्रिडट्विन स्मार्ट विद्युत वितरण सेवा में आपका स्वागत है। हिंदी के लिए तीन दबाएं।",
    }
]

# Prompts after language is selected: Ask for Tower ID (1 to 5)
TOWER_SELECTION_PROMPTS = {
    "ta": (
        "மின் கோபுரத்தின் நேரடி நிலையை அறிய, ஒன்று முதல் ஐந்து வரை உள்ள கோபுர எண்ணை அழுத்தவும்."
    ),
    "en": (
        "Please enter the Tower ID from 1 to 5 to check its current status."
    ),
    "hi": (
        "टावर की लाइव स्थिति जानने के लिए, कृपया एक से पांच तक टावर नंबर दर्ज करें।"
    )
}

# Invalid Tower Selection
INVALID_TOWER_PROMPTS = {
    "ta": (
        "தவறான கோபுர எண். தயவுசெய்து ஒன்று முதல் ஐந்து வரை உள்ள எண்ணை மட்டும் அழுத்தவும்."
    ),
    "en": (
        "Invalid Tower ID. Please enter a valid number from 1 to 5."
    ),
    "hi": (
        "अमान्य टावर नंबर। कृपया एक से पांच के बीच का नंबर ही दर्ज करें।"
    )
}

# Post-status menu options
MENU_OPTIONS_PROMPTS = {
    "ta": (
        "மற்றொரு கோபுரத்தின் நிலையை அறிய, 1-ஐ அழுத்தவும். "
        "மொழியை மாற்ற, 9-ஐ அழுத்தவும். "
        "அழைப்பை முடிக்க விரும்பினால், தயவுசெய்து தொடர்பை துண்டிக்கவும்."
    ),
    "en": (
        "To check another tower, press 1. "
        "To change your language, press 9. "
        "To end this call, please hang up."
    ),
    "hi": (
        "किसी अन्य टावर की स्थिति जानने के लिए 1 दबाएं। "
        "भाषा बदलने के लिए 9 दबाएं। "
        "कॉल समाप्त करने के लिए कृपया फोन काट दें।"
    )
}

# Goodbye Messages
GOODBYE_PROMPTS = {
    "ta": "கிரிட்த்வின் மின் பகிர்மான கண்காணிப்பு சேவையை அழைத்ததற்கு நன்றி. வணக்கம்.",
    "en": "Thank you for calling GridTwin Distribution Monitoring Service. Goodbye.",
    "hi": "ग्रिडट्विन विद्युत वितरण सेवा में कॉल करने के लिए धन्यवाद। आपका दिन शुभ हो।"
}

# Timeout / No input prompts
TIMEOUT_PROMPTS = {
    "ta": "எந்த எண்ணும் தேர்ந்தெடுக்கப்படவில்லை. மீண்டும் முயற்சிக்கவும்.",
    "en": "No input received. Please try again.",
    "hi": "कोई इनपुट प्राप्त नहीं हुआ। कृपया पुनः प्रयास करें।"
}

# Access Denied: Unregistered Phone Number
ACCESS_DENIED_UNREGISTERED_PROMPTS = {
    "en": "Access Denied. Your telephone number is not registered on the GridTwin authorized personnel list. Call disconnected.",
    "ta": "அனுமதி மறுக்கப்பட்டது. உங்கள் தொலைபேசி எண் அங்கீகரிக்கப்பட்ட பட்டியலில் பதிவு செய்யப்படவில்லை. இணைப்பு துண்டிக்கப்படுகிறது.",
    "hi": "प्रवेश अस्वीकृत। आपका फ़ोन नंबर ग्रिडट्विन अधिकृत सूची में पंजीकृत नहीं है। कॉल समाप्त की जा रही है।"
}

# Access Denied: Blocked Phone Number
ACCESS_DENIED_BLOCKED_PROMPTS = {
    "en": "Access Denied. Your registered telephone number has been temporarily blocked by grid security administration. Call disconnected.",
    "ta": "அனுமதி மறுக்கப்பட்டது. உங்கள் பதிவு செய்யப்பட்ட தொலைபேசி எண் நிர்வாகத்தால் முடக்கப்பட்டுள்ளது. இணைப்பு துண்டிக்கப்படுகிறது.",
    "hi": "प्रवेश अस्वीकृत। आपका पंजीकृत फ़ोन नंबर सुरक्षा प्रशासन द्वारा ब्लॉक कर दिया गया है। कॉल समाप्त की जा रही है।"
}


def build_menu_options_message(lang: str = "en", tower_number: Optional[str] = None, is_isolated: bool = False) -> str:
    """Build follow-up menu prompt with optional live Isolate/Restore action for the selected tower."""
    if not tower_number:
        return MENU_OPTIONS_PROMPTS.get(lang, MENU_OPTIONS_PROMPTS["en"])

    if lang == "ta":
        action_prompt = (
            f"கோபுரம் {tower_number}-ஐ மீண்டும் இயக்க, 2-ஐ அழுத்தவும். "
            if is_isolated
            else f"கோபுரம் {tower_number}-ஐ தனிமைப்படுத்த, 2-ஐ அழுத்தவும். "
        )
        return (
            f"{action_prompt}"
            "மற்றொரு கோபுரத்தின் நிலையை அறிய, 1-ஐ அழுத்தவும். "
            "மொழியை மாற்ற, 9-ஐ அழுத்தவும். "
            "அழைப்பை முடிக்க, பூஜ்ஜியம் அழுத்தவும் அல்லது தொடர்பை துண்டிக்கவும்."
        )
    elif lang == "hi":
        action_prompt = (
            f"टावर {tower_number} को पुनः चालू करने के लिए 2 दबाएं। "
            if is_isolated
            else f"टावर {tower_number} को आइसोलेट करने के लिए 2 दबाएं। "
        )
        return (
            f"{action_prompt}"
            "किसी अन्य टावर की स्थिति जानने के लिए 1 दबाएं। "
            "भाषा बदलने के लिए 9 दबाएं। "
            "कॉल समाप्त करने के लिए 0 दबाएं या फोन काट दें।"
        )
    else:
        action_prompt = (
            f"To restore Tower {tower_number}, press 2. "
            if is_isolated
            else f"To isolate Tower {tower_number}, press 2. "
        )
        return (
            f"{action_prompt}"
            "To check another tower, press 1. "
            "To change your language, press 9. "
            "To end this call, press 0 or hang up."
        )


def build_tower_action_confirmation(tower_number: str, isolated: bool, lang: str = "en") -> str:
    """Spoken confirmation after a caller isolates or restores a tower from the phone keypad."""
    if lang == "ta":
        if isolated:
            return (
                f"உறுதிப்படுத்தல்: கோபுரம் {tower_number} இப்போது தனிமைப்படுத்தப்பட்டுள்ளது. "
                f"மின்சாரம் துண்டிக்கப்பட்டு, 3D டிஜிட்டல் ட்வின் மற்றும் வன்பொருளுடன் இணைக்கப்பட்டுள்ளது."
            )
        return (
            f"உறுதிப்படுத்தல்: கோபுரம் {tower_number} இப்போது மீண்டும் இயக்கப்பட்டுள்ளது. "
            f"மின்சாரம் சீராக பாய்கிறது மற்றும் 3D டிஜிட்டல் ட்வின் உடன் இணைக்கப்பட்டுள்ளது."
        )
    elif lang == "hi":
        if isolated:
            return (
                f"पुष्टिकरण: टावर {tower_number} को अब सफलतापूर्वक आइसोलेट कर दिया गया है। "
                f"विद्युत आपूर्ति बंद कर दी गई है और डिजिटल ट्विन सिंक हो गया है।"
            )
        return (
            f"पुष्टिकरण: टावर {tower_number} को अब पुनः चालू कर दिया गया है। "
            f"विद्युत प्रवाह सामान्य है और डिजिटल ट्विन सिंक हो गया है।"
        )
    else:
        if isolated:
            return (
                f"Confirmed: Tower {tower_number} is now ISOLATED. "
                f"Power supply has been cut off and synced with the GridTwin 3D Digital Twin."
            )
        return (
            f"Confirmed: Tower {tower_number} has been RESTORED. "
            f"Power transmission is active and synced with the GridTwin 3D Digital Twin."
        )


def build_tower_status_message(tower_data: Dict[str, Any], lang: str = "en") -> str:
    """
    Generate spoken status message in the selected language.
    
    Tells:
    - Tower ID / Name
    - Isolated vs Normal
    - Current passing or power cut off
    - Telemetry current (mA) and voltage (V)
    - Reverse feed hazard warning if active
    """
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
            msg = (
                f"எச்சரிக்கை அறிக்கை: கோபுரம் {tower_num} தற்போது தனிமைப்படுத்தப்பட்டுள்ளது. "
                f"இந்த கோபுரத்திற்கான மின் இணைப்பு துண்டிக்கப்பட்டுள்ளது. "
                f"தற்போது இதில் மின்சாரம் பாயவில்லை."
            )
        elif downstream_outage or not current_passing:
            msg = (
                f"அறிக்கை: கோபுரம் {tower_num} தனிமைப்படுத்தப்படவில்லை, ஆனால் முந்தைய கோபுரம் தனிமைப்படுத்தப்பட்டுள்ளதால் "
                f"மற்றும் பைபாஸ் பாதை இயக்கப்படாததால் மின்சாரம் துண்டிக்கப்பட்டுள்ளது. மின்னோட்டம் பூஜ்ஜியம் மில்லி ஆம்பியர்."
            )
        else:
            current_str = f"{current_ma:.1f}" if current_ma > 0 else "இயல்பு"
            route_note = "மாற்று பைபாஸ் பாதை வழியாக மின்சாரம் சீராக பாய்கிறது." if via_bypass else "மின் இணைப்பு சீராக இயங்குகிறது மற்றும் மின்சாரம் பாய்கிறது."
            msg = (
                f"கோபுரம் {tower_num} நேரடி நிலை அறிக்கை: "
                f"கோபுரம் {tower_num} தனிமைப்படுத்தப்படவில்லை. {route_note} "
                f"மின்னோட்டம் {current_str} மில்லி ஆம்பியர், மின் அழுத்தம் {voltage_v:.1f} வோல்ட்."
            )
            if reverse_feed:
                msg += " எச்சரிக்கை: ரிவர்ஸ் ஃபீட் மின்னோட்டம் கண்டறியப்பட்டுள்ளது."
        return msg

    elif lang == "hi":
        if is_isolated:
            msg = (
                f"चेतावनी रिपोर्ट: टावर {tower_num} वर्तमान में आइसोलेटेड यानी अलग कर दिया गया है। "
                f"विद्युत आपूर्ति काट दी गई है और कोई करंट प्रवाहित नहीं हो रहा है।"
            )
        elif downstream_outage or not current_passing:
            msg = (
                f"रिपोर्ट: टावर {tower_num} स्वयं आइसोलेटेड नहीं है, लेकिन पिछले टावर के आइसोलेट होने "
                f"और बायपास बंद होने के कारण विद्युत आपूर्ति कटी हुई है। करंट शून्य मिलीएम्पीयर है।"
            )
        else:
            current_str = f"{current_ma:.1f}" if current_ma > 0 else "सामान्य"
            route_note = "वैकल्पिक बायपास मार्ग से करंट प्रवाहित हो रहा है।" if via_bypass else "टावर सक्रिय है और इसमें करंट सामान्य रूप से पास हो रहा है।"
            msg = (
                f"टावर {tower_num} की लाइव स्थिति रिपोर्ट: "
                f"टावर {tower_num} आइसोलेटेड नहीं है। {route_note} "
                f"वर्तमान करंट {current_str} मिलीएम्पीयर और वोल्टेज {voltage_v:.1f} वोल्ट है।"
            )
            if reverse_feed:
                msg += " चेतावनी: लाइन में रिवर्स फीड करंट का पता चला है।"
        return msg

    else:  # Default English
        if is_isolated:
            msg = (
                f"Status Alert for Tower {tower_num}: Tower {tower_num} is currently ISOLATED. "
                f"Power supply is cut off. There is NO current passing through this tower."
            )
        elif downstream_outage or not current_passing:
            msg = (
                f"Status Alert for Tower {tower_num}: Tower {tower_num} is NOT isolated, "
                f"but power is cut off due to an upstream isolated tower while Bypass is OFF. Line current is 0.0 milliAmperes."
            )
        else:
            current_str = f"{current_ma:.1f}" if current_ma > 0 else "nominal"
            route_note = "Power is flowing via the Alternate Bypass Route." if via_bypass else "The tower is active and energized."
            msg = (
                f"Status Report for Tower {tower_num}: Tower {tower_num} is NOT isolated. "
                f"{route_note} Operating current is {current_str} milliAmperes at {voltage_v:.1f} Volts."
            )
            if reverse_feed:
                msg += " Alert: Reverse feed backflow current is currently detected on the corridor."
        return msg

