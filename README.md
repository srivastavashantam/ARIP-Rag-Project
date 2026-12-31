# ARIP: AeroRegulatory Intelligence Platform

![Status: early development](https://img.shields.io/badge/status-early%20development-orange)
![Python 3.13](https://img.shields.io/badge/python-3.13-blue)
![Linting: Ruff](https://img.shields.io/badge/linting-Ruff-purple)
![Types: mypy strict](https://img.shields.io/badge/types-mypy%20strict-blue)
[![Licence: Apache 2.0](https://img.shields.io/badge/licence-Apache%202.0-green)](LICENSE)

**Aviation rules, with evidence.** ARIP is a retrieval-augmented generation (RAG) system that is being built to find the regulations that matter for a question, connect related documents and answer with citations that can be checked.

[Why](#why-this-project) · [Questions](#questions-arip-is-designed-to-answer) · [How it works](#how-it-will-work) · [Example](#example-of-an-answer) · [Status](#project-status) · [Setup](#setup) · [FAQ](#faq)

> [!NOTE]
> **Early development.** ARIP can download regulatory documents, read them and save them in a database. Search and question answering are not available yet.

## Why this project

Before an aviation compliance professional can act, they must know which requirements apply to a **specific aircraft**, a **specific operation** and a **specific date**.

That answer is rarely in one place. It is spread across authorities, document types and revisions, and the documents refer to one another. A missed, superseded or misinterpreted requirement can affect safety and legal compliance.

| How the work is done today | Where it falls short |
|---|---|
| Reading and cross-referencing by hand | Slow, and it depends on knowing where to look |
| Keyword search on a website | Finds exact words, but can miss a rule that uses different words, and does not connect related documents |
| A general AI chatbot | Can sound certain without a source, use an old version or mix authorities |

### One question, many documents

> What are the compliance requirements for operating a Boeing 787-8 with an inoperative APU on a flight longer than 10 hours?

- Which authority's rules apply?
- Which version is in force?
- Does an Airworthiness Directive (AD) cover this aircraft?
- What does the operator's approved Minimum Equipment List (MEL) say?

ARIP is designed to report what the documents support, with a citation for each claim and a separate answer for each authority. If the operator's MEL is not available, ARIP must say so. It must never invent a condition.

## Questions ARIP is designed to answer

| Question | What the answer contains |
|---|---|
| **What does the rule say?** | The requirement, with its document, version, section and paragraph |
| **Does it apply?** | The exact condition, such as the aircraft model or serial numbers, without guessing |
| **Is it in force?** | Whether a version is current, future, superseded or cancelled on a given date |
| **What else is connected?** | The other rules and directives that a document refers to |
| **What is missing?** | The information that is needed before a reliable answer is possible |

## How it will work

ARIP has two separate paths. One prepares documents, the other answers questions. They meet only at storage, so a user's question can never change the regulations.

```mermaid
flowchart TB
    subgraph prepare [Prepare documents]
        direction LR
        A[Official sources] --> B[Read and check details] --> C[Split and embed]
    end
    subgraph answer [Answer questions]
        direction LR
        E[Question] --> F[API] --> G[Search and follow links] --> H[Check evidence] --> I[Write answer] --> J[Verify citations]
    end
    prepare -- fills --> D[(Storage)]
    D -- is searched by --> answer
```

### When ARIP answers, asks or stops

A wrong answer is worse than no answer. ARIP is designed to choose between four results:

```mermaid
flowchart TD
    Q[Question] --> C{Clear, with the<br/>essential details?}
    C -- No --> ASK[Ask the user]
    C -- Yes --> E{What does the<br/>evidence support?}
    E -- Every part --> FULL[Full answer with citations]
    E -- Some parts --> PART[Partial answer, and what is missing]
    E -- Nothing --> NO[No answer, and what was searched]
```

<details>
<summary><b>Why it is difficult, and the planned approach</b></summary>

| Challenge | Planned approach |
|---|---|
| Rules change over time | Store every version with its dates, and search current versions by default |
| Exact identifiers matter, such as `91.213` | Combine keyword search with search by meaning |
| Documents refer to one another | Store the links between rules and follow them |
| A fluent answer can still be wrong | Check that each citation exists and supports its claim |
| Sometimes the evidence is not enough | Ask for the missing detail, or do not answer |

</details>

<details>
<summary><b>Design principles</b></summary>

- **Evidence first:** every claim needs a citation to its source.
- **Separate authorities:** FAA, EASA and DGCA India requirements are never mixed.
- **Clear legal status:** advisory material is never presented as mandatory.
- **Failures stay visible:** a failed search is never reported as "no rule found".
- **Measured choices:** methods and models are compared on the same questions before one is selected.

</details>

<details>
<summary><b>Planned sources</b></summary>

| Authority | Planned documents |
|---|---|
| FAA (United States) | Regulations, Airworthiness Directives and Advisory Circulars |
| EASA (European Union) | Selected Airworthiness Directives and Easy Access Rules |
| DGCA (India) | Civil Aviation Requirements |
| FAA guidance | Aeronautical Information Manual and handbooks, always marked as guidance |

Availability and terms of use are checked before a source is added.

</details>

<details>
<summary><b>Planned tools</b></summary>

| Purpose | Tools |
|---|---|
| Reading documents | pypdfium2, lxml |
| Search and storage | Qdrant, BM25, SQLite |
| RAG workflow | LangChain, LangGraph |
| API | FastAPI |
| Monitoring and evaluation | LangSmith, MLflow, DeepEval |

These are starting choices. Experiments may change them.

</details>

## Example of an answer

This example shows the planned format. It was written by hand and was **not produced by ARIP**.

> **Question:** What does 14 CFR 91.213(b) say about equipment required by an airworthiness directive?
>
> **FAA:** Equipment that an airworthiness directive requires to be operable may not be included in a Minimum Equipment List, unless the directive provides otherwise. [1]
>
> **[1]** 14 CFR 91.213, paragraph (b)(2), binding. [Source: eCFR](https://www.ecfr.gov/current/title-14/section-91.213)
>
> *Verification by authorised personnel is required.*

<details>
<summary><b>The same answer as planned API output</b></summary>

```json
{
  "response_type": "full",
  "answer": [
    {
      "authority": "FAA",
      "text": "Equipment that an airworthiness directive requires to be operable may not be included in a Minimum Equipment List, unless the directive provides otherwise. [1]"
    }
  ],
  "citations": [
    {
      "number": 1,
      "identifier": "14 CFR 91.213",
      "paragraph": "(b)(2)",
      "legal_status": "binding",
      "url": "https://www.ecfr.gov/current/title-14/section-91.213"
    }
  ],
  "missing_information": [],
  "verification_notice": "Verification by authorised personnel is required."
}
```

</details>

## Project status

| Stage | State |
|---|---|
| Project foundation: settings, logging, errors, tests | ✅ Complete |
| Load and check regulatory documents | ✅ Complete for the first sources |
| Build the evaluation questions | Planned |
| Compare chunking and search methods | Planned |
| Generate answers and verify citations | Planned |
| Add the API, monitoring and deployment | Planned |

**What works today**

- Settings from a `.env` file or the environment, checked when they are loaded
- Logging to the terminal and a rotating file, with an ID for each run
- Error messages that name a wrong setting without showing its value
- A downloader that opens only approved websites, follows `robots.txt`, waits between requests and records the address, time and SHA-256 fingerprint of each file
- A download program that shows the number of files first, then a progress bar. It covers the FAA regulations (Title 14 of the CFR), the EASA Easy Access Rules for Air Operations and Continuing Airworthiness, the FAA Aeronautical Information Manual and handbooks, the current FAA Advisory Circulars, the Civil Aviation Requirements of DGCA India, the FAA Airworthiness Directives of selected aircraft and engines, and the details of the EASA directives that they name
- A parser for each source that finds the sections, the full paragraph labels, such as `(a)(3)(ii)`, the dates, the legal status and the applicability
- A comparison of the FAA regulations, EASA rules, AIM and FAA directives with a second reading of the same file. Each difference goes to a review list
- A SQLite database with every version of a document, its sections, its origin, the documents that it names and the points that a person must check
- A record of each load in MLflow, with its numbers, duration and result. It stays on your computer
- Unit and integration tests, linting and strict type checks

```text
src/arip/core/        Settings, logging, errors and the common form of a document
src/arip/ingestion/   Approved sources, robots.txt rules, the download program and the load program
src/arip/parsing/     One parser for each source, paragraph labels and the comparison
src/arip/storage/     The SQLite database
src/arip/monitoring/  Records of the runs in MLflow
tests/unit/           Unit tests
tests/integration/    Tests from the downloaded file to the database
```

ARIP cannot search the documents or answer questions yet.

**Known limits**

- Text inside pictures and scanned pages is not read. These documents are marked as incomplete.
- PDF files are divided by page, not by paragraph.
- ARIP has only the details of the EASA directives, not their text.
- The eCFR file does not give the start date of each section, so this date stays unknown.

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

| Setting | Default | Meaning |
|---|---|---|
| `ARIP_LOG_LEVEL` | `INFO` | The lowest log level to show: `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL` |
| `ARIP_LOG_DIR` | `logs` | The folder for `arip.log` |

### Try the logging

```powershell
.\.venv\Scripts\python.exe -c "import logging; from arip.core.logger import configure_logging; configure_logging(); logging.getLogger('arip.demo').info('Hello from ARIP')"
```

Each run gets its own header and ID, in the terminal and in `logs/arip.log`:

```text
================================================================================
 RUN fdf6d0ba
================================================================================
2026-12-29 20:58:37 | fdf6d0ba | INFO     | arip.demo            | Hello from ARIP
```

### Download the documents

| Data set | Content | Folder |
|---|---|---|
| `faa_regulations` | FAA regulations, Title 14 of the CFR (XML) | `data/raw/ecfr/` |
| `easa_rules` | EASA Easy Access Rules (XML and PDF) | `data/raw/easa/` |
| `faa_aim` | FAA Aeronautical Information Manual, guidance only (HTML and PDF) | `data/raw/faa_guidance/` |
| `faa_handbooks` | FAA aviation handbooks, guidance only (PDF) | `data/raw/faa_guidance/` |
| `faa_ac_pages` | The FAA page of each current Advisory Circular (HTML). Download this before `faa_acs` | `data/raw/faa_ac/` |
| `faa_acs` | Current FAA Advisory Circulars, advisory only (PDF) | `data/raw/faa_ac/` |
| `dgca_cars` | Civil Aviation Requirements of DGCA India (PDF) | `data/raw/dgca/` |
| `faa_directives` | FAA Airworthiness Directives since 1995 that name the Boeing 737, 777 and 787, Airbus A318 to A321 and A350, and the CFM56, LEAP, PW1000G, GE90, GEnx and Trent XWB engines (XML, text and PDF), and a list of all directives | `data/raw/faa_ad/` |
| `easa_searches` | Search results for each EASA AD that the FAA directives name (HTML). Download `faa_directives` first | `data/raw/easa/` |
| `easa_directives` | Details page of each of these EASA ADs, without the PDF files (HTML). Download `easa_searches` first | `data/raw/easa/` |
| `easa_fleet` | Details pages of all European ADs for the Airbus A320 family and A350, and the CFM56, LEAP and Trent XWB engines (HTML) | `data/raw/easa/` |

Show the number of files and their size. This does not download the documents:

```powershell
.\.venv\Scripts\python.exe -m arip.ingestion.run faa_regulations
```

Start the download:

```powershell
.\.venv\Scripts\python.exe -m arip.ingestion.run faa_regulations --start
```

Git ignores the `data` folder. A second run downloads only what is missing.

### Load the documents

This reads the downloaded files, checks them and saves them in `data/arip.db`. It does not use the internet.

```powershell
.\.venv\Scripts\python.exe -m arip.ingestion.load faa_regulations
```

| Name | Download these data sets first |
|---|---|
| `faa_regulations`, `easa_rules`, `faa_aim`, `faa_handbooks`, `dgca_cars`, `faa_directives` | The data set with the same name |
| `faa_acs` | `faa_ac_pages`, then `faa_acs` |
| `easa_directives` | `easa_fleet`, and `easa_directives` if the older directives that the FAA names are needed |
| `all` | All of them |

The load can be repeated at any time. Unchanged documents are not saved again, and a changed document gets a new version. A file that cannot be read is reported and does not stop the others.

Small airplanes, helicopters, airports and older models of the Boeing 737 are left out. The table `review_items` names each directive that was left out and each point that a person must check.

### See the recorded runs

Each load is recorded in `data/mlflow.db`. Show the records:

```powershell
.\.venv\Scripts\python.exe -m arip.monitoring.tracking
```

Then open `http://127.0.0.1:5000` in the browser and choose `document-loading`. Stop with Ctrl + C. Only your computer can open the page, and ARIP switches off the usage data that MLflow sends by default.

### Run the checks

```powershell
.\.venv\Scripts\pytest.exe
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\mypy.exe src tests
```

## FAQ

<details>
<summary><b>Can I use ARIP for a real compliance decision?</b></summary>

No. It cannot answer questions yet. When it can, it will support qualified personnel, who must still verify every requirement in the official source.

</details>

<details>
<summary><b>Can ARIP approve a dispatch or a repair?</b></summary>

No. Approving a dispatch, a repair or a return to service is outside its scope.

</details>

<details>
<summary><b>Why not ask a general AI chatbot?</b></summary>

A chatbot can give a fluent answer that has no source or uses an old rule. ARIP is designed to answer only from stored documents, cite the exact section and stop when the evidence is not sufficient.

</details>

<details>
<summary><b>How will the quality be measured?</b></summary>

Each method will be tested on the same fixed set of questions and compared with a baseline. Results will be added here after they are measured.

</details>

## Important notice

ARIP is designed to support qualified personnel. It does not replace their judgement or grant regulatory approval. Always verify requirements in the official source. ARIP is not affiliated with or endorsed by any aviation authority.

## Licence

Apache License 2.0. See [LICENSE](LICENSE).
