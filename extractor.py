"""PDF extraction and SQLite FTS5 indexing for the Droit & Fiscalité corpus."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

import pymupdf as fitz

BASE_DIR = Path(__file__).resolve().parent
CORPUS_DIR = BASE_DIR / "Droit & Fiscalité"
UPLOADS_DIR = BASE_DIR / "uploads"
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "fiscal_knowledge.db"
SUMMARY_JSON_PATH = DATA_DIR / "extracted_fiscal_summary.json"
SUMMARY_MD_PATH = DATA_DIR / "extracted_fiscal_summary.md"

FISCAL_KEYWORDS = {
    "IS (Impôt sur les Sociétés)": [r"\bimp[oô]t\s+sur\s+les\s+soci[eé]t[eé]s\b", r"\bI\.?S\.?\b"],
    "IR (Impôt sur le Revenu)": [r"\bimp[oô]t\s+sur\s+le\s+revenu\b", r"\bI\.?R\.?\b"],
    "TVA (Taxe sur la Valeur Ajoutée)": [r"\btaxe\s+sur\s+la\s+valeur\s+ajout[eé]e\b", r"\bT\.?V\.?A\.?\b"],
    "Droits d'Enregistrement & Timbre": [r"\bdroits?\s+d['’]enregistrement\b", r"\bdroits?\s+de\s+timbre\b"],
    "Retenue à la Source (RAS)": [r"\bretenue\s+[aà]\s+la\s+source\b", r"\bR\.?A\.?S\.?\b"],
    "Fiscalité Locale": [r"\btaxe\s+professionnelle\b", r"\btaxe\s+d['’]habitation\b", r"\bcollectivit[eé]s\s+locales\b"],
    "Douanes & Change": [r"\bdouanes?\b", r"\bimp[oô]ts\s+indirects\b", r"\bop[eé]rations\s+de\s+change\b"],
    "CNSS & Sécurité Sociale": [r"\bC\.?N\.?S\.?S\.?\b", r"\bs[eé]curit[eé]\s+sociale\b", r"\bindemnit[eé]s\s+exon[eé]r[eé]es\b"],
    "Contrôle & Contentieux Fiscal": [r"\bcontr[oô]le\s+fiscal\b", r"\bv[eé]rification\s+de\s+comptabilit[eé]\b", r"\brectification\b"],
    "Exonérations & Incitations": [r"\bexon[eé]ration\b", r"\br[eé]duction\s+d['’]imp[oô]t\b", r"\bcr[eé]dit\s+d['’]imp[oô]t\b"],
}

ARTICLE_RE = re.compile(r"\b(?:Article|Art\.?)\s+(\d+(?:\s*(?:bis|ter|quater|[A-Z]))?)\b", re.IGNORECASE)


def classify_document(rel_path: str) -> str:
    lower = rel_path.lower()
    if "code général des impôts" in lower or "code general des impots" in lower:
        return "Code Général des Impôts (CGI)"
    if "note circulaire" in lower or "note de services" in lower or "note ras" in lower:
        return "Notes Circulaires & Doctrine DGI"
    if "tva" in lower:
        return "TVA & Remboursement"
    if "loi de finances" in lower or "plf" in lower or "lf " in lower or "budget" in lower or "rapport" in lower or "dépenses" in lower or "meF".lower() in lower:
        return "Loi de Finances & Budget"
    if "douanes" in lower or "change" in lower or "47-06" in lower or "bkam" in lower:
        return "Fiscalité Locale, Douanes & Change"
    if "cnss" in lower or "travail" in lower or "sécurité sociale" in lower or "securite sociale" in lower:
        return "Droit Social & CNSS"
    if "liasse" in lower or "pv " in lower or "status" in lower:
        return "Modèles, Statuts & Liasses"
    return "Droit Commercial, Sociétés & Réglementation"


def clean_text(text: str) -> str:
    text = text.replace("\x00", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def chunk_page_text(text: str, max_chars: int = 1800, overlap: int = 200) -> List[str]:
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]
    chunks: List[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + max_chars)
        if end < len(text):
            split_pos = text.rfind("\n", start + max_chars // 2, end)
            if split_pos == -1:
                split_pos = text.rfind(" ", start + max_chars // 2, end)
            if split_pos != -1 and split_pos > start:
                end = split_pos
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break
        start = max(start + 1, end - overlap)
    return chunks


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        PRAGMA journal_mode = WAL;
        PRAGMA synchronous = NORMAL;

        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_name TEXT NOT NULL,
            rel_path TEXT NOT NULL UNIQUE,
            source_folder TEXT NOT NULL,
            category TEXT NOT NULL,
            file_size INTEGER NOT NULL,
            mtime REAL NOT NULL,
            sha256 TEXT NOT NULL,
            page_count INTEGER NOT NULL,
            pages_with_text INTEGER NOT NULL,
            char_count INTEGER NOT NULL,
            topics_json TEXT NOT NULL,
            sample_articles_json TEXT NOT NULL,
            summary_excerpt TEXT NOT NULL,
            indexed_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            doc_name TEXT NOT NULL,
            rel_path TEXT NOT NULL,
            category TEXT NOT NULL,
            page_num INTEGER NOT NULL,
            chunk_index INTEGER NOT NULL,
            content TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_chunks_doc_page ON chunks(doc_id, page_num);

        CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
            content,
            doc_name,
            category,
            content='chunks',
            content_rowid='id',
            tokenize='unicode61 remove_diacritics 2'
        );

        CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
            INSERT INTO chunks_fts(rowid, content, doc_name, category)
            VALUES (new.id, new.content, new.doc_name, new.category);
        END;

        CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
            INSERT INTO chunks_fts(chunks_fts, rowid, content, doc_name, category)
            VALUES ('delete', old.id, old.content, old.doc_name, old.category);
        END;
        """
    )
    conn.commit()


