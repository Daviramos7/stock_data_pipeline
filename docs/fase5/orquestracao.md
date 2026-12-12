# Fase 5: orquestração diária (GitHub Actions + Release `data-latest`)

Decisões de base: ADR-001, decisões 1 (Actions cron + `workflow_dispatch`), 3 (gold como asset de
Release fixa + `last_run.json` commitado) e 5 (só pregão fechado).

## 1. Fluxo

```
crons 09:17 / 12:47 / 16:17 UTC seg–sáb ─┐
workflow_dispatch (manual / externo) ────┴─> job `pipeline` (ubuntu-latest, timeout 20 min, concurrency "pipeline")
   │
   ├─ checkout → Python 3.13 (cache pip) → pip install -r requirements-pipeline.txt -e .
   │
   ├─ baixar estado: gh release download data-latest  bronze.tar.gz + silver.parquet + last_run.json
   │     └─ Release ou asset ausente → 1ª execução: força backfill desde 2015-01-01 (warning no log)
   │
   ├─ python -m stock_pipeline.pipeline.cli ja-rodou --last-run _estado/last_run.json --evento ... --modo ...
   │     └─ já rodou com `status: ok` hoje (BRT), sem `pregao_incompleto` e não é backfill/forcar → "já atualizado hoje, nada a fazer" (fim OK)
   │
   ├─ python -m stock_pipeline.pipeline.cli --data-dir data orquestrar --modo ...
   │     1. ingestão (diario = últimos 7 dias corridos | backfill = [inicio, fim])  ── falha? ─┐
   │     2. dbt build (cwd dbt/, --vars "{hoje: '<hoje BRT>'}"; ERROR falha)      ── falha? ─┤
   │        └─ confere `pregao_incompleto` no warehouse (não derruba o run)                  │
   │     3. export do gold → data/gold/*.parquet                                   ── falha? ─┤
   │     4. data/last_run.json (sempre)   +   data/PUBLICAR (só se 1–3 deram certo)           │
   │                                                                                           │
   ├─ [só com sucesso e na main] publicar na Release:                                exit 1 ◄─┘
   │     1) sobe todos como X.novo (falhou? os assets atuais ficam intactos)
   │     2) por asset: apaga X.anterior → renomeia X para X.anterior → renomeia X.novo para X
   │     (bronze.tar.gz, silver.parquet, fato_cotacao_diaria / dim_ativo / dim_calendario .parquet, last_run.json)
   │
   ├─ [sempre, se não pulou, na main] alertas → Issues no GitHub (Fase 6: docs/fase6/alertas.md)
   │
   └─ [sempre, se não pulou, na main] commit de status/last_run.json:  "chore(pipeline): run <data> <status> [skip ci]"
```

- Falha em qualquer etapa: o orquestrador sai com código 1, não cria `PUBLICAR`, a Release fica
  como estava e o job termina vermelho (a Fase 6 transforma isso em Issue). O `last_run.json` com
  `status: "falha"` e `etapa_falhou` é commitado do mesmo jeito.
- Na ingestão, ticker com falha também conta como falha. É a mesma regra do exit code da Fase 3.
- `PUBLICAR` de uma execução anterior é apagado no começo de cada execução.
- O commit do status usa o `GITHUB_TOKEN`. Push feito com ele não dispara outros workflows, então
  não há loop (o `[skip ci]` é redundância).
- Nenhum segredo além do `GITHUB_TOKEN` padrão (`permissions: contents: write`).
- Publicar e commitar só acontecem quando o run é da `main`. Um dispatch em outra branch roda
  tudo, mas não toca na Release nem na main.

### Campos do `last_run.json`

`iniciado_em_utc`, `iniciado_em_brt`, `modo`, `inicio`, `fim_exclusivo`, `status` (ok|falha),
`etapa_falhou` (ingestao|dbt|export|null), `erro`, `linhas_silver`, `linhas_fato`, `linhas_gold`,
`tickers_ok`, `tickers_falha`, `falhas_rebaixa`, `pregao_incompleto` (`{"<ticker>": "AAAA-MM-DD"}`
para tickers sem o último pregão da sua bolsa com `data < fim_exclusivo`, `{}` quando tudo completo,
`null` se o dbt não rodou ou o cálculo falhou), `dbt` (pass/warn/error/skip, lido do
`run_results.json`), `duracao_s` por etapa, `commit_sha` (`GITHUB_SHA`) e `run_url` (montado de
`GITHUB_SERVER_URL`/`GITHUB_REPOSITORY`/`GITHUB_RUN_ID`). Fora do Actions, esses dois ficam `null`.

