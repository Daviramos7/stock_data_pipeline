# 📈 stock_data_pipeline

Pipeline diário de cotações da B3 e dos EUA com camadas bronze/silver/gold, dbt, orquestração no GitHub Actions e alertas por Issue; o dashboard em Streamlit lê do gold.

[![CI](https://github.com/Daviramos7/stock_data_pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/Daviramos7/stock_data_pipeline/actions/workflows/ci.yml)
[![pipeline](https://github.com/Daviramos7/stock_data_pipeline/actions/workflows/pipeline.yml/badge.svg)](https://github.com/Daviramos7/stock_data_pipeline/actions/workflows/pipeline.yml)

**App:** [https://stockdatapipeline.streamlit.app/](https://stockdatapipeline.streamlit.app/) · último run: [`status/last_run.json`](status/last_run.json)

> ⚠️ **Projeto educacional. Não é recomendação de investimento.** Dados do Yahoo Finance via `yfinance` (não oficial).

## Como funciona

```mermaid
flowchart LR
    Y[yfinance] --> GA["GitHub Actions<br/>3 crons seg–sáb + gatilho externo 07:07 BRT"]
    GA --> B["bronze<br/>bruto + proventos/splits"]
    B --> S["silver<br/>Parquet, merge por ticker×data"]
    S --> D["dbt-duckdb<br/>gold + testes"]
    D --> R["Release data-latest<br/>Parquet + last_run.json"]
    R --> ST["Streamlit<br/>lê o gold com cache de 30 min"]
    D -- "teste dbt falhou / warn" --> AL[alertas]
    GA -- "etapa falhou" --> AL
    AL --> GI[GitHub Issues]
```

Se o gold estiver inacessível, o app avisa e cai para o modo antigo (yfinance ao vivo), sem sair do ar.

## Prints

| Dashboard lendo do gold (PETR4) | Alerta automático (Issue) |
| --- | --- |
| ![Dashboard lendo do gold](img/app-gold.png) | ![Issue de alerta do pipeline](img/issue-alerta.png) |

## Números medidos

Cada número tem origem e data; nada aqui é estimado.

| O quê | Valor | Origem (data) |
| --- | ---: | --- |
| Linhas no silver | 29 854 | [`status/last_run.json`](status/last_run.json) ([run de 12/12/2026](https://github.com/Daviramos7/stock_data_pipeline/actions/runs/48999110619)) |
| Linhas em `fato_cotacao_diaria` | 29 800 | idem |
| Tickers | 10 (6 B3 + 4 EUA), desde 2015-01-02 | idem; [ADR-001](docs/adr/ADR-001-stack.md) |
| Tempo do pipeline no runner (ingestão + dbt + export) | 9,15 s (2,12 + 6,93 + 0,07) | `duracao_s` em [`status/last_run.json`](status/last_run.json) ([run de 12/12/2026](https://github.com/Daviramos7/stock_data_pipeline/actions/runs/48999110619)) |
| `dbt build` | 44 PASS, 1 WARN, 0 ERROR | idem |
| Testes Python (`pytest -q`) | 188 passando | rodado localmente em 14/12/2026 (main em `a804c46`) |
| Abrir o app, cache vazio (mediana de 5) | 1,28 s (antigo: 0,65 s) | [`docs/fase7/medicoes.md`](docs/fase7/medicoes.md) (05/12/2026) |
| Abrir o app, gold em cache (mediana de 5) | 0,07 s | idem |
| Gold baixado pelo app (`fato_cotacao_diaria.parquet`) | 2,8 MB | idem |
| KPIs do último pregão, app novo × antigo | preço e SMA20 iguais; RSI difere ~1e-7 | idem; [`docs/fase4/comparacao_app_gold.md`](docs/fase4/comparacao_app_gold.md) |

O app novo é mais lento no primeiro acesso (baixa o histórico inteiro) e muito mais rápido depois; a explicação está em [`docs/fase7/medicoes.md`](docs/fase7/medicoes.md).

## Decisões e histórias técnicas

- **GitHub Actions × Airflow**: 1 execução por dia não justifica um host 24/7; cron + `workflow_dispatch` para backfill. [ADR-001](docs/adr/ADR-001-stack.md), [orquestração](docs/fase5/orquestracao.md)
- **Estado na Release**: bronze, silver e gold vivem como assets da Release `data-latest`, trocados com upload `.novo` e só então renomeados; o `last_run.json` é commitado como prova do run. [orquestração](docs/fase5/orquestracao.md)
- **Bronze bruto + ajuste depois**: o bronze guarda preço sem ajuste, proventos e splits; o ajustado é calculado no silver/gold e provento novo rebaixa o histórico do ticker. [ADR-001](docs/adr/ADR-001-stack.md)
- **Yahoo × calendário**: 54 linhas-fantasma da B3 (feriados de 2017/2018 com volume 0) descartadas por seed, e 20/11/2020, que teve pregão mas o Yahoo não tem. [calendário](docs/fase4/calendario.md)
- **RSI de Wilder e ddof do Bollinger**: o RSI passou de média simples para Wilder (alpha = 1/14); o Bollinger usa desvio amostral (ddof=1) de propósito, conferido contra a lib `ta`. [CHANGELOG](CHANGELOG.md), [`tests/test_indicadores_referencia.py`](tests/test_indicadores_referencia.py)
- **Alerta real**: a Issue #8 apontou saltos de preço; a triagem com fonte confirmou 6 como eventos reais (viraram seed, entre eles a NVDA +31,5% em 23/11/2026, volta do CEO) e sobraram 3 sem fonte (MGLU3, 2015–2016). [alertas](docs/fase6/alertas.md), [`eventos_conhecidos.csv`](dbt/seeds/eventos_conhecidos.csv)
- **"OK" que escondia buraco**: em 08/12 e 12/12 o run da madrugada trouxe o último pregão só dos EUA, sem os 6 tickers da B3, e saiu com status ok. Agora o pipeline confere cada ticker contra o calendário de pregão, registra `pregao_incompleto`, abre alerta e reexecuta no mesmo dia, sem descartar o que chegou (#23). [orquestração](docs/fase5/orquestracao.md#9-detecção-de-pregão-incompleto)

## Como rodar local

App (o mesmo `requirements.txt` do Streamlit Cloud):

```bash
pip install -r requirements.txt
streamlit run dashboard.py
# opcional: ler outro gold (URL ou pasta local)
GOLD_BASE_URL=data/gold streamlit run dashboard.py
```

Pipeline e dbt:

```bash
pip install -r requirements-pipeline.txt -r requirements-dev.txt
pip install -e .
python -m stock_pipeline.pipeline.cli --data-dir data orquestrar --modo diario
python -m pytest -q
```

Para rodar o dbt sem rede, sobre um silver sintético, siga o job `dbt` de [`.github/workflows/ci.yml`](.github/workflows/ci.yml) (`scripts/gerar_silver_amostra.py` → `dbt build` → `scripts/exportar_gold.py`).

## Estrutura do repo

```
dashboard.py              app Streamlit (lê o gold; fallback yfinance)
src/stock_pipeline/       indicadores, gráficos, leitura do gold
src/stock_pipeline/pipeline/  bronze, silver, orquestração, alertas
dbt/                      modelos staging → intermediate → gold, seeds e testes
scripts/                  export do gold, alertas, amostra sintética
tests/                    pytest (inclui o app via streamlit AppTest)
docs/                     ADR e medições de cada fase
status/last_run.json      resultado do último run (commitado pelo bot)
```

## Limitações

- `yfinance` não é API oficial: pode mudar ou falhar sem aviso (se uma etapa do pipeline cair, ele abre Issue).
- Dados até o último pregão fechado; não é tempo real nem intraday.
- O cron do GitHub Actions costuma atrasar (já atrasou ~10 h); há 3 disparos diários com verificação de "já rodou hoje" e opção de [gatilho externo](docs/fase5/gatilho-externo.md).

## Licença

Copyright © 2026 por Davi Ramos Ferreira. Todos os direitos reservados.
