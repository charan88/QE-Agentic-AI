


import json
import math
import re
from collections import Counter

# =========================================================
# ADAPTIVE RAG SETTINGS
# =========================================================

SMALL_DOCUMENT_LIMIT = 4000
MEDIUM_DOCUMENT_LIMIT = 20000

TARGET_CHUNK_SIZE = 3000
MAX_CHUNK_SIZE = 4000
CHUNK_OVERLAP = 300

DEFAULT_TOP_K = 3
MAX_BROAD_CONTEXT_CHARS = 30000

# If the combined extracted text across all uploaded documents is
# small enough, send the complete corpus instead of dropping
# supporting documents through top-K retrieval.
FULL_CORPUS_LIMIT = 15000

# Explicit user instructions that force the retriever to use every
# uploaded document/chunk and bypass normal retrieval filtering.
FORCE_FULL_READ_PHRASES = [
    "read all documents",
    "read all the documents",
    "read every document",
    "read every file",
    "read all files",
    "use all documents",
    "use all the documents",
    "use every document",
    "use every file",
    "use all files",
    "consider all documents",
    "consider all the documents",
    "consider every document",
    "do not skip any document",
    "don't skip any document",
    "do not skip any documents",
    "don't skip any documents",
    "do not skip any file",
    "don't skip any file",
    "do not skip any files",
    "don't skip any files",
    "without skipping any document",
    "without skipping any documents",
    "without skipping any file",
    "without skipping any files",
    "read everything",
    "use everything",
]


# =========================================================
# TOKENIZE
# =========================================================

def tokenize(text):
    return re.findall(
        r"\b[a-zA-Z0-9_]+\b",
        str(text).lower(),
    )


# =========================================================
# DETECT FORCE FULL-DOCUMENT READ
# =========================================================

def should_force_full_document_read(
    query,
):

    query_lower = str(
        query
    ).lower()

    return any(
        phrase in query_lower
        for phrase in FORCE_FULL_READ_PHRASES
    )


# =========================================================
# DETECT TASK TYPE
# =========================================================

def detect_task_type(query):
    query_lower = str(query).lower()

    validation_keywords = [
        "validate",
        "validation",
        "review requirements",
        "assess requirements",
        "check requirements",
        "requirement quality",
        "identify gaps",
        "find gaps",
        "ambiguities",
        "acceptance criteria",
    ]

    summarization_keywords = [
        "summarize",
        "summary",
        "explain the document",
        "explain these documents",
        "understand document",
        "understand these documents",
        "overview",
        "complete flow",
        "end to end",
        "end-to-end",
    ]

    if any(keyword in query_lower for keyword in validation_keywords):
        return "validation"

    if any(keyword in query_lower for keyword in summarization_keywords):
        return "summarization"

    return "fact_lookup"


# =========================================================
# SPLIT TEXT INTO PARAGRAPHS
# =========================================================

def split_paragraphs(text):
    paragraphs = re.split(
        r"\n\s*\n+",
        str(text).strip(),
    )
    return [
        paragraph.strip()
        for paragraph in paragraphs
        if paragraph.strip()
    ]


# =========================================================
# SPLIT LONG BLOCK
# =========================================================

def split_long_block(
    text,
    max_size=MAX_CHUNK_SIZE,
    overlap=CHUNK_OVERLAP,
):
    if not text:
        return []

    if len(text) <= max_size:
        return [text.strip()]

    chunks = []
    start = 0
    text_length = len(text)

    while start < text_length:
        end = min(
            start + max_size,
            text_length,
        )

        if end < text_length:
            candidate = text[start:end]
            natural_break = max(
                candidate.rfind("\n\n"),
                candidate.rfind("\n"),
                candidate.rfind(". "),
            )
            if natural_break > (max_size * 0.55):
                end = start + natural_break + 1

        chunk = text[start:end].strip()

        if chunk:
            chunks.append(chunk)

        if end >= text_length:
            break

        start = max(
            end - overlap,
            start + 1,
        )

    return chunks


# =========================================================
# GROUP LOGICAL BLOCKS INTO CHUNKS
# =========================================================

