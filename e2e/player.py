"""The player page of the demo video, with its subtitles switched on."""

import base64
import html


def player_page(video_name: str, vtt: str) -> str:
    """Return the HTML page that plays one video with its Dutch subtitles on.

    The track is part of the page, because a browser refuses a separate track file of a `file://` page.

    Args:
        video_name: File name of the video next to the page.
        vtt: Content of the WebVTT track.

    Returns:
        The page.
    """
    name = html.escape(video_name, quote=True)
    track = base64.b64encode(vtt.encode("utf-8")).decode("ascii")
    return (
        f'<!doctype html>\n<html lang="nl"><head><meta charset="utf-8"><title>{name}</title><style>\n'
        "body { margin: 0; background: #000; }\n"
        "video { display: block; width: 100%; max-height: 100vh; }\n"
        "</style></head>\n"
        f'<body><video controls src="{name}">\n'
        f'<track kind="subtitles" srclang="nl" label="Nederlands" default src="data:text/vtt;base64,{track}">\n'
        "</video></body></html>\n"
    )
