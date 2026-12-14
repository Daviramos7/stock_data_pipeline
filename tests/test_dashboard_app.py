"""O dashboard de verdade (streamlit AppTest) lendo um gold de fixture local, sem rede."""
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import streamlit as st
from gold_fixture import LAST_RUN, escrever_gold, montar_fato
from streamlit.testing.v1 import AppTest

from stock_pipeline import leitura_gold
from stock_pipeline.formatting import moeda_do_ticker

APP = str(Path(__file__).resolve().parent.parent / "dashboard.py")
TIMEOUT = 60


@pytest.fixture(scope="module")
def gold_dir(tmp_path_factory):
    return escrever_gold(tmp_path_factory.mktemp("gold_app"))


@pytest.fixture(autouse=True)
def cache_limpo():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


@pytest.fixture
def sem_yfinance(monkeypatch):
    """Qualquer chamada ao yfinance falha o teste: no modo gold ele não pode ser usado."""
    import yfinance

    def proibido(*a, **k):
        raise AssertionError("yfinance não deveria ser chamado com o gold disponível")

    monkeypatch.setattr(yfinance, "download", proibido)


def _textos(elementos):
    return " ".join(e.value for e in elementos)


def _abrir(monkeypatch, base, ticker=None, hoje=date(2026, 11, 22)):
    monkeypatch.setenv("GOLD_BASE_URL", str(base))
    monkeypatch.setattr(leitura_gold, "hoje_brt", lambda: hoje)
    at = AppTest.from_file(APP, default_timeout=TIMEOUT).run()
    if ticker:
        at.sidebar.selectbox[0].select(ticker).run()
    return at


@pytest.mark.parametrize("ticker", ["PETR4.SA", "AAPL"])
def test_abre_com_fonte_gold(monkeypatch, gold_dir, sem_yfinance, ticker):
    at = _abrir(monkeypatch, gold_dir, ticker)
    assert not at.exception, at.exception
    assert not at.error
    assert not at.warning
    assert "gold (pipeline diário)" in _textos(at.sidebar.markdown)
    assert "yfinance ao vivo" not in _textos(at.sidebar.markdown)
    assert len(at.metric) == 4
    # data máxima do seletor = última data do gold daquele ticker
    esperado = date(2026, 11, 19) if ticker.endswith(".SA") else date(2026, 11, 20)
    assert at.sidebar.date_input[1].value == esperado
    assert "Não é recomendação de investimento" in at.caption[0].value


@pytest.mark.parametrize("ticker", ["PETR4.SA", "AAPL"])
def test_kpis_batem_com_o_gold(monkeypatch, gold_dir, sem_yfinance, ticker):
    at = _abrir(monkeypatch, gold_dir, ticker)
    fato = montar_fato()
    linhas = fato[fato["ticker"] == ticker].sort_values("data")
    ult, pen = linhas.iloc[-1], linhas.iloc[-2]

    # KPIs exibidos (strings formatadas) = formato da linha do gold
    metricas = {m.label: m for m in at.metric}
    var = (ult["adj_close"] - pen["adj_close"]) / pen["adj_close"] * 100
    assert metricas[f"Fechamento em {ult['data']:%d/%m/%Y}"].value == f"{moeda_do_ticker(ticker)} {ult['adj_close']:.2f}"
    assert metricas[f"Fechamento em {ult['data']:%d/%m/%Y}"].delta == f"{var:.2f}%"
    assert metricas["RSI (14d)"].value == f"{ult['rsi_14']:.1f}"
    assert metricas["Volatilidade Anual"].value == f"{ult['volatilidade_anual']:.1f}%"
    tendencia = "Alta" if ult["adj_close"] > ult["sma_20"] else "Baixa"
    assert metricas["Tendência (20d)"].value == tendencia

    # Números por trás dos KPIs (tabela da aba "Base de Dados"): rtol 1e-9
    tabela = at.dataframe[0].value
    topo = tabela.iloc[0]  # ordenada da mais recente pra mais antiga
    assert pd.Timestamp(topo["data"]) == pd.Timestamp(ult["data"])
    np.testing.assert_allclose(
        [topo["fechamento"], topo["RSI"], topo["Volatilidade_Anual"], topo["SMA_20"]],
        [ult["adj_close"], ult["rsi_14"], ult["volatilidade_anual"], ult["sma_20"]],
        rtol=1e-9,
    )