## 2. Horários

Três crons de segunda a sábado (o Brasil não tem horário de verão desde 2019):
- `17 9 * * 1-6` — 09:17 UTC (**06:17 BRT**)
- `47 12 * * 1-6` — 12:47 UTC (**09:47 BRT**)
- `17 16 * * 1-6` — 16:17 UTC (**13:17 BRT**)

Cada run pega os pregões já fechados até o dia anterior: o de segunda cobre até a sexta e o de sábado cobre a sexta. Domingo não roda. Os minutos quebrados fogem do pico das `:00`, quando o GitHub mais atrasa e descarta jobs agendados.

O `hoje` do pipeline usa `hoje_brt()` (`ZoneInfo("America/Sao_Paulo")`) em todas as etapas (`cli.py`, `orquestrar.py`, `fetch.py`, `alertas.py`), e o `orquestrar.py` repassa `--vars "{hoje: 'AAAA-MM-DD'}"` ao `dbt build` para que os testes de freshness e volume zero avaliem a mesma data em BRT.

Se um disparo já tiver concluído com `status: ok` no dia (BRT) e sem `pregao_incompleto` pendente, os disparos seguintes veem `ja-rodou = pular` e encerram sem orquestrar, sem publicar e sem commitar (ver seções 7 e 9). Para disparar no horário exato sem depender do scheduler do GitHub, existe também a opção de [gatilho externo](gatilho-externo.md).

## 3. Backfill manual

Actions → **pipeline** → *Run workflow* → `modo = backfill`, `inicio = AAAA-MM-DD` (vazio = 2015-01-01),
`fim = AAAA-MM-DD` (inclusivo; vazio = ontem). O estado da Release é baixado antes. O backfill grava
na partição de bronze do dia (merge por ticker+data, o novo ganha), e o silver é reconstruído a partir de todo o bronze.

Localmente (nunca publica nada):

```powershell
.\venv\Scripts\python.exe -m stock_pipeline.pipeline.cli --data-dir <pasta> orquestrar --modo backfill --inicio 2015-01-01 --fim 2026-11-21
.\venv\Scripts\python.exe -m stock_pipeline.pipeline.cli --data-dir <pasta> orquestrar --modo diario
```

O `dbt build` do orquestrador recebe `SILVER_PATH`/`DUCKDB_PATH` absolutos da pasta e grava
`target/` e `logs/` em `<pasta>/_dbt/`. Por isso uma pasta temporária não mexe em `dbt/target` nem no `data/` real.

## 4. Rollback (`.anterior`)

Cada publicação guarda um nível de rollback: antes de subir `X`, o `X` atual vira `X.anterior`
(o `.anterior` mais velho é apagado). Para voltar um run:

```bash
gh release download data-latest --pattern '*.anterior' --dir rollback
cd rollback && for f in *.anterior; do mv "$f" "${f%.anterior}"; done
gh release upload data-latest * --clobber     # os .anterior continuam lá
```

Limitações:
- É **um** nível só. Dois runs ruins seguidos apagam o estado bom.
- Desde a Fase 6 o upload é feito antes da troca (`X.novo`), então falha de upload não mexe no
  que está publicado. A troca em si (3 chamadas de API por asset, só renames e um delete) ainda é
  asset a asset: entre os dois renames o `X` fica fora do ar por uma fração de segundo.
- Se o job morrer bem no meio da troca, a Release pode ficar com alguns assets novos e outros
  já renomeados para `.anterior`. Se faltar `bronze.tar.gz` ou `silver.parquet`, o run seguinte cai
  no caminho de 1ª execução (backfill desde 2015). Isso reconstrói tudo, só fica mais lento.

## 5. Limites e custo da Release

Na documentação do GitHub ("About releases", lida em 22/11/2026): *"Each file included in a release must be
under 2 GiB. There is no limit on the total size of a release, nor bandwidth usage."* e *"Up to 1000
release assets may be associated with a single release."* Releases não têm custo e não pedem cartão. O repo é
público, e por isso os minutos do Actions também não são cobrados (informação de plano, não conferida nesta fase).

