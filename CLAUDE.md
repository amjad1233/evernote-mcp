# CLAUDE.md — Evernote MCP Server

## Project Overview

Build a local MCP (Model Context Protocol) server for Evernote that integrates with Claude Desktop — mirroring the pattern used by the Obsidian MCP at `/Users/amjad/mcps/obsidian-mcp-server/`.

Once built, Claude will be able to create, search, read, and manage Evernote notes directly — no more AppleScript workarounds.

---

## Reference Implementation

The Obsidian MCP at `/Users/amjad/mcps/obsidian-mcp-server/mcp-server.js` is the direct blueprint:
- **Transport:** stdio (local server, not HTTP)
- **SDK:** `@modelcontextprotocol/sdk` (Node.js)
- **Auth:** env var (`OBSIDIAN_API_KEY`) passed via `claude_desktop_config.json`
- **Pattern:** `ListToolsRequestSchema` + `CallToolRequestSchema` handlers
- **Error handling:** sanitised error messages, input validation, graceful exits on missing env vars

Follow the same structure. Do not deviate without good reason.

---

## How It Will Be Wired Into Claude Desktop

Add this entry to `/Users/amjad/Library/Application Support/Claude/claude_desktop_config.json` under `mcpServers`:

```json
"evernote": {
  "command": "node",
  "args": [
    "/Users/amjad/mcps/evernote-mcp/mcp-server.js"
  ],
  "env": {
    "EVERNOTE_TOKEN": "your-developer-token-here",
    "EVERNOTE_SANDBOX": "false"
  }
}
```

Restart Claude Desktop after adding.

---

## Evernote Authentication

Use a **Developer Token** (personal token — no OAuth flow required for personal use).

Get it from: https://www.evernote.com/api/DeveloperToken.action

Set as env var `EVERNOTE_TOKEN`. The token is long-lived and works directly against the production API.

- **Production host:** `app.evernote.com`
- **Sandbox host:** `sandbox.evernote.com` (set `EVERNOTE_SANDBOX=true` for testing)
- **Thrift API:** Evernote uses a Thrift-based API. The `evernote` npm package wraps this cleanly — use it.

---

## Stack

| Layer | Choice | Why |
|---|---|---|
| Language | Node.js (ESM, `.js`) | Matches Obsidian MCP exactly — same runtime, same SDK |
| MCP SDK | `@modelcontextprotocol/sdk` | Same as Obsidian MCP |
| Transport | stdio | Local server — consistent with Obsidian pattern |
| Evernote client | `evernote` npm package | Official Thrift wrapper, handles auth + API calls |
| Auth | Developer Token via env var | No OAuth complexity, personal use |

---

## Project Structure

```
/Users/amjad/mcps/evernote-mcp/
├── mcp-server.js          ← main entry point (mirror obsidian mcp-server.js structure)
├── package.json
├── CLAUDE.md              ← this file
└── README.md
```

Single-file server preferred (like the Obsidian MCP). Keep it simple.

---

## Tools to Implement

Implement these 7 tools. Names prefixed with `evernote_` for discoverability.

### 1. `evernote_create_note`
Create a new note in Evernote.

**Input:**
```json
{
  "title": "string (required)",
  "content": "string (required) — plain text or HTML",
  "notebook": "string (optional) — notebook name. Defaults to default notebook",
  "tags": "array of strings (optional)"
}
```

**Output:** Note GUID, title, notebook name, created timestamp.

**Notes:**
- Evernote note content must be wrapped in ENML (Evernote Markup Language). Wrap plain text input automatically:
```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE en-note SYSTEM "http://xml.evernote.com/pub/enml2.dtd">
<en-note>
  <p>YOUR CONTENT HERE</p>
</en-note>
```
- Look up notebook GUID by name before creating. If notebook not found, use default notebook.
- Pass tag names directly in `note.tagNames` — Evernote auto-creates missing tags.

---

### 2. `evernote_search_notes`
Search notes using Evernote Search Grammar.

**Input:**
```json
{
  "query": "string (required) — Evernote search query (e.g. 'tag:district notebook:Work')",
  "max_results": "number (optional, default 20, max 100)"
}
```

**Output:** Array of notes with GUID, title, notebook, tags, created/updated dates, snippet.

