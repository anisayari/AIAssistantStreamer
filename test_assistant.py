import os
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, call, patch

import main
from twitch_chat import ChatListener, TwitchChat


class AssistantTest(unittest.TestCase):
    def test_fragmented_chat_with_ping(self):
        sock = Mock()
        line = ":jo!j@j PRIVMSG #test :!yomanu déjà : bonjour\r\n".encode()
        split = line.index(b"\xc3") + 1
        sock.recv.side_effect = [
            BlockingIOError(),
            line[:split],
            line[split:] + b"PING :server\r\n",
        ]
        chat = TwitchChat(sock, "test")
        self.assertEqual(chat.poll(), "")
        self.assertEqual(chat.poll(), "")
        self.assertEqual(chat.poll(), "L'utilisateur jo te dit déjà : bonjour")
        sock.sendall.assert_called_once_with(b"PONG :server\r\n")

    def test_unrelated_commands_and_eof(self):
        sock = Mock()
        sock.recv.side_effect = [
            b":WizeBot!a PRIVMSG #test :!yomanu test\r\n:jo!a PRIVMSG #test :!yomanu2 text\r\n",
            b"",
        ]
        chat = TwitchChat(sock, "test")
        self.assertEqual(chat.poll(), "")
        with self.assertRaises(ConnectionError):
            chat.poll()

    @patch.dict(os.environ, {}, clear=True)
    def test_optional_chat_and_intro(self):
        self.assertIsNone(main.init_twitch())
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(main.get_random_mp3_file(folder))

    def test_history_keeps_system_and_five_latest_turns(self):
        client = Mock()
        client.ChatCompletion.create.return_value = {
            "choices": [{"message": {"content": "ok"}}]
        }
        with patch.dict("sys.modules", openai=client):
            history = []
            for n in range(10):
                _, history = main.generate_script_gpt(str(n), history)
        self.assertEqual(history[0]["role"], "system")
        self.assertEqual(
            [m["content"] for m in history[1::2]], ["5", "6", "7", "8", "9"]
        )

    def test_exact_recording_and_cleanup(self):
        lib = Mock()
        audio = lib.PyAudio.return_value
        audio.get_sample_size.return_value = 2
        stream = audio.open.return_value
        stream.read.side_effect = lambda count: bytes(2 * count)
        with (
            patch.dict("sys.modules", pyaudio=lib),
            tempfile.TemporaryDirectory() as folder,
        ):
            target = Path(folder) / "mic.wav"
            main.record_audio(target, 1)
            with wave.open(str(target)) as wav:
                self.assertEqual(wav.getnframes(), 16000)
        stream.close.assert_called_once()
        audio.terminate.assert_called_once()

    @patch("main.transcribe_audio", side_effect=OSError)
    @patch("main.record_audio")
    def test_failed_transcription_leaves_no_recording(self, recording, _):
        recording.side_effect = lambda path: path.write_bytes(b"synthetic")
        with self.assertRaises(OSError):
            main.main([], kind="vocal")
        self.assertFalse(recording.call_args.args[0].exists())

    @patch("twitch_chat.ssl.create_default_context")
    @patch("twitch_chat.socket.create_connection")
    def test_authentication_occurs_only_over_tls(self, connect, context):
        secure = context.return_value.wrap_socket.return_value
        TwitchChat.connect("fake", "test", "#test")
        connect.assert_called_once_with(("irc.chat.twitch.tv", 6697), timeout=10)
        connect.return_value.sendall.assert_not_called()
        secure.sendall.assert_called_once_with(b"PASS oauth:fake\r\nNICK test\r\nJOIN #test\r\n")
        with self.assertRaises(ValueError):
            TwitchChat.connect("invalid\nvalue", "test", "test")
        self.assertEqual(connect.call_count, 1)

    @patch("builtins.print")
    @patch("main.record_audio")
    @patch("main.transcribe_audio")
    @patch("main.generate_script_gpt")
    @patch("main.get_generate_audio")
    def test_silence_never_triggers_generation_or_speech(
        self, speech, generate, transcribe, record, _output
    ):
        history = [{"role": "system", "content": "previous"}]
        for empty in (None, " ", "\r\n"):
            transcribe.return_value = empty
            self.assertIs(main.main(history, kind="vocal"), history)
            self.assertFalse(record.call_args.args[0].exists())
        self.assertEqual(main.main([], kind="chat", text_chat=" "), [])
        generate.assert_not_called()
        speech.assert_not_called()

    @patch("main.get_generate_audio")
    def test_empty_model_reply_is_not_spoken(self, speech):
        client = Mock()
        with patch.dict("sys.modules", openai=client):
            for content in (None, "  ", []):
                client.ChatCompletion.create.return_value = {
                    "choices": [{"message": {"content": content}}]
                }
                with self.assertRaises(ValueError):
                    main.main([], kind="chat", text_chat="bonjour")
        speech.assert_not_called()

    @patch("builtins.print")
    def test_reconnect_backoff_and_authentication_failure(self, output):
        first, second = Mock(), Mock()
        first.recv.return_value = b":tmi.twitch.tv RECONNECT\r\n"
        second.recv.return_value = b":tmi.twitch.tv NOTICE * :Login authentication failed\r\n"
        connect = Mock(side_effect=[
            TimeoutError("private"), TwitchChat(first, "test"), TwitchChat(second, "test")
        ])
        listener = ChatListener(connect)
        with patch.object(listener._stopped, "wait") as wait:
            listener._run()
        self.assertEqual(wait.call_args_list, [call(2), call(4)])
        self.assertEqual(connect.call_count, 3)
        first.close.assert_called_once()
        second.close.assert_called_once()
        self.assertNotIn("private", str(output.call_args_list))

    def test_only_new_commands_are_consumed_once(self):
        chat = Mock()
        for since, expected in ((8, "new"), (10, "")):
            chat.poll.side_effect = ["old", "new", PermissionError()]
            listener = ChatListener(lambda: chat)
            with (
                patch("twitch_chat.time") as clock,
                patch.object(listener._stopped, "wait"),
                patch("builtins.print"),
            ):
                clock.monotonic.side_effect = [1, 2, 3, 9, 9]
                listener._run()
            self.assertEqual(listener.poll(since), expected)
            self.assertEqual(listener.poll(0), "")

    def test_keepalive_during_speech_does_not_queue_another_paid_turn(self):
        pong = threading.Event()
        sock = Mock()
        chunks = iter([
            b":jo!a PRIVMSG #test :!yomanu too early\r\n",
            b"PING :server\r\n",
        ])

        def receive(_size):
            chunk = next(chunks, None)
            if chunk is None:
                raise BlockingIOError()
            return chunk

        sock.recv.side_effect = receive
        sock.sendall.side_effect = lambda _: pong.set()
        listener = ChatListener(lambda: TwitchChat(sock, "test"))
        listener.start()
        try:
            # The main thread does not poll while speech is playing.
            self.assertTrue(pong.wait(timeout=2))
            self.assertEqual(listener.poll(main.time.monotonic()), "")
            self.assertEqual(listener.poll(0), "")
        finally:
            listener.close()
        sock.sendall.assert_called_once_with(b"PONG :server\r\n")
        sock.close.assert_called_once()

    def test_slow_chat_connection_does_not_hold_the_microphone_loop(self):
        pending = threading.Event()
        release = threading.Event()
        chat = Mock()

        def delayed_connection():
            pending.set()
            release.wait(timeout=3)
            return chat

        listener = ChatListener(delayed_connection)
        listener.start()
        try:
            self.assertTrue(pending.wait(timeout=2))
            self.assertEqual(listener.poll(0), "")
            self.assertFalse(release.is_set())
        finally:
            release.set()
            listener.close()
        chat.close.assert_called_once()


