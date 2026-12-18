"""Local transcript, caption, music-onset and editorial-motion utilities.

No network sends, automatic factual judgments, or claim of AI highlight quality.
"""
from __future__ import annotations
import argparse
from array import array
import json
import math
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory

from job_controller import media_receipt, nonempty
from media_worker import duration, probe, run, validate_range


def validate_cues(cues, total):
    if not isinstance(cues, list) or not cues or not math.isfinite(total) or total <= 0:
        raise ValueError("provide timed nonempty transcript cues and positive duration")
    previous = 0
    result = []
    for cue in cues:
        if not isinstance(cue, dict) or not nonempty(cue.get("text")):
            raise ValueError("cue needs text")
        text = cue["text"].strip()
        try:
            start, end = float(cue["start"]), float(cue["end"])
        except (TypeError, KeyError, ValueError):
            raise ValueError("cue needs numeric timestamps") from None
        if not (math.isfinite(start) and math.isfinite(end) and previous <= start < end <= total + .001):
            raise ValueError("cues must be ordered, non-overlapping and within media")
        if round(start*1000) >= round(end*1000) or "\x00" in text:
            raise ValueError("invalid cue duration or text")
        result.append({"start": start, "end": min(total,end), "text": text})
        previous = end
    return result


def rank_transcript(cues, query, total, minimum=15, maximum=40, top=8):
    cues = validate_cues(cues, total)
    if not (math.isfinite(minimum) and math.isfinite(maximum) and 0 < minimum <= maximum and 1 <= top <= 100):
        raise ValueError("invalid candidate limits")
    terms = set(re.findall(r"\w+", query.casefold()))
    if not terms:
        raise ValueError("query must contain searchable terms")
    rows = []
    for i, cue in enumerate(cues):
        end = cue["end"]
        texts = [cue["text"]]
        for j in range(i, len(cues)):
            if j != i:
                end = cues[j]["end"]
                texts.append(cues[j]["text"])
            length = end-cue["start"]
            if length > maximum:
                break
            if length < minimum:
                continue
            text = " ".join(texts)
            hits = sorted(terms & set(re.findall(r"\w+", text.casefold())))
            if hits:
                rows.append({"start":cue["start"],"end":end,"text":text,"matched_terms":hits,"review_required":True})
                # Stop at the shortest complete matching window; keep extending
                # nonmatching windows so late keywords are not discarded.
                break
    rows.sort(key=lambda x:(-len(x["matched_terms"]),x["end"]-x["start"],x["start"]))
    return rows[:top]


