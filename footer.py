from urllib.parse import quote


def footer(url: str) -> str:
    """The rating links at the end of an article. The scheme needs ://, or News Downloader changes the link.
    Bad and Good use the verbs that the first plugin knows, so an e-reader without the new plugin can send them."""
    u = quote(url, safe="")
    links = "&#160;&#160;&#160; ".join(f'<a href="paper://{verb}?u={u}">[&#160;&#160;{name}&#160;&#160;]</a>'
                           for verb, name in (("dislike", "Bad"), ("like", "Good"), ("great", "Great")))
    return (f'<p class="rate" style="margin:1.5em 0; text-indent:0; text-align:left; font-size:1.3em; line-height:2">'
            f'Rate this article:<br/>{links}</p>')
