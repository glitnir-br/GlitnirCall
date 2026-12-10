import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from main import Monitor, Server


class StatusTest(unittest.IsolatedAsyncioTestCase):
    async def test_create_update_and_mark_unavailable(self):
        async def history(**kwargs):
            if False:
                yield None
        message = SimpleNamespace(content='', edit=AsyncMock())
        channel = SimpleNamespace(guild=SimpleNamespace(id=12), history=history,
                                  send=AsyncMock(return_value=message))
        bot = SimpleNamespace(cfg=SimpleNamespace(status_channel=7, guild=12),
                              get_channel=lambda _: channel, status_messages={}, status_last_success={},
                              user=SimpleNamespace(id=1))
        server = Server('server_1', 'example', 1, 'secret')
        member = SimpleNamespace(mention='<@5>', display_name='zuki')
        await Monitor.update_status(bot, server, ([('76561199146608294', member)], ['76561198174946413']))
        text = channel.send.await_args.kwargs['embed'].description
        self.assertIn('<@5>', text)
        self.assertIn('**zuki**\nSteamID: `76561199146608294`', text)
        self.assertIn('Situação desconhecida', text)
        footer = channel.send.await_args.kwargs['embed'].footer.text
        self.assertIn('Última consulta bem-sucedida:', footer)
        await Monitor.update_status(bot, server, None)
        self.assertIn('Consulta indisponível', message.edit.await_args.kwargs['embed'].description)
        self.assertEqual(footer, message.edit.await_args.kwargs['embed'].footer.text)
        channel.send.assert_awaited_once()


if __name__ == '__main__':
    unittest.main()
