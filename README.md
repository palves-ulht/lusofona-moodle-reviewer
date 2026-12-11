# Lusófona Moodle reviewer

Uma skill de agente para docentes da Lusófona, de qualquer departamento, que
usam **workshops do Moodle** (a atividade "Workshop", com avaliação por
pares) no Moodle da Lusófona. Funciona com o Claude Code, o Codex, o GitHub
Copilot, o Gemini CLI e qualquer outro agente que leia
[Agent Skills](https://agentskills.io).

| Skill | O que faz |
|---|---|
| `review-moodle-workshop` | O agente corrige cada submissão segundo a rubrica do workshop sem ver as notas dos colegas (fotografias de diagramas ou de trabalho manuscrito, código, PDFs, texto online), avalia a qualidade dos comentários de cada avaliador, compara cada avaliação dos colegas com a sua e propõe as notas das submissões e das avaliações. Quando lho pedir, publica as notas e o feedback em português no Moodle e exporta-os em CSV. |

Para sempre que há uma decisão sua a tomar: como ler critérios ambíguos
(pergunta um de cada vez, indicando os alunos afetados), que definições
usar, e antes de escrever o que quer que seja no Moodle. Nada é publicado sem
o seu pedido, e publica primeiro um só aluno, para o confirmar.

## Instalação

Escolha uma via por agente. As vias por plugin atualizam-se sozinhas; as
outras copiam os ficheiros, e atualiza-as correndo o comando de novo.

<details>
<summary><strong>Claude Code</strong></summary>

```bash
claude plugin marketplace add palves-ulht/lusofona-moodle-reviewer
claude plugin install lusofona-moodle-reviewer@lusofona-moodle-reviewer
```

Ou, numa sessão, `/plugin marketplace add palves-ulht/lusofona-moodle-reviewer`
e `/plugin install lusofona-moodle-reviewer@lusofona-moodle-reviewer`.
`/plugin update lusofona-moodle-reviewer` instala as versões seguintes.

</details>

<details>
<summary><strong>Codex</strong></summary>

```bash
codex plugin marketplace add palves-ulht/lusofona-moodle-reviewer
codex plugin add lusofona-moodle-reviewer@lusofona-moodle-reviewer
```

Atualiza-se sozinho ao arrancar.

</details>

<details>
<summary><strong>GitHub Copilot</strong> (CLI e VS Code)</summary>

```bash
copilot plugin marketplace add palves-ulht/lusofona-moodle-reviewer
copilot plugin install lusofona-moodle-reviewer@lusofona-moodle-reviewer
```

No VS Code, corra **Chat: Install Plugin From Source** e indique
`https://github.com/palves-ulht/lusofona-moodle-reviewer`.

</details>

<details>
<summary><strong>Gemini CLI</strong> (atualização manual)</summary>

```bash
gemini skills install https://github.com/palves-ulht/lusofona-moodle-reviewer.git --path skills/review-moodle-workshop
```

Para atualizar, corra-o de novo.

</details>

<details>
<summary><strong>Qualquer outro agente</strong> (Cursor, OpenCode, Windsurf, ...; atualização manual)</summary>

```bash
npx skills@latest add palves-ulht/lusofona-moodle-reviewer -a <agente>
```

`npx skills@latest update` atualiza-a.

</details>

Precisa do Python 3.9 ou mais recente (sem pacotes a instalar). No Windows,
use `py` onde a skill diz `python3`. O modelo do agente tem de conseguir ver
imagens, porque a maior parte das submissões são fotografias.

As fotografias são convertidas para JPEG, com 2000 px no máximo, com o que
o computador tiver: `sips` no macOS (existe sempre), ou então Pillow ou
ImageMagick. No Windows e no Linux sem nenhum deles, as fotografias JPEG e
PNG continuam a funcionar, mas as do iPhone (HEIC) não podem ser lidas e as
grandes não são reduzidas. A skill indica então os alunos afetados e dá-lhe o
comando exato para instalar o Pillow no seu Python, por exemplo no Windows:

```
py -m pip install pillow pillow-heif
```

Basta corrê-lo uma vez, e o `prepare` seguinte converte as fotografias que
antes não conseguiu.

## Primeira utilização: ligar ao Moodle

Abra o agente numa pasta sua para este trabalho, por exemplo uma pasta
`moodle-reviews` na sua pasta pessoal (`/Users/<utilizador>/moodle-reviews`
no macOS, `C:\Users\<utilizador>\moodle-reviews` no Windows), e peça:

```
liga-me ao Moodle
```

O agente abre logo no browser uma página **"Ligar ao Moodle"**.
Entre aí com o utilizador e a palavra-passe que usa no Moodle; a página diz-lhe
quando a pode fechar. Obtém do Moodle um token pessoal (do mesmo tipo que a
aplicação móvel do Moodle usa) e guarda apenas o token, legível só por si, em
`.config/lusofona-moodle-reviewer/config.json` na sua pasta pessoal (no
Windows, `C:\Users\<utilizador>\.config\lusofona-moodle-reviewer\config.json`).
A página corre no seu próprio computador e envia a palavra-passe diretamente
para o Moodle: nunca é guardada nem passa pelo agente. Nunca cole a
palavra-passe nem o token no chat.

Se entra no Moodle só com a conta Microsoft, não tem palavra-passe do Moodle:
peça aos administradores do Moodle um token para o serviço "Moodle mobile web
service". Depois cole esse token no seu próprio terminal, com o comando
`workshop.py login --token`. O agente dá-lhe o comando completo.

O token age em seu nome, com as suas permissões. Para o revogar:
https://moodle.ensinolusofona.pt/user/managetoken.php

## Utilização

Peça por palavras suas, indicando o workshop pelo nome que tem no Moodle, por
exemplo "corrige o workshop TPC teórico 3". Basta parte do nome; se
corresponder a mais do que um workshop, ou se não indicar nenhum, o agente
mostra os seus workshops por nome e unidade curricular e pergunta qual é.
Procura só nos workshops do ano letivo atual; para um de um ano anterior,
diga-o no pedido, por exemplo "corrige o workshop TPC teórico 3 de 2025/26".
Nas mensagens, refere-se aos workshops pelo nome e aos alunos pelo nome e número,
nunca pelos ids internos do Moodle. No Claude Code também pode escrever
`/lusofona-moodle-reviewer:review-moodle-workshop TPC teórico 3`.

Uma utilização típica:

1. Feche a fase de avaliação (passe o workshop à fase seguinte, de avaliação
   final) e calcule no workshop as notas das submissões e as notas das
   avaliações.
2. O agente exporta o workshop e explica como a nota final vai ser calculada
   a partir das definições: a divisão vem da "Nota máxima do trabalho" e da
   "Nota máxima da avaliação" do workshop, em Configurações > Configurações
   de avaliação (60 e 40 dão 60%/40%), e das suas próprias regras, como o que
   custa uma avaliação por fazer. Se quiser outra divisão, diz-lhe o que
   mudar nas definições do workshop no Moodle e exporta de novo.
3. Diz-lhe que pode juntar material de referência (enunciado, slides, folha
   de consulta, resolução modelo: ver abaixo). Insiste se a rubrica se referir
   a material que não está no Moodle.
4. Corrige primeiro duas ou três submissões e pergunta-lhe, uma questão de
   cada vez, como ler os critérios que achou ambíguos. As suas decisões ficam
   em `notes.md` e são aplicadas a todas as submissões.
5. Corrige as restantes e pergunta sobre o que ainda for ambíguo ou sobre
   incoerências entre os corretores.
6. Propõe um bónus pela qualidade dos comentários escritos pelos colegas (por
   omissão, até 10 pontos na nota da avaliação, em quatro níveis, para
   comentários específicos e corretos) e pergunta se o quer, com outro
   máximo ou outros níveis, ou se não o quer. Depois escreve um relatório que
   compara cada avaliação dos colegas com a sua, com as notas propostas.
7. Quando lho pedir: plano e simulação. Propõe publicar primeiro um aluno,
   para o confirmar no Moodle, e depois publica todos e verifica. A seguir,
   recalcule as notas no Moodle e feche o workshop.
8. Pergunta se quer as notas finais num CSV, `notas-finais.csv`, de 0 a 20:
   número, nome, nota da submissão, nota da avaliação e nota final.

A correção é cega: os agentes que corrigem nunca veem as notas dos colegas.
Se o seu agente conseguir lançar subagentes, estes corrigem em paralelo; se
não, o agente corrige um lote de cada vez, antes de alguma vez olhar para as
notas dos colegas, o que é mais lento.

Um aluno que não submeteu nada aparece como ausente, sem nota 0: o que uma
ausência significa é uma decisão sua.

O cálculo das notas está descrito em
`skills/review-moodle-workshop/references/grading.md` (em inglês).

## Material de referência: enunciado, slides, folha de consulta

Os corretores leem do Moodle as instruções e a rubrica do workshop. Tudo o
que daria a um assistente que corrigisse consigo pode ajudar a correção de
referência a acompanhar a forma como ensina. Depois da exportação, coloque-o
na pasta `reference` do workshop, junto da exportação:

```
exports/ws61/reference/
├── enunciado-ficha3.pdf      o enunciado do exercício
├── slides-aula5.pdf          os slides da aula, para a notação ensinada
├── cheatsheet-uml.png        uma folha de consulta
└── Solucao.java              uma resolução modelo ou a API esperada
```

- Todos os corretores e avaliadores de comentários leem tudo, juntamente com
  a rubrica.
- PDFs, imagens, texto, Markdown e código são lidos tal como estão. Exporte
  primeiro os slides para PDF.
- O agente fala-lhe desta pasta antes de corrigir, e pede-a se a rubrica se
  referir a material que não está no Moodle (um diagrama de partida, slides).
- Material acrescentado depois da correção não muda nada por si só: peça ao
  agente que volte a corrigir os critérios afetados.

As decisões sobre como ler a rubrica ("não correr o código", "um construtor
não é um método") ficam em `exports/ws61/notes.md`, que todos os corretores
têm de seguir. O agente escreve-o a partir das suas respostas, e também o
pode editar.

## Dados dos alunos

Tudo é escrito numa pasta dentro de `exports/`, na pasta onde abriu o
agente: submissões, nomes, números de aluno e notas. Mantenha essa pasta
privada e fora de qualquer repositório git.

As submissões, e os nomes e números que o agente lhe mostra, são também
enviados para o fornecedor de IA por trás do seu agente (a Anthropic no caso
do Claude, a OpenAI no caso do Codex, e assim por diante) para serem
processados. Os agentes que corrigem recebem os trabalhos sem os nomes dos
alunos. Antes de usar, confirme que as regras de proteção de dados da sua
instituição permitem tratar trabalhos de alunos com esse fornecedor, no tipo
de conta que usa.

## Desenvolvimento

Os scripts têm testes offline sobre duas exportações de workshops, sem
precisar do Moodle: uma sintética (alunos e trabalhos inventados) e o "TPC
teórico 3 - Diagrama da aparelhagem" de LP2 2026/27, com a rubrica real de
12 critérios ponderados e quatro fotografias reais e anónimas de diagramas
desenhados à mão, atribuídas a alunos inventados:

```bash
python3 -m unittest discover tests
```

`python3 tests/fixture.py <pasta>` (ou `<pasta> aparelhagem`) escreve uma
delas numa pasta, para experimentar a skill do princípio ao fim sem tocar no
Moodle. O eval `grades-real-diagrams-aparelhagem` corrige os quatro diagramas
reais e confirma os factos que o docente fixou para cada um.

## Licença

Apache 2.0.
