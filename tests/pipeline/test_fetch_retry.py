"""Retry por ticker e isolamento de cache SQLite em fetch.py (sem rede)."""
import logging
import sqlite3
import sys
import types
from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from conftest import CAMPOS_YF, HOJE, serie

from stock_pipeline.config import TICKER_MAP
from stock_pipeline.pipeline import fetch
from stock_pipeline.pipeline.fetch import FalhaDownload, baixar_bruto

DEZ_TICKERS = list(TICKER_MAP)
INICIO = date(2024, 3, 1)


def _multiindex(dados: dict[str, pd.DataFrame], tickers: list[str], start: str, end: str,
                vazios: set[str] | None = None) -> pd.DataFrame:
    """Monta DataFrame no mesmo formato do yfinance 1.8 (MultiIndex Price/Ticker)."""
    vazios = vazios or set()
    partes = {}
    for t in tickers:
        df = dados[t]
        df = df[(df.index >= pd.Timestamp(start)) & (df.index < pd.Timestamp(end))]
        if t in vazios:
            df = df.iloc[0:0]
        partes[t] = df[CAMPOS_YF]
    largo = pd.concat(partes, axis=1)
    largo.columns = largo.columns.swaplevel(0, 1)
    largo.columns.names = ["Price", "Ticker"]
    return largo.sort_index(axis=1)


@pytest.fixture
def dados_10():
    return {t: serie(t) for t in DEZ_TICKERS}


def test_batch_sem_googl_recupera_na_primeira_tentativa(dados_10, sem_sleep, caplog):
    esperas, sleep = sem_sleep
    chamadas: list[dict] = []

    def fetcher(*, tickers, start, end, **kwargs):
        chamadas.append({"tickers": list(tickers), "start": start, "end": end, **kwargs})
        if len(tickers) > 1:
            return _multiindex(dados_10, tickers, start, end, vazios={"GOOGL"})
        return _multiindex(dados_10, tickers, start, end)

    with caplog.at_level(logging.WARNING, logger=fetch.log.name):
        resultado = baixar_bruto(DEZ_TICKERS, INICIO, HOJE, hoje=HOJE, fetcher=fetcher, sleep=sleep)

    assert set(resultado["ticker"]) == set(DEZ_TICKERS)
    assert len(chamadas) == 2
    assert esperas == []  # desenho: sem espera antes da 1ª tentativa individual
    assert any("GOOGL" in r.message and "1/3" in r.message and "ausente" in r.message
               for r in caplog.records)


def test_googl_operational_error_na_primeira_volta_na_segunda(dados_10, sem_sleep, caplog):
    esperas, sleep = sem_sleep
    chamadas: list[dict] = []
    tentativas_googl = 0

    def fetcher(*, tickers, start, end, **kwargs):
        nonlocal tentativas_googl
        chamadas.append({"tickers": list(tickers), "start": start, "end": end, **kwargs})
        if len(tickers) > 1:
            return _multiindex(dados_10, tickers, start, end, vazios={"GOOGL"})
        tentativas_googl += 1
        if tentativas_googl == 1:
            raise sqlite3.OperationalError("database is locked")
        return _multiindex(dados_10, tickers, start, end)

    with caplog.at_level(logging.WARNING, logger=fetch.log.name):
        resultado = baixar_bruto(DEZ_TICKERS, INICIO, HOJE, hoje=HOJE, fetcher=fetcher, sleep=sleep)

    assert set(resultado["ticker"]) == set(DEZ_TICKERS)
    assert tentativas_googl == 2
    assert esperas == [2]
    mensagens = [r.message for r in caplog.records]
    assert any("GOOGL" in m and "1/3" in m for m in mensagens)
    assert any("GOOGL" in m and "2/3" in m and "OperationalError: database is locked" in m
               for m in mensagens)


def test_googl_vazio_nas_tres_fica_ausente(dados_10, sem_sleep, caplog):
    esperas, sleep = sem_sleep
    chamadas: list[dict] = []
    tentativas_googl = 0

    def fetcher(*, tickers, start, end, **kwargs):
        nonlocal tentativas_googl
        chamadas.append({"tickers": list(tickers), "start": start, "end": end, **kwargs})
        if len(tickers) > 1:
            return _multiindex(dados_10, tickers, start, end, vazios={"GOOGL"})
        tentativas_googl += 1
        if tentativas_googl == 1:
            # Simula DataFrame com linhas todas NaN (comportamento real do yfinance 1.8)
            return pd.DataFrame(float("nan"), index=dados_10["GOOGL"].index[:3], columns=CAMPOS_YF)
        return pd.DataFrame()

    with caplog.at_level(logging.WARNING, logger=fetch.log.name):
        resultado = baixar_bruto(DEZ_TICKERS, INICIO, HOJE, hoje=HOJE, fetcher=fetcher, sleep=sleep)

    presentes = set(resultado["ticker"])
    assert "GOOGL" not in presentes
    assert presentes == set(DEZ_TICKERS) - {"GOOGL"}
    assert esperas == [2, 4]
    assert len(chamadas) == 4  # 1 batch + 3 individuais
    mensagens = [r.message for r in caplog.records]
    assert any("GOOGL" in m and "1/3" in m for m in mensagens)
    assert any("GOOGL" in m and "2/3" in m and "retorno vazio" in m for m in mensagens)
    assert any("GOOGL" in m and "3/3" in m and "retorno vazio" in m for m in mensagens)