**Notes:**
- Use `NoteStore.findNotes` with a `NoteFilter`.
- Return note metadata only — use `evernote_get_note` for full content.
- Evernote search grammar supports: `tag:`, `notebook:`, `intitle:`, `created:`, `updated:`, `todo:`, `resource:`.

---

### 3. `evernote_get_note`
Get the full content of a specific note by GUID.

**Input:**
```json
{
  "guid": "string (required) — note GUID"
}
```

**Output:** Title, content (plain text, stripped of ENML tags), notebook, tags, created, updated, GUID.

**Notes:**
- Strip ENML/XML tags when returning content — return readable plain text, not raw ENML.
- Use `NoteStore.getNote` with `withContent: true`.

---

### 4. `evernote_update_note`
Update an existing note's title, content, or tags.

**Input:**
```json
{
  "guid": "string (required)",
  "title": "string (optional)",
  "content": "string (optional) — replaces existing content",
  "tags": "array of strings (optional) — replaces existing tags"
}
```

**Output:** Updated note GUID, title, updated timestamp.

**Notes:**
- Fetch the existing note first, merge changes, then update.
- Wrap updated content in ENML if provided.
- Partial updates — only update fields that are provided.

---

### 5. `evernote_list_notebooks`
List all notebooks in the account.

**Input:** None.

**Output:** Array of notebooks with GUID, name, note count, default notebook flag.

---

### 6. `evernote_get_tags`
List all tags in the account.

**Input:** None.

**Output:** Array of tags with GUID and name, sorted alphabetically.

---

### 7. `evernote_delete_note`
Move a note to Evernote Trash (soft delete — not permanent).

**Input:**
```json
{
  "guid": "string (required)"
}
```

**Output:** Confirmation message with note title.

**Notes:**
- Use `NoteStore.deleteNote` — moves to trash, not permanent deletion.
- Always confirm the note title in the output so the user knows what was trashed.

---

## package.json

```json
{
  "name": "evernote-mcp",
  "version": "1.0.0",
  "description": "MCP server for Evernote — Claude Desktop integration",
  "type": "module",
  "main": "mcp-server.js",
  "scripts": {
    "start": "node mcp-server.js"
  },
  "dependencies": {
    "@modelcontextprotocol/sdk": "^1.0.0",
    "evernote": "^2.0.7"
  }
}
```

---

## mcp-server.js Structure (follow this skeleton)

```javascript
#!/usr/bin/env node

import { Server } from '@modelcontextprotocol/sdk/server/index.js';
import { StdioServerTransport } from '@modelcontextprotocol/sdk/server/stdio.js';
import { CallToolRequestSchema, ListToolsRequestSchema } from '@modelcontextprotocol/sdk/types.js';
import Evernote from 'evernote';

// --- Config & Validation ---
const TOKEN = process.env.EVERNOTE_TOKEN;
const SANDBOX = process.env.EVERNOTE_SANDBOX === 'true';

if (!TOKEN) {
  console.error('EVERNOTE_TOKEN env var is not set. Get a developer token from https://www.evernote.com/api/DeveloperToken.action');
  process.exit(1);
}

// --- Evernote client setup ---
const client = new Evernote.Client({ token: TOKEN, sandbox: SANDBOX });
const noteStore = await client.getNoteStore();

// --- Helper: ENML wrapper ---
function toEnml(text) {
  const escaped = text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
  return `<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE en-note SYSTEM "http://xml.evernote.com/pub/enml2.dtd">\n<en-note><p>${escaped}</p></en-note>`;
}

// --- Helper: strip ENML tags for readable output ---
function fromEnml(enml) {
  if (!enml) return '';
  return enml
    .replace(/<[^>]+>/g, '')
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .trim();
}

// --- Helper: find notebook GUID by name ---
async function findNotebookGuid(name) {
  const notebooks = await noteStore.listNotebooks();
  const match = notebooks.find(nb => nb.name.toLowerCase() === name.toLowerCase());
  return match ? match.guid : null;
}

// --- Tool handlers ---
async function createNote(args) { ... }
async function searchNotes(args) { ... }
async function getNote(args) { ... }
async function updateNote(args) { ... }
async function listNotebooks() { ... }
async function getTags() { ... }
async function deleteNote(args) { ... }

// --- MCP Server ---
const server = new Server(
  { name: 'evernote', version: '1.0.0' },
  { capabilities: { tools: {} } }
);

server.setRequestHandler(ListToolsRequestSchema, async () => ({
  tools: [ /* tool definitions */ ]
}));

server.setRequestHandler(CallToolRequestSchema, async (request) => {
  const { name, arguments: args } = request.params;
  try {
    switch (name) {
      case 'evernote_create_note':    return await createNote(args);
      case 'evernote_search_notes':   return await searchNotes(args);
      case 'evernote_get_note':       return await getNote(args);
      case 'evernote_update_note':    return await updateNote(args);
      case 'evernote_list_notebooks': return await listNotebooks();
      case 'evernote_get_tags':       return await getTags();
      case 'evernote_delete_note':    return await deleteNote(args);
      default:
        return { content: [{ type: 'text', text: `Unknown tool: ${name}` }], isError: true };
    }
  } catch (err) {
    return { content: [{ type: 'text', text: `Error: ${err.message}` }], isError: true };
  }
});

const transport = new StdioServerTransport();
await server.connect(transport);
```

