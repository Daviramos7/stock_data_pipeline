"""Fase 5: orquestrador. Sem rede e sem dbt: as etapas são fakes injetados."""
import json
from datetime import UTC, date, datetime

import pytest

# O orquestrador importa o gold, que depende do duckdb (requirements-pipeline.txt).
# O job "smoke" do CI usa só o ambiente do app e pula este arquivo; o job "dbt" roda ele.
pytest.importorskip("duckdb", reason="requer requirements-pipeline.txt (roda no job dbt do CI)")

from stock_pipeline.pipeline import cli
from stock_pipeline.pipeline.orquestrar import (
    FalhaEtapa,
    caminho_last_run,
    caminho_publicar,
    caminho_warehouse,
    contar_dbt,
    export_padrao,
    janela,
    orquestrar,
    verificar_pregao_incompleto,
)

HOJE = date(2026, 11, 23)  # segunda
AGORA = datetime(2026, 11, 23, 9, 17, 5, tzinfo=UTC)
ENV_ACTIONS = {"GITHUB_SHA": "abc123", "GITHUB_REPOSITORY": "dono/repo",
               "GITHUB_RUN_ID": "42", "GITHUB_SERVER_URL": "https://github.com"}
CAMPOS = {"iniciado_em_utc", "iniciado_em_brt", "modo", "status", "etapa_falhou", "erro",
          "linhas_silver", "linhas_fato", "tickers_ok", "tickers_falha", "pregao_incompleto",
          "dbt", "commit_sha", "run_url", "inicio", "fim_exclusivo", "duracao_s"}


def ingestao_ok(ctx):
    ctx.resultado.update(tickers_ok=["AAA.SA", "BBB"], tickers_falha={}, linhas_silver=100)


def dbt_ok(ctx):
    ctx.resultado["dbt"] = {"pass": 35, "warn": 1, "error": 0, "skip": 0}


def export_ok(ctx):
    ctx.resultado["linhas_fato"] = 98


def falha(ctx):
    raise FalhaEtapa("quebrou (fake)")


def rodar(base, **etapas):
    padrao = {"ingestao": ingestao_ok, "dbt": dbt_ok, "export": export_ok}
    return orquestrar(base, modo="diario", hoje=HOJE, agora=lambda: AGORA, env=ENV_ACTIONS,
                      **{**padrao, **etapas})


def test_sucesso_cria_publicar_e_last_run(tmp_path):
    r = rodar(tmp_path)
    assert r["status"] == "ok" and r["etapa_falhou"] is None
    assert caminho_publicar(tmp_path).exists()
    gravado = json.loads(caminho_last_run(tmp_path).read_text(encoding="utf-8"))
    assert CAMPOS <= set(gravado)
    assert gravado["linhas_silver"] == 100 and gravado["linhas_fato"] == 98
    assert gravado["tickers_ok"] == ["AAA.SA", "BBB"] and gravado["tickers_falha"] == {}
    assert gravado["dbt"] == {"pass": 35, "warn": 1, "error": 0, "skip": 0}
    assert gravado["iniciado_em_utc"] == "2026-11-23T09:17:05+00:00"
    assert gravado["iniciado_em_brt"] == "2026-11-23T06:17:05-03:00"
    assert gravado["commit_sha"] == "abc123"
    assert gravado["run_url"] == "https://github.com/dono/repo/actions/runs/42"
    assert set(gravado["duracao_s"]) == {"ingestao", "dbt", "export", "total"}


@pytest.mark.parametrize("etapa", ["ingestao", "dbt", "export"])
def test_falha_em_qualquer_etapa_nao_publica(tmp_path, etapa):
    chamadas = []

    def marca(nome, fn):
        def _fn(ctx):
            chamadas.append(nome)
            fn(ctx)
        return _fn

    etapas = {"ingestao": marca("ingestao", ingestao_ok), "dbt": marca("dbt", dbt_ok),
              "export": marca("export", export_ok)}
    etapas[etapa] = marca(etapa, falha)
    r = rodar(tmp_path, **etapas)

    assert r["status"] == "falha" and r["etapa_falhou"] == etapa
    assert "quebrou (fake)" in r["erro"]
    assert not caminho_publicar(tmp_path).exists()
    assert json.loads(caminho_last_run(tmp_path).read_text(encoding="utf-8"))["status"] == "falha"
    assert chamadas[-1] == etapa  # para na etapa que falhou
    assert chamadas == ["ingestao", "dbt", "export"][:len(chamadas)]


