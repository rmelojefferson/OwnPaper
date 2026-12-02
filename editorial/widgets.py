from django.forms import Textarea

from .html import sanitizar_html


class EditorTexto(Textarea):
    template_name = "editorial/editor_widget.html"

    def __init__(self, label, *, rows):
        self.label = label
        super().__init__(attrs={"rows": rows})

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["editor_label"] = self.label
        return context

    def format_value(self, value):
        return sanitizar_html(str(value)) if value else ""
