from types import SimpleNamespace

import assemblyai as aai

from podscan.assemblyai_client import AssemblyAIClient, RemoteState


def test_submit_uses_url_transcription_and_summary(monkeypatch):
    captured = {}

    class FakeTranscriber:
        def submit(self, audio_url, config):
            captured["url"] = audio_url
            captured["summarization"] = config.summarization
            captured["models"] = config.speech_models
            return SimpleNamespace(id="remote-1")

    monkeypatch.setattr(aai, "Transcriber", FakeTranscriber)
    client = AssemblyAIClient("secret")

    assert client.submit("https://cdn.example.com/episode.mp3") == "remote-1"
    assert captured == {
        "url": "https://cdn.example.com/episode.mp3",
        "summarization": True,
        "models": ["universal-3-pro", "universal-2"],
    }


def test_get_maps_completed_transcript(monkeypatch):
    remote = SimpleNamespace(
        status="completed",
        text="Transcript",
        summary="- First point\n- Second point",
        error=None,
    )
    monkeypatch.setattr(aai.Transcript, "get_by_id", lambda remote_id: remote)

    result = AssemblyAIClient("secret").get("remote-1")

    assert result.state is RemoteState.complete
    assert result.transcript == "Transcript"
    assert result.summary == "- First point\n- Second point"


def test_get_hides_remote_error_details(monkeypatch):
    remote = SimpleNamespace(status="error", text=None, summary=None, error="secret details")
    monkeypatch.setattr(aai.Transcript, "get_by_id", lambda remote_id: remote)

    result = AssemblyAIClient("secret").get("remote-1")

    assert result.state is RemoteState.failed
    assert result.error == "AssemblyAI transcription failed"

