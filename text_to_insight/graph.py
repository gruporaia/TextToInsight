"""
Grafo compilado do sistema Text-to-Insight.

Fluxo MVP:
1. Planejador: Decide estratégia (LLM)
2. Esquema: Obtém contexto do banco (introspecção via SQLAlchemy)
3. Agente de Código: Gera SQL (LLM)
4. Executor: Executa SQL no banco real
5. Salvar CSV: Exporta resultado para CSV
6. Roteador Gráfico: Decide se gera visualização (LLM)
7. Gerador Gráfico: Gera gráfico matplotlib (LLM + subprocess)
8. Resposta: Gera resposta em linguagem natural (LLM)
"""

import inspect
from functools import partial

from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.memory import MemorySaver

from .state import EstadoTextToInsight
from .nodes import (
    nos_nodo_planejador,
    nos_nodo_esquema,
    nos_nodo_retriever,
    nos_nodo_data_exploration,
    nos_nodo_exploration_selector,
    nos_nodo_agente_codigo,
    nos_nodo_sandbox,
    nos_nodo_resposta,
    nos_nodo_salvar_csv,
    nos_nodo_gerador_grafico,
    nos_nodo_enrich,
)
from .routers import roteador_sandbox, roteador_planejador, roteador_grafico, roteador_schema
from .model_selection import get_model
from .retriever.reranker import DEFAULT_PRUNER_MODEL

def nos_nodo_espera_humana(estado: EstadoTextToInsight):
    """Nó estrutural: serve apenas como breakpoint para o HITL."""
    return estado

