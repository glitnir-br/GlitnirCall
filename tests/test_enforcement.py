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

    async def test_whisper_uses_steam_and_game_name(self):
        with patch('main.rcon', AsyncMock(return_value='ok')) as rcon:
            await Monitor.whisper(self.bot, self.server, S1, 'Nome no Jogo')
        command = rcon.await_args.args[1]
        self.assertTrue(command.startswith(f'whisper {S1} Olá, Nome no Jogo!'))
        self.assertIn('Contamos com você!', command)

    async def test_whisper_failure_and_unsafe_name(self):
        with patch('main.rcon', AsyncMock(side_effect=TimeoutError())) as rcon:
            await Monitor.whisper(self.bot, self.server, S1, 'EzeSkr')
            await Monitor.whisper(self.bot, self.server, S1, 'Nome "inválido"')
        self.assertEqual(rcon.await_count, 1)

    async def test_cycle_sends_each_time_outside_call(self):
        state = Tolerances()
        bot = SimpleNamespace(
            cfg=SimpleNamespace(timeout=1, admin_bypass=False), generation=0,
            guild_ready=lambda: object(), registry=AsyncMock(return_value={S1: {5}}),
            voice=lambda guild, member: (False, self.member),
            whisper=AsyncMock(), send_private_notice=AsyncMock(), broadcast=AsyncMock(), report=AsyncMock(), update_status=AsyncMock())
        with patch('main.rcon', AsyncMock(side_effect=[self.online, '', self.online, '', self.online, ''])):
            await Monitor.cycle(bot, self.server, state)
            await Monitor.cycle(bot, self.server, state)
            self.assertEqual(bot.whisper.await_count, 2)
            bot.voice = lambda guild, member: (True, self.member)
            await Monitor.cycle(bot, self.server, state)
        self.assertEqual(bot.whisper.await_count, 2)
        self.assertEqual(bot.send_private_notice.await_count, 2)
        bot.broadcast.assert_not_awaited()
        self.assertEqual(bot.whisper.await_args.args, (self.server, S1, 'EzeSkr'))
        self.assertNotIn(S1, state.entries)

    async def test_admin_bypass_only_when_confirmed_and_enabled(self):
        for enabled, admin_response, expected in [(True, S1 + '\n', 0), (False, S1 + '\n', 1), (True, '', 1), (True, 'erro', 1)]:
            with self.subTest(enabled=enabled, response=admin_response):
                bot = SimpleNamespace(
                    cfg=SimpleNamespace(timeout=1, admin_bypass=enabled), generation=0,
                    guild_ready=lambda: object(), registry=AsyncMock(return_value={S1: {5}}),
                    voice=lambda guild, member: (False, self.member), whisper=AsyncMock(),
                    send_private_notice=AsyncMock(), report=AsyncMock(), update_status=AsyncMock())
                with patch('main.rcon', AsyncMock(side_effect=[self.online, admin_response])):
                    await Monitor.cycle(bot, self.server, Tolerances())
                self.assertEqual(bot.whisper.await_count, expected)
                self.assertEqual(bot.send_private_notice.await_count, expected)

    async def test_broadcast_does_not_query_players_or_discord(self):
        bot = SimpleNamespace(cfg=SimpleNamespace(timeout=1))
        with patch('main.rcon', AsyncMock(return_value='ok')) as rcon:
            await Monitor.broadcast(bot, self.server)
        self.assertEqual(rcon.await_count, 1)
        self.assertEqual(rcon.await_args.args[1], 'consoleCommand broadcast center Jogando no servidor? Entre em uma call no Discord e participe com a comunidade!')

    async def test_broadcast_loop_uses_own_interval(self):
        import asyncio
        bot = SimpleNamespace(cfg=SimpleNamespace(broadcast_interval=1800), broadcast=AsyncMock())
        with patch('main.asyncio.sleep', AsyncMock(side_effect=[None, asyncio.CancelledError()])) as sleep:
            with self.assertRaises(asyncio.CancelledError):
                await Monitor.loop_broadcast(bot, self.server)
        self.assertEqual(bot.broadcast.await_count, 2)
        self.assertEqual(sleep.await_args_list[0].args, (1800,))

    async def test_private_notice_uses_game_name(self):
        member = SimpleNamespace(id=5, send=AsyncMock())
        await Monitor.send_private_notice(self.bot, member, 'Nome no Jogo', self.server)
        self.assertIn('**Nome no Jogo**', member.send.await_args.kwargs['embed'].description)
        self.assertIn('Este bot não responde mensagens', member.send.await_args.kwargs['embed'].footer.text)
        self.assertIn('Mensagem enviada', self.channel.send.await_args.kwargs['embed'].title)
        self.assertFalse(self.channel.send.await_args.kwargs['allowed_mentions'].users)

    async def test_private_notice_failure_is_logged_and_does_not_raise(self):
        import discord
        response = SimpleNamespace(status=403, reason='Forbidden')
        member = SimpleNamespace(id=5, send=AsyncMock(side_effect=discord.Forbidden(response, {'code': 50278, 'message': 'Forbidden'})))
        await Monitor.send_private_notice(self.bot, member, 'Nome no Jogo', self.server)
        member.send.assert_awaited_once()
        self.assertIn('recusada', self.channel.send.await_args.kwargs['embed'].title)
        self.assertIn('50278', self.channel.send.await_args.kwargs['embed'].description)
        self.assertIn('podem estar desativadas', self.channel.send.await_args.kwargs['embed'].description)

    async def test_blocked_message_is_described_as_possible(self):
        import discord
        response = SimpleNamespace(status=403, reason='Forbidden')
        member = SimpleNamespace(id=5, send=AsyncMock(side_effect=discord.Forbidden(response, {'code': 50007, 'message': 'Forbidden'})))
        await Monitor.send_private_notice(self.bot, member, 'Nome no Jogo', self.server)
        description = self.channel.send.await_args.kwargs['embed'].description
        self.assertIn('pode ter bloqueado', description)
        self.assertIn('50007', description)

    async def test_private_notice_network_failure_is_unknown(self):
        member = SimpleNamespace(id=5, send=AsyncMock(side_effect=TimeoutError()))
        await Monitor.send_private_notice(self.bot, member, 'Nome no Jogo', self.server)
        self.assertIn('desconhecido', self.channel.send.await_args.kwargs['embed'].title)


if __name__ == '__main__':
    unittest.main()
