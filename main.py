import asyncio
import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit

import aiohttp
import discord
from dotenv import load_dotenv

from core import InvalidData, Tolerances, admin_status, parse_players, parse_registry

log = logging.getLogger('glitnir_call')


def flag(name, default):
    value = os.getenv(name, default).strip().lower()
    if value not in ('true', 'false'):
        raise ValueError(f'{name} deve ser true ou false')
    return value == 'true'


def number(name, default=None, minimum=1):
    value = int(os.getenv(name, default or '0'))
    if value < minimum:
        raise ValueError(f'{name} inválido')
    return value


def ids(name):
    raw = os.getenv(name, '').strip()
    result = set()
    for item in filter(None, (x.strip() for x in raw.split(','))):
        if not item.isascii() or not item.isdecimal() or int(item) <= 0:
            raise ValueError(f'{name} inválido')
        result.add(int(item))
    return result


@dataclass(frozen=True)
class Server:
    name: str
    host: str
    port: int
    password: str


class Config:
    def __init__(self):
        self.token = os.getenv('DISCORD_TOKEN', '').strip()
        self.guild = number('GUILD_ID')
        self.api = os.getenv('PLAYERS_API_URL', '').strip().rstrip('/')
        parsed = urlsplit(self.api)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError('PLAYERS_API_URL inválida')
        self.api_token = os.getenv('PLAYERS_API_TOKEN', '')
        if not self.token or len(self.api_token) < 32 or not self.api_token.isascii():
            raise ValueError('configure DISCORD_TOKEN e PLAYERS_API_TOKEN ASCII de pelo menos 32 caracteres')
        self.notice = number('CANAL_AVISOS_DESCONEXAO_ID')
        self.admin = number('CANAL_ADMIN_ID')
        self.status_channel = number('CANAL_LISTAGEM_ID')
        self.interval = number('INTERVALO_SEGUNDOS', '30')
        self.broadcast_interval = number('INTERVALO_BROADCAST_SEGUNDOS', '1800')
        self.timeout = number('TIMEOUT_SEGUNDOS', '10')
        self.admin_bypass = flag('BYPASS_ADMIN_ATIVADO', 'false')
        self.mode = os.getenv('CALLS_MODO', 'qualquer').lower().strip()
        self.channels, self.categories = ids('CANAIS_PERMITIDOS_IDS'), ids('CATEGORIAS_PERMITIDAS_IDS')
        if self.mode not in ('qualquer', 'lista') or (self.mode == 'lista' and not (self.channels or self.categories)):
            raise ValueError('configure CALLS_MODO e a lista de canais ou categorias')
        self.servers = []
        for n in (1, 2):
            prefix = f'SERVER_{n}_RCON_'
            host, password = os.getenv(prefix + 'HOST', '').strip(), os.getenv(prefix + 'PASSWORD', '')
            if host or password:
                port = number(prefix + 'PORT', '2458')
                if not host or not password or port > 65535:
                    raise ValueError(f'RCON server_{n} incompleto')
                self.servers.append(Server(f'server_{n}', host, port, password))
        if not self.servers:
            raise ValueError('configure ao menos um servidor RCON')


async def rcon(server, command, timeout):
    from aiomcrcon import Client
    client = Client(server.host, server.port, server.password)
    try:
        await client.connect(timeout=timeout)
        result, _ = await client.send_cmd(command, timeout=timeout)
        if not isinstance(result, str):
            raise InvalidData('resposta RCON inválida')
        return result
    finally:
        await client.close()