def group_blocks(
    blocks,
    target_size=TARGET_CHUNK_SIZE,
    max_size=MAX_CHUNK_SIZE,
):
    chunks = []
    current = []
    current_length = 0

    for block in blocks:
        block = str(block).strip()

        if not block:
            continue

        if len(block) > max_size:
            if current:
                chunks.append(
                    "\n\n".join(current)
                )
                current = []
                current_length = 0

            chunks.extend(
                split_long_block(
                    block,
                    max_size=max_size,
                    overlap=CHUNK_OVERLAP,
                )
            )
            continue

        projected = current_length + len(block) + 2

        if current and projected > target_size:
            chunks.append(
                "\n\n".join(current)
            )
            current = [block]
            current_length = len(block)
        else:
            current.append(block)
            current_length = projected

    if current:
        chunks.append(
            "\n\n".join(current)
        )

    return chunks


# =========================================================
# CONVERT JSON INTO LOGICAL BLOCKS
# =========================================================

def json_to_logical_blocks(data, prefix=""):
    blocks = []

    if isinstance(data, dict):
        serialized = json.dumps(
            data,
            indent=2,
            ensure_ascii=False,
        )

        if len(serialized) <= MAX_CHUNK_SIZE:
            return [serialized]

        for key, value in data.items():
            child_prefix = (
                f"{prefix}.{key}"
                if prefix
                else str(key)
            )

            if isinstance(value, (dict, list)):
                blocks.extend(
                    json_to_logical_blocks(
                        value,
                        prefix=child_prefix,
                    )
                )
            else:
                blocks.append(
                    json.dumps(
                        {child_prefix: value},
                        indent=2,
                        ensure_ascii=False,
                    )
                )

        return blocks

    if isinstance(data, list):
        for index, item in enumerate(data):
            child_prefix = (
                f"{prefix}[{index}]"
                if prefix
                else f"[{index}]"
            )

            if isinstance(item, (dict, list)):
                blocks.extend(
                    json_to_logical_blocks(
                        item,
                        prefix=child_prefix,
                    )
                )
            else:
                blocks.append(
                    json.dumps(
                        {child_prefix: item},
                        indent=2,
                        ensure_ascii=False,
                    )
                )

        return blocks

    return [str(data)]


# =========================================================
# CHUNK JSON DOCUMENT
# =========================================================

def chunk_json_text(text):
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return chunk_structured_text(text)

    blocks = json_to_logical_blocks(data)
    return group_blocks(blocks)


# =========================================================
# CHUNK STRUCTURED TEXT DOCUMENT
# =========================================================

def chunk_structured_text(text):
    paragraphs = split_paragraphs(text)

    if not paragraphs:
        return split_long_block(text)

    return group_blocks(paragraphs)


# =========================================================
# ADAPTIVE DOCUMENT CHUNKING
# =========================================================

def chunk_document(
    text,
    source="Unknown",
):
    if not text:
        return []

    text = str(text).strip()

    if not text:
        return []

    text_length = len(text)
    source_lower = str(source).lower()

    # Small files: keep whole.
    if text_length <= SMALL_DOCUMENT_LIMIT:
        return [text]

    # Medium and large files: structure-aware.
    if source_lower.endswith(".json"):
        return chunk_json_text(text)

    return chunk_structured_text(text)


# =========================================================
# BUILD CHUNKS FOR MULTIPLE DOCUMENTS
# =========================================================

def build_chunks(documents):
    all_chunks = []

    for document in documents:
        source = document.get(
            "source",
            "Unknown",
        )

        text = document.get(
            "text",
            "",
        )

        chunks = chunk_document(
            text=text,
            source=source,
        )

        for index, chunk in enumerate(
            chunks,
            start=1,
        ):
            all_chunks.append(
                {
                    "source": source,
                    "chunk_id": index,
                    "text": chunk,
                    "document_length": len(text),
                    "chunk_count": len(chunks),
                }
            )

    return all_chunks


# =========================================================
# COSINE SIMILARITY
# =========================================================

def cosine_similarity(
    tokens_a,
    tokens_b,
):
    counter_a = Counter(tokens_a)
    counter_b = Counter(tokens_b)

    common_words = set(counter_a) & set(counter_b)

    numerator = sum(
        counter_a[word] * counter_b[word]
        for word in common_words
    )

    magnitude_a = math.sqrt(
        sum(
            value * value
            for value in counter_a.values()
        )
    )

    magnitude_b = math.sqrt(
        sum(
            value * value
            for value in counter_b.values()
        )
    )

    if magnitude_a == 0 or magnitude_b == 0:
        return 0.0

    return numerator / (magnitude_a * magnitude_b)


