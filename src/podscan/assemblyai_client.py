from dataclasses import dataclass
from enum import StrEnum

import assemblyai as aai


class RemoteState(StrEnum):
    processing = "processing"
    complete = "complete"
    failed = "failed"


@dataclass(frozen=True)
class RemoteTranscript:
    state: RemoteState
    transcript: str | None = None
    summary: str | None = None
    error: str | None = None


class AssemblyAIClient:
    def __init__(self, api_key: str):
        aai.settings.api_key = api_key
        aai.settings.base_url = "https://api.assemblyai.com"

    def submit(self, audio_url: str) -> str:
        config = aai.TranscriptionConfig(
            speech_models=["universal-3-pro", "universal-2"],
            language_detection=True,
            speaker_labels=True,
            summarization=True,
            summary_model=aai.SummarizationModel.informative,
            summary_type=aai.SummarizationType.bullets,
        )
        return aai.Transcriber().submit(audio_url, config=config).id

    def get(self, remote_id: str) -> RemoteTranscript:
        transcript = aai.Transcript.get_by_id(remote_id)
        status = getattr(transcript.status, "value", transcript.status)
        if status == "error":
            return RemoteTranscript(
                RemoteState.failed,
                error="AssemblyAI transcription failed",
            )
        if status != "completed":
            return RemoteTranscript(RemoteState.processing)
        return RemoteTranscript(
            RemoteState.complete,
            transcript=transcript.text or "",
            summary=transcript.summary or "",
        )

