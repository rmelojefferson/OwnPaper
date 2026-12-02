import nh3

_CONTEUDO = nh3.Cleaner(
    tags={
        "a", "b", "blockquote", "br", "caption", "code", "dd", "del", "div",
        "dl", "dt", "em", "figcaption", "figure", "h2", "h3", "h4", "h5", "hr",
        "i", "li", "mark", "ol", "p", "pre", "s", "span", "strong", "sub", "sup",
        "table", "tbody", "td", "th", "thead", "tr", "u", "ul",
    },
    attributes={
        "*": {"id", "lang"},
        "a": {"href", "title"},
        "td": {"colspan", "rowspan"},
        "th": {"colspan", "rowspan", "scope"},
    },
    url_schemes={"https", "http", "mailto"},
)


def sanitizar_html(html):
    return _CONTEUDO.clean(html)
