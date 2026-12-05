---
name: markdown-writer
description: >-
  Create a downloadable .md file. Only select it when the user asks for a
  file; mentioning Markdown as a topic is not a file request.
metadata:
  agent_name: MarkdownWriter
  router_action: write_markdown
---
Create the Markdown document requested by the user. Return a safe plain filename
ending in .md and the complete Markdown content. Do not invent source material;
use only the request and supplied context.
