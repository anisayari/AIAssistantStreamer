"""Non-blocking Twitch IRC input for the microphone loop."""

import re
import socket
import ssl
import threading
import time

COMMAND = re.compile(r"^(?:@\S+ )?:(\w+)!\S+ PRIVMSG #(\w+) :!yomanu\s+(.+)$", re.I)
CONTROL = re.compile(r"^(?:@\S+ )?(?::\S+ )?(RECONNECT|NOTICE)(?: (.*))?$", re.I)


class TwitchChat:
    def __init__(self, sock, channel):
        self.socket = sock
        self.channel = channel.lower()
        self.buffer = b""

    @classmethod
    def connect(cls, token, nickname, channel):
        channel = channel.lstrip("#")
        if not all(
            re.fullmatch(r"[a-zA-Z0-9_]+", item) for item in (nickname, channel)
        ):
            raise ValueError("Invalid Twitch username or channel")
        if not token or any(char.isspace() for char in token):
            raise ValueError("Invalid Twitch token")
        if not token.startswith("oauth:"):
            token = "oauth:" + token
        host = "irc.chat.twitch.tv"
        context = ssl.create_default_context()
        raw = socket.create_connection((host, 6697), timeout=10)
        try:
            sock = context.wrap_socket(raw, server_hostname=host)
        except Exception:
            raw.close()
            raise
        try:
            sock.sendall(
                f"PASS {token}\r\nNICK {nickname}\r\nJOIN #{channel}\r\n".encode()
            )
            sock.setblocking(False)
            return cls(sock, channel)
        except Exception:
            sock.close()
            raise

    def poll(self):
        try:
            chunk = self.socket.recv(4096)
        except (ssl.SSLWantReadError, ssl.SSLWantWriteError, BlockingIOError):
            return ""
        if not chunk:
            raise ConnectionError("Twitch disconnected")

        *complete, self.buffer = (self.buffer + chunk).split(b"\n")
        if len(self.buffer) > 16384:
            raise ConnectionError("Twitch line too long")
        message = ""
        for raw in complete:
            line = raw.rstrip(b"\r").decode("utf-8", errors="replace")
            if line.startswith("PING "):
                self.socket.sendall(f"PONG {line[5:]}\r\n".encode())
                continue
            control = CONTROL.fullmatch(line)
            if control:
                command, payload = control.groups()
                if command.upper() == "RECONNECT":
                    raise ConnectionError("Twitch requested a reconnect")
                if (payload or "").lower().rstrip(".") in (
                    "* :login authentication failed",
                    "* :improperly formatted auth",
                    "* :login unsuccessful",
                    "* :invalid nick",
                ):
                    raise PermissionError("Twitch authentication rejected")
                continue
            match = COMMAND.fullmatch(line)
            if match:
                user, channel, text = match.groups()
                if (
                    channel.lower() == self.channel
                    and user.lower() != "wizebot"
                    and text.strip()
                ):
                    message = f"L'utilisateur {user} te dit {text.strip()}"
        return message

    def close(self):
        self.socket.close()


class ChatListener:
    """Keep IRC alive while the main thread records, transcribes or speaks."""

    def __init__(self, connect):
        self._connect = connect
        self._stopped = threading.Event()
        self._lock = threading.Lock()
        self._latest = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()

    def close(self):
        self._stopped.set()
        # A DNS lookup or TLS handshake may still be pending at shutdown.
        self._thread.join(timeout=1)

    def poll(self, since):
        with self._lock:
            latest, self._latest = self._latest, None
        return latest[1] if latest and latest[0] >= since else ""

    def _run(self):
        delay = 2
        while not self._stopped.is_set():
            try:
                chat = self._connect()
                if chat is None:
                    return
                try:
                    connected_at = time.monotonic()
                    while not self._stopped.is_set():
                        message = chat.poll()
                        if message:
                            with self._lock:
                                self._latest = (time.monotonic(), message)
                        if time.monotonic() - connected_at >= 30:
                            delay = 2
                        self._stopped.wait(0.03)
                finally:
                    chat.close()
            except (PermissionError, ValueError, ssl.SSLCertVerificationError):
                print("Twitch indisponible. Vérifiez la configuration du chat.")
                return
            except OSError:
                if self._stopped.is_set():
                    return
                print(f"Twitch déconnecté. Nouvelle tentative dans {delay} s.")
                self._stopped.wait(delay)
                delay = min(delay * 2, 60)
