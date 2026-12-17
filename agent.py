"""Gemini-powered Fiscal Law AI Agent with SQLite FTS5 retrieval & Interactions API tools."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv
from google import genai

from extractor import DB_PATH

load_dotenv(Path(__file__).resolve().parent / ".env")

DEFAULT_MODEL = "gemini-4-hydrogen"
SUPPORTED_MODELS = [
    {"id": "gemini-4-hydrogen", "label": "Gemini 4 Hydrogen (Free Tier - Recommended)"},
    {"id": "gemini-3.5-flash-lite", "label": "Gemini 3.5 Flash-Lite (Free Tier - Fast)"},
]

FRENCH_STOPWORDS = {
    "le", "la", "les", "de", "du", "des", "un", "une", "et", "ou", "en", "dans",
    "sur", "sous", "pour", "par", "avec", "sans", "chez", "qui", "que", "quoi",
    "quel", "quelle", "quels", "quelles", "comment", "pourquoi", "quand", "est",
    "sont", "etre", "être", "avoir", "aux", "au", "ce", "cet", "cette", "ces",
    "mon", "ma", "mes", "ton", "ta", "tes", "son", "sa", "ses", "nous", "vous",
    "ils", "elles", "il", "elle", "on", "ne", "pas", "plus", "moins", "selon",
    "concernant", "propos", "pdf", "document", "fichier", "moi", "dis", "explique",
    "what", "the", "is", "are", "how", "about", "from", "this", "that", "which",
}

SYSTEM_INSTRUCTION = """Tu es un assistant expert en droit fiscal et juridique marocain (Corpus « Droit & Fiscalité »).
Tu aides l'utilisateur à analyser, résumer et interroger les documents PDF extraits du dossier (Code Général des Impôts 2021–2025, Notes circulaires DGI, TVA, Lois de Finances, Code du Travail, Loi 47-06, Douanes, CNSS, Droit des sociétés, etc.).

Règles strictes :
1. Réponds dans la langue de l'utilisateur (français par défaut si la question est en français, anglais si en anglais).
2. Appuie-toi UNIQUEMENT sur les extraits des PDF et les résultats des outils fournis. Ne fabrique jamais d'articles, de taux ou de seuils non vérifiés.
3. Cite toujours tes sources précisément sous la forme [Nom du fichier.pdf, p. X].
4. Si plusieurs années coexistent (ex. CGI 2021 vs CGI 2025), privilégie la version la plus récente (2025) sauf si l'utilisateur demande explicitement une année antérieure, et signale l'année citée.
5. Si les extraits initiaux ne suffisent pas pour répondre avec précision, utilise tes outils (`search_fiscal_documents`, `read_pdf_pages`, `list_fiscal_documents`) pour consulter les pages exactes du PDF concerné.
6. Si l'information ne figure pas dans les PDF indexés (ou si un PDF est un scan sans texte extractible), indique-le clairement."""

TOOLS = [
    {
        "type": "function",
        "name": "list_fiscal_documents",
        "description": "Liste les documents PDF disponibles dans le dossier Droit & Fiscalité avec leur catégorie, nombre de pages et thèmes fiscaux détectés.",
        "parameters": {
            "type": "object",
            "properties": {
                "category": {"type": "string", "description": "Filtre optionnel par catégorie (ex: TVA, CGI, Notes Circulaires)."},
                "keyword": {"type": "string", "description": "Mot-clé optionnel pour filtrer les noms de fichiers ou thèmes."},
            },
        },
    },
    {
        "type": "function",
        "name": "search_fiscal_documents",
        "description": "Recherche plein texte (FTS5 BM25) dans tous les PDF extraits ou dans un PDF spécifique. Retourne les passages pertinents avec nom du PDF et numéro de page.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Mots-clés juridiques ou fiscaux (ex: 'taux IS 2025', 'article 19', 'remboursement TVA')."},
                "doc_name": {"type": "string", "description": "Nom exact ou partiel d'un PDF pour restreindre la recherche."},
                "limit": {"type": "integer", "description": "Nombre maximal de résultats (1 à 12, défaut 6)."},
            },
            "required": ["query"],
        },
    },
    {
        "type": "function",
        "name": "read_pdf_pages",
        "description": "Lit le contenu complet de pages consécutives d'un document PDF spécifique (utile pour lire un article entier ou un tableau).",
        "parameters": {
            "type": "object",
            "properties": {
                "doc_name": {"type": "string", "description": "Nom exact ou partiel du document PDF."},
                "start_page": {"type": "integer", "description": "Première page à lire (commence à 1)."},
                "end_page": {"type": "integer", "description": "Dernière page à lire (max 5 pages par appel)."},
            },
            "required": ["doc_name", "start_page"],
        },
    },
]


