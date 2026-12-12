"""Non-blocking Twitch IRC input for the microphone loop."""

import re
import socket
import ssl

COMMAND = re.compile(r"^(?:@\S+ )?:(\w+)!\S+ PRIVMSG #(\w+) :!yomanu\s+(.+)$", re.I)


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
