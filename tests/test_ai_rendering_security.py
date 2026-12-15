"""Exercise AI rendering with hostile model and API strings."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).parents[1]


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_ai_rendering_treats_hostile_content_as_text():
    payload = "<svg onload=alert(1)><script>alert(2)</script>\"'javascript:bad"
    script = f"""
const fs = require('fs');
const source = fs.readFileSync({json.dumps(str(ROOT / 'static/report.js'))}, 'utf8');
let interpretedHtml = 0;
class Element {{
  constructor(tag='div') {{
    this.tagName = tag; this.children = []; this.style = {{}}; this.className = '';
    this._text = ''; this.classList = {{ add: () => {{}}, remove: () => {{}}, toggle: () => {{}} }}; this.scrollHeight = 0;
  }}
  set textContent(value) {{ this._text = String(value ?? ''); }}
  get textContent() {{ return this._text + this.children.map(c => c.textContent || '').join(''); }}
  set innerHTML(value) {{ interpretedHtml++; throw new Error('innerHTML used'); }}
  appendChild(child) {{ this.children.push(child); return child; }}
  replaceChildren(...children) {{ this.children = children; this._text = ''; }}
  addEventListener() {{}}
}}
const elements = new Map();
const get = id => {{ if (!elements.has(id)) elements.set(id, new Element()); return elements.get(id); }};
global.document = {{
  getElementById: get,
  createElement: tag => new Element(tag),
  createTextNode: text => {{ const node = new Element('#text'); node.textContent = text; return node; }},
  querySelector: selector => selector === '.error-message' ? get('errorMessage') : new Element(),
  addEventListener: () => {{}}
}};
const renderingStart = source.indexOf('function appendTextElement');
const renderingEnd = source.indexOf('async function sendChatMessage');
eval(source.slice(renderingStart, renderingEnd));
global.renderValidationCharts = () => {{}};
const validationStart = source.indexOf('function renderValidation(data)');
const validationEnd = source.indexOf('function renderValidationCharts');
eval(source.slice(validationStart, validationEnd));
const chatStart = source.indexOf('function addChatMessage');
const chatEnd = source.indexOf('function retryAnalysis');
eval(source.slice(chatStart, chatEnd));
const hostile = {json.dumps(payload)};
renderAnalysis({{
  narrative: '# Review\\n\\n' + hostile,
  model_used: hostile, provider: hostile, tokens_used: 1, cost_usd: 0,
  generated_at: '2026-08-17T00:00:00Z'
}});
addChatMessage('assistant', hostile);
showAnalysisError(hostile);
renderValidation({{
  schema_version: 'stratscorer.validation.v2', method_version: hostile,
  status: 'unavailable', warnings: [hostile], time_slicing: {{}},
  monte_carlo: {{}}, rolling_underwater: {{}}
}});
if (interpretedHtml !== 0) throw new Error('hostile content reached an HTML sink');
if (!get('aiNarrativeContent').textContent.includes('<script>')) throw new Error('payload was not preserved as text');
if (!get('chatHistory').textContent.includes('<script>')) throw new Error('chat payload missing');
if (!get('errorMessage').textContent.includes('<script>')) throw new Error('error payload missing');
if (!get('validationSection').textContent.includes('<script>')) throw new Error('validation payload missing');
"""
    result = subprocess.run(
        ["node", "-e", script], cwd=ROOT, text=True, capture_output=True, check=False
    )
    assert result.returncode == 0, result.stderr


def test_ai_renderer_has_no_model_content_html_templates():
    source = (ROOT / "static/report.js").read_text(encoding="utf-8")
    section = source[source.index("function renderAnalysis"):source.index("async function sendChatMessage")]
    assert ".innerHTML" not in section
    assert "replaceChildren" in section
    assert "textContent" in section or "appendTextElement" in section
    assert "appendInlineMarkdown" in section
    assert "document.createElement('strong')" in section
    assert "document.createElement('table')" in section


def test_report_exposes_narrative_transaction_and_safe_clipboard_controls():
    template = (ROOT / "templates" / "report.html").read_text(encoding="utf-8")
    source = (ROOT / "static" / "report.js").read_text(encoding="utf-8")
    assert 'id="aiTransactionPanel"' in template
    assert 'id="strategyRulesCard"' not in template
    assert 'id="aiNarrativeContent"' in template
    assert 'id="narrativeVerificationCard"' in template
    assert 'id="redoAIControls"' in template
    assert 'id="redoAIAcknowledgement"' in template
    assert 'id="initialAIModel"' in template
    assert 'id="initialAIAcknowledgement"' in template
    assert 'id="blogPostSection"' not in template
    assert template.index('id="aiTransactionPanel"') > template.index('id="aiNarrativeContent"')
    assert 'Actual Strategy Rules' not in template
    assert "request-preview" in source
    assert "strategy-rules" not in source
    assert "analysis.narrative" in source
    assert "renderNarrativeVerification(analysis.narrative_verification)" in source
    assert "force_refresh: true" in source
    assert "runInitialAIAnalysisWithModel" in source
    assert "The stored analysis was not replaced" in source
    assert "copyAIReview(event)" in template
    copy_section = source[source.index("async function copyAIReview"):source.index("async function sendChatMessage")]
    assert "navigator.clipboard" in copy_section
    assert "currentAIAnalysis.narrative" in copy_section
    assert "document.execCommand('copy')" in copy_section
    assert ".innerHTML" not in copy_section
    chat_section = source[source.index("function addChatMessage"):source.index("function showAnalysisError")]
    assert "renderNarrativeMarkdown(messageContent, content)" in chat_section
    assert "safeRole === 'assistant'" in chat_section
    assert "messageContent.textContent = content" in chat_section
    assert "copyChatResponse(copyButton, content)" in chat_section
    assert "safeRole === 'assistant' && !isTyping && allowCopy" in chat_section


def test_stored_analysis_requires_explicit_free_database_load():
    source = (ROOT / "static" / "report.js").read_text(encoding="utf-8")
    template = (ROOT / "templates" / "report.html").read_text(encoding="utf-8")
    assert "/stored/status" in source
    assert "/stored?include_stale=true" in source
    assert "await detectStoredAIAnalysis()" in source
    assert "await loadStoredAIAnalysis()" not in source
    assert "Load Stored AI Analysis — Free" in template
    assert "fetchStoredAIAnalysis()" in template
    assert "without contacting an AI provider" in source
    assert template.index('id="storedAIAnalysisPanel"') < template.index('class="analysis-features"')
    assert template.index('id="storedAIAnalysisPanel"') < template.index('id="runAIAnalysisButton"')


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_presented_ai_review_hides_intro_and_keeps_content_with_redo_button():
    source = (ROOT / "static" / "report.js").read_text(encoding="utf-8")
    start = source.index("function presentAIAnalysis")
    end = source.index("function appendTextElement", start)
    helper = source[start:end]
    script = f"""