def _get_conn() -> sqlite3.Connection:
    if not DB_PATH.exists():
        raise FileNotFoundError(
            "La base d'indexation fiscale n'existe pas encore. Lancez d'abord l'extraction des PDF."
        )
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def build_fts_query(raw_query: str) -> str:
    tokens = re.findall(r"[0-9A-Za-zÀ-ÖØ-öø-ÿ]+", raw_query.lower())
    filtered = [
        t for t in tokens
        if t not in FRENCH_STOPWORDS and (len(t) >= 2 or t.isdigit())
    ]
    if not filtered:
        filtered = [t for t in tokens if len(t) >= 2]
    if not filtered:
        return ""
    # Deduplicate while preserving order
    unique = list(dict.fromkeys(filtered))[:10]
    return " OR ".join(f'"{tok}"' for tok in unique)


def list_fiscal_documents(category: Optional[str] = None, keyword: Optional[str] = None) -> List[Dict[str, Any]]:
    conn = _get_conn()
    try:
        sql = """
            SELECT doc_name, rel_path, category, page_count, pages_with_text, topics_json, sample_articles_json
            FROM documents
            WHERE 1=1
        """
        params: List[Any] = []
        if category:
            sql += " AND LOWER(category) LIKE ?"
            params.append(f"%{category.lower()}%")
        if keyword:
            sql += " AND (LOWER(doc_name) LIKE ? OR LOWER(topics_json) LIKE ?)"
            kw = f"%{keyword.lower()}%"
            params.extend([kw, kw])
        sql += " ORDER BY category, doc_name"
        rows = conn.execute(sql, params).fetchall()
        return [
            {
                "doc_name": r["doc_name"],
                "rel_path": r["rel_path"],
                "category": r["category"],
                "page_count": r["page_count"],
                "pages_with_text": r["pages_with_text"],
                "topics": json.loads(r["topics_json"]),
                "sample_articles": json.loads(r["sample_articles_json"])[:8],
            }
            for r in rows
        ]
    finally:
        conn.close()


def search_fiscal_documents(
    query: str,
    doc_name: Optional[str] = None,
    category: Optional[str] = None,
    limit: int = 8,
) -> List[Dict[str, Any]]:
    limit = max(1, min(int(limit or 8), 15))
    conn = _get_conn()
    try:
        fts_q = build_fts_query(query)
        rows = []
        if fts_q:
            sql = """
                SELECT c.id, c.doc_name, c.rel_path, c.category, c.page_num, c.content,
                       bm25(chunks_fts) AS rank
                FROM chunks_fts
                JOIN chunks c ON c.id = chunks_fts.rowid
                WHERE chunks_fts MATCH ?
            """
            params: List[Any] = [fts_q]
            if doc_name:
                sql += " AND LOWER(c.doc_name) LIKE ?"
                params.append(f"%{doc_name.lower()}%")
            if category:
                sql += " AND LOWER(c.category) LIKE ?"
                params.append(f"%{category.lower()}%")
            sql += " ORDER BY rank ASC LIMIT ?"
            params.append(limit)
            rows = conn.execute(sql, params).fetchall()

        if not rows:
            # Fallback substring search
            like_terms = [t for t in re.findall(r"[0-9A-Za-zÀ-ÖØ-öø-ÿ]+", query) if len(t) >= 2][:3]
            if like_terms:
                sql = "SELECT id, doc_name, rel_path, category, page_num, content, 0.0 AS rank FROM chunks WHERE 1=1"
                params = []
                for term in like_terms:
                    sql += " AND LOWER(content) LIKE ?"
                    params.append(f"%{term.lower()}%")
                if doc_name:
                    sql += " AND LOWER(doc_name) LIKE ?"
                    params.append(f"%{doc_name.lower()}%")
                if category:
                    sql += " AND LOWER(category) LIKE ?"
                    params.append(f"%{category.lower()}%")
                sql += " LIMIT ?"
                params.append(limit)
                rows = conn.execute(sql, params).fetchall()

        return [
            {
                "chunk_id": r["id"],
                "doc_name": r["doc_name"],
                "rel_path": r["rel_path"],
                "category": r["category"],
                "page_num": r["page_num"],
                "content": r["content"],
            }
            for r in rows
        ]
    finally:
        conn.close()