class Monitor(discord.Client):
    def __init__(self, cfg):
        intents = discord.Intents.none()
        intents.guilds = True
        intents.members = True
        intents.voice_states = True
        super().__init__(intents=intents, chunk_guilds_at_startup=True)
        self.cfg = cfg
        self.timers = {s.name: Tolerances() for s in cfg.servers}
        self.tasks = []
        self.generation = 0
        self.reports = {}
        self.status_messages = {}
        self.status_last_success = {}
        self.session = None

    async def setup_hook(self):
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=self.cfg.timeout), headers={'Authorization': 'Bearer ' + self.cfg.api_token})
        self.tasks = [asyncio.create_task(self.loop_server(s), name=s.name) for s in self.cfg.servers]
        self.tasks += [asyncio.create_task(self.loop_broadcast(s), name=f'{s.name}-broadcast') for s in self.cfg.servers]

    async def close(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        if self.session:
            await self.session.close()
        await super().close()

    async def on_disconnect(self):
        self.generation += 1
        for state in self.timers.values():
            state.reset()

    async def on_voice_state_update(self, member, before, after):
        if member.guild.id != self.cfg.guild:
            return
        self.generation += 1
        # Entradas válidas encerram o período fora da call, inclusive entre ciclos.
        if self.valid_channel(after.channel):
            for state in self.timers.values():
                for steam, entry in list(state.entries.items()):
                    if entry.discord_id == member.id:
                        state.entries.pop(steam, None)

    def valid_channel(self, channel):
        return bool(channel and (self.cfg.mode == 'qualquer' or channel.id in self.cfg.channels or channel.category_id in self.cfg.categories))

    def guild_ready(self):
        guild = self.get_guild(self.cfg.guild)
        if not self.is_ready() or self.is_closed() or not guild or guild.unavailable or not guild.chunked or not guild.me:
            raise InvalidData('Discord ou cache de membros indisponível')
        return guild

    def voice(self, guild, discord_id):
        member = guild.get_member(discord_id)
        if member is None:
            raise InvalidData('membro ausente do cache')
        # A visão de voz exige acesso aos canais relevantes.
        channels = [c for c in guild.channels if isinstance(c, (discord.VoiceChannel, discord.StageChannel)) and (self.cfg.mode == 'qualquer' or c.id in self.cfg.channels or c.category_id in self.cfg.categories)]
        if not channels or any(not c.permissions_for(guild.me).view_channel for c in channels):
            raise InvalidData('sem acesso aos canais de voz permitidos')
        return self.valid_channel(member.voice.channel if member.voice else None), member

    async def registry(self, server):
        async with self.session.get(self.cfg.api + '/v1/players', params={'servidor': server.name}, allow_redirects=False) as response:
            if response.status != 200:
                raise InvalidData(f'API retornou HTTP {response.status}')
            return parse_registry(await response.json(), self.cfg.guild, server.name)

    async def report(self, key, message):
        now = time.monotonic()
        if now - self.reports.get(key, -1e9) < 300:
            return
        self.reports[key] = now
        log.warning('%s', message)
        channel = self.get_channel(self.cfg.admin)
        if channel and channel.guild.id == self.cfg.guild:
            try:
                await channel.send(message, allowed_mentions=discord.AllowedMentions.none())
            except (discord.HTTPException, discord.Forbidden):
                log.warning('Não foi possível enviar aviso administrativo')

    async def loop_server(self, server):
        state = self.timers[server.name]
        await self.wait_until_ready()
        while True:
            try:
                await self.cycle(server, state)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                state.reset()
                if isinstance(exc, InvalidData):
                    log.warning('%s: detalhe da validação: %s', server.name, exc)
                await self.update_status(server, None)
                await self.report(('error', server.name, type(exc).__name__), f'{server.name.replace("server_", "Server ")}: consulta indisponível ou inválida ({type(exc).__name__}); monitoramento reiniciado.')
            await asyncio.sleep(self.cfg.interval)

    async def cycle(self, server, state):
        generation = self.generation
        guild = self.guild_ready()
        online = parse_players(await rcon(server, 'players', self.cfg.timeout))
        registry = await self.registry(server)
        # A lista não possui contagem; não inferimos ausência a partir dela.
        admin_states = {}
        try:
            admins = await rcon(server, 'adminlist', self.cfg.timeout)
            for steam in online:
                admin_states[steam] = admin_status(admins, steam)
                log.info('%s: %s administrador=%s', server.name, steam, admin_states[steam])
        except Exception:
            log.warning('%s: não foi possível consultar administradores', server.name)
        if generation != self.generation:
            raise InvalidData('estado Discord mudou durante consulta')
        self.guild_ready()
        log.info('%s: consulta concluída; %d jogador(es) online', server.name, len(online))
        state.retain(online)
        outside, unknown = [], []
        for steam in online:
            if self.cfg.admin_bypass and admin_states.get(steam) == 'sim':
                state.entries.pop(steam, None)
                log.info('%s: %s isento por bypass de administrador', server.name, steam)
                continue
            matches = registry.get(steam, set())
            if len(matches) != 1:
                unknown.append(steam)
                state.entries.pop(steam, None)
                await self.report(('identity', server.name, steam), f'{server.name.replace("server_", "Server ")}: SteamID {steam} sem cadastro inequívoco; fiscalização suspensa para o jogador.')
                continue
            discord_id = next(iter(matches))
            in_call, member = self.voice(guild, discord_id)
            if not in_call:
                outside.append((steam, member))
            entry = state.observe(steam, discord_id, in_call, time.monotonic())
            if not entry:
                continue
            if generation == self.generation and state.entries.get(steam) is entry:
                await self.whisper(server, steam, online[steam])
            if generation == self.generation and state.entries.get(steam) is entry and not self.voice(self.guild_ready(), discord_id)[0]:
                await self.send_private_notice(member, online[steam], server)
        await self.update_status(server, (outside, unknown))

    async def loop_broadcast(self, server):
        while True:
            await self.broadcast(server)
            await asyncio.sleep(self.cfg.broadcast_interval)

    async def broadcast(self, server):
        try:
            await rcon(server, 'consoleCommand broadcast center Jogando no servidor? Entre em uma call no Discord e participe com a comunidade!', self.cfg.timeout)
            log.info('%s: comando de mensagem geral enviado', server.name)
        except Exception:
            log.warning('%s: falha ao enviar mensagem geral', server.name)

    async def update_status(self, server, result):
        channel = self.get_channel(self.cfg.status_channel)
        if not channel or channel.guild.id != self.cfg.guild:
            log.warning('%s: canal de listagem indisponível', server.name)
            return
        marker = f'📋 Jogadores fora de call — {server.name.replace("server_", "Server ")}'
        old_marker = f'📋 Jogadores fora de call — {server.name}'
        if result is None:
            description = '⚠️ Consulta indisponível; lista temporariamente desconhecida.'
        else:
            outside, unknown = result
            lines = [f'👤 {member.mention} - **{discord.utils.escape_markdown(member.display_name)}**\nSteamID: `{steam}`' for steam, member in sorted(outside, key=lambda item: item[0])]
            description = '\n\n'.join(lines) if lines else 'Nenhum jogador identificado fora de call.'
            if unknown:
                description += '\n\n**Situação desconhecida (identidade não confirmada):**\n' + '\n'.join(f'• `{steam}`' for steam in sorted(unknown))
        if len(description) > 4096:
            description = '⚠️ Lista excede o limite do Discord; consulte os logs.'
        embed = discord.Embed(title=marker, description=description, color=discord.Color.orange() if result is None else discord.Color.blurple())
        if result is not None:
            self.status_last_success[server.name] = datetime.now(timezone.utc)
        last_success = self.status_last_success.get(server.name)
        embed.set_footer(text=('Última consulta bem-sucedida: ' + last_success.strftime('%d/%m/%Y %H:%M:%S UTC')) if last_success else 'Nenhuma consulta bem-sucedida desde a inicialização')
        try:
            message = self.status_messages.get(server.name)
            if message is None:
                async for candidate in channel.history(limit=100):
                    if candidate.author.id == self.user.id and (candidate.content.startswith((marker + '\n', old_marker + '\n')) or any(e.title in (marker, old_marker) for e in candidate.embeds)):
                        message = candidate
                        break
            if message is None:
                message = await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            else:
                await message.edit(content=None, embed=embed, allowed_mentions=discord.AllowedMentions.none())
            self.status_messages[server.name] = message
        except discord.HTTPException:
            self.status_messages.pop(server.name, None)
            log.warning('%s: não foi possível atualizar a listagem no canal configurado', server.name)

    async def send_private_notice(self, member, player_name, server):
        outcome = None
        safe_name = discord.utils.escape_mentions(discord.utils.escape_markdown(player_name))
        message = discord.Embed(
            title='🎙️ Vamos entrar em call?',
            description=(
                f'Olá, **{safe_name}**! 👋\n\n'
                'Vimos que você está jogando e ainda não está em uma call. '
                'Conforme as regras do servidor, pedimos que **entre e permaneça em uma call** enquanto joga.\n\n'
                'Assim, ajudamos a manter nosso Discord mais vivo e movimentado. Contamos com você! 💙'
            ),
            color=discord.Color.blurple(),
        )
        message.set_footer(text='Mensagem automática · Este bot não responde mensagens.')
        try:
            await member.send(
                embed=message,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            outcome = ('✅ Mensagem enviada', 'A mensagem foi aceita pelo Discord. A leitura não é confirmada.', discord.Color.green())
            log.info('%s: mensagem privada aceita pelo Discord para o jogador %s', server.name, member.id)
        except discord.Forbidden as exc:
            explanations = {
                50007: 'O usuário pode ter bloqueado o bot ou restringido mensagens privadas.',
                50278: 'As mensagens privadas do servidor podem estar desativadas, ou o usuário e o bot podem não compartilhar um servidor.',
            }
            explanation = explanations.get(exc.code, 'O Discord recusou o envio da mensagem privada.')
            outcome = ('🚫 Mensagem recusada', f'{explanation}\n\n**HTTP:** {exc.status} · **Código:** {exc.code}', discord.Color.red())
            log.warning('%s: Discord recusou mensagem privada para o jogador %s (HTTP %s, código %s); confira bloqueio e privacidade', server.name, member.id, exc.status, exc.code)
        except discord.HTTPException as exc:
            outcome = ('⚠️ Falha no envio', f'O Discord retornou um erro.\n**HTTP:** {exc.status} · **Código:** {exc.code}', discord.Color.orange())
            log.warning('%s: falha do Discord ao enviar mensagem privada ao jogador %s (HTTP %s, código %s)', server.name, member.id, exc.status, exc.code)
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
            outcome = ('⚠️ Resultado desconhecido', 'Não foi possível confirmar o envio por uma falha de conexão.', discord.Color.orange())
            log.warning('%s: erro de conexão ao enviar mensagem privada ao jogador %s (%s)', server.name, member.id, type(exc).__name__)
        channel = self.get_channel(self.cfg.notice)
        if channel and getattr(getattr(channel, 'guild', None), 'id', None) == self.cfg.guild:
            try:
                card = discord.Embed(title=outcome[0], description=outcome[1], color=outcome[2], timestamp=datetime.now(timezone.utc))
                card.add_field(name='👤 Jogador', value=safe_name[:1024], inline=True)
                card.add_field(name='🆔 Discord ID', value=str(member.id), inline=True)
                card.add_field(name='🖥️ Servidor', value=server.name.replace('server_', 'Server '), inline=True)
                card.set_footer(text='Glitnir Call · Mensagem privada')
                await channel.send(
                    embed=card,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                return
            except (discord.HTTPException, aiohttp.ClientError, asyncio.TimeoutError, OSError):
                pass
        log.warning('%s: não foi possível registrar o resultado da mensagem privada no canal configurado', server.name)

    async def whisper(self, server, steam, player_name):
        # Aspas e barras podem alterar a interpretação do comando RCON.
        if any(char in player_name for char in ('"', "'", '\\')):
            log.warning('%s: nome incompatível com o comando whisper; aviso no jogo não enviado', server.name)
        else:
            message = (f'Olá, {player_name}! Vimos que você está jogando e ainda não está em uma call. '
                       'Conforme as regras do servidor, pedimos que entre e permaneça em uma call enquanto joga. '
                       'Assim, ajudamos a manter nosso Discord mais vivo e movimentado. Contamos com você!')
            try:
                await rcon(server, f'whisper {steam} {message}', self.cfg.timeout)
                log.info('%s: comando whisper enviado; entrega no jogo não confirmada', server.name)
            except Exception:
                log.warning('%s: falha ao enviar whisper para o jogador', server.name)

def main():
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    try:
        cfg = Config()
    except (ValueError, TypeError):
        log.error('Configuração inválida. Confira as variáveis do .env.example.')
        return 1
    Monitor(cfg).run(cfg.token, log_handler=None)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