# =========================================================
# SOURCE RELEVANCE BOOST
# =========================================================

def source_relevance_boost(
    query,
    source,
    task_type,
):
    source_lower = str(source).lower()
    boost = 0.0

    if task_type == "validation":
        requirement_hints = [
            "requirement",
            "requirements",
            "brd",
            "business_requirement",
            "user_story",
            "story",
            "spec",
        ]

        if any(
            hint in source_lower
            for hint in requirement_hints
        ):
            boost += 0.35

    if task_type == "summarization":
        source_tokens = set(tokenize(source_lower))
        query_tokens = set(tokenize(query))
        overlap = source_tokens & query_tokens
        boost += min(
            0.20,
            0.05 * len(overlap),
        )

    return boost


# =========================================================
# SCORE ALL CHUNKS
# =========================================================

def score_chunks(
    query,
    documents,
    task_type,
):
    chunks = build_chunks(documents)
    query_tokens = tokenize(query)

    scored_chunks = []

    for chunk in chunks:
        chunk_tokens = tokenize(chunk["text"])

        lexical_score = cosine_similarity(
            query_tokens,
            chunk_tokens,
        )

        source_boost = source_relevance_boost(
            query=query,
            source=chunk["source"],
            task_type=task_type,
        )

        scored_chunks.append(
            {
                **chunk,
                "lexical_score": lexical_score,
                "source_boost": source_boost,
                "score": lexical_score + source_boost,
            }
        )

    scored_chunks.sort(
        key=lambda item: item["score"],
        reverse=True,
    )

    return scored_chunks


# =========================================================
# RETRIEVE BROAD CONTEXT FOR VALIDATION / SUMMARIZATION
# =========================================================

def retrieve_broad_context(
    query,
    documents,
    task_type,
):
    scored_chunks = score_chunks(
        query=query,
        documents=documents,
        task_type=task_type,
    )

    if not scored_chunks:
        return []

    selected = []
    total_chars = 0

    if task_type == "validation":

        # -------------------------------------------------
        # 1. FIND PRIMARY REQUIREMENT SOURCE
        # -------------------------------------------------

        source_scores = {}

        for chunk in scored_chunks:

            source = chunk[
                "source"
            ]

            source_scores[source] = max(
                source_scores.get(
                    source,
                    0.0,
                ),
                chunk["score"],
            )

        ranked_sources = sorted(
            source_scores,
            key=source_scores.get,
            reverse=True,
        )

        primary_source = None

        # -------------------------------------------------
        # 2. INCLUDE ALL CHUNKS FROM PRIMARY SOURCE
        # -------------------------------------------------

        if ranked_sources:

            primary_source = (
                ranked_sources[0]
            )

            primary_chunks = [
                chunk
                for chunk in scored_chunks
                if chunk["source"]
                == primary_source
            ]

            primary_chunks.sort(
                key=lambda item: (
                    item["chunk_id"]
                )
            )

            for chunk in primary_chunks:

                if (
                    total_chars
                    + len(
                        chunk["text"]
                    )
                    > MAX_BROAD_CONTEXT_CHARS
                ):
                    break

                selected.append(
                    chunk
                )

                total_chars += len(
                    chunk["text"]
                )

        # -------------------------------------------------
        # 3. INCLUDE SUPPORTING DOCUMENTS
        # -------------------------------------------------

        supporting_keywords = [
            "api",
            "collection",
            "postman",
            "error",
            "catalog",
            "spec",
            "swagger",
            "openapi",
        ]

        for chunk in scored_chunks:

            if chunk in selected:
                continue

            source_lower = str(
                chunk["source"]
            ).lower()

            is_supporting_source = any(
                keyword in source_lower
                for keyword
                in supporting_keywords
            )

            if not is_supporting_source:
                continue

            if (
                total_chars
                + len(
                    chunk["text"]
                )
                > MAX_BROAD_CONTEXT_CHARS
            ):
                break

            selected.append(
                chunk
            )

            total_chars += len(
                chunk["text"]
            )

        # -------------------------------------------------
        # 4. ADD OTHER RELEVANT CHUNKS IF SPACE REMAINS
        # -------------------------------------------------

        for chunk in scored_chunks:

            if chunk in selected:
                continue

            if chunk["score"] <= 0:
                continue

            if (
                total_chars
                + len(
                    chunk["text"]
                )
                > MAX_BROAD_CONTEXT_CHARS
            ):
                break

            selected.append(
                chunk
            )

            total_chars += len(
                chunk["text"]
            )

        return selected

    # Summarization / end-to-end tasks:
    # broad source coverage within a context budget.
    for chunk in scored_chunks:
        if (
            total_chars
            + len(chunk["text"])
            > MAX_BROAD_CONTEXT_CHARS
        ):
            break

        selected.append(chunk)
        total_chars += len(chunk["text"])

    return selected


