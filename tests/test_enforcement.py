import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from core import Tolerances
from main import Monitor, Server
from test_core import S1, LINE


class NoticeTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.server = Server('server_1', 'example', 1, 'secret')
        self.state = Tolerances()
        self.entry = self.state.observe(S1, 5, False, time.monotonic() - 301)
        self.channel = SimpleNamespace(guild=SimpleNamespace(id=12), send=AsyncMock())
        self.member = SimpleNamespace(id=5, mention='<@5>')
        self.bot = SimpleNamespace(
            cfg=SimpleNamespace(timeout=1, grace=300, notice=8, guild=12),
            generation=0, registry=AsyncMock(return_value={S1: {5}}),
            guild_ready=lambda: object(), voice=lambda guild, member: (False, self.member),
            get_channel=lambda channel: self.channel)
        self.online = 'Online 1\n' + LINE.format(S1)

    async def test_notice_without_kick(self):
        with patch('main.rcon', AsyncMock(return_value=self.online)) as rcon:
            await Monitor.enforce(self.bot, self.server, self.state, S1, self.entry)
        rcon.assert_awaited_once_with(self.server, 'players', 1)
        self.channel.send.assert_awaited_once()
        self.assertIn('<@5>', self.channel.send.await_args.args[0])
        self.assertTrue(self.entry.handled)

    async def test_ambiguous_identity_or_back_in_call_prevents_notice(self):
        with patch('main.rcon', AsyncMock(return_value=self.online)):
            self.bot.registry.return_value = {S1: {5, 6}}
            await Monitor.enforce(self.bot, self.server, self.state, S1, self.entry)
            self.bot.registry.return_value = {S1: {5}}
            self.bot.voice = lambda guild, member: (True, self.member)
            await Monitor.enforce(self.bot, self.server, self.state, S1, self.entry)
        self.channel.send.assert_not_awaited()
        self.assertFalse(self.entry.handled)


if __name__ == '__main__':
    unittest.main()
