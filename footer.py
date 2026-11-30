from urllib.parse import quote


def footer(url: str) -> str:
    """The rating links at the end of an article. The scheme needs ://, or News Downloader changes the link."""
    u = quote(url, safe="")
    return (f'<p class="rate" style="margin:1.5em 0; text-indent:0; font-size:1.1em">Rate this article:<br/>'
            f'<a href="paper://like?u={u}">[ Like ]</a>&#160;&#160;&#160;&#160;'
            f'<a href="paper://dislike?u={u}">[ Dislike ]</a></p>')