def rank_semantic(cues, query, total, model_path, minimum=15, maximum=40, top=8):
    """Rank transcript windows with a user-supplied local sentence-transformer model."""
    cues=validate_cues(cues,total)
    model_dir=Path(model_path).expanduser().resolve()
    if not model_dir.is_dir():
        raise ValueError("model_path must be an existing local sentence-transformer directory; downloads are disabled")
    if not nonempty(query) or len(query.strip())>2000:
        raise ValueError("query must be nonempty and at most 2000 characters")
    if not (math.isfinite(minimum) and math.isfinite(maximum) and 0<minimum<=maximum and 1<=top<=100):
        raise ValueError("invalid candidate limits")
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError:
        raise ValueError("install the optional local semantic dependency with: pip install sentence-transformers") from None
    windows=[]
    for i,cue in enumerate(cues):
        parts=[]
        for j in range(i,len(cues)):
            end=cues[j]["end"]
            if end-cue["start"]>maximum:
                break
            parts.append(cues[j]["text"])
            span=end-cue["start"]
            if minimum<=span<=maximum:
                windows.append({"start":cue["start"],"end":end,"text":" ".join(parts)})
                if len(windows)>5000:
                    raise ValueError("too many candidate windows; narrow the transcript or duration limits")
    if not windows:
        return []
    model=SentenceTransformer(str(model_dir),device="cpu",local_files_only=True)
    vectors=model.encode([query.strip()]+[w["text"] for w in windows],
                         convert_to_numpy=True,normalize_embeddings=True,show_progress_bar=False)
    try:
        vectors=[[float(value) for value in row] for row in vectors]
    except (TypeError,ValueError):
        raise ValueError("semantic model returned invalid embeddings") from None
    if len(vectors)!=len(windows)+1 or not vectors or not vectors[0]:
        raise ValueError("semantic model returned invalid embedding dimensions")
    dimension=len(vectors[0])
    if any(len(row)!=dimension or not all(math.isfinite(v) for v in row) for row in vectors):
        raise ValueError("semantic model returned invalid embeddings")
    query_vector=vectors[0]
    query_norm=math.sqrt(sum(v*v for v in query_vector))
    if query_norm==0:
        raise ValueError("semantic model returned an empty query embedding")
    scores=[]
    for vector in vectors[1:]:
        norm=math.sqrt(sum(v*v for v in vector))
        if norm==0:
            raise ValueError("semantic model returned an empty candidate embedding")
        scores.append(max(-1.0,min(1.0,sum(a*b for a,b in zip(query_vector,vector))/(query_norm*norm))))
    ranked=[]
    for window,score in zip(windows,scores):
        ranked.append({**window,"semantic_score":round(float(score),6),"review_required":True,
                       "ranking_method":"local_sentence_embedding"})
    ranked.sort(key=lambda x:(-x["semantic_score"],x["start"]))
    selected=[]
    for item in ranked:
        # Suppress near-duplicate overlapping windows; keep distinct moments.
        duplicate=False
        for prior in selected:
            overlap=max(0,min(item["end"],prior["end"])-max(item["start"],prior["start"]))
            shorter=min(item["end"]-item["start"],prior["end"]-prior["start"])
            if shorter>0 and overlap/shorter>=.5:
                duplicate=True
                break
        if not duplicate:
            selected.append(item)
            if len(selected)>=top:
                break
    return selected



