"""Testes unitários dos KPIs do dashboard e do recorte com aquecimento (sem rede)."""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from stock_pipeline.indicators import processar_indicadores
from stock_pipeline.kpis import (
    AQUECIMENTO,
    DIAS_AQUECIMENTO,
    MIN_PREGOES_RSI,
    MIN_PREGOES_SMA,
    MIN_PREGOES_VOLATILIDADE,
    SEM_DADO,
    montar_kpis,
    recortar_com_aquecimento,
)


def _serie_sintetica(n: int, *, inicio: str = "2026-01-02", seed: int = 42) -> pd.DataFrame:
    datas = pd.bdate_range(start=inicio, periods=n)
    rng = np.random.default_rng(seed)
    fechamento = 30.0 * np.exp(np.cumsum(rng.normal(0.001, 0.02, n)))
    return pd.DataFrame(
        {
            "data": datas,
            "abertura": fechamento * 0.995,
            "maxima": fechamento * 1.01,
            "minima": fechamento * 0.99,
            "fechamento": fechamento,
            "volume": np.full(n, 1_000_000),
        }
    )


def _assert_nenhum_nan(kpis: dict) -> None:
    for nome, card in kpis.items():
        assert "nan" not in card.valor.lower(), f"card {nome} trouxe nan no valor: {card.valor}"
        if card.delta is not None:
            assert "nan" not in card.delta.lower(), f"card {nome} trouxe nan no delta: {card.delta}"
        if card.ajuda is not None:
            assert "nan" not in card.ajuda.lower(), f"card {nome} trouxe nan na ajuda: {card.ajuda}"


def test_janela_5_pregoes_sem_nan_e_com_ajuda():
    df, _ = processar_indicadores(_serie_sintetica(5))
    kpis = montar_kpis(df, "R$")

    _assert_nenhum_nan(kpis)
    assert kpis["preco"].valor.startswith("R$ ")
    assert kpis["preco"].delta is not None and kpis["preco"].delta.endswith("%")
    assert kpis["preco"].ajuda is None

    assert kpis["rsi"].valor == SEM_DADO
    assert f"ao menos {MIN_PREGOES_RSI} pregões" in kpis["rsi"].ajuda

    assert kpis["volatilidade"].valor == SEM_DADO
    assert f"ao menos {MIN_PREGOES_VOLATILIDADE} pregões" in kpis["volatilidade"].ajuda

    assert kpis["tendencia"].valor == SEM_DADO
    assert kpis["tendencia"].valor not in ("Alta", "Baixa")
    assert f"ao menos {MIN_PREGOES_SMA} pregões" in kpis["tendencia"].ajuda


def test_janela_16_pregoes_rsi_pronto_mas_sma_e_vol_traco():
    df, _ = processar_indicadores(_serie_sintetica(16))
    kpis = montar_kpis(df, "US$")

    _assert_nenhum_nan(kpis)
    assert kpis["preco"].valor.startswith("US$ ")
    # 16 pregões >= 15: RSI já tem número válido
    assert kpis["rsi"].valor != SEM_DADO
    float(kpis["rsi"].valor)
    assert kpis["rsi"].ajuda is None

    # 16 < 20 e 16 < 22: Tendência e Volatilidade ainda são "—"
    assert kpis["tendencia"].valor == SEM_DADO
    assert f"ao menos {MIN_PREGOES_SMA} pregões" in kpis["tendencia"].ajuda
    assert kpis["volatilidade"].valor == SEM_DADO
    assert f"ao menos {MIN_PREGOES_VOLATILIDADE} pregões" in kpis["volatilidade"].ajuda


def test_janela_30_pregoes_todos_os_cards_preenchidos():
    df, _ = processar_indicadores(_serie_sintetica(30))
    kpis = montar_kpis(df, "R$")

    _assert_nenhum_nan(kpis)
    for card in kpis.values():
        assert card.valor != SEM_DADO
        assert card.ajuda is None
    assert kpis["tendencia"].valor in ("Alta", "Baixa")
    assert kpis["volatilidade"].valor.endswith("%")


def test_serie_longa_bate_com_formatacao_esperada():
    df, _ = processar_indicadores(_serie_sintetica(120, seed=7))
    ult, pen = df.iloc[-1], df.iloc[-2]
    var_pct = (ult["fechamento"] - pen["fechamento"]) / pen["fechamento"] * 100

    kpis = montar_kpis(df, "R$")

    _assert_nenhum_nan(kpis)
    assert kpis["preco"].valor == f"R$ {ult['fechamento']:.2f}"
    assert kpis["preco"].delta == f"{var_pct:.2f}%"
    assert kpis["rsi"].valor == f"{ult['RSI']:.1f}"
    assert kpis["volatilidade"].valor == f"{ult['Volatilidade_Anual']:.1f}%"
    esperado_tend = "Alta" if ult["fechamento"] > ult["SMA_20"] else "Baixa"
    assert kpis["tendencia"].valor == esperado_tend
    assert kpis["tendencia"].delta_color == ("normal" if esperado_tend == "Alta" else "off")


