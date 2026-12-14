"""leitura_gold: formato, filtro de datas, ticker inexistente, gold quebrado (sem rede)."""
import urllib.error
from datetime import date

import numpy as np
import pandas as pd
import pytest
from gold_fixture import LAST_RUN, escrever_gold, montar_dim_calendario, montar_fato

from stock_pipeline import leitura_gold
from stock_pipeline.indicators import processar_indicadores
from stock_pipeline.leitura_gold import (
    COLUNAS_APP,
    LIMITE_ATRASO_PREGOES,
    GoldIndisponivel,
    carregar_calendario,
    carregar_gold,
    pregoes_atrasados,
    serie_do_ticker,
    ultima_data_por_bolsa,
)


@pytest.fixture(scope="module")
def gold_dir(tmp_path_factory):
    return escrever_gold(tmp_path_factory.mktemp("gold"))


@pytest.fixture(scope="module")
def gold(gold_dir):
    return carregar_gold(str(gold_dir))


def test_carrega_fato_e_last_run(gold):
    fato, last_run = gold
    assert len(fato) == 10 * 300
    assert pd.api.types.is_datetime64_any_dtype(fato["data"])
    assert last_run == LAST_RUN


def test_env_gold_base_url(gold_dir, monkeypatch):
    monkeypatch.setenv("GOLD_BASE_URL", str(gold_dir))
    assert leitura_gold.base_url() == str(gold_dir)
    fato, _ = carregar_gold()
    assert len(fato) == 3000


def test_default_e_a_release(monkeypatch):
    monkeypatch.delenv("GOLD_BASE_URL", raising=False)
    assert leitura_gold.base_url().endswith("/releases/download/data-latest")


def test_formato_igual_ao_app(gold):
    fato, _ = gold
    s = serie_do_ticker(fato, "PETR4.SA", "2026-01-01", "2026-11-30")
    assert list(s.columns) == COLUNAS_APP
    # mesmas colunas, na mesma ordem, que o caminho antigo (baixar_cotacoes + processar_indicadores)
    antigo, _ = processar_indicadores(s[["data", "abertura", "maxima", "minima", "fechamento", "volume"]])
    assert list(antigo.columns) == COLUNAS_APP
    assert pd.api.types.is_datetime64_any_dtype(s["data"])
    assert s["data"].is_monotonic_increasing


def test_usa_preco_ajustado(gold):
    fato, _ = gold
    s = serie_do_ticker(fato, "AAPL", "2000-01-01", "2030-01-01")
    linhas = fato[fato["ticker"] == "AAPL"].sort_values("data")
    np.testing.assert_allclose(s["fechamento"], linhas["adj_close"])
    np.testing.assert_allclose(s["abertura"], linhas["open_ajustado"])
    assert not np.allclose(s["fechamento"], linhas["close"])


def test_filtro_de_datas_e_indicadores_do_historico(gold):
    fato, _ = gold
    s = serie_do_ticker(fato, "PETR4.SA", "2026-10-01", "2026-10-31")
    assert s["data"].min() >= pd.Timestamp("2026-10-01")
    assert s["data"].max() <= pd.Timestamp("2026-10-31")
    assert len(s) == len(pd.bdate_range("2026-10-01", "2026-10-31"))
    # janela curta, mas SMA_50/RSI já vêm preenchidos (calculados no histórico inteiro)
    assert s[["SMA_50", "RSI", "Volatilidade_Anual"]].notna().all().all()


def test_filtro_inclui_extremos(gold):
    fato, _ = gold
    s = serie_do_ticker(fato, "AAPL", "2026-11-20", "2026-11-20")
    assert list(s["data"]) == [pd.Timestamp("2026-11-20")]


def test_ticker_inexistente_vazio(gold):
    fato, _ = gold
    s = serie_do_ticker(fato, "XXXX3.SA", "2026-01-01", "2026-11-30")
    assert s.empty
    assert list(s.columns) == COLUNAS_APP


def test_ultima_data_por_bolsa(gold):
    fato, _ = gold
    assert ultima_data_por_bolsa(fato) == {
        "B3": pd.Timestamp("2026-11-19"), "NYSE-NASDAQ": pd.Timestamp("2026-11-20")
    }


def test_colunas_faltando_no_fato(tmp_path):
    escrever_gold(tmp_path, fato=montar_fato().drop(columns=["rsi_14"]))
    with pytest.raises(GoldIndisponivel, match="rsi_14"):
        carregar_gold(str(tmp_path))