def test_publicar_velho_e_apagado_quando_falha(tmp_path):
    rodar(tmp_path)
    assert caminho_publicar(tmp_path).exists()
    rodar(tmp_path, dbt=falha)
    assert not caminho_publicar(tmp_path).exists()


def test_excecao_inesperada_tambem_conta_como_falha(tmp_path):
    def explode(ctx):
        raise KeyError("coluna")

    r = rodar(tmp_path, export=explode)
    assert r["status"] == "falha" and r["etapa_falhou"] == "export"
    assert r["erro"].startswith("KeyError")


def test_sem_env_do_actions_campos_ficam_nulos(tmp_path):
    r = orquestrar(tmp_path, modo="diario", hoje=HOJE, agora=lambda: AGORA, env={},
                   ingestao=ingestao_ok, dbt=dbt_ok, export=export_ok)
    assert r["commit_sha"] is None and r["run_url"] is None


def test_ingestao_padrao_falha_com_ticker_falho(tmp_path, monkeypatch):
    def executar_fake(base, **kw):
        return {"tickers_ok": ["BBB"], "tickers_falha": {"AAA.SA": "retorno vazio"},
                "falhas_rebaixa": {}, "linhas_silver": 10}

    monkeypatch.setattr(cli, "executar", executar_fake)
    r = orquestrar(tmp_path, modo="diario", hoje=HOJE, agora=lambda: AGORA, env={},
                   dbt=dbt_ok, export=export_ok)
    assert r["status"] == "falha" and r["etapa_falhou"] == "ingestao"
    assert r["tickers_falha"] == {"AAA.SA": "retorno vazio"} and r["linhas_silver"] == 10
    assert not caminho_publicar(tmp_path).exists()


def test_janela():
    assert janela("diario", HOJE, None, None) == (date(2026, 11, 16), HOJE)
    assert janela("backfill", HOJE, None, None) == (date(2015, 1, 1), HOJE)
    assert janela("backfill", HOJE, date(2020, 1, 1), date(2020, 1, 31)) == (
        date(2020, 1, 1), date(2020, 2, 1))
    with pytest.raises(ValueError):
        janela("semanal", HOJE, None, None)


def test_contar_dbt(tmp_path):
    rr = tmp_path / "run_results.json"
    status = ["pass", "success", "success", "warn", "error", "fail", "skipped"]
    rr.write_text(json.dumps({"results": [{"status": s} for s in status]}), encoding="utf-8")
    assert contar_dbt(rr) == {"pass": 3, "warn": 1, "error": 2, "skip": 1}


def test_cli_orquestrar_exit_code(tmp_path, monkeypatch):
    import stock_pipeline.pipeline.orquestrar as mod

    def fake(base, *, modo, inicio, fim):
        assert (modo, inicio, fim) == ("backfill", date(2015, 1, 1), date(2015, 1, 31))
        return {"status": estado}

    monkeypatch.setattr(mod, "orquestrar", fake)
    argv = ["--data-dir", str(tmp_path), "orquestrar", "--modo", "backfill",
            "--inicio", "2015-01-01", "--fim", "2015-01-31"]
    estado = "ok"
    assert cli.main(argv) == 0
    estado = "falha"
    assert cli.main(argv) == 1


def test_linhas_silver_lidas_do_arquivo_quando_a_ingestao_cai_antes(tmp_path):
    import pandas as pd

    from stock_pipeline.pipeline.silver import caminho_silver

    caminho_silver(tmp_path).parent.mkdir(parents=True)
    pd.DataFrame({"x": range(7)}).to_parquet(caminho_silver(tmp_path))
    r = rodar(tmp_path, ingestao=falha)
    assert r["status"] == "falha" and r["linhas_silver"] == 7


