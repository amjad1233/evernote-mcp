#!/usr/bin/env python3
"""
Evernote MCP Server
Integrates Evernote with Claude Desktop via the Model Context Protocol.
Uses a developer token for auth — no OAuth required.
"""

import html as html_module
import os
import re
import sys

import evernote.edam.notestore.NoteStore as NoteStore
import evernote.edam.type.ttypes as Types
import evernote.edam.userstore.UserStore as UserStore
import thrift.protocol.TBinaryProtocol as TBinaryProtocol
import thrift.transport.THttpClient as THttpClient
from evernote.edam.error.ttypes import (
    EDAMNotFoundException,
    EDAMSystemException,
    EDAMUserException,
)
from mcp.server.fastmcp import FastMCP

# ---------------------------------------------------------------------------
# Config & validation
# ---------------------------------------------------------------------------

TOKEN = os.environ.get("EVERNOTE_TOKEN")
SANDBOX = os.environ.get("EVERNOTE_SANDBOX", "false").lower() == "true"

if not TOKEN:
    print(
        "EVERNOTE_TOKEN env var is not set. "
        "Get a developer token from https://www.evernote.com/api/DeveloperToken.action",
        file=sys.stderr,
    )
    sys.exit(1)

SERVICE_HOST = "sandbox.evernote.com" if SANDBOX else "www.evernote.com"


# ---------------------------------------------------------------------------
# Thrift client helpers (bypasses oauth2 dependency — not needed for dev tokens)
# ---------------------------------------------------------------------------

def _thrift_client(client_class: type, url: str):
    http = THttpClient.THttpClient(url)
    protocol = TBinaryProtocol.TBinaryProtocol(http)
    return client_class(protocol)


def _get_note_store() -> "NoteStore.Client":
    """Bootstrap: ask UserStore for the NoteStore URL, then return a NoteStore client."""
    user_store_url = f"https://{SERVICE_HOST}/edam/user"
    us = _thrift_client(UserStore.Client, user_store_url)
    note_store_url = us.getNoteStoreUrl(TOKEN)
    return _thrift_client(NoteStore.Client, note_store_url)


# Initialise once at startup
note_store = _get_note_store()


# ---------------------------------------------------------------------------
# ENML helpers
# ---------------------------------------------------------------------------

def to_enml(text: str) -> str:
    """Wrap plain text in the ENML envelope required by Evernote."""
    escaped = (
        text.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE en-note SYSTEM "http://xml.evernote.com/pub/enml2.dtd">\n'
        f"<en-note><p>{escaped}</p></en-note>"
    )


def from_enml(enml: str) -> str:
    """Convert ENML to clean, readable plain text.

    Handles three storage variants:
      1. Proper ENML tags (<h1>…</h1>)
      2. CDATA-wrapped HTML (<![CDATA[<h1>…</h1>]]>)
      3. Entity-encoded HTML inside CDATA (&lt;h1&gt;…&lt;/h1&gt;)
    """
    if not enml:
        return ""
    # Strip XML declaration and DOCTYPE
    enml = re.sub(r"<\?xml[^?]*\?>", "", enml)
    enml = re.sub(r"<!DOCTYPE\b[^>]*>", "", enml)
    # Unwrap CDATA (keep inner content)
    enml = re.sub(r"<!\[CDATA\[(.*?)]]>", r"\1", enml, flags=re.DOTALL)
    # Decode HTML entities — handles entity-encoded tags inside CDATA
    enml = html_module.unescape(enml)
    # Insert newlines for block-level and line-break elements before stripping
    enml = re.sub(
        r"<(p|div|h[1-6]|li|tr|br|blockquote|en-media)\b[^>]*/?>",
        "\n", enml, flags=re.IGNORECASE,
    )
    enml = re.sub(
        r"</(p|div|h[1-6]|li|tr|blockquote)\b[^>]*>",
        "\n", enml, flags=re.IGNORECASE,
    )
    # Strip all remaining tags
    enml = re.sub(r"<[^>]+>", "", enml)
    # Clean up whitespace
    lines = [line.rstrip() for line in enml.splitlines()]
    result = re.sub(r"\n{3,}", "\n\n", "\n".join(lines))
    return result.strip()