def test_carrega_sem_dim_ativo(tmp_path):
    escrever_gold(tmp_path)
    (tmp_path / "dim_ativo.parquet").rename(tmp_path / "dim_ativo.parquet.ignorado")
    fato, last_run = carregar_gold(str(tmp_path))
    assert len(fato) == 3000
    assert last_run == LAST_RUN


def test_parquet_corrompido(tmp_path):
    escrever_gold(tmp_path)
    (tmp_path / "fato_cotacao_diaria.parquet").write_bytes(b"isso nao e parquet")
    with pytest.raises(GoldIndisponivel):
        carregar_gold(str(tmp_path))


def test_pasta_inexistente(tmp_path):
    with pytest.raises(GoldIndisponivel):
        carregar_gold(str(tmp_path / "nao_existe"))


def test_last_run_ausente_nao_derruba(tmp_path):
    escrever_gold(tmp_path, last_run=None)
    fato, last_run = carregar_gold(str(tmp_path))
    assert last_run == {} and not fato.empty


def test_http_tenta_duas_vezes_com_timeout(monkeypatch):
    chamadas = []

    def falso_urlopen(req, timeout):
        chamadas.append((req.full_url, timeout))
        raise urllib.error.URLError("sem rede")

    monkeypatch.setattr(leitura_gold.urllib.request, "urlopen", falso_urlopen)
    monkeypatch.setattr(leitura_gold, "ESPERA_ENTRE_TENTATIVAS_S", 0)
    with pytest.raises(GoldIndisponivel, match="2 tentativas"):
        carregar_gold("https://exemplo.invalido/data-latest")
    assert chamadas == [("https://exemplo.invalido/data-latest/fato_cotacao_diaria.parquet", 10)] * 2


def test_http_segunda_tentativa_salva(monkeypatch, gold_dir):
    estado = {"n": 0}

    class Resp:
        def __init__(self, dados):
            self.dados = dados

        def read(self):
            return self.dados

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def falso_urlopen(req, timeout):
        estado["n"] += 1
        if estado["n"] == 1:
            raise TimeoutError("lento")
        nome = req.full_url.rsplit("/", 1)[1]
        return Resp((gold_dir / nome).read_bytes())

    monkeypatch.setattr(leitura_gold.urllib.request, "urlopen", falso_urlopen)
    monkeypatch.setattr(leitura_gold, "ESPERA_ENTRE_TENTATIVAS_S", 0)
    fato, last_run = carregar_gold("https://exemplo.invalido/data-latest")
    assert len(fato) == 3000 and last_run == LAST_RUN


def test_carregar_calendario_valido(gold_dir):
    cal = carregar_calendario(str(gold_dir))
    assert cal is not None
    assert {"bolsa", "data", "eh_pregao"} <= set(cal.columns)
    assert pd.api.types.is_datetime64_any_dtype(cal["data"])


def test_carregar_calendario_ausente_devolve_none(tmp_path):
    escrever_gold(tmp_path, dim_calendario=None)
    assert carregar_calendario(str(tmp_path)) is None


def test_carregar_calendario_corrompido_ou_sem_coluna_devolve_none(tmp_path):
    escrever_gold(tmp_path)
    (tmp_path / "dim_calendario.parquet").write_bytes(b"corrompido")
    assert carregar_calendario(str(tmp_path)) is None

    escrever_gold(tmp_path, dim_calendario=montar_dim_calendario().drop(columns=["eh_pregao"]))
    assert carregar_calendario(str(tmp_path)) is None


def test_pregoes_atrasados_sem_atraso_e_hoje_nao_conta():
    cal = montar_dim_calendario("2026-11-16", "2026-11-30")
    # ultima quinta 19/11, hoje sexta 20/11 (pregão na NYSE): hoje não conta -> 0
    assert pregoes_atrasados(cal, "NYSE-NASDAQ", date(2026, 11, 19), date(2026, 11, 20)) == 0


def test_pregoes_atrasados_um_pregao_abaixo_do_limite():
    cal = montar_dim_calendario("2026-11-16", "2026-11-30")
    # ultima sexta 20/11, hoje terça 24/11 -> só segunda 23/11 conta -> 1 (sem aviso)
    atraso = pregoes_atrasados(cal, "NYSE-NASDAQ", date(2026, 11, 20), date(2026, 11, 24))
    assert atraso == 1
    assert atraso < LIMITE_ATRASO_PREGOES


