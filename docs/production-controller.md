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

## Authenticated production API

The local API binds only to a loopback address. It authenticates each request with a
role-specific bearer token and derives the actor from that token; callers cannot
claim another role in the JSON body. Tokens are generated locally, only their
SHA-256 digests are stored, and the private token file must be outside this repo
with owner-only permissions (600 on POSIX). The API has no platform-send endpoint,
no CORS allowance, no external model calls and no public-network listener.

Generate role tokens once; securely store the displayed secrets. They cannot be
recovered from the private digest file:
```sh
python scripts/desk_api.py init-auth --tokens /private/path/ssg-reaper-role-tokens.json
python scripts/desk_api.py serve --db /private/path/desk.sqlite --tokens /private/path/ssg-reaper-role-tokens.json --bind 127.0.0.1 --port 8765
```

Send `Authorization: Bearer <role-token>` and JSON requests to
`http://127.0.0.1:8765`. `GET /health` reports local process health only.
Authenticated endpoints: `POST /v1/jobs` (CEO only),
`GET /v1/jobs`, `GET /v1/jobs/{id}`,
`GET /v1/jobs/{id}/events`, and
`POST /v1/jobs/{id}/actions/{action}`. Action tokens are restricted to the
matching Scout, Writer, Clip, Proof, CEO, Owner or Ship role. Listing and audit
visibility are separately restricted. Request bodies are capped at 1 MiB.
Do not expose this API through a reverse proxy or bind it to a LAN address.

Example job intake:
```sh
curl -H "Authorization: Bearer $CEO_TOKEN" -H "Content-Type: application/json" \
  -d '{"title":"Story","pillar":"news","platform":"youtube","done_when":"Proof PASS and Owner-approved offline handoff"}' \
  http://127.0.0.1:8765/v1/jobs
```

This API is the local authenticated control surface, not a full agent runtime.
It does not connect Grok Bot/Hermes, create agents, fetch sources, or publish.
The underlying CLI remains a trusted local-machine interface; do not expose it
to untrusted users. Store the database, token file, media and logs outside the
public repository.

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
its timestamp. The CLI is single-machine local infrastructure; role names are not authentication. For multi-agent local integrations, use the authenticated loopback API below. A publication receipt is an adapter assertion, not independently confirmed by the controller.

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
For music projects the worker is an assembly backend; the onset-and-cut planner below supplies explicitly reviewed cut timing. It does not create visual scenes.

## Scout local footage

The recovered scene-detection concept now has a dependency-free local worker.
It scans a playable authorized video, records a SHA-256 receipt, finds visual
scene boundaries, and suggests overlapping review windows (up to 100).
Static scenes still get reviewable windows. The ranking is cut density, not
speech significance, retention prediction, or fact verification.

```sh
python scripts/clip_scout.py analyze source.mp4 scout.json --rights "owner-owned recording" --provenance "original recording" --minimum 15 --maximum 40
python scripts/clip_scout.py manifest scout.json selected.json --pick candidate-001
python scripts/media_worker.py selected.json reviewed-preview.mp4 --vertical
```

Inspect the source before selecting; selection does not authorize publication.
The manifest verifies the source hash against the scan and the renderer checks it
again. Output reports/manifests are exclusive-create, not overwrites.
No model, source download, transcript, or semantic highlight scoring is implied.

## Integration remaining

- Connect Grok Bot/Hermes to the authenticated loopback API and provision durable shared storage with authenticated service identities.
- Attach actual source retrieval, robust beat/downbeat estimation, and full character animation. Local transcript import, offline Whisper transcription, keyword and local semantic highlight ranking, caption burn-in, onset planning and motion graphics are implemented below.
- Platform adapters must run the existing X post gate at actual send time,
  honor configured authorization and limits, check platform/log before retry,
  and verify real publication responses. No network send is implemented here.
- Attach Comms and Coach to verified platform receipts and measured analytics.
- Run end-to-end tests on the owner's workstation, including real authorized media.

The controller and renderer are a tested foundation, not a fully deployed desk.

## Offline speech transcription

Install the optional `faster-whisper` package in the local Python environment and
place a compatible model directory on disk (for example, a CTranslate2
faster-whisper model). The transcribe command uses CPU int8 and
`local_files_only=True`; it refuses model names or missing directories, so it
does not download model files or send audio to a service.

