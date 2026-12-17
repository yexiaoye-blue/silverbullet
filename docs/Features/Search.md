---
description: "Search the full text of a space."
tags: glossary maturity/beta
references:
- libraries/Library/Std/APIs/Search.md
- server-search/src/fulltext/mod.rs
- server-search/src/semantic/mod.rs
- server-search/src/limits.rs
---
Search searches the text of every page in your space. Open it from the command palette or press `Ctrl-Shift-f` (`Cmd-Shift-f` on macOS). Each result shows the page name and an excerpt with the matching words highlighted.

Reopening search brings back your last query and its results in that browser tab, selected so you can type over it.

# Segments
Like the [[Space Tree]], search has three segments:
* **Content** searches pages outside `Library/`.
* **Library** searches [[Library Page|Library pages]].
* **All** searches every page.

# Modes
The dropdown next to the input chooses how your query is matched:
* **All words** finds pages that contain every word you typed, in any order, in the page or its name.
* **Exact phrase** finds the words exactly as typed, next to each other.
* **Semantic** (spaces with semantic search only) finds pages about what you typed, also in other words or another language. When no page contains all the words, the similar pages **All words** would show come after the meaning matches, or alone when nothing matches by meaning.

# Languages
**All words** and **Exact phrase** handle these languages fully:
* English, Dutch, German, Spanish and French: **All words** also finds a word’s other forms (`bikes` finds `bike`).
* Arabic: **All words** also finds a word’s other forms on pages written mostly in Arabic (`مكتبة` finds `المكتبة`), and both modes ignore how it is spelled: alef with or without hamza or madda, ة or ه, ى or ي, short vowel marks and tatweel.
* Chinese, Japanese and Korean: words are found inside text without spaces, so `東京` finds `東京タワー`.

In languages written in the Latin alphabet, a word typed without its accents also finds it with them (`zolw` finds `żółw`, `cafe` finds `café`). Pages with the accents as you typed them come first.

In other languages, such as Polish, Russian or Turkish, search finds words only in the form you typed: `żółwie` doesn’t find `żółw`. In spaces with semantic search, **Semantic** finds them in any form.

# What is searched
Search covers the Markdown pages in your space, up to 1 MiB each. Built-in library pages bundled with SilverBullet and attachments are not searched.

# The search index
The server keeps a full-text index of the space and updates it as pages change, usually within a second. After the server starts, it builds or catches up the index in the background. Until that finishes, results come with a “Search index building” notice and may be incomplete.