Tamanho dos assets no ensaio (seção 6): `bronze.tar.gz` 892 666 B, `silver.parquet` 1 188 237 B,
`fato_cotacao_diaria.parquet` 2 819 272 B, `dim_calendario.parquet` 11 690 B, `dim_ativo.parquet`
1 505 B, `last_run.json` 876 B. São **~4,9 MB** no total, contra o teto de 2 GiB por arquivo. Com os `.anterior`, a Release fica com ~10 MB.

A Release é criada como **pre-release** para não aparecer como "Latest" na página do repo.

Link público de leitura do gold (só existe depois do 1º run com sucesso):
`https://github.com/Daviramos7/stock_data_pipeline/releases/download/data-latest/fato_cotacao_diaria.parquet`

## 6. Ensaio local (sem gh, sem publicar)

Medido em **22/11/2026 (domingo), 13:58–14:05 BRT**, na mesma máquina da Fase 4: AMD Ryzen 7 5700X,
31,9 GB de RAM, Windows 11 Home (build 26200), Python 3.13.9, dbt-core 1.12.7, dbt-duckdb 1.11.1, duckdb 2.0.1.
Pasta base temporária no scratchpad. O `data/` real não foi tocado: o sha256 do silver real é o mesmo antes e depois (`0880693c…`).
O ensaio baixou dados de verdade do yfinance.

| Comando | Wall (Measure-Command) | ingestão | dbt | export | Resultado |
| --- | ---: | ---: | ---: | ---: | --- |
| `orquestrar --modo backfill --inicio 2015-01-01 --fim 2026-11-21` (pasta vazia) | não medido¹ | 3,23 s | 6,96 s | 0,10 s | ok, PASS=35 WARN=1 ERROR=0 |
| o mesmo, de novo | 9,46 s | — | — | — | ok |
| `orquestrar --modo diario` (1º) | 8,44 s | 2,21 s | 5,25 s | 0,10 s | ok, PUBLICAR criado |
| `orquestrar --modo diario` (2º) | 8,39 s | 2,20 s | 5,27 s | 0,10 s | ok, PUBLICAR criado |

¹ A 1ª rodada foi cronometrada só pelo `duracao_s.total` do `last_run.json`: **10,29 s**.

Linhas: silver **29 708**, `fato_cotacao_diaria` **29 654**, `dim_ativo` **10**, `dim_calendario` **9 496**.
Os números de linhas batem com `docs/fase4/medicoes.md`.

O sha256 do silver é o mesmo nos dois diários (`a2031531c73c6236…`), então o diário é idempotente.

Diferença com o gold da Fase 4: as linhas são as mesmas, mas o `fato_cotacao_diaria.parquet` tem
2 819 272 B contra 2 818 907 B. Comparando o silver real (baixado mais cedo no mesmo dia) com o do ensaio,
open/high/low/close/volume são **idênticos** em todas as linhas. Só o `adj_close` difere, em 20 617
linhas, com diferença relativa máxima de **1,4e-6**, que é ruído de float do ajuste que o Yahoo recalcula a cada download.
Essa diferença se espalha para `fator_ajuste`, preços ajustados e indicadores do fato.

O que o ensaio **não** cobriu: `gh release download/upload`, rename de asset pela API, o commit do
status e o runner Linux. Isso só dá para testar no 1º run real, depois do merge.

## 7. Incidente: cron atrasado

### O que foi medido

O cron único `17 9 * * 1-6` (06:17 BRT) passou a disparar com **~10 h de atraso** em quatro dias seguidos na fila do GitHub Actions:

| Data | Horário real (BRT) | Commit do bot |
| --- | --- | --- |
| 23/11/2026 | 18:28 | `7297756` |
| 24/11/2026 | 17:12 | `f36ab78` |
| 25/11/2026 | 16:20 | `6ef8c94` |
| 26/11/2026 | 16:03 | `9e39dfe` |

Além disso, um raio-x do código em 26/11 apontou que `cli.py` e `orquestrar.py` ainda usavam `date.today()` (UTC no runner) e o `dbt build` não recebia `--vars "{hoje: '...'}"`, o que poderia divergir da data de Brasília em execuções noturnas (após 21h BRT = 00h UTC).

### Mudanças aplicadas

