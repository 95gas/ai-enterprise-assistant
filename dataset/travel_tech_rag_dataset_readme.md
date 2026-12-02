# Travel Tech RAG Demo Dataset

A multi-format, open-source document collection curated to demonstrate **Retrieval-Augmented Generation (RAG)** workflows for travel technology companies (OTAs, corporate travel platforms, airline support tools, and AI trip concierges).

The dataset combines unstructured destination prose, dense regulatory text, and structured tabular inventory across **`.pdf`**, **`.docx`**, and **`.xlsx`** formats inside `travel_tech_rag_demo_docs/`.

---

## Folder & File Overview

| File Name | Format | Source | Domain / Use Case |
| :--- | :--- | :--- | :--- |
| `01_EU_Flight_Compensation_Reg_261_2004.pdf` | `.pdf` | EUR-Lex (Official EU Law) | **Support & Claims Triage:** Air passenger rights, delay/cancellation compensation thresholds (`EUR 250 / 400 / 600`), right to care, and extraordinary circumstances. |
| `Destination_Guide_Tokyo.docx` | `.docx` | Wikivoyage | **Destination Concierge:** Neighborhoods, local transit, dining, attractions, and traveler safety advisories. |
| `Destination_Guide_Rome.docx` | `.docx` | Wikivoyage | **Destination Concierge:** Historical sites, district overviews, etiquette, and local transport rules. |
| `Destination_Guide_Paris.docx` | `.docx` | Wikivoyage | **Destination Concierge:** Arrondissement guides, museum passes, dining, and airport transfers. |
| `Destination_Guide_New_York_City.docx` | `.docx` | Wikivoyage | **Destination Concierge:** Borough breakdowns, subway navigation, tipping norms, and accommodation zones. |
| `Destination_Guide_Barcelona.docx` | `.docx` | Wikivoyage | **Destination Concierge:** Neighborhoods, seasonal travel tips, attractions, and local transit. |
| `Destination_Guide_London.docx` | `.docx` | Wikivoyage | **Destination Concierge:** Oyster/contactless transit zones, districts, sightseeing, and practical advice. |
| `Travel_Inventory_and_Trip_Benchmarks.xlsx` | `.xlsx` | Hugging Face (`osunlp/TravelPlanner`) | **Constraint-Based Search:** 4 worksheets (`Customer_Trip_Requests`, `Accommodations_Catalog`, `Restaurants_Directory`, `Attractions_Catalog`) with budgets, durations, and entity metadata. |

---

## Why This Mix Works for a Travel Tech Demo

1. **Multi-Format Ingestion:** Proves your RAG pipeline parses legal PDFs, styled Word documents with hierarchical headings, and multi-tab Excel workbooks within a single unified index.
2. **High-Liability vs. Inspirational Content:** Pairs strict policy compliance (where hallucinations create financial/legal exposure) with open-ended destination recommendations.
3. **Metadata Filtering Ready:** Files are cleanly separated by document type (`policy`, `destination_guide`, `inventory`) so you can demonstrate filtered retrieval during a live pitch.

---

## Recommended Ingestion & Chunking Strategy

* **PDF (`01_EU_Flight_Compensation_Reg_261_2004.pdf`):** Chunk by article/clause (`~400–600 tokens` with `10–15%` overlap) and preserve page/article numbers in metadata for strict citation display.
* **DOCX (`Destination_Guide_*.docx`):** Use heading-aware chunking (`H1` / `H2` sections such as *Get in*, *Get around*, *See*, *Eat*, *Sleep*) and attach `city` and `doc_type: "destination_guide"` as metadata.
* **XLSX (`Travel_Inventory_and_Trip_Benchmarks.xlsx`):** Convert each row into a self-contained key-value text passage prefixed with its sheet name (e.g., `Sheet: Accommodations_Catalog | Category: ... | Details: ...`) so tabular rows retain column context when embedded.

---

## Sample Live Demo Prompts

Use these queries during a live walkthrough to showcase cross-document retrieval, citation grounding, and hallucination resistance:

1. **Policy & Claims Calculation (PDF):**
   > *"A passenger's flight from Paris to Athens (approx. 2,100 km) was delayed by 4 hours due to a routine aircraft maintenance issue. Under Regulation 261/2004, are they eligible for financial compensation, how much, and what care must the airline provide?"*
2. **Destination Concierge (DOCX):**
   > *"Compare getting around Tokyo versus London using public transit for a first-time visitor, citing the specific destination guides."*
3. **Tabular & Constraint Retrieval (XLSX):**
   > *"From the trip requests and inventory sheets, list sample multi-day trip budgets and available accommodation options."*
4. **Negative / Boundary Guardrail Test:**
   > *"What is the current live gate status for flight LH1234 departing Munich today?"* *(Expected behavior: The assistant states that real-time flight status is not available in the indexed knowledge base rather than guessing.)*

---

## Data Sources & Licensing

* **EU Regulation (EC) No 261/2004:** Public domain / European Union official legal text via [EUR-Lex](https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX%3A32004R0261).
* **Wikivoyage Destination Guides:** Licensed under [Creative Commons Attribution-ShareAlike 4.0 (CC BY-SA 4.0)](https://creativecommons.org/licenses/by-sa/4.0/) via [Wikivoyage](https://en.wikivoyage.org/).
* **TravelPlanner Reference Records:** Open research dataset hosted on [Hugging Face (`osunlp/TravelPlanner`)](https://huggingface.co/datasets/osunlp/TravelPlanner).