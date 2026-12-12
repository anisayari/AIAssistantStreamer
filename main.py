# Copyright Anis AYARI (Defend Intelligence)
# N'oubliez pas de citer le projet d'origine ! Merci !

import os
import random
import tempfile
import time
import wave
from contextlib import ExitStack
from pathlib import Path

from twitch_chat import ChatListener, TwitchChat

ROOT = Path(__file__).resolve().parent
REQUIRED_SETTINGS = (
    "OPENAI_API_KEY",
    "ELEVENLAB_API_KEY",
    "ELEVENLAB_VOICE_ID",
    "ACCES_KEY_PORCUPINE",
    "KEYWORD_PATH_PORCUPINE",
    "MODEL_PATH_PROCUPINE",
)
SYSTEM_PROMPT = """Tu es l'assistant IA de Defend Intelligence, un streamer et youtubeur sur Twitch.
Réponds de manière drôle, atypique et courte. Quand un utilisateur s'adresse à toi,
cite d'abord son pseudo et reformule sa demande."""


def init_twitch():
    token, channel = os.getenv("TOKEN_TWITCH"), os.getenv("USERNAME_TWITCH")
    if not token or not channel:
        return None
    nickname = os.getenv("TWITCH_NICKNAME") or channel.lstrip("#")
    return TwitchChat.connect(token, nickname, channel)


def record_audio(filename, duration=5):
    import pyaudio

    rate, chunk = 16000, 1024
    audio = pyaudio.PyAudio()
    try:
        sample_width = audio.get_sample_size(pyaudio.paInt16)
        recording = audio.open(
            format=pyaudio.paInt16,
            channels=1,
            rate=rate,
            input=True,
            frames_per_buffer=chunk,
        )
        try:
            with wave.open(str(filename), "wb") as target:
                target.setnchannels(1)
                target.setsampwidth(sample_width)
                target.setframerate(rate)
                remaining = int(duration * rate)
                while remaining > 0:
                    count = min(chunk, remaining)
                    target.writeframesraw(recording.read(count))
                    remaining -= count
        finally:
            recording.close()
    finally:
        audio.terminate()


def transcribe_audio(filename):
    import openai

    with open(filename, "rb") as audio_file:
        return openai.Audio.transcribe("whisper-1", audio_file, request_timeout=30)[
            "text"
        ]


def get_generate_audio(text, name_audio=None):
    from elevenlabs import generate, stream

    stream(
        generate(
            text=text,
            voice=os.environ["ELEVENLAB_VOICE_ID"],
            model="eleven_multilingual_v1",
            stream=True,
        )
    )


def generate_script_gpt(text, messages_prev):
    import openai

    system = {"role": "system", "content": SYSTEM_PROMPT}
    history = [system, *messages_prev[1:][-10:], {"role": "user", "content": text}]
    response = openai.ChatCompletion.create(
        model=os.getenv("OPENAI_MODEL") or "gpt-3.5-turbo",
        max_tokens=150,
        temperature=1,
        messages=history,
        request_timeout=30,
    )
    reply = response["choices"][0]["message"]["content"]
    if not isinstance(reply, str) or not reply.strip():
        raise ValueError("Empty model response")
    reply = reply.strip()
    history.append({"role": "assistant", "content": reply})
    return reply, [system, *history[-10:]] if len(history) > 11 else history


def main(messages_prev, kind, **kwargs):
    if kind == "vocal":
        with tempfile.TemporaryDirectory() as folder:
            filename = Path(folder) / "recording.wav"
            record_audio(filename)
            transcription = transcribe_audio(filename)
    elif kind == "chat":
        transcription = kwargs["text_chat"]
        messages_prev = []
    else:
        raise ValueError("Unknown input mode")
    if not isinstance(transcription, str) or not transcription.strip():
        print("Aucun texte à traiter. Écoute reprise.")
        return messages_prev
    reply, history = generate_script_gpt(transcription.strip(), messages_prev)
    get_generate_audio(reply)
    return history


def get_random_mp3_file(folder_path):
    folder = Path(folder_path)
    if not folder.is_dir():
        return None
    choices = [
        f for f in folder.iterdir() if f.is_file() and f.suffix.lower() == ".mp3"
    ]
    return random.choice(choices) if choices else None


def play_intro():
    try:
        introduction = get_random_mp3_file(ROOT / "voix_intro")
        if introduction:
            from pydub import AudioSegment
            from pydub.playback import play

            play(AudioSegment.from_file(str(introduction)))
    except Exception as error:
        print(f"Introduction ignorée ({type(error).__name__}).")


def listen():
    import openai
    import pvporcupine
    from dotenv import load_dotenv
    from elevenlabs import set_api_key
    from pvrecorder import PvRecorder

    load_dotenv(ROOT / ".env")
    missing = [key for key in REQUIRED_SETTINGS if not os.getenv(key, "").strip()]
    if missing:
        raise SystemExit("Variables manquantes dans .env — " + ", ".join(missing))
    openai.api_key = os.environ["OPENAI_API_KEY"]
    openai.organization = os.getenv("OPENAI_ORG") or None
    set_api_key(os.environ["ELEVENLAB_API_KEY"])
    history = []
    next_chat = 0

    with ExitStack() as cleanup:
        detector = pvporcupine.create(
            access_key=os.environ["ACCES_KEY_PORCUPINE"],
            keyword_paths=[os.environ["KEYWORD_PATH_PORCUPINE"]],
            model_path=os.environ["MODEL_PATH_PROCUPINE"],
        )
        cleanup.callback(detector.delete)
        recorder = PvRecorder(frame_length=detector.frame_length)
        cleanup.callback(recorder.delete)
        chat = ChatListener(init_twitch)
        chat.start()
        cleanup.callback(chat.close)

        recorder.start()
        cleanup.callback(recorder.stop)
        print("Écoute en cours. Ctrl+C pour quitter.")
        while True:
            detected = detector.process(recorder.read()) == 0
            message = chat.poll(since=next_chat)
            if not detected and not message:
                continue

            # Release the microphone for PyAudio, and avoid triggering on our own voice.
            recorder.stop()
            try:
                if detected:
                    play_intro()
                    history = main(history, kind="vocal")
                else:
                    next_chat = time.monotonic() + 10
                    main([], kind="chat", text_chat=message)
            except Exception as error:
                print(f"Réponse interrompue ({type(error).__name__}).")
            finally:
                recorder.start()
                # Do not bill commands received while another answer was in progress.
                next_chat = max(next_chat, time.monotonic())


if __name__ == "__main__":
    try:
        listen()
    except KeyboardInterrupt:
        print("Programme terminé.")
