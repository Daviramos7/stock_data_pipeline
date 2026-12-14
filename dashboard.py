import sys
from pathlib import Path

# O Streamlit Cloud roda `streamlit run dashboard.py` a partir da raiz do repo,
# sem instalar o pacote; por isso colocamos src/ no path antes de importá-lo.
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))


def _recarregar_stock_pipeline_se_mudou() -> None:
    """Tira o stock_pipeline do sys.modules se os arquivos mudaram desde o import.

    O Streamlit Cloud, ao puxar a main nova, reexecuta este script no mesmo processo, mas os
    módulos já importados ficam na versão antiga: em 14/12/2026 o app quebrou com
    AttributeError (dashboard novo chamando função que o leitura_gold antigo não tinha).
    Sem assinatura gravada (1ª execução no processo) só grava: não reimporta à toa.
    """
    import hashlib

    raiz = Path(__file__).resolve().parent / "src" / "stock_pipeline"
    h = hashlib.sha1()
    for arq in sorted(raiz.rglob("*.py")):
        st_ = arq.stat()
        h.update(f"{arq.relative_to(raiz)}:{st_.st_mtime_ns}:{st_.st_size};".encode())
    assinatura = h.hexdigest()
    pacote = sys.modules.get("stock_pipeline")
    anterior = getattr(pacote, "_assinatura_fonte", None) if pacote else None
    if anterior is not None and anterior != assinatura:
        for nome in [n for n in sys.modules if n.split(".")[0] == "stock_pipeline"]:
            del sys.modules[nome]
    import stock_pipeline

    stock_pipeline._assinatura_fonte = assinatura


_recarregar_stock_pipeline_se_mudou()

from datetime import timedelta

import pandas as pd
import streamlit as st

from stock_pipeline import leitura_gold
from stock_pipeline.charts import criar_grafico_avancado
from stock_pipeline.config import TICKER_MAP
from stock_pipeline.formatting import moeda_do_ticker
from stock_pipeline.ingestion import baixar_cotacoes
from stock_pipeline.kpis import AQUECIMENTO, montar_kpis, recortar_com_aquecimento
from stock_pipeline.leitura_gold import (
    LIMITE_ATRASO_PREGOES,
    GoldIndisponivel,
    carregar_calendario,
    carregar_gold,
    pregoes_atrasados,
    serie_do_ticker,
    ultima_data_por_bolsa,
)

URL_DOCS = "https://github.com/Daviramos7/stock_data_pipeline/tree/main/docs"

st.set_page_config(
    page_title="Dashboard Pro - Análise Técnica",
    page_icon="📊",
    layout="wide"
)


@st.cache_data(ttl=1800, show_spinner="Carregando o gold do pipeline...")
def carregar_gold_cache():
    return carregar_gold()


@st.cache_data(ttl=1800)
def carregar_calendario_cache():
    return carregar_calendario()


@st.cache_data(ttl=3600)
def carregar_dados_api(ticker, data_inicio, data_fim):
    return baixar_cotacoes(ticker, data_inicio, data_fim)


st.title("📈 Dashboard de Análise Quantitativa")
st.caption("Projeto educacional. Não é recomendação de investimento. Dados: Yahoo Finance (yfinance, não oficial).")

# Gold do pipeline diário; se não der, o app continua com o caminho antigo (yfinance na hora).
try:
    fato, last_run = carregar_gold_cache()
    erro_gold = None
except GoldIndisponivel as e:
    fato, last_run = None, {}
    erro_gold = str(e)

st.sidebar.header("Configurações")
ticker_selecionado = st.sidebar.selectbox("Ativo:", options=TICKER_MAP.keys(), format_func=lambda t: f"{t} - {TICKER_MAP[t]}")

if fato is not None:
    datas_ticker = fato.loc[fato["ticker"] == ticker_selecionado, "data"]
    usar_gold = not datas_ticker.empty
    if not usar_gold:
        erro_gold = f"o gold não tem linhas de {ticker_selecionado}"
else:
    usar_gold = False

data_fim = datas_ticker.max().date() if usar_gold else leitura_gold.hoje_brt()
data_inicio = st.sidebar.date_input("Início:", value=data_fim - timedelta(days=365), max_value=data_fim)
data_fim_input = st.sidebar.date_input("Fim:", value=data_fim, min_value=data_inicio, max_value=data_fim)

if usar_gold:
    df_analise = serie_do_ticker(fato, ticker_selecionado, data_inicio, data_fim_input)
