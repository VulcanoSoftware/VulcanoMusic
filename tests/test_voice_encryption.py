"""Can people in an encrypted voice channel hear the bot?

Runs discord.py's own code against a small imitation of Discord's voice server and one
listener. Discord drops audio it cannot decrypt without any error, so only a test that
decrypts the audio notices when discord.py and davey do not work together.
"""
import asyncio
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock

import davey
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from discord.gateway import DiscordVoiceWebSocket as VoiceSocket
from discord.voice_client import VoiceClient
from discord.voice_state import VoiceConnectionState

CHANNEL, BOT, LISTENER = 1000, 111, 222
TRANSITION = 1


def vector(data: bytes) -> bytes:
    """Bytes with the variable-length prefix of MLS (RFC 9420)."""
    return (bytes([len(data)]) if len(data) < 64 else struct.pack('>H', 0x4000 | len(data))) + data


class VoiceServer:
    """The part of Discord that tells the group who joins."""

    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        public = self.key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        self.external_sender = vector(public) + struct.pack('>H', 1) + vector(b'voice-server')

    def add(self, key_package: bytes) -> bytes:
        """A signed proposal to add someone to the group."""
        proposal = struct.pack('>H', 1) + key_package
        sender = struct.pack('>BI', 2, 0)
        content = (struct.pack('>HH', 1, 1) + vector(struct.pack('>Q', CHANNEL)) + struct.pack('>Q', 0)
                   + sender + vector(b'') + b'\x02' + proposal)
        signature = self.key.sign(vector(b'MLS 1.0 FramedContentTBS') + vector(content), ec.ECDSA(hashes.SHA256()))
        return vector(content + vector(signature))


def activate(session):
    """What a Discord client does with new keys; davey 0.2 made this a separate step."""
    if hasattr(session, 'prepare_transition'):
        session.prepare_transition(TRANSITION, 1)
        session.execute_transition(TRANSITION)


def test_listeners_can_decrypt_the_bot():
    async def go():
        server, listener = VoiceServer(), davey.DaveSession(1, LISTENER, CHANNEL)
        key_package = listener.get_serialized_key_package()
        listener.set_external_sender(server.external_sender)

        # Real connection state and socket code, without the network.
        state = object.__new__(VoiceConnectionState)
        state.dave_session, state.dave_protocol_version = None, 1
        state.dave_pending_transitions, state.dave_downgraded = {}, False
        socket = object.__new__(VoiceSocket)
        socket._connection, socket._hook = state, AsyncMock()
        socket.send_binary, socket.send_as_json = AsyncMock(), AsyncMock()
        state.voice_client = SimpleNamespace(ws=socket, user=SimpleNamespace(id=BOT), channel=SimpleNamespace(id=CHANNEL))

        async def receive(op, data):
            await socket.received_binary_message(struct.pack('>HB', 1, op) + data)

        await state.reinit_dave_session()
        await receive(VoiceSocket.MLS_EXTERNAL_SENDER, server.external_sender)
      
        results = []
        session = state.dave_session

        class Recorder:
            def __getattr__(self, name):
                return getattr(session, name)

            def process_proposals(self, *args):
                results.append(session.process_proposals(*args))
                return results[-1]
        state.dave_session = Recorder()
        await receive(VoiceSocket.MLS_PROPOSALS, b'\x00' + server.add(key_package))
        state.dave_session = session
        commit, welcome = results[0].commit, results[0].welcome

        listener.process_welcome(welcome)
        activate(listener)
        await receive(VoiceSocket.MLS_ANNOUNCE_COMMIT_TRANSITION, struct.pack('>H', TRANSITION) + commit)
        await socket.received_message({'op': VoiceSocket.DAVE_EXECUTE_TRANSITION, 'd': {'transition_id': TRANSITION}})

        voice = object.__new__(VoiceClient)
        voice._connection = state
        voice.sequence, voice.timestamp = 0, 0
        state.mode, state.ssrc = 'test', 5
        voice._encrypt_test = lambda header, packet: packet  # only skips the separate transport encryption
        opus = b'\xfc' + bytes(range(1, 80))
        sent = voice._get_voice_packet(opus)
        assert sent != opus, 'the bot sends unencrypted audio, which Discord clients drop'
        assert listener.decrypt(BOT, davey.MediaType.audio, sent) == opus
    asyncio.run(go())
