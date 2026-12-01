# Russian multiplayer recordings

This collection indexes five real recordings and 31 non-overlapping one-minute windows. The interview-like joint exploration and the kart race share one uploader and community. The separately hosted Xonotic tournament is team competition with commentary. All records retain their original publication dates, stated languages, rights and source offsets in [sources.json](sources.json).

| Recording | Publisher | Original excerpt | Windows |
| --- | --- | --- | ---: |
| [LSR underground exploration](https://peertube.luanti.ru/videos/watch/4d5db210-6e8a-4c0a-beec-da120c5be779?start=90s) | Reload | 01:30–08:30 | 7 |
| [Spirit of Freedom ship](https://peertube.luanti.ru/videos/watch/d3e09f6b-28e8-492f-86f8-110b56b3f46f?start=90s) | Reload | 01:30–08:30 | 7 |
| [LSR kart race](https://peertube.luanti.ru/videos/watch/1541a5f2-bac2-4e93-a9dd-aeae64f618bf?start=90s) | Reload | 01:30–08:30 | 7 |
| [LSR Titanic tour](https://peertube.luanti.ru/videos/watch/3c447e14-0f26-4848-9f31-0e559f403091?start=90s) | Reload | 01:30–08:30 | 7 |
| [Fediverse Xonotic 2×2](https://xxivproduction.video/videos/watch/123dd720-c997-4eb9-9b3e-237b3bd9ba3f?start=1800s) | drq | 30:00–33:00 | 3 |

The offsets were chosen before viewing predictions. Each LSR excerpt begins 90 seconds into the recording, and the tournament excerpt begins at the half-hour mark. In [intervals.jsonl](intervals.jsonl), source times refer to the full original and excerpt times start at zero. The initial sampling manifest has a null editorial label for every window. Group the four LSR recordings together when testing transfer to another creator.

On the originating PeerTube servers, all five records explicitly enabled downloads. Reload dedicated the four LSR recordings to the public domain. The Xonotic broadcaster selected Attribution. Map builders named by the authors are credited in the manifest. The LSR world includes user-built locations and additional mods. The public dataset links to the recordings on the publishers' servers. Their recording-level licenses cover rights the publishers control. [LSR community history](https://wiki.luanti.ru/) · [Luanti asset notices](https://github.com/luanti-org/luanti/blob/master/LICENSE.txt) · [PeerTube publishing options](https://docs.joinpeertube.org/use/create-upload-video)

To reconstruct a local excerpt from the official PeerTube rendition, run the command below with Python 3, curl, FFmpeg and ffprobe. The fetcher checks the current download setting and recording license, retrieves the required HLS byte ranges, transcodes at 640 pixels wide and 12 fps, and verifies the duration. Deleting a recording or changing its license at the source can affect future retrieval.

```sh
python3 field/ru/fetch_excerpt.py ru-lsr-ship /tmp/ru-lsr-ship.mp4
```

Each local excerpt was verified to have an H.264 video stream, an AAC audio stream, and the requested duration to within 100 ms. The SHA-256 values identify the files used for this collection. A fresh transcode can produce different bytes even for the same source interval.
