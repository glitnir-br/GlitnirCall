import unittest

from core import InvalidData, Tolerances, admin_status, parse_players, parse_registry

S1 = '76561199146608294'
S2 = '76561198174946413'
LINE = 'EzeSkr Steam ID:{} Position: (-2485 39.24 -1256.61) Zone: (-39 -20) Player ID:3184018082 HP:210.59/210.59 Public position: False Platform name: EzeSk'


class ParsersTest(unittest.TestCase):
    def test_real_response_and_line_endings(self):
        for sep in ('\n', '\r\n'):
            self.assertEqual(parse_players(sep.join(['Online 2', LINE.format(S1), LINE.format(S2)])), {S1: 'EzeSkr', S2: 'EzeSkr'})
        self.assertEqual(parse_players('Online 0\n'), {})

    def test_negative_player_id(self):
        negative = LINE.format(S1).replace('Player ID:3184018082', 'Player ID:-905150814')
        self.assertEqual(parse_players('Online 2\n' + negative + '\n' + LINE.format(S2)), {S1: 'EzeSkr', S2: 'EzeSkr'})

    def test_invalid_and_truncated(self):
        for text in ('', 'garbage', 'Online 2\n' + LINE.format(S1), 'Online 1\n' + LINE.format(S1)[:-15], 'Online 2\n' + LINE.format(S1) + '\n' + LINE.format(S1), 'Online 0\nerror'):
            with self.subTest(text=text), self.assertRaises(InvalidData):
                parse_players(text)

    def test_registry_identity(self):
        data = {'guild_id': '12', 'servidor': 'server_1', 'players': [
            {'steam_id': S1, 'discord_id': '3', 'servidor': 'server_1'},
            {'steam_id': S1, 'discord_id': '4', 'servidor': 'server_1'}]}
        self.assertEqual(parse_registry(data, 12, 'server_1')[S1], {3, 4})
        with self.assertRaises(InvalidData):
            parse_registry(data, 13, 'server_1')
        with self.assertRaises(InvalidData):
            parse_registry(data, 12, 'server_2')

    def test_admin_unknown_when_absent(self):
        self.assertEqual(admin_status(S1 + '\n', S1), 'sim')
        self.assertEqual(admin_status('', S1), 'desconhecido')
        self.assertEqual(admin_status('error ' + S1, S1), 'desconhecido')


class ToleranceTest(unittest.TestCase):
    def test_call_entry_exit_and_reconnect(self):
        timers = Tolerances()
        entry = timers.observe(S1, 5, False, 100)
        self.assertEqual(entry.since, 100)
        self.assertIs(timers.observe(S1, 5, False, 399), entry)
        self.assertIsNone(timers.observe(S1, 5, True, 400))
        self.assertEqual(timers.observe(S1, 5, False, 450).since, 450)
        timers.reset()
        self.assertEqual(timers.observe(S1, 5, False, 800).since, 800)
        timers.retain(set())
        self.assertFalse(timers.entries)

    def test_identity_change_restarts(self):
        timers = Tolerances()
        timers.observe(S1, 5, False, 0)
        self.assertEqual(timers.observe(S1, 6, False, 20).since, 20)


if __name__ == '__main__':
    unittest.main()