# =========================================================
# RETRIEVE FACT LOOKUP CONTEXT
# =========================================================

def retrieve_fact_lookup(
    query,
    documents,
    top_k=DEFAULT_TOP_K,
):
    scored_chunks = score_chunks(
        query=query,
        documents=documents,
        task_type="fact_lookup",
    )

    positive = [
        chunk
        for chunk in scored_chunks
        if chunk["score"] > 0
    ]

    if not positive:
        return []

    best_score = positive[0]["score"]

    relative_threshold = (
        best_score * 0.35
    )

    filtered = [
        chunk
        for chunk in positive
        if chunk["score"] >= relative_threshold
    ]

    return filtered[:top_k]


# =========================================================
# RETRIEVE ALL DOCUMENTS WITHOUT FILTERING
# =========================================================

def retrieve_all_documents(
    query,
    documents,
    task_type,
):

    scored_chunks = score_chunks(
        query=query,
        documents=documents,
        task_type=task_type,
    )

    if not scored_chunks:
        return []

    # Preserve original upload/document order and each
    # document's natural chunk order.
    source_order = {
        document.get(
            "source",
            "Unknown",
        ): index
        for index, document in enumerate(
            documents
        )
    }

    scored_chunks.sort(
        key=lambda item: (
            source_order.get(
                item["source"],
                999999,
            ),
            item["chunk_id"],
        )
    )

    return scored_chunks


# =========================================================
# CALCULATE TOTAL DOCUMENT CORPUS SIZE
# =========================================================

def get_total_corpus_size(
    documents,
):

    return sum(
        len(
            str(
                document.get(
                    "text",
                    "",
                )
            )
        )
        for document in documents
    )


# =========================================================
# RETRIEVE COMPLETE SMALL CORPUS
# =========================================================

def retrieve_complete_small_corpus(
    query,
    documents,
    task_type,
):

    scored_chunks = score_chunks(
        query=query,
        documents=documents,
        task_type=task_type,
    )

    if not scored_chunks:
        return []

    # Preserve the original document order and chunk order.
    source_order = {
        document.get(
            "source",
            "Unknown",
        ): index
        for index, document in enumerate(
            documents
        )
    }

    scored_chunks.sort(
        key=lambda item: (
            source_order.get(
                item["source"],
                999999,
            ),
            item["chunk_id"],
        )
    )

    return scored_chunks


# =========================================================
# RETRIEVE RELEVANT CHUNKS
# =========================================================

def retrieve_relevant_chunks(
    query,
    documents,
    top_k=DEFAULT_TOP_K,
):
    task_type = detect_task_type(
        query
    )

    total_corpus_size = (
        get_total_corpus_size(
            documents
        )
    )

    # -----------------------------------------------------
    # EXPLICIT USER OVERRIDE
    # If the user asks to read/use all documents and not
    # skip anything, bypass retrieval filtering completely.
    # -----------------------------------------------------

    if should_force_full_document_read(
        query
    ):

        return retrieve_all_documents(
            query=query,
            documents=documents,
            task_type=task_type,
        )

    # -----------------------------------------------------
    # SMALL TOTAL CORPUS
    # Keep ALL uploaded documents available to the model.
    # Do not discard supporting documents just because they
    # have a lower lexical score.
    # -----------------------------------------------------

    if (
        total_corpus_size
        <= FULL_CORPUS_LIMIT
    ):

        return retrieve_complete_small_corpus(
            query=query,
            documents=documents,
            task_type=task_type,
        )

    # -----------------------------------------------------
    # LARGE CORPUS
    # Use task-aware retrieval to control context size.
    # -----------------------------------------------------

    if task_type in [
        "validation",
        "summarization",
    ]:

        return retrieve_broad_context(
            query=query,
            documents=documents,
            task_type=task_type,
        )

    return retrieve_fact_lookup(
        query=query,
        documents=documents,
        top_k=top_k,
    )


