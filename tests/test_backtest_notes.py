"""Regression tests for personal Markdown notes on backtest reports."""

import json
from pathlib import Path
import shutil
import subprocess

import database
import pytest


ROOT = Path(__file__).parents[1]


def test_note_api_round_trip_and_empty_note(client, test_db):
    response = client.get('/api/result/1/note')
    assert response.status_code == 200
    assert response.get_json() == {"result_id": 1, "note": "", "rendered_html": ""}

    markdown = "# Setup\n\n**Promising** but ~~finished~~ still testing."
    response = client.put('/api/result/1/note', json={"note": markdown})
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["result_id"] == 1
    assert payload["note"] == markdown
    assert payload["saved"] is True
    assert '<h1 id="setup">Setup</h1>' in payload["rendered_html"]
    assert "<strong>Promising</strong>" in payload["rendered_html"]
    assert "<s>finished</s>" in payload["rendered_html"]

    assert client.get('/api/result/1/note').get_json()["note"] == markdown

    response = client.put('/api/result/1/note', json={"note": ""})
    assert response.status_code == 200
    assert client.get('/api/result/1/note').get_json()["note"] == ""


def test_note_api_validates_result_payload_and_size(client, test_db):
    assert client.get('/api/result/999/note').status_code == 404
    assert client.put('/api/result/999/note', json={"note": "missing"}).status_code == 404
    assert client.put('/api/result/1/note', json={}).status_code == 400
    assert client.put('/api/result/1/note', json={"note": 42}).status_code == 400
    assert client.put(
        '/api/result/1/note', json={"note": "x" * 100_001}
    ).status_code == 413


def test_note_is_deleted_with_owning_backtest(test_db):
    assert database.save_backtest_note(1, "Result-owned note") is True
    assert database.get_backtest_note(1) == "Result-owned note"

    database.delete_backtest(1)

    assert database.get_backtest_note(1) is None


def test_report_notes_ui_uses_sanitized_server_markdown(client, test_db):
    html = client.get('/report/1').get_data(as_text=True)
    assert html.index("switchReportTab('ai')") < html.index("switchReportTab('notes')")
    assert 'id="notesTab"' in html
    assert 'Edit note' in html
    assert 'maxlength="100000"' in html
    for label in ("Task list", "Table", "Horizontal rule", "Code block", "Footnote"):
        assert f'aria-label="{label}"' in html

    script = client.get('/static/report.js').get_data(as_text=True)
    assert "window.currentPersonalNoteHtml = data.rendered_html || ''" in script
    assert "rendered.innerHTML = window.currentPersonalNoteHtml" in script
    assert "preparePersonalNoteLinks(rendered)" in script
    assert "editor.addEventListener('keydown', handleNoteEditorKeydown)" in script
    assert "function continueNoteMarkdownBlock(event, editor)" in script
    assert "function indentNoteMarkdownBlock(event, editor)" in script
    assert "noteCursorIsInsideFence(editor)" in script
    assert "editor.focus({ preventScroll: true })" in script
    assert "window.scrollTo(scrollX, scrollY)" in script
    assert "button.addEventListener('mousedown', event => event.preventDefault())" in script


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_note_toolbar_caret_and_resize_scroll_behavior():
    script = f"""
const fs = require('fs');
const source = fs.readFileSync({json.dumps(str(ROOT / 'static/report.js'))}, 'utf8');
const section = source.slice(
  source.indexOf('function resizeNoteEditor'),
  source.indexOf('function formatNoteSelection')
);
let focusOptions = null;
const style = {{}};
const editor = {{
  value: '', selectionStart: 0, selectionEnd: 0, scrollHeight: 3864, style,
  focus(options) {{ focusOptions = options; }},
  setRangeText(replacement, start, end, mode) {{
    this.value = this.value.slice(0, start) + replacement + this.value.slice(end);
    if (mode === 'select') {{
      this.selectionStart = start;
      this.selectionEnd = start + replacement.length;
    }} else {{
      this.selectionStart = this.selectionEnd = start + replacement.length;
    }}
  }}
}};
global.document = {{
  documentElement: {{ scrollHeight: 4636 }},
  getElementById: id => editor
}};
global.window = {{
  scrollX: 0, scrollY: 3916, innerHeight: 720,
  scrollTo(x, y) {{ this.scrollX = x; this.scrollY = y; }}
}};
Object.defineProperty(style, 'height', {{
  set(value) {{
    this.value = value;
    document.documentElement.scrollHeight = value === 'auto' ? 1014 : 4660;
  }}
}});
eval(section);
prefixNoteLines('- ');
if (editor.value !== '- ') throw new Error(`unexpected value: ${{editor.value}}`);
if (editor.selectionStart !== 2 || editor.selectionEnd !== 2) {{
  throw new Error(`marker selected: ${{editor.selectionStart}}-${{editor.selectionEnd}}`);
}}
if (!focusOptions || focusOptions.preventScroll !== true) throw new Error('focus may scroll');
if (window.scrollY !== 3940) throw new Error(`unexpected scroll position: ${{window.scrollY}}`);
"""
    result = subprocess.run(
        ["node", "-e", script], cwd=ROOT, text=True, capture_output=True, check=False
    )
    assert result.returncode == 0, result.stderr


def test_task_list_only_permits_checkbox_inputs():
    """Restrict the note sanitizer to the checkbox type emitted by task lists."""
    from note_markdown import render_note_markdown
    markup = render_note_markdown('- [x] Reviewed\n\n<input type="text">')
    assert '<input' in markup and 'type="checkbox"' in markup
    assert '<input type="text"' not in markup