def read_pdf_pages(doc_name: str, start_page: int = 1, end_page: Optional[int] = None) -> Dict[str, Any]:
    start = max(1, int(start_page or 1))
    end = max(start, int(end_page or start))
    end = min(end, start + 4)  # Cap at 5 pages per tool call to keep free-tier token budget tight
    conn = _get_conn()
    try:
        doc = conn.execute(
            "SELECT id, doc_name, category, page_count FROM documents WHERE LOWER(doc_name) LIKE ? ORDER BY LENGTH(doc_name) ASC LIMIT 1",
            (f"%{doc_name.lower()}%",),
        ).fetchone()
        if not doc:
            return {"error": f"Document introuvable pour '{doc_name}'."}

        chunks = conn.execute(
            """
            SELECT page_num, content
            FROM chunks
            WHERE doc_id = ? AND page_num BETWEEN ? AND ?
            ORDER BY page_num ASC, chunk_index ASC
            """,
            (doc["id"], start, end),
        ).fetchall()

        pages: Dict[int, List[str]] = {}
        for ch in chunks:
            pages.setdefault(ch["page_num"], []).append(ch["content"])

        return {
            "doc_name": doc["doc_name"],
            "category": doc["category"],
            "total_pages": doc["page_count"],
            "requested_range": [start, end],
            "pages": [
                {"page_num": p, "text": "\n".join(texts)}
                for p, texts in sorted(pages.items())
            ],
        }
    finally:
        conn.close()


def _execute_tool(name: str, arguments: Dict[str, Any]) -> str:
    if name == "list_fiscal_documents":
        res = list_fiscal_documents(
            category=arguments.get("category"),
            keyword=arguments.get("keyword"),
        )
        return json.dumps(res, ensure_ascii=False)
    if name == "search_fiscal_documents":
        res = search_fiscal_documents(
            query=arguments.get("query", ""),
            doc_name=arguments.get("doc_name"),
            limit=arguments.get("limit", 6),
        )
        return json.dumps(res, ensure_ascii=False)
    if name == "read_pdf_pages":
        res = read_pdf_pages(
            doc_name=arguments.get("doc_name", ""),
            start_page=arguments.get("start_page", 1),
            end_page=arguments.get("end_page"),
        )
        return json.dumps(res, ensure_ascii=False)
    return json.dumps({"error": f"Outil inconnu: {name}"}, ensure_ascii=False)


def _collect_sources_from_tool_result(tool_name: str, result_json: str, sources_map: Dict[tuple[str, int], Dict[str, Any]]) -> None:
    try:
        parsed = json.loads(result_json)
    except Exception:
        return
    if tool_name == "search_fiscal_documents" and isinstance(parsed, list):
        for item in parsed:
            key = (item["doc_name"], item["page_num"])
            if key not in sources_map:
                sources_map[key] = {
                    "doc_name": item["doc_name"],
                    "page_num": item["page_num"],
                    "category": item.get("category", ""),
                    "snippet": item.get("content", "")[:260],
                }
    elif tool_name == "read_pdf_pages" and isinstance(parsed, dict) and "pages" in parsed:
        for p in parsed["pages"]:
            key = (parsed["doc_name"], p["page_num"])
            if key not in sources_map:
                sources_map[key] = {
                    "doc_name": parsed["doc_name"],
                    "page_num": p["page_num"],
                    "category": parsed.get("category", ""),
                    "snippet": p.get("text", "")[:260],
                }