# =========================================================
# RAG DEBUG LOGGER
# =========================================================

def print_rag_debug(
    query,
    documents,
    retrieved,
):
    task_type = detect_task_type(query)

    print("\n")
    print("=" * 80)
    print("RAG DEBUG")
    print("=" * 80)

    print("\nQUERY:")
    print(query)

    print("\nTASK TYPE:")
    print(task_type)

    total_corpus_size = (
        get_total_corpus_size(
            documents
        )
    )

    print("\nTOTAL CORPUS SIZE:")
    print(
        f"{total_corpus_size} characters"
    )

    print("\nRETRIEVAL MODE:")

    if should_force_full_document_read(
        query
    ):

        print(
            "FORCED FULL DOCUMENT READ "
            "(user requested no skipping)"
        )

    elif (
        total_corpus_size
        <= FULL_CORPUS_LIMIT
    ):

        print(
            "FULL SMALL CORPUS "
            "(all supporting documents included)"
        )

    else:

        print(
            "TASK-AWARE RETRIEVAL"
        )

    print("\nDOCUMENTS RECEIVED:")

    if documents:
        for index, document in enumerate(
            documents,
            start=1,
        ):
            source = document.get(
                "source",
                "Unknown",
            )

            text = document.get(
                "text",
                "",
            )

            chunk_count = len(
                chunk_document(
                    text=text,
                    source=source,
                )
            )

            if len(text) <= SMALL_DOCUMENT_LIMIT:
                strategy = "WHOLE DOCUMENT"
            elif len(text) <= MEDIUM_DOCUMENT_LIMIT:
                strategy = "LARGE STRUCTURED CHUNKS"
            else:
                strategy = "STRUCTURE-AWARE CHUNKS"

            print(
                f"{index}. {source} "
                f"({len(text)} characters, "
                f"{chunk_count} chunk(s), "
                f"{strategy})"
            )
    else:
        print("No documents received.")

    print("\nRETRIEVED CHUNKS:")
    print(len(retrieved))

    for index, chunk in enumerate(
        retrieved,
        start=1,
    ):
        print("\n")
        print("-" * 80)
        print(f"RESULT #{index}")
        print(f"SOURCE: {chunk.get('source')}")
        print(f"CHUNK ID: {chunk.get('chunk_id')}")
        print(
            f"SCORE: "
            f"{chunk.get('score', 0):.6f}"
        )

        if "lexical_score" in chunk:
            print(
                f"LEXICAL SCORE: "
                f"{chunk.get('lexical_score', 0):.6f}"
            )

        if "source_boost" in chunk:
            print(
                f"SOURCE BOOST: "
                f"{chunk.get('source_boost', 0):.6f}"
            )

        print("\nTEXT:")
        print(
            chunk.get(
                "text",
                "",
            )
        )
        print("-" * 80)

    print("\n")
    print("=" * 80)
    print("END RAG DEBUG")
    print("=" * 80)
    print("\n")


# =========================================================
# BUILD RAG CONTEXT
# =========================================================

def build_rag_context(
    query,
    documents,
    top_k=DEFAULT_TOP_K,
):
    retrieved = retrieve_relevant_chunks(
        query=query,
        documents=documents,
        top_k=top_k,
    )

    print_rag_debug(
        query=query,
        documents=documents,
        retrieved=retrieved,
    )

    if not retrieved:
        return {
            "context": "",
            "sources": [],
        }

    sections = []
    sources = []

    for chunk in retrieved:
        source = chunk["source"]
        chunk_id = chunk["chunk_id"]

        sections.append(
            f"""
SOURCE: {source}
CHUNK: {chunk_id}

{chunk["text"]}
"""
        )

        if source not in sources:
            sources.append(source)

    context = "\n".join(sections)

    print("\n")
    print("=" * 80)
    print("FINAL RAG CONTEXT SENT TO GENERIC AGENT")
    print("=" * 80)
    print(context)
    print("=" * 80)
    print("END FINAL RAG CONTEXT")
    print("=" * 80)
    print("\n")

    return {
        "context": context,
        "sources": sources,
    }