"""Safe, full-featured Markdown rendering for personal backtest notes."""

import markdown2
import nh3


NOTE_MARKDOWN_EXTRAS = (
    "break-on-newline",
    "code-friendly",
    "cuddled-lists",
    "fenced-code-blocks",
    "footnotes",
    "header-ids",
    "strike",
    "tables",
    "task_list",
)

NOTE_ALLOWED_TAGS = nh3.ALLOWED_TAGS | {"input"}
NOTE_ALLOWED_ATTRIBUTES = {
    tag: set(attributes) for tag, attributes in nh3.ALLOWED_ATTRIBUTES.items()
}
NOTE_ALLOWED_ATTRIBUTES.update({
    "a": NOTE_ALLOWED_ATTRIBUTES.get("a", set()) | {"id", "title"},
    "h1": {"id"},
    "h2": {"id"},
    "h3": {"id"},
    "h4": {"id"},
    "h5": {"id"},
    "h6": {"id"},
    "input": {"checked", "disabled"},
    "li": {"id"},
    "sup": {"id"},
})
NOTE_ALLOWED_CLASSES = {
    "a": {"footnoteBackLink"},
    "div": {"footnotes"},
    "input": {"task-list-item-checkbox"},
    "sup": {"footnote-ref"},
}


def render_note_markdown(markdown_source):
    """Render note Markdown to sanitized HTML suitable for an HTML fragment."""
    source = markdown_source if isinstance(markdown_source, str) else ""
    if not source:
        return ""
    rendered = markdown2.markdown(
        source,
        extras=NOTE_MARKDOWN_EXTRAS,
        safe_mode="escape",
    )
    return nh3.clean(
        str(rendered),
        tags=NOTE_ALLOWED_TAGS,
        clean_content_tags={"script", "style"},
        attributes=NOTE_ALLOWED_ATTRIBUTES,
        allowed_classes=NOTE_ALLOWED_CLASSES,
        tag_attribute_values={"input": {"type": {"checkbox"}}},
        url_schemes={"http", "https", "mailto"},
        link_rel="noopener noreferrer",
    )
