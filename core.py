"""Validação de dados e controle dos períodos fora da call."""
import re
from dataclasses import dataclass

STEAM = re.compile(r"7656119\d{10}\Z")
PLAYER = re.compile(r"^(?P<name>.+?) Steam ID:(?P<steam>7656119\d{10}) Position: \([^\r\n]+?\) Zone: \([^\r\n]+?\) Player ID:-?\d+ HP:[\d.]+/[\d.]+ Public position: (?:True|False) Platform name:.*$")


class InvalidData(ValueError):
    pass


def parse_players(response):
    lines = response.strip().splitlines()
    if not lines or not re.fullmatch(r"Online \d+", lines[0]):
        raise InvalidData("cabeçalho players inválido")
    count = int(lines[0][7:])
    if len(lines) != count + 1:
        raise InvalidData("contagem players inconsistente ou resposta truncada")
    players = {}
    for line in lines[1:]:
        match = PLAYER.fullmatch(line)
        if not match:
            raise InvalidData("linha players inválida ou truncada")
        steam, name = match.group('steam'), match.group('name')
        if steam in players:
            raise InvalidData("SteamIDs duplicadas")
        if not name.strip() or ' Steam ID:' in name or any(ord(c) < 32 or ord(c) == 127 for c in name):
            raise InvalidData("nome de jogador inválido ou ambíguo")
        players[steam] = name
    return players


def parse_registry(data, guild, server):
    if not isinstance(data, dict) or str(data.get('guild_id')) != str(guild) or data.get('servidor') != server or not isinstance(data.get('players'), list):
        raise InvalidData("resposta da API incompatível")
    identities = {}
    for row in data['players']:
        if not isinstance(row, dict) or row.get('servidor') != server:
            raise InvalidData("cadastro inválido")
        steam, discord = str(row.get('steam_id', '')), str(row.get('discord_id', ''))
        if not STEAM.fullmatch(steam) or not discord.isascii() or not discord.isdecimal() or int(discord) <= 0:
            raise InvalidData("identificador inválido na API")
        identities.setdefault(steam, set()).add(int(discord))
    return identities


def admin_status(response, steam):
    # adminlist não informa contagem; uma ausência pode indicar truncamento.
    lines = response.splitlines()
    if all(STEAM.fullmatch(line.strip()) for line in lines) and steam in {line.strip() for line in lines}:
        return 'sim'
    return 'desconhecido'


@dataclass
class Timer:
    discord_id: int
    since: float
    handled: bool = False


class Tolerances:
    def __init__(self):
        self.entries = {}

    def reset(self):
        self.entries.clear()

    def retain(self, online):
        for steam in set(self.entries) - set(online):
            del self.entries[steam]

    def observe(self, steam, discord, in_call, now):
        if in_call:
            self.entries.pop(steam, None)
            return None
        entry = self.entries.get(steam)
        if entry is None or entry.discord_id != discord:
            entry = self.entries[steam] = Timer(discord, now)
        return entry
