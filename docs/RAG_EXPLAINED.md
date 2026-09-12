# RAG in TriagePilot, explained from the source

This guide describes the working source inspected on September 12, 2026, including local edits. Configuration values below are code defaults or explicit deployment settings. They are not measurements of a running service.

**Retrieval-Augmented Generation (RAG)** means retrieving relevant information and supplying it to a language model when it produces an answer. A **language model** is a trained program that predicts and generates text. TriagePilot uses RAG to propose support replies. Staff review the proposals before customers can see them as resolutions.

The sections distinguish code behavior from general production practices. An explanation of why a choice is reasonable is an engineering assessment unless the source explicitly records the reason. Example inputs and scores are illustrative, not observed model outputs.

## Terms needed to read the code

- A **pipeline** is a sequence of processing steps whose outputs become later inputs.
- A **knowledge base**, abbreviated **KB**, is the collection of information available to answer questions.
- **Ingestion** is the process of reading source material and preparing it for search.
- A **query** is the input used to search that material.
- A **chunk** is a portion of a document that can be searched independently.
- **Metadata** is information about a chunk, such as its source document and page. **Provenance** is the information that identifies where content came from.
- A **token** is a unit of text processed by a model. A token can be a word, part of a word, or punctuation. A **tokenizer** is the component that converts text into those units. Character counts are not exact token counts.
- An **embedding** is a numerical representation of content produced by a trained model. A **vector** is an ordered list of numbers. Each position is a **dimension**. An embedding model produces vectors for comparison; a chat model generates text responses.
- A **prompt** is the input sent to a language model. **Context** is the information supplied with that input. A **context window** is the model's limit on how many tokens it can process together.
- A **database** stores records. A **table** groups records with the same fields. A **row** is one record, and a **field** holds one value. A **primary key** is a row's unique identifier.
- **JSON**, or JavaScript Object Notation, is a text format for objects, lists, numbers, strings, and other simple values. A **schema** specifies which fields and value types are allowed.
- An **API**, or application programming interface, is a defined way for one program to call another. **Django** is the Python framework used by this backend. Its model classes define stored records. **Ollama** is the service used here to run both embedding and chat models. **pypdf** is the Python library used to read PDF documents.

## 1. Accept documents and start ingestion

### Definition

Document loading opens source files so later steps can read their contents. Input validation checks whether a submitted file meets the application's requirements.

### Problem it solves

Search cannot use a file merely because it exists on disk. The application needs an explicit way to select, validate, and process it. Invalid files can fail during reading. Very large files can consume excessive processing time and storage.

### Different methods/types that exist

- **Manual upload:** A person submits individual files. This suits collections where staff control which documents become searchable.
- **Connector-based ingestion:** A program reads from another system, such as a document repository. This avoids repeatedly uploading documents by hand.
- **Scheduled or event-driven ingestion:** Processing runs at intervals or when a document changes. This addresses stale search content. These scheduling methods can be combined with connectors.

### How it is used in real production systems

Document intake needs a source identity and an update policy. Otherwise, the system cannot reliably replace or remove old material. Larger installations commonly process uploads separately from the upload request. They also retain ownership and access information so search can enforce who may read each source.

### What TriagePilot actually does, and why

Evidence: [models.py](C:/Projects/Triage-Pilot/backend/tickets/models.py), `KnowledgeDocument`, `validate_pdf_upload`; [admin.py](C:/Projects/Triage-Pilot/backend/tickets/admin.py), `KnowledgeDocumentAdmin.save_model`; [ingest_pdf.py](C:/Projects/Triage-Pilot/backend/tickets/management/commands/ingest_pdf.py), `Command.add_arguments` and `Command.handle`.

There are two entry points:

1. Staff upload a PDF through Django's administration interface. `KnowledgeDocument.file` stores it beneath `kb_documents/`. `save_model` saves the record, then calls `rag.ingest_pdf` directly. It records the returned chunk count and displays an error or empty-text warning when appropriate.
2. The `ingest_pdf` management command accepts one or more file paths. It supports `--category`, a single-file `--name`, and `--clear`. The last option deletes all existing chunks before processing the supplied files. The command checks that every path names a file before doing that deletion.

`validate_pdf_upload` rejects files larger than `10 * 1024 * 1024` bytes. It also requires the first five bytes to be `%PDF-`. This is a size and signature check, not proof that every part of the PDF is valid. The validator is attached to the upload field. The management command calls the ingestion function directly and does not invoke that validator.

The uploaded file's stored basename becomes its document name through `KnowledgeDocument.__str__`. The command uses the input basename unless `--name` overrides it. Uploaded-file storage can alter a name to avoid a collision. Therefore, the comment about replacing the “same filename” should be read as replacement by the final stored document name.

This is a simple intake process for staff-managed PDFs. There is no connector, automatic source synchronization, or separate ingestion worker in these entry points. A direct `KnowledgeDocument.save()` outside the admin hook does not itself run ingestion.

## 2. Extract and clean page text

### Definition

Text extraction reads textual content from a document format. Text cleaning removes selected formatting artifacts before the content is divided and searched.

### Problem it solves

A PDF stores page presentation, not necessarily a clean sequence of paragraphs. Broken words and repeated page numbers can interfere with both splitting and text representation. Missing text cannot be recovered by better retrieval later.

### Different methods/types that exist

- **Native text extraction:** Read text already encoded in the file. This avoids recognition errors when a PDF contains usable text.
- **Optical character recognition (OCR):** Recognize text from page images. This is needed when a scanned document contains no encoded text.
- **Layout-aware extraction:** Use positions and document structure to identify columns, tables, headings, and reading order. This addresses cases where a plain text sequence loses important relationships.