def detect_topics_and_articles(full_text_sample: str) -> tuple[List[str], List[str]]:
    topics: List[str] = []
    for label, patterns in FISCAL_KEYWORDS.items():
        if any(re.search(pat, full_text_sample, re.IGNORECASE) for pat in patterns):
            topics.append(label)
    articles_found: List[str] = []
    seen = set()
    for match in ARTICLE_RE.findall(full_text_sample):
        norm = re.sub(r"\s+", " ", match.strip())
        if norm not in seen:
            seen.add(norm)
            articles_found.append(f"Art. {norm}")
        if len(articles_found) >= 20:
            break
    return topics, articles_found


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def iter_pdf_files() -> List[tuple[Path, str, str]]:
    files: List[tuple[Path, str, str]] = []
    for folder_label, root in [("Droit & Fiscalité", CORPUS_DIR), ("uploads", UPLOADS_DIR)]:
        if not root.exists():
            continue
        for pdf_path in sorted(root.rglob("*.pdf")):
            rel = str(pdf_path.relative_to(BASE_DIR)).replace("\\", "/")
            files.append((pdf_path, rel, folder_label))
    return files


def extract_and_index(force_reindex: bool = False, progress_cb=None) -> Dict[str, Any]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    init_db(conn)

    pdf_entries = iter_pdf_files()
    existing = {
        row["rel_path"]: dict(row)
        for row in conn.execute("SELECT id, rel_path, source_folder, file_size, mtime FROM documents").fetchall()
    }
    current_paths = {rel for _, rel, _ in pdf_entries}

    # Only prune deleted files for source folders that actually exist on disk
    # (preserves pre-indexed corpus when deployed remotely without raw PDFs)
    for rel_path, row in existing.items():
        folder = row["source_folder"]
        if folder == "Droit & Fiscalité" and not CORPUS_DIR.exists():
            continue
        if folder == "uploads" and not UPLOADS_DIR.exists():
            continue
        if rel_path not in current_paths:
            conn.execute("DELETE FROM documents WHERE id = ?", (row["id"],))
    conn.commit()

    indexed_count = 0
    skipped_count = 0
    error_files: List[Dict[str, str]] = []
    total_files = len(pdf_entries)

    for idx, (pdf_path, rel_path, folder_label) in enumerate(pdf_entries, start=1):
        stat = pdf_path.stat()
        prev = existing.get(rel_path)
        if (
            not force_reindex
            and prev is not None
            and prev["file_size"] == stat.st_size
            and abs(prev["mtime"] - stat.st_mtime) < 1e-6
        ):
            skipped_count += 1
            continue

        if progress_cb:
            progress_cb(idx, total_files, pdf_path.name)

        try:
            doc = fitz.open(pdf_path)
        except Exception as exc:
            error_files.append({"file": rel_path, "error": str(exc)})
            continue

        try:
            if prev is not None:
                conn.execute("DELETE FROM documents WHERE id = ?", (prev["id"],))

            category = classify_document(rel_path)
            page_count = len(doc)
            pages_with_text = 0
            char_count = 0
            sample_parts: List[str] = []
            excerpt_parts: List[str] = []
            chunk_rows: List[tuple[str, str, str, int, int, str]] = []

            for page_idx in range(page_count):
                raw_text = doc[page_idx].get_text("text") or ""
                cleaned = clean_text(raw_text)
                if not cleaned:
                    continue
                pages_with_text += 1
                char_count += len(cleaned)
                if len(sample_parts) < 35:
                    sample_parts.append(cleaned)
                if len("\n".join(excerpt_parts)) < 900 and len(cleaned) > 40:
                    excerpt_parts.append(cleaned[:450])
                for c_idx, chunk in enumerate(chunk_page_text(cleaned)):
                    chunk_rows.append((pdf_path.name, rel_path, category, page_idx + 1, c_idx, chunk))

            sample_blob = "\n".join(sample_parts)
            topics, sample_articles = detect_topics_and_articles(sample_blob)
            summary_excerpt = "\n...\n".join(excerpt_parts)[:900] if excerpt_parts else "(Document scanné ou sans texte extractible)"

            cur = conn.execute(
                """
                INSERT INTO documents (
                    doc_name, rel_path, source_folder, category, file_size, mtime, sha256,
                    page_count, pages_with_text, char_count, topics_json, sample_articles_json,
                    summary_excerpt, indexed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pdf_path.name,
                    rel_path,
                    folder_label,
                    category,
                    stat.st_size,
                    stat.st_mtime,
                    sha256_file(pdf_path),
                    page_count,
                    pages_with_text,
                    char_count,
                    json.dumps(topics, ensure_ascii=False),
                    json.dumps(sample_articles, ensure_ascii=False),
                    summary_excerpt,
                    time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                ),
            )
            doc_id = cur.lastrowid
            conn.executemany(
                """
                INSERT INTO chunks (doc_id, doc_name, rel_path, category, page_num, chunk_index, content)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [(doc_id, *row) for row in chunk_rows],
            )
            conn.commit()
            indexed_count += 1
        except Exception as exc:
            conn.rollback()
            error_files.append({"file": rel_path, "error": str(exc)})
        finally:
            doc.close()

    summary = build_and_save_summary(conn, indexed_count, skipped_count, error_files)
    conn.close()
    return summary