def _yf_falso(chamadas):
    def download(ticker, start, end, **kwargs):
        chamadas.append((ticker, start, end, kwargs.get("auto_adjust")))
        datas = pd.bdate_range(start, pd.Timestamp(end) - pd.Timedelta(days=1), name="Date")
        n = len(datas)
        preco = 20 + np.cumsum(np.random.default_rng(7).normal(0, 0.3, n))
        return pd.DataFrame({
            "Open": preco, "High": preco * 1.01, "Low": preco * 0.99,
            "Close": preco, "Volume": np.full(n, 1_000_000),
        }, index=datas)
    return download


def test_gold_invalido_cai_pro_yfinance(monkeypatch, tmp_path):
    import yfinance
    chamadas = []
    monkeypatch.setattr(yfinance, "download", _yf_falso(chamadas))
    at = _abrir(monkeypatch, tmp_path / "gold_que_nao_existe")
    assert not at.exception, at.exception
    assert any("indisponíveis" in w.value for w in at.warning)
    assert "yfinance ao vivo (fallback)" in _textos(at.sidebar.markdown)
    assert "gold (pipeline diário)" not in _textos(at.sidebar.markdown)
    assert len(at.metric) == 4  # app de pé, com os KPIs do caminho antigo
    assert chamadas and chamadas[0][3] is True  # auto_adjust=True, como antes
    assert at.sidebar.date_input[1].value == date(2026, 11, 22)


def test_gold_com_colunas_faltando_tambem_cai(monkeypatch, tmp_path):
    import yfinance
    monkeypatch.setattr(yfinance, "download", _yf_falso([]))
    escrever_gold(tmp_path, fato=montar_fato().drop(columns=["adj_close"]))
    at = _abrir(monkeypatch, tmp_path)
    assert not at.exception, at.exception
    assert any("adj_close" in w.value for w in at.warning)
    assert "yfinance ao vivo (fallback)" in _textos(at.sidebar.markdown)


def test_periodo_curto_mostra_aviso(monkeypatch, gold_dir, sem_yfinance):
    at = _abrir(monkeypatch, gold_dir, "PETR4.SA")
    at.sidebar.date_input[0].set_value(date(2026, 11, 19)).run()
    assert not at.exception, at.exception
    assert any("pelo menos 2 pregões" in w.value for w in at.warning)
    assert len(at.metric) == 0


def test_aviso_de_atraso_com_gold_antigo(monkeypatch, gold_dir, sem_yfinance):
    # Fixture para em 19/11 (B3) e 20/11 (NYSE-NASDAQ); em 30/11 são 5 e 4 pregões sem atualização.
    at = _abrir(monkeypatch, gold_dir, hoje=date(2026, 11, 30))
    assert not at.exception, at.exception
    avisos = [w.value for w in at.warning]
    url = LAST_RUN["run_url"]
    assert avisos == [
        f"Dados da B3 parados desde 19/11/2026 (5 pregões sem atualização). O pipeline pode ter falhado; [veja o último run]({url}).",
        f"Dados da NYSE-NASDAQ parados desde 20/11/2026 (4 pregões sem atualização). O pipeline pode ter falhado; [veja o último run]({url}).",
    ]


def test_aviso_de_atraso_sem_run_url(monkeypatch, tmp_path, sem_yfinance):
    escrever_gold(tmp_path, last_run=None)
    # Em 25/11, ambas as bolsas têm exatamente 2 pregões de atraso (23/11 e 24/11).
    at = _abrir(monkeypatch, tmp_path, hoje=date(2026, 11, 25))
    assert not at.exception, at.exception
    avisos = [w.value for w in at.warning]
    assert avisos == [
        "Dados da B3 parados desde 19/11/2026 (2 pregões sem atualização). O pipeline pode ter falhado; veja o último run.",
        "Dados da NYSE-NASDAQ parados desde 20/11/2026 (2 pregões sem atualização). O pipeline pode ter falhado; veja o último run.",
    ]


