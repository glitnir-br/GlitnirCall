import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from core import Tolerances
from main import Monitor, Server
from test_core import S1, LINE


class EnforcementTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.server = Server('server_1', 'example', 1, 'secret')
        self.state = Tolerances()
        self.entry = self.state.observe(S1, 5, False, time.monotonic() - 301)
        self.channel = SimpleNamespace(guild=SimpleNamespace(id=12), send=AsyncMock())
        self.member = SimpleNamespace(id=5, mention='<@5>')
        self.bot = SimpleNamespace(
            cfg=SimpleNamespace(timeout=1, grace=300, simulation=False, notice=8, guild=12),
            generation=0, registry=AsyncMock(return_value={S1: {5}}),
            guild_ready=lambda: object(), voice=lambda guild, member: (False, self.member),
            get_channel=lambda channel: self.channel, report=AsyncMock())
        self.online = 'Online 1\n' + LINE.format(S1)

    async def run_kick(self, results):
        with patch('main.rcon', AsyncMock(side_effect=results)) as mock:
            await Monitor.enforce(self.bot, self.server, self.state, S1, self.entry)
        return mock

    async def test_confirmed_and_notification_failure_does_not_retry(self):
        import discord
        self.channel.send.side_effect = discord.HTTPException(SimpleNamespace(status=500, reason='error'), 'error')
        mock = await self.run_kick([self.online, f'Kicked {S1}', 'Online 0'])
        self.assertEqual(mock.await_count, 3)
        self.assertTrue(self.entry.handled)

    async def test_confirmed_sends_notice(self):
        await self.run_kick([self.online, f'Kicked {S1}', 'Online 0'])
        self.channel.send.assert_awaited_once()
        self.assertIn('<@5>', self.channel.send.await_args.args[0])

    async def test_failed_and_unknown(self):
        await self.run_kick([self.online, f'Kicked {S1}', self.online])
        self.channel.send.assert_not_awaited()
        self.assertEqual(self.bot.report.await_args.args[0][0], 'kick_failed')
        self.entry.handled = False
        await self.run_kick([self.online, TimeoutError()])
        self.assertEqual(self.bot.report.await_args.args[0][0], 'kick_unknown')

    async def test_ambiguous_identity_or_back_in_call_prevents_kick(self):
        self.bot.registry.return_value = {S1: {5, 6}}
        mock = await self.run_kick([self.online])
        self.assertEqual(mock.await_count, 1)
        self.bot.registry.return_value = {S1: {5}}
        self.bot.voice = lambda guild, member: (True, self.member)
        mock = await self.run_kick([self.online])
        self.assertEqual(mock.await_count, 1)

    async def test_simulation(self):
        self.bot.cfg.simulation = True
        mock = await self.run_kick([self.online])
        self.assertEqual(mock.await_count, 1)
        self.assertTrue(self.entry.handled)


if __name__ == '__main__':
    unittest.main()