def build_and_save_summary(
    conn: sqlite3.Connection,
    indexed_count: int = 0,
    skipped_count: int = 0,
    error_files: Optional[List[Dict[str, str]]] = None,
) -> Dict[str, Any]:
    docs = conn.execute(
        """
        SELECT id, doc_name, rel_path, source_folder, category, file_size, page_count,
               pages_with_text, char_count, topics_json, sample_articles_json, summary_excerpt, indexed_at
        FROM documents
        ORDER BY category, doc_name
        """
    ).fetchall()

    total_chunks = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    cat_counts: Counter = Counter()
    topic_counts: Counter = Counter()
    doc_list: List[Dict[str, Any]] = []

    for row in docs:
        topics = json.loads(row["topics_json"])
        articles = json.loads(row["sample_articles_json"])
        cat_counts[row["category"]] += 1
        for t in topics:
            topic_counts[t] += 1
        doc_list.append(
            {
                "id": row["id"],
                "doc_name": row["doc_name"],
                "rel_path": row["rel_path"],
                "source_folder": row["source_folder"],
                "category": row["category"],
                "file_size_mb": round(row["file_size"] / (1024 * 1024), 2),
                "page_count": row["page_count"],
                "pages_with_text": row["pages_with_text"],
                "char_count": row["char_count"],
                "topics": topics,
                "sample_articles": articles,
                "summary_excerpt": row["summary_excerpt"],
                "indexed_at": row["indexed_at"],
            }
        )

    summary = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "total_documents": len(doc_list),
        "total_pages": sum(d["page_count"] for d in doc_list),
        "total_pages_with_text": sum(d["pages_with_text"] for d in doc_list),
        "total_chunks": total_chunks,
        "newly_indexed": indexed_count,
        "unchanged_skipped": skipped_count,
        "errors": error_files or [],
        "categories": dict(cat_counts.most_common()),
        "fiscal_topics_coverage": dict(topic_counts.most_common()),
        "documents": doc_list,
    }

    SUMMARY_JSON_PATH.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    md_lines = [
        "# Extraction Droit & Fiscalité — Synthèse du Corpus PDF",
        "",
        f"- **Documents indexés** : {summary['total_documents']}",
        f"- **Pages totales** : {summary['total_pages']} ({summary['total_pages_with_text']} avec texte extractible)",
        f"- **Segments (chunks FTS5)** : {summary['total_chunks']}",
        "",
        "## Répartition par catégorie",
    ]
    for cat, count in summary["categories"].items():
        md_lines.append(f"- **{cat}** : {count} PDF(s)")
    md_lines.extend(["", "## Thématiques fiscales détectées"])
    for topic, count in summary["fiscal_topics_coverage"].items():
        md_lines.append(f"- **{topic}** : présent dans {count} document(s)")
    md_lines.extend(["", "## Liste des documents extraits"])
    for d in doc_list:
        topics_str = ", ".join(d["topics"][:5]) if d["topics"] else "Aucun mot-clé fiscal majeur détecté"
        md_lines.append(
            f"- **{d['doc_name']}** (`{d['category']}`, {d['page_count']} pages, {d['file_size_mb']} Mo) — {topics_str}"
        )

    SUMMARY_MD_PATH.write_text("\n".join(md_lines), encoding="utf-8")
    return summary


if __name__ == "__main__":
    def _progress(idx: int, total: int, name: str) -> None:
        print(f"[{idx}/{total}] Extraction: {name}")

    result = extract_and_index(progress_cb=_progress)
    print(
        f"\nTerminé: {result['total_documents']} PDFs, "
        f"{result['total_pages']} pages, {result['total_chunks']} chunks indexés."
    )
    if result["errors"]:
        print(f"Erreurs ({len(result['errors'])}):", result["errors"])
