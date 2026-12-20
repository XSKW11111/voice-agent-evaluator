"""Pure selection rules. Never persist the unfiltered Codex window snapshot."""

from pathlib import Path


class SelectionError(ValueError):
    pass


BUTTONS = {
    "start-dictation": {"dictate", "start dictation", "voice dictation", "start voice dictation"},
    "stop-dictation": {"stop dictation", "finish dictation", "end dictation", "stop recording", "finish recording"},
    "submit": {"send", "send message", "submit", "submit prompt"},
}
EDITOR_HINTS = ("message", "prompt", "ask codex", "ask anything", "composer")
SELECTORS = {"AXButton", "AXMenuButton", "AXPopUpButton"}
SIDEBAR = {"AXOutline", "AXRow", "AXList"}
CHROME_LABELS = {"address and search bar"}
DICTATION_SEND = {"transcribe and send", "finish dictation and submit", "finish dictation and send"}
DICTATION_PENDING = {"starting dictation; click to cancel", "finishing dictation", "cancel transcription"}


def composer_button_labels(node):
    names = labels(node)
    value = node.get("value")
    if isinstance(value, str):
        names.add(value.strip().casefold())
    return names


def center(rect):
    return rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] / 2


def inside(rect, point, dx=0, dy=0):
    x, y = point
    return (rect["x"] - dx <= x <= rect["x"] + rect["width"] + dx
            and rect["y"] - dy <= y <= rect["y"] + rect["height"] + dy)


def labels(node):
    return {s.strip().casefold() for s in node["labels"]}


def codex_selection(snapshot, workspace, action, expected=None):
    """Return public state and, for a press, the native references to revalidate."""
    if snapshot.get("version") != 1:
        raise SelectionError("Incompatible Codex snapshot. Run setup.")
    nodes = [n for n in snapshot["nodes"] if n.get("bounds")
             and not SIDEBAR.intersection(n["ancestry"])
             and inside(snapshot["bounds"], center(n["bounds"]))]
    editors = [n for n in nodes if n["role"] in {"AXTextArea", "AXTextField"}
               and isinstance(n.get("value"), str)]
    named = [n for n in editors if any(h in s for s in labels(n) for h in EDITOR_HINTS)]
    candidates = named or [n for n in editors if n["role"] == "AXTextArea"]
    if len(candidates) != 1:
        raise SelectionError(f"Codex composer ambiguous (nodes={len(nodes)}, editors={len(candidates)}).")
    editor = candidates[0]
    near = [n for n in nodes if inside(editor["bounds"], center(n["bounds"]), 64, 110)]
    names = {str(workspace), Path(workspace).name}
    project_labels = {f"Change project: {name}" for name in names}
    markers = [n for n in near if n["role"] in SELECTORS | {"AXGroup", "AXStaticText"}
               and (n["role"] in SELECTORS or SELECTORS.intersection(n["ancestry"]))
               and inside(editor["bounds"], center(n["bounds"]), dy=110)
               and (any(isinstance(v, str) and v.strip() in names for v in [*n["labels"], n.get("value")])
                    or (n["role"] == "AXPopUpButton" and project_labels.intersection(n["labels"])))]
    title_match = snapshot["title"] in names
    if not title_match and not markers:
        raise SelectionError(f"Codex workspace unverified (nodes={len(nodes)}, nearby selectors=0, editors=1).")
    controls = [(n, composer_button_labels(n)) for n in near if n["role"] == "AXButton"]
    buttons = {key: [n for n, names in controls if names & choices
                     and not names & (DICTATION_SEND | DICTATION_PENDING | {"cancel dictation"})]
               for key, choices in BUTTONS.items()}
    if any(len(matches) > 1 for matches in buttons.values()):
        raise SelectionError("Ambiguous controls near the Codex composer.")
    text = editor["value"]
    if editor["role"] == "AXTextArea" and text == "\n":
        text = ""
    signals = set().union(*(names for _, names in controls))
    pending = bool(signals & DICTATION_PENDING)
    recording = bool(buttons["stop-dictation"]) and not pending
    if recording and buttons["start-dictation"]:
        raise SelectionError("Conflicting Dictate and stop controls in the composer.")
    if action == "stop-dictation" and not recording:
        raise SelectionError("No unambiguous non-sending stop control for dictation.")
    idle = not (pending or recording or signals & (DICTATION_SEND | {"cancel dictation"}))
    if action in {"start-dictation", "submit"} and not idle:
        raise SelectionError("Dictation is still active or transitioning.")
    known = DICTATION_PENDING | DICTATION_SEND | {"cancel dictation"} | set().union(*BUTTONS.values())
    state = dict(workspace_match="window_title" if title_match else "composer_selector",
                 composer_text=text, dictation_ready=idle and bool(buttons["start-dictation"]),
                 composer_controls=sorted(signals & known),
                 dictation_recording=recording, send_ready=bool(buttons["submit"]), at=snapshot["at"])
    if action == "codex-state":
        return state, None
    if not buttons.get(action):
        raise SelectionError(f"Missing Codex control for {action}.")
    if action == "start-dictation" and (text or recording):
        raise SelectionError("The designated composer is not empty and idle.")
    if action == "submit" and (not text.strip() or recording or text != expected):
        raise SelectionError("The designated composer no longer contains the observed finished dictation.")
    marker = "-" if title_match else markers[0]["ref"]
    return state, (snapshot["window"], marker, editor["ref"], buttons[action][0]["ref"])