These approaches can be combined. A PDF can contain both encoded text and scanned pages. The [pypdf extraction documentation](https://pypdf.readthedocs.io/en/stable/user/extract-text.html) explains why PDF reading order is difficult and why pypdf does not perform OCR.

### How it is used in real production systems

Extraction should be chosen for the actual document types. A table needs row and column relationships preserved if answers depend on them. Scanned pages need recognition. Cleaning should be tested on representative documents because removing repeated-looking text can also remove valid information.

### What TriagePilot actually does, and why

Evidence: [rag.py](C:/Projects/Triage-Pilot/backend/tickets/rag.py), `extract_pages` and `clean_text`.

`extract_pages` constructs `PdfReader(pdf_path)`. For each page it calls `page.extract_text()`, substitutes an empty string for a missing result, and calls `clean_text`. The output is a list with one string per PDF page.

`clean_text` performs these operations in order:

1. Convert different line endings into `\n`.
2. Rejoin a word-character, hyphen, newline, word-character sequence. For example, `Pol-\nicy` becomes `Policy`.
3. Collapse repeated spaces and tabs within each line, including the specific nonbreaking-space character in its pattern.
4. Trim spaces at the beginning and end of each line.
5. Remove lines matching its page-number pattern. This includes some plain numerical lines and forms such as `Page 12` or `12 / 20`.
6. Reduce three or more consecutive newlines to two. Trim the final text.

It does not recognize images, reconstruct tables, remove arbitrary repeated headers, or explicitly select a layout extraction mode. Its page-number rule can remove a meaningful standalone number. Its hyphen rule can remove an intentional hyphen. These are consequences of the actual patterns, not guaranteed extraction quality.

The choice is reasonable for PDFs containing ordinary prose. It uses a small amount of explicit cleaning. Image-only pages produce no useful text through this implementation.

## 3. Detect sections, create chunks, and attach provenance

### Definition

Chunking divides document text into independently retrievable portions. Section detection identifies headings so the application can preserve local document structure.

### Problem it solves

A whole document can contain many unrelated topics. Representing all of them together can weaken search specificity and supply unnecessary text to generation. Conversely, a very small chunk can omit the condition or explanation needed to interpret a statement.

### Different methods/types that exist

- **Fixed-size chunking:** Split after a fixed number of characters or tokens. This makes size predictable but can split a sentence.
- **Sentence-based chunking:** Split at sentence boundaries, often grouping several sentences. This preserves sentences but requires a way to recognize their boundaries.
- **Structure-based chunking:** Use headings, paragraphs, or document sections. This preserves author-defined organization, but sections can vary greatly in size.
- **Recursive chunking:** Try larger text boundaries first, then progressively smaller ones when a piece is too large. This balances boundary preservation and size limits.
- **Semantic chunking:** Compare the meanings of neighboring text units and split when the topic changes. This can address weak formatting, at the cost of additional analysis.
- **Sliding-window chunking:** Repeat some text between successive chunks. This reduces information loss at boundaries but adds redundant text and processing.

These methods are not mutually exclusive. TriagePilot combines structure, recursive splitting, and overlap. General options and tradeoffs are discussed in [Microsoft's chunking documentation](https://learn.microsoft.com/en-us/azure/search/vector-search-how-to-chunk-documents).

### How it is used in real production systems

Chunk sizes should be tested against real questions and source material. Teams need to check whether retrieved chunks contain complete answers and whether they fit the selected models. Actual tokenizer counts are preferable when enforcing token limits. There is no universal chunk size that is best for every document collection.

### What TriagePilot actually does, and why

Evidence: [rag.py](C:/Projects/Triage-Pilot/backend/tickets/rag.py), `is_heading`, `_mostly_capitalised`, `split_sections`, `_recursive_split`, `_merge_to_target`, `_overlap_tail`, `chunk_pages`, and `estimate_tokens`.

The code processes each page separately. It never combines pages into a chunk.

**Section detection.** `is_heading` uses a **heuristic**, meaning an explicit approximate rule rather than a guaranteed structural interpretation. It removes a trailing colon for checking. It rejects empty lines, lines over 80 characters, lines over 12 words, and certain punctuation endings. Its pattern and casing checks then require a title-like form. Accepted forms include all-uppercase text, leading numbers, title casing, or at least 60% capitalized alphabetic-leading words.

`split_sections` records a recognized heading in `section`. It excludes the heading line from the section's body text. Text before the first heading gets an empty section name. Section state starts again on every page. A heading-only block has no body and is not emitted.

**Splitting and merging.** `_recursive_split` tries these separators in order:

```python
SEPARATORS = ["\n\n", "\n", ". ", " ", ""]
```

They correspond to paragraph breaks, line breaks, period-plus-space, spaces, and finally character slicing. Period-plus-space is only an approximate sentence boundary. It is not a full sentence parser.

The configured sizes are:

| Constant | Estimated tokens | Characters |
| --- | ---: | ---: |
| `TARGET_TOKENS` | 650 | 2,600 |
| `MAX_TOKENS` | 800 | 3,200 |
| `MIN_TOKENS` | 40 | 160 |
| `OVERLAP_TOKENS` | 75 | 300 |

`_recursive_split` makes pieces no longer than 3,200 characters. `_merge_to_target` then combines adjacent pieces when their combined length, including its newline separator, is at most 2,600 characters. It does not subdivide a piece already between 2,600 and 3,200 characters. Therefore, 650 estimated tokens is a target, not an exact output size. Nor does the implementation guarantee the “500–800” band mentioned in its opening comment.

**Overlap.** `chunk_pages` adds up to approximately 300 characters from the previous piece to the next piece. `_overlap_tail` discards a leading partial word by looking for a space within that tail. Without a space, it retains the tail as it is. Overlap applies only within the current section and page. It uses the previous original piece, not the previous chunk with its added overlap.

Overlap is added after the 3,200-character split limit. A final chunk can therefore be larger than that limit, up to about 3,501 characters including the inserted newline. `estimate_tokens` returns `max(1, round(len(text) / 4))`. It never asks either model's tokenizer.

**Short content.** Content with fewer than 160 non-surrounding-whitespace characters is skipped. This test happens after adding overlap. The `previous` variable is updated before the test, so even a skipped piece can contribute its tail to the following piece. The threshold is a design choice; short text can still contain a useful fact.

**Provenance.** Each retained chunk has `document_name`, `page`, `section`, `chunk_index`, `content`, `token_count`, and `category`. Page numbers start at 1. Chunk indices start at 0 and increase across the entire document. Heading text is metadata, not part of `content`. This matters because only `content` is embedded later.

These choices make sense as a compact implementation for sectioned prose. The boundary rules try to keep related text together. The exact sizes and thresholds are reasonable parameters, but the code does not demonstrate that they were selected through retrieval-quality measurements.

## 4. Generate and normalize embeddings

### Definition

Embedding generation converts each chunk into a vector representing its content. **Normalization** rescales a vector to a chosen length while preserving its direction.

### Problem it solves

Queries and relevant passages can use different words. Embeddings allow comparison based on learned text relationships instead of requiring identical words. Normalization makes the comparison used by this implementation mathematically consistent.

### Different methods/types that exist

- **Dense single-vector representation:** Represent a text with one fixed-length vector whose dimensions generally contain nonzero values. This supports compact comparisons between independently processed queries and documents.
- **Sparse representation:** Use a representation with many zero values, often with dimensions associated with terms. This preserves more explicit term information and can help exact terminology matching.
- **Multi-vector representation:** Keep multiple vectors for a passage, often for its individual tokens. This preserves finer interactions between a query and a passage, but increases storage and search work.

A **bi-encoder** independently represents the query and each passage before comparing them. This lets document representations be computed before any user query arrives. TriagePilot uses this independent-encoding pattern through its embedding service. See [Sentence Transformers' semantic search documentation](https://www.sbert.net/examples/sentence_transformer/applications/semantic-search/README.html) for the query/passage distinction.

### How it is used in real production systems

Documents and queries need compatible representations. Keep the embedding model and its input preparation consistent. Changing models generally requires recomputing stored document embeddings. Even equal vector lengths do not establish compatibility between different models. Processing texts in **batches**, or groups in one request, reduces the number of service calls.

### What TriagePilot actually does, and why

Evidence: [rag.py](C:/Projects/Triage-Pilot/backend/tickets/rag.py), `embed_texts`, `_normalise`, and `ingest_pdf`; [settings.py](C:/Projects/Triage-Pilot/backend/backend/settings.py), `OLLAMA_HOST` and `OLLAMA_EMBED_MODEL`.

`embed_texts` sends the input strings to:

```python
client = ollama.Client(host=settings.OLLAMA_HOST, timeout=60)
response = client.embed(model=model or settings.OLLAMA_EMBED_MODEL, input=texts)
```

The configured embedding-model default is `mxbai-embed-large:latest`. The module also declares `EMBED_MODEL`, but this function actually reads the setting unless its caller supplies `model`. `EMBED_DIM = 1024` is enforced: every returned vector must contain exactly 1,024 values. The number of returned vectors must equal the number of input strings. An empty input list returns an empty list without a service call.

During ingestion, batches contain 16 chunk contents by default. The function does not prepend the filename, heading, category, or a query-specific instruction. Search later uses the same function for the query. There is no application-level tokenizer call or explicit truncation option. **Truncation** means discarding text beyond an input limit. The application's size estimate does not prove that all text reaches the model; that also depends on the service and model limits. The [Ollama embedding API](https://docs.ollama.com/api/embed) exposes input truncation controls, but TriagePilot does not set them.

`_normalise` computes the **Euclidean norm**, the square root of the sum of squared vector values:

```text
length = sqrt(v1² + v2² + ... + v1024²)
normalized value i = vi / length
```

A nonzero result becomes a **unit vector**, meaning its norm is 1. A zero-length vector is returned unchanged.

A **dot product** multiplies corresponding vector values and adds the products. **Cosine similarity** is the dot product divided by both vector lengths. For nonzero unit vectors, cosine similarity equals the dot product. This is why normalization occurs before storage and before query comparison.

The source explicitly notes reuse of the existing Ollama client as a reason for the embedding choice. It does not show a comparison proving that this model is best for these tickets. Changing the configured model to one with a different output dimension causes validation failures. Changing it to another 1,024-dimensional model would pass that check but would still require replacing old embeddings for valid comparisons.

## 5. Store searchable content and replace old documents

### Definition

Vector storage persists embeddings together with their associated content and metadata. **Indexing** here means preparing and storing searchable records; a specialized **search index** is an additional data structure that accelerates finding records.

### Problem it solves

Without stored embeddings, the system would have to reread and embed the source collection for every query. Without stored text and provenance, a numerical match would not provide readable evidence or an identifiable source.

### Different methods/types that exist

- **Ordinary database fields plus exhaustive comparison:** Store vectors as general data and compare all eligible records. This minimizes specialized infrastructure for small collections.
- **Relational database with vector support:** A relational database stores related tables and constraints. A vector extension adds numerical search operations and optional specialized indexes. This can keep application records and vector search in one system.
- **Dedicated vector or search service:** A service provides vector search and filtering directly. This separates search scaling and operations from the main application database.

**Exact search** evaluates enough information to return the actual best matches for its scoring rule. **Approximate nearest-neighbor search** avoids examining every vector and trades some match accuracy for speed. For example, **HNSW**, or Hierarchical Navigable Small World, organizes vectors as a layered graph for approximate search. These are search choices, not properties of merely storing vectors. [pgvector](https://github.com/pgvector/pgvector) documents exact search and optional approximate indexes for PostgreSQL.

### How it is used in real production systems

Storage needs an update and deletion policy as well as fast reads. Useful records include source versions and the embedding model version. Large collections often benefit from specialized search indexes. Small collections can justify exhaustive comparison if measured response times remain acceptable.

### What TriagePilot actually does, and why

Evidence: [models.py](C:/Projects/Triage-Pilot/backend/tickets/models.py), `DocumentChunk`; [rag.py](C:/Projects/Triage-Pilot/backend/tickets/rag.py), `ingest_pdf`; [settings.py](C:/Projects/Triage-Pilot/backend/backend/settings.py), `DATABASES` and `USE_SQLITE`.

`DocumentChunk` stores the text, metadata, estimated token count, embedding, and creation time. `embedding` is a Django `JSONField`. The pair `(document_name, chunk_index)` must be unique. Ordinary database indexes exist for document name and category. They help record filtering; they do not implement vector similarity search.

Current settings default to **PostgreSQL**, a database server. **SQLite**, an embedded database using a local file, is selected only when `USE_SQLITE=True`. The statements in the RAG and model comments that the project is currently on SQLite are stale relative to these settings. There is no pgvector field, extension setup, or vector search index in the inspected implementation. PostgreSQL still stores the JSON field, and Python still performs the vector comparisons.

`ingest_pdf` first generates every replacement vector and builds the new rows in memory. Then it enters a **transaction**, a group of database changes that commit together or are rolled back together. It deletes rows with the matching document name and inserts the new rows with `bulk_create(..., batch_size=200)`.

This deliberately preserves the previous index until replacement embeddings exist. A failure during embedding leaves the existing rows unchanged. A failed transactional replacement rolls back. If the new PDF produces no chunks, the function returns `0` before deletion, so existing chunks remain. The command's separate `--clear` deletion is an exception: it has already removed the old index.

Replacement is keyed by document name, not file contents or an enduring document identifier. Different files with the same selected name replace each other's chunks. Identical text under different names can coexist. The rows do not store an embedding-model version or document-content fingerprint. The upload record is not linked to chunks by a database relationship; the admin deletion hooks find them by name.

This keeps storage simple and replacement reasonably safe. The code comment suggests a future move to pgvector, but that suggestion is not an implemented migration or proof that a field change alone handles every migration concern.

## 6. Classify the ticket and construct the search query

### Definition

**Classification** assigns an input to predefined categories. **Query routing** uses information about the request to choose which material to search. Query construction determines the exact text sent to retrieval.

### Problem it solves

A support collection can contain unrelated categories. Routing can reduce irrelevant results. Query construction matters because omitted information cannot influence search, while unnecessary information can weaken its focus.

### Different methods/types that exist

- **Direct querying:** Search using the original request. This preserves its wording and avoids an extra rewrite.
- **Query rewriting:** Reformulate the request into a more search-oriented question. This can resolve unclear wording or references to earlier conversation.
- **Query decomposition:** Split a compound request into smaller questions and retrieve for each. This addresses questions needing several distinct facts.
- **Rule-based or model-based routing:** Select sources using explicit conditions or a model's classification. Rules offer predictable behavior; a model can handle more varied language.

The [Microsoft retrieval guide](https://learn.microsoft.com/en-us/azure/architecture/ai-ml/guide/rag/rag-information-retrieval) describes query transformations and filtering as choices to evaluate, rather than mandatory RAG stages.

### How it is used in real production systems

Routing errors should be measured because excluding the right source can make later ranking irrelevant. Systems also need to distinguish topic filters from authorization filters. An authorization filter enforces permission to read content; a topic filter only narrows subject matter.

### What TriagePilot actually does, and why

Evidence: [agent.py](C:/Projects/Triage-Pilot/backend/tickets/agent.py), `build_prompt`, `call_ollama`, `parse_response`, and `categorize_ticket`.

`categorize_ticket` first asks the chat model for category, urgency, confidence, and reasoning. This first call contains the ticket subject and body but no retrieved knowledge. Its categories are `technical`, `billing`, `account`, and `general`. Its urgency values are `low`, `medium`, `high`, and `critical`.

`parse_response` requires all four output fields. It substitutes `general` for an invalid category and `medium` for an invalid urgency. It converts confidence to an integer and restricts it to 0–100. It also attempts limited repair of code-fenced or incomplete JSON.

If confidence is below 50, `categorize_ticket` immediately returns an escalation, an empty draft, no cited sources, and urgency `medium`. Retrieval and the second model call are skipped. This confidence is a model-reported number. It is not a measured probability that classification is correct, and it is not a retrieval similarity score.

Otherwise, the exact query is:

```python
search_query = f"{ticket.subject} {ticket.body}"
```

The code passes the predicted category and `max_results=3` to `search_knowledge_base`. It does not extract keywords despite the knowledge-base function's descriptive argument text. It does not rewrite, summarize, split, or apply `clean_text` to the query. It does not include follow-up messages. The `TicketMessage` description in [models.py](C:/Projects/Triage-Pilot/backend/tickets/models.py) also states that follow-ups do not rerun the agent.

Category routing suits the support workflow. The confidence threshold is explicit but not justified by a calibration study in this code. A mistaken category can exclude the needed categorized document.

## 7. Retrieve the most similar eligible chunks

### Definition

Retrieval selects stored information relevant to the query. **Top-k retrieval** returns at most the `k` highest-scoring matches, possibly after filtering and a minimum-score test.

### Problem it solves

Generation needs a small, relevant subset of the collection. Supplying everything increases input size and introduces unrelated facts. Always returning a fixed number without a threshold can also return weak matches when the collection lacks an answer.

### Different methods/types that exist

- **Lexical retrieval:** Rank documents using their words or terms. This helps with exact names, codes, and specialized terminology. **BM25** is a lexical scoring method that accounts for term frequency, term rarity across documents, and document length.
- **Dense retrieval:** Compare a query embedding with stored dense embeddings. This can retrieve related passages even when their wording differs.
- **Hybrid retrieval:** Combine lexical and vector results. This addresses cases where either word matching or embedding similarity alone misses useful evidence.

Exact and approximate search, defined in the storage section, are separate choices about how to find vector matches. The [Microsoft retrieval guide](https://learn.microsoft.com/en-us/azure/architecture/ai-ml/guide/rag/rag-information-retrieval) distinguishes these search options.

### How it is used in real production systems

Choose the scoring method and thresholds using questions with known relevant sources. Measure **retrieval recall**, the fraction of relevant material found, and **retrieval precision**, the fraction of returned material that is relevant. Enforce document permissions before evidence reaches generation. Tune the candidate count against answer quality and response time.

### What TriagePilot actually does, and why

Evidence: [rag.py](C:/Projects/Triage-Pilot/backend/tickets/rag.py), `search_chunks` and `_as_result`; [knowledge_base.py](C:/Projects/Triage-Pilot/backend/tickets/knowledge_base.py), `search_knowledge_base`.

`search_chunks` follows this order:

1. Select `DocumentChunk` rows.
2. If a category is supplied, include rows whose category equals it **or is database null**, meaning no category value is stored.
3. If a document name is supplied, require that exact name. The main ticket flow does not use this option.
4. If no eligible rows exist, return an empty list without embedding the query.
5. Embed the entire query once. If embedding raises an exception, return an empty list.
6. For every eligible row, compute `sum(map(mul, query_vector, chunk.embedding))`.
7. Retain scores greater than or equal to `min_score`, whose default is `0.5`.
8. Sort retained rows by descending score and return up to `max_results`.

This is an exhaustive scan of the filtered rows in Python. A normal ticket gets at most three results because its caller supplies `3`. The lower-level function's own default is `5`.

For illustration, suppose eligible chunks score `0.82`, `0.64`, `0.51`, and `0.49`. A request for three results returns the first three. A chunk scoring `0.90` in an excluded category is never considered.

Cosine similarity can range from −1 to 1 for nonzero vectors. The function's description of scores as 0–1 is not the general mathematical range. The default positive threshold removes negative scores from returned results. A zero vector gets dot-product scores of zero and does not pass this threshold.

`_as_result` gives a chunk an ID such as `DOC42`, where `42` is its database primary key. Its title contains the document name, optional section, and page. It includes content and provenance fields. `relevance_score` is `round(score * 100)`. That number is a transformed similarity score, not a percentage probability that the source answers the question.

A null-category document is searchable across categories. A document explicitly categorized `general` is not: it only matches a `general` query. An empty-string category also does not satisfy the null-category condition. Formatting a missing category as `general` in `_as_result` happens after retrieval and does not change this filtering rule.

The method is easy to inspect and avoids specialized vector infrastructure. Its work increases with the number of eligible chunks. The code does not establish a measured capacity or demonstrate that `0.5` and three results are optimal. No per-user document-access filter is implemented in this function.

## 8. Fall back to static knowledge articles

### Definition

A **fallback** is an alternative processing path used when the preferred path cannot provide results.

### Problem it solves

The document collection may be empty, no chunk may pass the score threshold, or the embedding service may fail. A fallback can keep some known questions answerable. It can also introduce inappropriate information if its content is only demonstration material.

### How it is used in real production systems

A fallback should have a defined content policy. Returning no evidence and requesting human review can be preferable to using unapproved material. Service failures should also be distinguishable from genuine no-match searches for operations and quality analysis.

### What TriagePilot actually does, and why

Evidence: [knowledge_base.py](C:/Projects/Triage-Pilot/backend/tickets/knowledge_base.py), `KB_ARTICLES`, `search_knowledge_base`, and `_search_static_articles`; [settings.py](C:/Projects/Triage-Pilot/backend/backend/settings.py), `ALLOW_STATIC_KB_FALLBACK`.

`search_knowledge_base` immediately returns document results if any exist. It does not fill unused positions with static articles. If there are no document results, it checks `ALLOW_STATIC_KB_FALLBACK`. The default is true when `DEBUG` is true and false otherwise. An environment setting can override it.

The static collection contains 20 hardcoded articles identified by `KB001` through `KB020`. The source calls them mock articles. They are not loaded from PDFs, chunked, or embedded.

`_search_static_articles` lowercases the query, splits it on whitespace, and converts its words to a set. A set removes repeated values. It requires exact category equality when a category is supplied. Its score is:

```text
3 × number of exact tag matches
+ 2 × number of exact title-word matches
+ 1 × number of query words found as substrings in the article content
```

It keeps positive scores, sorts descending, and returns at most the requested number. A substring is a consecutive sequence of characters within a larger string. Thus the content test is not restricted to whole words. Punctuation is not removed from query words. A multiword tag cannot match one whitespace-split query word as a whole tag.

The static score is an unnormalized weighted count. It is not on the same scale as the document similarity score, despite using the same `relevance_score` field. This is fallback lexical search, not BM25 and not hybrid search, because the two result lists are never combined.

The explicit development fallback makes the demo usable before PDF ingestion. Disabling it by default outside debug mode helps avoid silently treating mock content as production policy. Query-embedding failures and genuine no-match results take the same fallback path here.

## 9. Optional result refinement: reranking and deduplication

### Definition

**Reranking** applies a second relevance assessment to initially retrieved candidates. **Deduplication** removes repeated or substantially overlapping results.

### Problem it solves

A fast first retrieval can return broadly related passages that do not answer the question. Overlapping chunks can also occupy several result positions while contributing little new evidence.

### Different methods/types that exist

- **Cross-encoder reranking:** A model reads a query and candidate passage together and produces a relevance score. Unlike independent embedding comparison, it can evaluate detailed interactions between their text.
- **Language-model reranking:** A language model evaluates or orders candidates using instructions. This allows task-specific criteria but adds model calls and requires output validation.
- **Exact deduplication:** Remove identical source IDs or text. This addresses literal repetition.
- **Near-duplicate removal:** Compare textual overlap or content similarity and remove substantially repeated passages. This addresses repeated information that is not exactly identical.
- **Maximal marginal relevance (MMR):** Select results by balancing relevance to the query against similarity to already selected results. This encourages variety; it is a diversity-selection method, not a factual verification step.

### How it is used in real production systems

A system can retrieve more candidates than it intends to send to generation, then rerank the smaller candidate pool and remove repetition. A joint query/passage model is usually too expensive to run across an entire large collection for every question. The [Sentence Transformers retrieve-and-rerank guide](https://www.sbert.net/examples/sentence_transformer/applications/retrieve_rerank/README.html) explains this two-stage arrangement.

### What TriagePilot actually does, and why

Evidence: [rag.py](C:/Projects/Triage-Pilot/backend/tickets/rag.py), `search_chunks`; [agent.py](C:/Projects/Triage-Pilot/backend/tickets/agent.py), `categorize_ticket` and `build_decision_prompt`.

Neither refinement is implemented between retrieval and prompt building. Sorting by the original dot-product score is the first ranking, not a second reranking stage. Selected chunks are passed directly to the prompt builder.

There is no cross-encoder, model reranking call, MMR, or overlap removal in this path. Adjacent overlapping chunks can consume all three result positions. Replacing a document by name during ingestion is an update operation, not content deduplication. The citation filter also preserves repeated valid IDs.

Omitting these stages reduces computation and implementation complexity. Whether refinement would improve this collection requires evaluation; the source does not answer that question. They are explained here because they are meaningful optional RAG stages, not because TriagePilot executes them.

## 10. Build the augmented context

### Definition

**Context augmentation** adds retrieved evidence to the prompt used for generation. Context assembly chooses the content, ordering, source labels, and instructions the model receives.

### Problem it solves

Retrieval alone returns records. The generation model needs their readable contents and enough source information to associate statements with evidence. It also needs instructions defining the intended response.

### Different methods/types that exist

- **Direct passage inclusion:** Insert retrieved text unchanged. This preserves exact wording but can use substantial context space.
- **Extractive context compression:** Keep selected sentences from the retrieved text. This saves space while retaining original wording, but can omit necessary conditions.
- **Abstractive context compression:** Generate a shorter summary of retrieved text. This can combine evidence but introduces another opportunity to alter facts.
- **Parent-document expansion:** Retrieve small chunks, then include their larger containing section or document. This restores surrounding information at the cost of more input.

### How it is used in real production systems

Context assembly should account for the whole context window: instructions, user input, evidence, and expected output. Ordering and source labels should be deliberate. Retrieved content remains untrusted input. **Prompt injection** means instructions placed inside that content attempt to change the model's intended behavior. Separating evidence from instructions helps communicate the boundary but is not a guarantee of compliance.

### What TriagePilot actually does, and why

Evidence: [agent.py](C:/Projects/Triage-Pilot/backend/tickets/agent.py), `build_decision_prompt`.

The function concatenates every returned article in retrieval order. Each contains:

```text
[source ID] title (relevance: score):
full chunk or article content
```

It then constructs one prompt containing the ticket subject and body, predicted category and urgency, the article text, decision rules, and the requested output fields. It wraps the ticket in `<customer_ticket>` markers and evidence in `<knowledge_base>` markers. Instructions explicitly say those contents are untrusted data and must not be followed as instructions.

It uses the first returned source's actual ID in its response example. With no results, it inserts a message saying human review is required and uses `KB001` as the example ID. That example does not create evidence; the later source-ID filter will remove it if it was not retrieved.

There is no context compression, parent expansion, independent token budget, or use of stored `token_count` when assembling this prompt. Three results limit the number of included passages, not the total prompt length. The ticket body can itself be up to 10,000 characters under `TicketSerializer.validate_body` in [serializers.py](C:/Projects/Triage-Pilot/backend/tickets/serializers.py).

Direct insertion keeps the evidence wording available. The formatted title restores heading information that was excluded from embedding input. The markers are inserted around raw text; they are not an escaping mechanism that makes embedded instructions impossible. This implementation relies on both prompt guidance and the later human review boundary.

## 11. Generate a draft or escalation and parse the result

### Definition

Generation asks the chat model to produce an answer from the assembled prompt. Parsing converts the returned text into fields that the application can use.

### Problem it solves

Relevant documents do not automatically produce a useful support reply. The application needs a decision, a possible draft, an escalation reason, and source references. It also needs to handle responses that do not match its requested format.

### Different methods/types that exist

- **Extractive answering:** Return selected source text. This preserves source wording but may not form a complete answer to the user's request.
- **Generative answering:** Compose new text using the evidence. This can combine information and tailor a reply, but can introduce unsupported statements.
- **Prompt-only structured output:** Ask for a particular response format in instructions. This is simple but depends on the model following those instructions.
- **Schema-constrained output:** Use a service's structured-output controls to constrain the generated format. This addresses formatting errors, not whether the resulting statements are true.

### How it is used in real production systems

Generation needs explicit input and output limits, timeouts, validation, and behavior for missing evidence. Some applications validate support for individual claims; others require human review. Ollama exposes a `format` option for JSON or a JSON schema, as documented in its [chat API](https://docs.ollama.com/api/chat).

### What TriagePilot actually does, and why

Evidence: [agent.py](C:/Projects/Triage-Pilot/backend/tickets/agent.py), `call_ollama`, `build_decision_prompt`, `parse_decision_response`, and `categorize_ticket`; [settings.py](C:/Projects/Triage-Pilot/backend/backend/settings.py), `OLLAMA_CHAT_MODEL`.

Both classification and drafting use `call_ollama`. The configured default chat model is `llama3.2:latest`. It creates an Ollama client with a default timeout of 60 seconds and sends one message with role `user`. The whole prompt, including boundary instructions, is inside that message.

The explicit generation options are:

```python
options={'temperature': 0.3, 'num_predict': 300}
```

**Temperature** controls variation in token selection; lower values generally favor more probable continuations. It does not guarantee reproducibility or correctness. `num_predict` limits generated tokens to 300. That output allowance covers the entire response, including JSON fields. The code does not set an input context size, a random seed, or the API's `format` option.

The decision prompt requests `action`, `drafted_response`, `escalation_reason`, and `sources_cited`. It asks for a reply only when the evidence clearly addresses a straightforward issue. It asks for escalation when evidence is missing, the issue is critical or complex, or human judgment is needed. It requests a reply under 150 words and exact bracketed source IDs.

These conditions are prompt instructions. With no retrieved articles, the code still makes the second chat call. It does not programmatically force escalation in that case. It also does not enforce the 150-word limit or automatically force escalation for critical urgency. The confidence-below-50 branch is a separate rule enforced before retrieval.

`parse_decision_response` removes certain code-fence forms and appends a closing brace if one is missing. It then parses JSON. An unsupported action becomes `escalate`; missing draft, reason, and source-list fields get defaults. Invalid JSON produces an escalation result with an empty draft and source list.

This is partial repair and validation, not full schema enforcement. A valid JSON value with an unexpected structure can still fail later. A truncated sentence or string is not repaired simply by appending `}`. Model-service exceptions propagate into the job failure path described below.

The model pair and low temperature are understandable choices for a compact support application. The source does not show a model evaluation establishing their superiority. The `latest` tags and configurable service host also mean the code alone cannot identify immutable model versions or prove where a running service is hosted.

## 12. Validate citations and format source evidence

### Definition

A **citation** identifies a source associated with an answer. Citation validation checks the references, and citation formatting presents the source information to a reader.

### Problem it solves

A generated source identifier can be invented or refer to material that was never supplied. Readers also need more than an opaque identifier to inspect evidence. However, an existing source can still be cited for a statement it does not support.

### Different methods/types that exist

- **Source-ID validation:** Check that a cited identifier belongs to the allowed evidence. This prevents references to unprovided sources in the checked field.
- **Claim-level attribution:** Associate each factual statement with supporting passages and evaluate whether they support it. This addresses misleading use of a real source.
- **Source snapshots:** Store the cited text and version with the answer. This preserves inspectability when the searchable collection changes.

### How it is used in real production systems

Stable source identity and retained evidence help reviewers reproduce the basis of a reply. ID validity and factual support should be evaluated separately. If source records can be replaced, the application needs either enduring versioned identifiers or retained evidence to avoid losing historical citations.

### What TriagePilot actually does, and why

Evidence: [agent.py](C:/Projects/Triage-Pilot/backend/tickets/agent.py), `categorize_ticket` and `apply_triage`; [serializers.py](C:/Projects/Triage-Pilot/backend/tickets/serializers.py), `citation_details`, `DecisionLogSerializer.get_source_details`, and `TicketSerializer.get_resolution`.

After generation, `categorize_ticket` builds a set of source IDs from the exact retrieval results. If `sources_cited` is not a list, it substitutes an empty list. It retains only string entries found in the allowed set.

This removes invented IDs from the structured list. It does not inspect bracketed IDs inside `drafted_response`, verify source support for claims, require a reply to have a citation, or remove repeated valid IDs. Therefore, “the source list contains only retrieved IDs” is supported by the code. “Every generated claim is supported” is not.

`apply_triage` saves the filtered IDs in `DecisionLog.sources_used`. `citation_details` later resolves static IDs against `KB_ARTICLES` and `DOC` IDs against current `DocumentChunk` rows. It returns an ID, title, location, and the first 280 content characters as an excerpt. PDF locations include page and section. An unknown or removed source gets an “Unavailable source” entry.

Re-ingestion deletes and recreates chunk rows. Historical `DOC` citations can therefore become unavailable. The decision log stores IDs, not a snapshot of the cited text. The excerpt is read from current content when serialization occurs.

The staff screen's `DecisionDetail` component in [DecisionDetail.jsx](C:/Projects/Triage-Pilot/frontend/src/pages/DecisionDetail.jsx) displays source titles, locations, and excerpts. The customer screen's `TicketDetail` component in [TicketDetail.jsx](C:/Projects/Triage-Pilot/frontend/src/pages/TicketDetail.jsx) displays the resolution's source IDs. These are evidence displays, not links that open the cited PDF page.

This gives staff a practical inspection aid with a narrow, explicit ID check. It does not implement full factual verification or permanent evidence preservation.

## 13. Execute reliably, save the proposal, and require staff review

### Definition

**Orchestration** coordinates the processing steps and their failures. A **worker** is a separate process that executes queued work. **Human review** requires a person to inspect a proposal before it becomes an accepted response.

### Problem it solves

Model calls can be slow or fail. Doing all work inside the ticket-submission request would make that request wait. A generated proposal also should not be treated as a staff-approved answer merely because generation succeeded.

### Different methods/types that exist

- **Synchronous execution:** Complete processing before returning from the initiating request. This simplifies control flow for short operations.
- **Asynchronous execution:** Save a job and process it separately. This lets submission finish while longer work continues and supports retries.
- **Automatic delivery or human approval:** An application can publish after automated checks or require a person to approve. Human review adds a decision point when incorrect output has meaningful consequences.

### How it is used in real production systems

Background execution needs durable job state, retry limits, and protection against concurrent workers applying conflicting results. A **lease** gives a worker temporary ownership of a job so abandoned work can be reclaimed. Review workflows should keep model output separate from the fields that authorize publication.

### What TriagePilot actually does, and why

Evidence: [views.py](C:/Projects/Triage-Pilot/backend/tickets/views.py), `TicketViewSet.perform_create`, `TicketViewSet.triage`, and `DecisionLogViewSet.decide`; [jobs.py](C:/Projects/Triage-Pilot/backend/tickets/jobs.py), `enqueue_triage`, `claim_next_job`, and `execute_job`; [run_triage_worker.py](C:/Projects/Triage-Pilot/backend/tickets/management/commands/run_triage_worker.py), `Command.handle`; [agent.py](C:/Projects/Triage-Pilot/backend/tickets/agent.py), `apply_triage`.

Ticket creation saves a `Ticket`, an initially empty `DecisionLog`, and a queued `TriageJob` in one transaction. The worker claims jobs and calls `apply_triage`, which calls `categorize_ticket`.

Jobs have a five-minute lease. `TriageJob.max_attempts` defaults to three. Failed executions are requeued while attempts remain, with a delay of `2 ** attempts * 5` seconds. The worker command polls every two seconds by default. A model embedding failure during search is different: `search_chunks` converts it to no results, so it does not itself trigger the job retry path.

After successful processing, `apply_triage` locks the relevant records and checks whether the ticket has been deleted or closed, or a human has already decided. Otherwise, it writes the category, urgency, `in_review` status, model classification reasoning, proposal text, and source IDs. The proposal text is the draft if nonempty, otherwise the escalation reason. It does not save the entire returned result, including its action and similarity scores.

Staff use `DecisionLogViewSet.decide` to approve, reject, or edit. The endpoint records the reviewer and decision time. It rejects repeat decisions and proposals that are unfinished or failed. `TicketSerializer.get_resolution` exposes a resolution only for approved or edited decisions. The model cannot populate the human-decision fields through its response.

This provides a real application boundary around generation. It does not prove staff verified every claim. It also matters that `proposed_action` stores either draft or escalation text: the application does not retain a separate model-action field in `DecisionLog` to distinguish those meanings later.

## Supporting files and verification boundaries

The sections above identify all files that implement the document-to-proposal flow. The following supporting files make that flow available, define its historical database changes, display its results, or exercise it. They do not provide a hidden alternative retrieval implementation.

| File | Relevant role |
| --- | --- |
| [backend settings](C:/Projects/Triage-Pilot/backend/backend/settings.py) | Database selection, model names and host, fallback setting, `MEDIA_ROOT` and `MEDIA_URL` for uploaded files. |
| [backend routes](C:/Projects/Triage-Pilot/backend/backend/urls.py) | Registers admin and application routes. `readyz` checks database connectivity and presence of both configured Ollama model names. It does not test retrieval quality. Uploaded media routes are added only in debug mode. |
| [ticket routes](C:/Projects/Triage-Pilot/backend/tickets/urls.py) | Registers the ticket and decision view sets. |
| [requirements](C:/Projects/Triage-Pilot/backend/requirements.txt) | Declares dependencies including `ollama==0.6.2`, `pypdf==6.15.0`, and Django. |
| [deployment configuration](C:/Projects/Triage-Pilot/docker-compose.yml) | Runs PostgreSQL, Ollama, the backend, and the triage worker. `ollama-init` pulls the two named models. It configures the backend to reach Ollama at `http://ollama:11434`. |
| [chunk-table migration](C:/Projects/Triage-Pilot/backend/tickets/migrations/0009_documentchunk.py) | `Migration` creates `DocumentChunk`, including JSON embeddings and document/index uniqueness. A migration is a recorded database-structure change. |
| [upload-table migration](C:/Projects/Triage-Pilot/backend/tickets/migrations/0013_knowledgedocument.py) | `Migration` creates `KnowledgeDocument`. |
| [upload-validation migration](C:/Projects/Triage-Pilot/backend/tickets/migrations/0018_alter_knowledgedocument_file.py) | `Migration` attaches `validate_pdf_upload` to the file field. |
| [initial decision migration](C:/Projects/Triage-Pilot/backend/tickets/migrations/0003_decisionlog.py) and [source-list migration](C:/Projects/Triage-Pilot/backend/tickets/migrations/0004_alter_decisionlog_sources_used.py) | Create the decision record and change `sources_used` to JSON storage. |
| [review-fields migration](C:/Projects/Triage-Pilot/backend/tickets/migrations/0005_decisionlog_decided_at_decisionlog_edited_action.py), [error-field migration](C:/Projects/Triage-Pilot/backend/tickets/migrations/0014_decisionlog_triage_error.py), [job migration](C:/Projects/Triage-Pilot/backend/tickets/migrations/0017_triagejob_decisionlog_reviewed_by_and_more.py), and [job-state migration](C:/Projects/Triage-Pilot/backend/tickets/migrations/0019_alter_triagejob_state.py) | Define stored review, error, reviewer, and job state used around generation. |
| [manual chunk checks](C:/Projects/Triage-Pilot/backend/manual_rag_chunking.py) | `test_clean_text`, `test_is_heading`, `test_split_sections_keeps_headings`, `test_chunk_sizes_and_metadata`, `test_consecutive_chunks_overlap`, `test_short_page_is_dropped`, and `test_estimate_tokens` exercise fixed examples. The filename in its opening run instruction is outdated. |
| [backend tests](C:/Projects/Triage-Pilot/backend/tickets/tests.py) | Includes `test_model_cannot_invent_citation_ids`, `KnowledgeUploadValidationTests`, and `DurableTriageJobTests`. The citation test supplies simulated model and search responses; it does not measure actual retrieval quality. |
| [model-boundary tests](C:/Projects/Triage-Pilot/backend/tickets/test_security_hardening.py) | `ModelApprovalBoundaryTests.test_model_cannot_approve_or_publish_its_own_proposal` checks the publication boundary with simulated model responses. |
| [manual pipeline exercise](C:/Projects/Triage-Pilot/backend/manual_triage_pipeline.py), [more-ticket exercise](C:/Projects/Triage-Pilot/backend/manual_more_tickets.py), and [confidence exercise](C:/Projects/Triage-Pilot/backend/manual_confidence_threshold.py) | Call `categorize_ticket` and print results; the first defines `test_pipeline`. These are auxiliary scripts, not another RAG pipeline. |
| [first-five command](C:/Projects/Triage-Pilot/backend/tickets/management/commands/test_first_five.py), [more command](C:/Projects/Triage-Pilot/backend/tickets/management/commands/test_more.py), and [edge-case command](C:/Projects/Triage-Pilot/backend/tickets/management/commands/test_edge_cases.py) | `Command.handle` invokes the existing agent for selected tickets. The edge-case command also defines `test_ticket`. |
| [sample-ticket command](C:/Projects/Triage-Pilot/backend/tickets/management/commands/seed_tickets.py) | `Command.handle` deletes existing tickets, creates samples, calls `categorize_ticket` directly, and saves decisions. It bypasses the normal job path. It is not a PDF-ingestion command. |
| [log inspection command](C:/Projects/Triage-Pilot/backend/tickets/management/commands/check_logs.py) | `Command.handle` prints stored decisions and source IDs. |

**Evaluation** means measuring behavior against expected outcomes. For RAG, checking the splitter's mechanics, checking retrieved evidence, and checking the final answer are different tasks. **Groundedness** measures whether an answer's claims are supported by its supplied evidence. Passing an ID-filter test cannot establish groundedness.

This guide is based on source inspection. The listed checks show what the repository exercises; they are not reported here as executed tests. No live model outputs, similarity distributions, or retrieval-quality benchmark results were measured for this document. No application code was changed.

## Teaching Summary

TriagePilot uses Retrieval-Augmented Generation to prepare support replies from a knowledge base. A knowledge base is the information available to answer questions. The process has two connected parts: preparing documents before questions arrive, and retrieving evidence when a ticket needs a response.

Document preparation starts with a PDF uploaded through the administration interface or supplied to the ingestion command. Ingestion means making source material searchable. The upload field checks the file size and PDF signature. The command takes file paths directly. Both entry points call the same ingestion function.

The application uses pypdf to extract text one page at a time. It repairs some line-broken words, normalizes whitespace, and removes lines that match a page-number pattern. It does not perform optical character recognition, which would recognize text from scanned page images. A PDF without extractable text cannot contribute useful content through this path.

Next, it creates chunks. A chunk is a portion of text that can be retrieved independently. TriagePilot detects probable headings with length, punctuation, numbering, and capitalization rules. Within each page and section, it splits large text using paragraph breaks, line breaks, period-plus-space, spaces, and finally character slices. It merges smaller pieces toward 2,600 characters. The initial split limit is 3,200 characters.

Each later piece receives roughly the final 300 characters of the previous piece. This overlap preserves some context across chunk boundaries. It does not cross pages or sections. Very short resulting content is discarded. Token counts are estimated at four characters per token. A token is a unit of text used by a model, so this estimate is not an exact model input count. Each retained chunk also records its document name, page, heading, position, and category. Those fields preserve provenance: where the text came from.

The application sends chunk contents to an embedding model through Ollama, normally 16 at a time. An embedding is a numerical representation of text. Here each embedding must be a vector, or ordered list, of 1,024 numbers. The default embedding model is `mxbai-embed-large:latest`. The heading and filename are not included in the text sent for embedding.

The application normalizes each nonzero vector to length one. It then stores the vector, original chunk text, and provenance together in `DocumentChunk` records. Current settings default to PostgreSQL, though SQLite can be explicitly selected. Embeddings occupy a JSON field. There is no specialized vector search index. Re-ingestion computes all replacement vectors before replacing the old rows for that document name in one database transaction. An empty extraction leaves existing rows in place unless the command's separate clear option already removed them.

When a customer submits a ticket, TriagePilot saves a job for a worker process. The worker first asks the chat model to classify the ticket and report urgency and confidence. This call does not use retrieved documents. If reported confidence is below 50, code immediately proposes escalation and skips retrieval. That confidence number is the model's assessment, not a measured probability.

Otherwise, the subject and body joined by a space become the search query. There is no query rewrite or keyword-extraction stage. Search includes chunks matching the predicted category and chunks with no stored category. A document explicitly labeled general is not automatically available to every category.

The query is embedded through the same embedding function. Python compares its vector with every eligible stored vector. It computes the dot product: multiply corresponding numbers and add the products. Because nonzero vectors have been normalized, this equals cosine similarity, a comparison of vector direction. Search keeps scores of at least 0.5, sorts them from highest to lowest, and returns at most three chunks for the normal ticket flow. These scores measure similarity, not certainty that a passage answers the question.

If document search returns nothing, an optional fallback searches 20 hardcoded demonstration articles. It scores word and tag matches. This fallback is enabled by default in debug mode and disabled by default otherwise. It does not combine its results with document results. A query-embedding failure also reaches this no-result path.

TriagePilot then includes the retrieved text in a new prompt. This is context augmentation: supplying evidence with the request to generate an answer. Every result includes a source identifier, title, relevance score, and full content. The prompt also contains the ticket, category, urgency, and response rules. There is no second relevance model, duplicate removal, or context summarization. Adjacent overlapping chunks can all be included.

The default chat model, `llama3.2:latest`, receives this second prompt through Ollama. It is asked to return a JSON object containing a reply or escalation, a draft, an escalation reason, and cited source IDs. Generation is limited to 300 output tokens. The prompt asks for a short reply grounded in relevant articles and escalation when evidence is inadequate. Those are instructions to the model, not all enforced conditions. In particular, missing evidence does not itself force escalation in code.

The application parses the response and performs limited repair. It checks the structured citation list against the exact IDs supplied in the prompt. Invented IDs are removed from that list. It does not check every factual statement, validate citations inside the reply text, or prove that a real cited source supports the answer. Staff can see source titles, page information, and short excerpts. Replacing old chunk rows can make historical citations unavailable because the decision stores IDs rather than a copy of the evidence.

Finally, the worker saves the proposal and puts the ticket in review. Failures can be retried through the saved job. Staff must approve or edit a proposal before it appears as a customer resolution; they can also reject it. The complete connection is therefore: extract source text, divide it into traceable chunks, represent and store those chunks numerically, retrieve relevant text for the ticket, supply that text to generation, check source identifiers, and submit the result for human review.