def ask_fiscal_agent(
    question: str,
    api_key: Optional[str] = None,
    model: str = DEFAULT_MODEL,
    selected_doc: Optional[str] = None,
    previous_interaction_id: Optional[str] = None,
) -> Dict[str, Any]:
    resolved_key = (api_key or "").strip() or os.environ.get("GEMINI_API_KEY", "").strip()
    if not resolved_key:
        raise ValueError(
            "Clé API Gemini manquante. Ajoutez GEMINI_API_KEY dans .env ou saisissez votre clé gratuite Google AI Studio dans l'interface."
        )

    valid_model_ids = {m["id"] for m in SUPPORTED_MODELS}
    if model not in valid_model_ids:
        model = DEFAULT_MODEL

    # Pre-retrieve relevant passages locally (costs 0 API quota & minimizes tool hops)
    initial_hits = search_fiscal_documents(
        query=question,
        doc_name=selected_doc or None,
        limit=6,
    )

    sources_map: Dict[tuple[str, int], Dict[str, Any]] = {}
    context_blocks: List[str] = []
    for hit in initial_hits:
        key = (hit["doc_name"], hit["page_num"])
        if key not in sources_map:
            sources_map[key] = {
                "doc_name": hit["doc_name"],
                "page_num": hit["page_num"],
                "category": hit["category"],
                "snippet": hit["content"][:260],
            }
        context_blocks.append(
            f"[Source: {hit['doc_name']} | Page {hit['page_num']} | Catégorie: {hit['category']}]\n{hit['content']}"
        )

    scope_note = (
        f"Document ciblé par l'utilisateur : {selected_doc}\n"
        if selected_doc
        else "Portée : ensemble des documents PDF du dossier Droit & Fiscalité.\n"
    )
    context_text = (
        "\n\n---\n\n".join(context_blocks)
        if context_blocks
        else "(Aucun passage trouvé via la recherche initiale par mots-clés — utilise les outils de recherche ou de lecture de pages.)"
    )

    prompt = (
        f"{scope_note}"
        f"Question de l'utilisateur : {question}\n\n"
        f"Extraits initiaux pertinents :\n{context_text}"
    )

    client = genai.Client(api_key=resolved_key)
    tool_trace: List[Dict[str, Any]] = []

    create_kwargs: Dict[str, Any] = {
        "model": model,
        "input": prompt,
        "system_instruction": SYSTEM_INSTRUCTION,
        "tools": TOOLS,
    }
    if previous_interaction_id:
        create_kwargs["previous_interaction_id"] = previous_interaction_id

    try:
        interaction = client.interactions.create(**create_kwargs)
    except Exception:
        # Retry once without previous_interaction_id in case the 1-day free-tier interaction expired
        if previous_interaction_id:
            create_kwargs.pop("previous_interaction_id", None)
            interaction = client.interactions.create(**create_kwargs)
        else:
            raise

    # Agentic function-calling loop (max 4 rounds to protect Free Tier RPM)
    for _ in range(4):
        function_calls = [
            step for step in (interaction.steps or []) if getattr(step, "type", None) == "function_call"
        ]
        if not function_calls:
            break

        tool_results_input = []
        for call in function_calls:
            args = dict(call.arguments or {})
            result_str = _execute_tool(call.name, args)
            _collect_sources_from_tool_result(call.name, result_str, sources_map)
            tool_trace.append({"tool": call.name, "arguments": args})
            tool_results_input.append(
                {
                    "type": "function_result",
                    "call_id": call.id,
                    "name": call.name,
                    "result": result_str,
                }
            )

        interaction = client.interactions.create(
            model=model,
            previous_interaction_id=interaction.id,
            system_instruction=SYSTEM_INSTRUCTION,
            tools=TOOLS,
            input=tool_results_input,
        )

    answer_text = interaction.output_text or "Aucune réponse générée par le modèle."
    return {
        "answer": answer_text,
        "interaction_id": interaction.id,
        "model": model,
        "sources": list(sources_map.values()),
        "tool_trace": tool_trace,
    }