def test_pregoes_atrasados_dois_pregoes_atinge_limite():
    cal = montar_dim_calendario("2026-11-16", "2026-11-30")
    # ultima sexta 20/11, hoje quarta 25/11 -> seg 23 e ter 24 -> 2 (aviso)
    atraso = pregoes_atrasados(cal, "NYSE-NASDAQ", date(2026, 11, 20), date(2026, 11, 25))
    assert atraso == 2
    assert atraso >= LIMITE_ATRASO_PREGOES


def test_pregoes_atrasados_fim_de_semana_nao_conta():
    cal = montar_dim_calendario("2026-11-16", "2026-11-30")
    # sexta 20/11 até segunda 23/11: sáb 21 e dom 22 não contam, seg 23 (hoje) não conta -> 0
    assert pregoes_atrasados(cal, "NYSE-NASDAQ", date(2026, 11, 20), date(2026, 11, 23)) == 0


def test_pregoes_atrasados_feriado_nao_conta():
    cal = montar_dim_calendario("2026-11-16", "2026-11-30")
    # B3: sexta 20/11 é feriado (eh_pregao=False); sáb 21 e dom 22 idem -> 0 na segunda 23/11
    assert pregoes_atrasados(cal, "B3", date(2026, 11, 19), date(2026, 11, 23)) == 0
    # Na terça 24/11, só segunda 23/11 conta -> 1
    assert pregoes_atrasados(cal, "B3", date(2026, 11, 19), date(2026, 11, 24)) == 1
    # NYSE-NASDAQ: quinta 26/11 é Thanksgiving (eh_pregao=False); de 24/11 até 27/11 só 25/11 conta
    assert pregoes_atrasados(cal, "NYSE-NASDAQ", date(2026, 11, 24), date(2026, 11, 27)) == 1


def test_pregoes_atrasados_hoje_igual_ou_anterior_a_ultima():
    cal = montar_dim_calendario("2026-11-16", "2026-11-30")
    assert pregoes_atrasados(cal, "B3", date(2026, 11, 19), date(2026, 11, 19)) == 0
    assert pregoes_atrasados(cal, "B3", date(2026, 11, 23), date(2026, 11, 19)) == 0


def test_pregoes_atrasados_aceita_timestamp_e_separa_bolsa():
    cal = montar_dim_calendario("2026-11-16", "2026-11-30")
    # 20/11 é pregão na NYSE-NASDAQ mas feriado na B3
    assert pregoes_atrasados(cal, "B3", pd.Timestamp("2026-11-19"), date(2026, 11, 23)) == 0
    assert pregoes_atrasados(cal, "NYSE-NASDAQ", pd.Timestamp("2026-11-19"), date(2026, 11, 23)) == 1


URL = "https://x/actions/runs/9"


@pytest.mark.parametrize("valor", [None, {}, "lixo"])
def test_aviso_pregao_incompleto_sem_falta(valor):
    assert leitura_gold.aviso_pregao_incompleto({"pregao_incompleto": valor}) is None


def test_aviso_pregao_incompleto_campo_ausente_ou_sem_last_run():
    assert leitura_gold.aviso_pregao_incompleto({"status": "ok"}) is None
    assert leitura_gold.aviso_pregao_incompleto({}) is None
    assert leitura_gold.aviso_pregao_incompleto(None) is None


def test_aviso_pregao_incompleto_lista_tickers_por_pregao():
    lr = {"run_url": URL, "pregao_incompleto": {
        "VALE3.SA": "2026-12-11", "PETR4.SA": "2026-12-11", "AAPL": "2026-12-10"}}
    assert leitura_gold.aviso_pregao_incompleto(lr) == (
        "O último run não trouxe todos os pregões: falta 10/12/2026 de AAPL; "
        "falta 11/12/2026 de PETR4.SA, VALE3.SA. "
        "Para esses ativos, o fechamento mostrado é de um pregão anterior; "
        f"[veja o último run]({URL})."
    )


def test_aviso_pregao_incompleto_sem_run_url():
    lr = {"pregao_incompleto": {"PETR4.SA": "2026-12-11"}}
    assert leitura_gold.aviso_pregao_incompleto(lr).endswith("veja o último run.")
