"""Values from the running OBS, offered by the editor next to the fields of the OBS actions."""

from lppy.driver.action_resolvers import Suggestion
from lppy.plugins.obs.models import editor_client

MEDIA_KINDS = ("ffmpeg_source", "vlc_source")


def scene_names(client) -> list[str]:
    # OBS lists the scenes from the bottom of its Scenes dock up.
    return [scene["sceneName"] for scene in reversed(client.call_or_raise("GetSceneList")["scenes"])]


def suggest_scenes(values) -> list[Suggestion]:
    with editor_client() as client:
        program = client.call_or_raise("GetCurrentProgramScene")["currentProgramSceneName"]
        return [Suggestion(name, "on air" if name == program else "") for name in scene_names(client)]


def suggest_inputs(values) -> list[Suggestion]:
    with editor_client() as client:
        inputs = client.call_or_raise("GetInputList")["inputs"]
    return [Suggestion(item["inputName"], item["inputKind"]) for item in inputs]


def suggest_media_inputs(values) -> list[Suggestion]:
    return [suggestion for suggestion in suggest_inputs(values) if suggestion.description in MEDIA_KINDS]


def suggest_sources(values) -> list[Suggestion]:
    """Inputs and scenes: anything that can have filters or be captured."""
    with editor_client() as client:
        inputs = client.call_or_raise("GetInputList")["inputs"]
        scenes = scene_names(client)
    return [Suggestion(name, "scene") for name in scenes] + [
        Suggestion(item["inputName"], item["inputKind"]) for item in inputs
    ]


def suggest_scene_items(values) -> list[Suggestion]:
    """Sources of the `scene` field, or of the program scene when it is empty."""
    with editor_client() as client:
        scene = values.get("scene") or client.call_or_raise("GetCurrentProgramScene")["currentProgramSceneName"]
        items = client.call_or_raise("GetSceneItemList", sceneName=scene)["sceneItems"]
    return [
        Suggestion(item["sourceName"], "visible" if item.get("sceneItemEnabled") else "hidden")
        for item in reversed(items)
    ]


def suggest_filters(values) -> list[Suggestion]:
    source = values.get("source")
    if not source:
        raise RuntimeError("choose the source first")
    with editor_client() as client:
        filters = client.call_or_raise("GetSourceFilterList", sourceName=source)["filters"]
    return [Suggestion(item["filterName"], item.get("filterKind", "")) for item in filters]


def suggest_hotkeys(values) -> list[Suggestion]:
    with editor_client() as client:
        return [Suggestion(name) for name in client.call_or_raise("GetHotkeyList")["hotkeys"]]
