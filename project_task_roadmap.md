# 🚀 Project Task Roadmap & Backlog

---

## 📌 General Tasks & Refactoring

| Status | Task | Description / Notes |
| :--- | :--- | :--- |
| `[DONE]` | **Centralize Guardrail Config** | Sort out config by consolidating all guardrail settings into a single dedicated file. |
| `[DONE]` | **Unify Framework to PydanticAI** | Remove LlamaIndex framework and `llm_chat`; unified the framework and converted everything to PydanticAI. |
| `[DONE]` | **Set `llm_chat_name`** | Configure and define the `llm_chat_name` identifier. |
| `[DONE]` | **Remove Knowledge Graph** | Simplified architecture by removing the knowledge graph; relying exclusively on the vector store here. |
| `[DONE]` | **Add Identity to the LLM** | Establish and configure a clear system identity/persona for the LLM. |
| `[DONE]` | **Add Descriptions to All Functions** | Added clear docstrings/descriptions to all production functions to support PydanticAI tool schemas and maintainability. |
| `[DONE]` | **Rewrite Using PEP** | Refactor and format the codebase to strictly follow Python Enhancement Proposals (e.g., PEP 8 style, PEP 484 type hints). |
| `[DONE]` | **Fix bug processing docs** |  |
| `[DONE]` | **add stop button per single doc processing** |  |
| `[DONE]` | **Fix STOP** |  |
| `[DONE]` | **understand how to scale it up** |  |
| `[DONE]` | **understand how to set up an evaluation pipeline** |  |
| `[DONE]` | **fix feedback. Now we stored them in postgres but they are not enabled in the ui** |  |
| `[DONE]` | **add search per chat** |  |
| `[DONE]` | **make the upload async. The user should be able to switch btw chat and docs while docs are being uploaded** |  |
| `[DONE]` | **Test doc visibility** |  |
| `[DONE]` | **Fix Token consuption usage user** |  |
| `[DONE]` | **Make the ux more fluid without a reload of the component or page** |  |
| `[DONE]` | **Make user able to switch among chats while waiting for response** |  |
| `[DONE]` | **Fixed chat name generation in case of errors** |  |
| `[DONE]` | **Study better the code (conversation) and improve it. I think the retry is already built it Agent** |  |
| `[DONE]` | **Fix citation case when a doc is deleted** |  |
| `[DONE]` | **the the input doc icon attached appear attached on the message** |  |
| `[DONE]` | **What if we upload the same common doc from two different users?** | The first upload to the same bucket/path with that filename is stored; later uploads are skipped as “File already stored” and don’t change its uploader or visibility. |
| `[DONE]` | **Add the user the option to decide if to use the google workspace or not** | hitl for reading email |
| `[DONE]` | **For google workspace, the user should log in ** |  |
| `[DONE]` | **Add a config option for enabling the workspace or not** |  |
| `[DONE]` | **Integrate email connectors** |  |
| `[DONE]` | **Integrate google drive connectors** |  |
| `[DONE]` | **Integrate google calendar connectors** |  |
| `[DONE]` | **Add file reader in the your pc** | https://pydantic.dev/docs/ai/harness/filesystem/ |
| `[DONE]` | **Check grafana if it is working** |  |
| `[DONE]` | **Apply skills for each subagent** |  |
| `[DONE]` | **BUG + Make folders select from window and discover all of them: add some cmd line tools for navigating the folder look for the files and so** |  |
| `[DONE]` | **improve the code agent for python with a test tool. Add to the ui a nice code formatter.** |  |
| `[DONE]` | **Activate opa with container and delete the hardcoded local simluation** |  |
| `[DONE]` | **Implement code agent using smolagents + sandbox** | https://github.com/huggingface/smolagents |
| `[DONE]` | **add README to each microservice and revise the whole docs** |  |
| `[DONE]` | **Apply the new ui** |  |
| `[ ]` | **delete all the venv per microservice** |  |
| `[ ]` | **Add config for choosing btw react and planner-execute** |  |
| `[ ]` | **Take a look at PydantiAI** |  |
| `[ ]` | **Improve `md_maker` Using a Framework** | Upgrade `md_maker` by integrating a dedicated Markdown generation/parsing framework. |
| `[ ]` | **add generation images (if enabled) and add to the obserbabiliy. Make enable/disable in a file for cost management** |  |
| `[ ]` | **add graphrag** |  |
| `[ ]` | **add an automatic way to create tools on the fly and store them** |  |





---

## 📝 Changelog & Architectural Decisions

* **Framework Unification:** Dropped LlamaIndex and `llm_chat` in favor of a single, unified **PydanticAI** implementation.
* **Storage Simplification:** Removed the Knowledge Graph layer; vector store is now the sole retrieval backend.
* **Configuration:** Guardrails are now isolated in a single configuration file rather than scattered across modules.

---

## 🔍 Key Insights & Learnings

| Topic | Insight / Takeaway |
| :--- | :--- |
| **Function Descriptions** | With PydanticAI, clear function docstrings and type hints directly act as the tool schema and instructions for the LLM. |
| **Framework Consolidation** | Removing overlapping abstractions (`LlamaIndex` + `llm_chat`) reduces dependency overhead and simplifies agent debugging. |