class ListenerTest(unittest.TestCase):
    def setUp(self):
        self.env = {name: "synthetic" for name in main.REQUIRED_SETTINGS}
        self.porcupine = Mock()
        self.recorder = Mock()
        self.openai = Mock()
        self.modules = {
            "openai": self.openai,
            "dotenv": Mock(),
            "pvporcupine": self.porcupine,
            "pvrecorder": Mock(PvRecorder=Mock(return_value=self.recorder)),
            "elevenlabs": Mock(),
        }

    def test_missing_voice_prevents_a_paid_turn(self):
        self.env["ELEVENLAB_VOICE_ID"] = " "
        with (
            patch.dict(os.environ, self.env, clear=True),
            patch.dict("sys.modules", self.modules),
            self.assertRaisesRegex(SystemExit, "ELEVENLAB_VOICE_ID") as problem,
        ):
            main.listen()
        self.assertNotIn("synthetic", str(problem.exception))
        self.porcupine.create.assert_not_called()
        self.openai.ChatCompletion.create.assert_not_called()

    def test_mic_resumes_after_errors_and_chat_history_is_separate(self):
        detector = self.porcupine.create.return_value
        detector.process.side_effect = [0, 0, -1, 0, KeyboardInterrupt]
        history = [{"role": "system", "content": "voice"}]
        with (
            patch.dict(os.environ, self.env, clear=True),
            patch.dict("sys.modules", self.modules),
            patch("main.ChatListener") as listener,
            patch("main.time") as clock,
            patch("main.get_random_mp3_file", side_effect=OSError("private")),
            patch("main.main") as answer,
            patch("builtins.print") as output,
        ):
            chat = listener.return_value
            chat.poll.side_effect = ["", "", "question", ""]
            clock.monotonic.side_effect = [1, 2, 3, 4, 5]
            answer.side_effect = [history, TimeoutError("private"), [], []]
            with self.assertRaises(KeyboardInterrupt):
                main.listen()
        self.assertEqual(answer.call_args_list, [
            call([], kind="vocal"),
            call(history, kind="vocal"),
            call([], kind="chat", text_chat="question"),
            call(history, kind="vocal"),
        ])
        self.assertEqual(chat.poll.call_args_list, [
            call(since=0), call(since=1), call(since=2), call(since=13)
        ])
        self.assertNotIn("private", str(output.call_args_list))
        chat.start.assert_called_once()
        chat.close.assert_called_once()
        self.assertEqual(self.recorder.start.call_count, 5)
        self.assertEqual(self.recorder.stop.call_count, 5)
        self.recorder.delete.assert_called_once()
        detector.delete.assert_called_once()
