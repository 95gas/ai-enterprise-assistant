# Frontend Architecture, i18n & White-Label Theming

The **`client/`** application is a modern Single-Page Application (SPA) built with **React**, **TypeScript**, **Vite**, **Tailwind CSS**, and **Shadcn/Radix UI**, engineered to support real-time tool progress, multi-language localization, and multi-tenant white-label deployments.

---

## Frontend Application Architecture

```mermaid
flowchart TB
    Main["main.tsx + Lingui i18n"] --> Providers["Context Providers<br/>AuthProvider | ThemeProvider | SocketProvider"]
    Providers --> Router["ProtectedRoute & App.tsx Layout"]
    Router --> Sidebar["AppSidebar.tsx"]
    Router --> Pages["Route Views"]

    subgraph Pages["Application Routes (src/routes/)"]
        Login["/login (LoginPage)"]
        Ask["/ask (AskPage)"]
        Chats["/chats (ChatsPage & ChatPage)"]
        Docs["/documents (DocumentPage)"]
        Settings["/settings (SettingsPage)"]
        Info["/manual | /changelogs | /privacy"]
    end

    subgraph ChatUI["Interactive Chat & Agent Trace Components"]
        Header["ChatHeader"]
        MsgList["ChatMessages + StyledMarkdown"]
        Trace["PersistentTraceBlock & AgentActionRow"]
        Textbox["ChatTextbox + files + per-chat Workspace switch"]
        Approval["ChatApprovalCard (email reads / Workspace mutations)"]
        Dialogs["MessageInfoDialog | TokenUsageDialog"]
    end

    Chats --> ChatUI
    Ask --> ChatUI
    ChatUI --> Approval
```

---

## Core Modules & Component Directory

### 1. Context Providers (`client/src/components/providers/`)
- **`AuthProvider.tsx`**: Manages authenticated user session state, JWT persistence, login/logout lifecycle, and user profile hydration (`UserProfileDialog.tsx`).
- **`ProtectedRoute.tsx`**: Guards private application routes (`/ask`, `/chats`, `/documents`, `/settings`), redirecting unauthenticated users to `/login`.
- **`SocketProvider.tsx`**: Establishes and auto-reconnects the WebSocket connection for streaming LLM tokens, live `AgentAction` events, and background ingestion status updates.
- **`ThemeProvider.tsx`**: Controls light/dark/system theme modes and applies tenant-specific CSS custom properties.

### 2. Multi-Agent & Chat Experience (`client/src/components/sections/`)
- **`ChatMessages.tsx` & `styled-markdown.tsx`**: Renders rich Markdown responses with syntax-highlighted code blocks, LaTeX math notation, structured tables, and interactive inline citations. User-message attachments use the same file-type icons as the composer and stay in a single horizontally scrollable row; filenames are truncated visually and shown in full on hover.
- **`PersistentTraceBlock.tsx` & `AgentActionRow.tsx`**: Real-time collapsible execution inspector showing concise tool/progress summaries and execution durations without exposing private chain-of-thought.
- **`ChatDocuments.tsx`**: Displays documents cited in answers. Document search is scoped by server-side user permissions; users do not select search documents in the chat box.
- **`ChatTextbox.tsx`**: Supports file attachments, the OpenRouter model picker, and the per-conversation **Use Google Workspace** switch in its `+` popover. The selected model is remembered in browser storage and submitted with each chat turn. Workspace use defaults off and requires account connection plus the user-level Settings opt-in.
- **`ChatApprovalCard.tsx`**: Inline Approve/Deny card with bounded, secret-redacted parameter previews for gated email-content reads and Workspace mutations.
- **`document-viewer.tsx` & `pdf-viewer.tsx`**: Built-in document and PDF previewer powered by `pdf.worker.min`, allowing users to inspect cited pages directly inside the app.
- **`TokenUsageDialog.tsx` & `lib/tokens/forecast.ts`**: Visualizes per-message and historical token consumption alongside predictive usage forecasting.
- **`MessageInfoDialog.tsx`**: Exposes detailed message telemetry (model name, latency, token breakdown, trace ID). `ChatMessages.tsx` provides per-assistant-message thumbs-up/down ratings.

### 3. Typed API Layer (`client/src/api/`)
- `apps.ts`: Tenant/application configuration metadata.
- `chat.ts`: Conversation CRUD, message submission, and per-message rating endpoints.
- `googleWorkspace.ts`: Settings status/preferences, Google OAuth start, and account disconnect requests.
- `document.ts`: Document upload (`styled-dropzone.tsx`), listing (`DocumentsTableCard.tsx`), and deletion.
- `featureFlags.ts`: Dynamic feature toggles (`useFeatureFlags.ts`) controlling experimental agents or SharePoint sync UI.
- `model.ts`: Available LLM/agent profile discovery.
- `usage.ts`: Token usage metrics and forecasting queries.

---

## Internationalization (i18n) with Lingui

The client supports full multi-language localization configured in `client/lingui.config.js` and `client/src/i18n.ts`:
- **Supported Locales**:
  - `en` — English (`client/src/locales/en/messages.po`)
  - `it` — Italian (`client/src/locales/it/messages.po`)
  - `zh` — Chinese (`client/src/locales/zh/messages.po`)
- **Localized In-App Documentation (`client/src/docs/`)**:
  - User Manuals: `manual.en.md`, `manual.it.md` (`ManualPage.tsx`)
  - Changelogs: `changelog.en.md`, `changelog.it.md` (`ChangelogsPage.tsx`)
  - Privacy Policies: `privacy.en.md`, `privacy.it.md` (`PrivacyPage.tsx`)
  - The `zh` locale is supplied by Lingui translation catalogs; it does not currently have separate Markdown copies of these pages.

---

## Multi-Tenant White-Label Architecture (`client/config/`)

`ai-enterprise-assistant` supports white-label brand builds out of the box via `client/config/`. Each tenant directory encapsulates brand-specific environment variables, Nginx routing rules, CSS design tokens, and vector logos:

| Tenant Profile | Directory | Customizations Included |
| :--- | :--- | :--- |
| **Default** | `client/config/default/` | `.env`, `nginx.conf`, `public/icon.svg`, `public/logo.svg`, `src/index.css` |
| **AskMe** | `client/config/askme/` | `.env`, `nginx.conf`, `public/icon.svg`, `public/logo.svg`, `src/index.css` |
| **Necto** | `client/config/necto/` | `.env`, `nginx.conf`, `public/icon.svg`, `public/logo.svg`, `src/index.css` |

### Building a Tenant-Specific Frontend Bundle
During CI/CD or Docker image builds (`docker/client/Dockerfile`), selecting a tenant profile copies the corresponding `.env`, `nginx.conf`, `public/{icon,logo}.svg`, and `src/index.css` into the `client/` root prior to `vite build`, producing a fully branded static bundle served by Nginx.
