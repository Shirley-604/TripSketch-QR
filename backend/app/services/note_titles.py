"""Compact citation labels without changing the evidence used for summaries."""
import re


def format_note_title(title="", snippet="", max_len=32):
    def clean(value):
        value = re.sub(r"#[^#\n]*?\[话题\]#?", " ", str(value or ""))
        return re.sub(r"#[^\s#]+#?", " ", value).strip()

    label = clean(title) or re.split(r"[。！？!?\n]", clean(snippet), 1)[0]
    label = " ".join(label.split()) or "小红书旅行笔记"
    return label if len(label) <= max_len else label[:max_len-1].rstrip() + "…"
