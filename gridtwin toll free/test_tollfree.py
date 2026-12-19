"""GRIDTWIN Toll-Free IVR Service - Automated Test Suite"""

import sys
import os

# Ensure UTF-8 output on Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from starlette.testclient import TestClient
from app import app

client = TestClient(app)

def run_tests():
    print("Testing GRIDTWIN Toll-Free IVR Service...")

    # 1. Test Welcome endpoint (Neural <Play> without duplicate <Say>)
    res = client.get("/ivr/welcome")
    assert res.status_code == 200, f"Welcome failed: {res.status_code}"
    assert "<Gather" in res.text, "Gather missing in welcome"
    assert "<Play>" in res.text, "Neural <Play> missing in welcome"
    assert "welcome_all.mp3" in res.text, "welcome_all.mp3 missing in welcome"
    assert "<Say" not in res.text, "Duplicate <Say> should not appear when neural audio is active"
    print("✓ Test 1: /ivr/welcome (neural audio only) passed")

    # 1b. Test Unregistered Caller Rejection (Neural Access Denied)
    deny_res = client.post("/ivr/welcome", data={"From": "+919999900000", "CallSid": "TEST_DENY_1"})
    assert deny_res.status_code == 200
    assert "<Hangup/>" in deny_res.text
    assert "<Play>" in deny_res.text or "<Say" in deny_res.text
    print("✓ Test 1b: /ivr/welcome (unregistered rejection) passed")

    # 2. Test Select Language (1 -> Tamil)
    res = client.post("/ivr/language-selected", data={"Digits": "1"})
    assert res.status_code == 200
    assert 'action="/ivr/tower-selected?lang=ta"' in res.text
    assert "<Play>" in res.text
    print("✓ Test 2: /ivr/language-selected (Tamil) passed")

    # 3. Test Select Tower (Tower 3 in Tamil)
    res = client.post("/ivr/tower-selected?lang=ta", data={"Digits": "3"})
    assert res.status_code == 200
    assert 'action="/ivr/menu-options?lang=ta&amp;tower=3"' in res.text
    assert "<Play>" in res.text
    print("✓ Test 3: /ivr/tower-selected (Tower 3 in Tamil) passed")

    # 4. Test Select Tower (Tower 1 in English)
    res = client.post("/ivr/tower-selected?lang=en", data={"Digits": "1"})
    assert res.status_code == 200
    assert 'action="/ivr/menu-options?lang=en&amp;tower=1"' in res.text
    assert "<Play>" in res.text
    print("✓ Test 4: /ivr/tower-selected (Tower 1 in English) passed")

    # 5. Test Select Tower (Tower 1 in Hindi)
    res = client.post("/ivr/tower-selected?lang=hi", data={"Digits": "1"})
    assert res.status_code == 200
    assert 'action="/ivr/menu-options?lang=hi&amp;tower=1"' in res.text
    assert "<Play>" in res.text
    print("✓ Test 5: /ivr/tower-selected (Tower 1 in Hindi) passed")

    # 6. Test Simulator Call initiation
    call_res = client.post("/api/simulator/call")
    assert call_res.status_code == 200
    assert call_res.json()["status"] == "connected"
    print("✓ Test 6: /api/simulator/call passed")

    # 7. Test Simulator DTMF (Language: English)
    dtmf_res = client.post("/api/simulator/dtmf", json={"digit": "2", "stage": "LANGUAGE_SELECTION"})
    assert dtmf_res.status_code == 200
    assert dtmf_res.json()["lang"] == "en"
    print("✓ Test 7: /api/simulator/dtmf (English) passed")

    # 8. Test Simulator DTMF (Isolate Tower 3 and verify status report)
    client.post("/api/towers/T3/isolate")
    tower_res = client.post("/api/simulator/dtmf", json={"digit": "3", "stage": "TOWER_SELECTION", "lang": "en"})
    assert tower_res.status_code == 200
    assert "ISOLATED" in tower_res.json()["display_text"]
    print("✓ Test 8: /api/simulator/dtmf (Tower 3 isolated) passed")

    # 9. Test /api/towers status
    all_towers = client.get("/api/towers")
    assert all_towers.status_code == 200
    t_data = all_towers.json()
    assert "1" in t_data and "5" in t_data
    print("✓ Test 9: /api/towers passed")

    # 10. Test Menu Options (1 -> loop back to tower selection)
    menu_res = client.post("/ivr/menu-options?lang=en&tower=3", data={"Digits": "1"})
    assert menu_res.status_code == 200
    assert "/ivr/language-selected?lang=en" in menu_res.text
    print("✓ Test 10: /ivr/menu-options (Repeat tower) passed")

    # 11. Test Menu Options (2 -> restore isolated Tower 3 from phone keypad)
    restore_res = client.post("/ivr/menu-options?lang=en&tower=3", data={"Digits": "2"})
    assert restore_res.status_code == 200
    assert "<Play>" in restore_res.text
    t3_after = client.get("/api/towers").json()["3"]
    assert t3_after["is_isolated"] is False
    print("✓ Test 11: /ivr/menu-options (Keypad Restore T3) passed")

    # 12. Test Call Audit Logs persistence
    logs_res = client.get("/api/call-logs?limit=10")
    assert logs_res.status_code == 200
    assert logs_res.json()["count"] > 0
    print("✓ Test 12: /api/call-logs persistence passed")

    print("\n🎉 ALL 12 TESTS PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    run_tests()