def test_cli_simular_falha_cai_na_ingestao_sem_publicar(tmp_path, monkeypatch):
    import stock_pipeline.pipeline.orquestrar as mod

    def nao_pode(ctx):
        raise AssertionError("com --simular-falha o dbt/export não podem rodar")

    monkeypatch.setattr(mod, "dbt_padrao", nao_pode)
    monkeypatch.setattr(mod, "export_padrao", nao_pode)
    monkeypatch.setattr(mod.orquestrar, "__kwdefaults__",
                        {**mod.orquestrar.__kwdefaults__, "dbt": nao_pode, "export": nao_pode})
    argv = ["--data-dir", str(tmp_path), "orquestrar", "--modo", "diario", "--simular-falha"]
    assert cli.main(argv) == 1
    gravado = json.loads(caminho_last_run(tmp_path).read_text(encoding="utf-8"))
    assert gravado["status"] == "falha" and gravado["etapa_falhou"] == "ingestao"
    assert "simulada" in gravado["erro"]
    assert not caminho_publicar(tmp_path).exists()


def test_orquestrar_deriva_hoje_em_brt_na_virada_utc(tmp_path):
    # 26/11 01:30 UTC = 25/11 22:30 BRT -> hoje em BRT deve ser 25/11
    agora_virada = datetime(2026, 11, 26, 1, 30, tzinfo=UTC)
    r = orquestrar(tmp_path, modo="diario", agora=lambda: agora_virada, env={},
                   ingestao=ingestao_ok, dbt=dbt_ok, export=export_ok)
    assert r["status"] == "ok"
    assert r["fim_exclusivo"] == "2026-11-25"
    assert r["inicio"] == "2026-11-18"


def test_dbt_padrao_passa_vars_hoje_brt(tmp_path, monkeypatch):
    import types

    import stock_pipeline.pipeline.orquestrar as mod

    chamadas = []

    def fake_run(cmd, **kwargs):
        chamadas.append(cmd)
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(mod, "_executavel_dbt", lambda: "dbt")
    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    ctx = mod.Contexto(
        base=tmp_path, modo="diario",
        inicio=date(2026, 11, 18), fim_exclusivo=date(2026, 11, 25),
        hoje=date(2026, 11, 25),
    )
    mod.dbt_padrao(ctx)
    assert len(chamadas) == 1
    cmd = chamadas[0]
    i = cmd.index("--vars")
    assert cmd[i + 1] == "{hoje: '2026-11-25'}"


TICKERS_B3 = ["BBAS3.SA", "ITUB4.SA", "MGLU3.SA", "PETR4.SA", "VALE3.SA", "WEGE3.SA"]
TICKERS_EUA = ["AAPL", "GOOGL", "MSFT", "NVDA"]
ATIVOS_PADRAO = [(t, "B3") for t in TICKERS_B3] + [(t, "NYSE-NASDAQ") for t in TICKERS_EUA]


def _criar_warehouse(caminho, ativos, calendario, fato, excecoes=()):
    import duckdb

    caminho.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(caminho)) as con:
        con.execute("create table dim_ativo (ticker varchar, bolsa varchar)")
        con.execute("create table dim_calendario (bolsa varchar, data date, eh_pregao boolean)")
        con.execute("create table fato_cotacao_diaria (ticker varchar, data date)")
        con.execute("create table excecoes_fonte (bolsa varchar, data date, tipo varchar)")
        if ativos:
            con.executemany("insert into dim_ativo values (?, ?)", ativos)
        if calendario:
            con.executemany("insert into dim_calendario values (?, ?, ?)", calendario)
        if fato:
            con.executemany("insert into fato_cotacao_diaria values (?, ?)", fato)
        if excecoes:
            con.executemany("insert into excecoes_fonte values (?, ?, ?)", excecoes)