@pytest.mark.parametrize("hoje", [date(2026, 11, 22), date(2026, 11, 24)])
def test_gold_em_dia_ou_um_pregao_sem_aviso_de_atraso(monkeypatch, gold_dir, sem_yfinance, hoje):
    # 22/11 -> atraso 0; 24/11 -> atraso 1 (só 23/11): nenhum aviso de atraso.
    at = _abrir(monkeypatch, gold_dir, hoje=hoje)
    assert not at.exception, at.exception
    assert not at.warning


def test_calendario_ausente_nao_quebra_nem_avisa_atraso(monkeypatch, tmp_path, sem_yfinance):
    escrever_gold(tmp_path, dim_calendario=None)
    at = _abrir(monkeypatch, tmp_path, hoje=date(2026, 11, 30))
    assert not at.exception, at.exception
    assert not at.warning
    assert len(at.metric) == 4
    assert "não foi possível checar atraso" in _textos(at.sidebar.caption)


def test_calendario_invalido_nao_quebra_nem_avisa_atraso(monkeypatch, tmp_path, sem_yfinance):
    escrever_gold(tmp_path)
    (tmp_path / "dim_calendario.parquet").write_bytes(b"corrompido")
    at = _abrir(monkeypatch, tmp_path, hoje=date(2026, 11, 30))
    assert not at.exception, at.exception
    assert not at.warning
    assert len(at.metric) == 4


def test_fallback_janela_curta_aquece_indicadores_sem_nan(monkeypatch, tmp_path):
    """No fallback, uma janela curta (ex.: 10 dias corridos) deve aquecer antes e não mostrar NaN."""
    from datetime import timedelta

    import yfinance

    chamadas = []
    monkeypatch.setattr(yfinance, "download", _yf_falso(chamadas))
    at = _abrir(monkeypatch, tmp_path / "gold_inexistente")
    inicio_curto = date(2026, 11, 22) - timedelta(days=10)
    at.sidebar.date_input[0].set_value(inicio_curto).run()

    assert not at.exception, at.exception
    assert len(at.metric) == 4
    metricas = {m.label: m for m in at.metric}
    for label, m in metricas.items():
        assert "nan" not in m.value.lower(), f"{label} exibiu NaN: {m.value}"
    # Com aquecimento antes de inicio_curto, os indicadores vêm calculados (não '—')
    assert metricas["RSI (14d)"].value != "—"
    assert metricas["Volatilidade Anual"].value != "—"
    assert metricas["Tendência (20d)"].value in ("Alta", "Baixa")
    # A última chamada ao yfinance pediu histórico anterior a inicio_curto
    assert chamadas[-1][1] < inicio_curto


def test_gold_ativo_historico_curto_mostra_traco_e_ajuda(monkeypatch, tmp_path, sem_yfinance):
    """Ativo recém-listado no gold (5 pregões): RSI/Vol/Tendência viram '—' com ajuda, nunca NaN ou 'Baixa' falso."""
    fato = montar_fato()
    # Deixa só os 5 primeiros pregões de PETR4.SA (onde RSI, SMA_20 e Volatilidade são NaN)
    petr = fato[fato["ticker"] == "PETR4.SA"].sort_values("data").head(5)
    outros = fato[fato["ticker"] != "PETR4.SA"]
    escrever_gold(tmp_path, fato=pd.concat([petr, outros], ignore_index=True))

    at = _abrir(monkeypatch, tmp_path, "PETR4.SA", hoje=petr["data"].max())
    assert not at.exception, at.exception
    assert len(at.metric) == 4
    metricas = {m.label: m for m in at.metric}
    for label, m in metricas.items():
        assert "nan" not in m.value.lower(), f"{label} exibiu NaN: {m.value}"
    assert metricas["RSI (14d)"].value == "—"
    assert "15 pregões" in (metricas["RSI (14d)"].help or "")
    assert metricas["Volatilidade Anual"].value == "—"
    assert "22 pregões" in (metricas["Volatilidade Anual"].help or "")
    assert metricas["Tendência (20d)"].value == "—"
    assert "20 pregões" in (metricas["Tendência (20d)"].help or "")