def sanitize_error(msg: str) -> str:
    if not isinstance(msg, str):
        return "Unknown error"
    # Never expose the token
    return re.sub(r"S=s\d+:U=\w+:E=\w+:C=\w+:P=\w+:A=\w+:V=\w+:[A-Za-z0-9:]+", "[REDACTED]", msg)[:500]


# ---------------------------------------------------------------------------
# Notebook lookup helper
# ---------------------------------------------------------------------------

def find_notebook_guid(name: str) -> str | None:
    for nb in note_store.listNotebooks(TOKEN):
        if nb.name.lower() == name.lower():
            return nb.guid
    return None


# ---------------------------------------------------------------------------
# MCP server + tools
# ---------------------------------------------------------------------------

mcp = FastMCP("evernote")


@mcp.tool()
def evernote_create_note(
    title: str,
    content: str,
    notebook: str = None,
    tags: list[str] = None,
) -> dict:
    """
    Create a new note in Evernote.

    Args:
        title: Note title (required).
        content: Plain text or HTML content (required). Automatically wrapped in ENML.
        notebook: Notebook name to file the note in. Defaults to default notebook if not found.
        tags: Optional list of tag names. Missing tags are created automatically.
    """
    try:
        note = Types.Note()
        note.title = title
        note.content = to_enml(content)

        if notebook:
            guid = find_notebook_guid(notebook)
            if guid:
                note.notebookGuid = guid

        if tags:
            note.tagNames = tags

        created = note_store.createNote(TOKEN, note)
        return {
            "guid": created.guid,
            "title": created.title,
            "notebookGuid": created.notebookGuid,
            "created": created.created,
        }
    except EDAMUserException as e:
        if e.errorCode == 3:  # QUOTA_REACHED
            return {"error": "Evernote storage quota reached. Free up space or upgrade your plan."}
        return {"error": sanitize_error(str(e))}
    except EDAMNotFoundException as e:
        return {"error": f"Resource not found: {sanitize_error(str(e))}"}
    except EDAMSystemException as e:
        return {"error": f"Evernote system error: {sanitize_error(str(e))}"}


@mcp.tool()
def evernote_search_notes(query: str, max_results: int = 20) -> list[dict]:
    """
    Search notes using Evernote Search Grammar.

    Supports: tag:, notebook:, intitle:, created:, updated:, todo:, resource:
    Example queries: 'tag:district', 'notebook:Work project', 'intitle:meeting'

    Args:
        query: Evernote search query string (required).
        max_results: Maximum results to return (default 20, max 100).
    """
    try:
        note_filter = NoteStore.NoteFilter()
        note_filter.words = query

        result_spec = NoteStore.NotesMetadataResultSpec()
        result_spec.includeTitle = True
        result_spec.includeNotebookGuid = True
        result_spec.includeTagGuids = True
        result_spec.includeCreated = True
        result_spec.includeUpdated = True
        result_spec.includeAttributes = True

        max_results = min(max_results or 20, 100)
        results = note_store.findNotesMetadata(TOKEN, note_filter, 0, max_results, result_spec)

        return [
            {
                "guid": n.guid,
                "title": n.title,
                "notebookGuid": n.notebookGuid,
                "tagGuids": n.tagGuids or [],
                "created": n.created,
                "updated": n.updated,
            }
            for n in (results.notes or [])
        ]
    except EDAMUserException as e:
        return [{"error": sanitize_error(str(e))}]
    except EDAMSystemException as e:
        return [{"error": f"Evernote system error: {sanitize_error(str(e))}"}]


