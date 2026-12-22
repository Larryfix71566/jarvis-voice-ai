"""Which sentences change the voice model, and which are ordinary requests."""
import pytest

from jarvis.bot import voice_model as vm
from jarvis.bot.route_status import model_name


@pytest.mark.parametrize("said,family,version", [
    ("Switch to Opus.", "opus", None),
    ("switch to opus five point five", "opus", ("5", "5")),
    ("Hey Mortimer, change your model to Sonnet 5.", "sonnet", ("5", None)),
    ("Can you switch your voice model to Opus 5.5?", "opus", ("5", "5")),
    ("use Fable 5.2 please", "fable", ("5", "2")),
])
def test_switch_requests(said, family, version):
    request = vm.parse_model_request(said)
    assert (request.kind, request.family) == ("switch", family)
    assert (request.major, request.minor) == (version or (None, None))


@pytest.mark.parametrize("said,kind", [
    ("What model are you using?", "current"), ("what's your current model", "current"),
    ("Which model are you running on right now?", "current"), ("What models can I use?", "list"),
])
def test_questions_about_the_model(said, kind):
    assert vm.parse_model_request(said).kind == kind


@pytest.mark.parametrize("said", [
    "Use Opus to plan the garage", "Tell me about Opus", "Switch to Haiku", "Switch to the other display",
    "Ask Sonnet and Opus to compare these", "What model is my car?", "Change the model in the config to Opus",
    "", None, "switch to opus " * 20,
])
def test_everything_else_is_left_for_mortimer(said):
    assert vm.parse_model_request(said) is None


def test_a_bare_family_picks_its_newest_registered_version():
    models = vm.voice_models()
    assert vm.choose_model(vm.ModelRequest("switch", "opus"), models).model == "claude-opus-5-5"
    assert vm.choose_model(vm.ModelRequest("switch", "opus", "5"), models).model == "claude-opus-5"
    assert vm.choose_model(vm.ModelRequest("switch", "opus", "9"), models) is None
    assert all(item.model.startswith("claude-") and "haiku" not in item.model for item in models)


@pytest.mark.parametrize("model,label", [
    ("claude-opus-5-5", "Opus 5.5"), ("claude-sonnet-5", "Sonnet 5"), ("gpt-6-astra", "gpt-6-astra")])
def test_label_under_the_orb(model, label):
    assert vm.model_label(model) == label == model_name({"detail": model})
    assert model_name({"detail": None}) is None