```sh
pip install faster-whisper
python scripts/production_tools.py transcribe source.mp4 ./models/whisper-small transcript.json --language en
```

The output contains timed cue segments and a SHA-256 receipt for the exact source.
Run the `rank` command for literal keyword matches, or `semantic-rank` with a local embedding model for meaning-based candidate ranking. ASR output
is machine-generated and must be checked against playback, especially names,
numbers, quotations and speaker attribution. This is a local inference adapter; the semantic ranker below uses a separate local sentence-embedding model.

## Transcript, caption, music and motion worker

```sh
python scripts/production_tools.py transcribe source.mp4 ./models/whisper-small transcript.json --language en\npython scripts/production_tools.py transcript source.mp4 timed-cues.json transcript.json
python scripts/production_tools.py rank transcript.json "patch recoil" candidates.json --minimum 15 --maximum 40
python scripts/production_tools.py semantic-rank transcript.json "the moment the engine fails" ./models/all-MiniLM-L6-v2 semantic-candidates.json --minimum 15 --maximum 40 --top 8
python scripts/production_tools.py semantic-manifest transcript.json semantic-candidates.json selected-semantic.json --pick candidate-001 --rights "licensed source" --provenance "creator-provided clip"
python scripts/production_tools.py captions source.mp4 transcript.json captioned.mp4
python scripts/production_tools.py music-scan song.wav onsets.json --rights "owner-owned" --provenance "original music"
python scripts/production_tools.py music-plan onsets.json visuals.json selected-music.json --ends 1.0 2.0
python scripts/media_worker.py selected-music.json music-preview.mp4
python scripts/production_tools.py motion "MISSION BRIEFING" title-card.mp4 --seconds 3 --vertical
```

`timed-cues.json` is a list of objects containing numeric start/end seconds and
text. Import a transcript timed to that exact source file and verify its words
against playback. The `rank` command returns literal keyword matches. The `semantic-rank` command embeds the query and transcript windows with a local sentence-transformer model, sorts by cosine similarity, and suppresses substantially overlapping duplicate windows. Candidate reports assign stable IDs; `semantic-manifest` accepts only explicit `--pick` IDs, requires rights and provenance assertions, verifies the exact source receipt again, and writes a render manifest with the original SHA-256. Pass that manifest to `media_worker.py`; the renderer rechecks the hash before encoding. Selection is not editorial approval. Install `sentence-transformers` and provide a compatible model directory already on disk; `local_files_only=True` prevents downloads. The score is a relevance signal, not a factual judgment, quality guarantee or retention prediction. Verify every selected interval against the source, and do not treat embedding similarity as proof that a statement is true. Imported captions have
source hashes, and the preview uses actual burned-in captions (FFmpeg libass
and system font support required). No source is overwritten. Review caption
legibility, timing and context. For edited timelines, import cues timed to the
final edit rather than reuse source timestamps.

The music scanner decodes mono PCM and flags energy onsets. It also estimates
a beat period and phase from onset intervals, with an explicit confidence score
and beat timestamps. This is a timing aid, not a music-understanding model:
syncopation, half/double-time ambiguity, sparse arrangements and genre changes
can mislead it. Meter and downbeats are deliberately not inferred. Listen and
choose actual endpoints from the report. `visuals.json` is an array of authorized source-range objects,
one per chosen endpoint; the planner trims each clip without speeding it up or
stretching it. Endpoint tolerance is 60 ms, and actual frame/audio encoding may
round timing. The worker checks source hashes again before rendering. It replaces
original clip audio with the supplied soundtrack: use only for music-video
production, not for documentary tape that requires original audio.

Motion is an original animated charcoal/red editorial graphic, not generated
documentary footage or a 3D character-scene engine.

## Job runner

```sh
python scripts/desk_runner.py --db private.sqlite render JOB_ID selected.json preview.mp4 --vertical
python scripts/desk_runner.py --db private.sqlite export JOB_ID offline-handoff.json
```

Render is allowed only after Scout and Writer handoffs. Successful renders
enter independent Proof review with hashed media receipts and a revision check.
The export requires Proof PASS, Owner approval and Ship's package transition.
It verifies content and media hashes again. The output is an offline handoff
JSON, not permission to send and not evidence of an upload. No network publishing
is implemented by this runner.
