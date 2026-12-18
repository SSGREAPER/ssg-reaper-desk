# Local production controller and media worker

The current brand is **SSG REAPER** (spoken REAPER, asset prefix SSGREAPER).
Primary platforms: YouTube, TikTok, X, Instagram.
Pillars: men's mental health, veteran mental health, news, gaming, streamers, drama.

## Run locally

Python 3.10+ and FFmpeg/ffprobe on PATH. On Windows, install IANA time-zone data
if Python's zoneinfo cannot find it (the existing post gate needs it).
Keep database, manifests, assets and platform credentials outside this public repo.

```sh
python -m unittest discover -s tests -v
python scripts/job_controller.py --db /path/to/private/desk.sqlite create --title "Story" --pillar news --platform youtube --done-when "Approved video and verified publication"
python scripts/job_controller.py --db /path/to/private/desk.sqlite list
python scripts/job_controller.py --db /path/to/private/desk.sqlite act JOB_ID Scout research --json /path/to/private/research.json
```

## Job transitions

| Action | Actor | Data |
|---|---|---|
| research | Scout | facts array with id, claim, label, source (HTTPS), source_sentence, event_date, upload_date, locator, context, limitations |
| draft | Writer | draft.text and draft.claims array of claim and fact_ids |
| render | Clip | paths array pointing to existing media |
| proof | Proof | verdict, reason; PASS requires checks facts/context/brand/rights/technical all PASS |
| reopen | CEO | reason, only after two failures |
| authorize | Owner | empty object, after proof |
| package | Ship | empty object; state becomes handoff |
| record_publication | Ship | url, external_id, verified_by_adapter true, verification_reference |

Unknown dates may be explicitly marked "unknown". Receipts must not be fabricated.
Hashes prevent silently changing the package or its media after review. A second
failed review escalates to the CEO. Every successful transition is stored with
its timestamp. The CLI is single-machine local infrastructure; role names are
not authentication. Protect filesystem access and authenticate external agent
calls in the integration layer. A publication receipt is an adapter assertion,
not independently confirmed by the controller.

## Render actual clips

Create a private manifest with authorized segments:
```json
{"segments":[{"source":"C:/Media/own_source.mp4","start":2.0,"end":12.0,"rights":"owner-owned recording","provenance":"original recording"}]}
```

```sh
python scripts/media_worker.py manifest.json rendered.mp4
python scripts/media_worker.py manifest.json vertical.mp4 --vertical
```

Segments are cut in manifest order, normalized to one resolution and frame rate,
then concatenated with audio. Original aspect ratio is preserved by letterboxing.
Use optional manifest music object with source, rights and provenance to replace
audio with a supplied original or otherwise authorized soundtrack. Explicit
timestamps must be within the source duration. Output is decoded in full and a
SHA-256 receipt printed. The render is not proof of editorial quality or rights.
For music projects the worker is an assembly backend, not beat detection, scene
generation or automatic synchronization.

## Integration remaining

- Connect Grok Bot/Hermes to authenticated job actions and durable shared storage.
- Attach actual local source retrieval, transcription, highlight selection,
  captioning, music beat analysis and animation generation.
- Platform adapters must run the existing X post gate at actual send time,
  honor configured authorization and limits, check platform/log before retry,
  and verify real publication responses. No network send is implemented here.
- Attach Comms and Coach to platform receipts and measured analytics.
- Run end-to-end tests on the owner's workstation, including real authorized media.

The controller and renderer are a tested foundation, not a fully deployed desk.