1. **Data única em BRT:** `hoje_brt()` (`ZoneInfo("America/Sao_Paulo")`) em `src/stock_pipeline/pipeline/ja_rodou.py`, usada em `cli.py`, `orquestrar.py`, `fetch.py` e `alertas.py`; `dbt_padrao()` passa `--vars "{hoje: 'AAAA-MM-DD'}"` ao `dbt build`.
2. **Guarda idempotente `ja-rodou`:** subcomando `python -m stock_pipeline.pipeline.cli ja-rodou` lê o `last_run.json` baixado da Release e imprime `pular` somente quando o evento é `schedule` ou `workflow_dispatch` sem `--forcar`, o modo é `diario`, e o último run tem `status: ok` na data de hoje (BRT). Falha no dia, backfill, `--forcar` ou arquivo ausente/ilegível sempre devolvem `rodar`.
3. **Três crons diários + input `forcar`:** `.github/workflows/pipeline.yml` agenda `17 9 * * 1-6`, `47 12 * * 1-6` e `17 16 * * 1-6` (06:17, 09:47 e 13:17 BRT). Se `ja-rodou` devolver `pular`, o job loga `"já atualizado hoje, nada a fazer"` e termina com sucesso sem orquestrar, sem publicar na Release, sem rodar alertas e sem commitar `status/last_run.json`. O input booleano `forcar` (default `false`) no `workflow_dispatch` permite reexecutar manualmente no mesmo dia.
4. **Gatilho externo opcional:** passo a passo para disparar o `workflow_dispatch` via `cron-job.org` em [`docs/fase5/gatilho-externo.md`](gatilho-externo.md).

## 8. Incidente: lock no cache SQLite do yfinance (30/11/2026)

No run #11 (30/11/2026, run `46529056793`), `GOOGL` voltou vazio por `OperationalError('database is locked')` no cache SQLite do `yfinance` entre threads, derrubando a ingestão em 1,578 s mesmo com os outros 9 tickers presentes.
Em `src/stock_pipeline/pipeline/fetch.py`, o cache passou a ser isolado por processo via `yf.set_tz_cache_location` em pasta temporária (1×, com fallback se indisponível) e tickers ausentes após o batch são refeitos um a um (`threads=False`, até 3 tentativas com backoff).
A regra de falha permanece: ticker que continuar vazio após as retentativas segue ausente para `cli.executar` registrar em `tickers_falha` e barrar a publicação.

## 9. Detecção de pregão incompleto

Quando a ingestão de madrugada roda antes de o Yahoo publicar o fechamento da B3, os tickers da B3 podem vir com os dias anteriores da janela de 7 dias (sem erro nem retorno vazio), mas sem a linha do último pregão. Com `status: "ok"` e `tickers_falha: {}`, o `ja-rodou` pulava os disparos seguintes do mesmo dia e o dia ficava incompleto no gold até o dia seguinte.

Para cobrir isso sem descartar dado bom:
1. **Conferência após o dbt (`orquestrar.py`):** logo depois que o `dbt build` passa, `verificar_pregao_incompleto()` consulta o warehouse DuckDB (só leitura, via `consultar_duckdb`): para cada ticker de `dim_ativo`, pega o maior `data` com `eh_pregao` e `data < fim_exclusivo` da sua bolsa em `dim_calendario` e verifica se há linha em `fato_cotacao_diaria`. O resultado vai para `pregao_incompleto` no `last_run.json` (`{}` quando está completo; `{"<ticker>": "AAAA-MM-DD", ...}` quando falta; `null` se o dbt não rodou ou se o cálculo falhar — erro logado sem derrubar o run).
2. **Publicação preservada:** mesmo com `pregao_incompleto` preenchido, `status` continua `"ok"` e o gold parcial continua sendo publicado (nunca jogar fora dado bom por atraso parcial da fonte).
3. **Reexecução no mesmo dia (`ja_rodou.py`):** `decidir()` devolve `"rodar"` quando `pregao_incompleto` é um dict não vazio, permitindo que o próximo disparo agendado do dia complete o pregão. `null` ou campo ausente mantêm o comportamento anterior (compatível com `last_run.json` antigo).
4. **Alerta de aviso (`alertas.py`):** gera a chave `pipeline:pregao_incompleto` (severidade `aviso`), que fecha sozinha quando `pregao_incompleto` volta a `{}` (ver `docs/fase6/alertas.md`).
