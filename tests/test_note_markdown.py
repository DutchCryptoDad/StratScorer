"""Tests for the extended, sanitized personal-note Markdown contract."""

from note_markdown import render_note_markdown


def test_extended_markdown_features_render_to_readable_html():
    source = """# Research plan

[External](https://example.com "Example") [Local](/report/1) [Email](mailto:a@example.com)

- [ ] Validate holdout
- [x] Inspect drawdown

| Metric | Value |
| --- | ---: |
| Profit | 12% |

---

```python
print("verified")
```

~~Rejected~~ **Accepted**

Evidence[^1]

[^1]: Stored with the result.
"""

    rendered = render_note_markdown(source)

    assert '<h1 id="research-plan">Research plan</h1>' in rendered
    assert 'href="https://example.com"' in rendered
    assert 'title="Example"' in rendered
    assert 'href="/report/1"' in rendered
    assert 'href="mailto:a@example.com"' in rendered
    assert rendered.count('type="checkbox"') == 2
    assert 'checked=""' in rendered
    assert '<table>' in rendered
    assert '<th>Metric</th>' in rendered
    assert '<hr>' in rendered
    # Pygments, installed with the test tools, wraps tokens in plain spans.
    plain = rendered.replace("<span>", "").replace("</span>", "")
    assert '<pre><code>print("verified")' in plain
    assert "</code></pre>" in plain
    assert '<s>Rejected</s>' in rendered
    assert '<strong>Accepted</strong>' in rendered
    assert 'class="footnotes"' in rendered
    assert 'href="#fn-1"' in rendered


def test_markdown_renderer_blocks_active_content_and_unsafe_urls():
    source = """<script>window.noteXss = true</script>

<img src=x onerror="window.noteXss=true">

[Bad link](javascript:window.noteXss=true)

![Bad image](data:image/svg+xml,<svg onload=alert(1)>)
"""

    rendered = render_note_markdown(source)

    assert "<script>" not in rendered
    assert "<img src=x" not in rendered
    assert "javascript:" not in rendered
    assert "data:image" not in rendered
    assert "&lt;script&gt;" in rendered
    assert '<a href="#"' in rendered
    assert '<img alt="Bad image">' in rendered
