# Glitnir Bot Call

Bot independente para acompanhar calls do Discord e jogadores online de até dois servidores Valheim. Não altera o banco, a whitelist ou os arquivos do Glitnir Bot e não envia kicks.

## Instalação

Use Python 3.10–3.14. Crie um ambiente virtual e instale `pip install -r requirements.txt`. Copie `.env.example` para `.env` e preencha os valores. Execute `python main.py`. Nunca publique o `.env` nem credenciais. Rode os testes com `python -m unittest discover -s tests`.

Crie uma aplicação e um bot próprios no Discord. Habilite a intent privilegiada **Server Members Intent** no Developer Portal; o código também solicita Guilds e Voice States. Convide o bot para a guild, permita visualizar todos os canais de voz fiscalizados e ver/enviar mensagens nos canais administrativo e de avisos. O cache completo de membros é necessário. Membro desconhecido, canais inacessíveis ou Discord indisponível suspendem a fiscalização. O bot usa a presença na call, independentemente de mudo ou surdo.

O padrão `CALLS_MODO=qualquer` aceita todos os canais de voz e palco da guild, inclusive salas temporárias. O bot precisa ter permissão para visualizar esses canais. Não é necessário cadastrar IDs de canais ou categorias.

Configure `SERVER_1_RCON_HOST`, `SERVER_1_RCON_PORT` e `SERVER_1_RCON_PASSWORD`. O exemplo ativa somente o Server 1. Se quiser adicionar o Server 2 no futuro, acrescente as variáveis `SERVER_2_RCON_HOST`, `SERVER_2_RCON_PORT` e `SERVER_2_RCON_PASSWORD` ao `.env`; os servidores são monitorados independentemente. No Valheim, instale e configure [ValheimRcon](https://thunderstore.io/c/valheim/p/Tristan/ValheimRcon/). O cliente usa RCON compatível com o protocolo Minecraft/Source; valide a compatibilidade com a versão instalada. Restrinja acesso ao RCON e proteja o tráfego. O parser aceita o formato de `players` fornecido no projeto; formatos incompletos ou diferentes bloqueiam a fiscalização. A lista de administradores não tem contagem, então uma SteamID encontrada é registrada como administradora e uma ausente como desconhecida.

Para isentar administradores confirmados do servidor Valheim dos avisos individuais, configure `BYPASS_ADMIN_ATIVADO=true`. O padrão é `false`. A verificação usa a SteamID retornada por `adminlist`, não permissões do Discord. Se a consulta falhar ou o formato for inesperado, o estado será desconhecido e a isenção não será aplicada; a mensagem geral permanece independente.

## API e Discloud

O Glitnir Bot existente já contém a API, mas ela fica desativada por padrão. Na configuração desse bot, o responsável precisa habilitar `PLAYERS_API_ENABLED=true`, definir `PLAYERS_API_TOKEN` ASCII com ao menos 32 caracteres, `PLAYERS_API_GUILD_ID` igual a `GUILD_ID`, `PLAYERS_API_PORT=8080` e uma interface privada alcançável, em vez do padrão `127.0.0.1`. Configure o mesmo token neste bot. Não exponha a porta publicamente. O arquivo `discloud.config` deste projeto usa `TYPE=bot`, VLAN e hostname próprio `glitnir-bot-call`.

Antes de operar, teste resolução de `glitnir-bot`, porta e autenticação entre as duas aplicações, inclusive se estiverem em clusters diferentes. Confirme isolamento da VLAN e proteção do tráfego: HTTP não oferece criptografia própria; se necessário use transporte criptografado. Não inclua credenciais em URLs ou logs. A API precisa responder para a guild e o servidor corretos; falhas ou registros inválidos reiniciam o monitoramento.

## Operação

O canal definido em `CANAL_LISTAGEM_ID` recebe um card de acompanhamento por servidor, atualizado a cada consulta com os jogadores identificados fora da call. Jogadores sem identificação inequívoca aparecem separadamente com situação desconhecida. Se a consulta falhar, o card informa que a lista está indisponível. O bot precisa de permissão para visualizar o histórico, enviar mensagens e inserir links no canal; após reiniciar, procura a mensagem entre as 100 mais recentes. Os avisos administrativos continuam no `CANAL_ADMIN_ID`.

Configure `INTERVALO_SEGUNDOS` (padrão 30), timeout e canais. Em cada consulta que identificar o jogador fora da call, o bot envia um `whisper` no jogo usando a SteamID como destino e também tenta enviar uma mensagem privada no Discord. Ambos usam o nome retornado pelo jogo. O canal configurado em `CANAL_AVISOS_DESCONEXAO_ID` recebe o resultado de cada tentativa de mensagem privada: aceita, recusada ou falha; uma aceitação não confirma a leitura. Sem menções ao jogador. A falha de envio é registrada e uma nova tentativa é feita no próximo ciclo. Falhas e reconexões reiniciam o monitoramento. O retorno do RCON não confirma que o jogador leu a mensagem. Identidades não cadastradas ou ambíguas são informadas no canal administrativo, com limitação de frequência. A mensagem no jogo requer uma versão do ValheimRcon que ofereça `whisper`.

`INTERVALO_BROADCAST_SEGUNDOS` configura a frequência da mensagem geral no jogo (padrão 1800 segundos, ou 30 minutos). O bot usa o comando RCON `consoleCommand broadcast center <mensagem>` independentemente da lista de jogadores, da API e do estado de voz. A primeira tentativa ocorre na inicialização; as próximas seguem o intervalo por servidor, inclusive após falha. O intervalo reinicia quando o processo é reiniciado. Confirme que o comando `broadcast center` está disponível no servidor de jogo.

Antes de operar, valide API, VLAN, RCON, estados de voz, identificações reais e permissões do canal de avisos. As observações são periódicas e não constituem uma transação atômica entre serviços.

O parser é conservador e exige a linha completa do exemplo; a implementação do plugin pode omitir campos de jogador ainda não inicializado. Esses casos são rejeitados até que o formato observado no servidor permita ampliar a validação com segurança. O comando `adminlist` não possui contagem, e o plugin pode truncar respostas; ausência de um ID não comprova que a pessoa não seja administradora. Confira também o formato de separadores e todas as respostas na instalação real antes de ativar ações.