const elements = new Map();
const get = id => {{
  if (!elements.has(id)) elements.set(id, {{style: {{display: 'initial'}}}});
  return elements.get(id);
}};
global.document = {{getElementById: get}};
let analysisCompleted = false;
let currentAIAnalysis = null;
let rendered = null;
let redoControlsCollapsed = false;
function renderAnalysis(value) {{ rendered = value; }}
function hideRedoAIControls() {{ redoControlsCollapsed = true; }}
eval({json.dumps(helper)});
const analysis = {{narrative: 'stored or generated review'}};
presentAIAnalysis(analysis);
if (get('aiInitial').style.display !== 'none') throw new Error('intro remained visible');
if (get('aiContent').style.display !== 'block') throw new Error('analysis content was hidden');
if (get('aiLoading').style.display !== 'none') throw new Error('loading remained visible');
if (get('aiError').style.display !== 'none') throw new Error('error remained visible');
if (!analysisCompleted || currentAIAnalysis !== analysis || rendered !== analysis) throw new Error('analysis state was not committed');
if (!redoControlsCollapsed) throw new Error('expanded redo form was not reset');
"""
    result = subprocess.run(
        ["node", "-e", script], cwd=ROOT, text=True, capture_output=True, check=False
    )
    assert result.returncode == 0, result.stderr


def test_all_successful_ai_presentation_paths_use_shared_state_transition():
    source = (ROOT / "static" / "report.js").read_text(encoding="utf-8")
    stored = source[source.index("async function fetchStoredAIAnalysis"):source.index("document.addEventListener('DOMContentLoaded'", source.index("async function fetchStoredAIAnalysis"))]
    run = source[source.index("async function runAIAnalysis"):source.index("async function showRedoAIControls")]
    assert "presentAIAnalysis(analysis)" in stored
    assert "presentAIAnalysis(analysis)" in run
    assert "document.getElementById('aiInitial').style.display = 'none'" in run


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_shared_dom_helpers_reject_unsafe_result_urls_and_preserve_text():
    payload = "<img src=x onerror=alert(1)>javascript:alert(2)\"'"
    script = f"""
const fs = require('fs');
let htmlWrites = 0;
class Element {{
  constructor(tag) {{ this.tagName = tag; this.children = []; this.style = {{}}; this._text = ''; }}
  set textContent(value) {{ this._text = String(value ?? ''); }}
  get textContent() {{ return this._text + this.children.map(c => c.textContent).join(''); }}
  set innerHTML(value) {{ htmlWrites++; throw new Error('innerHTML used'); }}
  appendChild(child) {{ this.children.push(child); return child; }}
  replaceChildren(...children) {{ this.children = children; this._text = ''; }}
}}
global.window = global;
global.document = {{ createElement: tag => new Element(tag) }};
eval(fs.readFileSync({json.dumps(str(ROOT / 'static/safe-dom.js'))}, 'utf8'));
const hostile = {json.dumps(payload)};
const row = new Element('tr');
StratScorerDOM.cell(row, hostile);
if (!row.textContent.includes('<img')) throw new Error('text was not preserved');
const rejected = StratScorerDOM.resultLink('javascript:alert(1)');
if (rejected.tagName !== 'span' || rejected.textContent !== 'Unavailable') throw new Error('unsafe ID was accepted');
const accepted = StratScorerDOM.resultLink(42);
if (accepted.href !== '/report/42') throw new Error('safe result URL was not built');
if (htmlWrites !== 0) throw new Error('HTML sink used');
"""
    result = subprocess.run(
        ["node", "-e", script], cwd=ROOT, text=True, capture_output=True, check=False
    )
    assert result.returncode == 0, result.stderr


def test_cited_result_strategy_and_job_renderers_use_dom_nodes():
    index = (ROOT / "static/results-browser.js").read_text(encoding="utf-8")
    league = (ROOT / "templates/league.html").read_text(encoding="utf-8")
    jobs = (ROOT / "static/backtest-activity.js").read_text(encoding="utf-8")
    index_section = index[index.index("async function load"):index.index("async function safeLoad")]
    league_section = league[league.index("function displayLeague"):league.index("function formatDate")]
    jobs_section = jobs[jobs.index("function renderJobs"):jobs.index("async function loadQueueStatus")]
    assert ".innerHTML" not in index_section
    assert ".innerHTML" not in league_section
    assert ".innerHTML" not in jobs_section
    assert "StratScorerDOM.cell" in index_section
    assert "StratScorerDOM.cell" in league_section
    assert "addEventListener" in jobs_section
