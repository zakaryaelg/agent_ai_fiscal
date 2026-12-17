"""Streamlit Community Cloud entrypoint for FiscalAI (zero-card free hosting)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List

import streamlit as st

from agent import (
    DEFAULT_MODEL,
    SUPPORTED_MODELS,
    ask_fiscal_agent,
    read_pdf_pages,
    search_fiscal_documents,
)
from extractor import (
    SUMMARY_JSON_PATH,
    UPLOADS_DIR,
    extract_and_index,
)

st.set_page_config(
    page_title="FiscalAI — Agent Droit & Fiscalité",
    page_icon="⚖️",
    layout="wide",
)


@st.cache_data(show_spinner=False)
def load_summary() -> Dict[str, Any]:
    if SUMMARY_JSON_PATH.exists():
        return json.loads(SUMMARY_JSON_PATH.read_text(encoding="utf-8"))
    return {
        "total_documents": 0,
        "total_pages": 0,
        "total_pages_with_text": 0,
        "total_chunks": 0,
        "categories": {},
        "fiscal_topics_coverage": {},
        "documents": [],
    }


def get_secret_api_key() -> str:
    try:
        val = st.secrets.get("GEMINI_API_KEY", "")
        if val:
            return str(val).strip()
    except Exception:
        pass
    return os.environ.get("GEMINI_API_KEY", "").strip()


def init_session_state() -> None:
    if "messages" not in st.session_state:
        st.session_state.messages = []
    if "previous_interaction_id" not in st.session_state:
        st.session_state.previous_interaction_id = None
    if "pending_question" not in st.session_state:
        st.session_state.pending_question = None


init_session_state()
summary = load_summary()
documents: List[Dict[str, Any]] = summary.get("documents", [])
env_or_secret_key = get_secret_api_key()

# ─── Sidebar ───
with st.sidebar:
    st.title("⚖️ FiscalAI")
    st.caption("Agent IA · Droit & Fiscalité (PDF)")
    st.info(f"📚 **{summary.get('total_documents', 0)} PDFs** · **{summary.get('total_pages', 0):,} pages**".replace(",", " "))

    model_options = {m["id"]: m["label"] for m in SUPPORTED_MODELS}
    selected_model = st.selectbox(
        "Modèle Gemini (Free Tier)",
        options=list(model_options.keys()),
        format_func=lambda k: model_options[k],
        index=0,
    )

    ui_api_key = st.text_input(
        "Clé API Gemini (optionnel si configurée)",
        type="password",
        placeholder="AIza...",
        help="Clé gratuite sur https://aistudio.google.com/apikey",
    )
    effective_key = ui_api_key.strip() or env_or_secret_key
    if ui_api_key.strip():
        st.success("Clé API saisie prête.")
    elif env_or_secret_key:
        st.success("Clé GEMINI_API_KEY configurée côté serveur.")
    else:
        st.warning("Ajoutez une clé gratuite Google AI Studio pour poser des questions.")
        st.markdown("[Obtenir une clé gratuite ↗](https://aistudio.google.com/apikey)")

    st.divider()

    doc_names = ["Tous les PDF (Droit & Fiscalité)"] + [d["doc_name"] for d in documents]
    selected_scope = st.selectbox("Cibler un PDF précis", options=doc_names)
    selected_doc = None if selected_scope.startswith("Tous les PDF") else selected_scope

    if st.button("🔄 Nouvelle conversation", use_container_width=True):
        st.session_state.messages = []
        st.session_state.previous_interaction_id = None
        st.rerun()

    st.divider()

    uploaded_file = st.file_uploader("Ajouter un PDF fiscal", type=["pdf"])
    if uploaded_file is not None and st.button("Importer & Indexer le PDF", use_container_width=True):
        UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
        dest = UPLOADS_DIR / Path(uploaded_file.name).name
        dest.write_bytes(uploaded_file.getvalue())
        with st.spinner("Extraction et indexation du PDF..."):
            res = extract_and_index(force_reindex=False)
        load_summary.clear()
        st.success(f"✓ {dest.name} indexé ({res['total_documents']} PDFs au total).")
        st.rerun()


# ─── Main Tabs ───
tab_chat, tab_explorer = st.tabs(["💬 Agent IA (Questions PDF)", "📚 Informations Extraites & Recherche"])

with tab_chat:
    st.subheader("Assistant IA en Droit & Fiscalité")
    if selected_doc:
        st.caption(f"Portée actuelle : **{selected_doc}**")
    else:
        st.caption("Portée actuelle : **Tous les documents (Droit & Fiscalité)**")

    if not st.session_state.messages:
        st.markdown(
            "Posez vos questions sur le **Code Général des Impôts (2021–2025)**, les **Notes Circulaires DGI**, "
            "la **TVA**, les **Lois de Finances**, la **CNSS** ou le **Droit des Sociétés**."
        )
        starters = [
            ("📊 Taux de l'IS dans le CGI 2025", "Quels sont les taux de l'Impôt sur les Sociétés (IS) dans le Code Général des Impôts 2025 ?"),
            ("📜 Principales mesures fiscales LF 2025", "Quelles sont les principales mesures fiscales de la Loi de Finances 2025 ?"),
            ("🧾 Retenue à la source sur la TVA", "Comment fonctionne la retenue à la source sur la TVA selon la Note RAS TVA ?"),
            ("💶 Remboursement de la TVA", "Quelles sont les conditions et pièces pour le remboursement de la TVA selon le guide DGI ?"),
        ]
        cols = st.columns(2)
        for idx, (label, q_text) in enumerate(starters):
            if cols[idx % 2].button(label, use_container_width=True, key=f"starter_{idx}"):
                st.session_state.pending_question = q_text

    for m_idx, msg in enumerate(st.session_state.messages):
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])
            if msg.get("tool_trace"):
                tools_str = ", ".join(t["tool"] for t in msg["tool_trace"])
                st.caption(f"Outils consultés : {tools_str}")
            if msg.get("sources"):
                with st.expander(f"📄 Sources PDF consultées ({len(msg['sources'])})"):
                    for s_idx, src in enumerate(msg["sources"][:8]):
                        st.markdown(f"**{src['doc_name']} — Page {src['page_num']}** ({src.get('category', '')})")
                        st.caption(src.get("snippet", ""))
                        if st.button(
                            f"Lire page {src['page_num']}",
                            key=f"read_{m_idx}_{s_idx}_{src['doc_name']}_{src['page_num']}",
                        ):
                            page_data = read_pdf_pages(src["doc_name"], src["page_num"], src["page_num"])
                            for p in page_data.get("pages", []):
                                st.text_area(
                                    f"{src['doc_name']} (p. {p['page_num']})",
                                    p["text"],
                                    height=220,
                                    key=f"ta_{m_idx}_{s_idx}_{p['page_num']}",
                                )

    prompt_input = st.chat_input("Posez une question sur un PDF, un article du CGI, la TVA, l'IS, l'IR, la CNSS...")
    question = st.session_state.pending_question or prompt_input
    st.session_state.pending_question = None

    if question:
        st.session_state.messages.append({"role": "user", "content": question})
        with st.chat_message("user"):
            st.markdown(question)

        with st.chat_message("assistant"):
            if not effective_key:
                err_msg = "⚠️ Clé API Gemini manquante. Saisissez votre clé gratuite Google AI Studio dans la barre latérale (ou configurez `GEMINI_API_KEY` dans Secrets)."
                st.error(err_msg)
                st.session_state.messages.append({"role": "assistant", "content": err_msg})
            else:
                with st.spinner("Recherche dans les PDF fiscaux et rédaction via Gemini..."):
                    try:
                        res = ask_fiscal_agent(
                            question=question,
                            api_key=effective_key,
                            model=selected_model or DEFAULT_MODEL,
                            selected_doc=selected_doc,
                            previous_interaction_id=st.session_state.previous_interaction_id,
                        )
                        st.session_state.previous_interaction_id = res.get("interaction_id")
                        st.markdown(res["answer"])
                        if res.get("tool_trace"):
                            st.caption("Outils consultés : " + ", ".join(t["tool"] for t in res["tool_trace"]))
                        if res.get("sources"):
                            with st.expander(f"📄 Sources PDF consultées ({len(res['sources'])})"):
                                for src in res["sources"][:8]:
                                    st.markdown(f"**{src['doc_name']} — Page {src['page_num']}** ({src.get('category', '')})")
                                    st.caption(src.get("snippet", ""))
                        st.session_state.messages.append(
                            {
                                "role": "assistant",
                                "content": res["answer"],
                                "sources": res.get("sources", []),
                                "tool_trace": res.get("tool_trace", []),
                            }
                        )
                    except Exception as exc:
                        msg_err = str(exc)
                        if "429" in msg_err or "RESOURCE_EXHAUSTED" in msg_err or "quota" in msg_err.lower():
                            friendly = "Limite gratuite Gemini atteinte (RPM/RPD). Patientez quelques secondes ou passez sur `gemini-3.5-flash-lite`."
                        else:
                            friendly = f"Erreur Gemini : {msg_err}"
                        st.error(friendly)
                        st.session_state.messages.append({"role": "assistant", "content": friendly})


with tab_explorer:
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Documents PDF", summary.get("total_documents", 0))
    c2.metric("Pages extraites", summary.get("total_pages", 0))
    c3.metric("Segments FTS5", summary.get("total_chunks", 0))
    c4.metric("Catégories", len(summary.get("categories", {})))

    st.subheader("Recherche plein texte instantanée (sans quota API)")
    fts_q = st.text_input("Rechercher un mot-clé ou article", placeholder="Ex: exonération TVA, taux IS 2025, article 6, indemnités CNSS...")
    if fts_q.strip():
        hits = search_fiscal_documents(query=fts_q.strip(), doc_name=selected_doc, limit=10)
        if not hits:
            st.info(f"Aucun résultat pour « {fts_q} ».")
        else:
            for idx, hit in enumerate(hits):
                with st.expander(f"📄 {hit['doc_name']} — Page {hit['page_num']} ({hit['category']})"):
                    st.write(hit["content"])

    st.subheader("Thématiques fiscales détectées")
    topics_cov = summary.get("fiscal_topics_coverage", {})
    if topics_cov:
        st.write(" · ".join(f"**{t}** ({cnt})" for t, cnt in topics_cov.items()))

    st.subheader(f"Documents PDF indexés ({len(documents)})")
    doc_filter_text = st.text_input("Filtrer les PDF par nom, catégorie ou thème", key="doc_filter_explorer")
    filtered_docs = documents
    if doc_filter_text.strip():
        ql = doc_filter_text.strip().lower()
        filtered_docs = [
            d for d in documents
            if ql in d["doc_name"].lower()
            or ql in d["category"].lower()
            or any(ql in t.lower() for t in d.get("topics", []))
        ]

    for d in filtered_docs:
        with st.expander(f"📘 {d['doc_name']} — {d['category']} ({d['page_count']} p., {d['file_size_mb']} Mo)"):
            if d.get("topics"):
                st.caption("Thèmes : " + ", ".join(d["topics"]))
            if d.get("sample_articles"):
                st.caption("Articles détectés : " + ", ".join(d["sample_articles"][:10]))
            st.write(d.get("summary_excerpt", ""))
