"""Session-local timing only. No synthetic VAD events or changes to turn control."""
from time import perf_counter

from pipecat.frames.frames import LLMFullResponseStartFrame, TTSAudioRawFrame


class NativeVadTiming:
    """Correlate a natural endpoint with the accepted request and its TTS audio.

    Start after the VAD silence window, before verification and ASR. A
    standalone utterance (including an acknowledgement) has a separate TTS
    context. Never label reply latency as first audio in acknowledgement mode.
    """

    def __init__(self):
        self.reset()

    def reset(self):
        self.started = self.timestamp = self.owner = None
        self.responses = set()
        self.contexts = set()

    def arm(self, timestamp, started):
        self.reset()
        self.timestamp, self.started = timestamp, started

    def install(self, llm, tts, requests, current_request):
        async def response(_source, frame):
            if self.started is None or not isinstance(frame, LLMFullResponseStartFrame):
                return
            request = current_request()
            if (request is not None and request is requests.current
                    and request.input_user_id == "local" and request.input_timestamp == self.timestamp
                    and (self.owner is None or request is self.owner)):
                self.owner = request
                self.responses.add(frame.id)

        async def synthesis(source, frame):
            if isinstance(frame, LLMFullResponseStartFrame) and frame.id in self.responses:
                self.responses.remove(frame.id)
                # Pipecat 1.4 assigns this when processing the response start.
                # No match or missing ID means no sample, never a guessed one.
                context = getattr(source, "_turn_context_id", None)
                if context:
                    self.contexts.add(context)

        async def audio(_source, frame):
            if (isinstance(frame, TTSAudioRawFrame) and frame.audio
                    and frame.context_id in self.contexts and self.owner is requests.current):
                ms = int((perf_counter() - self.started) * 1000)
                self.reset()
                metric = "response_audio" if requests.local_ack is not None else "first_audio"
                print(f"TURN vad_stop->{metric} = {ms}ms", flush=True)

        llm.add_event_handler("on_before_push_frame", response)
        tts.add_event_handler("on_after_process_frame", synthesis)
        tts.add_event_handler("on_before_push_frame", audio)