def test_rsi_so_altas_da_100_e_nao_nan():
    """Quando só há altas (loss == 0 em todo o histórico), rs = +inf -> 100 - 100/(1+inf) = 100.0."""
    n = 30
    datas = pd.bdate_range("2026-01-02", periods=n)
    precos = np.linspace(10.0, 40.0, n)
    df_raw = pd.DataFrame(
        {
            "data": datas,
            "abertura": precos,
            "maxima": precos * 1.01,
            "minima": precos * 0.99,
            "fechamento": precos,
            "volume": np.full(n, 1_000_000),
        }
    )
    df, _ = processar_indicadores(df_raw)
    assert df.iloc[-1]["RSI"] == pytest.approx(100.0)

    kpis = montar_kpis(df, "R$")
    _assert_nenhum_nan(kpis)
    assert kpis["rsi"].valor == "100.0"
    assert kpis["rsi"].ajuda is None


def test_rsi_preco_constante_nao_mostra_nan():
    """Se o preço nunca muda, gain == 0 e loss == 0 -> 0/0 = NaN em indicators.py; card degrada para '—'."""
    n = 30
    datas = pd.bdate_range("2026-01-02", periods=n)
    precos = np.full(n, 25.0)
    df_raw = pd.DataFrame(
        {
            "data": datas,
            "abertura": precos,
            "maxima": precos,
            "minima": precos,
            "fechamento": precos,
            "volume": np.full(n, 1_000_000),
        }
    )
    df, _ = processar_indicadores(df_raw)
    assert pd.isna(df.iloc[-1]["RSI"])

    kpis = montar_kpis(df, "R$")
    _assert_nenhum_nan(kpis)
    assert kpis["rsi"].valor == SEM_DADO
    assert kpis["rsi"].ajuda is not None


def test_menos_de_dois_pregoes_levanta_erro():
    df, _ = processar_indicadores(_serie_sintetica(1))
    with pytest.raises(ValueError, match="2"):
        montar_kpis(df, "R$")


def test_recortar_com_aquecimento_preenche_indicadores_em_janela_curta():
    # 100 pregões (~140 dias corridos), recortando só os últimos 5 pregões
    df_raw = _serie_sintetica(100, inicio="2026-01-02", seed=99)
    # Embaralha para garantir que a função ordena antes de calcular indicadores
    df_embaralhado = df_raw.sample(frac=1.0, random_state=3).reset_index(drop=True)

    data_inicio = df_raw["data"].iloc[-5].date()
    data_fim = df_raw["data"].iloc[-1].date()

    recortado = recortar_com_aquecimento(df_embaralhado, data_inicio, data_fim)
    completo, _ = processar_indicadores(df_raw.sort_values("data"))
    esperado = completo.tail(5).reset_index(drop=True)

    assert len(recortado) == 5
    assert recortado["data"].min().date() == data_inicio
    assert recortado["data"].max().date() == data_fim
    for col in ("RSI", "SMA_20", "SMA_50", "Volatilidade_Anual"):
        assert recortado[col].notna().all(), f"{col} não deveria ter NaN após aquecimento"
        np.testing.assert_allclose(recortado[col], esperado[col], rtol=1e-12)

    kpis = montar_kpis(recortado, "R$")
    _assert_nenhum_nan(kpis)
    assert all(card.valor != SEM_DADO for card in kpis.values())


def test_recortar_com_aquecimento_dataframe_vazio():
    vazio = pd.DataFrame()
    assert recortar_com_aquecimento(vazio, date(2026, 11, 1), date(2026, 11, 10)).empty


def test_constante_aquecimento_cobre_sma_50_com_folga():
    assert AQUECIMENTO == timedelta(days=DIAS_AQUECIMENTO)
    assert DIAS_AQUECIMENTO >= 100


def test_valores_nan_ou_inf_nunca_vazam_para_os_cards():
    df = pd.DataFrame(
        {
            "fechamento": [0.0, np.nan],
            "RSI": [np.nan, np.inf],
            "Volatilidade_Anual": [np.nan, -np.inf],
            "SMA_20": [np.nan, np.nan],
        }
    )
    kpis = montar_kpis(df, "R$")
    _assert_nenhum_nan(kpis)
    for card in kpis.values():
        assert card.valor == SEM_DADO
        assert "inf" not in card.valor.lower()
        assert card.delta is None



def test_card_de_preco_traz_a_data_do_fechamento():
    df, _ = processar_indicadores(_serie_sintetica(30))
    kpis = montar_kpis(df, "R$")
    assert kpis["preco"].rotulo == f"Fechamento em {df['data'].iloc[-1]:%d/%m/%Y}"


def test_card_de_preco_sem_coluna_de_data_usa_rotulo_generico():
    df, _ = processar_indicadores(_serie_sintetica(30))
    kpis = montar_kpis(df.drop(columns=["data"]), "R$")
    assert kpis["preco"].rotulo == "Fechamento"
