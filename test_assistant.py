import os
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

import main
from twitch_chat import TwitchChat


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