@mcp.tool()
def evernote_get_note(guid: str) -> dict:
    """
    Get the full content of a specific note by GUID.
    Returns plain text (ENML tags stripped), title, notebook, tags, and timestamps.

    Args:
        guid: Note GUID (required). Obtain from evernote_search_notes.
    """
    try:
        note = note_store.getNote(TOKEN, guid, True, False, False, False)
        return {
            "guid": note.guid,
            "title": note.title,
            "content": from_enml(note.content),
            "notebookGuid": note.notebookGuid,
            "tagNames": note.tagNames or [],
            "created": note.created,
            "updated": note.updated,
        }
    except EDAMNotFoundException:
        return {"error": f"Note not found: {guid}"}
    except EDAMUserException as e:
        return {"error": sanitize_error(str(e))}
    except EDAMSystemException as e:
        return {"error": f"Evernote system error: {sanitize_error(str(e))}"}


@mcp.tool()
def evernote_update_note(
    guid: str,
    title: str = None,
    content: str = None,
    tags: list[str] = None,
) -> dict:
    """
    Update an existing note's title, content, or tags. Only provided fields are changed.

    Args:
        guid: Note GUID to update (required).
        title: New title (optional).
        content: New content — replaces existing content (optional).
        tags: New tag list — replaces existing tags (optional).
    """
    try:
        note = note_store.getNote(TOKEN, guid, True, False, False, False)

        if title is not None:
            note.title = title
        if content is not None:
            note.content = to_enml(content)
        if tags is not None:
            note.tagNames = tags
            note.tagGuids = None  # let tagNames take precedence

        updated = note_store.updateNote(TOKEN, note)
        return {
            "guid": updated.guid,
            "title": updated.title,
            "updated": updated.updated,
        }
    except EDAMNotFoundException:
        return {"error": f"Note not found: {guid}"}
    except EDAMUserException as e:
        return {"error": sanitize_error(str(e))}
    except EDAMSystemException as e:
        return {"error": f"Evernote system error: {sanitize_error(str(e))}"}


@mcp.tool()
def evernote_list_notebooks() -> list[dict]:
    """List all notebooks in the Evernote account with their GUIDs and names."""
    try:
        notebooks = note_store.listNotebooks(TOKEN)
        return [
            {
                "guid": nb.guid,
                "name": nb.name,
                "defaultNotebook": nb.defaultNotebook or False,
            }
            for nb in notebooks
        ]
    except EDAMUserException as e:
        return [{"error": sanitize_error(str(e))}]
    except EDAMSystemException as e:
        return [{"error": f"Evernote system error: {sanitize_error(str(e))}"}]


@mcp.tool()
def evernote_get_tags() -> list[dict]:
    """List all tags in the Evernote account, sorted alphabetically."""
    try:
        tags = note_store.listTags(TOKEN)
        return sorted(
            [{"guid": t.guid, "name": t.name} for t in tags],
            key=lambda x: x["name"].lower(),
        )
    except EDAMUserException as e:
        return [{"error": sanitize_error(str(e))}]
    except EDAMSystemException as e:
        return [{"error": f"Evernote system error: {sanitize_error(str(e))}"}]


@mcp.tool()
def evernote_delete_note(guid: str) -> dict:
    """
    Move a note to Evernote Trash (soft delete — recoverable from Trash).

    Args:
        guid: Note GUID to trash (required).
    """
    try:
        # Fetch title first so we can confirm what was deleted
        note = note_store.getNote(TOKEN, guid, False, False, False, False)
        title = note.title
        note_store.deleteNote(TOKEN, guid)
        return {"status": "trashed", "guid": guid, "title": title}
    except EDAMNotFoundException:
        return {"error": f"Note not found: {guid}"}
    except EDAMUserException as e:
        return {"error": sanitize_error(str(e))}
    except EDAMSystemException as e:
        return {"error": f"Evernote system error: {sanitize_error(str(e))}"}


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    mcp.run()