def test_pregao_incompleto_tudo_completo_retorna_vazio_e_exporta(tmp_path):
    calendario = [
        ("B3", date(2026, 12, 4), True),
        ("B3", date(2026, 12, 7), True),
        ("NYSE-NASDAQ", date(2026, 12, 4), True),
        ("NYSE-NASDAQ", date(2026, 12, 7), True),
    ]
    fato = [(t, date(2026, 12, 7)) for t, _ in ATIVOS_PADRAO]

    def dbt_com_warehouse(ctx):
        dbt_ok(ctx)
        _criar_warehouse(caminho_warehouse(ctx.base), ATIVOS_PADRAO, calendario, fato)

    r = orquestrar(
        tmp_path, modo="diario", hoje=date(2026, 12, 8), agora=lambda: AGORA, env=ENV_ACTIONS,
        ingestao=ingestao_ok, dbt=dbt_com_warehouse, export=export_padrao,
    )
    assert r["status"] == "ok"
    assert r["pregao_incompleto"] == {}
    assert caminho_publicar(tmp_path).exists()
    gravado = json.loads(caminho_last_run(tmp_path).read_text(encoding="utf-8"))
    assert gravado["pregao_incompleto"] == {}


def test_pregao_incompleto_seis_da_b3_sem_pregao_mantem_ok_e_publica(tmp_path):
    calendario = [
        ("B3", date(2026, 12, 4), True),
        ("B3", date(2026, 12, 7), True),
        ("NYSE-NASDAQ", date(2026, 12, 4), True),
        ("NYSE-NASDAQ", date(2026, 12, 7), True),
    ]
    fato = (
        [(t, date(2026, 12, 4)) for t in TICKERS_B3]
        + [(t, date(2026, 12, 7)) for t in TICKERS_EUA]
    )

    def dbt_com_warehouse(ctx):
        dbt_ok(ctx)
        _criar_warehouse(caminho_warehouse(ctx.base), ATIVOS_PADRAO, calendario, fato)

    r = orquestrar(
        tmp_path, modo="diario", hoje=date(2026, 12, 8), agora=lambda: AGORA, env=ENV_ACTIONS,
        ingestao=ingestao_ok, dbt=dbt_com_warehouse, export=export_ok,
    )
    assert r["status"] == "ok"
    assert caminho_publicar(tmp_path).exists()
    assert r["pregao_incompleto"] == {t: "2026-12-07" for t in TICKERS_B3}


@pytest.mark.parametrize(
    ("feriado_bolsa", "pregao_b3", "pregao_eua", "fim_exclusivo"),
    [
        # Feriado só na B3 (20/11): B3 espera 19/11, EUA espera 20/11
        ("B3", date(2026, 11, 19), date(2026, 11, 20), date(2026, 11, 21)),
        # Feriado só nos EUA (26/11): B3 espera 26/11, EUA espera 25/11
        ("NYSE-NASDAQ", date(2026, 11, 26), date(2026, 11, 25), date(2026, 11, 27)),
    ],
)
def test_feriado_so_numa_bolsa_nao_acusa_pregao_incompleto(
    tmp_path, feriado_bolsa, pregao_b3, pregao_eua, fim_exclusivo
):
    dia_feriado = max(pregao_b3, pregao_eua)
    dia_anterior = min(pregao_b3, pregao_eua)
    calendario = [
        ("B3", dia_anterior, True),
        ("B3", dia_feriado, feriado_bolsa != "B3"),
        ("NYSE-NASDAQ", dia_anterior, True),
        ("NYSE-NASDAQ", dia_feriado, feriado_bolsa != "NYSE-NASDAQ"),
    ]
    fato = [(t, pregao_b3) for t in TICKERS_B3] + [(t, pregao_eua) for t in TICKERS_EUA]
    db = caminho_warehouse(tmp_path)
    _criar_warehouse(db, ATIVOS_PADRAO, calendario, fato)
    assert verificar_pregao_incompleto(db, fim_exclusivo) == {}