def build_semantic_manifest(transcript_report, candidates_report, picks, rights, provenance):
    """Turn explicit semantic candidate selections into a hash-bound render manifest."""
    if not isinstance(picks, list) or not picks or len(set(picks)) != len(picks):
        raise ValueError("provide unique explicit candidate IDs")
    if not nonempty(rights) or not nonempty(provenance):
        raise ValueError("rights and provenance assertions required")
    source = transcript_report.get("source")
    if not isinstance(source, dict) or source != candidates_report.get("source"):
        raise ValueError("semantic candidates and transcript must reference the same source receipt")
    if candidates_report.get("ranking_method") != "local_sentence_embedding":
        raise ValueError("unsupported candidate ranking report")
    if media_receipt(source["path"]) != source:
        raise ValueError("source changed since transcript or semantic ranking")
    by_id = {row.get("id"): row for row in candidates_report.get("candidates", [])
             if isinstance(row, dict) and nonempty(row.get("id"))}
    segments = []
    for candidate_id in picks:
        if candidate_id not in by_id:
            raise ValueError(f"unknown semantic candidate: {candidate_id}")
        row = by_id[candidate_id]
        try:
            start, end = float(row["start"]), float(row["end"])
            score = float(row["semantic_score"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("candidate needs numeric range and semantic score") from None
        if not math.isfinite(score) or not -1 <= score <= 1 or row.get("review_required") is not True:
            raise ValueError("candidate score or review state is invalid")
        validate_range(source["path"], start, end)
        segments.append({"source": source["path"], "start": start, "end": end,
                         "rights": rights, "provenance": provenance,
                         "expected_sha256": source["sha256"], "candidate_id": candidate_id,
                         "semantic_score": score, "selection_query": candidates_report.get("query", "")})
    return {"source": source, "segments": segments,
            "ranking_method": "local_sentence_embedding", "editorial_review": "required",
            "limitations": "Semantic ranking is not editorial approval. Verify every selected interval, surrounding context, factual claims, rights and final render independently."}


def _stamp(t):
    ms = round(t*1000)
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def srt_text(cues):
    if not cues:
        raise ValueError("no captions")
    valid = validate_cues(cues,max(float(c["end"]) for c in cues))
    return "".join(f'{i}\n{_stamp(c["start"])} --> {_stamp(c["end"])}\n'+
                   " ".join(c["text"].splitlines())+"\n\n" for i,c in enumerate(valid,1))


def _output(path):
    target = Path(path).resolve()
    if target.suffix.lower() != ".mp4" or target.exists():
        raise ValueError("output must be a new MP4")
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def _decode_and_copy(temp, output):
    run(["ffmpeg","-nostdin","-v","error","-xerror","-i",str(temp),"-f","null","-"])
    meta=probe(temp)
    stream=next(s for s in meta["streams"] if s["codec_type"]=="video")
    with output.open("xb") as dst, temp.open("rb") as src:
        shutil.copyfileobj(src,dst)
    return {"asset":media_receipt(output),"width":stream["width"],"height":stream["height"],
            "duration":duration(output),"technical_decode":"PASS","editorial_review":"required"}


def transcript_report(source, cues):
    receipt=media_receipt(source)
    valid=validate_cues(cues,duration(receipt["path"]))
    if media_receipt(source)!=receipt:
        raise ValueError("source changed during transcript import")
    return {"source":receipt,"cues":valid,"transcript_status":"imported, human verification required"}



def transcribe_local(source, model_path, language=None):
    """Run offline Whisper transcription from an already-downloaded local model."""
    model_dir=Path(model_path).expanduser().resolve()
    if not model_dir.is_dir():
        raise ValueError("model_path must be an existing local faster-whisper model directory; downloads are disabled")
    if language is not None and (not re.fullmatch(r"[a-z]{2,3}",language) or not language.isascii()):
        raise ValueError("language must be a two- or three-letter language code")
    receipt=media_receipt(source)
    if not any(s["codec_type"]=="audio" for s in probe(source)["streams"]):
        raise ValueError("transcription source needs audio")
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise ValueError("install the optional local ASR dependency with: pip install faster-whisper") from None
    model=WhisperModel(str(model_dir),device="cpu",compute_type="int8",local_files_only=True)
    segments,info=model.transcribe(str(source),language=language,beam_size=5,word_timestamps=False,
                                  vad_filter=True)
    cues=[]
    for segment in segments:
        text_value=segment.text.strip()
        start,end=float(segment.start),float(segment.end)
        if not text_value:
            continue
        cues.append({"start":start,"end":end,"text":text_value})
    cues=validate_cues(cues,duration(source))
    if media_receipt(source)!=receipt:
        raise ValueError("source changed during transcription")
    return {"source":receipt,"cues":cues,"transcription_status":"machine-generated; human verification required",
            "engine":"faster-whisper","model":model_dir.name,"language":getattr(info,"language",language),
            "language_probability":getattr(info,"language_probability",None),
            "limitations":"Offline local ASR; verify names, numbers, quotations, speaker attribution and every caption against playback."}

def caption_preview(source, report, output):
    receipt=media_receipt(source)
    if receipt!=report.get("source"):
        raise ValueError("transcript source changed or does not match")
    cues=validate_cues(report["cues"],duration(source))
    target=_output(output)
    with TemporaryDirectory(dir=target.parent) as d:
        work=Path(d)
        (work/"captions.srt").write_text(srt_text(cues),encoding="utf-8")
        tmp=work/"captioned.mp4"
        subprocess.run(["ffmpeg","-nostdin","-v","error","-i",receipt["path"],"-map","0:v:0","-map","0:a?",
                        "-vf","subtitles=captions.srt:force_style='FontSize=22,Outline=2,Shadow=0,MarginV=24'",
                        "-c:v","libx264","-preset","fast","-pix_fmt","yuv420p","-c:a","aac","-movflags","+faststart",str(tmp)],
                       cwd=work,check=True,capture_output=True)
        if media_receipt(source)!=receipt:
            raise ValueError("source changed during caption render")
        return {**_decode_and_copy(tmp,target),"caption_count":len(cues),"transcript_status":"verification required"}


def music_onsets(source, rights, provenance):
    if not nonempty(rights) or not nonempty(provenance):
        raise ValueError("music rights and provenance required")
    receipt=media_receipt(source)
    total=duration(source)
    if total>3600:
        raise ValueError("limit onset scan to one hour per file")
    if not any(s["codec_type"]=="audio" for s in probe(source)["streams"]):
        raise ValueError("music needs audio")
    raw=subprocess.check_output(["ffmpeg","-nostdin","-v","error","-xerror","-i",receipt["path"],
                                 "-map","0:a:0","-ac","1","-ar","8000","-f","s16le","-"])
    pcm=array("h");pcm.frombytes(raw)
    if sys.byteorder!="little":pcm.byteswap()
    hop=160 # 20 ms
    energy=[math.sqrt(sum(x*x for x in pcm[i:i+hop])/hop) for i in range(0,len(pcm)-hop+1,hop)]
    diff=[max(0,e-(energy[i-1] if i else 0)) for i,e in enumerate(energy)]
    peak=max(diff,default=0)
    threshold=max(50,peak*.13,statistics.median(diff)*4) if diff else 50
    onsets=[]
    for i,v in enumerate(diff):
        if v>=threshold and v>=max(diff[max(0,i-2):i+3]):
            t=round(i*.02,3)
            if not onsets or t-onsets[-1]>=.25:
                onsets.append(t)
    if media_receipt(source)!=receipt:
        raise ValueError("music changed during analysis")
    beat_grid=estimate_beat_grid(onsets,total)
    return {"source":receipt,"duration":total,"onsets":onsets,"beat_grid":beat_grid,"rights":rights,"provenance":provenance,
            "limitations":"Energy onsets and an onset-derived beat-grid estimate only. Meter and downbeats are not inferred; listen and approve every cut."}


def estimate_beat_grid(onsets, total, minimum_bpm=60, maximum_bpm=180):
    """Estimate a beat period and phase from detected onsets; never label downbeats."""
    if not math.isfinite(total) or total<=0 or not (30<=minimum_bpm<maximum_bpm<=240):
        raise ValueError("invalid beat-grid bounds")
    clean=[]
    for value in onsets:
        t=float(value)
        if not math.isfinite(t) or t<0 or t>total:
            raise ValueError("onsets must be finite timestamps within duration")
        clean.append(t)
    clean=sorted(set(clean))
    if len(clean)<4:
        return {"status":"insufficient_onsets","bpm":None,"period":None,"phase":None,
                "beats":[],"downbeats":"not inferred"}
    intervals=[b-a for a,b in zip(clean,clean[1:]) if b>a]
    low,high=60/maximum_bpm,60/minimum_bpm
    best=None
    # Fold intervals onto candidate beat periods, allowing skipped beats.
    steps= max(1,round((high-low)/.0025))
    for k in range(steps+1):
        period=low+(high-low)*k/steps
        errors=[]
        for gap in intervals:
            multiple=max(1,round(gap/period))
            errors.append(abs(gap-multiple*period))
        tolerance=min(.09,period*.18)
        inliers=sum(error<=tolerance for error in errors)
        mean_error=sum(min(error,tolerance*3) for error in errors)/len(errors)
        score=(inliers/len(errors),-mean_error)
        if best is None or score>best[0]:
            best=(score,period)
    period=best[1]
    # Choose phase with the greatest number of onset-aligned events.
    phase_candidates=[(t%period) for t in clean]
    phase=max(phase_candidates,key=lambda p:sum(min(abs(((t-p+period/2)%period)-period/2),period/2) for t in clean))
    residuals=[min(abs(((t-phase+period/2)%period)-period/2),period/2) for t in clean]
    aligned=sum(e<=min(.09,period*.18) for e in residuals)
    confidence=aligned/len(clean)
    first=phase
    while first>0:first-=period
    while first<0:first+=period
    beats=[]
    t=first
    while t<=total+.0001:
        if t>=0:beats.append(round(t,3))
        t+=period
    return {"status":"estimated" if confidence>=.6 else "low_confidence",
            "bpm":round(60/period,2),"period":round(period,4),"phase":round(phase,4),
            "confidence":round(confidence,3),"beats":beats,"downbeats":"not inferred"}


def music_manifest(report, visuals, boundaries):
    if not visuals or len(visuals)!=len(boundaries):
        raise ValueError("one visual per explicit endpoint")
    source=report["source"]
    if media_receipt(source["path"])!=source:
        raise ValueError("music changed since analysis")
    if not nonempty(report.get("rights")) or not nonempty(report.get("provenance")):
        raise ValueError("music rights and provenance required")
    start=0;segments=[]
    for item,end in zip(visuals,boundaries):
        end=float(end)
        if not math.isfinite(end) or end<=start or end>report["duration"] or not any(abs(end-t)<=.06 for t in report["onsets"]):
            raise ValueError("endpoints must be increasing reviewed onset candidates")
        s=dict(item);a=float(s["start"]);b=float(s["end"])
        validate_range(s["source"],a,b)
        current=media_receipt(s["source"])
        expected=s.get("expected_sha256")
        if expected is not None and expected != current["sha256"]:
            raise ValueError("visual changed since selection")
        if not nonempty(s.get("rights")) or not nonempty(s.get("provenance")) or b-a+1e-6<end-start:
            raise ValueError("visual needs rights, provenance and enough duration for cut")
        s["end"]=a+end-start
        s["expected_sha256"]=expected or current["sha256"]
        segments.append(s);start=end
    return {"segments":segments,"music":{"source":source["path"],"rights":report["rights"],
            "provenance":report["provenance"],"expected_sha256":source["sha256"]},
            "editorial_review":"required"}


def motion_card(title, output, seconds=3, vertical=False):
    if not nonempty(title) or len(title)>60 or "\n" in title or "\x00" in title or not math.isfinite(seconds) or not 1<=seconds<=30:
        raise ValueError("title must be one short line, duration 1–30 seconds")
    target=_output(output);w,h=(720,1280) if vertical else (1280,720)
    with TemporaryDirectory(dir=target.parent) as d:
        work=Path(d); (work/"title.txt").write_text(title,encoding="utf-8")
        tmp=work/"motion.mp4"
        # Original graphic, explicitly not substitute documentary footage.
        size=max(20,min(60,int((w-100)/max(len(title),1)*1.55)))
        vf=(f"drawbox=x=32:y=32:w={w-64}:h={h-64}:color=0x858585:t=2,"
            f"drawbox=x=54:y={h//2-84}:w=12:h=164:color=0xE52D39:t=fill,"
            f"drawtext=textfile=title.txt:expansion=none:fontcolor=0xF1F0EB:fontsize={size}:x=(w-text_w)/2:y=(h-text_h)/2:alpha='min(t/0.6,1)',"
            f"drawtext=text='SSG REAPER':fontcolor=0xE52D39:fontsize=24:x=(w-text_w)/2:y={h//2-115}")
        subprocess.run(["ffmpeg","-nostdin","-v","error","-f","lavfi","-i",f"color=c=0x17191D:s={w}x{h}:r=30:d={seconds}",
                        "-f","lavfi","-i","anullsrc=r=48000:cl=stereo","-vf",vf,"-t",str(seconds),"-c:v","libx264",
                        "-preset","fast","-pix_fmt","yuv420p","-c:a","aac","-shortest",str(tmp)],cwd=work,check=True,capture_output=True)
        return {**_decode_and_copy(tmp,target),"asset_type":"generated editorial graphic"}


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _write(path,data):
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
    with p.open("x",encoding="utf-8") as f:json.dump(data,f,indent=2)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="action",required=True)
    a=sub.add_parser("transcript");a.add_argument("source");a.add_argument("cues");a.add_argument("output")
    a=sub.add_parser("rank");a.add_argument("report");a.add_argument("query");a.add_argument("output");a.add_argument("--minimum",type=float,default=15);a.add_argument("--maximum",type=float,default=40)
    a=sub.add_parser("transcribe");a.add_argument("source");a.add_argument("model_dir");a.add_argument("output");a.add_argument("--language")
    a=sub.add_parser("semantic-rank");a.add_argument("report");a.add_argument("query");a.add_argument("model_dir");a.add_argument("output");a.add_argument("--minimum",type=float,default=15);a.add_argument("--maximum",type=float,default=40);a.add_argument("--top",type=int,default=8)
    a=sub.add_parser("semantic-manifest");a.add_argument("report");a.add_argument("candidates");a.add_argument("output");a.add_argument("--pick",action="append",required=True);a.add_argument("--rights",required=True);a.add_argument("--provenance",required=True)
    a=sub.add_parser("captions");a.add_argument("source");a.add_argument("report");a.add_argument("output")
    a=sub.add_parser("music-scan");a.add_argument("source");a.add_argument("output");a.add_argument("--rights",required=True);a.add_argument("--provenance",required=True)
    a=sub.add_parser("music-plan");a.add_argument("report");a.add_argument("visuals");a.add_argument("output");a.add_argument("--ends",nargs="+",type=float,required=True)
    a=sub.add_parser("motion");a.add_argument("title");a.add_argument("output");a.add_argument("--seconds",type=float,default=3);a.add_argument("--vertical",action="store_true")
    x=p.parse_args()
    try:
        if x.action=="transcript":_write(x.output,transcript_report(x.source,_read(x.cues)))
        elif x.action=="rank":
            r=_read(x.report)
            if media_receipt(r["source"]["path"])!=r["source"]:raise ValueError("source changed")
            _write(x.output,rank_transcript(r["cues"],x.query,duration(r["source"]["path"]),x.minimum,x.maximum))
        elif x.action=="semantic-rank":
            r=_read(x.report)
            if media_receipt(r["source"]["path"])!=r["source"]:raise ValueError("source changed")
            candidates=rank_semantic(r["cues"],x.query,duration(r["source"]["path"]),x.model_dir,x.minimum,x.maximum,x.top)
            for index, candidate in enumerate(candidates, 1):
                candidate["id"] = f"candidate-{index:03d}"
            _write(x.output,{"schema":"ssgreaper-semantic-candidates-v1","source":r["source"],"query":x.query,"model":Path(x.model_dir).name,
                             "ranking_method":"local_sentence_embedding","candidates":candidates,
                             "editorial_review":"required",
                             "limitations":"Embedding similarity ranks topical relevance only. It does not verify claims, predict retention, establish context or approve a clip. Review every candidate against the original media."})
        elif x.action=="semantic-manifest":
            transcript=_read(x.report)
            candidates=_read(x.candidates)
            _write(x.output,build_semantic_manifest(transcript,candidates,x.pick,x.rights,x.provenance))
        elif x.action=="transcribe":_write(x.output,transcribe_local(x.source,x.model_dir,x.language))
        elif x.action=="captions":print(json.dumps(caption_preview(x.source,_read(x.report),x.output),indent=2))
        elif x.action=="music-scan":_write(x.output,music_onsets(x.source,x.rights,x.provenance))
        elif x.action=="music-plan":_write(x.output,music_manifest(_read(x.report),_read(x.visuals),x.ends))
        else:print(json.dumps(motion_card(x.title,x.output,x.seconds,x.vertical),indent=2))
    except (ValueError, OSError, KeyError, TypeError, subprocess.CalledProcessError) as exc:p.exit(1,f"BLOCK: {exc}\n")


if __name__=="__main__":main()