else:
    df_raw, _ = carregar_dados_api(
        ticker_selecionado,
        data_inicio - AQUECIMENTO,
        data_fim_input,
    )
    df_analise = recortar_com_aquecimento(df_raw, data_inicio, data_fim_input)

st.sidebar.markdown("---")
st.sidebar.subheader("🗄️ Fonte dos dados")
if usar_gold:
    calendario = carregar_calendario_cache()
    ultimas_por_bolsa = ultima_data_por_bolsa(fato)
    aviso_incompleto = leitura_gold.aviso_pregao_incompleto(last_run)
    if aviso_incompleto:
        st.warning(aviso_incompleto)
    if calendario is not None:
        hoje = leitura_gold.hoje_brt()
        run_url = last_run.get("run_url")
        acao_run = f"[veja o último run]({run_url})" if run_url else "veja o último run"
        for bolsa, ultima in sorted(ultimas_por_bolsa.items()):
            atraso = pregoes_atrasados(calendario, bolsa, ultima, hoje)
            if atraso >= LIMITE_ATRASO_PREGOES:
                st.warning(
                    f"Dados da {bolsa} parados desde {ultima:%d/%m/%Y} "
                    f"({atraso} pregões sem atualização). "
                    f"O pipeline pode ter falhado; {acao_run}."
                )

    st.sidebar.markdown("**Fonte:** `gold (pipeline diário)`")
    for bolsa, ultima in sorted(ultimas_por_bolsa.items()):
        st.sidebar.markdown(f"- Último pregão {bolsa}: **{ultima:%d/%m/%Y}**")
    if calendario is None:
        st.sidebar.caption("Calendário indisponível: não foi possível checar atraso.")
    if last_run:
        brt = pd.Timestamp(last_run["iniciado_em_brt"]) if last_run.get("iniciado_em_brt") else None
        horario = f"{brt:%d/%m/%Y %H:%M} BRT" if brt is not None else "?"
        status = last_run.get("status", "?")
        icone = "✅" if status == "ok" else "⚠️"
        st.sidebar.markdown(f"- Último run: {horario} · status {icone} `{status}`")
        if last_run.get("run_url"):
            st.sidebar.markdown(f"- [Ver o run no GitHub Actions]({last_run['run_url']})")
    else:
        st.sidebar.caption("last_run.json indisponível.")
    st.sidebar.markdown(f"- [Como o pipeline funciona (docs)]({URL_DOCS})")
else:
    st.warning(
        "Os dados do pipeline (gold) estão indisponíveis agora "
        f"({erro_gold}). Mostrando dados baixados ao vivo do Yahoo Finance: "
        "o começo do período pode ter indicadores vazios ou \"frios\"."
    )
    st.sidebar.markdown("**Fonte:** `yfinance ao vivo (fallback)`")
    st.sidebar.markdown(f"- [Como o pipeline funciona (docs)]({URL_DOCS})")

if not df_analise.empty:
    if len(df_analise) < 2:
        st.warning("Escolha um período com pelo menos 2 pregões.")
        st.stop()

    col1, col2, col3, col4 = st.columns(4)
    kpis = montar_kpis(df_analise, moeda_do_ticker(ticker_selecionado))

    col1.metric(kpis["preco"].rotulo or "Fechamento", kpis["preco"].valor, kpis["preco"].delta, help=kpis["preco"].ajuda)
    col2.metric("RSI (14d)", kpis["rsi"].valor, delta=kpis["rsi"].delta, help=kpis["rsi"].ajuda)
    col3.metric(
        "Volatilidade Anual",
        kpis["volatilidade"].valor,
        delta=kpis["volatilidade"].delta,
        help=kpis["volatilidade"].ajuda,
    )
    col4.metric(
        "Tendência (20d)",
        kpis["tendencia"].valor,
        delta=kpis["tendencia"].delta,
        delta_color=kpis["tendencia"].delta_color,
        help=kpis["tendencia"].ajuda,
    )

    tab1, tab2 = st.tabs(["📊 Gráfico Técnico", "🗃️ Base de Dados"])

    with tab1:
        fig = criar_grafico_avancado(df_analise, ticker_selecionado)
        st.plotly_chart(fig, width="stretch")

    with tab2:
        st.dataframe(df_analise.sort_values('data', ascending=False), width="stretch")

else:
    st.error("Falha ao carregar dados. Verifique o ticker ou o período.")