class Graph:
    def __init__(
        self,
        api_key: str,
        model: str,
        db_engine,
        hitl: bool = True,
        enable_graphs: bool = True,
        use_cot: bool = True,
        use_data_exploration: bool = True,
        use_exploration_selector: str = "off",
        use_rag: bool = True,
        use_bm25: bool = True,
        use_embedding: bool = True,
        steiner_apenas_tabelas: bool = True,
        nao_expandir_regras_tabelas: bool = False,
        use_fk_boost: bool = True,
        use_llm_pruner: bool = True,
        pruner_model: str = DEFAULT_PRUNER_MODEL,
        pruner_api_key: str | None = None,
        pruner_pool_k: int = 12,
        pruner_reasoning_effort: str | None = None,
        enrich_rag: bool = False,
        model_kwargs: dict | None = None,
        docs_dir=None,
        cache_dir=None,
        usar_docker: bool = False,
        docker_runtime: str | None = None,
    ):
        self._api_key = api_key
        self._model_name = model
        self.llm = get_model(model, api_key, **(model_kwargs or {}))
        self.memory = MemorySaver()
        self.enable_graphs = enable_graphs
        self.use_cot = use_cot
        self.use_data_exploration = use_data_exploration
        self.use_exploration_selector = use_exploration_selector
        self.use_rag = use_rag
        self.use_bm25 = use_bm25
        self.use_embedding = use_embedding
        self.steiner_apenas_tabelas = steiner_apenas_tabelas
        self.nao_expandir_regras_tabelas = nao_expandir_regras_tabelas
        self.use_fk_boost = use_fk_boost
        self.use_llm_pruner = use_llm_pruner
        self.pruner_model = pruner_model
        self.pruner_api_key = pruner_api_key
        self.pruner_pool_k = pruner_pool_k
        self.pruner_reasoning_effort = pruner_reasoning_effort
        self.enrich_rag = enrich_rag
        self.usar_docker = usar_docker
        self.docker_runtime = docker_runtime
        # Engine SQLAlchemy injetada pelo chamador (dono do ciclo de vida da
        # conexao). Nunca entra no estado do grafo: e passada via partial
        # diretamente para os nos que precisam dela, então nunca e persistida
        # pelo checkpointer (MemorySaver).
        self.db_engine = db_engine
        self.docs_dir = docs_dir
        # Pasta de cache (schema enriquecido e ChromaDB); None = padrão do usuário.
        self.cache_dir = cache_dir
        self.grafo_text_to_insight = self._compilar_grafo(hitl, enrich_rag)

    def _construir_grafo_text_to_insight(self, hitl: bool, enrich_rag: bool) -> StateGraph:
        """
        Constrói e compila o grafo de agentes Text-to-Insight.
        """
        construtor_grafo = StateGraph(EstadoTextToInsight)

        engine = self.db_engine
        cache_dir = self.cache_dir

        # 1. ADICIONAR NÓS
        construtor_grafo.add_node("planejador", partial(nos_nodo_planejador, llm=self.llm, hitl=hitl))
        construtor_grafo.add_node("espera_humana", nos_nodo_espera_humana)
        construtor_grafo.add_node("esquema", partial(nos_nodo_esquema, engine=engine, enrich_rag=enrich_rag, cache_dir=cache_dir))
        construtor_grafo.add_node(
            "retriever",
            partial(
                nos_nodo_retriever,
                use_rag=self.use_rag,
                use_bm25=self.use_bm25,
                use_embedding=self.use_embedding,
                steiner_apenas_tabelas=self.steiner_apenas_tabelas,
                nao_expandir_regras_tabelas=self.nao_expandir_regras_tabelas,
                use_fk_boost=self.use_fk_boost,
                use_llm_pruner=self.use_llm_pruner,
                pruner_model=self.pruner_model,
                pruner_api_key=self.pruner_api_key,
                pruner_fallback_api_key=self._api_key,
                pruner_fallback_model_name=self._model_name,
                pruner_pool_k=self.pruner_pool_k,
                pruner_reasoning_effort=self.pruner_reasoning_effort,
                docs_dir=self.docs_dir,
                cache_dir=cache_dir,
            ),
        )
        construtor_grafo.add_node("exploration_selector", partial(nos_nodo_exploration_selector, llm=self.llm, exploration_selector_mode=self.use_exploration_selector, cache_dir=cache_dir))
        construtor_grafo.add_node("data_exploration", partial(nos_nodo_data_exploration, engine=engine, use_data_exploration=self.use_data_exploration))
        construtor_grafo.add_node("agente_codigo", partial(nos_nodo_agente_codigo, llm=self.llm, use_cot=self.use_cot, engine=engine))
        construtor_grafo.add_node("sandbox", partial(nos_nodo_sandbox, engine=engine))
        construtor_grafo.add_node("salvar_csv", nos_nodo_salvar_csv)
        construtor_grafo.add_node("gerador_grafico", partial(nos_nodo_gerador_grafico, llm=self.llm, usar_docker = self.usar_docker, docker_runtime = self.docker_runtime))
        construtor_grafo.add_node("resposta", partial(nos_nodo_resposta, llm=self.llm))

        # 2. ARESTAS FIXAS
        construtor_grafo.add_edge(START, "planejador")
        construtor_grafo.add_edge("espera_humana", "planejador")
        path = 'retriever'
        if enrich_rag:
            construtor_grafo.add_node("enriquecimento_rag", partial(nos_nodo_enrich, llm=self.llm, cache_dir=cache_dir))
            construtor_grafo.add_edge("enriquecimento_rag", "retriever")
            path = 'enriquecimento_rag'

        construtor_grafo.add_edge("retriever", "exploration_selector")
        construtor_grafo.add_edge("exploration_selector", "data_exploration")
        construtor_grafo.add_edge("data_exploration", "planejador")
        construtor_grafo.add_edge("agente_codigo", "sandbox")

        # Gerador de gráfico sempre vai para resposta (sucesso ou falha)
        construtor_grafo.add_edge("gerador_grafico", "resposta")

        # 3. ARESTAS CONDICIONAIS
        construtor_grafo.add_conditional_edges(
            "sandbox",
            partial(roteador_sandbox, enable_graphs=self.enable_graphs),
            {
                "salvar_csv": "salvar_csv",
                "resposta": "resposta",
                "planejador": "planejador",
            }
        )

        construtor_grafo.add_conditional_edges(
            "planejador",
            roteador_planejador,
            {
                "espera_humana": "espera_humana",
                "esquema": "esquema",
                "agente_codigo": "agente_codigo",
                "planejador": "planejador",
                "retriever": path,
                "fim": END,
            }
        )

        construtor_grafo.add_conditional_edges(
            "esquema",
            roteador_schema,
            {
                "retriever": "retriever",
                "enriquecimento_rag": path,
                "fim": END,
            }
        )


        # Após salvar CSV, o roteador de gráfico decide se gera visualização
        def _graph_router_node(estado: EstadoTextToInsight) -> dict:
            token_sink: dict = {}
            params = inspect.signature(roteador_grafico).parameters
            if "token_sink" in params:
                decision = roteador_grafico(estado, llm=self.llm, token_sink=token_sink)
            else:
                decision = roteador_grafico(estado, llm=self.llm)
            return {
                "graph_route_decision": decision,
                **token_sink,
            }

        construtor_grafo.add_node("graph_router", _graph_router_node)
        construtor_grafo.add_edge("salvar_csv", "graph_router")
        construtor_grafo.add_conditional_edges(
            "graph_router",
            lambda s: s.get("graph_route_decision", "resposta"),
            {
                "gerador_grafico": "gerador_grafico",
                "resposta": "resposta",
            },
        )

        # Após gerar a resposta final, encerrar o grafo
        construtor_grafo.add_edge("resposta", END)

        return construtor_grafo

    def _compilar_grafo(self, hitl: bool, enrich_rag: bool) -> "CompiledStateGraph":
        construtor = self._construir_grafo_text_to_insight(hitl, enrich_rag)
        grafo_compilado = construtor.compile(checkpointer=self.memory,
                                             interrupt_before=["espera_humana"])
        grafo_compilado.hitl_classifier_llm = self.llm
        print("[GRAFO] Grafo Text-to-Insight compilado com sucesso!")
        return grafo_compilado

    def app(self):
        return self.grafo_text_to_insight
    def invoke(self, estado: EstadoTextToInsight):
        return self.grafo_text_to_insight.invoke(estado)

    def stream(self, estado: EstadoTextToInsight, config: dict = None):
        """
        Executa o grafo em modo streaming, yieldando estado após cada nó.

        Args:
            estado: Estado inicial
            config: Configurações (ex: recursion_limit)

        Yields:
            Dicts com saída de cada nó
        """
        if config is None:
            config = {}
        return self.grafo_text_to_insight.stream(estado, config)