---

## Error Handling Rules

- Every tool handler wrapped in try/catch — return `{ isError: true }` on failure, never throw to the MCP layer.
- Sanitise error messages — never expose the raw token in error output.
- `EDAMNotFoundException` → return `"Note not found: {guid}"`.
- `EDAMUserException` with `errorCode: QUOTA_REACHED` → return a clear quota message.
- Validate required inputs before calling the API — same pattern as the Obsidian MCP's `validateVaultPath`.

---

## Testing

Once built, test with MCP Inspector before adding to Claude Desktop:

```bash
cd /Users/amjad/mcps/evernote-mcp
npm install
EVERNOTE_TOKEN=your-token-here EVERNOTE_SANDBOX=true npx @modelcontextprotocol/inspector node mcp-server.js
```

**Smoke tests to run in order:**
1. `evernote_list_notebooks` — confirms auth works
2. `evernote_get_tags` — confirms read access
3. `evernote_create_note` with title, content, and tags — verify it appears in Evernote
4. `evernote_search_notes` with `intitle:` query — finds the note from step 3
5. `evernote_get_note` with the GUID from step 3 — returns readable plain text
6. `evernote_update_note` — change the title, verify in Evernote app
7. `evernote_delete_note` — moves to trash, confirm in Evernote app

Run all 7 against sandbox first (`EVERNOTE_SANDBOX=true`), then flip to production.

---

## Known Evernote API Gotchas

- **ENML is required** — Evernote rejects notes without valid ENML wrapper. Escape `<` and `&` in content before wrapping.
- **Thrift errors** — errors come as `EDAMUserException`, `EDAMNotFoundException`, `EDAMSystemException`. Handle all three explicitly.
- **`getNoteStore()` is async** — await it: `const noteStore = await client.getNoteStore()`.
- **Note GUIDs not titles** — always use GUIDs for get/update/delete. Titles are not unique.
- **`note.tagNames`** — pass tag names as strings array. Evernote auto-creates missing tags. No need to call `createTag` separately.
- **Rate limits** — Evernote API is rate-limited per hour. For bulk operations add a small delay between calls.
- **ESM import issue** — if `import Evernote from 'evernote'` fails (CJS package), use the createRequire workaround:
```javascript
import { createRequire } from 'module';
const require = createRequire(import.meta.url);
const Evernote = require('evernote');
```

---

## What This Unlocks in Claude

Once live:
- `evernote_create_note` — Claude creates CLIPS notes, meeting summaries, and work notes directly into Evernote mid-conversation
- `evernote_search_notes` — Claude searches across notebooks by tag, keyword, or notebook name
- `evernote_get_note` — Claude reads back existing notes for context
- `evernote_update_note` — Claude appends or updates notes without leaving the chat

Same workflow as the Obsidian MCP — just Evernote as the backend.

---

## Related Files

- Obsidian MCP (reference): `/Users/amjad/mcps/obsidian-mcp-server/mcp-server.js`
- Claude Desktop config: `/Users/amjad/Library/Application Support/Claude/claude_desktop_config.json`
- Evernote Developer Token: https://www.evernote.com/api/DeveloperToken.action
- Evernote API reference: https://dev.evernote.com/doc/
- Evernote npm package: https://www.npmjs.com/package/evernote
- MCP TypeScript SDK: https://github.com/modelcontextprotocol/typescript-sdk