def test_card_de_preco_mostra_a_data_do_ultimo_pregao(monkeypatch, gold_dir, sem_yfinance):
    at = _abrir(monkeypatch, gold_dir, "PETR4.SA")
    assert not at.exception, at.exception
    assert at.metric[0].label == "Fechamento em 19/11/2026"


def test_pregao_incompleto_no_last_run_avisa_mesmo_com_um_pregao_de_atraso(
    monkeypatch, tmp_path, sem_yfinance
):
    # 24/11: atraso de 1 pregão pelo calendário (sem aviso), mas o run registrou a falta.
    lr = {**LAST_RUN, "pregao_incompleto": {"PETR4.SA": "2026-11-23"}}
    escrever_gold(tmp_path, last_run=lr)
    at = _abrir(monkeypatch, tmp_path, hoje=date(2026, 11, 24))
    assert not at.exception, at.exception
    avisos = [w.value for w in at.warning]
    assert len(avisos) == 1
    assert "falta 23/11/2026 de PETR4.SA" in avisos[0]


def test_pregao_incompleto_vazio_nao_avisa(monkeypatch, tmp_path, sem_yfinance):
    escrever_gold(tmp_path, last_run={**LAST_RUN, "pregao_incompleto": {}})
    at = _abrir(monkeypatch, tmp_path, hoje=date(2026, 11, 24))
    assert not at.exception, at.exception
    assert not at.warning


def test_pregao_incompleto_avisa_mesmo_sem_calendario(monkeypatch, tmp_path, sem_yfinance):
    lr = {**LAST_RUN, "pregao_incompleto": {"AAPL": "2026-11-23"}}
    escrever_gold(tmp_path, last_run=lr, dim_calendario=None)
    at = _abrir(monkeypatch, tmp_path, hoje=date(2026, 11, 24))
    assert not at.exception, at.exception
    assert any("falta 23/11/2026 de AAPL" in w.value for w in at.warning)


def test_modulo_antigo_em_memoria_e_recarregado_quando_o_codigo_muda(
    monkeypatch, gold_dir, sem_yfinance
):
    # Caso real de 14/12/2026: o Streamlit Cloud puxou a main nova, reexecutou o dashboard.py,
    # mas o processo seguia com o leitura_gold antigo no sys.modules (sem aviso_pregao_incompleto).
    # Os módulos trocados voltam no fim: os outros testes fazem patch nos objetos originais.
    for nome in [n for n in sys.modules if n.split(".")[0] == "stock_pipeline"]:
        monkeypatch.setitem(sys.modules, nome, sys.modules[nome])
    at = _abrir(monkeypatch, gold_dir)
    assert not at.exception, at.exception
    pacote = sys.modules["stock_pipeline"]
    modulo = sys.modules["stock_pipeline.leitura_gold"]
    assert pacote._assinatura_fonte  # o dashboard grava a assinatura dos arquivos

    monkeypatch.delattr(modulo, "aviso_pregao_incompleto")  # "versão antiga" em memória
    monkeypatch.setattr(pacote, "_assinatura_fonte", "assinatura-de-outro-deploy")
    at.run()
    assert not at.exception, at.exception
    assert hasattr(sys.modules["stock_pipeline.leitura_gold"], "aviso_pregao_incompleto")
    assert sys.modules["stock_pipeline.leitura_gold"] is not modulo


def test_sem_mudanca_no_codigo_nao_reimporta(monkeypatch, gold_dir, sem_yfinance):
    at = _abrir(monkeypatch, gold_dir)
    modulo = sys.modules["stock_pipeline.leitura_gold"]
    at.run()
    assert not at.exception, at.exception
    assert sys.modules["stock_pipeline.leitura_gold"] is modulo