def test_erro_no_calculo_de_pregao_incompleto_loga_e_grava_null_sem_derrubar(tmp_path, caplog):
    import duckdb

    def dbt_warehouse_vazio(ctx):
        dbt_ok(ctx)
        # DuckDB sem tabelas: a consulta de pregão incompleto falha
        with duckdb.connect(str(caminho_warehouse(ctx.base))):
            pass

    with caplog.at_level("ERROR"):
        r = rodar(tmp_path, dbt=dbt_warehouse_vazio)
    assert r["status"] == "ok"
    assert r["pregao_incompleto"] is None
    assert caminho_publicar(tmp_path).exists()
    assert any("pregão incompleto" in rec.message for rec in caplog.records)


def test_dbt_falha_nao_calcula_pregao_incompleto(tmp_path):
    calendario = [("B3", date(2026, 11, 20), True)]
    _criar_warehouse(caminho_warehouse(tmp_path), [("PETR4.SA", "B3")], calendario, [])
    r = rodar(tmp_path, dbt=falha)
    assert r["status"] == "falha"
    assert r["pregao_incompleto"] is None


CALENDARIO_4_E_7 = [
    ("B3", date(2026, 12, 4), True),
    ("B3", date(2026, 12, 7), True),
    ("NYSE-NASDAQ", date(2026, 12, 4), True),
    ("NYSE-NASDAQ", date(2026, 12, 7), True),
]


def test_pregao_ausente_na_fonte_nao_acusa_e_espera_o_pregao_anterior(tmp_path):
    # 07/12 é pregão da B3 que o Yahoo reconhecidamente não tem: a B3 passa a esperar 04/12.
    fato = (
        [(t, date(2026, 12, 4)) for t in TICKERS_B3]
        + [(t, date(2026, 12, 7)) for t in TICKERS_EUA]
    )
    excecoes = [("B3", date(2026, 12, 7), "pregao_ausente_na_fonte")]
    db = caminho_warehouse(tmp_path)
    _criar_warehouse(db, ATIVOS_PADRAO, CALENDARIO_4_E_7, fato, excecoes)
    assert verificar_pregao_incompleto(db, date(2026, 12, 8)) == {}


def test_pregao_ausente_na_fonte_ainda_cobra_o_pregao_anterior(tmp_path):
    # Com 07/12 ausente na fonte, quem também não tem 04/12 continua incompleto (em 04/12).
    fato = (
        [(t, date(2026, 12, 4)) for t in TICKERS_B3 if t != "PETR4.SA"]
        + [(t, date(2026, 12, 7)) for t in TICKERS_EUA]
    )
    excecoes = [("B3", date(2026, 12, 7), "pregao_ausente_na_fonte")]
    db = caminho_warehouse(tmp_path)
    _criar_warehouse(db, ATIVOS_PADRAO, CALENDARIO_4_E_7, fato, excecoes)
    assert verificar_pregao_incompleto(db, date(2026, 12, 8)) == {"PETR4.SA": "2026-12-04"}


@pytest.mark.parametrize(
    "excecao",
    [
        ("B3", date(2026, 12, 7), "linha_fantasma"),  # outro tipo não muda nada
        ("NYSE-NASDAQ", date(2026, 12, 7), "pregao_ausente_na_fonte"),  # outra bolsa
    ],
)
def test_excecao_de_outro_tipo_ou_bolsa_nao_esconde_pregao_incompleto(tmp_path, excecao):
    fato = (
        [(t, date(2026, 12, 4)) for t in TICKERS_B3]
        + [(t, d) for t in TICKERS_EUA for d in (date(2026, 12, 4), date(2026, 12, 7))]
    )
    db = caminho_warehouse(tmp_path)
    _criar_warehouse(db, ATIVOS_PADRAO, CALENDARIO_4_E_7, fato, [excecao])
    assert verificar_pregao_incompleto(db, date(2026, 12, 8)) == {
        t: "2026-12-07" for t in TICKERS_B3
    }
