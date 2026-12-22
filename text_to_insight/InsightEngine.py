from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from .graph import Graph
from .retriever.reranker import DEFAULT_PRUNER_MODEL
from .runtime import construir_estado_inicial, executar_fluxo, exibir_resultado_console, registrar_resposta_humana
from .utils import salvar_metricas_csv


class InsightEngine:
    """
    Camada de alto nível para executar o fluxo Text-to-Insight.

    Em termos simples:
    - `run(...)` inicia uma nova consulta.
    - `resume(...)` continua uma consulta que ficou pausada em HITL.
    """

    def __init__(
        self,
        api_key: str,
        model: str,
        db_engine: Any,
        hitl: bool = False,
        show_output: bool = False,
        enable_graphs: bool = True,
        use_cot: bool = True,
        use_data_exploration: bool = True,
        use_exploration_selector: str = "off",
        use_rag: bool = True,
        use_bm25: bool = True,
        use_embedding: bool = True,
        steiner_apenas_tabelas: bool = True,
        nao_expandir_regras_tabelas: bool = True,
        use_fk_boost: bool = True,
        use_llm_pruner: bool = True,
        pruner_model: str = DEFAULT_PRUNER_MODEL,
        pruner_api_key: str | None = None,
        pruner_pool_k: int = 12,
        pruner_reasoning_effort: str | None = None,
        enrich_rag: bool = False,
        inferir_fks_virtuais: bool = False,
        model_kwargs: dict | None = None,
        docs_dir: str | Path | None = None,
        cache_dir: str | Path | None = None,
        usar_docker: bool = False,
        docker_runtime: str | None= None,
    ):
        """
        `db_engine` é uma Engine do SQLAlchemy construída pelo chamador, que
        também é responsável por descartá-la com `.dispose()` quando
        terminar. A biblioteca nunca abre conexões por conta própria: todo
        acesso ao banco passa por essa engine. Ela nunca é copiada para o
        estado do grafo (nada sobre a conexão vai para o checkpoint do
        LangGraph) e o dialeto é lido diretamente dela.

        `docs_dir` é o caminho para uma pasta (ou arquivo `.md`) com
        documentação de domínio e regras de negócio usadas pelo retriever RAG.

        `cache_dir` é a pasta onde ficam o schema enriquecido (enrich_rag) e
        o índice do ChromaDB. Se omitida, usa a pasta de cache do usuário
        (ex.: `~/.cache/text-to-insight` no Linux).
        """
        if db_engine is None or not hasattr(db_engine, "dialect"):
            raise TypeError(
                "`db_engine` deve ser uma Engine do SQLAlchemy, ex.: "
                "create_engine(\"sqlite:///meu_banco.db\")."
            )
        self._hitl_ativado = hitl
        # `show_output` controla se a engine imprime o resultado final no terminal.
        # Em cenários com CLI, normalmente deixamos False para evitar saída duplicada.
        self._show_output = show_output
        self._enable_graphs = enable_graphs
        self._enrich_rag = enrich_rag
        self._inferir_fks_virtuais = inferir_fks_virtuais
        self._db_engine = db_engine
        self._docs_dir = Path(docs_dir).expanduser() if docs_dir else None
        self._cache_dir = cache_dir
        self._model = model
        self._usar_docker = usar_docker
        self._docker_runtime = docker_runtime
        # Parâmetros repassados ao construtor do LLM (ex.: temperature, max_tokens).
        self._model_kwargs = dict(model_kwargs or {})
        self._use_cot = use_cot
        self._use_data_exploration = use_data_exploration
        self._use_exploration_selector = use_exploration_selector
        self._use_rag = use_rag
        self._use_bm25 = use_bm25
        self._use_embedding = use_embedding
        self._steiner_apenas_tabelas = steiner_apenas_tabelas
        self._nao_expandir_regras_tabelas = nao_expandir_regras_tabelas
        self._use_fk_boost = use_fk_boost
        self._use_llm_pruner = use_llm_pruner
        self._pruner_model = pruner_model
        self._pruner_api_key = pruner_api_key
        self._pruner_pool_k = pruner_pool_k
        self._pruner_reasoning_effort = pruner_reasoning_effort
        # O grafo compila os nós/roteadores e guarda memória por thread_id.
        self._grafo = Graph(
            api_key=api_key,
            model=self._model,
            hitl=self._hitl_ativado,
            enable_graphs=self._enable_graphs,
            use_cot=self._use_cot,
            use_data_exploration=self._use_data_exploration,
            use_exploration_selector=self._use_exploration_selector,
            use_rag=self._use_rag,
            use_bm25=self._use_bm25,
            use_embedding=self._use_embedding,
            steiner_apenas_tabelas=self._steiner_apenas_tabelas,
            nao_expandir_regras_tabelas=self._nao_expandir_regras_tabelas,
            use_fk_boost=self._use_fk_boost,
            use_llm_pruner=self._use_llm_pruner,
            pruner_model=self._pruner_model,
            pruner_api_key=self._pruner_api_key,
            pruner_pool_k=self._pruner_pool_k,
            pruner_reasoning_effort=self._pruner_reasoning_effort,
            enrich_rag=self._enrich_rag,
            model_kwargs=self._model_kwargs,
            db_engine=self._db_engine,
            docs_dir=self._docs_dir,
            cache_dir=self._cache_dir,
            usar_docker=self._usar_docker,
            docker_runtime=self._docker_runtime,
        )

        print(f"[CONFIG] HITL: {'ATIVADO' if self._hitl_ativado else 'DESATIVADO'}")
        print(f"[CONFIG] SHOW_OUTPUT: {'ATIVADO' if self._show_output else 'DESATIVADO'}")
        print(f"[CONFIG] GRÁFICOS: {'ATIVADO' if self._enable_graphs else 'DESATIVADO'}")
        print(f"[CONFIG] COT: {'ATIVADO' if self._use_cot else 'DESATIVADO'}")
        print(f"[CONFIG] DATA_EXPLORATION: {'ATIVADO' if self._use_data_exploration else 'DESATIVADO'}")
        print(f"[CONFIG] EXPLORATION_SELECTOR: {self._use_exploration_selector.upper()}")
        print(f"[CONFIG] RAG: {'ATIVADO' if self._use_rag else 'DESATIVADO'}")
        print(f"[CONFIG] RAG BM25: {'ATIVADO' if self._use_bm25 else 'DESATIVADO'}")
        print(f"[CONFIG] RAG EMBEDDING: {'ATIVADO' if self._use_embedding else 'DESATIVADO'}")
        print(f"[CONFIG] RAG FK-BOOST: {'ATIVADO' if self._use_fk_boost else 'DESATIVADO'}")
        print(
            f"[CONFIG] RAG LLM-PRUNER: {'ATIVADO' if self._use_llm_pruner else 'DESATIVADO'}"
            + (f" (modelo={self._pruner_model})" if self._use_llm_pruner else "")
        )
        print(f"[CONFIG] STEINER APENAS TABELAS: {'ATIVADO' if self._steiner_apenas_tabelas else 'DESATIVADO'}")
        print(f"[CONFIG] NAO EXPANDIR REGRAS TABELAS: {'ATIVADO' if self._nao_expandir_regras_tabelas else 'DESATIVADO'}")
        print(f"[CONFIG] ENRICH-RAG: {'ATIVADO' if self._enrich_rag else 'DESATIVADO'}")
        print(f"[CONFIG] INFERIR-FKS-VIRTUAIS: {'ATIVADO' if self._inferir_fks_virtuais else 'DESATIVADO'}")
        print(f"[CONFIG] DOCS_DIR: {self._docs_dir or 'NENHUM'}")
        print(f"[CONFIG] BANCO: {self._db_engine.dialect.name}")
        print(f"[CONFIG] MODEL_KWARGS: {self._model_kwargs or 'PADRÃO DO PROVEDOR'}")
        print(f"[CONFIG] DOCKER: {'ATIVADO' if self._usar_docker else 'DESATIVADO'}")
        print(f"[CONFIG] DOCKER_RUNTIME: {self._docker_runtime or 'PADRÃO'}")

    def _config(self, thread_id: str) -> dict[str, Any]:
        # O LangGraph usa esse bloco "configurable" para identificar a conversa.
        return {"configurable": {"thread_id": thread_id}}

    def _exibir_inicio(self, pergunta: str) -> None:
        # Banner simples para facilitar leitura no terminal.
        print("=" * 70)
        print("INICIANDO TEXT-TO-INSIGHT")
        print("=" * 70)
        print(f"\nPergunta: {pergunta}\n")
        print("=" * 70)

    def run(
        self,
        thread_id: str,
        query: str,
        on_human_prompt: Callable[[str], str] | None = None,
    ) -> dict[str, Any]:
        """Inicia uma consulta nova dentro de uma thread (sessão)."""
        # on_human_prompt = "função de callback" para HITL.
        # Ela vem de fora da engine (quem chama o método) e recebe a
        # pergunta do agente, retornando a resposta do usuário em texto.
        return self.get_insight(thread_id=thread_id, query=query, on_human_prompt=on_human_prompt)

    def resume(
        self,
        thread_id: str,
        user_response: str,
        on_human_prompt: Callable[[str], str] | None = None,
    ) -> dict[str, Any]:
        """Retoma uma thread pausada em HITL usando a resposta do usuário."""
        return self.get_insight(
            thread_id=thread_id,
            user_response=user_response,
            on_human_prompt=on_human_prompt,
        )

    def get_insight(
        self,
        thread_id: str,
        query: str | None = None,
        user_response: str | None = None,
        on_human_prompt: Callable[[str], str] | None = None,
    ) -> dict[str, Any]:
        """
        Executa ou retoma uma consulta via thread_id.

        Contrato estável:
        - Nova execução: informar `query`.
        - Retomada HITL: informar `user_response` na mesma `thread_id`.
        - Se houver pausa HITL e não houver callback/resposta, retorna status `AWAITING_USER`.

                Sobre `on_human_prompt`:
                - Não é definido dentro desta classe.
                - É passado por quem chama a engine.
                - Exemplo real neste projeto: `text_to_insight/cli.py` usa
                    `_coletar_resposta_humana` e envia essa função para `run(...)`.
        """
        config = self._config(thread_id)
        app = self._grafo.grafo_text_to_insight
        # `snapshot` é uma "foto" do estado atual salvo no checkpointer.
        snapshot = app.get_state(config)

        # Caso 1: a thread estava pausada e o usuário acabou de enviar resposta.
        if snapshot.next and user_response:
            registrar_resposta_humana(app, config, user_response)
            estado_execucao = None
            pergunta_exibicao = (
                snapshot.values.get("pergunta_atual")
                or snapshot.values.get("pergunta_original")
                or snapshot.values.get("pergunta_usuario")
                or "Retomando conversa..."
            )
        # Caso 2: chamada nova (primeira execução para essa pergunta).
        elif query:
            estado_execucao = construir_estado_inicial(query, self._inferir_fks_virtuais)
            pergunta_exibicao = query
        # Caso 3: a thread já está pausada, mas ainda sem resposta do usuário.
        elif snapshot.next:
            if not self._hitl_ativado:
                # Com HITL desligado, não podemos pedir input humano: bloqueia o fluxo.
                resultado_bloqueio = dict(snapshot.values)
                resultado_bloqueio.update(
                    {
                        "status": "bloqueado_hitl",
                        "erro_execucao": (
                            "Fluxo bloqueado: o planejador solicitou intervenção humana, "
                            "mas o HITL está desativado (--hitl off)."
                        ),
                        "saida_terminal": "[HITL] Bloqueado: intervenção humana necessária com HITL off.",
                    }
                )
                salvar_metricas_csv(resultado_bloqueio, 0.0)
                if self._show_output:
                    exibir_resultado_console(resultado_bloqueio)
                return resultado_bloqueio

            # Com HITL ligado, devolvemos um payload simples para o cliente/CLI
            # decidir como coletar a resposta humana.
            return {
                "status": "AWAITING_USER",
                "message": snapshot.values.get("pergunta_ao_usuario", "Pode confirmar o prosseguimento?"),
                "chat_history": snapshot.values.get("historico_conversa", []),
                "thread_id": thread_id,
            }
        else:
            raise ValueError("Informe `query` para nova execução ou `user_response` para retomada HITL.")

        # Só mostramos o banner quando a execução realmente vai rodar agora.
        self._exibir_inicio(str(pergunta_exibicao))

        # Loop principal de execução do grafo (até finalizar ou pausar em HITL).
        resultado = executar_fluxo(
            grafo_app=app,
            config=config,
            estado_execucao=estado_execucao,
            hitl_ativado=self._hitl_ativado,
            thread_id=thread_id,
            # Aqui a engine repassa o callback para o runtime.
            # Se vier None, o runtime não tenta ler input direto e
            # devolve status AWAITING_USER para o chamador tratar.
            on_human_prompt=on_human_prompt,
        )

        # Exibe saída final se configurado e se não ficou pendente de resposta humana.
        if self._show_output and resultado.get("status") != "AWAITING_USER":
            exibir_resultado_console(resultado)

        return resultado