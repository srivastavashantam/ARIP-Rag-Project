# ARIP: AeroRegulatory Intelligence Platform

ARIP is a retrieval-augmented generation (RAG) system for aviation regulations. It is being built to find the rules that matter for a question, connect related documents and answer with citations that can be checked.

> **Status:** Early development. The project foundation is complete. Document loading, search and question answering are not available yet.

## Why this project

Before an aviation compliance professional can act, they must know which requirements apply to a **specific aircraft**, a **specific operation** and a **specific date**.

That answer is rarely in one place. It is spread across authorities, document types and revisions, and the documents refer to one another. A missed, superseded or misinterpreted requirement can affect safety and legal compliance.

### How the work is done today

| Approach | Where it falls short |
|---|---|
| Reading and cross-referencing by hand | Slow, and it depends on knowing where to look |
| Keyword search on a website | Finds exact words, but can miss a rule that uses different words, and does not connect related documents |
| A general AI chatbot | Can sound certain without a source, use an old version or mix authorities |

### An example

> What are the compliance requirements for operating a Boeing 787-8 with an inoperative APU on a flight longer than 10 hours?

One question raises several others. Which authority's rules apply? Which version is in force? Does an Airworthiness Directive cover this aircraft? What does the operator's approved Minimum Equipment List (MEL) say?

ARIP is designed to report what the documents support, with a citation for each claim and a separate answer for each authority. If the operator's MEL is not available, ARIP must say so. It must never invent a condition.

## Questions ARIP is designed to answer

1. **What does the rule say?** The requirement, with its document, version, section and paragraph.
2. **Does it apply?** The exact condition, such as the aircraft model or serial numbers. ARIP does not guess.
3. **Is it in force?** Whether a version is current, future, superseded or cancelled on a given date.
4. **What else is connected?** The other rules and directives that a document refers to.
5. **What is missing?** The information that is needed before a reliable answer is possible.

## Why it is difficult

| Challenge | Planned approach |
|---|---|
| Rules change over time | Store every version with its dates, and search current versions by default |
| Exact identifiers matter, such as `91.213` | Combine keyword search with search by meaning |
| Documents refer to one another | Store the links between rules and follow them |
| A fluent answer can still be wrong | Check that each citation exists and supports its claim |
| Sometimes the evidence is not enough | Ask for the missing detail, or do not answer |

## Design principles

- **Evidence first:** every claim needs a citation to its source.
- **Separate authorities:** FAA, EASA and DGCA India requirements are never mixed.
- **Clear legal status:** advisory material is never presented as mandatory.
- **Failures stay visible:** a failed search is never reported as "no rule found".
- **Measured choices:** methods and models are compared on the same questions before one is selected.

## Planned architecture

```text
PREPARE DOCUMENTS                      ANSWER QUESTIONS

Official sources                       User's question
       |                                      |
       v                                      v
Read and check details                 API: validate the request
       |                                      |
       v                                      v
Split and embed                        Search and follow links
       |                                      |
       v                                      v
Storage  ----------------------------> Check the evidence
                                              |
                                              v
                                       Write the answer
                                              |
                                              v
                                       Verify every citation
```

| Purpose | Planned tools |
|---|---|
| Reading documents | pypdfium2, lxml |
| Search and storage | Qdrant, BM25, SQLite |
| RAG workflow | LangChain, LangGraph |
| API | FastAPI |
| Monitoring and evaluation | LangSmith, MLflow, DeepEval |

These are starting choices. Experiments may change them.

## What works today

- Settings from a `.env` file or the environment, checked when they are loaded
- Logging to the terminal and a rotating file, with an ID for each run
- Error messages that name a wrong setting without showing its value
- Unit tests, linting and strict type checks

```text
src/arip/core/   Settings, logging and errors
tests/unit/      Unit tests
```

## Setup

You need Python 3.13 and Git. These commands are for Windows PowerShell.

```powershell
git clone https://github.com/srivastavashantam/ARIP-Rag-Project.git
cd ARIP-Rag-Project
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pip install -e .
```

The default settings work without a `.env` file. To change them, copy `.env.example` to `.env` and edit the values.

## Checks

```powershell
.\.venv\Scripts\pytest.exe
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\mypy.exe src tests
```

## Roadmap

- [x] Project foundation
- [ ] Load and check regulatory documents
- [ ] Build the evaluation questions
- [ ] Compare chunking and search methods
- [ ] Generate answers and verify citations
- [ ] Add the API, monitoring and deployment

## Important notice

ARIP is designed to support qualified personnel. It does not replace their judgement or grant regulatory approval. Always verify requirements in the official source. ARIP is not affiliated with or endorsed by any aviation authority.

## Licence

Apache License 2.0. See [LICENSE](LICENSE).