def chrome_selection(observation):
    """Select one native field and retain the existing evidence schema."""
    observation = observation.copy()
    frame = observation["window_bounds"]
    fields = observation.pop("fields")
    matches = [f for f in fields if labels(f) & CHROME_LABELS]
    if len(matches) != 1:
        raise SelectionError("Expected one Chrome address bar.")
    field = matches[0].copy()
    rect = field["bounds"]
    if (not inside(frame, (rect["x"], rect["y"])) or
            not inside(frame, (rect["x"] + rect["width"], rect["y"] + rect["height"])) or
            center(rect)[1] - frame["y"] >= 180):
        raise SelectionError("Chrome address bar outside toolbar.")
    index = field.pop("index")
    if "native_accessibility_tree" in observation:
        tree = observation["native_accessibility_tree"]
        if not 0 <= index < len(tree) or tree[index].get("role") != field["role"]:
            raise SelectionError("Chrome field is missing from the captured tree.")
        observation["native_accessibility_tree"] = [
            dict(node, address_bar=i == index) for i, node in enumerate(tree)
        ]
    for key in ("address_bar_unobscured", "visible_region"):
        if key in field:
            observation[key] = field.pop(key)
    observation["address_bar"] = field
    return observation


def recording_toolbar(snapshot, anchor):
    """Recording replaces both the new-chat editor and the project picker."""
    if snapshot.get("version") != 1 or snapshot["window"] != anchor["window"]:
        raise SelectionError("Codex recording window changed.")
    row = [n for n in snapshot["nodes"] if n["role"] == "AXButton" and n.get("bounds")
           and not SIDEBAR.intersection(n["ancestry"])
           and inside(snapshot["bounds"], center(n["bounds"]))
           and abs(center(n["bounds"])[1] - center(anchor["bounds"])[1]) <= 3]
    result = {}
    for name in ("Stop dictation", "Cancel dictation"):
        matches = [n for n in row if name.casefold() in composer_button_labels(n)]
        if len(matches) != 1 or composer_button_labels(matches[0]) & (DICTATION_SEND | DICTATION_PENDING):
            return None
        result[name] = matches[0]["bounds"]
    stop, cancel = result.values()
    if stop != anchor["bounds"] or center(cancel)[0] >= center(stop)[0]:
        return None
    return result