def test_dois_tickers_ausentes_cada_um_com_proprio_retry(dados_10, sem_sleep, caplog):
    esperas, sleep = sem_sleep
    chamadas: list[dict] = []
    contagem = {"GOOGL": 0, "NVDA": 0}

    def fetcher(*, tickers, start, end, **kwargs):
        chamadas.append({"tickers": list(tickers), "start": start, "end": end, **kwargs})
        if len(tickers) > 1:
            return _multiindex(dados_10, tickers, start, end, vazios={"GOOGL", "NVDA"})
        t = tickers[0]
        contagem[t] += 1
        if t == "NVDA" and contagem[t] == 1:
            return pd.DataFrame()
        return _multiindex(dados_10, tickers, start, end)

    with caplog.at_level(logging.WARNING, logger=fetch.log.name):
        resultado = baixar_bruto(DEZ_TICKERS, INICIO, HOJE, hoje=HOJE, fetcher=fetcher, sleep=sleep)

    assert set(resultado["ticker"]) == set(DEZ_TICKERS)
    assert contagem == {"GOOGL": 1, "NVDA": 2}
    assert esperas == [2]
    individuais = chamadas[1:]
    assert [c["tickers"] for c in individuais] == [["GOOGL"], ["NVDA"], ["NVDA"]]
    assert all(c["threads"] is False for c in individuais)
    mensagens = [r.message for r in caplog.records]
    assert any("GOOGL" in m for m in mensagens)
    assert any("NVDA" in m for m in mensagens)


def test_batch_completo_nao_faz_chamada_individual(dados_10, sem_sleep, caplog):
    esperas, sleep = sem_sleep
    chamadas: list[dict] = []

    def fetcher(*, tickers, start, end, **kwargs):
        chamadas.append({"tickers": list(tickers), "start": start, "end": end, **kwargs})
        return _multiindex(dados_10, tickers, start, end)

    with caplog.at_level(logging.WARNING, logger=fetch.log.name):
        resultado = baixar_bruto(DEZ_TICKERS, INICIO, HOJE, hoje=HOJE, fetcher=fetcher, sleep=sleep)

    assert set(resultado["ticker"]) == set(DEZ_TICKERS)
    assert len(chamadas) == 1
    assert chamadas[0]["tickers"] == DEZ_TICKERS
    assert chamadas[0]["threads"] is True
    assert esperas == []
    assert caplog.records == []


def test_batch_totalmente_vazio_lanca_falha_download_apos_tres_tentativas(sem_sleep):
    esperas, sleep = sem_sleep
    chamadas: list[dict] = []

    def fetcher(*, tickers, start, end, **kwargs):
        chamadas.append({"tickers": list(tickers), "start": start, "end": end, **kwargs})
        return pd.DataFrame()

    with pytest.raises(FalhaDownload, match="retorno vazio"):
        baixar_bruto(DEZ_TICKERS, INICIO, HOJE, hoje=HOJE, fetcher=fetcher, sleep=sleep)

    assert len(chamadas) == 3
    assert all(c["tickers"] == DEZ_TICKERS and c["threads"] is True for c in chamadas)
    assert esperas == [2, 4]


def test_retry_individual_usa_threads_false_e_um_ticker_por_chamada(dados_10, sem_sleep):
    _, sleep = sem_sleep
    chamadas: list[dict] = []

    def fetcher(*, tickers, start, end, **kwargs):
        chamadas.append({"tickers": list(tickers), "start": start, "end": end, **kwargs})
        if len(tickers) > 1:
            return _multiindex(dados_10, tickers, start, end, vazios={"GOOGL", "AAPL"})
        return _multiindex(dados_10, tickers, start, end)

    baixar_bruto(DEZ_TICKERS, INICIO, HOJE, hoje=HOJE, fetcher=fetcher, sleep=sleep)

    batch, *individuais = chamadas
    assert batch["tickers"] == DEZ_TICKERS
    assert batch["threads"] is True
    assert len(individuais) == 2
    for c in individuais:
        assert len(c["tickers"]) == 1
        assert c["threads"] is False
        assert c["auto_adjust"] is False
        assert c["actions"] is True
        assert c["progress"] is False
        assert c["group_by"] == "column"


def test_cache_yf_isolado_uma_unica_vez_em_pasta_temporaria(monkeypatch):
    monkeypatch.setattr(fetch, "_CACHE_YF_CONFIGURADO", False)
    monkeypatch.setattr(fetch, "_CACHE_YF_DIR", None)

    locais: list[str] = []
    chamadas_download: list[dict] = []

    yf_falso = types.ModuleType("yfinance")
    yf_falso.set_tz_cache_location = locais.append
    yf_falso.download = lambda **kw: (chamadas_download.append(kw), pd.DataFrame())[1]
    monkeypatch.setitem(sys.modules, "yfinance", yf_falso)

    fetch._fetcher_padrao(tickers=["GOOGL"], threads=False)
    fetch._fetcher_padrao(tickers=["AAPL"], threads=False)

    assert len(locais) == 1
    pasta = Path(locais[0])
    assert pasta.is_dir()
    assert pasta.name.startswith("yf-cache-")
    assert len(chamadas_download) == 2


def test_cache_yf_sem_set_tz_cache_location_nao_quebra(monkeypatch):
    monkeypatch.setattr(fetch, "_CACHE_YF_CONFIGURADO", False)
    monkeypatch.setattr(fetch, "_CACHE_YF_DIR", None)

    chamadas_download: list[dict] = []
    yf_falso = types.ModuleType("yfinance")
    yf_falso.download = lambda **kw: (chamadas_download.append(kw), pd.DataFrame())[1]
    monkeypatch.setitem(sys.modules, "yfinance", yf_falso)

    resultado = fetch._fetcher_padrao(tickers=["GOOGL"], threads=False)

    assert resultado.empty
    assert len(chamadas_download) == 1
    assert fetch._CACHE_YF_DIR is None
