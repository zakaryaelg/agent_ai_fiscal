# ⚖️ FiscalAI — Assistant IA en Droit & Fiscalité (Gemini Free Tier)

Application web d'extraction et d'interrogation intelligente de documents PDF de **droit fiscal marocain** (Code Général des Impôts 2021–2025, Notes Circulaires DGI, Guides TVA, Lois de Finances, Loi 47-06, Douanes, CNSS, Droit des sociétés), propulsée par **Google Gemini (Free Tier)** et **SQLite FTS5**.

---

## 🏗️ Architecture du Projet

```mermaid
flowchart LR
    A["📚 Corpus PDF<br/>Droit & Fiscalité (80 PDFs)"] --> B["⚙️ extractor.py<br/>PyMuPDF + Nettoyage"]
    B --> C[("🗄️ SQLite FTS5<br/>fiscal_knowledge.db<br/>23 136 segments")]
    B --> D["📄 Synthèses<br/>JSON & Markdown"]
    U["👤 Utilisateur<br/>(Interface Web)"] --> F["🌐 FastAPI + UI<br/>app.py & index.html"]
    F --> G["🤖 Agent IA<br/>agent.py (google-genai)"]
    G <--> C
    G <--> H["✨ Gemini Interactions API<br/>gemini-4-hydrogen (Gratuit)"]
```

## 🔄 Fonctionnement de l'Agent IA (RAG + Tool Calling)

```mermaid
sequenceDiagram
    actor User as Utilisateur
    participant UI as Frontend Web
    participant API as FastAPI (/api/ask)
    participant DB as SQLite FTS5 (BM25)
    participant Gemini as Gemini 4 Hydrogen

    User->>UI: Pose une question fiscale (ou cible un PDF)
    UI->>API: POST /api/ask
    API->>DB: Pré-recherche plein texte (0 quota API)
    DB-->>API: Top 6 passages + numéros de pages
    API->>Gemini: client.interactions.create(prompt + outils)
    opt Besoin de plus de détails
        Gemini-->>API: function_call (search_fiscal_documents / read_pdf_pages)
        API->>DB: Lecture des pages exactes
        DB-->>API: Texte des pages
        API->>Gemini: function_result
    end
    Gemini-->>API: Réponse structurée avec citations [PDF, p. X]
    API-->>UI: Réponse + badges sources cliquables
```

---

## 📊 Corpus Extrait & Indexé

| Indicateur | Valeur |
|---|---|
| **Documents PDF indexés** | **80** |
| **Pages totales analysées** | **13 161** (dont 12 883 avec texte extractible) |
| **Segments indexés (FTS5 BM25)** | **23 136** |
| **Modèles Gemini supportés (Gratuit)** | `gemini-4-hydrogen`, `gemini-3.5-flash-lite` |

### Répartition par catégorie juridique
| Catégorie | Nombre de PDFs |
|---|---|
| Loi de Finances & Budget | 32 |
| Droit Commercial, Sociétés & Réglementation | 17 |
| Notes Circulaires & Doctrine DGI | 13 |
| Modèles, Statuts & Liasses | 7 |
| Code Général des Impôts (CGI 2021–2025) | 5 |
| Fiscalité Locale, Douanes & Change | 3 |
| Droit Social & CNSS | 2 |
| TVA & Remboursement | 1 |

---

## ✨ Fonctionnalités Principales

1. **Agent Conversationnel Fiscal** : Posez vos questions sur l'ensemble du corpus ou ciblez un PDF spécifique (ex. *Code Général des impôts 2025.pdf*), avec mémoire conversationnelle (`previous_interaction_id`).
2. **Citations Vérifiables** : Chaque réponse cite le PDF et la page exacte (`[Nom.pdf, p. X]`). Cliquer sur une source ouvre un aperçu de la page extraite.
3. **Explorateur & Recherche Hors-Ligne** : Parcourez les 80 documents, filtrez par thématique fiscale (IS, IR, TVA, RAS, CNSS, Fiscalité locale...) et effectuez des recherches plein texte sans consommer de quota API.
4. **Import PDF à chaud** : Ajoutez de nouveaux fichiers `.pdf` directement depuis l'interface web.

---

## 🚀 Lancement en Local

```bash
cd agent_ai
pip install -r requirements.txt
python app.py
```

Ouvrez ensuite **`http://127.0.0.1:8000`** dans votre navigateur.

### Configuration de la clé API Gemini (gratuite)
1. Créez une clé gratuite sur [Google AI Studio](https://aistudio.google.com/apikey).
2. Soit vous copiez `.env.example` vers `.env` avec `GEMINI_API_KEY=votre_cle`, soit vous saisissez directement votre clé dans la barre latérale de l'interface web.

---

## 🌍 Déploiement Web Gratuit depuis GitHub

GitHub Pages n'héberge que des sites statiques (sans Python). Pour partager une **URL web interactive** avec votre professeur :

### Option A — Render (Recommandé, 100 % gratuit)
1. Poussez ce dossier (`agent_ai`) sur un dépôt GitHub (`.gitignore` exclut automatiquement les 478 Mo de PDFs bruts tout en conservant `data/fiscal_knowledge.db` de 56 Mo, donc le moteur de recherche fonctionne immédiatement).
2. Sur [Render.com](https://render.com), cliquez sur **New → Blueprint** (ou **Web Service**) et connectez votre dépôt GitHub (`render.yaml` est déjà configuré).
3. Ajoutez optionnellement `GEMINI_API_KEY` dans les variables d'environnement Render (ou laissez l'utilisateur saisir sa clé dans l'interface).

### Option B — Hugging Face Spaces (Docker gratuit)
1. Créez un Space **Docker** sur Hugging Face et liez/poussez ce dépôt (`Dockerfile` écoute automatiquement sur le port `7860`).

### Option C — GitHub Codespaces (Exécution 1-clic sur GitHub)
Ouvrez le dépôt sur GitHub → **Code → Codespaces → Create codespace**, puis exécutez `python app.py` et ouvrez le port `8000` redirigé.
