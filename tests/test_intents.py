from core.intents import parse

APPS = {"vs code", "notepad", "spotify", "calculator"}
WINDOWS = {"notepad", "chrome"}


def p(text):
    return parse(text, lambda n: n.lower() in APPS, lambda n: n.lower() in WINDOWS)


def tools(text):
    r = p(text)
    return None if r is None else [(i.tool, i.args) for i in r]


def test_spec_example():
    assert tools("Hey Max, open VS Code and set volume to 30") == [
        ("open_app", {"name": "VS Code"}), ("set_volume", {"level": 30})]


def test_volume_forms():
    assert tools("turn the volume down") == [("set_volume", {"change": -10})]
    assert tools("volume up by 20") == [("set_volume", {"change": 20})]
    assert tools("set the volume to 45%") == [("set_volume", {"level": 45})]
    assert tools("mute") == [("set_volume", {"mute": True})]
    assert tools("unmute the sound") == [("set_volume", {"mute": False})]


def test_media_power_screen():
    assert tools("play music") == [("media_control", {"action": "play_pause"})]
    assert tools("next song") == [("media_control", {"action": "next"})]
    assert tools("take a screenshot") == [("take_screenshot", {})]
    assert tools("lock the laptop") == [("power", {"action": "lock"})]
    assert tools("shut down the computer") == [("power", {"action": "shutdown"})]
    assert tools("go online") == [("set_mode", {"mode": "online"})]


def test_close_and_switch():
    assert tools("close notepad") == [("close_app", {"name": "notepad"})]
    assert tools("close all notepad windows") == [("close_app", {"name": "notepad", "all_windows": True})]
    assert tools("switch to chrome") == [("switch_window", {"name": "chrome"})]


def test_files_and_notes():
    assert tools("find my zebra budget file") == [("find_file", {"name": "zebra budget"})]
    assert tools("where is my tax return pdf") == [("find_file", {"name": "tax return pdf"})]
    assert tools("Make a note titled Shopping: buy milk and eggs") == [
        ("create_note", {"title": "Shopping", "text": "buy milk and eggs"})]
    assert tools("take a note: call the bank tomorrow") == [
        ("create_note", {"title": "call the bank tomorrow", "text": "call the bank tomorrow"})]


def test_screen_questions_go_to_vision():
    assert tools("Read my screen and tell me which app is in front.")[0][0] == "read_screen"
    assert tools("What does this error on my screen mean?")[0][0] == "read_screen"
    assert tools("take a screenshot of my screen") == [("take_screenshot", {})]
    assert p("make my screen brighter") is None


def test_unknown_things_fall_back_to_llm():
    assert p("open the pod bay doors") is None          # no such app
    assert p("close the door") is None                  # no such window
    assert p("start a timer for 5 minutes") is None     # not an app
    assert p("open my documents folder") is None        # files go to the LLM
    assert p("what is the volume?") is None             # questions go to the LLM
    assert p("open notepad and write a poem") is None   # one unknown clause -> whole request to LLM
    assert p("explain how volume knobs work") is None