Where the index lives:
* On a server, under `search/indexes/` in the server’s data folder, so restarts reuse it.
* In SilverBullet Desktop, in the app’s data folder.
* On a site served with `silverbullet publish`, in memory only, rebuilt each time the server starts. Such a site has no semantic search. See [[Publishing#Search]].

# Semantic search
When enabled (default off), SilverBullet offers semantic search — search based on meaning. The two built-in models run locally on the server or desktop. This fork also supports the optional [[#External Granite API]], which sends text to a separate service. On a server, an administrator turns it on in the dashboard. Desktop is covered under [[#SilverBullet Desktop]].

1. In the dashboard, open **Settings** → **Search** and choose a model.
2. To keep a space on full-text search only, open its settings, go to **Search** and uncheck **Semantic search**.

SilverBullet downloads a built-in model once when you select it. Choosing a model turns semantic search on for every space by default. The dashboard asks first, saying how many spaces will build a semantic index.

Once the semantic index is ready, a **Related Pages** panel becomes available (toggle it with `Navigate: Related Pages`). It lists up to 5 content pages, each with a formatted excerpt from its closest matching passage. From [[Reference/Space Lua]], `search.related()` returns the same list (see [[API/search]]).

* **`granite-embedding-97m-multilingual-r2` (default):** 52 languages (and 200+ with less training), a 220 MB download and about 490 MB of memory.
* **`multilingual-e5-small`:** About 100 languages, a 488 MB download and about 590 MB of memory.

Granite Embedding 97M Multilingual R2 (IBM, Apache-2.0) is the recommended model and comes first in the list. It finds paraphrases and pages in other languages better. Multilingual E5 Small (MIT) stays available, and a server, space or Desktop already set to it keeps using it. Switching to another model builds new semantic indexes.

Semantic search is good at paraphrases, questions and other languages. For names, codes and exact wording, **All words** and **Exact phrase** stay the better choice.

## External Granite API
This fork can call a shared, OpenAI-compatible embeddings service. Build SilverBullet from this branch. The stock 3.0.1 image ignores these variables.

**Privacy.** When selected, the service receives page names, Markdown chunks (including frontmatter) and semantic queries from all participating spaces. Review eligible spaces and the service's access and retention policies before switching. SilverBullet keeps the search indexes on its own server. The API receives no SilverBullet access token.

1. Serve `ibm-granite/granite-embedding-97m-multilingual-r2` with CLS pooling and at least 768 tokens per input. The endpoint must accept POST with `model`, `input` (an array of up to two strings) and `encoding_format` set to `float`. Return one zero-based `index` and a 384-element `embedding` per item in `data`. The client normalizes each vector. Other models can require different prompts, windows and similarity thresholds.
2. Set these environment variables on the SilverBullet server and restart it. Replace the example URL with the exact endpoint. Inject the optional `SB_EMBEDDINGS_API_KEY` as a private server secret for Bearer authentication. Keep it out of URLs, notes and Git.
3. In **Settings → Search**, select **Granite Embedding 97M Multilingual R2 (external API)**. Check indexing in **Status**. Try a semantic query in the web UI or MCP `search` with `mode` set to `semantic`. To stop using the API, select **None** or a local model before removing the environment variables.

```dotenv
SB_EMBEDDINGS_URL=https://embedding.example.org/v1/embeddings
SB_EMBEDDINGS_MODEL=ibm-granite/granite-embedding-97m-multilingual-r2
SB_EMBEDDINGS_REVISION=1
```

Only the URL is required. Use HTTPS. Loopback HTTP works for testing. For HTTP over an isolated private network, explicitly set `SB_EMBEDDINGS_ALLOW_HTTP=true` and account for plaintext traffic. The client rejects redirects, URL credentials, query strings and fragments. Allow for a one-second connection timeout and a three-second request timeout.

The model name can be a serving alias. Change the revision when replacing weights or changing preprocessing under the same name. Changing the URL, model name or revision invalidates the external index on restart. Rotating the key alone keeps the index. The external provider splits passages at UTF-8 boundaries within 704 bytes, including up to 176 bytes from the end of the page name and its newline. Long semantic queries use their first 704 bytes up to a character boundary. The server sends at most two inputs per request to keep CPU indexing batches short. It downloads no local tokenizer or weights.

## Space size
Once a model is configured, spaces with up to 5,000 Markdown pages are eligible for semantic search by default. Larger spaces require explicit opt-in. A space that grows past this threshold keeps its existing semantic search and shows a warning about relevance. 5,000 is a default policy threshold, not a hard page limit. Full-text search remains available.

## SilverBullet Desktop
Open **Settings → Advanced** and choose a model under **Semantic search**. The download starts right away. Semantic search is then on for every space. To keep a space on full-text search only, open its settings, go to **Advanced** and uncheck **Semantic search**. The same 5,000-page rule applies. Changing the model reloads the open spaces, after asking first. The model and the indexes live in the app’s data folder.

# Space Lua and the command line
The same search is available from [[Reference/Space Lua]] as `search.status()` and `search.find()`. See [[API/search]].

From the command line, run it with `sb lua` (see [[Integrations/CLI]]):

```bash
sb lua 'search.find("garden plan")'
sb lua 'search.find("flat tire", {mode = "phrase", limit = 10})'
```

The result is JSON with `items` (each with `page`, `line`, `excerpt` and more) and `total`.
